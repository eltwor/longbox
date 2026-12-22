"""R7: Web Push, server side — subscriptions, VAPID, and the dispatch hook.

A phone subscribes through the API (`POST /push/subscribe`), which stores one
row per endpoint in `push_subscription` (migration 0046). When `store_issues`
records a new-issue `notification_event` (R2's stream), its hook
`dispatch_after_commit` sends one Web Push notification per stored
subscription, carrying the event's volume/issue context.

Two rules the whole module is built around:

- **A push never fires for an event that did not commit, and never inside an
  open transaction.** The hook runs right after the event transaction block:
  on an idle connection that block just committed, so the dispatch runs now;
  on a connection still inside the caller's own transaction (the API routes
  commit after `store_issues` returns), the dispatch is deferred to that
  commit, and a rollback drops it. The dispatch also drops the read
  transaction its own reads opened before any send, so no push HTTP call ever
  runs inside a database transaction.
- **Push failures are isolated.** A sender exception or a 5xx is logged and
  counted, never raised: the event insert and the refresh request that
  triggered it are unaffected. A 404/410 answer means the endpoint will never
  deliver again, so that subscription row is pruned.

The real sender is `WebPushSender` (pywebpush: VAPID signing, aes128gcm
encryption, one HTTPS POST per subscription). Tests inject a fake through
`_sender_override` or the `sender` parameter; no test ever opens a socket.
`LONGBOX_PUSH_MODE=off` disables sending entirely (the suite sets it).

VAPID keys come from the environment: `LONGBOX_VAPID_PRIVATE_KEY` (base64url
PKCS8 DER, gitignored `.env`, a deployment secret),
`LONGBOX_VAPID_PUBLIC_KEY` (base64url uncompressed point, safe to commit,
served to the frontend by `GET /push/vapid-public-key`), and
`LONGBOX_VAPID_SUBJECT` (the VAPID `sub` contact).
"""

from __future__ import annotations

import base64
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from urllib.parse import quote, urlsplit

import psycopg
from psycopg.pq import TransactionStatus
from pydantic import BaseModel, Field, field_validator

from longbox.api import cover_proxy

log = logging.getLogger("longbox.push")

TABLE = "push_subscription"

#: Environment names. The private key never leaves `.env` / the deployment secret.
PRIVATE_KEY_ENV = "LONGBOX_VAPID_PRIVATE_KEY"
PUBLIC_KEY_ENV = "LONGBOX_VAPID_PUBLIC_KEY"
SUBJECT_ENV = "LONGBOX_VAPID_SUBJECT"
MODE_ENV = "LONGBOX_PUSH_MODE"

#: The VAPID `sub` contact when the environment does not name one. Push
#: services ask for a reachable contact; override with LONGBOX_VAPID_SUBJECT.
DEFAULT_SUBJECT = "mailto:admin@example.com"

#: R10: the public API origin, used to build an absolute cover-proxy URL the
#: phone can load without the app open. Same variable and default as
#: scripts/weekly_refresh.py. Override with LONGBOX_API_ORIGIN.
API_ORIGIN_ENV = "LONGBOX_API_ORIGIN"
DEFAULT_API_ORIGIN = "https://api.example.com"

#: Push-service answers that mean the subscription is dead and the row goes.
GONE_STATUSES = frozenset({404, 410})

#: How long a push service may hold a notification for a sleeping phone, and
#: how long one POST may take before it counts as a failure.
DEFAULT_TTL_SECONDS = 24 * 60 * 60
DEFAULT_TIMEOUT_SECONDS = 10.0

SUBSCRIPTION_COLUMNS = "id, endpoint, p256dh, auth, created_at"


class SubscriptionGone(Exception):
    """The push service answered 404/410: this endpoint will never deliver."""


class PushDeliveryError(Exception):
    """A push failed for any other reason (5xx, refusal); the row stays."""


class SubscriptionKeys(BaseModel):
    """The two keys `PushSubscription.toJSON()` carries."""

    p256dh: str = Field(min_length=1)
    auth: str = Field(min_length=1)


class SubscriptionWrite(BaseModel):
    """The body of `POST /push/subscribe`, as the frontend's toJSON() gives it."""

    endpoint: str
    keys: SubscriptionKeys

    @field_validator("endpoint")
    @classmethod
    def _https_endpoint(cls, value: str) -> str:
        value = value.strip()
        if not value.startswith("https://"):
            raise ValueError("a push endpoint must be an https URL")
        return value


class UnsubscribeWrite(BaseModel):
    """The body of `POST /push/unsubscribe`: the endpoint to remove."""

    endpoint: str = Field(min_length=1)


class PushSubscription(BaseModel):
    """One stored subscription row."""

    id: int
    endpoint: str
    p256dh: str
    auth: str
    created_at: datetime


