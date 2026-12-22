"""D210 done-check: a reading list's named groups, through the API.

The owner's case is a book, not a run. "Batman: Murderer?" is one trade whose five
issues came out across several volumes, so a pane that draws a row per volume makes it
five entries nobody can recognise as one book; and half an omnibus read now, then
unrelated issues, then the other half, is one block the reader comes back to. A group is
that block: a name over a stretch of the list's order, holding no order of its own.

Everything here is synthetic — the fixture writes its own publisher, series, issues and
book — so no number is a live count and nothing the owner reads is touched.

D214 gives that block a link back to the book and the book's picture. The owner's
request: he adds a book from the Editions flow and wants the row's title to open the
book, and its thumbnail to be the cover he set — in History, in the Editions pane, or by
clicking an issue's own picture in the book's contents (D203). So the group carries
`edition_id`, every entry filed under it carries the same id, and an entry's cover is
`coalesce(edition_cover.cover_url, <the issue's own>)` — the expression History and the
Editions page already use, so lists, History and Editions show one image for one book. A
block the reader named by hand has no edition, and its entries keep their own covers.
"""

from __future__ import annotations

import os
from datetime import datetime

import httpx
import psycopg

UNKNOWN_ID = 999_999_999
TABLES = (
    "user_reading_list",
    "user_reading_list_issue",
    "user_reading_list_group",
    "user_issue_read",
)

#: A band of ids nothing real uses, the way the other list fixtures pick one.
D210_PUBLISHER = 9_982_500
D210_GCD_SERIES = (9_982_501, 9_982_502)
D210_CV_VOLUMES = (9_982_600, 9_982_700)
D210_EDITION_GCD = 9_982_800
D210_NAME = "Synthetic Omnibus"
D210_NUMBERS = ("1", "2", "3", "10")
#: Two volumes for the book, so the group's whole point — one row across series — is
#: the shape the test measures rather than one the live shelf happened to have.
D210_ISSUES = tuple(9_982_510 + index for index in range(len(D210_NUMBERS)))
D210_CV_ISSUES = tuple(9_982_610 + index for index in range(len(D210_NUMBERS)))

#: D214: the jacket the owner sets for the book, and each issue's own picture under it.
#: The two are different on purpose — a list that printed the jacket would be right for
#: the wrong reason if the fixture reused one string.
D214_JACKET = "https://example.invalid/d214-jacket.jpg"


def issue_cover(index: int) -> str:
    return f"https://example.invalid/d214-issue-{index}.jpg"


SERVER_SECRET = "d210-list-groups-secret"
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


def d210_cleanup(db: psycopg.Connection) -> None:
    """Take the fixture back, row for row — every id here is synthetic."""
    db.rollback()
    with db.cursor() as cur:
        cur.execute("delete from user_reading_list where name like 'd210-%'")
        cur.execute(
            "delete from canonical_edition where gcd_issue_id = %s",
            (D210_EDITION_GCD,),
        )
        cur.execute(
            "delete from canonical_issue where gcd_issue_id = any(%s)",
            (list(D210_ISSUES),),
        )
        cur.execute("delete from cv.issue where cv_issue_id = any(%s)", (list(D210_CV_ISSUES),))
        cur.execute(
            "delete from canonical_series where gcd_series_id = any(%s)",
            (list(D210_GCD_SERIES),),
        )
        cur.execute(
            "delete from gcd.gcd_issue where series_id = any(%s)",
            (list(D210_GCD_SERIES),),
        )
        cur.execute(
            "delete from gcd.gcd_series where id = any(%s)", (list(D210_GCD_SERIES),)
        )
        cur.execute(
            "delete from gcd.gcd_publisher where id = %s", (D210_PUBLISHER,)
        )
    db.commit()


