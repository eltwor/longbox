"""P3: the bell's unread-count read, against a real uvicorn on the test copy.

The jsdom half mounts the real ``LibraryPage`` (and, for the gate case, the
real ``App`` over a stubbed fetch). Synthetic notification rows are seeded for
the run — three unread, one read, one dismissed — and removed in teardown; an
out-of-band insert through a control server proves the badge freshens on the
next route change. Zero ComicVine calls: the module records ``cv.request_log``
before and after every test and asserts it did not move.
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

VOLUME_A = 993_950_001
VOLUME_B = 993_950_002
VOLUME_C = 993_950_003
VOLUME_READ = 993_950_004
VOLUME_DISMISSED = 993_950_005
VOLUME_LATE = 993_950_006

SYNTH_VOLUMES = (
    VOLUME_A,
    VOLUME_B,
    VOLUME_C,
    VOLUME_READ,
    VOLUME_DISMISSED,
    VOLUME_LATE,
)

#: Three unread events; the read and dismissed rows never count.
EXPECTED_UNREAD = 3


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
    newest: int,
    created_at: datetime,
    read_at: datetime | None = None,
    dismissed_at: datetime | None = None,
) -> None:
    payload = {
        "cv_volume_id": volume,
        "volume_name": f"Synthetic P3 volume {volume}",
        "canonical_series_id": None,
        "new_issues": [{"cv_issue_id": newest, "issue_number": "1"}],
    }
    with conn.cursor() as cur:
        cur.execute(
            "insert into notification_event "
            "(kind, cv_volume_id, canonical_series_id, newest_cv_issue_id, "
            " payload, created_at, read_at, dismissed_at) "
            "values (%s, %s, null, %s, %s::jsonb, %s, %s, %s)",
            (
                "new_issues",
                volume,
                newest,
                json.dumps(payload),
                created_at,
                read_at,
                dismissed_at,
            ),
        )
    conn.commit()


def seed(conn: psycopg.Connection) -> None:
    """Three unread, one read, one dismissed — the bell must count three."""
    base = datetime.now(UTC)
    for index, volume in enumerate((VOLUME_A, VOLUME_B, VOLUME_C)):
        insert_event(
            conn,
            volume=volume,
            newest=993_950_101 + index,
            created_at=base - timedelta(minutes=index + 1),
        )
    insert_event(
        conn,
        volume=VOLUME_READ,
        newest=993_950_104,
        created_at=base - timedelta(minutes=10),
        read_at=base - timedelta(minutes=5),
    )
    insert_event(
        conn,
        volume=VOLUME_DISMISSED,
        newest=993_950_105,
        created_at=base - timedelta(minutes=20),
        dismissed_at=base - timedelta(minutes=5),
    )


def delete_late(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "delete from notification_event where cv_volume_id = %s",
            (VOLUME_LATE,),
        )
    conn.commit()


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
        "LONGBOX_TEST_UNREAD_EXPECTED": str(EXPECTED_UNREAD),
    }
    env.update(extra)
    return env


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
                            newest=993_950_106,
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
    assert after == before, "the unread-count page moved cv.request_log"


def test_the_bell_count_reads_against_the_real_page(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    cleanup(db)
    seed(db)
    try:
        with control_server() as control:
            result = jsdom(
                "src/unread_count.test.tsx",
                env=jsdom_env(client, LONGBOX_TEST_UNREAD_CONTROL=control),
                timeout=900,
            )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "4 passed" in result.stdout, result.stdout

        # The seeded state is what the spec was told to expect, and the
        # out-of-band row was cleaned up.
        with db.cursor() as cur:
            cur.execute(
                "select cv_volume_id, read_at, dismissed_at "
                "from notification_event where cv_volume_id = any(%s)",
                (list(SYNTH_VOLUMES),),
            )
            rows = {int(row[0]): (row[1], row[2]) for row in cur.fetchall()}
        assert set(rows) == {
            VOLUME_A,
            VOLUME_B,
            VOLUME_C,
            VOLUME_READ,
            VOLUME_DISMISSED,
        }, rows
        assert VOLUME_LATE not in rows, "the out-of-band row was not cleaned up"
        for volume in (VOLUME_A, VOLUME_B, VOLUME_C):
            assert rows[volume] == (None, None), rows[volume]
        assert rows[VOLUME_READ][0] is not None
        assert rows[VOLUME_DISMISSED][1] is not None

        # HTTP-level parity on the seeded state: the count endpoint answers
        # just unread_count, and it equals the stream's own count.
        counted = client.get("/notifications/unread-count")
        assert counted.status_code == 200, counted.text
        assert counted.json() == {"unread_count": EXPECTED_UNREAD}
        stream = client.get("/notifications", params={"limit": 200}).json()
        assert stream["unread_count"] == EXPECTED_UNREAD
        assert len(stream["events"]) == EXPECTED_UNREAD + 1  # the read event stays visible
    finally:
        cleanup(db)
