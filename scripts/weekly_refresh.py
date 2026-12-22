"""The Wednesday refresh: our own API, our own clock, one notification (D232).

The owner asked for the ongoing volumes to be re-fetched every Wednesday at noon
Warsaw time, with a notification off the site. Nothing here is new machinery: the
API has had the three steps since D43/D123 — ``POST /session`` for a token,
``POST /volumes/refresh`` to plan the ongoing volumes, ``POST /volumes/queue/fetch``
to drain that plan — and an open ``GET /fetches/status`` that says how the drain is
going. This script is the clock and the telephone.

    python scripts/weekly_refresh.py            # the real run
    python scripts/weekly_refresh.py --ping-only  # prove the wiring, spend no calls
    python scripts/weekly_refresh.py --dry-run    # recorded fakes, never a socket
    python scripts/weekly_refresh.py --force      # the real run, on any day

Settings come from the environment or argv, never from this file: the origin
(``LONGBOX_API_ORIGIN``, defaulting to the hosted machine), the session secret
(``LONGBOX_SESSION_SECRET``) and the notification URL (``NOTIFY_WEBHOOK_URL``).

## The window

Wednesdays 12:00-12:29 ``Europe/Warsaw``, all year. The zone is read with
``zoneinfo`` rather than a written-down UTC offset, so CET and CEST are both
correct without a second rule that can disagree with the first. Outside the window
the script answers nothing, requests nothing, and exits 0: a coarse scheduler is
expected to fire often, and most of its fires are this case.

Three modes step outside it, each deliberately:

- ``--dry-run`` makes no request at all, so there is no window to be inside.
- ``--ping-only`` wakes the scale-to-zero machine with ``/health`` + ``/session``
  + ``/fetches/status`` and spends no ComicVine calls, which is what makes a
  manual "is this thing still wired?" run useful on any day. It cannot refresh
  anything.
- ``--force`` (D238) runs the whole errand — the real refresh, the drain, the poll
  and the post — on any day at any hour, and skips nothing else. It is what the
  workflow's manual ``full`` dispatch passes: a manual run that silently no-ops is
  indistinguishable from a schedule that never fired, which is exactly how one
  Wednesday went missing. Nothing else turns it on, so a coarse scheduler still
  cannot spend a Wednesday's calls on a Tuesday.

## The message: "New Comic Day", one bullet per queued volume (D237)

The drain is asynchronous (202 and a job), so the script polls the open status
endpoint until no job is running, bounded by ``--poll-timeout``. Only after that
does it read each queued volume's own page — ``GET /volumes/{id}/page``,
token-authed, a read of our own database that spends no ComicVine call — and keep
the numerically newest ``issue_number``. What arrives is the shape the owner asked
for::

    # New Comic Day! Longbox weekly refresh @here
    ## Wed 16 Dec 2026 12:00 CET

    - Batman #105
    - Nightwing #87

    Refreshed 14 ongoing volumes, used 3 API calls.

The footer counts what the run planned: the ongoing volumes the refresh walked,
and the calls it planned plus the ones the drain planned. ``@here`` rides in the
title and only when the summary has at least one actual volume bullet, with no
refusal (D241); a quiet Wednesday reads "Nothing new this week." with no mention
at all, and a refused refresh puts the API's reason word for word where the
bullets would be ("rolling hour is full (198/200)"), because a paraphrase of a
budget refusal is not actionable. A page that cannot be
read costs the volume its issue number, never its place: the bullet falls back to
the bare name. ``_fit`` still caps the whole message under Discord's ceiling.

The post itself is reported too (D234): ``posted to webhook: HTTP <status>`` when
the answer is 2xx, and ``the message could not be posted: HTTP <status> <body>`` on
stderr with exit 1 when it is not. A 404 from a stale webhook token used to look
exactly like success — a green run only ever proved the connection opened.

## The webhook post is the system ``curl``, not urllib (D235)

Discord sits behind Cloudflare, and that edge answers Python's urllib client
signature with ``HTTP 403`` / Cloudflare ``error 1010`` while the system ``curl``
from the same IP gets ``204`` — measured on the owner's machine, with the curl
self-test landing in the channel. So the one call that leaves for somebody else's
server is ``curl -sS -X POST -H "Content-Type: application/json" --data @-``,
with the JSON body on stdin so it stays out of argv where ``ps`` can read it.
Our own API calls keep urllib; a subprocess per request would be a step backwards.

The URL is argv (curl needs it there) and therefore never printed: a failure
reports the status and the trimmed body, never the address, because the address
carries the token. No curl binary is a ``TransportError`` — install it, do not
retry.

## The ping is `@here`, and Discord fires it only when the body allows it (D236)

A webhook message that says ``@here`` stays plain text unless the body carries
``"allowed_mentions": {"parse": ["everyone"]}`` — "everyone" is the one
permission that covers "here" as well — so every post carries it. The text
carries ``@here`` only when the run has something to report (D241):
``--ping-only`` always, which is what makes the owner's manual run prove the
ping; a full run only when its summary has at least one actual volume bullet and
no refusal. A drain-only run, an empty queue, a raw queue that yields no valid
volume bullet, and a refusal all post the quiet headline with no mention: a ping
with no news teaches the channel to ignore the noisy one.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TextIO
from zoneinfo import ZoneInfo

#: The owner's clock. A zone, not an offset: see the module docstring.
LOCAL_ZONE = ZoneInfo("Europe/Warsaw")

#: `datetime.weekday()` counts from Monday, so Wednesday is 2.
WINDOW_WEEKDAY = 2
WINDOW_HOUR = 12
WINDOW_LAST_MINUTE = 29

API_ORIGIN_ENV = "LONGBOX_API_ORIGIN"
SECRET_ENV = "LONGBOX_SESSION_SECRET"
WEBHOOK_ENV = "NOTIFY_WEBHOOK_URL"

#: Fallback API origin; override with LONGBOX_API_ORIGIN.
DEFAULT_ORIGIN = "https://api.example.com"

#: A sleeping host takes a few seconds to wake, so the *first* request waits
#: longer than the rest. Measured cold starts are seconds; sixty is the floor
#: the block asks for and this is comfortably above it.
COLD_START_TIMEOUT = 75.0

#: The two planning calls run ComicVine synchronously before they answer.
API_TIMEOUT = 60.0

#: The status read is one row from memory; the webhook is somebody else's server.
STATUS_TIMEOUT = 30.0
WEBHOOK_TIMEOUT = 15.0

#: The program that posts the message: the system binary, never a Python client.
CURL = "curl"

DEFAULT_POLL_INTERVAL = 5.0
DEFAULT_POLL_TIMEOUT = 600.0
DRY_RUN_POLL_INTERVAL = 0.0

#: Discord rejects a message body over 2000 characters. Leave room for the header.
MESSAGE_LIMIT = 1900

#: The mention a run with actual news carries in its title. Discord renders the
#: words as plain text unless the payload allows them, which is `ALLOWED_MENTIONS`.
MENTION = "@here "

#: Discord's mention permission: "everyone" covers "@here" and "@everyone" both.
ALLOWED_MENTIONS: dict[str, Any] = {"parse": ["everyone"]}

#: D237: the owner's own words for the Wednesday headline, and the quiet one.
NEWS_TITLE = "New Comic Day! Longbox weekly refresh"
QUIET_TITLE = "Longbox weekly refresh"

#: What a Wednesday that queued nothing says instead of a list of bullets.
QUIET_SENTENCE = "Nothing new this week."

#: The numeric prefix of an issue number. The page query sorts on the same one
#: (`issue_number ~ '^[0-9]'`, then its digits as a number), so `#105` beats `#99`
#: and an unnumbered `[nn]` sorts below every numbered issue.
NUMBER_PREFIX = re.compile(r"^([0-9]+)")

SECRET_ARGV_WARNING = (
    "warning: a secret on the command line is visible in `ps` and in shell "
    "history; prefer LONGBOX_SESSION_SECRET"
)


class TransportError(RuntimeError):
    """A request that did not answer, or answered with something unusable.

    HTTP failures are here too: a 401 on `/session` and an unreachable host are
    the same decision for the caller — the run did not happen, say so, exit
    non-zero — and splitting them would buy nothing but a second except clause.
    """


@dataclass(frozen=True)
class Reply:
    """One answer: the status to refuse it, the body to read it."""

    status: int
    body: str

    def payload(self) -> Any:
        """The parsed body; an empty body is `{}`, an unparseable one is an error."""
        if not self.body.strip():
            return {}
        try:
            return json.loads(self.body)
        except json.JSONDecodeError as exc:
            raise TransportError(
                f"unreadable answer (status {self.status}): {exc}"
            ) from exc


def open_url(request: urllib.request.Request, timeout: float) -> Any:
    """The only socket in this file, so patching this one function proves none.

    Every test in `tests/test_weekly_refresh.py` replaces it with a function that
    raises, which is how "the dry run opens no socket" is a fact rather than a
    claim about the code path someone read.
    """
    return urllib.request.urlopen(request, timeout=timeout)


class UrllibTransport:
    """`urllib.request` for our API, the system `curl` for the webhook (D235)."""

    def __init__(self, origin: str, *, curl: CurlRunner | None = None) -> None:
        self.origin = origin.rstrip("/")
        self.curl: CurlRunner = curl_post if curl is None else curl

    def api(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        token: str | None = None,
        timeout: float = STATUS_TIMEOUT,
    ) -> Reply:
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token:
            headers["X-Longbox-Token"] = token
        request = urllib.request.Request(
            f"{self.origin}{path}", data=data, headers=headers, method=method
        )
        return _send(request, timeout)

    def post_json(
        self, url: str, payload: Any, *, timeout: float = WEBHOOK_TIMEOUT
    ) -> Reply:
        """The webhook: one system `curl`, the JSON body on stdin (D235).

        Not a preference: Discord's Cloudflare edge refuses urllib's signature
        with 403 / error 1010 and accepts the same IP's curl. The body rides on
        stdin so it never shows up in `ps`; the URL is argv, and is therefore
        never printed by the caller.
        """
        return self.curl(url, json.dumps(payload), timeout=timeout)


def _send(request: urllib.request.Request, timeout: float) -> Reply:
    """One request, and an HTTP error body kept rather than raised: it is the answer."""
    try:
        with open_url(request, timeout) as response:
            return Reply(status=response.status, body=_read(response))
    except urllib.error.HTTPError as exc:
        return Reply(status=exc.code, body=_read(exc))
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise TransportError(f"{request.get_method()} {request.full_url}: {exc}") from exc


def _read(response: Any) -> str:
    raw = response.read()
    return raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)


# ---------------------------------------------------------------------------
# The webhook's one call: the system curl (D235). The body on stdin, the status
# printed after it by `-w`, and the URL in argv but never in a message.
# ---------------------------------------------------------------------------

#: One POST through the system binary: the URL, the JSON body, the answer.
CurlRunner = Callable[..., Reply]

#: What `-w` appends to stdout: a newline, then the status on its own line.
_STATUS_FORMAT = "\n%{http_code}"


def run_curl(
    argv: list[str], *, body: bytes, timeout: float
) -> subprocess.CompletedProcess[bytes]:
    """The only place this file starts another program — the mirror of `open_url`.

    Same reason too: every test replaces this one function, so "no curl was
    spawned" is a fact about the run rather than a claim about the code path.
    """
    return subprocess.run(
        argv, input=body, capture_output=True, timeout=timeout, check=False
    )


def curl_argv(url: str) -> list[str]:
    """The one argv shape: `--data @-` takes the body from stdin, `-w` the status."""
    return [
        CURL,
        "-sS",
        "-X",
        "POST",
        "-H",
        "Content-Type: application/json",
        "--data",
        "@-",
        "-w",
        _STATUS_FORMAT,
        url,
    ]


def curl_post(url: str, body: str, *, timeout: float = WEBHOOK_TIMEOUT) -> Reply:
    """POST one JSON body as the system `curl` and hand back its answer.

    Nothing in the failure messages names the URL, and none of them quotes curl's
    own stderr: a webhook address carries the token, and curl's complaints repeat
    the host it could not reach.
    """
    try:
        done = run_curl(curl_argv(url), body=body.encode("utf-8"), timeout=timeout)
    except FileNotFoundError as exc:
        raise TransportError(
            f"{CURL} was not found: the webhook post needs the system {CURL}"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise TransportError(f"{CURL} timed out after {timeout:g} s") from exc
    except OSError as exc:
        raise TransportError(
            f"{CURL} could not be started: {exc.strerror or exc}"
        ) from exc
    return _curl_reply(done)


def _curl_reply(done: subprocess.CompletedProcess[bytes]) -> Reply:
    """Split `-w`'s trailing status off stdout: everything before it is the body."""
    text = (done.stdout or b"").decode("utf-8", "replace")
    body, _, code = text.rpartition("\n")
    status = code.strip()
    if not status.isdigit() or int(status) == 0:
        raise TransportError(
            f"{CURL} finished without an HTTP status (curl exit {done.returncode})"
        )
    return Reply(status=int(status), body=body)