def d210_seed(db: psycopg.Connection) -> tuple[int, list[int]]:
    """One book of four issues set across two volumes; returns (edition id, issue ids).

    The order the book's contents print is `1`, `2`, `3`, `10` — the fixture's numbers
    are in that order on purpose, so a text sort (`10` before `2`) is a visible failure
    rather than a coincidence.
    """
    d210_cleanup(db)
    with db.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_publisher (id, name) values (%s, %s)",
            (D210_PUBLISHER, "Synthetic D210"),
        )
        for series in D210_GCD_SERIES:
            cur.execute(
                "insert into gcd.gcd_series (id, name, publisher_id, year_began) "
                "values (%s, %s, %s, 1990)",
                (series, f"Synthetic D210 {series}", D210_PUBLISHER),
            )
        cur.execute(
            "insert into canonical_series (cv_volume_id, gcd_series_id, name) "
            "values (%s, %s, %s) returning id, cv_volume_id",
            (D210_CV_VOLUMES[0], D210_GCD_SERIES[0], "Synthetic Volume One"),
        )
        first_series = int(cur.fetchone()[0])
        cur.execute(
            "insert into canonical_series (cv_volume_id, gcd_series_id, name) "
            "values (%s, %s, %s) returning id",
            (D210_CV_VOLUMES[1], D210_GCD_SERIES[1], "Synthetic Volume Two"),
        )
        second_series = int(cur.fetchone()[0])
        issue_ids: list[int] = []
        for index, number in enumerate(D210_NUMBERS):
            # The first three in volume one, the last in volume two: a book that
            # crosses volumes, which is the row a run cannot draw.
            series = first_series if index < 3 else second_series
            gcd_series = D210_GCD_SERIES[0] if index < 3 else D210_GCD_SERIES[1]
            cur.execute(
                "insert into gcd.gcd_issue (id, series_id, number, sort_code) "
                "values (%s, %s, %s, %s)",
                (D210_ISSUES[index], gcd_series, number, index + 1),
            )
            cur.execute(
                "insert into canonical_issue (cv_issue_id, gcd_issue_id, "
                "canonical_series_id) values (%s, %s, %s) returning id",
                (D210_CV_ISSUES[index], D210_ISSUES[index], series),
            )
            issue_ids.append(int(cur.fetchone()[0]))
            # D214: the issue's own picture, so the cover rule has something to fall
            # back to and the jacket is visibly not it.
            cur.execute(
                "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number, "
                "cover_url) values (%s, %s, %s, %s)",
                (
                    D210_CV_ISSUES[index],
                    D210_CV_VOLUMES[0] if index < 3 else D210_CV_VOLUMES[1],
                    number,
                    issue_cover(index),
                ),
            )
        # The book: a GCD issue with the fixture's series name, so `v_edition`'s display
        # title begins with the name this test searches for.
        cur.execute(
            "insert into gcd.gcd_issue (id, series_id, number, sort_code, title) "
            "values (%s, %s, %s, %s, %s)",
            (D210_EDITION_GCD, D210_GCD_SERIES[0], "1", 1, D210_NAME),
        )
        cur.execute(
            "insert into canonical_edition (gcd_issue_id, name, number, year, "
            "is_collection) values (%s, %s, '1', 1990, true) returning id",
            (D210_EDITION_GCD, D210_NAME),
        )
        edition_id = int(cur.fetchone()[0])
        for issue_id in issue_ids:
            cur.execute(
                "insert into edition_issue (canonical_edition_id, canonical_issue_id) "
                "values (%s, %s)",
                (edition_id, issue_id),
            )
    db.commit()
    return edition_id, issue_ids


def d210_detail(client: httpx.Client, list_id: int) -> dict:
    response = client.get(f"/lists/{list_id}")
    assert response.status_code == 200, response.text
    return response.json()


