"""R7: Web Push, server side — subscriptions, dispatch, isolation, VAPID key.

The done-check, with a fake sender (no real network in any test):

1. subscribe stores a row; unsubscribe deletes exactly that row and only that
   row (function level and through the API routes);
2. recording a notification_event dispatches exactly one push per active
   subscription, after the event transaction commits, with the event's
   volume/issue context in the payload — driven through the real
   `store_issues` path, not just the dispatch function;
3. a sender failure (exception or 5xx) does not fail the event insert or the
   refresh request — the event is still recorded;
4. a 404/410 push-service answer prunes that subscription row;
5. the VAPID public key is served to an authenticated caller (401 without one);
6. no push HTTP call happens inside the database transaction — the fake
   samples the connection's transaction status at every send and probes the
   event row from a second connection, and the deferred path proves no send
   happens before the caller's commit.

Red-first: with the `dispatch_after_commit` hook removed from `store_issues`,
the dispatch test in this file fails; the byte-exact restore re-runs green.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any
from urllib.parse import quote

import httpx
import psycopg
import pytest
from psycopg.pq import TransactionStatus
from support import SECRET, database_url

import longbox.push as push_module
from longbox.api import session
from longbox.api.routers import volume_fetch as fetch_routes
from longbox.comicvine.client import (
    ComicVineIssue,
    RecordedTransport,
)
from longbox.comicvine.store import store_issues
from longbox.matching import pairing
from longbox.push import (
    PRIVATE_KEY_ENV,
    PUBLIC_KEY_ENV,
    PushDeliveryError,
    PushSubscription,
    SubscriptionGone,
    SubscriptionWrite,
    WebPushSender,
    configured_public_key,
    load_subscriptions,
    subscribe,
)

#: The conftest server fixture reads these: the gate on, and a known test
#: public key (the real one from `.env` is overridden; the private key is
#: removed so the answer cannot be a derived one).
SERVER_SECRET = SECRET

#: A synthetic test keypair's public half. Test-only material; the real
#: keypair lives in the gitignored `.env` and never appears in this repo.
TEST_PUBLIC_KEY = (
    "BNXNPHGpUuaI64-YyfEZEk0re23Z4HHijI9xt2lUZEwp2niIeq0ryxGj9ElymF87j3cKhzxOhUA9DtA6xKMeMQc"
)

SERVER_ENV = {
    PUBLIC_KEY_ENV: TEST_PUBLIC_KEY,
    PRIVATE_KEY_ENV: None,
}

VOLUME = 993_990_001
SERIES_NAME = "Synthetic Push Weekly"
FAKE_GCD_SERIES = 993_970

ISSUE_A = 993_990_101
ISSUE_B = 993_990_102
ISSUE_C = 993_990_103

#: R10: synthetic allowlisted covers; the push payload carries the proxied URL.
COVER_A = "https://comicvine.gamespot.com/a/uploads/scale_small/993_990_101.jpg"
COVER_B = "https://comicvine.gamespot.com/a/uploads/scale_small/993_990_102.jpg"
API_ORIGIN = "https://api.example.test"

ENDPOINT_A = "https://push.example.test/sub/a"
ENDPOINT_B = "https://push.example.test/sub/b"
ENDPOINT_C = "https://push.example.test/sub/c"

SYNTH_ENDPOINTS = (ENDPOINT_A, ENDPOINT_B, ENDPOINT_C)


def write(endpoint: str, marker: str = "1") -> SubscriptionWrite:
    return SubscriptionWrite(
        endpoint=endpoint, keys={"p256dh": f"BP{marker}", "auth": f"auth{marker}"}
    )


def cleanup_all(conn: psycopg.Connection) -> None:
    """Remove every synthetic row this module owns."""
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "delete from push_subscription where endpoint = any(%s)",
            (list(SYNTH_ENDPOINTS),),
        )
        cur.execute("delete from notification_event where cv_volume_id = %s", (VOLUME,))
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in "
            "(select id from canonical_issue where cv_issue_id = any(%s))",
            ([ISSUE_A, ISSUE_B, ISSUE_C],),
        )
        cur.execute(
            "delete from canonical_issue where cv_issue_id = any(%s)",
            ([ISSUE_A, ISSUE_B, ISSUE_C],),
        )
        cur.execute("delete from cv.issue_status where cv_volume_id = %s", (VOLUME,))
        cur.execute("delete from cv.issue where cv_volume_id = %s", (VOLUME,))
        cur.execute("delete from volume_pairing where cv_volume_id = %s", (VOLUME,))
        cur.execute("delete from canonical_series where cv_volume_id = %s", (VOLUME,))
        cur.execute("delete from cv.volume where cv_volume_id = %s", (VOLUME,))
        cur.execute("delete from cv.catalog_volume where cv_volume_id = %s", (VOLUME,))
    conn.commit()


def cleanup_dynamic(conn: psycopg.Connection) -> None:
    """Remove the per-test rows while keeping the seeded volume."""
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "delete from push_subscription where endpoint = any(%s)",
            (list(SYNTH_ENDPOINTS),),
        )
        cur.execute("delete from notification_event where cv_volume_id = %s", (VOLUME,))
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in "
            "(select id from canonical_issue where cv_issue_id = any(%s))",
            ([ISSUE_A, ISSUE_B, ISSUE_C],),
        )
        cur.execute(
            "delete from canonical_issue where cv_issue_id = any(%s)",
            ([ISSUE_A, ISSUE_B, ISSUE_C],),
        )
        cur.execute("delete from cv.issue_status where cv_volume_id = %s", (VOLUME,))
        cur.execute("delete from cv.issue where cv_volume_id = %s", (VOLUME,))
        cur.execute("delete from volume_pairing where cv_volume_id = %s", (VOLUME,))
    conn.commit()


def seed_volume(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "insert into cv.volume "
            "(cv_volume_id, name, cv_publisher_id, publisher_name, count_of_issues) "
            "values (%s, %s, %s, %s, 3)",
            (VOLUME, SERIES_NAME, 993_900, "Synthetic House"),
        )
        cur.execute(
            "insert into canonical_series (cv_volume_id, name) values (%s, %s)",
            (VOLUME, SERIES_NAME),
        )
    conn.commit()


@pytest.fixture(scope="module")
def db() -> Iterator[psycopg.Connection]:
    with psycopg.connect(database_url()) as conn:
        cleanup_all(conn)
        seed_volume(conn)
        try:
            yield conn
        finally:
            cleanup_all(conn)


@pytest.fixture(autouse=True)
def reset_synthetic_state(db: psycopg.Connection) -> Iterator[None]:
    cleanup_dynamic(db)
    yield
    cleanup_dynamic(db)


@pytest.fixture(autouse=True)
def zero_comicvine_calls() -> Iterator[None]:
    """Recorded transports and fakes only: cv.request_log never moves."""
    with psycopg.connect(database_url()) as check, check.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        before = int(cur.fetchone()[0])
    yield
    with psycopg.connect(database_url()) as check, check.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        after = int(cur.fetchone()[0])
    assert after == before, "a push test moved cv.request_log"


def cv_issue(
    issue_id: int, number: str, cover_url: str | None = None
) -> ComicVineIssue:
    return ComicVineIssue(
        cv_issue_id=issue_id,
        cv_volume_id=VOLUME,
        issue_number=number,
        cover_date="2027-01-01",
        store_date="2026-12-01",
        issue_name=f"Synthetic {number}",
        cover_url=cover_url,
    )


def issue_page(rows: list[tuple[int, str]]) -> dict[str, Any]:
    return {
        "status_code": 1,
        "error": "OK",
        "limit": 100,
        "offset": 0,
        "number_of_page_results": len(rows),
        "number_of_total_results": len(rows),
        "results": [
            {
                "id": issue_id,
                "issue_number": number,
                "cover_date": "2027-01-01",
                "store_date": "2026-12-01",
                "name": f"Synthetic {number}",
                "image": {"super_url": f"https://example.test/{issue_id}.jpg"},
            }
            for issue_id, number in rows
        ],
    }


def event_rows(conn: psycopg.Connection) -> list[tuple[Any, ...]]:
    with conn.cursor() as cur:
        cur.execute(
            "select id, kind, cv_volume_id, newest_cv_issue_id, payload "
            "from notification_event where cv_volume_id = %s order by id",
            (VOLUME,),
        )
        return list(cur.fetchall())


def subscription_endpoints(conn: psycopg.Connection) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            "select endpoint from push_subscription where endpoint = any(%s) "
            "order by endpoint",
            (list(SYNTH_ENDPOINTS),),
        )
        return [row[0] for row in cur.fetchall()]


class FakeSender:
    """The fake push sender: records every send, fails on demand.

    Each call samples the dispatching connection's transaction status (proving
    no send runs inside an open transaction) and probes the event row from a
    SECOND connection (proving the event was already committed — read
    committed — before the push fired).
    """

    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn
        self.calls: list[dict[str, Any]] = []
        self.failures: dict[str, Exception] = {}

    def send(self, subscription: PushSubscription, payload: dict[str, Any]) -> None:
        event_id = payload.get("data", {}).get("event_id")
        visible = None
        if event_id is not None:
            with psycopg.connect(database_url()) as probe, probe.cursor() as cur:
                cur.execute(
                    "select 1 from notification_event where id = %s", (event_id,)
                )
                visible = cur.fetchone() is not None
        self.calls.append(
            {
                "endpoint": subscription.endpoint,
                "payload": payload,
                "idle": self._conn.info.transaction_status == TransactionStatus.IDLE,
                "event_visible": visible,
            }
        )
        failure = self.failures.get(subscription.endpoint)
        if failure is not None:
            raise failure


@pytest.fixture
def fake_sender(db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch) -> FakeSender:
    """Inject the fake into the store_issues hook's sender resolution."""
    fake = FakeSender(db)
    monkeypatch.setattr(push_module, "_sender_override", fake)
    return fake


