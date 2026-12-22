"""D139: the strict order — `PUT /lists/{id}/order`, and what a position means."""

from __future__ import annotations

import os
from datetime import datetime

import httpx
import psycopg


SECRET = "d139-list-order-secret"
UNKNOWN_ID = 999_999_999
TABLES = ("user_reading_list", "user_reading_list_issue", "user_issue_read")


SERVER_SECRET = SECRET


def digest(conn: psycopg.Connection, table: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by t::text), '')) from {table} t"
        )
        return cur.fetchone()[0]


def snapshot(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    return {table: digest(conn, table) for table in TABLES}


def orders(client: httpx.Client, list_id: int) -> tuple[list[int], list[int]]:
    """The list's ids and positions, in the order the server prints them."""
    response = client.get(f"/lists/{list_id}")
    assert response.status_code == 200, response.text
    issues = response.json()["issues"]
    return (
        [issue["canonical_issue_id"] for issue in issues],
        [issue["position"] for issue in issues],
    )


def test_the_order_is_the_whole_list_and_the_ranks_follow_it(
    client: httpx.Client, server: str, db: psycopg.Connection
) -> None:
    stamp = f"d139-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"
    before = snapshot(db)
    made: list[int] = []
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]

    library = client.get("/library")
    assert library.status_code == 200
    unread = [row for row in library.json()["issues"] if not row["read"]]
    assert len(unread) >= 4, "the shelf needs four unread issues for an order"
    picked = [row["canonical_issue_id"] for row in unread[:4]]

    try:
        created = client.post("/lists", json={"name": f"{stamp}-order"})
        assert created.status_code == 201, created.text
        list_id = created.json()["id"]
        made.append(list_id)

        for issue_id in picked:
            added = client.post(
                f"/lists/{list_id}/issues", json={"canonical_issue_id": issue_id}
            )
            assert added.status_code in (200, 201), added.text

        # Adding appends: the order is the order the issues were chosen in.
        ids, positions = orders(client, list_id)
        assert ids == picked
        assert positions == [1, 2, 3, 4]

        # --- the rewrite ------------------------------------------------------
        reversed_ids = list(reversed(picked))
        flipped = client.put(
            f"/lists/{list_id}/order", json={"canonical_issue_ids": reversed_ids}
        )
        assert flipped.status_code == 200, flipped.text
        body = flipped.json()
        # The answer is the new order, read back from the rows that now hold it.
        assert [issue["canonical_issue_id"] for issue in body["issues"]] == reversed_ids
        assert [issue["position"] for issue in body["issues"]] == [1, 2, 3, 4]
        assert orders(client, list_id) == (reversed_ids, [1, 2, 3, 4])

        # A reorder rewrites ranks, not rows: nothing was added or removed.
        assert body["issues"][0]["series_name"]
        assert body["issues"][0]["issue_number"] is not None

        # --- refusals that name the difference --------------------------------
        missing = client.put(
            f"/lists/{list_id}/order", json={"canonical_issue_ids": reversed_ids[:3]}
        )
        assert missing.status_code == 400, missing.text
        assert "missing" in missing.json()["detail"]
        assert str(reversed_ids[3]) in missing.json()["detail"]

        extra = client.put(
            f"/lists/{list_id}/order",
            json={"canonical_issue_ids": [*reversed_ids, UNKNOWN_ID]},
        )
        assert extra.status_code == 400, extra.text
        assert str(UNKNOWN_ID) in extra.json()["detail"]
        assert "does not hold" in extra.json()["detail"]

        twice = client.put(
            f"/lists/{list_id}/order",
            json={"canonical_issue_ids": [reversed_ids[0], *reversed_ids[:-1]]},
        )
        assert twice.status_code == 400, twice.text
        assert "more than once" in twice.json()["detail"]

        # A refused order wrote nothing: the list still holds the last good rewrite.
        assert orders(client, list_id) == (reversed_ids, [1, 2, 3, 4])

        # Unknown list is a 404, not an empty rewrite.
        assert (
            client.put(
                f"/lists/{UNKNOWN_ID}/order", json={"canonical_issue_ids": []}
            ).status_code
            == 404
        )

        # An empty list takes an empty order, which is the one order it can have.
        empty = client.post("/lists", json={"name": f"{stamp}-empty"})
        assert empty.status_code == 201, empty.text
        empty_id = empty.json()["id"]
        made.append(empty_id)
        assert orders(client, empty_id) == ([], [])
        cleared = client.put(f"/lists/{empty_id}/order", json={"canonical_issue_ids": []})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["issues"] == []

        # --- M27: the route is a write, so it is behind the cookie ------------
        bare = httpx.put(
            f"{server}/lists/{list_id}/order",
            json={"canonical_issue_ids": orders(client, list_id)[0]},
            timeout=30.0,
        )
        assert bare.status_code == 401, bare.text
        # ... and the refusal changed nothing.
        assert orders(client, list_id) == (reversed_ids, [1, 2, 3, 4])
    finally:
        for list_id in made:
            client.delete(f"/lists/{list_id}")
        db.rollback()

    assert snapshot(db) == before, "the test leaked a list, an entry or a read mark"
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == log_before, "a reorder spent ComicVine budget"


def test_remove_compacts_and_add_appends(client: httpx.Client, db: psycopg.Connection) -> None:
    """The pinned rule: `position` is a rank. Remove closes the hole, add lands last."""
    stamp = f"d139-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}-rank"
    before = snapshot(db)
    made: list[int] = []

    library = client.get("/library")
    assert library.status_code == 200
    unread = [row for row in library.json()["issues"] if not row["read"]]
    assert len(unread) >= 5
    picked = [row["canonical_issue_id"] for row in unread[:5]]

    try:
        created = client.post("/lists", json={"name": stamp})
        assert created.status_code == 201, created.text
        list_id = created.json()["id"]
        made.append(list_id)
        for issue_id in picked[:4]:
            client.post(
                f"/lists/{list_id}/issues", json={"canonical_issue_id": issue_id}
            )
        assert orders(client, list_id) == (picked[:4], [1, 2, 3, 4])

        # Removing the second of four leaves three rows numbered 1..3 — no hole.
        removed = client.delete(f"/lists/{list_id}/issues/{picked[1]}")
        assert removed.status_code == 204, removed.text
        assert orders(client, list_id) == ([picked[0], picked[2], picked[3]], [1, 2, 3])

        # An add appends at the end of the compacted order, which is rank 4.
        appended = client.post(
            f"/lists/{list_id}/issues", json={"canonical_issue_id": picked[4]}
        )
        assert appended.status_code in (200, 201), appended.text
        assert appended.json()["position"] == 4
        assert orders(client, list_id) == ([picked[0], picked[2], picked[3], picked[4]], [1, 2, 3, 4])

        # And a reorder after a compaction still lands 1..n.
        again = client.put(
            f"/lists/{list_id}/order",
            json={"canonical_issue_ids": [picked[4], picked[0], picked[3], picked[2]]},
        )
        assert again.status_code == 200, again.text
        assert orders(client, list_id) == (
            [picked[4], picked[0], picked[3], picked[2]],
            [1, 2, 3, 4],
        )
    finally:
        for list_id in made:
            client.delete(f"/lists/{list_id}")
        db.rollback()

    assert snapshot(db) == before, "the test leaked a list, an entry or a read mark"
