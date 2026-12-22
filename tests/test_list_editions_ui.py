"""D168 done-check: a whole book is added to a reading list from step 1's Editions group."""

from __future__ import annotations

import os
from datetime import datetime

import httpx
import psycopg

from support import jsdom, token as _token

SECRET = "d168-book-add-secret"
UNKNOWN_ID = 999_999_999
TABLES = ("user_reading_list", "user_reading_list_issue", "user_issue_read")
#: The name step 1 is searched with. "superman" finds books whose printed title contains
#: it, and the smallest of those that spans volumes is the one the spec is handed.
SEARCH_TERM = "superman"


SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": ""}


def digest(conn: psycopg.Connection, table: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by t::text), '')) from {table} t"
        )
        return cur.fetchone()[0]


def snapshot(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    return {table: digest(conn, table) for table in TABLES}


def lists_named(client: httpx.Client, name: str) -> list[dict]:
    response = client.get("/lists")
    assert response.status_code == 200
    return [item for item in response.json() if item["name"] == name]


def test_a_book_is_added_from_step_one(
    client: httpx.Client, server: str, db: psycopg.Connection
) -> None:
    stamp = f"d168-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"
    before = snapshot(db)
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]

    created = client.post("/lists", json={"name": stamp})
    assert created.status_code == 201, created.text
    list_id = created.json()["id"]

    try:
        # The book the walk adds: the smallest one whose title matches the term AND whose
        # contents span more than one volume — the arc case, shortest run to assert.
        books = client.get(
            f"/lists/{list_id}/candidates", params={"q": SEARCH_TERM}, timeout=60.0
        )
        assert books.status_code == 200, books.text
        spanning = [row for row in books.json()["editions"] if row["volume_count"] >= 2]
        assert spanning, f"no book matching {SEARCH_TERM!r} spans volumes"
        book = min(spanning, key=lambda row: (row["issue_count"], row["edition_id"]))
        assert book["issue_count"] > 1 and book["volume_count"] > 1

        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": server,
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_LIST_ID": str(list_id),
                "LONGBOX_TEST_LIST_NAME": stamp,
                "LONGBOX_TEST_LISTS": str(len(client.get("/lists").json())),
                "LONGBOX_TEST_EDITION": str(book["edition_id"]),
                "LONGBOX_TEST_EDITION_NAME": book["name"],
                "LONGBOX_TEST_EDITION_ISSUES": str(book["issue_count"]),
                "LONGBOX_TEST_EDITION_VOLUMES": str(book["volume_count"]),
                "LONGBOX_TEST_EDITION_SEARCH": SEARCH_TERM,
            }
        )
        result = jsdom("src/list_editions.test.tsx", env=env, timeout=600)
        assert result.returncode == 0, result.stdout + result.stderr

        # --- what the one click wrote ----------------------------------------
        found = lists_named(client, stamp)
        assert len(found) == 1, "the test's list is gone"
        assert found[0]["issue_count"] == book["issue_count"]

        detail = client.get(f"/lists/{list_id}", timeout=60.0)
        assert detail.status_code == 200
        issues = detail.json()["issues"]
        assert [issue["position"] for issue in issues] == list(
            range(1, book["issue_count"] + 1)
        )
        # The book once, not twice: the second press was a re-add and moved nothing.
        assert len({issue["canonical_issue_id"] for issue in issues}) == len(issues)
        # D210: one group named after the book, and every entry filed under it — so the
        # pane draws one row for the whole book whatever volumes it spans.
        groups = detail.json()["groups"]
        assert len(groups) == 1, groups
        assert groups[0]["name"] == book["name"]
        assert groups[0]["issue_count"] == book["issue_count"]
        assert {issue["group_id"] for issue in issues} == {groups[0]["id"]}
        # The entries still come from the book's own volumes, which is the fact the
        # group's row states and the pills inside it name.
        assert len({issue["series_id"] for issue in issues}) == book["volume_count"]
        assert all(issue["series_name"] and issue["issue_number"] for issue in issues)

        # The group's own badge agrees with the rows: the book is held, in full.
        after = client.get(
            f"/lists/{list_id}/candidates", params={"q": SEARCH_TERM}, timeout=60.0
        ).json()["editions"]
        held = [row for row in after if row["edition_id"] == book["edition_id"]]
        assert held and held[0]["in_list"] == book["issue_count"], held

        # M27: the new route is a write, so it is behind the cookie like the others.
        assert (
            httpx.post(
                f"{server}/lists/{list_id}/editions/{book['edition_id']}/all",
                timeout=30.0,
            ).status_code
            == 401
        )
    finally:
        client.delete(f"/lists/{list_id}")
        db.rollback()

    assert lists_named(client, stamp) == []
    assert snapshot(db) == before, "the test leaked a list, an entry or a read mark"
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == log_before, "adding a book spent ComicVine budget"