class UnsubscribeResult(BaseModel):
    """Whether a row was actually deleted (false: nothing was stored)."""

    unsubscribed: bool


class VapidPublicKey(BaseModel):
    """The answer of `GET /push/vapid-public-key`."""

    public_key: str


def _subscription(row: tuple[Any, ...]) -> PushSubscription:
    return PushSubscription(
        id=int(row[0]),
        endpoint=str(row[1]),
        p256dh=str(row[2]),
        auth=str(row[3]),
        created_at=row[4],
    )


def subscribe(conn: psycopg.Connection, write: SubscriptionWrite) -> PushSubscription:
    """Store a subscription; a re-subscribe with rotated keys updates the row.

    The endpoint is the identity (unique), so exactly one row exists per
    browser subscription no matter how often the phone re-subscribes.
    """
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            f"insert into {TABLE} (endpoint, p256dh, auth) "
            "values (%s, %s, %s) "
            "on conflict (endpoint) do update set "
            "p256dh = excluded.p256dh, auth = excluded.auth "
            f"returning {SUBSCRIPTION_COLUMNS}",
            (write.endpoint, write.keys.p256dh, write.keys.auth),
        )
        row = cur.fetchone()
    assert row is not None  # the upsert always returns the row
    return _subscription(row)


def unsubscribe(conn: psycopg.Connection, endpoint: str) -> bool:
    """Delete exactly this endpoint's row; answer whether one existed."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            f"delete from {TABLE} where endpoint = %s returning id", (endpoint,)
        )
        return cur.fetchone() is not None


def load_subscriptions(conn: psycopg.Connection) -> list[PushSubscription]:
    """Every stored subscription, oldest first."""
    with conn.cursor() as cur:
        cur.execute(f"select {SUBSCRIPTION_COLUMNS} from {TABLE} order by id")
        return [_subscription(row) for row in cur.fetchall()]


def _has_subscriptions(conn: psycopg.Connection) -> bool:
    with conn.cursor() as cur:
        cur.execute(f"select exists(select 1 from {TABLE})")
        return bool(cur.fetchone()[0])


def configured_public_key(env: dict[str, str] | None = None) -> str | None:
    """The VAPID public key to serve: the configured one, else derived.

    The public half is derivable from the private half, so a deployment that
    set only the private key still answers the frontend correctly.
    """
    source = os.environ if env is None else env
    public = (source.get(PUBLIC_KEY_ENV) or "").strip()
    if public:
        return public
    private = (source.get(PRIVATE_KEY_ENV) or "").strip()
    if not private:
        return None
    try:
        from cryptography.hazmat.primitives import serialization
        from py_vapid import Vapid

        vapid = Vapid.from_string(private)
        raw = vapid.public_key.public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
    except Exception:
        log.exception("the configured VAPID private key could not be loaded")
        return None
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


class PushSender(Protocol):
    """What the dispatch needs from a sender; tests supply fakes."""

    def send(self, subscription: PushSubscription, payload: dict[str, Any]) -> None:
        """Deliver one payload, or raise (SubscriptionGone prunes the row)."""
        ...


class WebPushSender:
    """The real sender: pywebpush signs VAPID, encrypts, and POSTs once."""

    def __init__(
        self,
        vapid: Any,
        subject: str,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        ttl: int = DEFAULT_TTL_SECONDS,
    ) -> None:
        self._vapid = vapid
        self._subject = subject
        self._timeout = timeout
        self._ttl = ttl

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "WebPushSender | None":
        """Build from the environment; None when no private key is configured."""
        source = os.environ if env is None else env
        private = (source.get(PRIVATE_KEY_ENV) or "").strip()
        if not private:
            return None
        from py_vapid import Vapid

        try:
            vapid = Vapid.from_string(private)
        except Exception:
            log.exception("%s could not be loaded", PRIVATE_KEY_ENV)
            return None
        subject = (source.get(SUBJECT_ENV) or "").strip() or DEFAULT_SUBJECT
        return cls(vapid, subject)

    def send(self, subscription: PushSubscription, payload: dict[str, Any]) -> None:
        from pywebpush import WebPushException, webpush

        try:
            webpush(
                subscription_info={
                    "endpoint": subscription.endpoint,
                    "keys": {
                        "p256dh": subscription.p256dh,
                        "auth": subscription.auth,
                    },
                },
                data=json.dumps(payload),
                vapid_private_key=self._vapid,
                # A fresh dict per send: pywebpush adds aud/exp to it.
                vapid_claims={"sub": self._subject},
                ttl=self._ttl,
                timeout=self._timeout,
            )
        except WebPushException as exc:
            if exc.status_code in GONE_STATUSES:
                raise SubscriptionGone(subscription.endpoint) from exc
            raise PushDeliveryError(
                f"the push service answered {exc.status_code}"
            ) from exc


@dataclass(frozen=True, slots=True)
class DispatchReport:
    """What one dispatch did, for logs and tests."""

    event_id: int
    sent: int = 0
    pruned: int = 0
    failed: int = 0
    reason: str | None = None


def _endpoint_host(endpoint: str) -> str:
    """The host only: an endpoint URL carries a secret in its path."""
    return urlsplit(endpoint).hostname or "?"


def _api_origin() -> str:
    """The configured API origin, trimmed, or the hosted machine."""
    raw = (os.environ.get(API_ORIGIN_ENV) or "").strip()
    return (raw or DEFAULT_API_ORIGIN).rstrip("/")


def _load_event(conn: psycopg.Connection, event_id: int) -> tuple[Any, ...] | None:
    with conn.cursor() as cur:
        cur.execute(
            "select id, kind, cv_volume_id, payload from notification_event "
            "where id = %s",
            (event_id,),
        )
        return cur.fetchone()


def _stored_issues(event: tuple[Any, ...]) -> list[dict[str, Any]]:
    stored = event[3] if len(event) > 3 and isinstance(event[3], dict) else {}
    raw = stored.get("new_issues")
    return [item for item in (raw or []) if isinstance(item, dict)]


def _cover_for_new_issue(
    conn: psycopg.Connection, issues: list[dict[str, Any]]
) -> str | None:
    """The first new issue's stored cover URL, read from the DB (not ComicVine)."""
    issue_id = next(
        (item["cv_issue_id"] for item in issues if item.get("cv_issue_id") is not None),
        None,
    )
    if issue_id is None:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "select cover_url from cv.issue where cv_issue_id = %s",
            (issue_id,),
        )
        row = cur.fetchone()
    if row is None or not row[0]:
        return None
    return str(row[0])