# ---------------------------------------------------------------------------
# The recorded run. Shapes copied from the live endpoints' own models
# (`RefreshPlan`, `QueueFetchPlan`, `FetchStatus` in backend/longbox/api), so the
# dry run reads a message built from the same fields the real run will meet.
# ---------------------------------------------------------------------------

RECORDED_HEALTH = {"status": "ok", "gate": "on"}
RECORDED_SESSION = {
    "in_session": True,
    "expires_at": "2026-01-07T11:00:00Z",
    "token": "recorded.token.not-a-secret",
}
RECORDED_REFRESH = {
    "scope": "current",
    "planned_calls": 1,
    "volumes": 12,
    "queued": True,
    "queued_volumes": 3,
    "queue": [
        {"cv_volume_id": 91098, "name": "Batman", "reasons": ["count 4->228"]},
        {"cv_volume_id": 166619, "name": "Nightwing", "reasons": ["count 12->34"]},
        {"cv_volume_id": 796, "name": "Superman", "reasons": ["last issue 5->6"]},
    ],
    "reason": None,
}
RECORDED_QUEUE = {
    "volumes": 3,
    "planned_calls": 4,
    "queued": True,
    "reason": None,
}
RECORDED_RUNNING = {
    "current": {
        "scope": "queue",
        "label": "the queued issue lists",
        "state": "running",
        "total": 3,
        "done": 1,
        "fetched": 4,
        "failed": 0,
        "started_at": "2026-01-07T11:00:05Z",
    },
    "last": None,
}
RECORDED_DONE = {
    "current": None,
    "last": {
        "scope": "queue",
        "label": "the queued issue lists",
        "state": "done",
        "total": 3,
        "done": 3,
        "fetched": 5,
        "failed": 1,
        "started_at": "2026-01-07T11:00:05Z",
        "finished_at": "2026-01-07T11:00:41Z",
    },
}

