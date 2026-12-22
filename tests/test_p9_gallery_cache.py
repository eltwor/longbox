"""P9 done-check: the Library gallery served from a bounded process-local snapshot.

The claim (spec/MILESTONES.md P9): after a successful gallery read, an authorized
return to Library can receive the gallery before Neon wakes — no idle database
traffic, no change to the payload or the session gate.

Two halves, because the snapshot lives in the serving process:

- In-process tests drive the real app through Starlette's TestClient, so the
  snapshot module's clock, connector and loader can be replaced per test. That
  is how "simulated Neon idle" and "blocked refresh" are proven: the connector
  is made to hang or fail, and the client must still answer from the snapshot.
- Real-server tests spawn a uvicorn (gate on, snapshot forced on through the
  LONGBOX_GALLERY_CACHE testing lever) and prove the write paths end to end: a
  committed write invalidates, and the next gallery read reflects it.

P9b additions: the fetch route's final pairing commit is proven offline through
the recorded transport — durable before the response, the invalidation ordered
after the pairing and before the response, the rollback and commit-error paths
preserved. The connection counter instruments both psycopg open paths (the
module attribute and the classmethod deps.get_conn looks up), and every
write-path test opens its restore guard before the write and proves the restore
under forced failures with exact before/after state, derived rows included.

The snapshot is OFF by default in a test process (LONGBOX_TEST_DSN is set, or the
database name ends in _test) because the suite writes behind the app's back and
reads straight after; these tests force it on explicitly. Neighbor modules run
with the default and are unchanged.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from support import token as _token

#: The gate is on for the spawned server, and the snapshot is forced on through
#: the testing lever — a test process defaults it off (see the module docstring).
SERVER_SECRET = "p9-gallery-secret"
SERVER_ENV = {"LONGBOX_GALLERY_CACHE": "1"}

GALLERY = "/library/gallery"


# --- Shared fixtures ---------------------------------------------------------


@pytest.fixture(scope="module")
def app_client() -> Iterator[TestClient]:
    """The real app in this process, so the snapshot's seams can be replaced."""
    from longbox.api.app import app

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.fixture(scope="module", autouse=True)
def _shared_fixtures_up_front(db: psycopg.Connection, app_client: TestClient) -> None:
    """Instantiate the module-scoped fixtures before any per-test counting starts."""


@pytest.fixture()
def fresh_state(monkeypatch: pytest.MonkeyPatch) -> object | None:
    """The snapshot module, forced on and reset — or None on the unmodified code.

    On the unmodified code there is no snapshot module: the tests that need its
    seams fail on the assert below, and the tests that only count connections
    still run and fail on their assertions. That is the red half of red-first.
    """
    monkeypatch.setenv("LONGBOX_GALLERY_CACHE", "1")
    try:
        from longbox.api import gallery_cache
    except ImportError:
        yield None
        return
    gallery_cache.reset()
    yield gallery_cache
    gallery_cache.reset()


@pytest.fixture()
def connect_counter(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, int]]:
    """Count every connection open in this process, on both psycopg paths.

    psycopg exposes one classmethod two ways: the module attribute
    `psycopg.connect` (bound to the original function at import time) and
    `Connection.connect` (looked up on the class at call time — the path
    deps.get_conn uses, subclass included). Patching only the module attribute
    leaves every dependency connection uncounted, which made the "a hit opens
    none" assertions vacuous. Both paths are instrumented here. Each open passes
    through exactly one of them — the import-time bound method holds the original
    function directly and never re-dispatches through the class — so nothing
    double counts. The class patch delegates to the original function with the
    calling class, so a subclass connect still returns a subclass instance.
    """
    real_module = psycopg.connect
    real_descriptor = psycopg.Connection.__dict__["connect"]
    real_function = real_descriptor.__func__
    calls = {"n": 0}

    def counting_module(*args: object, **kwargs: object) -> psycopg.Connection:
        calls["n"] += 1
        return real_module(*args, **kwargs)  # type: ignore[return-value]

    def counting_class(
        cls: type, *args: object, **kwargs: object
    ) -> psycopg.Connection:
        calls["n"] += 1
        return real_function(cls, *args, **kwargs)

    monkeypatch.setattr(psycopg, "connect", counting_module)
    # Set directly, not through monkeypatch: the teardown must restore the exact
    # original classmethod descriptor, and monkeypatch would save the bound
    # method getattr returns instead.
    psycopg.Connection.connect = classmethod(counting_class)  # type: ignore[method-assign]
    try:
        yield calls
    finally:
        psycopg.Connection.connect = real_descriptor  # type: ignore[method-assign]


