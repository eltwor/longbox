"""R3: the notification bell and inbox, against a real uvicorn on the copy.

The jsdom half mounts the real ``LibraryPage`` against the server this module
spawns. Synthetic notification rows are inserted into the test copy for the
flow (desktop and 390x844 bell, drawer row, deep link, newest-first list, Open
read-then-navigate with a null canonical series, Dismiss hide, badge refresh,
no view-side read marking, error state, event-specific control names, same-tick
double-press dedupe, and an out-of-band insert that must show on the first
route change) and removed in teardown. The empty state runs in a second jsdom
invocation after the synthetic rows are gone.

Zero ComicVine calls: the module records ``cv.request_log`` before and after
every test and asserts it did not move.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import psycopg
import pytest

from support import (
    SECRET,
    database_url,
    free_port,
    jsdom,
    token as support_token,
)

SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": None}

VOLUME_SERIES = 993_960_001
NAME_SERIES = "Synthetic Notification Signal"
VOLUME_OFFSHELF = 993_960_002
NAME_OFFSHELF = "Synthetic Offshelf Quarterly"
VOLUME_DISMISS = 993_960_003
NAME_DISMISS = "Synthetic Dismiss Monthly"
VOLUME_VIEW_ONLY = 993_960_004
NAME_VIEW_ONLY = "Synthetic Inbox Only Weekly"
VOLUME_LATE = 993_960_005
NAME_LATE = "Synthetic Late Arrival Special"

SYNTH_VOLUMES = (
    VOLUME_SERIES,
    VOLUME_OFFSHELF,
    VOLUME_DISMISS,
    VOLUME_VIEW_ONLY,
    VOLUME_LATE,
)

SERIES_PAYLOAD_ISSUES = (
    {"cv_issue_id": 993_960_101, "issue_number": "1"},
    {"cv_issue_id": 993_960_102, "issue_number": "2"},
)
OFFSHELF_PAYLOAD_ISSUES = (
    {"cv_issue_id": 993_960_103, "issue_number": "3"},
)
DISMISS_PAYLOAD_ISSUES = (
    {"cv_issue_id": 993_960_104, "issue_number": "4"},
)
VIEW_ONLY_PAYLOAD_ISSUES = (
    {"cv_issue_id": 993_960_105, "issue_number": "5"},
)
LATE_PAYLOAD_ISSUES = (
    {"cv_issue_id": 993_960_106, "issue_number": "6"},
)


def cleanup(conn: psycopg.Connection) -> None:
    """Remove every synthetic row this module wrote."""
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "delete from notification_event where cv_volume_id = any(%s)",
            (list(SYNTH_VOLUMES),),
        )
    conn.commit()


def insert_event(
    conn: psycopg.Connection,
    *,
    volume: int,
    name: str,
    canonical_series_id: int | None,
    issues: tuple[dict[str, object], ...],
    created_at: datetime,
) -> None:
    payload = {
        "cv_volume_id": volume,
        "volume_name": name,
        "canonical_series_id": canonical_series_id,
        "new_issues": list(issues),
    }
    newest = max(int(item["cv_issue_id"]) for item in issues)
    with conn.cursor() as cur:
        cur.execute(
            "insert into notification_event "
            "(kind, cv_volume_id, canonical_series_id, newest_cv_issue_id, "
            " payload, created_at) "
            "values (%s, %s, %s, %s, %s::jsonb, %s)",
            (
                "new_issues",
                volume,
                canonical_series_id,
                newest,
                json.dumps(payload),
                created_at,
            ),
        )
    conn.commit()


def seed(conn: psycopg.Connection) -> None:
    """Four unread events, newest first: one with series, three without."""
    base = datetime.now(UTC)
    insert_event(
        conn,
        volume=VOLUME_SERIES,
        name=NAME_SERIES,
        canonical_series_id=993_961,
        issues=SERIES_PAYLOAD_ISSUES,
        created_at=base - timedelta(minutes=2),
    )
    insert_event(
        conn,
        volume=VOLUME_OFFSHELF,
        name=NAME_OFFSHELF,
        canonical_series_id=None,
        issues=OFFSHELF_PAYLOAD_ISSUES,
        created_at=base - timedelta(minutes=3),
    )
    insert_event(
        conn,
        volume=VOLUME_DISMISS,
        name=NAME_DISMISS,
        canonical_series_id=None,
        issues=DISMISS_PAYLOAD_ISSUES,
        created_at=base - timedelta(minutes=4),
    )
    insert_event(
        conn,
        volume=VOLUME_VIEW_ONLY,
        name=NAME_VIEW_ONLY,
        canonical_series_id=None,
        issues=VIEW_ONLY_PAYLOAD_ISSUES,
        created_at=base - timedelta(minutes=5),
    )


def request_log_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return int(cur.fetchone()[0])


def jsdom_env(client: httpx.Client, **extra: str) -> dict[str, str]:
    session_token = support_token(client)
    assert session_token, "the session response set no token"
    env = {
        "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
        "LONGBOX_TEST_TOKEN": session_token,
        "LONGBOX_TEST_NOTIFY_VOLUME_SERIES": str(VOLUME_SERIES),
        "LONGBOX_TEST_NOTIFY_VOLUME_OFFSHELF": str(VOLUME_OFFSHELF),
        "LONGBOX_TEST_NOTIFY_VOLUME_DISMISS": str(VOLUME_DISMISS),
        "LONGBOX_TEST_NOTIFY_VOLUME_VIEW_ONLY": str(VOLUME_VIEW_ONLY),
        "LONGBOX_TEST_NOTIFY_VOLUME_LATE": str(VOLUME_LATE),
        "LONGBOX_TEST_NOTIFY_NAME_SERIES": NAME_SERIES,
        "LONGBOX_TEST_NOTIFY_NAME_OFFSHELF": NAME_OFFSHELF,
        "LONGBOX_TEST_NOTIFY_NAME_DISMISS": NAME_DISMISS,
        "LONGBOX_TEST_NOTIFY_NAME_VIEW_ONLY": NAME_VIEW_ONLY,
        "LONGBOX_TEST_NOTIFY_NAME_LATE": NAME_LATE,
    }
    env.update(extra)
    return env


def delete_late(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "delete from notification_event where cv_volume_id = %s",
            (VOLUME_LATE,),
        )
    conn.commit()


@contextmanager
def control_server() -> Iterator[str]:
    """Let the jsdom spec make a real out-of-band DB change while it runs."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler name
            if self.path not in ("/insert", "/cleanup"):
                self.send_response(404)
                self.end_headers()
                return
            try:
                with psycopg.connect(database_url()) as conn:
                    delete_late(conn)
                    if self.path == "/insert":
                        insert_event(
                            conn,
                            volume=VOLUME_LATE,
                            name=NAME_LATE,
                            canonical_series_id=None,
                            issues=LATE_PAYLOAD_ISSUES,
                            created_at=datetime.now(UTC),
                        )
            except Exception:
                self.send_response(500)
                self.end_headers()
                return
            self.send_response(204)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    port = free_port()
    server = HTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture(scope="module")