def build_payload(
    event: tuple[Any, ...], cover_url: str | None = None
) -> dict[str, Any]:
    """The push payload: issue-led title/body plus the event's full context.

    R10: the title names the volume and first new issue (`Superman #714`, or
    `Superman #714 +2 more`), the body says availability (`New issue available`
    / `N new issues available`), and an allowlisted cover URL is attached as the
    absolute proxied URL for the notification's large image — a URL only, never
    bytes. `data` also carries the stored event payload's own keys
    (cv_volume_id, volume_name, canonical_series_id, new_issues) plus the event
    id and a relative app URL, so the phone side (R8) can render and deep-link
    without a second request. The URL is relative on purpose: the service
    worker resolves it against the app's own origin.
    """
    event_id, kind, cv_volume_id, stored = event
    payload = stored if isinstance(stored, dict) else {}
    volume_name = payload.get("volume_name")
    issues = _stored_issues(event)
    numbers = [
        str(item["issue_number"])
        for item in issues
        if item.get("issue_number") is not None
    ]
    name = str(volume_name) if volume_name else f"volume {cv_volume_id}"
    if numbers:
        title = f"{name} #{numbers[0]}"
        if len(numbers) > 1:
            title += f" +{len(numbers) - 1} more"
    else:
        title = name
    count = len(numbers) if numbers else len(issues)
    body = "New issue available" if count <= 1 else f"{count} new issues available"
    data: dict[str, Any] = {
        "event_id": int(event_id),
        "kind": str(kind),
        "cv_volume_id": int(cv_volume_id),
        "volume_name": volume_name,
        "canonical_series_id": payload.get("canonical_series_id"),
        "new_issues": issues,
        "url": f"/#/volumes/{int(cv_volume_id)}",
    }
    if cover_url:
        try:
            cleaned = cover_proxy.check_url(cover_url)
        except cover_proxy.CoverError:
            cleaned = None
        if cleaned is not None:
            data["cover_url"] = (
                f"{_api_origin()}/covers?src={quote(cleaned, safe='')}"
            )
    return {"title": title, "body": body, "data": data}


#: Tests monkeypatch this to inject a fake sender into the store_issues hook.
_sender_override: PushSender | None = None


def _resolve_sender(sender: PushSender | None) -> PushSender | None:
    if sender is not None:
        return sender
    if _sender_override is not None:
        return _sender_override
    if (os.environ.get(MODE_ENV) or "").strip().lower() == "off":
        return None
    return WebPushSender.from_env()