def test_subscribe_stores_a_row_and_a_resubscribe_updates_it(
    db: psycopg.Connection,
) -> None:
    stored = subscribe(db, write(ENDPOINT_A))
    assert stored.endpoint == ENDPOINT_A
    assert subscription_endpoints(db) == [ENDPOINT_A]

    again = subscribe(db, write(ENDPOINT_A, marker="2"))
    assert again.id == stored.id, "a re-subscribe must update the one row"
    rows = load_subscriptions(db)
    assert [row.endpoint for row in rows] == [ENDPOINT_A]
    assert rows[0].p256dh == "BP2"
    assert rows[0].auth == "auth2"


def test_the_subscribe_route_stores_a_row_and_validates(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    response = client.post(
        "/push/subscribe",
        json={"endpoint": ENDPOINT_A, "keys": {"p256dh": "BP1", "auth": "auth1"}},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["endpoint"] == ENDPOINT_A
    assert body["p256dh"] == "BP1"
    assert body["auth"] == "auth1"
    assert body["id"] > 0
    assert subscription_endpoints(db) == [ENDPOINT_A]

    for invalid in (
        {"endpoint": "http://insecure.example.test/x", "keys": {"p256dh": "B", "auth": "a"}},
        {"endpoint": ENDPOINT_B, "keys": {"p256dh": "", "auth": "a"}},
        {"endpoint": ENDPOINT_B, "keys": {"p256dh": "B"}},
        {"keys": {"p256dh": "B", "auth": "a"}},
    ):
        refused = client.post("/push/subscribe", json=invalid)
        assert refused.status_code == 422, (invalid, refused.text)
    assert subscription_endpoints(db) == [ENDPOINT_A]


def test_unsubscribe_deletes_exactly_that_row_and_only_that_row(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    for endpoint in (ENDPOINT_A, ENDPOINT_B):
        response = client.post(
            "/push/subscribe",
            json={"endpoint": endpoint, "keys": {"p256dh": "BP1", "auth": "auth1"}},
        )
        assert response.status_code == 200, response.text
    assert subscription_endpoints(db) == [ENDPOINT_A, ENDPOINT_B]

    removed = client.post("/push/unsubscribe", json={"endpoint": ENDPOINT_A})
    assert removed.status_code == 200, removed.text
    assert removed.json() == {"unsubscribed": True}
    assert subscription_endpoints(db) == [ENDPOINT_B], "only that row may go"

    again = client.post("/push/unsubscribe", json={"endpoint": ENDPOINT_A})
    assert again.status_code == 200
    assert again.json() == {"unsubscribed": False}
    assert subscription_endpoints(db) == [ENDPOINT_B]

    removed_b = client.post("/push/unsubscribe", json={"endpoint": ENDPOINT_B})
    assert removed_b.json() == {"unsubscribed": True}
    assert subscription_endpoints(db) == []


def test_recording_an_event_dispatches_one_push_per_subscription_after_commit(
    db: psycopg.Connection,
    fake_sender: FakeSender,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Done-check 2 and 6, direct path: the event transaction is the real one.

    `store_issues` runs on an idle connection, so its transaction block is the
    real transaction: the hook dispatches immediately after that commit. Every
    send must see an idle connection and an event row already visible from a
    second connection. R10: the title leads with the volume and first issue,
    the body says how many issues arrived, and the cover is the proxied absolute
    URL of the first issue named in the title.
    """
    subscribe(db, write(ENDPOINT_A))
    subscribe(db, write(ENDPOINT_B))
    db.rollback()  # idle: the next transaction block is the real one
    monkeypatch.setenv("LONGBOX_API_ORIGIN", API_ORIGIN)

    summary = store_issues(
        db,
        [
            cv_issue(ISSUE_A, "1", cover_url=COVER_A),
            cv_issue(ISSUE_B, "2", cover_url=COVER_B),
        ],
        FAKE_GCD_SERIES,
    )
    assert summary.new_issues == 2

    rows = event_rows(db)
    assert len(rows) == 1
    event_id, kind, volume, newest, payload = rows[0]

    assert len(fake_sender.calls) == 2, fake_sender.calls
    assert {call["endpoint"] for call in fake_sender.calls} == {ENDPOINT_A, ENDPOINT_B}
    for call in fake_sender.calls:
        assert call["idle"] is True, "a push ran inside an open transaction"
        assert call["event_visible"] is True, "the push fired before the commit"
        data = call["payload"]["data"]
        assert data["event_id"] == event_id
        assert data["kind"] == "new_issues"
        assert data["cv_volume_id"] == VOLUME
        assert data["volume_name"] == SERIES_NAME
        assert data["new_issues"] == [
            {"cv_issue_id": ISSUE_A, "issue_number": "1"},
            {"cv_issue_id": ISSUE_B, "issue_number": "2"},
        ]
        assert data["url"] == f"/#/volumes/{VOLUME}"
        assert call["payload"]["title"] == f"{SERIES_NAME} #1 +1 more"
        assert call["payload"]["body"] == "2 new issues available"
        assert data["cover_url"] == (
            f"{API_ORIGIN}/covers?src={quote(COVER_A, safe='')}"
        )
        # The push carries the stored event's own context, not a re-derivation.
        assert data["new_issues"] == payload["new_issues"]
        assert newest == ISSUE_B


def test_the_dispatch_waits_for_the_callers_commit(
    db: psycopg.Connection, fake_sender: FakeSender
) -> None:
    """Done-check 6, deferred path: the API routes commit after store_issues.

    With the connection already inside a transaction (the route's reads opened
    it), the event block is a savepoint: the hook must defer, no send may
    happen while the transaction is open, and the caller's commit must release
    exactly one push per subscription.
    """
    subscribe(db, write(ENDPOINT_A))
    subscribe(db, write(ENDPOINT_B))

    db.execute("select 1")  # the route's reads: a transaction is now open
    assert db.info.transaction_status == TransactionStatus.INTRANS

    summary = store_issues(db, [cv_issue(ISSUE_A, "1")], FAKE_GCD_SERIES)
    assert summary.new_issues == 1
    assert fake_sender.calls == [], "a push fired inside the open transaction"

    db.commit()  # the route's own commit
    assert len(fake_sender.calls) == 2
    for call in fake_sender.calls:
        assert call["idle"] is True
        assert call["event_visible"] is True
        assert call["payload"]["title"] == f"{SERIES_NAME} #1"
        assert call["payload"]["body"] == "New issue available"
        assert "cover_url" not in call["payload"]["data"]


def test_a_rolled_back_event_dispatches_nothing(
    db: psycopg.Connection, fake_sender: FakeSender
) -> None:
    """A deferred dispatch dies with its transaction: no push, ever."""
    subscribe(db, write(ENDPOINT_A))
    db.execute("select 1")
    store_issues(db, [cv_issue(ISSUE_A, "1")], FAKE_GCD_SERIES)
    assert fake_sender.calls == []

    db.rollback()
    assert fake_sender.calls == []
    db.commit()  # a later, unrelated commit must not release it either
    assert fake_sender.calls == []
    assert event_rows(db) == []


def test_a_sender_failure_does_not_fail_the_event_insert(
    db: psycopg.Connection, fake_sender: FakeSender
) -> None:
    """Done-check 3, function level: exception and 5xx both stay isolated."""
    subscribe(db, write(ENDPOINT_A))
    subscribe(db, write(ENDPOINT_B))
    subscribe(db, write(ENDPOINT_C))
    fake_sender.failures[ENDPOINT_A] = RuntimeError("socket exploded")
    fake_sender.failures[ENDPOINT_B] = PushDeliveryError("the push service answered 500")
    db.rollback()

    summary = store_issues(db, [cv_issue(ISSUE_A, "1")], FAKE_GCD_SERIES)
    assert summary.new_issues == 1
    assert len(event_rows(db)) == 1, "the event must still be recorded"
    assert len(fake_sender.calls) == 3, "every subscription was attempted"
    # The healthy subscription still got its push; the failures did not stop it.
    assert subscription_endpoints(db) == [ENDPOINT_A, ENDPOINT_B, ENDPOINT_C]


def test_a_sender_failure_does_not_fail_the_refresh_request(
    db: psycopg.Connection, fake_sender: FakeSender, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Done-check 3, route level: the refresh request answers and the event lands.

    Mirrors D120's route-level pattern: the real `request_volume_issues`
    handler, a recorded issue-list page, the pairing stub — and a push sender
    that fails. The request must still answer queued, the issues and the event
    must still be stored.
    """
    subscribe(db, write(ENDPOINT_A))
    fake_sender.failures[ENDPOINT_A] = RuntimeError("socket exploded")

    pairs: list[int] = []

    def stub(conn: psycopg.Connection, cv_volume_id: int) -> pairing.Pairing:
        pairs.append(cv_volume_id)
        return pairing.Pairing(pairing.DECISION_NO_ISSUES, False)

    monkeypatch.setattr(pairing, "pair_after_fetch", stub)
    monkeypatch.setenv("COMICVINE_API_KEY", "r7-test")
    transport = RecordedTransport([issue_page([(ISSUE_A, "1"), (ISSUE_B, "2")])])

    result = fetch_routes.request_volume_issues(VOLUME, db, transport, notify=True)
    assert result.queued is True, result.reason
    assert pairs == [VOLUME]
    assert len(fake_sender.calls) == 1, "the failing push was attempted"
    assert len(event_rows(db)) == 1, "the event is still recorded"
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_volume_id = %s", (VOLUME,)
        )
        assert cur.fetchone()[0] == 2, "the issues are still stored"


def test_a_manual_fetch_route_records_no_event_and_sends_no_push(
    db: psycopg.Connection,
    fake_sender: FakeSender,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Manual fetch stores its issues silently; notification is opt-in."""
    subscribe(db, write(ENDPOINT_A))

    def stub(conn: psycopg.Connection, cv_volume_id: int) -> pairing.Pairing:
        return pairing.Pairing(pairing.DECISION_NO_ISSUES, False)

    monkeypatch.setattr(pairing, "pair_after_fetch", stub)
    monkeypatch.setenv("COMICVINE_API_KEY", "r2-test")
    transport = RecordedTransport([issue_page([(ISSUE_A, "1"), (ISSUE_B, "2")])])

    result = fetch_routes.request_volume_issues(VOLUME, db, transport)
    assert result.queued is True, result.reason
    assert event_rows(db) == []
    assert fake_sender.calls == []
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_volume_id = %s", (VOLUME,)
        )
        assert cur.fetchone()[0] == 2, "the issues are still stored"


def test_the_queue_drain_notifies_only_when_requested(
    db: psycopg.Connection,
    fake_sender: FakeSender,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The manual queue drain stays silent; the scheduled drain opts in."""
    from longbox.api import fetch_jobs

    subscribe(db, write(ENDPOINT_A))

    def stub(conn: psycopg.Connection, cv_volume_id: int) -> pairing.Pairing:
        return pairing.Pairing(pairing.DECISION_NO_ISSUES, False)

    monkeypatch.setattr(pairing, "pair_after_fetch", stub)
    transport = RecordedTransport([issue_page([(ISSUE_A, "1")])])
    job = fetch_jobs.FetchJob(scope="queue", label="test queue", total=1)
    reason = fetch_jobs.run_queued_issue_lists(
        job,
        cv_volume_ids=[VOLUME],
        transport=transport,
        api_key=None,
    )
    assert reason is None, reason
    assert event_rows(db) == []
    assert fake_sender.calls == []

    job = fetch_jobs.FetchJob(scope="queue", label="test queue", total=1)
    transport = RecordedTransport([issue_page([(ISSUE_A, "1"), (ISSUE_B, "2")])])
    reason = fetch_jobs.run_queued_issue_lists(
        job,
        cv_volume_ids=[VOLUME],
        transport=transport,
        api_key=None,
        notify=True,
    )
    assert reason is None, reason
    rows = event_rows(db)
    assert len(rows) == 1
    assert rows[0][4]["new_issues"] == [
        {"cv_issue_id": ISSUE_B, "issue_number": "2"}
    ]
    assert len(fake_sender.calls) == 1


def test_build_payload_formats_the_issue_led_wording_and_cover_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R10: issue-first title/body and an absolute proxied cover URL only when
    the stored cover is on the allowlist; the address is a URL, never bytes."""
    payload = {
        "cv_volume_id": VOLUME,
        "volume_name": SERIES_NAME,
        "canonical_series_id": None,
        "new_issues": [
            {"cv_issue_id": ISSUE_A, "issue_number": "714"},
            {"cv_issue_id": ISSUE_B, "issue_number": "715"},
            {"cv_issue_id": ISSUE_C, "issue_number": "716"},
        ],
    }
    event = (7, "new_issues", VOLUME, payload)
    expected_cover = f"{API_ORIGIN}/covers?src={quote(COVER_A, safe='')}"

    monkeypatch.setenv("LONGBOX_API_ORIGIN", f"{API_ORIGIN}/")
    built = push_module.build_payload(event, cover_url=COVER_A)
    assert built["title"] == f"{SERIES_NAME} #714 +2 more"
    assert built["body"] == "3 new issues available"
    assert built["data"]["cover_url"] == expected_cover
    assert isinstance(built["data"]["cover_url"], str)

    monkeypatch.delenv("LONGBOX_API_ORIGIN", raising=False)
    built = push_module.build_payload(event, cover_url=COVER_A)
    assert built["data"]["cover_url"] == (
        f"https://api.example.com/covers?src={quote(COVER_A, safe='')}"
    )

    single = (8, "new_issues", VOLUME, {**payload, "new_issues": payload["new_issues"][:1]})
    built = push_module.build_payload(single, cover_url=None)
    assert built["title"] == f"{SERIES_NAME} #714"
    assert built["body"] == "New issue available"
    assert "cover_url" not in built["data"]

    refused = push_module.build_payload(event, cover_url="https://example.invalid/x.jpg")
    assert "cover_url" not in refused["data"]
    internal = push_module.build_payload(
        event, cover_url="http://127.0.0.1:5432/covers.jpg"
    )
    assert "cover_url" not in internal["data"]

    no_numbers = (9, "new_issues", VOLUME, {**payload, "new_issues": []})
    built = push_module.build_payload(no_numbers)
    assert built["title"] == SERIES_NAME
    assert built["body"] == "New issue available"


def test_a_gone_subscription_is_pruned_and_the_others_still_get_their_push(
    db: psycopg.Connection, fake_sender: FakeSender
) -> None:
    """Done-check 4: 404/410 prunes exactly that row; the rest still send."""
    subscribe(db, write(ENDPOINT_A))
    subscribe(db, write(ENDPOINT_B))
    subscribe(db, write(ENDPOINT_C))
    fake_sender.failures[ENDPOINT_A] = SubscriptionGone(ENDPOINT_A)
    fake_sender.failures[ENDPOINT_C] = SubscriptionGone(ENDPOINT_C)
    db.rollback()

    store_issues(db, [cv_issue(ISSUE_A, "1")], FAKE_GCD_SERIES)

    assert len(fake_sender.calls) == 3, "every subscription was attempted"
    assert subscription_endpoints(db) == [ENDPOINT_B], "only the dead rows go"
    assert len(event_rows(db)) == 1


def test_the_webpush_sender_maps_status_codes_and_signs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real sender's contract, with pywebpush itself faked (no network).

    404/410 become SubscriptionGone (the dispatch prunes), anything else
    becomes PushDeliveryError (the row stays), and the call carries the
    subscription shape, the JSON payload, and the VAPID claims.
    """
    import base64
    from datetime import UTC, datetime

    import pywebpush
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid

    vapid = Vapid()
    vapid.generate_keys()
    private = base64.urlsafe_b64encode(
        vapid.private_key.private_bytes(
            serialization.Encoding.DER,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    ).decode()
    sender = WebPushSender.from_env(
        {PRIVATE_KEY_ENV: private, "LONGBOX_VAPID_SUBJECT": "mailto:r7@example.test"}
    )
    assert sender is not None
    assert WebPushSender.from_env({}) is None

    sub = PushSubscription(
        id=1,
        endpoint=ENDPOINT_A,
        p256dh="BP1",
        auth="auth1",
        created_at=datetime.now(UTC),
    )
    payload = {"title": "t", "body": "b", "data": {"event_id": 1}}

    calls: list[dict[str, Any]] = []

    class FakeResponse:
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code
            self.text = ""

    def fake_webpush(**kwargs: Any) -> Any:
        calls.append(kwargs)
        raise pywebpush.WebPushException("nope", response=FakeResponse(410))

    monkeypatch.setattr(pywebpush, "webpush", fake_webpush)
    with pytest.raises(SubscriptionGone):
        sender.send(sub, payload)

    def fake_500(**kwargs: Any) -> Any:
        raise pywebpush.WebPushException("nope", response=FakeResponse(500))

    monkeypatch.setattr(pywebpush, "webpush", fake_500)
    with pytest.raises(PushDeliveryError):
        sender.send(sub, payload)

    def fake_404(**kwargs: Any) -> Any:
        raise pywebpush.WebPushException("nope", response=FakeResponse(404))

    monkeypatch.setattr(pywebpush, "webpush", fake_404)
    with pytest.raises(SubscriptionGone):
        sender.send(sub, payload)

    def fake_ok(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return None

    monkeypatch.setattr(pywebpush, "webpush", fake_ok)
    sender.send(sub, payload)
    sent = calls[-1]
    assert sent["subscription_info"] == {
        "endpoint": ENDPOINT_A,
        "keys": {"p256dh": "BP1", "auth": "auth1"},
    }
    assert json.loads(sent["data"]) == payload
    assert sent["vapid_claims"] == {"sub": "mailto:r7@example.test"}


def test_the_vapid_public_key_is_served_to_an_authenticated_caller(
    client: httpx.Client, server: str
) -> None:
    """Done-check 5: the key answers the signed-in caller, and nobody else."""
    for path in ("/push/subscribe", "/push/unsubscribe", "/push/vapid-public-key"):
        assert not session.is_open_path(path), path

    response = client.get("/push/vapid-public-key")
    assert response.status_code == 200, response.text
    assert response.json() == {"public_key": TEST_PUBLIC_KEY}

    with httpx.Client(base_url=server, timeout=30.0) as anonymous:
        refused = anonymous.get("/push/vapid-public-key")
        assert refused.status_code == 401, refused.text
        assert refused.json() == {"detail": "session token required"}
        refused_post = anonymous.post(
            "/push/subscribe",
            json={"endpoint": ENDPOINT_A, "keys": {"p256dh": "B", "auth": "a"}},
        )
        assert refused_post.status_code == 401, refused_post.text


def test_the_public_key_is_configured_or_derived_otherwise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The served key is the configured one; a private-only deployment derives it."""
    assert configured_public_key({}) is None
    assert configured_public_key({PUBLIC_KEY_ENV: TEST_PUBLIC_KEY}) == TEST_PUBLIC_KEY

    import base64

    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid

    vapid = Vapid()
    vapid.generate_keys()
    private = base64.urlsafe_b64encode(
        vapid.private_key.private_bytes(
            serialization.Encoding.DER,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    ).decode()
    raw = vapid.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    expected = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    assert configured_public_key({PRIVATE_KEY_ENV: private}) == expected
    # The configured public key wins over the derived one.
    assert (
        configured_public_key(
            {PUBLIC_KEY_ENV: TEST_PUBLIC_KEY, PRIVATE_KEY_ENV: private}
        )
        == TEST_PUBLIC_KEY
    )


def test_no_subscriptions_means_no_sender_and_no_send(
    db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With an empty table the dispatch never builds a sender (no socket risk)."""
    built: list[Any] = []

    def spy(cls: Any, env: Any = None) -> Any:
        built.append(env)
        return None

    monkeypatch.setattr(WebPushSender, "from_env", classmethod(spy))
    monkeypatch.setattr(push_module, "_sender_override", None)
    db.rollback()
    store_issues(db, [cv_issue(ISSUE_A, "1")], FAKE_GCD_SERIES)
    assert len(event_rows(db)) == 1
    assert built == [], "a sender was built with no subscriptions stored"