def db() -> Iterator[psycopg.Connection]:
    with psycopg.connect(database_url()) as conn:
        cleanup(conn)
        try:
            yield conn
        finally:
            cleanup(conn)


@pytest.fixture(autouse=True)
def zero_comicvine_calls() -> Iterator[None]:
    """No ComicVine call: cv.request_log never moves for these tests."""
    with psycopg.connect(database_url()) as check:
        before = request_log_count(check)
    yield
    with psycopg.connect(database_url()) as check:
        after = request_log_count(check)
    assert after == before, "the notification page moved cv.request_log"


def test_the_bell_inbox_and_actions_against_the_real_page(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    cleanup(db)
    seed(db)
    try:
        with control_server() as control:
            result = jsdom(
                "src/notifications.test.tsx",
                env=jsdom_env(client, LONGBOX_TEST_NOTIFY_CONTROL=control),
                timeout=900,
            )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "7 passed" in result.stdout, result.stdout

        with db.cursor() as cur:
            cur.execute(
                "select cv_volume_id, read_at, dismissed_at "
                "from notification_event where cv_volume_id = any(%s)",
                (list(SYNTH_VOLUMES),),
            )
            rows = {
                int(row[0]): (row[1], row[2]) for row in cur.fetchall()
            }
        assert set(rows) == {
            VOLUME_SERIES,
            VOLUME_OFFSHELF,
            VOLUME_DISMISS,
            VOLUME_VIEW_ONLY,
        }, rows
        assert VOLUME_LATE not in rows, "the out-of-band row was not cleaned up"
        # Viewing and the untouched series event mark nothing read.
        assert rows[VOLUME_SERIES] == (None, None), rows[VOLUME_SERIES]
        assert rows[VOLUME_VIEW_ONLY] == (None, None), rows[VOLUME_VIEW_ONLY]
        # Open marked read and kept the null-series event visible.
        assert rows[VOLUME_OFFSHELF][0] is not None, "Open did not mark read"
        assert rows[VOLUME_OFFSHELF][1] is None, "Open dismissed the event"
        # Dismiss stamped dismissed_at and left the read state alone.
        assert rows[VOLUME_DISMISS][0] is None, rows[VOLUME_DISMISS]
        assert rows[VOLUME_DISMISS][1] is not None, "Dismiss did not hide the event"

        visible = client.get("/notifications", params={"limit": 200})
        assert visible.status_code == 200, visible.text
        payload = visible.json()
        visible_volumes = {event["cv_volume_id"] for event in payload["events"]}
        assert VOLUME_OFFSHELF in visible_volumes, "a read event left the list"
        assert VOLUME_DISMISS not in visible_volumes, "a dismissed event stayed visible"
        assert VOLUME_VIEW_ONLY in visible_volumes
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from notification_event "
                "where read_at is null and dismissed_at is null"
            )
            expected_unread = int(cur.fetchone()[0])
        assert payload["unread_count"] == expected_unread
    finally:
        cleanup(db)


def test_the_empty_state_against_the_real_page(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    cleanup(db)
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from notification_event where dismissed_at is null"
        )
        visible = int(cur.fetchone()[0])
    assert visible == 0, (
        "the test copy has unrelated visible notification rows; "
        "the empty state cannot be pinned here"
    )
    result = jsdom(
        "src/notifications.test.tsx",
        env=jsdom_env(client, LONGBOX_TEST_NOTIFICATIONS_EMPTY="1"),
        timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout, result.stdout