#: D237: one recorded volume page per volume the recorded refresh queued, in the
#: shape `PageIssue` has (`number` is the field the message reads).
RECORDED_PAGES = {
    91098: {"issues": [{"number": "104"}, {"number": "105"}]},
    166619: {"issues": [{"number": "86"}, {"number": "87"}]},
    796: {"issues": [{"number": "5"}, {"number": "6"}]},
}


class RecordedTransport:
    """The dry run's transport: canned payloads in the real shapes, no socket."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.messages: list[Any] = []
        self._statuses = [RECORDED_RUNNING, RECORDED_DONE]

    def api(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        token: str | None = None,
        timeout: float = STATUS_TIMEOUT,
    ) -> Reply:
        self.calls.append((method, path))
        route = path.split("?")[0]
        if route == "/health":
            return _recorded(RECORDED_HEALTH)
        if route == "/session":
            return _recorded(RECORDED_SESSION)
        if route == "/volumes/refresh":
            return _recorded(RECORDED_REFRESH, status=202)
        if route == "/volumes/queue/fetch":
            return _recorded(RECORDED_QUEUE, status=202)
        if route == "/fetches/status":
            state = (
                self._statuses.pop(0) if len(self._statuses) > 1 else self._statuses[0]
            )
            return _recorded(state)
        if is_page(route):
            return _recorded(RECORDED_PAGES.get(page_volume_id(route), {"issues": []}))
        raise TransportError(f"the recorded transport has no answer for {path}")

    def post_json(
        self, url: str, payload: Any, *, timeout: float = WEBHOOK_TIMEOUT
    ) -> Reply:
        self.messages.append(payload)
        return Reply(status=204, body="")


def _recorded(payload: Mapping[str, Any], *, status: int = 200) -> Reply:
    return Reply(status=status, body=json.dumps(payload))


# ---------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------


def window_open(moment: datetime) -> bool:
    """Is this instant inside Wednesday 12:00-12:29 Europe/Warsaw?

    The conversion is the whole implementation: an aware UTC instant becomes the
    owner's local time through the zone, and CET/CEST follow from the date. 12:29
    is inside, 12:30 is not.
    """
    local = moment.astimezone(LOCAL_ZONE)
    return (
        local.weekday() == WINDOW_WEEKDAY
        and local.hour == WINDOW_HOUR
        and local.minute <= WINDOW_LAST_MINUTE
    )


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    """Everything one run needs, resolved from argv and the environment."""

    origin: str
    secret: str
    webhook: str | None
    ping_only: bool
    dry_run: bool
    #: D238: skip the window guard, nothing else. Only a manual `full` dispatch sets it.
    force: bool
    poll_interval: float
    poll_timeout: float
    now: datetime


def run(
    settings: Settings,
    *,
    transport: Any = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
) -> int:
    """Do the Wednesday errand and answer an exit code."""
    # `--force` bypasses this guard and only this guard (D238): the session, the
    # refresh, the drain, the poll, the page reads and the post are the same run.
    window_exempt = settings.ping_only or settings.dry_run or settings.force
    if not window_exempt and not window_open(settings.now):
        print(
            f"outside the window (Wednesdays 12:00-12:29 {LOCAL_ZONE.key});"
            " nothing sent",
            file=out,
        )
        return 0

    if transport is None:
        transport = (
            RecordedTransport()
            if settings.dry_run
            else UrllibTransport(settings.origin)
        )
    if settings.dry_run:
        sleep = _no_sleep
        out.write("dry run: recorded answers, no request is sent\n")

    try:
        if settings.ping_only:
            # `/health` first: it is the open path, so it is what proves the
            # scale-to-zero machine is awake before a token is asked for.
            health = _health(transport)
            token = _session(transport, settings.secret)
            status, _expired = _poll(
                transport,
                token,
                interval=settings.poll_interval,
                timeout=settings.poll_timeout,
                sleep=sleep,
                clock=clock,
            )
            message = ping_text(settings, health=health, status=status)
        else:
            token = _session(transport, settings.secret)
            refresh = _refresh(transport, token)
            drain = _drain(transport, token)
            # The drain is asynchronous, so the page reads wait for it: what the
            # drain wrote is exactly what the bullets are about (D237).
            _status, expired = _poll(
                transport,
                token,
                interval=settings.poll_interval,
                timeout=settings.poll_timeout,
                sleep=sleep,
                clock=clock,
            )
            message = summary_text(
                settings,
                refresh=refresh,
                drain=drain,
                issues=_newest_issues(transport, token, refresh),
                expired=expired,
            )
    except TransportError as exc:
        print(f"weekly refresh failed: {exc}", file=err)
        return 1

    print(message, file=out)
    if settings.dry_run:
        out.write("dry run: the message above was not posted\n")
        return 0
    if not settings.webhook:
        print(
            f"{WEBHOOK_ENV} is not set: the message was printed, not posted",
            file=err,
        )
        return 0
    try:
        reply = transport.post_json(settings.webhook, webhook_payload(message))
    except TransportError as exc:
        print(f"the message could not be posted: {exc}", file=err)
        return 1
    if reply.status // 100 == 2:
        print(f"posted to webhook: HTTP {reply.status}", file=out)
        return 0
    # `curl_post` reads the status off `-w` and keeps the body, so a 404 from a
    # stale webhook token — or a 403 from Cloudflare's edge (D235) — arrives here
    # as an ordinary `Reply`, and a run that ignored it was green while the phone
    # stayed silent. The URL is never printed: it carries the token. The status
    # and the body's own words are.
    detail = " ".join(reply.body.split())[:300]
    print(
        f"the message could not be posted: HTTP {reply.status} {detail}".rstrip(),
        file=err,
    )
    return 1


def _no_sleep(_seconds: float) -> None:
    """A dry run has no seconds: its recorded job finishes on the next read."""


def _health(transport: Any) -> dict[str, Any]:
    """GET /health: open, and honest about whether the gate is on."""
    reply = transport.api("GET", "/health", timeout=COLD_START_TIMEOUT)
    return _object(reply, "GET /health")


def _session(transport: Any, secret: str) -> str:
    """POST /session: the secret in, one month's token out."""
    reply = transport.api(
        "POST", "/session", body={"secret": secret}, timeout=COLD_START_TIMEOUT
    )
    state = reply.payload()
    token = state.get("token") if isinstance(state, dict) else None
    if not isinstance(token, str) or not token:
        raise TransportError(
            f"POST /session answered {reply.status} without a token: {reply.body[:200]}"
        )
    return token


