"""M15 done-check: reading lists through the real page and the real API."""

from __future__ import annotations

import os
from datetime import datetime

import httpx
import psycopg

from support import jsdom

UNKNOWN_ID = 999_999_999
TABLES = ("user_reading_list", "user_reading_list_issue", "user_issue_read")


SERVER_ENV = {"COMICVINE_API_KEY": ""}
SERVER_DEADLINE = 30.0


def digest(conn: psycopg.Connection, table: str) -> tuple[int, str]:
    """Row count and a byte-level fingerprint of a whole table."""
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by t::text), '')) from {table} t"
        )
        return cur.fetchone()


def snapshot(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    return {table: digest(conn, table) for table in TABLES}


def lists_named(server: str, name: str) -> list[dict]:
    response = httpx.get(f"{server}/lists", timeout=30.0)
    assert response.status_code == 200
    return [item for item in response.json() if item["name"] == name]


def test_reading_lists_end_to_end(server: str, db: psycopg.Connection) -> None:
    # A timestamp in the name keeps the unique constraint from colliding with an
    # earlier run that died before its teardown.
    name = f"m15-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"
    before = snapshot(db)
    created_id: int | None = None

    library = httpx.get(f"{server}/library", timeout=60.0).json()
    assert "lists" in library, "GET /library must carry the list summaries"
    assert name not in {item["name"] for item in library["lists"]}
    unread = [issue for issue in library["issues"] if not issue["read"]]
    assert len(unread) >= 2
    issue_a = unread[0]["canonical_issue_id"]
    issue_b = unread[1]["canonical_issue_id"]

    try:
        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": server,
                "LONGBOX_TEST_LIST_NAME": name,
                "LONGBOX_TEST_ISSUE_A": str(issue_a),
                "LONGBOX_TEST_ISSUE_B": str(issue_b),
            }
        )
        result = jsdom("src/lists.test.tsx", env=env, timeout=300)
        for line in result.stdout.splitlines():
            if "REQUESTS" in line:
                print(line.strip())
        assert result.returncode == 0, result.stdout + result.stderr

        # The UI's writes landed: one list, one issue left in it, at position 1.
        found = lists_named(server, name)
        assert len(found) == 1
        created_id = found[0]["id"]
        assert found[0]["issue_count"] == 1

        detail = httpx.get(f"{server}/lists/{created_id}", timeout=30.0)
        assert detail.status_code == 200
        body = detail.json()
        assert body["name"] == name
        assert [issue["canonical_issue_id"] for issue in body["issues"]] == [issue_a]
        assert [issue["position"] for issue in body["issues"]] == [1]
        assert body["issues"][0]["series_name"]
        assert body["issues"][0]["issue_number"]
        assert body["issues"][0]["read"] is False

        # 409: the name is taken, and the failed attempt writes nothing.
        before_duplicate = snapshot(db)
        duplicate = httpx.post(f"{server}/lists", json={"name": name}, timeout=30.0)
        assert duplicate.status_code == 409
        assert snapshot(db) == before_duplicate

        # 422: an empty name (whitespace only) is refused with no writes.
        empty = httpx.post(f"{server}/lists", json={"name": "   "}, timeout=30.0)
        assert empty.status_code == 422
        assert snapshot(db) == before_duplicate

        # D150: the pane's overflow menu renames through `PATCH /lists/{id}` — the same
        # two refusals as a create, and a round trip that puts the name back for the rest
        # of this file. The entries are not touched, so the counts come back with it.
        renamed = httpx.patch(
            f"{server}/lists/{created_id}",
            json={"name": f"{name}-b"},
            timeout=30.0,
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["name"] == f"{name}-b"
        assert renamed.json()["issue_count"] == 1
        assert lists_named(server, name) == []
        assert (
            httpx.patch(
                f"{server}/lists/{created_id}", json={"name": name}, timeout=30.0
            ).status_code
            == 200
        )
        assert lists_named(server, name)[0]["id"] == created_id
        before_rename = snapshot(db)
        assert (
            httpx.patch(
                f"{server}/lists/{created_id}", json={"name": "   "}, timeout=30.0
            ).status_code
            == 422
        )
        assert (
            httpx.patch(
                f"{server}/lists/{UNKNOWN_ID}", json={"name": "nowhere"}, timeout=30.0
            ).status_code
            == 404
        )
        assert snapshot(db) == before_rename

        # D151: step 1 answers with *volumes*, by name, and says what each one holds.
        shelf = httpx.get(f"{server}/lists/{created_id}/candidates", timeout=30.0)
        assert shelf.status_code == 200, shelf.text
        # D157: step 1 answers two groups — the shelf these rows are, and the catalogue.
        # An empty query is local-only, so the catalogue half is empty and unmoved.
        assert shelf.json()["catalogue"] == []
        candidates = shelf.json()["shelf"]
        assert len(candidates) > 50, "the shelf came back nearly empty"
        held = [candidate for candidate in candidates if candidate["in_list"] > 0]
        assert len(held) == 1, [candidate["name"] for candidate in held]
        volume = held[0]
        assert volume["issue_count"] >= 1
        assert volume["read_count"] <= volume["issue_count"]
        assert volume["canonical_series_id"] and volume["cv_volume_id"]

        # The search is a case-insensitive substring of the volume's NAME, and nothing
        # else: the owner typed "Batman" and got #52, which was an issue search
        # answering a question about volumes.
        named = httpx.get(
            f"{server}/lists/{created_id}/candidates",
            params={"q": volume["name"][:6].lower()},
            timeout=30.0,
        ).json()["shelf"]
        assert any(
            candidate["canonical_series_id"] == volume["canonical_series_id"]
            for candidate in named
        ), named
        assert all(
            volume["name"][:6].lower() in candidate["name"].lower()
            for candidate in named
        )
        assert (
            httpx.get(
                f"{server}/lists/{created_id}/candidates",
                params={"q": "no-such-volume-name-at-all"},
                timeout=30.0,
            ).json()["shelf"]
            == []
        )

        # --- D168: the shelf's books, and one whole book on a list of its own --------
        #
        # The owner's arc, "Superman: Up, Up and Away", runs through Action Comics *and*
        # Superman, so no volume row can be it and adding it issue by issue is exactly the
        # complaint D168 answers. The group is local data — present for an empty query,
        # biggest books first and capped, because the shelf touches thousands of editions —
        # and the one new route expands a book across every volume it reprints.
        books = shelf.json()["editions"]
        assert books, "the editions group is empty"
        assert 0 < len(books) <= 20, f"the group carries {len(books)} rows"
        for row in books:
            assert row["edition_id"] and row["name"] and row["kind_label"], row
            assert row["issue_count"] >= 1 and row["volume_count"] >= 1, row
            assert row["in_list"] == 0, f"{row['name']} is already held"
        assert any(row["volume_count"] >= 2 for row in books), "no book spans volumes"

        # The search is a substring of the printed name, and it is the only way to reach
        # the small books; a name that matches nothing is an empty group, not an error.
        sought = httpx.get(
            f"{server}/lists/{created_id}/candidates",
            params={"q": "superman"},
            timeout=30.0,
        ).json()["editions"]
        assert sought, "no book's name contains 'superman'"
        assert all("superman" in row["name"].lower() for row in sought), sought
        spanning = [row for row in sought if row["volume_count"] >= 2]
        assert spanning, "no Superman book spans volumes"
        assert (
            httpx.get(
                f"{server}/lists/{created_id}/candidates",
                params={"q": "no-such-book-name-at-all"},
                timeout=30.0,
            ).json()["editions"]
            == []
        )

        # A list of its own, so the runs below are the book's alone — the smallest
        # spanning one, to keep the run short. Deleted in the finally, like the first.
        book = min(spanning, key=lambda row: (row["issue_count"], row["edition_id"]))
        made = httpx.post(f"{server}/lists", json={"name": f"{name}-book"}, timeout=30.0)
        assert made.status_code == 201, made.text
        book_list = made.json()["id"]
        try:
            assert (
                httpx.post(
                    f"{server}/lists/{UNKNOWN_ID}/editions/{book['edition_id']}/all",
                    timeout=30.0,
                ).status_code
                == 404
            )
            assert (
                httpx.post(
                    f"{server}/lists/{book_list}/editions/{UNKNOWN_ID}/all",
                    timeout=30.0,
                ).status_code
                == 404
            )
            whole = httpx.post(
                f"{server}/lists/{book_list}/editions/{book['edition_id']}/all",
                timeout=60.0,
            )
            assert whole.status_code == 200, whole.text
            run = whole.json()
            assert run["list_id"] == book_list
            assert run["added"] == book["issue_count"], run
            assert run["skipped"] == 0, run
            # Appended from the empty list: positions 1..N, consecutively.
            assert run["positions"] == list(range(1, book["issue_count"] + 1)), run

            # Idempotent: the same button again writes nothing and says so.
            twice = httpx.post(
                f"{server}/lists/{book_list}/editions/{book['edition_id']}/all",
                timeout=60.0,
            )
            assert twice.status_code == 200
            assert twice.json()["added"] == 0
            assert twice.json()["skipped"] == book["issue_count"]
            assert twice.json()["positions"] == []

            # D210: the expansion is the edition's own contents, flattened in reading
            # order, and filed under one group named after the book — so its volumes are
            # one row now instead of one run each. The entries still come from those
            # volumes; they are what the pills inside the row name.
            body = httpx.get(f"{server}/lists/{book_list}", timeout=30.0).json()
            listed = body["issues"]
            assert [issue["position"] for issue in listed] == list(
                range(1, book["issue_count"] + 1)
            )
            assert len({issue["canonical_issue_id"] for issue in listed}) == len(listed)
            series_seen = {issue["series_id"] for issue in listed}
            assert len(series_seen) == book["volume_count"], (
                f"{book['name']} drew {len(series_seen)} volumes, not {book['volume_count']}"
            )
            assert len(body["groups"]) == 1, body["groups"]
            assert body["groups"][0]["name"] == book["name"]
            assert body["groups"][0]["issue_count"] == book["issue_count"]
            # Every entry carries the name the pane prints, and the run labels come from
            # the numbers — a row without either is a row the pane cannot draw.
            assert all(issue["series_name"] and issue["issue_number"] for issue in listed)

            # And the badge now counts the book, which is what step 1 prints next time.
            after = httpx.get(
                f"{server}/lists/{book_list}/candidates",
                params={"q": "superman"},
                timeout=30.0,
            ).json()["editions"]
            held_book = [row for row in after if row["edition_id"] == book["edition_id"]]
            assert held_book and held_book[0]["in_list"] == book["issue_count"], held_book
        finally:
            httpx.delete(f"{server}/lists/{book_list}", timeout=30.0)
        assert lists_named(server, f"{name}-book") == []

        # D151: step 2 answers with one volume's run, and labels what the list holds —
        # a held issue is drawn and refused, never dropped from the picker.
        picks = httpx.get(
            f"{server}/lists/{created_id}/series/"
            f"{volume['canonical_series_id']}/issues",
            timeout=30.0,
        )
        assert picks.status_code == 200, picks.text
        pills = picks.json()
        # At least the base count: the picker also draws a variant the gallery does not
        # count as an issue (C0 §9), and a hidden row would be a row nobody could pick.
        assert len(pills) >= volume["issue_count"]
        assert [pill["canonical_issue_id"] for pill in pills if pill["in_list"]] == [
            issue_a
        ]
        assert all(pill["issue_number"] for pill in pills)
        assert (
            httpx.get(
                f"{server}/lists/{created_id}/series/{UNKNOWN_ID}/issues", timeout=30.0
            ).status_code
            == 404
        )
        assert (
            httpx.get(
                f"{server}/lists/{UNKNOWN_ID}/candidates", timeout=30.0
            ).status_code
            == 404
        )

        # Re-adding an issue the list already holds is 200 and duplicates nothing.
        again = httpx.post(
            f"{server}/lists/{created_id}/issues",
            json={"canonical_issue_id": issue_a},
            timeout=30.0,
        )
        assert again.status_code == 200
        assert again.json() == {
            "list_id": created_id,
            "canonical_issue_id": issue_a,
            "position": 1,
        }
        assert (
            len(
                httpx.get(f"{server}/lists/{created_id}", timeout=30.0).json()["issues"]
            )
            == 1
        )

        # 404s: unknown list, unknown issue, missing pair.
        assert (
            httpx.get(f"{server}/lists/{UNKNOWN_ID}", timeout=30.0).status_code == 404
        )
        assert (
            httpx.post(
                f"{server}/lists/{UNKNOWN_ID}/issues",
                json={"canonical_issue_id": issue_a},
                timeout=30.0,
            ).status_code
            == 404
        )
        assert (
            httpx.post(
                f"{server}/lists/{created_id}/issues",
                json={"canonical_issue_id": UNKNOWN_ID},
                timeout=30.0,
            ).status_code
            == 404
        )
        assert (
            httpx.delete(f"{server}/lists/{UNKNOWN_ID}", timeout=30.0).status_code
            == 404
        )
        assert (
            httpx.delete(
                f"{server}/lists/{created_id}/issues/{UNKNOWN_ID}", timeout=30.0
            ).status_code
            == 404
        )
        # issue_b was removed through the modal, so the pair is gone even though
        # both sides exist.
        assert (
            httpx.delete(
                f"{server}/lists/{created_id}/issues/{issue_b}", timeout=30.0
            ).status_code
            == 404
        )
        # None of the refusals created a second list or moved an entry.
        assert len(lists_named(server, name)) == 1
        assert [
            issue["canonical_issue_id"]
            for issue in httpx.get(f"{server}/lists/{created_id}", timeout=30.0).json()[
                "issues"
            ]
        ] == [issue_a]
    finally:
        # Teardown by name, so a failure before the id was known still cleans up.
        for item in lists_named(server, name):
            httpx.delete(f"{server}/lists/{item['id']}", timeout=30.0)

    assert lists_named(server, name) == []
    assert snapshot(db) == before