@pytest.fixture(scope="module")
def client(server: str) -> Iterator[httpx.Client]:
    """A signed-in client for the spawned server (gate on, snapshot forced on)."""
    with httpx.Client(base_url=server, timeout=120.0) as http:
        response = http.post("/session", json={"secret": SERVER_SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        yield http


@pytest.fixture(scope="module", autouse=True)
def request_log_guard(db: psycopg.Connection) -> Iterator[None]:
    """No test in this module may spend ComicVine budget."""
    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        mark = cur.fetchone()[0]
    yield
    with db.cursor() as cur:
        cur.execute("select endpoint from cv.request_log where id > %s", (mark,))
        added = [row[0] for row in cur.fetchall()]
    assert not added, f"a P9 test spent ComicVine budget: {added}"


# --- Helpers -----------------------------------------------------------------


def _get(client: object, path: str = GALLERY) -> tuple[int, object]:
    response = client.get(path)  # type: ignore[attr-defined]
    try:
        body = response.json()
    except Exception:
        body = response.text
    return response.status_code, body


def _wait_refresh_idle(cache: object, deadline: float = 60.0) -> None:
    end = time.monotonic() + deadline
    while getattr(cache, "_refreshing", False) and time.monotonic() < end:
        time.sleep(0.05)
    assert not getattr(cache, "_refreshing", True), (
        "the background refresh never finished"
    )


def _age(cache: object, monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    """Move the snapshot's clock forward without touching the real one."""
    real_now = cache._now  # type: ignore[attr-defined]
    monkeypatch.setattr(cache, "_now", lambda: real_now() + seconds)


def _unread_issue_with_series(db: psycopg.Connection) -> tuple[int, int]:
    """An unread issue on a series whose card the wall actually draws."""
    with db.cursor() as cur:
        cur.execute(
            "select ci.id, ci.canonical_series_id from canonical_issue ci "
            "join canonical_series cs on cs.id = ci.canonical_series_id "
            "where not exists (select 1 from user_issue_read r "
            "                  where r.canonical_issue_id = ci.id) "
            "and not exists (select 1 from user_series_hidden h "
            "                where h.canonical_series_id = cs.id) "
            "and not exists (select 1 from user_cv_volume_hidden v "
            "                where v.cv_volume_id = cs.cv_volume_id) "
            "order by ci.id limit 1"
        )
        row = cur.fetchone()
    assert row is not None, (
        "every visible series issue is read; nothing to write against"
    )
    return int(row[0]), int(row[1])


def _series_without_marks(db: psycopg.Connection) -> int:
    """A visible series with no favourite, tags, hidden flag or release override."""
    with db.cursor() as cur:
        cur.execute(
            "select cs.id from canonical_series cs "
            "where not exists (select 1 from user_series_favourite f "
            "                  where f.canonical_series_id = cs.id) "
            "and not exists (select 1 from user_series_tag t "
            "                where t.canonical_series_id = cs.id) "
            "and not exists (select 1 from user_series_hidden h "
            "                where h.canonical_series_id = cs.id) "
            "and not exists (select 1 from user_series_next_release n "
            "                where n.canonical_series_id = cs.id) "
            "and not exists (select 1 from user_cv_volume_hidden v "
            "                where v.cv_volume_id = cs.cv_volume_id) "
            "order by cs.id limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "no unmarked visible series to write against"
    return int(row[0])


def _card(payload: dict, series_id: int) -> dict | None:
    return next(
        (v for v in payload["volumes"] if v["canonical_series_id"] == series_id), None
    )


def _wait_job(fetch_jobs: object, deadline: float = 60.0) -> None:
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        status = fetch_jobs.status()  # type: ignore[attr-defined]
        if status.current is None:
            return
        time.sleep(0.05)
    raise AssertionError("the fetch job never finished")


# --- 1. The snapshot itself (in-process) --------------------------------------


def test_a_second_gallery_read_opens_no_new_connection(
    fresh_state: object | None,
    app_client: TestClient,
    connect_counter: dict[str, int],
) -> None:
    """The claim's core: a hit is served with no database connection at all.

    On the unmodified code every read opens a connection, so the second delta is
    one and this fails — the red half of red-first.
    """
    status1, payload1 = _get(app_client)
    assert status1 == 200
    after_first = connect_counter["n"]
    assert after_first >= 1, "the first read loaded nothing"

    status2, payload2 = _get(app_client)
    assert status2 == 200
    assert connect_counter["n"] - after_first == 0, (
        "a fresh second read opened a database connection; the snapshot did not serve it"
    )
    assert payload2 == payload1, "a hit changed the payload"

    # No shared HTTP caching: a hit carries the same headers as a miss, and no
    # cache headers appear on either. On the unmodified code there is no snapshot
    # to reset, and every read is a miss — the pin still holds.
    if fresh_state is not None:
        fresh_state.reset()  # type: ignore[attr-defined]
    miss = app_client.get(GALLERY)
    hit = app_client.get(GALLERY)
    assert miss.status_code == 200 and hit.status_code == 200
    assert set(miss.headers) == set(hit.headers)
    assert miss.headers["content-type"] == hit.headers["content-type"]
    for response in (miss, hit):
        lowered = {name.lower() for name in response.headers}
        assert "cache-control" not in lowered
        assert "etag" not in lowered
        assert "last-modified" not in lowered


def test_the_counter_sees_dependency_connections_and_hits_open_none(
    fresh_state: object | None,
    app_client: TestClient,
    connect_counter: dict[str, int],
    db: psycopg.Connection,
) -> None:
    """Both connection paths are counted, and a snapshot hit still opens none.

    The dependency path — deps.get_conn's `Connection.connect`, looked up on the
    class — is what a module-attribute-only counter misses. Each of the three
    open paths must count exactly once (no double counts), the subclass path
    must still return the invalidating subclass, a read through a route that
    declares the dependency must move the counter, and cache hits must open
    nothing on either path — with both instrumented, that assertion is finally
    meaningful rather than vacuous.
    """
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    from longbox.api.deps import _InvalidatingConnection

    url = os.environ["DATABASE_URL"]
    before = connect_counter["n"]
    with psycopg.connect(url) as conn:
        assert type(conn) is psycopg.Connection
    assert connect_counter["n"] - before == 1, "the module path not counted once"

    before = connect_counter["n"]
    with psycopg.Connection.connect(url) as conn:
        assert type(conn) is psycopg.Connection
    assert connect_counter["n"] - before == 1, "the class path not counted once"

    before = connect_counter["n"]
    with _InvalidatingConnection.connect(url) as conn:
        assert isinstance(conn, _InvalidatingConnection)
    assert connect_counter["n"] - before == 1, (
        "the subclass path not counted once, or the subclass was lost"
    )

    # A read through the real dependency — a route that declares Connection —
    # opens a class-path connection the counter must see.
    issue_id, _series_id = _unread_issue_with_series(db)
    status1, _payload1 = _get(app_client)
    assert status1 == 200  # populates the snapshot
    before = connect_counter["n"]
    response = app_client.get(f"/issues/{issue_id}/read")
    assert response.status_code == 200, response.text
    assert connect_counter["n"] - before >= 1, (
        "the dependency's Connection.connect was not counted"
    )

    # A mutating request opens the subclass path and invalidates post-commit.
    # Open the restore guard before the write: an unexpected status can still
    # have landed, and a failed counter assertion must not leak the mark.
    try:
        before = connect_counter["n"]
        wrote = app_client.put(f"/issues/{issue_id}/read")
        assert wrote.status_code == 200, wrote.text
        assert connect_counter["n"] - before >= 1, (
            "the subclass Connection.connect was not counted"
        )
        # The commit invalidated: the next gallery read reloads and opens one.
        before = connect_counter["n"]
        status2, _payload2 = _get(app_client)
        assert status2 == 200
        assert connect_counter["n"] - before >= 1, (
            "the committed write did not invalidate the snapshot"
        )
        # Now hits open none — on either path, which is the point of counting both.
        for _ in range(3):
            before = connect_counter["n"]
            status3, _payload3 = _get(app_client)
            assert status3 == 200
            assert connect_counter["n"] - before == 0, "a cache hit opened a connection"
    finally:
        cleared = app_client.delete(f"/issues/{issue_id}/read")
        assert cleared.status_code == 200, cleared.text


def test_an_aging_hit_returns_before_the_blocked_refresh_unblocks(
    fresh_state: object | None,
    app_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    connect_counter: dict[str, int],
) -> None:
    """The done-check's key proof: the client answers while the refresh is blocked."""
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    status1, payload1 = _get(app_client)
    assert status1 == 200
    _age(cache, monkeypatch, 120.0)  # past the ~1 minute fresh period

    started = threading.Event()
    unblock = threading.Event()
    real_connect = cache._connect  # type: ignore[attr-defined]

    def blocked_connect() -> psycopg.Connection:
        started.set()
        assert unblock.wait(timeout=60), "the test never unblocked the refresh"
        return real_connect()

    monkeypatch.setattr(cache, "_connect", blocked_connect)

    # The aging hit must answer from the snapshot while the refresh hangs, and
    # the hit itself opens no connection (the refresh has not connected yet).
    before = connect_counter["n"]
    status2, payload2 = _get(app_client)
    assert status2 == 200
    assert payload2 == payload1, "the aging hit did not serve the snapshot"
    assert connect_counter["n"] - before == 0, "the aging hit opened a connection"
    assert started.wait(timeout=30), "no background refresh was started"
    assert not unblock.is_set(), "the refresh finished before it was unblocked"

    # Unblock: the refresh completes on its own short-lived connection and
    # replaces the snapshot, so the next read is a fresh hit that opens nothing.
    unblock.set()
    _wait_refresh_idle(cache)
    before = connect_counter["n"]
    status3, _payload3 = _get(app_client)
    assert status3 == 200
    assert connect_counter["n"] - before == 0, "the refreshed snapshot was not served"


def test_concurrent_aging_hits_coalesce_into_one_refresh(
    fresh_state: object | None,
    app_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One refresh at a time: five concurrent aging hits start exactly one."""
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    status1, payload1 = _get(app_client)
    assert status1 == 200
    _age(cache, monkeypatch, 120.0)

    started = threading.Event()
    unblock = threading.Event()
    attempts = {"n": 0}
    real_connect = cache._connect  # type: ignore[attr-defined]

    def blocked_connect() -> psycopg.Connection:
        attempts["n"] += 1
        started.set()
        assert unblock.wait(timeout=60), "the test never unblocked the refresh"
        return real_connect()

    monkeypatch.setattr(cache, "_connect", blocked_connect)

    from longbox.api.app import app

    results: list[tuple[int, object]] = []
    lock = threading.Lock()

    def hit() -> None:
        with TestClient(app, raise_server_exceptions=False) as c:
            status, payload = _get(c)
        with lock:
            results.append((status, payload))

    threads = [threading.Thread(target=hit) for _ in range(5)]
    for t in threads:
        t.start()
    assert started.wait(timeout=30), "no refresh started"
    for t in threads:
        t.join(timeout=60)
    assert all(not t.is_alive() for t in threads), (
        "a client waited on the blocked refresh"
    )

    assert len(results) == 5
    assert all(status == 200 for status, _ in results)
    assert all(payload == payload1 for _, payload in results), (
        "a hit served a different body"
    )
    assert attempts["n"] == 1, f"{attempts['n']} refreshes ran; coalescing failed"
    unblock.set()
    _wait_refresh_idle(cache)


def test_concurrent_misses_coalesce_into_one_load(
    fresh_state: object | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty snapshot plus five concurrent reads costs one database load."""
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    unblock = threading.Event()
    attempts = {"n": 0}
    real_connect = cache._connect  # type: ignore[attr-defined]

    def blocked_connect() -> psycopg.Connection:
        attempts["n"] += 1
        assert unblock.wait(timeout=60), "the test never unblocked the load"
        return real_connect()

    monkeypatch.setattr(cache, "_connect", blocked_connect)

    from longbox.api.app import app

    results: list[tuple[int, object]] = []
    lock = threading.Lock()

    def hit() -> None:
        with TestClient(app, raise_server_exceptions=False) as c:
            status, payload = _get(c)
        with lock:
            results.append((status, payload))

    threads = [threading.Thread(target=hit) for _ in range(5)]
    for t in threads:
        t.start()
    time.sleep(1.0)
    assert results == [], "a client answered while the only load was still blocked"
    unblock.set()
    for t in threads:
        t.join(timeout=120)
    assert all(not t.is_alive() for t in threads)

    assert len(results) == 5
    assert all(status == 200 for status, _ in results)
    first = results[0][1]
    assert all(payload == first for _, payload in results), (
        "concurrent misses disagreed"
    )
    assert attempts["n"] == 1, f"{attempts['n']} loads ran; coalescing failed"


def test_a_failed_refresh_keeps_serving_and_the_next_hit_retries(
    fresh_state: object | None,
    app_client: TestClient,
    db: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed background refresh changes nothing; the next aging hit retries.

    The direct SQL write in the middle is deliberately out of band (the test
    process's own connection): within the fresh window the snapshot cannot see
    it — the documented external-edit limitation — and the successful retry is
    what picks it up.
    """
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    status1, payload1 = _get(app_client)
    assert status1 == 200
    series_id = _series_without_marks(db)
    tag = "p9-refresh-probe"

    _age(cache, monkeypatch, 120.0)
    attempts = {"n": 0}
    real_connect = cache._connect  # type: ignore[attr-defined]

    def fail_once() -> psycopg.Connection:
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise psycopg.OperationalError("simulated idle: the database is asleep")
        return real_connect()

    monkeypatch.setattr(cache, "_connect", fail_once)

    # Aging hit: served from the snapshot; the refresh fails behind it.
    status2, payload2 = _get(app_client)
    assert status2 == 200 and payload2 == payload1
    _wait_refresh_idle(cache)
    assert attempts["n"] == 1

    # An out-of-band edit the snapshot cannot see yet.
    with db.cursor() as cur:
        cur.execute(
            "insert into user_series_tag (canonical_series_id, tag) values (%s, %s)",
            (series_id, tag),
        )
    db.commit()
    try:
        # The next aging hit still serves the old snapshot and retries the refresh.
        status3, payload3 = _get(app_client)
        assert status3 == 200 and payload3 == payload1, (
            "a hit served something other than the snapshot"
        )
        _wait_refresh_idle(cache)
        assert attempts["n"] == 2, "the failed refresh was not retried"

        # The retry succeeded, so the snapshot now carries the out-of-band edit.
        status4, payload4 = _get(app_client)
        assert status4 == 200
        card = _card(payload4, series_id)
        assert card is not None and tag in card["tags"], (
            "the successful refresh did not pick up the committed edit"
        )
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from user_series_tag where canonical_series_id = %s and tag = %s",
                (series_id, tag),
            )
        db.commit()


def test_a_hard_expired_entry_reloads_in_the_foreground(
    fresh_state: object | None,
    app_client: TestClient,
    db: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    connect_counter: dict[str, int],
) -> None:
    """Past the 24-hour bound the snapshot is a miss, not a serve."""
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    status1, payload1 = _get(app_client)
    assert status1 == 200
    series_id = _series_without_marks(db)
    tag = "p9-expiry-probe"
    with db.cursor() as cur:
        cur.execute(
            "insert into user_series_tag (canonical_series_id, tag) values (%s, %s)",
            (series_id, tag),
        )
    db.commit()
    try:
        _age(cache, monkeypatch, 25 * 3600.0)  # past the hard bound
        before = connect_counter["n"]
        status2, payload2 = _get(app_client)
        assert status2 == 200
        assert connect_counter["n"] - before >= 1, "a hard-expired entry was served"
        card = _card(payload2, series_id)
        assert card is not None and tag in card["tags"], (
            "the reload did not see the committed edit; a stale entry was served"
        )
        assert payload2 != payload1
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from user_series_tag where canonical_series_id = %s and tag = %s",
                (series_id, tag),
            )
        db.commit()


def test_a_server_day_change_reloads_the_snapshot(
    fresh_state: object | None,
    app_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    connect_counter: dict[str, int],
) -> None:
    """Date-dependent release estimates must never survive a server-day change."""
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    import datetime as dt

    status1, _payload1 = _get(app_client)
    assert status1 == 200

    real_today = cache._today  # type: ignore[attr-defined]
    monkeypatch.setattr(cache, "_today", lambda: real_today() + dt.timedelta(days=1))
    before = connect_counter["n"]
    status2, _payload2 = _get(app_client)
    assert status2 == 200
    assert connect_counter["n"] - before >= 1, "a day-old snapshot was served"

    # And the other direction: the reloaded entry carries the fake day, so when
    # the clock comes back the mismatch forces one more reload, not a stale serve.
    monkeypatch.setattr(cache, "_today", real_today)
    before = connect_counter["n"]
    status3, _payload3 = _get(app_client)
    assert status3 == 200
    assert connect_counter["n"] - before >= 1, "the day mismatch did not force a reload"


def test_a_populated_cache_still_refuses_a_request_without_a_token(
    fresh_state: object | None,
    app_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    connect_counter: dict[str, int],
) -> None:
    """The gate runs before the snapshot: a populated cache never answers a 401."""
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    from longbox.api import session

    secret = "p9-in-process-secret"
    monkeypatch.setenv(session.SECRET_ENV, secret)
    token = session.issue_token(secret)

    status1, _payload1 = _get(app_client)  # the gate is on now: this must be a 401
    assert status1 == 401

    response = app_client.get(GALLERY, headers={session.HEADER_NAME: token})
    assert response.status_code == 200  # authorized: populates the snapshot
    before = connect_counter["n"]

    refused = app_client.get(GALLERY)
    assert refused.status_code == 401
    assert refused.json() == {"detail": "session token required"}
    assert connect_counter["n"] - before == 0, "a refused request opened a connection"

    served = app_client.get(GALLERY, headers={session.HEADER_NAME: token})
    assert served.status_code == 200
    assert connect_counter["n"] - before == 0, "an authorized hit opened a connection"


def test_a_snapshot_populated_on_one_database_is_not_served_on_another(
    fresh_state: object | None,
    app_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    connect_counter: dict[str, int],
) -> None:
    """No cross-database leak: the snapshot is keyed by the database it came from."""
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    from urllib.parse import urlsplit, urlunsplit

    status1, payload1 = _get(app_client)
    assert status1 == 200

    original = os.environ["DATABASE_URL"]
    parts = urlsplit(original)
    other = urlunsplit(parts._replace(path="/longbox_p9_nonexistent"))
    monkeypatch.setenv("DATABASE_URL", other)
    try:
        before = connect_counter["n"]
        status2, payload2 = _get(app_client)
        assert status2 == 500, "a foreign database was served the snapshot"
        assert payload2 != payload1
        assert connect_counter["n"] - before >= 1, (
            "the foreign read never tried the database"
        )
    finally:
        monkeypatch.setenv("DATABASE_URL", original)

    # The original entry is still keyed to the original database and still fresh.
    before = connect_counter["n"]
    status3, payload3 = _get(app_client)
    assert status3 == 200
    assert payload3 == payload1
    assert connect_counter["n"] - before == 0


def test_an_in_flight_pre_write_refresh_cannot_repopulate_stale_data(
    fresh_state: object | None,
    app_client: TestClient,
    db: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The race the done-check names: a refresh that read before a write commits
    must not put its obsolete payload back after the write invalidated."""
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    issue_id, series_id = _unread_issue_with_series(db)
    status1, payload1 = _get(app_client)
    assert status1 == 200
    total_before = payload1["total_read"]

    _age(cache, monkeypatch, 120.0)
    loaded = threading.Event()
    release = threading.Event()
    calls = {"n": 0}
    real_load = cache.load_gallery  # type: ignore[attr-defined]

    def slow_load(conn: psycopg.Connection) -> object:
        calls["n"] += 1
        payload = real_load(conn)  # reads the pre-write state
        if calls["n"] == 1:
            loaded.set()
            assert release.wait(timeout=60), "the test never released the refresh"
        return payload

    monkeypatch.setattr(cache, "load_gallery", slow_load)

    # Open the guard before the aging hit can start the blocked refresh and
    # before the read write. Every exit releases and drains the refresh; the
    # restore remains in an outer finally even if draining itself fails.
    try:
        # Aging hit: answers from the snapshot at once; the refresh reads the old
        # state and then hangs inside the loader, before it can store.
        status2, payload2 = _get(app_client)
        assert status2 == 200 and payload2 == payload1
        assert loaded.wait(timeout=30), "the refresh never reached the loader"

        # The write commits through the real route, which invalidates post-commit.
        wrote = app_client.put(f"/issues/{issue_id}/read")
        assert wrote.status_code == 200, wrote.text
        release.set()
        _wait_refresh_idle(cache)

        # The refresh held pre-write data with a stale generation: it must have
        # been discarded, so this read reloads and sees the committed write.
        status3, payload3 = _get(app_client)
        assert status3 == 200
        assert payload3["total_read"] == total_before + 1, (
            "the stale in-flight refresh repopulated the snapshot"
        )
        card = _card(payload3, series_id)
        assert card is not None and card["read_count"] >= 1
    finally:
        release.set()
        try:
            _wait_refresh_idle(cache)
        finally:
            cleared = app_client.delete(f"/issues/{issue_id}/read")
            assert cleared.status_code == 200, cleared.text


def test_a_finished_fetch_job_invalidates_the_snapshot(
    fresh_state: object | None,
    app_client: TestClient,
    db: psycopg.Connection,
    connect_counter: dict[str, int],
) -> None:
    """Job completion — and job failure after partial commits — drops the snapshot."""
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    from longbox.api import fetch_jobs

    with db.cursor() as cur:
        cur.execute(
            "select cv_volume_id, count_of_issues from cv.volume "
            "where count_of_issues is not null order by 1 limit 1"
        )
        row = cur.fetchone()
    assert row is not None
    volume_id, original_count = int(row[0]), int(row[1])

    def bump(job: object, *, fail: bool) -> None:
        """A job pass on its own connection, like the real ones: write, commit.

        The commit happens inside the context, before the connection closes —
        the real job passes commit on their own connection the same way.
        Committing after the with-block raises on the closed connection, which
        would fail every job for the wrong reason and prove nothing about the
        done path.
        """
        url = os.environ["DATABASE_URL"]
        with psycopg.connect(url) as conn, conn.cursor() as cur:
            cur.execute(
                "update cv.volume set count_of_issues = count_of_issues + 1 "
                "where cv_volume_id = %s",
                (volume_id,),
            )
            conn.commit()
        if fail:
            raise RuntimeError("simulated partial failure after the commit")

    try:
        status1, _payload1 = _get(app_client)
        assert status1 == 200

        # A job that finishes done.
        job = fetch_jobs.start("volume", "p9 probe", total=1)
        fetch_jobs.launch(job, bump, fail=False)
        _wait_job(fetch_jobs)
        finished = fetch_jobs.status().last
        assert finished is not None and finished.state == "done", (
            f"the clean job did not finish done: {finished}"
        )
        before = connect_counter["n"]
        status2, payload2 = _get(app_client)
        assert status2 == 200
        assert connect_counter["n"] - before >= 1, (
            "a finished job left the snapshot serving"
        )
        card = next(v for v in payload2["volumes"] if v["cv_volume_id"] == volume_id)
        assert card["cv_count_of_issues"] == original_count + 1

        # A job that fails after its commit still invalidates.
        status3, _payload3 = _get(app_client)
        assert status3 == 200  # repopulates
        job = fetch_jobs.start("volume", "p9 probe", total=1)
        fetch_jobs.launch(job, bump, fail=True)
        _wait_job(fetch_jobs)
        finished = fetch_jobs.status().last
        assert finished is not None and finished.state == "failed", (
            f"the partial-failure job did not finish failed: {finished}"
        )
        assert finished.reason == "simulated partial failure after the commit", (
            f"the job failed for the wrong reason: {finished.reason!r}"
        )
        before = connect_counter["n"]
        status4, payload4 = _get(app_client)
        assert status4 == 200
        assert connect_counter["n"] - before >= 1, (
            "a partially-committed failed job left the snapshot serving"
        )
        card = next(v for v in payload4["volumes"] if v["cv_volume_id"] == volume_id)
        assert card["cv_count_of_issues"] == original_count + 2
    finally:
        with db.cursor() as cur:
            cur.execute(
                "update cv.volume set count_of_issues = %s where cv_volume_id = %s",
                (original_count, volume_id),
            )
        db.commit()


def test_the_snapshot_is_off_by_default_in_a_test_process(
    app_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    connect_counter: dict[str, int],
) -> None:
    """The suite's contract: without the lever, every read sees committed state.

    conftest sets LONGBOX_TEST_DSN in this process, so the default rule keeps the
    snapshot off — the existing modules that write behind the app's back keep
    their immediate visibility, unchanged.
    """
    from longbox.api import gallery_cache

    monkeypatch.delenv("LONGBOX_GALLERY_CACHE", raising=False)
    assert os.environ.get("LONGBOX_TEST_DSN"), "the test-process signal is missing"
    gallery_cache.reset()
    try:
        before = connect_counter["n"]
        status1, payload1 = _get(app_client)
        assert status1 == 200
        assert connect_counter["n"] - before >= 1
        before = connect_counter["n"]
        status2, payload2 = _get(app_client)
        assert status2 == 200
        assert connect_counter["n"] - before >= 1, (
            "the snapshot served a read in a test process without the lever"
        )
        assert payload2 == payload1
    finally:
        gallery_cache.reset()


def test_the_uncached_error_behavior_is_preserved(
    fresh_state: object | None,
    app_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A miss with no DATABASE_URL answers exactly what the old dependency did."""
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    monkeypatch.delenv("DATABASE_URL", raising=False)
    response = app_client.get(GALLERY)
    assert response.status_code == 500
    assert response.json() == {"detail": "DATABASE_URL is not set"}


def test_hit_vs_miss_timing(
    fresh_state: object | None,
    app_client: TestClient,
    connect_counter: dict[str, int],
) -> None:
    """The measured win: a hit is memory, a miss is a database round trip."""
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    misses: list[float] = []
    hits: list[float] = []
    for _ in range(3):
        cache.reset()  # type: ignore[attr-defined]
        start = time.perf_counter()
        status1, _ = _get(app_client)
        misses.append(time.perf_counter() - start)
        assert status1 == 200
        before = connect_counter["n"]
        start = time.perf_counter()
        status2, _ = _get(app_client)
        hits.append(time.perf_counter() - start)
        assert status2 == 200
        assert connect_counter["n"] - before == 0

    miss_ms = sorted(misses)[len(misses) // 2] * 1000
    hit_ms = sorted(hits)[len(hits) // 2] * 1000
    print(f"P9-MEASURE miss_ms={miss_ms:.1f} hit_ms={hit_ms:.1f}")
    assert hit_ms < miss_ms, "a hit was not faster than a miss"


# --- P9a: identity is bound to the load, not to its completion ----------------

#: Opaque identity tokens, not connection strings. The P9a races switch the
#: DATABASE_URL env between two "databases"; the cache keys its snapshot by a
#: SHA-256 of the exact string, so any two distinct inert strings exercise the
#: same switch. No test here ever opens them — every connector seam is faked —
#: and no connection-string fragment is assembled to evade the harness scan.
P9A_A = "p9a-database-alpha"
P9A_B = "p9a-database-beta"


def _p9a_state(
    cache: object, monkeypatch: pytest.MonkeyPatch
) -> tuple[list[float], list[date]]:
    """Drive the cache with a fixed clock/day and no real connector."""
    monkeypatch.setattr(cache, "_enabled", lambda: True)
    clock = [1000.0]
    day = [date(2026, 1, 1)]
    monkeypatch.setattr(cache, "_now", lambda: clock[0])
    monkeypatch.setattr(cache, "_today", lambda: day[0])
    return clock, day


def _p9a_thread_call(
    cache: object,
) -> tuple[threading.Thread, list[object], list[Exception]]:
    """Start one serve() call and capture its result or exception."""
    results: list[object] = []
    errors: list[Exception] = []

    def read() -> None:
        try:
            results.append(cache.serve())  # type: ignore[attr-defined]
        except Exception as exc:  # pragma: no cover - asserted by the caller
            errors.append(exc)

    thread = threading.Thread(target=read)
    thread.start()
    return thread, results, errors


def _p9a_join_call(
    thread: threading.Thread,
    results: list[object],
    errors: list[Exception],
) -> object:
    thread.join(timeout=60)
    assert not thread.is_alive(), "the foreground load never finished"
    assert not errors, errors
    assert len(results) == 1
    return results[0]


def test_p9a_foreground_database_switch_discards_fill_and_recovers(
    fresh_state: object | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A blocked load that crosses A -> B cannot be served as B next time."""
    cache = fresh_state
    assert cache is not None
    _p9a_state(cache, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", P9A_A)
    calls: list[str] = []
    started = threading.Event()
    release = threading.Event()

    def load_a() -> str:
        calls.append("A")
        started.set()
        assert release.wait(timeout=60), "the test never released the load"
        return "payload-A"

    monkeypatch.setattr(cache, "_load", load_a)
    thread, results, errors = _p9a_thread_call(cache)
    try:
        assert started.wait(timeout=30), "the foreground load never started"
        monkeypatch.setenv("DATABASE_URL", P9A_B)  # switch while it is blocked
    finally:
        release.set()
    assert _p9a_join_call(thread, results, errors) == "payload-A"

    def load_b() -> str:
        calls.append("B")
        return "payload-B"

    monkeypatch.setattr(cache, "_load", load_b)
    assert cache.serve() == "payload-B"  # type: ignore[attr-defined]
    assert calls == ["A", "B"]


def test_p9a_foreground_day_switch_discards_fill_and_recovers(
    fresh_state: object | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A blocked load crossing midnight cannot be served as the new day."""
    cache = fresh_state
    assert cache is not None
    _clock, day = _p9a_state(cache, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", P9A_A)
    calls: list[str] = []
    started = threading.Event()
    release = threading.Event()

    def load_day1() -> str:
        calls.append("day1")
        started.set()
        assert release.wait(timeout=60), "the test never released the load"
        return "payload-day1"

    monkeypatch.setattr(cache, "_load", load_day1)
    thread, results, errors = _p9a_thread_call(cache)
    try:
        assert started.wait(timeout=30), "the foreground load never started"
        day[0] += timedelta(days=1)  # roll the day while the loader is blocked
    finally:
        release.set()
    assert _p9a_join_call(thread, results, errors) == "payload-day1"

    def load_day2() -> str:
        calls.append("day2")
        return "payload-day2"

    monkeypatch.setattr(cache, "_load", load_day2)
    assert cache.serve() == "payload-day2"  # type: ignore[attr-defined]
    assert calls == ["day1", "day2"]


def test_p9a_foreground_switch_back_cannot_poison_the_old_entry(
    fresh_state: object | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A B load ending back on A must not overwrite A's existing snapshot."""
    cache = fresh_state
    assert cache is not None
    _p9a_state(cache, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", P9A_A)
    monkeypatch.setattr(cache, "_load", lambda: "old-A")
    assert cache.serve() == "old-A"  # type: ignore[attr-defined]

    monkeypatch.setenv("DATABASE_URL", P9A_B)

    def load_b_then_switch_back() -> str:
        monkeypatch.setenv("DATABASE_URL", P9A_A)
        return "new-B"

    monkeypatch.setattr(cache, "_load", load_b_then_switch_back)
    cache.serve()  # type: ignore[attr-defined]

    def unexpected_load() -> str:
        raise AssertionError("the old A entry was poisoned instead of preserved")

    monkeypatch.setattr(cache, "_load", unexpected_load)
    assert cache.serve() == "old-A"  # type: ignore[attr-defined]


def test_p9a_refresh_day_switch_discards_fill_and_recovers(
    fresh_state: object | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A background load crossing midnight cannot stamp yesterday as today."""
    cache = fresh_state
    assert cache is not None
    clock, day = _p9a_state(cache, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", P9A_A)
    monkeypatch.setattr(cache, "_load", lambda: "payload-day1")
    assert cache.serve() == "payload-day1"  # type: ignore[attr-defined]
    clock[0] += 120.0

    started = threading.Event()
    release = threading.Event()

    def blocked_refresh() -> str:
        started.set()
        assert release.wait(timeout=60), "the test never released the refresh"
        day[0] += timedelta(days=1)
        return "payload-day1-refresh"

    monkeypatch.setattr(cache, "_load", blocked_refresh)
    try:
        assert cache.serve() == "payload-day1"  # type: ignore[attr-defined]
        assert started.wait(timeout=30), "no background refresh started"
    finally:
        release.set()
    _wait_refresh_idle(cache)

    monkeypatch.setattr(cache, "_load", lambda: "payload-day2")
    assert cache.serve() == "payload-day2"  # type: ignore[attr-defined]


def test_p9a_refresh_database_switch_discards_fill_and_switch_back_is_safe(
    fresh_state: object | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refresh crossing A -> B cannot poison A when the env switches back."""
    cache = fresh_state
    assert cache is not None
    clock, _day = _p9a_state(cache, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", P9A_A)
    monkeypatch.setattr(cache, "_load", lambda: "old-A")
    assert cache.serve() == "old-A"  # type: ignore[attr-defined]
    clock[0] += 120.0

    started = threading.Event()
    release = threading.Event()

    def blocked_refresh() -> str:
        started.set()
        assert release.wait(timeout=60), "the test never released the refresh"
        monkeypatch.setenv("DATABASE_URL", P9A_B)
        return "new-B"

    monkeypatch.setattr(cache, "_load", blocked_refresh)
    try:
        assert cache.serve() == "old-A"  # type: ignore[attr-defined]
        assert started.wait(timeout=30), "no background refresh started"
    finally:
        release.set()
    _wait_refresh_idle(cache)

    # Switching back must see A's old entry, not the B payload the refresh just
    # loaded. The fixed clock also makes either entry fresh, isolating identity.
    monkeypatch.setenv("DATABASE_URL", P9A_A)
    clock[0] = 1000.0

    def unexpected_load() -> str:
        raise AssertionError("the old A entry was poisoned instead of preserved")

    monkeypatch.setattr(cache, "_load", unexpected_load)
    assert cache.serve() == "old-A"  # type: ignore[attr-defined]

    # The next request under B still recovers by loading B, rather than serving
    # either A entry or the discarded refresh fill.
    monkeypatch.setenv("DATABASE_URL", P9A_B)
    monkeypatch.setattr(cache, "_load", lambda: "payload-B")
    assert cache.serve() == "payload-B"  # type: ignore[attr-defined]


def test_p9a_identity_comes_from_the_actual_connection(
    fresh_state: object | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A -> B -> A around connect cannot relabel B's payload as A's.

    The connector wrapper makes the actual connection B while the environment is
    A both before and after the load. Comparing only the start/end environment
    would miss this; the connection's own identity must participate in the fill.
    """
    cache = fresh_state
    assert cache is not None
    clock, _day = _p9a_state(cache, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", P9A_A)
    connections: list[str] = []

    class FakeConnection:
        def __init__(self, url: str) -> None:
            self.url = url

        def __enter__(self) -> FakeConnection:
            return self

        def __exit__(self, *args: object) -> bool:
            return False

    def fake_connect(url: str) -> FakeConnection:
        connections.append(url)
        return FakeConnection(url)

    monkeypatch.setattr(cache.psycopg, "connect", fake_connect)  # type: ignore[attr-defined]
    monkeypatch.setattr(
        cache,
        "load_gallery",
        lambda conn: "payload-A" if conn.url == P9A_A else "payload-B",
    )
    assert cache.serve() == "payload-A"  # type: ignore[attr-defined]

    # Force a foreground load even though the old A entry exists.
    clock[0] += cache.HARD_EXPIRY_SECONDS + 1.0  # type: ignore[attr-defined]
    real_connect = cache._connect  # type: ignore[attr-defined]

    def switching_connect() -> FakeConnection:
        monkeypatch.setenv("DATABASE_URL", P9A_B)
        conn = real_connect()
        monkeypatch.setenv("DATABASE_URL", P9A_A)
        return conn

    monkeypatch.setattr(cache, "_connect", switching_connect)
    cache.serve()  # type: ignore[attr-defined]

    # Make the old entry fresh again. A correct discard leaves payload-A; the
    # completion-stamping bug returns payload-B under A here.
    monkeypatch.setattr(cache, "_connect", real_connect)
    clock[0] = 1000.0
    monkeypatch.setenv("DATABASE_URL", P9A_A)
    assert cache.serve() == "payload-A"  # type: ignore[attr-defined]
    assert connections[0] == P9A_A
    assert connections[1] == P9A_B


def test_p9a_foreground_load_racing_invalidate_keeps_generation_guard(
    fresh_state: object | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An invalidated foreground fill stays discarded; the next read recovers."""
    cache = fresh_state
    assert cache is not None
    _p9a_state(cache, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", P9A_A)
    started = threading.Event()
    release = threading.Event()

    def slow_load() -> str:
        started.set()
        assert release.wait(timeout=60), "the test never released the load"
        return "stale"

    monkeypatch.setattr(cache, "_load", slow_load)
    results: list[object] = []
    errors: list[Exception] = []

    def read() -> None:
        try:
            results.append(cache.serve())  # type: ignore[attr-defined]
        except Exception as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    thread = threading.Thread(target=read)
    thread.start()
    try:
        assert started.wait(timeout=30), "the foreground load never started"
        cache.invalidate()  # type: ignore[attr-defined]
    finally:
        release.set()
    thread.join(timeout=60)
    assert not thread.is_alive(), "the foreground load never finished"
    assert not errors, errors
    assert len(results) == 1
    assert cache._entry is None  # type: ignore[attr-defined]

    monkeypatch.setattr(cache, "_load", lambda: "fresh")
    assert cache.serve() == "fresh"  # type: ignore[attr-defined]


# --- P9b: the fetch route commits its final pairing work in-handler -----------

#: A synthetic volume and issue no real row can collide with. The volume name
#: normalises to tokens no GCD series carries, so the matcher records a
#: no-candidate verdict and the pairing phase writes only its own rows.
P9B_VOLUME = 990000001
P9B_ISSUE = 990000002
P9B_VOLUME_NAME = "P9b Probe Volume Zqxwv"

#: The probe's rows, table by table, as a fresh connection reads them.
_P9B_TABLES = (
    "cv.volume",
    "cv.issue",
    "cv.issue_status",
    "notification_event",
    "canonical_issue",
    "volume_pairing",
)
_P9B_ZERO = {table: 0 for table in _P9B_TABLES}


def _p9b_rows(conn: psycopg.Connection) -> dict[str, int]:
    """Where the probe's rows stand, counted on the connection given."""
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from cv.volume where cv_volume_id = %s", (P9B_VOLUME,)
        )
        volume = cur.fetchone()[0]
        cur.execute(
            "select count(*) from cv.issue where cv_issue_id = %s", (P9B_ISSUE,)
        )
        issue = cur.fetchone()[0]
        cur.execute(
            "select count(*) from cv.issue_status where cv_issue_id = %s", (P9B_ISSUE,)
        )
        status = cur.fetchone()[0]
        cur.execute(
            "select count(*) from notification_event where cv_volume_id = %s",
            (P9B_VOLUME,),
        )
        event = cur.fetchone()[0]
        cur.execute(
            "select count(*) from canonical_issue where cv_issue_id = %s", (P9B_ISSUE,)
        )
        canonical = cur.fetchone()[0]
        cur.execute(
            "select count(*) from volume_pairing where cv_volume_id = %s",
            (P9B_VOLUME,),
        )
        pairing = cur.fetchone()[0]
    return {
        "cv.volume": volume,
        "cv.issue": issue,
        "cv.issue_status": status,
        "notification_event": event,
        "canonical_issue": canonical,
        "volume_pairing": pairing,
    }


def _p9b_fresh_rows() -> dict[str, int]:
    """The probe's rows as a brand-new connection sees them — committed only."""
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        return _p9b_rows(conn)


def _p9b_seed(db: psycopg.Connection) -> None:
    """The synthetic cv.volume row the fetch route needs in order to answer."""
    with db.cursor() as cur:
        cur.execute(
            "insert into cv.volume (cv_volume_id, name, cv_publisher_id,"
            " publisher_name, count_of_issues) values (%s, %s, %s, %s, %s)",
            (P9B_VOLUME, P9B_VOLUME_NAME, 0, "P9b Probe Publisher", 1),
        )
    db.commit()


def _p9b_undo(db: psycopg.Connection) -> None:
    """Delete exactly the rows the probe can have written, child first."""
    with db.cursor() as cur:
        cur.execute(
            "delete from notification_event where cv_volume_id = %s", (P9B_VOLUME,)
        )
        cur.execute("delete from volume_pairing where cv_volume_id = %s", (P9B_VOLUME,))
        cur.execute("delete from canonical_issue where cv_issue_id = %s", (P9B_ISSUE,))
        cur.execute("delete from cv.issue_status where cv_issue_id = %s", (P9B_ISSUE,))
        cur.execute("delete from cv.issue where cv_issue_id = %s", (P9B_ISSUE,))
        cur.execute("delete from cv.volume where cv_volume_id = %s", (P9B_VOLUME,))
    db.commit()


@pytest.fixture()
def p9b_recorded_fetch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point the in-process app at a one-page recorded issue list, fully offline.

    A recorded transport answers from the file and keeps its budget in memory,
    so the pass spends no ComicVine call and writes no cv.request_log row.
    """
    page = {
        "status_code": 1,
        "error": "OK",
        "number_of_total_results": 1,
        "results": [
            {
                "id": P9B_ISSUE,
                "issue_number": "1",
                "name": None,
                "store_date": None,
                "cover_date": None,
                "image": None,
                "description": None,
            }
        ],
    }
    fixture = tmp_path / "p9b-volume-issues.json"
    fixture.write_text(json.dumps({"pages": [page]}), encoding="utf-8")
    monkeypatch.setenv("LONGBOX_CV_RECORDED", str(fixture))
    monkeypatch.setenv("COMICVINE_API_KEY", "")


def test_the_fetch_route_commits_its_pairing_before_the_response(
    fresh_state: object | None,
    app_client: TestClient,
    db: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    p9b_recorded_fetch: None,
) -> None:
    """The pairing-phase rows are durable when the response arrives.

    The request teardown is made unable to commit — its context exit rolls back
    and closes instead — so only an in-handler commit can put the pairing
    verdict beyond the response. The verdict row is written inside the
    transaction the pairing reads opened (record's own transaction block only
    releases its savepoint), so on the unmodified route it is rolled back at
    teardown and this fails there. The canonical row is durable either way —
    the route's ensure call commits its own outer transaction — and the
    fetch-phase rows committed in-handler before the pairing ran survive too.
    """
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    from longbox.api.deps import _InvalidatingConnection

    def exit_without_commit(self, exc_type, exc_val, exc_tb):  # type: ignore[no-untyped-def]
        """The teardown context exit with the commit replaced by a rollback."""
        if self.closed:
            return None
        try:
            self.rollback()
        finally:
            if not getattr(self, "_pool", None):
                self.close()
        return None

    monkeypatch.setattr(_InvalidatingConnection, "__exit__", exit_without_commit)

    _p9b_seed(db)
    try:
        seeded = _p9b_fresh_rows()
        assert seeded["cv.volume"] == 1 and seeded["cv.issue"] == 0
        response = app_client.post(f"/volumes/{P9B_VOLUME}/fetch")
        assert response.status_code == 202, response.text
        plan = response.json()
        assert plan["queued"] is True
        assert plan["pairing"] is not None
        after = _p9b_fresh_rows()
        # The fetch phase was already committed in-handler; it must survive.
        assert after["cv.issue"] == 1, "the stored issue list did not survive"
        assert after["cv.issue_status"] == 1
        # Manual fetches are silent: new issues store no notification event.
        assert after["notification_event"] == 0
        # The route's ensure call commits its own outer transaction, so the
        # canonical row is durable either way.
        assert after["canonical_issue"] == 1
        # The pairing verdict lives in the transaction the pairing reads opened;
        # only an in-handler commit puts it beyond the response, since the
        # teardown cannot commit it.
        assert after["volume_pairing"] == 1, (
            "the pairing verdict was not committed before the response"
        )
    finally:
        _p9b_undo(db)
    assert _p9b_fresh_rows() == _P9B_ZERO, "the probe left rows behind"


def test_the_fetch_route_invalidates_after_pairing_and_before_the_response(
    fresh_state: object | None,
    app_client: TestClient,
    db: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    p9b_recorded_fetch: None,
) -> None:
    """The invalidation that covers the pairing fires in-handler, pre-response.

    The event log records every invalidate, the moment the pairing verdict is
    built, and the moment the response model is constructed. The unmodified
    route commits nothing after the pairing, so its only post-pairing
    invalidation is the teardown backstop — after the response is built — and
    the ordering assertion fails there.
    """
    cache = fresh_state
    assert cache is not None, "the snapshot module is missing (unmodified code)"

    from longbox.api import gallery_cache
    from longbox.api.routers import volume_fetch

    events: list[str] = []
    real_invalidate = gallery_cache.invalidate
    real_outcome = volume_fetch.pairing_outcome
    real_plan = volume_fetch.FetchPlan

    def recording_invalidate() -> None:
        events.append("invalidate")
        real_invalidate()

    def recording_outcome(*args: object, **kwargs: object) -> object:
        result = real_outcome(*args, **kwargs)
        events.append("pairing-done")
        return result

    class RecordingPlan(real_plan):  # type: ignore[misc, valid-type]
        def __init__(self, **kwargs: object) -> None:
            events.append("response-built")
            super().__init__(**kwargs)

    monkeypatch.setattr(gallery_cache, "invalidate", recording_invalidate)
    monkeypatch.setattr(volume_fetch, "pairing_outcome", recording_outcome)
    monkeypatch.setattr(volume_fetch, "FetchPlan", RecordingPlan)

    _p9b_seed(db)
    try:
        response = app_client.post(f"/volumes/{P9B_VOLUME}/fetch")
        assert response.status_code == 202, response.text
    finally:
        _p9b_undo(db)
    assert _p9b_fresh_rows() == _P9B_ZERO, "the probe left rows behind"

    pairing_at = events.index("pairing-done")
    built_at = events.index("response-built")
    between = [
        index
        for index, event in enumerate(events)
        if event == "invalidate" and pairing_at < index < built_at
    ]
    assert between, f"no invalidation between the pairing and the response: {events}"


def test_the_fetch_route_keeps_the_fetch_and_rolls_back_a_failed_pairing(
    app_client: TestClient,
    db: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    p9b_recorded_fetch: None,
) -> None:
    """A pairing failure still answers 202 and rolls back only its own work.

    Preservation pin, green before and after the in-handler commit: the failure
    is raised after the verdict row is written, so the rollback is exercised
    rather than assumed. The earlier fetch stays durable (it committed
    in-handler before the pairing ran), the canonical row is durable (the
    route's ensure call commits its own outer transaction), the verdict row
    rolls back, and the answer carries no verdict.
    """
    from longbox.matching import pairing as pairing_module

    real_record = pairing_module.record

    def record_then_fail(
        conn: object, cv_volume_id: int, decision: str, **kwargs: object
    ) -> object:
        real_record(conn, cv_volume_id, decision, **kwargs)  # type: ignore[arg-type]
        raise RuntimeError("simulated pairing failure after the verdict was written")

    monkeypatch.setattr(pairing_module, "record", record_then_fail)

    _p9b_seed(db)
    try:
        response = app_client.post(f"/volumes/{P9B_VOLUME}/fetch")
        assert response.status_code == 202, response.text
        plan = response.json()
        assert plan["queued"] is True
        assert plan["pairing"] is None
        after = _p9b_fresh_rows()
        assert after["cv.issue"] == 1, "the durable earlier fetch was rolled back"
        assert after["cv.issue_status"] == 1
        assert after["notification_event"] == 0
        assert after["canonical_issue"] == 1, (
            "the ensure row commits its own transaction and must stay durable"
        )
        assert after["volume_pairing"] == 0, "the failed pairing was not rolled back"
    finally:
        _p9b_undo(db)
    assert _p9b_fresh_rows() == _P9B_ZERO, "the probe left rows behind"


def test_the_fetch_route_does_not_mask_a_pairing_commit_error(
    app_client: TestClient,
    db: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    p9b_recorded_fetch: None,
) -> None:
    """A commit error after the pairing propagates; it is not a pairing verdict.

    The commit that finalizes the pairing is made to fail. The route must answer
    500 — the error propagates out of the handler — not 202 with a null pairing,
    which is what a commit swallowed into the pairing-failure path would answer.
    On the unmodified route no in-handler commit follows the pairing, so the
    response has already gone out as 202 when the teardown commit fails.
    """
    from longbox.api.deps import _InvalidatingConnection
    from longbox.api.routers import volume_fetch

    pairing_done = {"flag": False}
    real_commit = _InvalidatingConnection.commit
    real_outcome = volume_fetch.pairing_outcome

    def commit_after_pairing_fails(self) -> None:  # type: ignore[no-untyped-def]
        if pairing_done["flag"]:
            raise psycopg.OperationalError("simulated commit failure after pairing")
        real_commit(self)

    def outcome_then_flag(*args: object, **kwargs: object) -> object:
        # pair_after_fetch has already returned by the time this wrapper runs.
        pairing_done["flag"] = True
        return real_outcome(*args, **kwargs)

    monkeypatch.setattr(_InvalidatingConnection, "commit", commit_after_pairing_fails)
    monkeypatch.setattr(volume_fetch, "pairing_outcome", outcome_then_flag)

    _p9b_seed(db)
    try:
        response = app_client.post(f"/volumes/{P9B_VOLUME}/fetch")
        assert response.status_code == 500, (
            "a pairing commit error was masked as"
            f" {response.status_code}: {response.text}"
        )
    finally:
        _p9b_undo(db)
    assert _p9b_fresh_rows() == _P9B_ZERO, "the probe left rows behind"


# --- 2. The write paths, end to end over real HTTP ----------------------------


class _ForcedFailure(Exception):
    """A deliberate failure inside a guarded region, to prove the restore."""


def _read_mark_state(db: psycopg.Connection, issue_id: int) -> dict[str, object]:
    """The mark row and the derived character counts a mark moves, exactly.

    A read mark writes `user_issue_read` and refreshes `character_stats` for the
    characters appearing in the issue (D53) — the derived rows. The value
    columns are compared exactly; `updated_at` is the accepted timestamp class
    (it moves on any refresh, values unchanged) and is not captured.
    """
    with db.cursor() as cur:
        cur.execute(
            "select read_at, read_via_edition_id, read_via_kind from user_issue_read"
            " where canonical_issue_id = %s",
            (issue_id,),
        )
        mark = cur.fetchone()
        cur.execute(
            "select distinct coalesce(m.canonical_id, cc.id)"
            " from character_issue ci"
            " join canonical_character cc on cc.id = ci.canonical_character_id"
            " left join character_member m on m.gcd_character_id = cc.gcd_character_id"
            " where ci.gcd_issue_id = (select gcd_issue_id from canonical_issue"
            "                           where id = %s)",
            (issue_id,),
        )
        characters = sorted(int(row[0]) for row in cur.fetchall())
        stats: dict[int, tuple] = {}
        if characters:
            cur.execute(
                "select canonical_id, catalog_issues, owned_issues, read_issues,"
                " persona_shelf_issues from character_stats"
                " where canonical_id = any(%s) order by canonical_id",
                (characters,),
            )
            stats = {int(row[0]): tuple(row[1:]) for row in cur.fetchall()}
    return {"mark": mark, "characters": characters, "stats": stats}


def _restore_read_mark(
    client: httpx.Client, db: psycopg.Connection, issue_id: int
) -> None:
    """Clear the probe's read mark if it landed, whatever the write answered.

    The restore checks the database rather than trusting the response: a write
    that answered an unexpected status may still have landed, and a refused
    write (a missing id) landed nothing. The row is cleared when present; when
    there is nothing to clear the restore stays silent instead of masking the
    original failure with a 404.
    """
    with db.cursor() as cur:
        cur.execute(
            "select 1 from user_issue_read where canonical_issue_id = %s", (issue_id,)
        )
        landed = cur.fetchone() is not None
    if not landed:
        return
    cleared = client.delete(f"/issues/{issue_id}/read")
    assert cleared.status_code == 200, cleared.text


def _series_mark_state(
    db: psycopg.Connection, series_id: int
) -> dict[str, list[tuple]]:
    """The four mark tables' rows for one series, exactly as they stand."""
    state: dict[str, list[tuple]] = {}
    with db.cursor() as cur:
        for table in (
            "user_series_favourite",
            "user_series_tag",
            "user_series_hidden",
            "user_series_next_release",
        ):
            cur.execute(
                f"select * from {table} where canonical_series_id = %s order by 1",
                (series_id,),
            )
            state[table] = [tuple(row) for row in cur.fetchall()]
    return state


def _restore_series_marks(client: httpx.Client, series_id: int) -> None:
    """Attempt every restore, verify each one, and fail loudly if any failed.

    The four restores are independent: one that raises must not stop the others
    from running, and one that answers an unexpected status must not pass
    silently. Every restore is attempted, then the collected failures are
    asserted together.
    """
    failures: list[str] = []
    restores = (
        ("favourite", lambda: client.delete(f"/series/{series_id}/favourite")),
        ("tags", lambda: client.put(f"/series/{series_id}/tags", json={"tags": []})),
        ("hidden", lambda: client.delete(f"/series/{series_id}/hidden")),
        (
            "next-release",
            lambda: client.put(
                f"/series/{series_id}/next-release", json={"date": None}
            ),
        ),
    )
    for label, call in restores:
        try:
            response = call()
        except Exception as exc:  # noqa: BLE001 - collected and asserted below
            failures.append(f"{label} raised {type(exc).__name__}")
            continue
        if response.status_code != 200:
            failures.append(f"{label} answered {response.status_code}")
    assert not failures, "series mark restores failed: " + "; ".join(failures)


def _restore_list(
    client: httpx.Client, db: psycopg.Connection, token: str, list_id: int | None
) -> None:
    """Delete the probe's list, recovering by its unique name when the id is missing.

    The name carries a per-run token, so any list whose name starts with it is
    this test's own — under the original name or the renamed one — and the
    restore can never touch another run's list. The id from the create response
    is used when present; the name recovery covers a response that carried no
    id or an unexpected status. The end state is verified in the database.
    """
    ids: set[int] = set()
    if list_id is not None:
        ids.add(list_id)
    response = client.get("/lists")
    assert response.status_code == 200, response.text
    for entry in response.json():
        if str(entry["name"]).startswith(token):
            ids.add(int(entry["id"]))
    for sid in sorted(ids):
        deleted = client.delete(f"/lists/{sid}")
        assert deleted.status_code in (204, 404), deleted.text
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_reading_list where name like %s", (token + "%",)
        )
        remaining = cur.fetchone()[0]
    assert remaining == 0, "the probe's list was not removed"


def test_read_and_unread_writes_invalidate_the_snapshot(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """A committed read mark moves the next gallery; the unmark moves it back."""
    issue_id, series_id = _unread_issue_with_series(db)
    before = _read_mark_state(db, issue_id)

    status1, payload1 = _get(client)
    assert status1 == 200
    card_before = _card(payload1, series_id)
    assert card_before is not None
    total_before = payload1["total_read"]
    reads_before = card_before["read_count"]

    # The guard opens before the write: a write that answers an unexpected
    # status may still have landed, and the restore must be able to see it.
    try:
        wrote = client.put(f"/issues/{issue_id}/read")
        assert wrote.status_code == 200, wrote.text
        status2, payload2 = _get(client)
        assert status2 == 200
        assert payload2["total_read"] == total_before + 1, (
            "the next gallery did not reflect the committed read"
        )
        card_after = _card(payload2, series_id)
        assert card_after is not None
        assert card_after["read_count"] == reads_before + 1
    finally:
        _restore_read_mark(client, db, issue_id)

    status3, payload3 = _get(client)
    assert status3 == 200
    assert payload3["total_read"] == total_before
    card_restored = _card(payload3, series_id)
    assert card_restored is not None
    assert card_restored["read_count"] == reads_before
    assert _read_mark_state(db, issue_id) == before, (
        "the read mark or its derived character counts did not restore exactly"
    )


def test_list_writes_invalidate_the_snapshot(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """Create, rename and delete a list; each next gallery reflects it."""
    # A per-run token: the name is unique, so a list leaked by an earlier
    # failed run cannot collide with this one (the create would answer 409),
    # and the restore can only ever touch this test's own list.
    token = f"p9 probe {os.urandom(4).hex()}"
    name = token
    status1, payload1 = _get(client)
    assert status1 == 200
    assert all(not entry["name"].startswith(token) for entry in payload1["lists"])

    # The guard opens before the write, and the id is read defensively: a
    # create that answered without an id still gets recovered by name.
    list_id: int | None = None
    try:
        created = client.post("/lists", json={"name": name})
        assert created.status_code == 201, created.text
        body = created.json()
        list_id = body.get("id")
        assert list_id is not None, f"the create answered no id: {body}"
        status2, payload2 = _get(client)
        assert status2 == 200
        assert any(entry["name"] == name for entry in payload2["lists"]), (
            "the next gallery did not reflect the created list"
        )

        renamed = client.patch(f"/lists/{list_id}", json={"name": name + " renamed"})
        assert renamed.status_code == 200, renamed.text
        status3, payload3 = _get(client)
        assert status3 == 200
        names = [entry["name"] for entry in payload3["lists"]]
        assert name + " renamed" in names and name not in names
    finally:
        _restore_list(client, db, token, list_id)

    status4, payload4 = _get(client)
    assert status4 == 200
    assert all(not entry["name"].startswith(token) for entry in payload4["lists"])


def test_series_mark_writes_invalidate_the_snapshot(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """Favourite, tags, hidden and the release override each move the next gallery."""
    series_id = _series_without_marks(db)
    before = _series_mark_state(db, series_id)

    status1, payload1 = _get(client)
    assert status1 == 200
    card = _card(payload1, series_id)
    assert card is not None
    assert card["favourite"] is False and card["tags"] == []
    source_before = card["next_release"]["source"]
    assert source_before != "override"

    try:
        fav = client.put(f"/series/{series_id}/favourite")
        assert fav.status_code == 200, fav.text
        _, payload2 = _get(client)
        assert _card(payload2, series_id)["favourite"] is True

        tags = client.put(f"/series/{series_id}/tags", json={"tags": ["p9-probe"]})
        assert tags.status_code == 200, tags.text
        _, payload3 = _get(client)
        card3 = _card(payload3, series_id)
        assert card3["tags"] == ["p9-probe"]
        assert any(t["tag"] == "p9-probe" for t in payload3["tags"])

        hidden = client.put(f"/series/{series_id}/hidden")
        assert hidden.status_code == 200, hidden.text
        _, payload4 = _get(client)
        assert _card(payload4, series_id) is None, (
            "the hidden card is still on the wall"
        )

        back = client.delete(f"/series/{series_id}/hidden")
        assert back.status_code == 200, back.text
        _, payload5 = _get(client)
        assert _card(payload5, series_id) is not None

        override = client.put(
            f"/series/{series_id}/next-release", json={"date": "2027-01-15"}
        )
        assert override.status_code == 200, override.text
        _, payload6 = _get(client)
        release = _card(payload6, series_id)["next_release"]
        assert release == {"date": "2027-01-15", "source": "override"}
    finally:
        _restore_series_marks(client, series_id)

    _, payload7 = _get(client)
    card7 = _card(payload7, series_id)
    assert card7 is not None
    assert card7["favourite"] is False and card7["tags"] == []
    assert card7["next_release"]["source"] == source_before
    assert _series_mark_state(db, series_id) == before, (
        "the series marks did not restore exactly"
    )


def test_the_read_mark_restores_on_a_forced_failure(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """A failure inside the guarded region still restores the mark exactly.

    The failure is forced after the write landed; the guard must clear the mark
    and the derived character counts must return byte-exact (value columns) to
    their before state.
    """
    issue_id, _series_id = _unread_issue_with_series(db)
    before = _read_mark_state(db, issue_id)
    try:
        wrote = client.put(f"/issues/{issue_id}/read")
        assert wrote.status_code == 200, wrote.text
        raise _ForcedFailure("forced failure after the read mark landed")
    except _ForcedFailure:
        pass  # expected: this is the failure the guard must survive
    finally:
        _restore_read_mark(client, db, issue_id)
    assert _read_mark_state(db, issue_id) == before, (
        "the forced failure left the mark or its derived counts behind"
    )


def test_the_list_restores_on_a_forced_failure(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """A failure after create and rename still removes the list, by name."""
    token = f"p9 probe {os.urandom(4).hex()}"
    list_id: int | None = None
    try:
        created = client.post("/lists", json={"name": token})
        assert created.status_code == 201, created.text
        list_id = created.json().get("id")
        renamed = client.patch(f"/lists/{list_id}", json={"name": token + " renamed"})
        assert renamed.status_code == 200, renamed.text
        raise _ForcedFailure("forced failure after the list was renamed")
    except _ForcedFailure:
        pass  # expected: this is the failure the guard must survive
    finally:
        _restore_list(client, db, token, list_id)
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_reading_list where name like %s", (token + "%",)
        )
        assert cur.fetchone()[0] == 0, "the forced failure left the list behind"


def test_the_series_marks_restore_on_a_forced_failure(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """A failure after all four marks still restores every one of them."""
    series_id = _series_without_marks(db)
    before = _series_mark_state(db, series_id)
    try:
        for call in (
            lambda: client.put(f"/series/{series_id}/favourite"),
            lambda: client.put(
                f"/series/{series_id}/tags", json={"tags": ["p9-probe"]}
            ),
            lambda: client.put(f"/series/{series_id}/hidden"),
            lambda: client.put(
                f"/series/{series_id}/next-release", json={"date": "2027-01-15"}
            ),
        ):
            response = call()
            assert response.status_code == 200, response.text
        raise _ForcedFailure("forced failure after all four marks landed")
    except _ForcedFailure:
        pass  # expected: this is the failure the guard must survive
    finally:
        _restore_series_marks(client, series_id)
    assert _series_mark_state(db, series_id) == before, (
        "the forced failure left a series mark behind"
    )


def test_the_series_restore_attempts_every_mark_even_when_one_fails(
    client: httpx.Client, db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One failing restore neither stops the others nor passes silently.

    The favourite restore is made to raise; the guard must still attempt and
    verify the other three, and must fail loudly about the one that failed.
    """
    series_id = _series_without_marks(db)
    before = _series_mark_state(db, series_id)
    real_delete = client.delete

    def delete_but_favourite_fails(path: str, **kwargs: object) -> httpx.Response:
        if path.endswith("/favourite"):
            raise RuntimeError("simulated restore failure")
        return real_delete(path, **kwargs)

    monkeypatch.setattr(client, "delete", delete_but_favourite_fails)
    try:
        with pytest.raises(AssertionError, match="series mark restores failed"):
            try:
                for call in (
                    lambda: client.put(f"/series/{series_id}/favourite"),
                    lambda: client.put(
                        f"/series/{series_id}/tags", json={"tags": ["p9-probe"]}
                    ),
                    lambda: client.put(f"/series/{series_id}/hidden"),
                    lambda: client.put(
                        f"/series/{series_id}/next-release",
                        json={"date": "2027-01-15"},
                    ),
                ):
                    response = call()
                    assert response.status_code == 200, response.text
                raise _ForcedFailure("forced failure after all four marks landed")
            except _ForcedFailure:
                pass
            finally:
                _restore_series_marks(client, series_id)

        # The guard surfaced the favourite failure; the other three restores ran.
        mid = _series_mark_state(db, series_id)
        assert len(mid["user_series_favourite"]) == 1, (
            "the failed restore should have left the favourite set"
        )
        assert mid["user_series_tag"] == []
        assert mid["user_series_hidden"] == []
        assert mid["user_series_next_release"] == []
    finally:
        # Clean up the leftover with the real delete even if a mid-state
        # assertion fails; the state is exact again.
        cleaned = real_delete(f"/series/{series_id}/favourite")
        assert cleaned.status_code == 200, cleaned.text
    assert _series_mark_state(db, series_id) == before


def test_an_unauthorized_read_is_refused_with_a_populated_cache(
    client: httpx.Client, server: str
) -> None:
    """Over real HTTP: the gate refuses before the snapshot is ever consulted."""
    status1, _payload1 = _get(client)
    assert status1 == 200  # populates the snapshot in the server process

    with httpx.Client(base_url=server, timeout=60.0) as anonymous:
        refused = anonymous.get(GALLERY)
        assert refused.status_code == 401
        assert refused.json() == {"detail": "session token required"}