def _refresh(transport: Any, token: str) -> dict[str, Any]:
    """POST /volumes/refresh?only=current: the plan, or the refusal."""
    reply = transport.api(
        "POST", "/volumes/refresh?only=current", token=token, timeout=API_TIMEOUT
    )
    return _object(reply, "POST /volumes/refresh")


def _drain(transport: Any, token: str) -> dict[str, Any]:
    """POST /volumes/queue/fetch?only=current&notify=true: the drain, or the refusal.

    `notify=true` opts the scheduled drain into recording the new-issue event
    and dispatching Web Push; manual page fetches leave it off.
    """
    reply = transport.api(
        "POST",
        "/volumes/queue/fetch?only=current&notify=true",
        token=token,
        timeout=API_TIMEOUT,
    )
    return _object(reply, "POST /volumes/queue/fetch")


def _poll(
    transport: Any,
    token: str,
    *,
    interval: float,
    timeout: float,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> tuple[dict[str, Any], bool]:
    """Read /fetches/status until no job is running, or the deadline passes.

    The second value says the deadline won, which the message says out loud
    rather than reporting a half-finished pass as the finished one.
    """
    deadline = clock() + timeout
    while True:
        reply = transport.api(
            "GET", "/fetches/status", token=token, timeout=STATUS_TIMEOUT
        )
        state = _object(reply, "GET /fetches/status")
        if state.get("current") is None:
            return state, False
        if clock() >= deadline:
            return state, True
        sleep(interval)


def _object(reply: Reply, what: str) -> dict[str, Any]:
    """A JSON object, or a refusal that carries the server's own words."""
    if not 200 <= reply.status < 300:
        raise TransportError(f"{what} answered {reply.status}: {reply.body[:300]}")
    payload = reply.payload()
    if not isinstance(payload, dict):
        raise TransportError(f"{what} answered {reply.status} with {type(payload)}")
    return payload


# ---------------------------------------------------------------------------
# The newest issue of a queued volume (D237). One page read per volume, after the
# drain: `GET /volumes/{id}/page` is a local database read behind the same token,
# so a dozen of them cost no ComicVine call at all.
# ---------------------------------------------------------------------------


def page_path(cv_volume_id: int) -> str:
    """The one page route: `GET /volumes/{cv_volume_id}/page`."""
    return f"/volumes/{cv_volume_id}/page"


def is_page(route: str) -> bool:
    """Is this path a volume page? `/volumes/12/page`, and nothing else."""
    return route.startswith("/volumes/") and route.endswith("/page")


def page_volume_id(route: str) -> int | None:
    """The volume a page path names, or None when the path is not a page."""
    parts = route.split("/")
    if len(parts) != 4 or not is_page(route):
        return None
    try:
        return int(parts[2])
    except ValueError:
        return None


def newest_number(issues: list[Any]) -> str | None:
    """The numerically newest `number` on a page, by the page's own sort.

    `issue_number` is a string (`23.1`, `616a`), never parsed as a number for
    identity — but "newest" is a numeric question, so the sort key is the leading
    digits and then the number itself, which is what the page query orders by.
    An unnumbered issue (`[nn]`) sorts below every numbered one, so a run of
    40 issues ending in a marker still names #40.
    """
    best: tuple[int, str] | None = None
    number_best: str | None = None
    for issue in issues:
        if not isinstance(issue, Mapping):
            continue
        number = issue.get("number")
        if not isinstance(number, str) or not number.strip():
            continue
        text = number.strip()
        match = NUMBER_PREFIX.match(text)
        key = (int(match.group(1)) if match else -1, text.lower())
        if best is None or key > best:
            best, number_best = key, text
    return number_best


def _latest_issue_number(transport: Any, token: str, cv_volume_id: int) -> str | None:
    """Read one volume's page and answer its newest issue number, or None.

    A page that cannot be read is not a reason to lose the volume from the
    message: the bullet falls back to the bare name.
    """
    try:
        reply = transport.api(
            "GET", page_path(cv_volume_id), token=token, timeout=STATUS_TIMEOUT
        )
        state = _object(reply, f"GET {page_path(cv_volume_id)}")
    except TransportError:
        return None
    issues = state.get("issues")
    return newest_number(issues) if isinstance(issues, list) else None


def _queued_volume(item: Any) -> tuple[int, str] | None:
    """A queue entry the API's `QueuedVolume` model could have produced (D243).

    A mapping with an integer `cv_volume_id` (never a bool) and a non-blank
    string `name`; anything else is malformed and cannot name a volume, read a
    page, or make a bullet.
    """
    if not isinstance(item, Mapping):
        return None
    volume_id = item.get("cv_volume_id")
    if isinstance(volume_id, bool) or not isinstance(volume_id, int):
        return None
    name = item.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    return volume_id, name


def _newest_issues(
    transport: Any, token: str, refresh: Mapping[str, Any]
) -> dict[int, str | None]:
    """One page read per queued volume, keyed by the volume's own id.

    A refused refresh queued nothing, so there is nothing to read. Malformed
    queue entries are skipped before any read (D243).
    """
    numbers: dict[int, str | None] = {}
    if refresh.get("reason"):
        return numbers
    for item in refresh.get("queue") or []:
        entry = _queued_volume(item)
        if entry is None:
            continue
        volume_id, _name = entry
        numbers[volume_id] = _latest_issue_number(transport, token, volume_id)
    return numbers


# ---------------------------------------------------------------------------
# The message
# ---------------------------------------------------------------------------


def webhook_payload(message: str) -> dict[str, Any]:
    """The webhook body: the message, and the permission Discord needs to ping.

    Two keys, never one: the content is what a person reads, and without
    ``allowed_mentions`` any ``@here`` in it is inert text (D236). Sending the
    permission on every message is harmless — a message with no mention in it
    mentions nobody.
    """
    return {"content": message, "allowed_mentions": ALLOWED_MENTIONS}


def _mention(line: str) -> str:
    """Open the message with the ping. Inside the first line, so `_fit` counts it."""
    return f"{MENTION}{line}"


def _header(settings: Settings, what: str) -> str:
    local = settings.now.astimezone(LOCAL_ZONE)
    return f"Longbox {what} — {local.strftime('%a %d %b %Y %H:%M %Z')}"


def _title(*, news: bool) -> str:
    """The headline: the owner's "New Comic Day" line when there is news.

    The mention rides inside it, so `_fit` counts it and the phone shows the ping
    before it shows anything else (D236). A quiet Wednesday, a queue with no valid
    volume bullet, and a refusal get the plain headline and no mention at all
    (D241).
    """
    return f"# {NEWS_TITLE} {MENTION.strip()}" if news else f"# {QUIET_TITLE}"


def _date_line(settings: Settings) -> str:
    """The run's own instant on the owner's clock, in CET or CEST as the date says."""
    local = settings.now.astimezone(LOCAL_ZONE)
    return f"## {local.strftime('%a %d %b %Y %H:%M %Z')}"


def _reason(plan: Mapping[str, Any]) -> str | None:
    """The API's refusal, word for word, or None when it planned anything."""
    reason = plan.get("reason")
    return str(reason) if reason else None


def _bullets(
    refresh: Mapping[str, Any], issues: Mapping[int, str | None]
) -> list[str]:
    """One bullet per valid queued volume: its name, and newest issue when known."""
    bullets: list[str] = []
    for item in refresh.get("queue") or []:
        entry = _queued_volume(item)
        if entry is None:
            continue
        volume_id, name = entry
        number = issues.get(volume_id)
        bullets.append(f"- {name} #{number}" if number else f"- {name}")
    return bullets


def _footer(refresh: Mapping[str, Any], drain: Mapping[str, Any]) -> str:
    """What the run planned: the volumes walked, and the calls refresh plus drain."""
    volumes = refresh.get("volumes") or 0
    calls = (refresh.get("planned_calls") or 0) + (drain.get("planned_calls") or 0)
    return (
        f"Refreshed {volumes} ongoing volume{'' if volumes == 1 else 's'},"
        f" used {calls} API call{'' if calls == 1 else 's'}."
    )


def _job_line(status: Mapping[str, Any], *, expired: bool, timeout: float) -> str:
    """The last finished job's counts — or the running one, and that it is running."""
    running = status.get("current")
    if isinstance(running, dict):
        steps = f"{running.get('done')}/{running.get('total')}"
        if not expired:
            return f'Running now: "{running.get("label")}" ({steps} steps)'
        return (
            f'Last job: "{running.get("label")}" still running after'
            f" {int(timeout)} s ({steps} steps)"
        )
    last = status.get("last")
    if not isinstance(last, dict):
        return "Last job: none recorded yet"
    stem = (
        f'Last job: "{last.get("label")}" — fetched {last.get("fetched") or 0},'
        f" failed {last.get('failed') or 0}"
    )
    if last.get("state") == "failed" and last.get("reason"):
        return f"{stem} ({last['reason']})"
    if last.get("total"):
        return f"{stem}, {last.get('done') or 0}/{last['total']} steps"
    return stem


def summary_text(
    settings: Settings,
    *,
    refresh: Mapping[str, Any],
    drain: Mapping[str, Any],
    issues: Mapping[int, str | None],
    expired: bool = False,
) -> str:
    """The one message: a headline, the date, what is new, and what the run cost.

    Three bodies and one footer (D237): a refused refresh puts the API's reason
    where the bullets would be, a queue names one volume and its newest issue per
    line, and a Wednesday with nothing queued says so. The footer is the same in
    all three, because the run refreshed the ongoing volumes either way.

    `expired` adds one line and nothing else: a drain that outlived the poll
    deadline is never reported as finished, so the message says it is still going
    and the bullets are what the drain has written so far.

    The mention follows actual bullets (D241): the news title and ``@here`` appear
    only when the run did not refuse and built at least one volume bullet.
    """
    refusal = _reason(refresh)
    bullets = _bullets(refresh, issues) if refusal is None else []
    lines = [
        _title(news=refusal is None and bool(bullets)),
        _date_line(settings),
        "",
    ]
    if refusal is not None:
        lines.append(refusal)
    else:
        lines.extend(bullets if bullets else [QUIET_SENTENCE])
    # A refused drain with a queued refresh still has the API's answer to print:
    # it is the difference between "pulled nothing" and "wanted to and could not".
    drain_refusal = _reason(drain)
    if drain_refusal is not None and drain_refusal != refusal:
        lines.append(drain_refusal)
    if expired:
        lines.append(f"The drain is still running after {int(settings.poll_timeout)} s.")
    lines.extend(["", _footer(refresh, drain)])
    return _fit(lines)


def ping_text(
    settings: Settings, *, health: Mapping[str, Any], status: Mapping[str, Any]
) -> str:
    """`--ping-only`'s message: the machine answered, and what it last did.

    Always the ping: this mode exists to be run by hand, and a ping the owner
    cannot hear is not a check of anything (D236).
    """
    gate = health.get("gate")
    lines = [
        _mention(_header(settings, "weekly ping")),
        f"API: {health.get('status') or 'no status'} (gate {gate or 'unknown'})",
        _job_line(status, expired=False, timeout=settings.poll_timeout),
    ]
    return _fit(lines)


def _fit(lines: list[str]) -> str:
    """One message under Discord's ceiling, whole lines where possible."""
    text = "\n".join(lines)
    if len(text) <= MESSAGE_LIMIT:
        return text
    return text[: MESSAGE_LIMIT - 1].rstrip() + "…"


# ---------------------------------------------------------------------------
# The command line
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="weekly_refresh",
        description=(
            "Refresh the ongoing volumes and send one notification."
            " Runs only on Wednesdays 12:00-12:29 Europe/Warsaw unless a mode"
            " (--ping-only, --dry-run, --force) says otherwise."
        ),
    )
    parser.add_argument(
        "--api-origin",
        default=None,
        help=f"API base URL (default ${API_ORIGIN_ENV} or {DEFAULT_ORIGIN})",
    )
    parser.add_argument(
        "--webhook-url",
        default=None,
        help=f"where the summary message is POSTed (default ${WEBHOOK_ENV})",
    )
    parser.add_argument(
        "--session-secret",
        default=None,
        help=f"the access gate's secret (prefer ${SECRET_ENV})",
    )
    parser.add_argument(
        "--ping-only",
        action="store_true",
        help="wake the machine and read the status: no refresh, no ComicVine call",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="replay recorded answers and print the message; never opens a socket",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "run the real errand outside the Wednesday window: bypasses the window"
            " guard and nothing else"
        ),
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL,
        help=f"seconds between /fetches/status reads (default {DEFAULT_POLL_INTERVAL})",
    )
    parser.add_argument(
        "--poll-timeout",
        type=float,
        default=DEFAULT_POLL_TIMEOUT,
        help=f"seconds to wait for the drain (default {DEFAULT_POLL_TIMEOUT})",
    )
    return parser


