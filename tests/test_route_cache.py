"""D52 done-check: the page keeps what it has read, and asks early."""

from __future__ import annotations

import os

import httpx
import psycopg

from tests.user_state import restoring

from support import jsdom, token as _token

SECRET = "d52-route-cache-secret"

#: The one table D73's read mark writes.
TABLES = ("user_issue_read",)


SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": None}


def request_log_mark(db: psycopg.Connection) -> tuple[int, int]:
    with db.cursor() as cur:
        cur.execute("select count(*), coalesce(max(id), 0) from cv.request_log")
        count, newest = cur.fetchone()
    return int(count), int(newest)


def vitest(
    client: httpx.Client, files: list[str], extra: dict[str, str] | None = None
) -> None:
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            # A series that exists: the one mutation in the file un-favourites it, and
            # a DELETE with no row changes nothing.
            "LONGBOX_TEST_SERIES": "41",
        }
    )
    env.update(extra or {})
    result = jsdom(*files, env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_store_keeps_what_it_reads(client: httpx.Client) -> None:
    """The module's own rules: kept by URL, shared while moving, marked as a prefetch."""
    vitest(client, ["src/lib/cache.test.ts"])


def unread_in_library(client: httpx.Client, db: psycopg.Connection) -> int:
    """An issue the Library already draws and nobody has read: the row the race writes."""
    body = client.get("/library", timeout=120.0).json()
    drawn = [int(issue["canonical_issue_id"]) for issue in body.get("issues", [])]
    assert drawn, "the Library draws no issue at all"
    with db.cursor() as cur:
        for issue in drawn:
            cur.execute(
                "select 1 from user_issue_read where canonical_issue_id = %s", (issue,)
            )
            if cur.fetchone() is None:
                return issue
    raise AssertionError("every issue the Library draws is already read")


def test_the_views_read_early_and_write_through(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The cache in front of the real API, with `LibraryPage` and `App` mounted on top."""
    issue = unread_in_library(client, db)
    before = request_log_mark(db)
    with restoring(db, TABLES) as touched:
        # Named before the run, so a suite that dies mid-race still puts the row back.
        touched.add("user_issue_read", issue)
        vitest(
            client,
            ["src/route_cache.test.tsx"],
            {"LONGBOX_TEST_READ_ISSUE": str(issue)},
        )
    assert request_log_mark(db) == before, "a view asked a source for something"
