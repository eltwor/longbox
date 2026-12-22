"""D58/D65 done-check: the feedback a mutation gives, against a real server."""

from __future__ import annotations

import os

import httpx
import psycopg

from tests.user_state import restoring

from support import jsdom

MISSING_ISSUE = 999_999_999

#: The volume the scroller case draws: Batman (1940), 716 issues and plenty unread.
VOLUME = 796

#: The one table a successful toggle writes.
TABLES = ("user_issue_read",)


SERVER_DEADLINE = 30.0


def unread_in(conn: psycopg.Connection, volume: int) -> int:
    """Issues of that volume on the shelf, and how many of them nobody has read."""
    with conn.cursor() as cur:
        cur.execute(
            "select count(*), count(*) filter (where r.canonical_issue_id is null)"
            " from canonical_issue ci"
            " join canonical_series cs on cs.id = ci.canonical_series_id"
            " left join user_issue_read r on r.canonical_issue_id = ci.id"
            " where cs.cv_volume_id = %s",
            (volume,),
        )
        total, unread = cur.fetchone()
    assert total, f"volume {volume} has no canonical issue on the shelf"
    return unread


def request_log(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


def test_the_feedback_a_write_gives(server: str, db: psycopg.Connection) -> None:
    assert unread_in(db, VOLUME) >= 2, (
        f"volume {VOLUME} has fewer than two unread issues, so the scroller case has "
        f"nothing to toggle and put back"
    )
    log_before = request_log(db)
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": server,
            "LONGBOX_TEST_VOLUME": str(VOLUME),
        }
    )
    with restoring(db, TABLES) as touched:
        result = jsdom("src/mutation_feedback.test.tsx", env=env, timeout=900)
        # Whatever the run managed to do, the rows it named are put back as they were:
        # a test that died between the mark and the unmark leaves nothing behind.
        for line in result.stdout.splitlines():
            if "TOUCHED" in line:
                touched.add("user_issue_read", int(line.split("TOUCHED", 1)[1].strip()))
        assert result.returncode == 0, result.stdout + result.stderr

    # The refusal in that file was the server's, not a stub's: a request nobody can
    # satisfy is still a request nobody routed to ComicVine.
    assert request_log(db) == log_before
    assert httpx.put(f"{server}/issues/{MISSING_ISSUE}/read", timeout=10.0).status_code == 404
    assert request_log(db) == log_before