def resolve(
    args: argparse.Namespace, env: Mapping[str, str], *, now: datetime
) -> Settings:
    """argv over the environment over the defaults — the order the help states."""
    origin = (args.api_origin or env.get(API_ORIGIN_ENV) or DEFAULT_ORIGIN).strip()
    dirty = (args.session_secret or env.get(SECRET_ENV) or "").strip()
    webhook = (args.webhook_url or env.get(WEBHOOK_ENV) or "").strip() or None
    interval = DRY_RUN_POLL_INTERVAL if args.dry_run else args.poll_interval
    return Settings(
        origin=origin,
        secret=dirty,
        webhook=webhook,
        ping_only=args.ping_only,
        dry_run=args.dry_run,
        force=args.force,
        poll_interval=interval,
        poll_timeout=args.poll_timeout,
        now=now,
    )


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    transport: Any = None,
    now: datetime | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
) -> int:
    """Parse, resolve, run. Every side effect is a parameter so a test can hold it."""
    args = build_parser().parse_args(argv)
    settings = resolve(
        args,
        os.environ if env is None else env,
        now=datetime.now(UTC) if now is None else now,
    )
    if args.session_secret:
        print(SECRET_ARGV_WARNING, file=err)
    if not settings.dry_run and not settings.secret:
        print(f"{SECRET_ENV} is not set: nothing can be refreshed", file=err)
        return 2
    if not settings.dry_run and settings.poll_interval <= 0:
        print("--poll-interval must be greater than zero", file=err)
        return 2
    if settings.poll_timeout <= 0:
        print("--poll-timeout must be greater than zero", file=err)
        return 2
    return run(
        settings, transport=transport, sleep=sleep, clock=clock, out=out, err=err
    )


if __name__ == "__main__":
    sys.exit(main())
