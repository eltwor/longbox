"""M26 done-check: every view has a URL, and Back, forward and bookmarks work."""

from __future__ import annotations

import os

import httpx
import psycopg

from support import jsdom

# 52 (2006): owned, enriched, 52 stored issues. The volume a URL opens.
VOLUME = 18053
MONTH = "2026-11"
QUERY = "batman"


SERVER_DEADLINE = 30.0


def digest(conn: psycopg.Connection, table: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by t::text), '')) from {table} t"
        )
        return cur.fetchone()


def log_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


def pick_ids(conn: psycopg.Connection) -> dict[str, int]:
    """A real shelf issue, character and creator to deep-link to."""
    with conn.cursor() as cur:
        cur.execute(
            "select ci.id from canonical_issue ci "
            "join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id "
            "and ic.orphaned_at is null "
            "join cv.issue i on i.cv_issue_id = ci.cv_issue_id "
            "where i.cv_volume_id = %s order by ci.id limit 1",
            (VOLUME,),
        )
        issue = cur.fetchone()
        assert issue, "the fixture volume has no shelf issue"

        cur.execute(
            "select canonical_character_id from character_issue "
            "join canonical_issue on canonical_issue.gcd_issue_id = "
            "character_issue.gcd_issue_id "
            "group by 1 order by count(*) desc limit 1"
        )
        character = cur.fetchone()

        cur.execute(
            "select canonical_creator_id from creator_issue "
            "group by 1 order by count(*) desc limit 1"
        )
        creator = cur.fetchone()

    return {
        "issue": issue[0],
        "character": character[0],
        "creator": creator[0],
    }


def test_every_view_has_a_url(server: str, db: psycopg.Connection) -> None:
    ids = pick_ids(db)
    log_before = log_count(db)
    reads_before = digest(db, "user_issue_read")

    # D36: the first card in the volume's "Collected in" row, read from the same
    # payload the page gets — the card links to that book's page.
    edition = httpx.get(f"{server}/volumes/{VOLUME}/page").json()["editions"][0]

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": server,
            "LONGBOX_TEST_VOLUME": str(VOLUME),
            "LONGBOX_TEST_EDITION": str(edition["edition_id"]),
            "LONGBOX_TEST_EDITION_NAME": edition["name"],
            "LONGBOX_TEST_EDITION_KIND": edition["kind_label"],
            "LONGBOX_TEST_ISSUE": str(ids["issue"]),
            "LONGBOX_TEST_CHARACTER": str(ids["character"]),
            "LONGBOX_TEST_CREATOR": str(ids["creator"]),
            "LONGBOX_TEST_MONTH": MONTH,
            "LONGBOX_TEST_QUERY": QUERY,
        }
    )
    result = jsdom("src/routes.test.tsx", env=env, timeout=600)
    for line in result.stdout.splitlines():
        if "REQUESTS" in line:
            print(line.strip())
    assert result.returncode == 0, result.stdout + result.stderr

    # The views are reads: nothing was written while walking the whole route table.
    assert log_count(db) == log_before
    assert digest(db, "user_issue_read") == reads_before
