"""R8+R10: Web Push, phone side — the service worker and the Notifications toggle.

Three vitest specs, wrapped per the tests/ pattern:

1. ``src/sw.test.ts`` — pure, no server: the real ``public/sw.js`` executed in
   a ``node:vm`` sandbox with a mocked worker scope. Pins the push ->
   showNotification mapping (title, body, data, the app/cover icon) and the
   notificationclick -> close + openWindow resolution of the relative
   ``data.url`` against the app origin.
2. ``src/push_toggle.test.tsx`` — the real ``LibraryPage`` at
   ``#/notifications`` against a real uvicorn on the local test copy, with
   ONLY the browser push APIs mocked (``navigator.serviceWorker``,
   ``pushManager``, ``Notification`` — jsdom has none of them). Every API call
   is real: the VAPID key comes from the server's own endpoint, the subscribe
   POST stores the synthetic row, the unsubscribe POST deletes it, and the
   spec proves both through the public API. Covered: the toggle render and
   placement, the subscribe flow (permission -> key fetch ->
   ``pushManager.subscribe`` with the served key as bytes -> POST with the
   exact ``toJSON`` shape), the unsubscribe flow, the permission-denied,
   no-service-worker and unconfigured-server states, and the same-tick
   double-press guard.
3. ``src/push_toggle_optimistic.test.tsx`` — R8b's focused timing spec, wired
   in by R10: the toggle flips synchronously on tap (controlled deferred
   promises) and reverts only on failure.

The gate is ON (``SERVER_SECRET``) and the VAPID public key is the same
synthetic test key ``tests/test_push.py`` pins — the real one from ``.env``
is overridden and the private key removed, so no real key material reaches
this server. No push-service network call is possible: ``LONGBOX_PUSH_MODE``
is ``off`` (conftest) and no notification event is recorded here. Synthetic
subscription rows are removed in teardown, and ``cv.request_log`` is asserted
unchanged around every test.
"""

from __future__ import annotations

from collections.abc import Iterator

import psycopg
import pytest

from support import SECRET, database_url, jsdom, token as support_token

SERVER_SECRET = SECRET

#: The synthetic test public key, identical to the one tests/test_push.py
#: pins. Test-only material; the real keypair lives in the gitignored .env
#: and never appears in this repo.
TEST_PUBLIC_KEY = (
    "BNXNPHGpUuaI64-YyfEZEk0re23Z4HHijI9xt2lUZEwp2niIeq0ryxGj9ElymF87j3cKhzxOhUA9DtA6xKMeMQc"
)

SERVER_ENV = {
    "LONGBOX_VAPID_PUBLIC_KEY": TEST_PUBLIC_KEY,
    "LONGBOX_VAPID_PRIVATE_KEY": None,
}

#: The synthetic endpoints the mocked browsers subscribe with.
ENDPOINT = "https://push.example.test/sub/r8-phone"
OPTIMISTIC_ENDPOINT = "https://push.example.test/sub/r8b-optimistic"
ENDPOINTS = (ENDPOINT, OPTIMISTIC_ENDPOINT)


def cleanup(conn: psycopg.Connection) -> None:
    """Remove every synthetic row this module wrote."""
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "delete from push_subscription where endpoint = any(%s)",
            (list(ENDPOINTS),),
        )
    conn.commit()


def request_log_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return int(cur.fetchone()[0])


@pytest.fixture(autouse=True)
def zero_comicvine_calls() -> Iterator[None]:
    """No ComicVine call: cv.request_log never moves for these tests."""
    with psycopg.connect(database_url()) as check:
        before = request_log_count(check)
    yield
    with psycopg.connect(database_url()) as check:
        after = request_log_count(check)
    assert after == before, "the push phone tests moved cv.request_log"


def test_the_service_worker_maps_push_and_notification_click() -> None:
    result = jsdom("src/sw.test.ts", timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "6 passed" in result.stdout, result.stdout


def test_the_notifications_toggle_flows_against_the_real_api(
    client, db: psycopg.Connection
) -> None:
    cleanup(db)
    try:
        session_token = support_token(client)
        assert session_token, "the session response set no token"
        env = {
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": session_token,
            "LONGBOX_TEST_VAPID_PUBLIC_KEY": TEST_PUBLIC_KEY,
        }
        result = jsdom("src/push_toggle.test.tsx", env=env, timeout=900)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "8 passed" in result.stdout, result.stdout
    finally:
        cleanup(db)

    with db.cursor() as cur:
        cur.execute(
            "select count(*) from push_subscription where endpoint = any(%s)",
            (list(ENDPOINTS),),
        )
        leftover = int(cur.fetchone()[0])
    assert leftover == 0, "a synthetic subscription row survived the run"


def test_the_optimistic_push_toggle_flips_without_waiting(
    client, db: psycopg.Connection
) -> None:
    cleanup(db)
    try:
        session_token = support_token(client)
        assert session_token, "the session response set no token"
        env = {
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": session_token,
            "LONGBOX_TEST_VAPID_PUBLIC_KEY": TEST_PUBLIC_KEY,
        }
        result = jsdom("src/push_toggle_optimistic.test.tsx", env=env, timeout=900)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "7 passed" in result.stdout, result.stdout
    finally:
        cleanup(db)

    with db.cursor() as cur:
        cur.execute(
            "select count(*) from push_subscription where endpoint = any(%s)",
            (list(ENDPOINTS),),
        )
        leftover = int(cur.fetchone()[0])
    assert leftover == 0, "a synthetic subscription row survived the run"