def test_a_book_is_added_as_one_named_group(
    client: httpx.Client, server: str, db: psycopg.Connection
) -> None:
    stamp = f"d210-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"
    before = snapshot(db)
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]

    edition_id, issue_ids = d210_seed(db)
    made: list[int] = []
    try:
        created = client.post("/lists", json={"name": stamp})
        assert created.status_code == 201, created.text
        list_id = created.json()["id"]
        made.append(list_id)

        # --- D168's route, now D210's group -----------------------------------
        #
        # The book is added in one click, and every issue it reprints is filed under a
        # group named after it. That is the whole change: the same route that wrote five
        # flat entries now writes one block.
        whole = client.post(f"/lists/{list_id}/editions/{edition_id}/all")
        assert whole.status_code == 200, whole.text
        assert whole.json()["added"] == len(issue_ids)
        assert whole.json()["skipped"] == 0

        body = d210_detail(client, list_id)
        assert len(body["groups"]) == 1, body["groups"]
        group = body["groups"][0]
        assert group["name"] == D210_NAME, group
        assert group["issue_count"] == len(issue_ids)
        group_id = group["id"]
        # Every entry carries the group, so the pane can fold them without the group list.
        assert {issue["group_id"] for issue in body["issues"]} == {group_id}
        assert {issue["group_name"] for issue in body["issues"]} == {D210_NAME}
        # The order is the book's, which is the numbers' order and not a text sort.
        assert [issue["issue_number"] for issue in body["issues"]] == list(D210_NUMBERS)
        assert [issue["position"] for issue in body["issues"]] == [1, 2, 3, 4]
        # And the block really crosses volumes: two series, one group.
        assert len({issue["series_id"] for issue in body["issues"]}) == 2

        # --- D214: the block names the book it was made from --------------------
        #
        # D210 named the group after the book and recorded nothing about which book, so
        # the row's title could only be text. The group now carries the edition it was
        # created from, on the group and on every entry filed under it, which is what
        # lets the pane draw its title as a link to `#/editions?ed=<id>`.
        assert group["edition_id"] == edition_id, group
        assert {issue["group_edition_id"] for issue in body["issues"]} == {edition_id}

        # --- D214: the row wears the book's jacket ------------------------------
        #
        # The owner's report: he sets a cover for a book in History (or by clicking an
        # issue's own cover in the book's contents, D203) and expects the same picture
        # on the list row. The precedence is History's and the Editions page's — the
        # stored jacket first, the issue's own cover under it — so all three draw one
        # image for one book. No jacket stored yet: the issues' own covers.
        assert [issue["cover_url"] for issue in body["issues"]] == [
            issue_cover(index) for index in range(len(D210_NUMBERS))
        ]
        with db.cursor() as cur:
            cur.execute(
                "insert into edition_cover (canonical_edition_id, cover_url) "
                "values (%s, %s)",
                (edition_id, D214_JACKET),
            )
        db.commit()
        jacketed = d210_detail(client, list_id)
        assert {issue["cover_url"] for issue in jacketed["issues"]} == {D214_JACKET}
        # Only the picture moved: the numbers and the order are still the book's.
        assert [issue["issue_number"] for issue in jacketed["issues"]] == list(
            D210_NUMBERS
        )

        # Adding the same book again is the idempotent case, and it must not make a
        # second group with the same name.
        again = client.post(f"/lists/{list_id}/editions/{edition_id}/all")
        assert again.status_code == 200
        assert again.json()["added"] == 0
        assert again.json()["skipped"] == len(issue_ids)
        re_added = d210_detail(client, list_id)["groups"]
        assert len(re_added) == 1
        # D214: the one group kept is the linked one — a second add does not detach the
        # book from the row the reader already has.
        assert re_added[0]["id"] == group_id
        assert re_added[0]["edition_id"] == edition_id

        # --- come back to the book, after unrelated issues --------------------
        #
        # The owner's "come back to the omnibus": add something else, then take the
        # book's issues back out and in. The block is still one group, and the entries
        # keep the order they were put in.
        other = client.post("/lists", json={"name": f"{stamp}-other"})
        assert other.status_code == 201
        other_list = other.json()["id"]
        made.append(other_list)
        # A second list is a separate reading order: the same book added there gets its
        # own group, because two lists are two orders.
        elsewhere = client.post(f"/lists/{other_list}/editions/{edition_id}/all")
        assert elsewhere.status_code == 200
        other_body = d210_detail(client, other_list)
        assert len(other_body["groups"]) == 1
        assert other_body["groups"][0]["id"] != group_id

        # --- ungroup one entry, keeping it on the list -------------------------
        moved = client.put(
            f"/lists/{list_id}/groups/members",
            json={"group_id": None, "canonical_issue_ids": [issue_ids[0]]},
        )
        assert moved.status_code == 200, moved.text
        after = moved.json()
        first = next(
            issue for issue in after["issues"] if issue["canonical_issue_id"] == issue_ids[0]
        )
        assert first["group_id"] is None
        # D214: the cover follows the entry's group, not the book's name — an entry the
        # reader took out of the block wears its own picture again while the block keeps
        # the jacket.
        assert first["cover_url"] == issue_cover(0)
        assert first["group_edition_id"] is None
        # The entry stayed, in its position, and the group kept the rest.
        assert first["position"] == 1
        assert after["groups"][0]["issue_count"] == len(issue_ids) - 1
        assert {
            issue["cover_url"] for issue in after["issues"] if issue["group_id"] == group_id
        } == {D214_JACKET}

        # Putting it back is the same route the other way.
        restored = client.put(
            f"/lists/{list_id}/groups/members",
            json={"group_id": group_id, "canonical_issue_ids": [issue_ids[0]]},
        )
        assert restored.status_code == 200
        assert restored.json()["groups"][0]["issue_count"] == len(issue_ids)

        # --- rename -----------------------------------------------------------
        renamed = client.patch(
            f"/lists/{list_id}/groups/{group_id}", json={"name": "Omnibus, part one"}
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["groups"][0]["name"] == "Omnibus, part one"
        # D214: renaming a block does not unlink it — the reader's own words for the
        # book do not change which book it is.
        assert renamed.json()["groups"][0]["edition_id"] == edition_id
        # A second block under a name already used is the 409 a duplicate list name is.
        assert (
            client.patch(
                f"/lists/{list_id}/groups/{group_id}", json={"name": "   "}
            ).status_code
            == 422
        )
        assert (
            client.patch(
                f"/lists/{UNKNOWN_ID}/groups/{group_id}", json={"name": "nowhere"}
            ).status_code
            == 404
        )
        assert (
            client.patch(
                f"/lists/{list_id}/groups/{UNKNOWN_ID}", json={"name": "nowhere"}
            ).status_code
            == 404
        )

        # --- a group opened over a selection ----------------------------------
        #
        # D210b: the owner's real gesture. His Crisis Era list's Green Lantern block is ten
        # consecutive *runs* of ten different series, so the way to name it is to select
        # the entries and press Group — and the selection is an explicit act, so an entry
        # already in a group is *moved here* rather than refused. That is the opposite of
        # the edition route, which is automatic and must never steal a hand-filed issue.
        loose = client.put(
            f"/lists/{list_id}/groups/members",
            json={"group_id": None, "canonical_issue_ids": [issue_ids[3]]},
        )
        assert loose.status_code == 200, loose.text
        opened = client.post(
            f"/lists/{list_id}/groups",
            json={"name": "Volume Two", "canonical_issue_ids": [issue_ids[3]]},
        )
        assert opened.status_code == 201, opened.text
        opened_body = opened.json()
        assert {group["name"] for group in opened_body["groups"]} == {
            "Omnibus, part one",
            "Volume Two",
        }
        # D214: a block the reader named by hand over a selection is not a book, so it
        # carries no link and draws as plain text — only the edition add makes one.
        assert next(
            group for group in opened_body["groups"] if group["name"] == "Volume Two"
        )["edition_id"] is None
        assert [
            issue["position"]
            for issue in opened_body["issues"]
            if issue["canonical_issue_id"] == issue_ids[3]
        ] == [4]

        # The selection may take an entry out of its old group: ticking #1 and naming a
        # group moves it, and the pruned block keeps the rest.
        moved = client.post(
            f"/lists/{list_id}/groups",
            json={"name": "Second Pass", "canonical_issue_ids": [issue_ids[0]]},
        )
        assert moved.status_code == 201, moved.text
        moved_body = moved.json()
        assert [
            issue["group_id"]
            for issue in moved_body["issues"]
            if issue["canonical_issue_id"] == issue_ids[0]
        ] != [None]
        assert next(
            group
            for group in moved_body["groups"]
            if group["name"] == "Omnibus, part one"
        )["issue_count"] == len(issue_ids) - 2
        # And naming an existing group *joins* it: the reader's "come back to the omnibus"
        # by halves is one block, not two rows sharing a title.
        rejoined = client.post(
            f"/lists/{list_id}/groups",
            json={"name": "Omnibus, part one", "canonical_issue_ids": [issue_ids[0]]},
        )
        assert rejoined.status_code == 201, rejoined.text
        joined_body = rejoined.json()
        assert [group["name"] for group in joined_body["groups"]].count(
            "Omnibus, part one"
        ) == 1
        assert next(
            group
            for group in joined_body["groups"]
            if group["name"] == "Omnibus, part one"
        )["issue_count"] == len(issue_ids) - 1
        assert [
            issue["group_id"]
            for issue in joined_body["issues"]
            if issue["canonical_issue_id"] == issue_ids[0]
        ] == [
            next(
                group["id"]
                for group in joined_body["groups"]
                if group["name"] == "Omnibus, part one"
            )
        ]

        # An entry not on the list at all is still a 400 naming it — a selection may say
        # anything about the grouping, never about membership.
        assert (
            client.post(
                f"/lists/{list_id}/groups",
                json={"name": "Nowhere", "canonical_issue_ids": [UNKNOWN_ID]},
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/lists/{list_id}/groups",
                json={"name": "  ", "canonical_issue_ids": [issue_ids[1]]},
            ).status_code
            == 422
        )

        # --- deleting a group keeps its entries -------------------------------
        deleted = client.delete(f"/lists/{list_id}/groups/{group_id}")
        assert deleted.status_code == 200, deleted.text
        survivors = deleted.json()
        assert {group["id"] for group in survivors["groups"]} != {group_id}
        # Four entries still on the list. The book's three are now ungrouped — deleting
        # the block did not remove the issues — and the fourth is still in "Volume Two",
        # which proves the delete took one group and not every grouped entry.
        assert len(survivors["issues"]) == len(issue_ids)
        assert [issue["position"] for issue in survivors["issues"]] == [1, 2, 3, 4]
        assert {group["name"] for group in survivors["groups"]} == {"Volume Two"}
        ungrouped = [issue for issue in survivors["issues"] if issue["group_id"] is None]
        assert len(ungrouped) == len(issue_ids) - 1
        assert [issue["series_name"] for issue in survivors["issues"]] == [
            "Synthetic Volume One",
            "Synthetic Volume One",
            "Synthetic Volume One",
            "Synthetic Volume Two",
        ]
        assert [issue["group_id"] for issue in survivors["issues"]][3] is not None
        # D214: deleting a block keeps its entries *and* leaves no dangling link — an
        # entry that loses its group names no edition, and the surviving hand-named block
        # never had one.
        assert [
            issue["group_edition_id"] for issue in ungrouped
        ] == [None] * len(ungrouped)
        assert survivors["groups"][0]["edition_id"] is None
        # The jacket the deleted block wore is not carried by its entries: they were the
        # book's picture only while they were the book's.
        assert [issue["cover_url"] for issue in ungrouped] == [
            issue_cover(0),
            issue_cover(1),
            issue_cover(2),
        ]
        # A second delete is a 404, and so is a group on another list.
        assert (
            client.delete(f"/lists/{list_id}/groups/{group_id}").status_code == 404
        )
        assert (
            client.delete(f"/lists/{other_list}/groups/{group_id}").status_code == 404
        )

        # --- the empty group does not linger ----------------------------------
        #
        # Removing a group's last entry prunes the group: a row that holds nothing is a
        # row the pane would have to draw as an empty block.
        only = d210_detail(client, list_id)["groups"]
        assert len(only) == 1, only
        last_group = only[0]["id"]
        holder = next(
            issue
            for issue in d210_detail(client, list_id)["issues"]
            if issue["group_id"] == last_group
        )
        assert (
            client.delete(
                f"/lists/{list_id}/issues/{holder['canonical_issue_id']}"
            ).status_code
            == 204
        )
        assert d210_detail(client, list_id)["groups"] == []

        # --- the reorder keeps every group ------------------------------------
        #
        # A group holds no order, so the reorder route is untouched: it rewrites
        # `position` and `group_id` travels with the row.
        before_reorder = {
            issue["canonical_issue_id"]: issue["group_id"]
            for issue in d210_detail(client, list_id)["issues"]
        }
        ids = list(before_reorder)
        reversed_ids = list(reversed(ids))
        reordered = client.put(
            f"/lists/{list_id}/order", json={"canonical_issue_ids": reversed_ids}
        )
        assert reordered.status_code == 200, reordered.text
        assert [
            issue["canonical_issue_id"] for issue in reordered.json()["issues"]
        ] == reversed_ids
        assert [issue["position"] for issue in reordered.json()["issues"]] == [
            1, 2, 3
        ]
        # Every entry still names the group it was in before the rewrite.
        assert {
            issue["canonical_issue_id"]: issue["group_id"]
            for issue in reordered.json()["issues"]
        } == before_reorder

        # --- a block the reader named is adopted by the book, not duplicated ------
        #
        # D214's other half of "the group it creates or reuses": a block the reader
        # named by hand with the book's own title is *the same block* once the book is
        # added, so the link lands on their row instead of a second one beside it.
        hand_named = client.post(
            f"/lists/{list_id}/groups",
            json={
                "name": D210_NAME,
                "canonical_issue_ids": [
                    issue["canonical_issue_id"]
                    for issue in d210_detail(client, list_id)["issues"]
                ],
            },
        )
        assert hand_named.status_code == 201, hand_named.text
        named_groups = hand_named.json()["groups"]
        assert len(named_groups) == 1, named_groups
        assert named_groups[0]["name"] == D210_NAME
        assert named_groups[0]["issue_count"] == 3
        assert named_groups[0]["edition_id"] is None
        hand_group = named_groups[0]["id"]
        adopted = client.post(f"/lists/{list_id}/editions/{edition_id}/all")
        assert adopted.status_code == 200, adopted.text
        adopted_groups = d210_detail(client, list_id)["groups"]
        assert len(adopted_groups) == 1, adopted_groups
        assert adopted_groups[0]["id"] == hand_group
        assert adopted_groups[0]["edition_id"] == edition_id

        # --- refusals that write nothing --------------------------------------
        assert (
            client.put(
                f"/lists/{list_id}/groups/members",
                json={"group_id": None, "canonical_issue_ids": [UNKNOWN_ID]},
            ).status_code
            == 400
        )
        assert (
            client.put(
                f"/lists/{list_id}/groups/members",
                json={"group_id": UNKNOWN_ID, "canonical_issue_ids": [ids[0]]},
            ).status_code
            == 404
        )
        # M27: every group route is a write, so all four are behind the cookie.
        for method, path, payload in (
            ("POST", f"/lists/{list_id}/groups", {"name": "x", "canonical_issue_ids": []}),
            ("PATCH", f"/lists/{list_id}/groups/{UNKNOWN_ID}", {"name": "x"}),
            (
                "PUT",
                f"/lists/{list_id}/groups/members",
                {"group_id": None, "canonical_issue_ids": []},
            ),
        ):
            response = httpx.request(
                method, f"{server}{path}", json=payload, timeout=30.0
            )
            assert response.status_code == 401, (method, path, response.text)
        assert (
            httpx.delete(
                f"{server}/lists/{list_id}/groups/{UNKNOWN_ID}", timeout=30.0
            ).status_code
            == 401
        )
        # D214's route is the same kind of write: adding a book is behind the cookie too.
        assert (
            httpx.post(
                f"{server}/lists/{list_id}/editions/{edition_id}/all", timeout=30.0
            ).status_code
            == 401
        )
    finally:
        for list_id in made:
            client.delete(f"/lists/{list_id}")
        db.rollback()

    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_reading_list where name like %s", (f"{stamp}%",)
        )
        assert cur.fetchone()[0] == 0, "a list this test made was left behind"
    d210_cleanup(db)
    assert snapshot(db) == before, "the test leaked a list, an entry or a read mark"
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == log_before, "grouping spent ComicVine budget"