def dispatch_event(
    conn: psycopg.Connection,
    event_id: int,
    *,
    sender: PushSender | None = None,
) -> DispatchReport:
    """Send one push per stored subscription for a recorded event.

    Never raises: a sender failure is counted, a 404/410 prunes its row, and
    the event insert that triggered this is unaffected either way. The reads
    run first and their transaction is dropped before any send, so no push
    HTTP call happens inside a database transaction. Must be called on an
    idle connection (the hook guarantees this); on a busy connection the
    reads join the caller's transaction and are left to it.
    """
    idle_at_entry = conn.info.transaction_status == TransactionStatus.IDLE
    try:
        subscriptions = load_subscriptions(conn)
        if not subscriptions:
            return DispatchReport(event_id, reason="no push subscriptions")
        event = _load_event(conn, event_id)
        if event is None:
            return DispatchReport(event_id, reason="event row not visible")
        cover_url = _cover_for_new_issue(conn, _stored_issues(event))
        payload = build_payload(event, cover_url)
    finally:
        if idle_at_entry:
            # Drop the read transaction these reads opened: the sends below
            # run with no transaction open on this connection.
            conn.rollback()
    resolved = _resolve_sender(sender)
    if resolved is None:
        return DispatchReport(event_id, reason="push is not configured")
    sent = pruned = failed = 0
    for subscription in subscriptions:
        try:
            resolved.send(subscription, payload)
            sent += 1
        except SubscriptionGone:
            unsubscribe(conn, subscription.endpoint)
            pruned += 1
            log.info(
                "pruned a dead push subscription (%s answered 404/410)",
                _endpoint_host(subscription.endpoint),
            )
        except Exception:
            failed += 1
            log.exception(
                "push to %s failed; the event is unaffected",
                _endpoint_host(subscription.endpoint),
            )
    return DispatchReport(event_id, sent=sent, pruned=pruned, failed=failed)


# ---------------------------------------------------------------------------
# The hook: dispatch after the event transaction commits.
#
# psycopg's transaction block issues its COMMIT as a raw command, so the only
# reliable observation point for "the caller's transaction committed" is the
# connection's own commit()/rollback() methods — which is exactly what the API
# routes and the connection context manager call. The hook therefore runs the
# dispatch immediately when the connection is idle (the event block just
# committed), and otherwise shadows commit/rollback on that connection instance
# until the real commit drains the pending dispatches or a rollback drops them.
# ---------------------------------------------------------------------------

_PENDING_ATTR = "_longbox_push_pending"
_WRAPPED_ATTR = "_longbox_push_wrapped"


def _unwrap(conn: psycopg.Connection) -> None:
    """Remove the commit/rollback shadows, restoring the class methods."""
    if not getattr(conn, _WRAPPED_ATTR, False):
        return
    for name in ("commit", "rollback"):
        try:
            delattr(conn, name)
        except AttributeError:
            pass
    setattr(conn, _WRAPPED_ATTR, False)


def _drain(conn: psycopg.Connection) -> None:
    """Run the pending dispatches after a real commit; never raises."""
    pending = getattr(conn, _PENDING_ATTR, None)
    if not pending:
        return
    try:
        delattr(conn, _PENDING_ATTR)
    except AttributeError:
        pass
    _unwrap(conn)
    for event_id in pending:
        try:
            dispatch_event(conn, event_id)
        except Exception:  # dispatch_event never raises; belt and braces
            log.exception("a deferred push dispatch failed for event %s", event_id)


def _clear(conn: psycopg.Connection) -> None:
    """Drop the pending dispatches: the transaction rolled back."""
    try:
        delattr(conn, _PENDING_ATTR)
    except AttributeError:
        pass
    _unwrap(conn)


def _wrap(conn: psycopg.Connection) -> None:
    """Shadow commit/rollback once, so the next real commit drains."""
    if getattr(conn, _WRAPPED_ATTR, False):
        return
    original_commit = conn.commit
    original_rollback = conn.rollback

    def commit() -> None:
        original_commit()
        _drain(conn)

    def rollback() -> None:
        original_rollback()
        _clear(conn)

    conn.commit = commit  # type: ignore[method-assign]
    conn.rollback = rollback  # type: ignore[method-assign]
    setattr(conn, _WRAPPED_ATTR, True)


def _defer(conn: psycopg.Connection, event_id: int) -> None:
    pending = getattr(conn, _PENDING_ATTR, None)
    if pending is None:
        pending = []
        setattr(conn, _PENDING_ATTR, pending)
    _wrap(conn)  # no-op when this connection is already wrapped
    pending.append(event_id)


def dispatch_after_commit(conn: psycopg.Connection, event_id: int) -> None:
    """The `store_issues` hook for a recorded notification event.

    Call it immediately after the event transaction block. Idle connection:
    that block just committed, so dispatch now. Busy connection: the caller's
    own transaction is still open (the API routes commit after `store_issues`
    returns), so defer to that commit — a rollback drops the dispatch, and no
    push ever fires for an event that did not commit. With no subscriptions
    stored there is nothing to send, so a busy connection is left untouched.
    """
    if conn.info.transaction_status == TransactionStatus.IDLE:
        dispatch_event(conn, event_id)
        return
    if not _has_subscriptions(conn):
        return
    _defer(conn, event_id)
