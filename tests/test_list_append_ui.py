"""D16 done-check: an issue is appended to a reading list from the UI."""

from __future__ import annotations

import os
from datetime import datetime

import httpx
import psycopg
import pytest

from support import jsdom, token as _token

SECRET = "d16-list-append-secret"
UNKNOWN_ID = 999_999_999
TABLES = ("user_reading_list", "user_reading_list_issue", "user_issue_read")
#: A series the picker can search for by name, with enough issues to fill a row.
SEARCH_TERM = "Detective Comics"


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


def test_the_picker_can_find_an_issue(client: httpx.Client, server: str) -> None:
    """Searching an issue is what the modal's input needs, and M27 still applies."""
    empty = client.get("/search/issues", params={"q": "  "})
    assert empty.status_code == 200
    assert empty.json() == [], "an empty term is a search, not a browse"

    rows = client.get(
        "/search/issues", params={"q": SEARCH_TERM, "limit": 5}
    ).json()
    assert rows, f"{SEARCH_TERM} finds no issues"
    assert len(rows) <= 5
    first = rows[0]
    assert first["series_name"] == SEARCH_TERM
    assert first["issue_number"], "a picker row with no number is unclickable"
    assert first["year"] is None or first["year"].isdigit()
    assert isinstance(first["read"], bool)

    # "#27" and "27" ask the same question, and the row says which book it is.
    hashed = client.get("/search/issues", params={"q": "#27", "limit": 10}).json()
    plain = client.get("/search/issues", params={"q": "27", "limit": 10}).json()
    assert [row["canonical_issue_id"] for row in hashed] == [
        row["canonical_issue_id"] for row in plain
    ]
    assert any(row["issue_number"] == "27" for row in hashed)

    # The gate covers the search as it covers everything but /health.
    assert (
        httpx.get(f"{server}/search/issues", params={"q": "52"}, timeout=30.0).status_code
        == 401
    )


def test_an_issue_is_appended_from_both_controls(
    client: httpx.Client, server: str, db: psycopg.Connection
) -> None:
    stamp = f"d16-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"
    new_list = f"{stamp}-new"
    before = snapshot(db)

    # The issues the pages will append: two unread shelf issues, chosen by the
    # test so the order is its own statement, not the newest row's.
    unread = [
        issue
        for issue in client.get("/library").json()["issues"]
        if not issue["read"]
    ]
    assert len(unread) >= 2
    issue_a, issue_b = (issue["canonical_issue_id"] for issue in unread[:2])

    # The modal's search: the term and the row it must offer.
    rows = client.get(
        "/search/issues", params={"q": SEARCH_TERM, "limit": 8}
    ).json()
    # D151: the add flow starts at the volume, so the row this test adds from has to
    # belong to one — a choice with no `canonical_series_id` has no step 2 to open.
    choices = [
        row
        for row in rows
        if row["canonical_issue_id"] not in {issue_a, issue_b}
        and row["canonical_series_id"] is not None
    ]
    assert choices, "the search returned nothing this test can add"
    choice = choices[0]

    created = client.post("/lists", json={"name": stamp})
    assert created.status_code == 201, created.text
    list_id = created.json()["id"]

    try:
        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": server,
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_LIST_ID": str(list_id),
                "LONGBOX_TEST_LIST_NAME": stamp,
                "LONGBOX_TEST_NEW_LIST": new_list,
                "LONGBOX_TEST_ISSUE_A": str(issue_a),
                "LONGBOX_TEST_SEARCH_TERM": SEARCH_TERM,
                "LONGBOX_TEST_CHOICE": str(choice["canonical_issue_id"]),
                "LONGBOX_TEST_CHOICE_NUMBER": f"#{choice['issue_number']}",
                # D151: step 1 searches volume names, and step 2 lists one volume's pills.
                "LONGBOX_TEST_VOLUME": str(choice["canonical_series_id"]),
                "LONGBOX_TEST_VOLUME_NAME": choice["series_name"],
                # Whatever is there now, plus the menu's new list.
                "LONGBOX_TEST_LISTS": str(len(client.get("/lists").json()) + 1),
            }
        )
        result = jsdom("src/list_append.test.tsx", "src/lists_pane.test.tsx", env=env, timeout=600)
        assert result.returncode == 0, result.stdout + result.stderr

        # --- what the two controls wrote ------------------------------------
        found = lists_named(client, stamp)
        assert len(found) == 1
        assert found[0]["issue_count"] == 2, "the Lists tab counts two issues"
        detail = client.get(f"/lists/{list_id}").json()
        assert [issue["canonical_issue_id"] for issue in detail["issues"]] == [
            issue_a,
            choice["canonical_issue_id"],
        ]
        assert [issue["position"] for issue in detail["issues"]] == [1, 2]
        assert detail["issues"][1]["issue_number"] == choice["issue_number"]
        assert detail["issues"][0]["series_name"]

        made = lists_named(client, new_list)
        assert len(made) == 1, "the picker's inline create made no list"
        made_detail = client.get(f"/lists/{made[0]['id']}").json()
        assert [issue["canonical_issue_id"] for issue in made_detail["issues"]] == [issue_a]
        assert [issue["position"] for issue in made_detail["issues"]] == [1]

        # --- a re-add answers 200 and moves nothing --------------------------
        again = client.post(f"/lists/{list_id}/issues", json={"canonical_issue_id": issue_a})
        assert again.status_code == 200
        assert again.json()["position"] == 1
        assert len(client.get(f"/lists/{list_id}").json()["issues"]) == 2

        # --- refusals --------------------------------------------------------
        assert (
            client.post(
                f"/lists/{UNKNOWN_ID}/issues", json={"canonical_issue_id": issue_a}
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/lists/{list_id}/issues", json={"canonical_issue_id": UNKNOWN_ID}
            ).status_code
            == 404
        )
        assert (
            httpx.post(
                f"{server}/lists/{list_id}/issues",
                json={"canonical_issue_id": issue_b},
                timeout=30.0,
            ).status_code
            == 401
        )
        # A refused write left the order alone.
        assert [issue["position"] for issue in client.get(f"/lists/{list_id}").json()["issues"]] == [
            1,
            2,
        ]
    finally:
        for item in lists_named(client, stamp) + lists_named(client, new_list):
            client.delete(f"/lists/{item['id']}")

    assert lists_named(client, stamp) == []
    assert lists_named(client, new_list) == []
    assert snapshot(db) == before, "the test leaked a list, an entry or a read mark"


# --- D128: "add all" of a volume, and a numbered range of one ----------------------

D128_PUBLISHER = 9_981_500
D128_SERIES = 9_981_501
D128_VOLUME = 9_981_600
D128_FIRST_ISSUE = 9_981_510
#: `canonical_issue.cv_issue_id` is NOT NULL even though the row may have no ComicVine
#: side stored, so the fixture names ids that exist only on our side — the shape of a
#: GCD-only issue, which is what a volume pair creates.
D128_FIRST_CV = 9_981_610
D128_NAME = "Synthetic Bulk"
#: The run the block names: `1`-`10`, then `10.5`, then `11`. A text sort files `10`
#: before `2` and puts `10.5` in the wrong place entirely, so this fixture is the
#: ordering pin: the numbers below are in the order the issue lists must print.
D128_NUMBERS = tuple(str(number) for number in range(1, 11)) + ("10.5", "11")
D128_ISSUES = tuple(D128_FIRST_ISSUE + index for index in range(1, len(D128_NUMBERS) + 1))


def d128_cleanup(db: psycopg.Connection, name_prefix: str | None = None) -> None:
    """Take the fixture back, row for row — every id here is synthetic.

    The order is the foreign keys': a list's entries cascade from `canonical_issue`
    but the list row itself does not, and a read mark is `on delete restrict`, so
    lists and read marks go first; then the canonical rows, then the GCD rows they
    point at. `name_prefix` deletes the lists this run made even when the API never
    got the chance to. `rollback` first clears an aborted transaction a failed step
    may have left behind.
    """
    db.rollback()
    with db.cursor() as cur:
        if name_prefix is not None:
            cur.execute(
                "delete from user_reading_list where name like %s",
                (f"{name_prefix}%",),
            )
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in"
            " (select id from canonical_issue where gcd_issue_id = any(%s))",
            (list(D128_ISSUES),),
        )
        cur.execute(
            "delete from canonical_issue where gcd_issue_id = any(%s)", (list(D128_ISSUES),)
        )
        cur.execute("delete from canonical_series where cv_volume_id = %s", (D128_VOLUME,))
        cur.execute("delete from gcd.gcd_issue where series_id = %s", (D128_SERIES,))
        cur.execute("delete from gcd.gcd_series where id = %s", (D128_SERIES,))
        cur.execute("delete from gcd.gcd_publisher where id = %s", (D128_PUBLISHER,))
    db.commit()


def d128_seed(db: psycopg.Connection) -> int:
    """A synthetic run of twelve issues; returns its `canonical_series` id."""
    d128_cleanup(db)
    with db.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_publisher (id, name) values (%s, 'Synthetic D128')",
            (D128_PUBLISHER,),
        )
        cur.execute(
            "insert into gcd.gcd_series (id, name, publisher_id, year_began) "
            "values (%s, %s, %s, 1990)",
            (D128_SERIES, D128_NAME, D128_PUBLISHER),
        )
        for index, number in enumerate(D128_NUMBERS, start=1):
            cur.execute(
                "insert into gcd.gcd_issue (id, series_id, number, sort_code) "
                "values (%s, %s, %s, %s)",
                (D128_FIRST_ISSUE + index, D128_SERIES, number, index),
            )
        cur.execute(
            "insert into canonical_series (cv_volume_id, gcd_series_id, name) "
            "values (%s, %s, %s) returning id",
            (D128_VOLUME, D128_SERIES, D128_NAME),
        )
        series_id = int(cur.fetchone()[0])
        for index in range(1, len(D128_NUMBERS) + 1):
            cur.execute(
                "insert into canonical_issue (cv_issue_id, gcd_issue_id, "
                "canonical_series_id) values (%s, %s, %s)",
                (D128_FIRST_CV + index, D128_FIRST_ISSUE + index, series_id),
            )
    db.commit()
    return series_id


def d128_numbers(client: httpx.Client, list_id: int) -> list[str]:
    """The list's numbers, in the order the list holds them."""
    detail = client.get(f"/lists/{list_id}")
    assert detail.status_code == 200, detail.text
    return [issue["issue_number"] for issue in detail.json()["issues"]]


def d128_positions(client: httpx.Client, list_id: int) -> list[int]:
    detail = client.get(f"/lists/{list_id}")
    return [issue["position"] for issue in detail.json()["issues"]]


def test_d128_a_volume_and_a_range_are_appended_from_the_modal(
    client: httpx.Client, server: str, db: psycopg.Connection
) -> None:
    """D128's done-check: the two bulk routes, their order, and the modal that calls them."""
    stamp = f"d128-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"
    before = snapshot(db)
    # Both routes are local GCD rows and the picker's `search/issues` is local too, so
    # not one ComicVine call may be logged.
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]
    try:
        series_id = d128_seed(db)
        # The picker's rows carry the series they came from (part b's first half).
        rows = client.get(
            "/search/issues", params={"q": D128_NAME, "limit": 8}
        ).json()
        assert rows, "the picker cannot find the fixture series"
        assert {row["canonical_series_id"] for row in rows} == {series_id}

        # --- add all ---------------------------------------------------------
        created = client.post("/lists", json={"name": f"{stamp}-all"})
        assert created.status_code == 201, created.text
        all_list = created.json()["id"]

        whole = client.post(f"/lists/{all_list}/series/{series_id}/all")
        assert whole.status_code == 200, whole.text
        assert whole.json()["added"] == len(D128_NUMBERS)
        assert whole.json()["skipped"] == 0
        assert d128_numbers(client, all_list) == list(D128_NUMBERS)
        assert d128_positions(client, all_list) == list(
            range(1, len(D128_NUMBERS) + 1)
        )

        # A second call is the single add's "already there" said as a count.
        again = client.post(f"/lists/{all_list}/series/{series_id}/all")
        assert again.json()["added"] == 0
        assert again.json()["skipped"] == len(D128_NUMBERS)
        assert d128_numbers(client, all_list) == list(D128_NUMBERS)

        # --- the range -------------------------------------------------------
        ranged = client.post("/lists", json={"name": f"{stamp}-range"})
        assert ranged.status_code == 201, ranged.text
        range_list = ranged.json()["id"]

        span = client.post(
            f"/lists/{range_list}/series/{series_id}/range",
            json={"from": "3", "to": "5"},
        )
        assert span.status_code == 200, span.text
        assert span.json()["added"] == 3
        assert d128_numbers(client, range_list) == ["3", "4", "5"]
        assert d128_positions(client, range_list) == [1, 2, 3]

        # An empty second field is just the first number — the owner's rule.
        single = client.post(
            f"/lists/{range_list}/series/{series_id}/range",
            json={"from": "7", "to": ""},
        )
        assert single.status_code == 200, single.text
        assert single.json()["added"] == 1
        assert d128_numbers(client, range_list) == ["3", "4", "5", "7"]

        # Reversed input is the same range written the other way round, and the
        # issues already in the list are skipped rather than duplicated.
        swapped = client.post(
            f"/lists/{range_list}/series/{series_id}/range",
            json={"from": "10", "to": "2"},
        )
        assert swapped.status_code == 200, swapped.text
        assert swapped.json()["added"] == 5
        assert swapped.json()["skipped"] == 4
        numbers = d128_numbers(client, range_list)
        assert numbers[:4] == ["3", "4", "5", "7"]
        assert numbers[4:] == ["2", "6", "8", "9", "10"]
        positions = d128_positions(client, range_list)
        assert positions == list(range(1, len(numbers) + 1)), positions

        # --- refusals --------------------------------------------------------
        missing = client.post(
            f"/lists/{range_list}/series/{series_id}/range",
            json={"from": "99"},
        )
        assert missing.status_code == 404
        detail = missing.json()["detail"]
        assert "#99" in detail
        assert "#1" in detail and "#11" in detail, detail
        assert (
            client.post(f"/lists/{range_list}/series/{UNKNOWN_ID}/all").status_code
            == 404
        )
        assert (
            client.post(f"/lists/{UNKNOWN_ID}/series/{series_id}/all").status_code
            == 404
        )
        # A refused run added nothing and moved no position.
        assert d128_numbers(client, range_list) == numbers

        # M27: both bulk routes are writes, so both are behind the cookie.
        assert (
            httpx.post(
                f"{server}/lists/{all_list}/series/{series_id}/all", timeout=30.0
            ).status_code
            == 401
        )
        assert (
            httpx.post(
                f"{server}/lists/{range_list}/series/{series_id}/range",
                json={"from": "1"},
                timeout=30.0,
            ).status_code
            == 401
        )

        # --- the modal -------------------------------------------------------
        ui = client.post("/lists", json={"name": f"{stamp}-ui"})
        assert ui.status_code == 201, ui.text
        ui_list = ui.json()["id"]

        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": server,
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_LIST_ID": str(ui_list),
                "LONGBOX_TEST_LIST_NAME": f"{stamp}-ui",
                "LONGBOX_TEST_SEARCH_TERM": D128_NAME,
                "LONGBOX_TEST_SERIES": str(series_id),
                "LONGBOX_TEST_NUMBERS": str(len(D128_NUMBERS)),
                "LONGBOX_TEST_RANGE_FROM": "3",
                "LONGBOX_TEST_RANGE_TO": "5",
                "LONGBOX_TEST_LISTS": str(len(client.get("/lists").json())),
            }
        )
        result = jsdom("src/list_bulk_add.test.tsx", env=env, timeout=600)
        assert result.returncode == 0, result.stdout + result.stderr

        # The range went in first, then the rest of the volume: twelve entries, the
        # numbers the reader asked for, and the three from the range at the front.
        assert len(d128_numbers(client, ui_list)) == len(D128_NUMBERS)
        assert d128_numbers(client, ui_list)[:3] == ["3", "4", "5"]
        assert d128_positions(client, ui_list) == list(
            range(1, len(D128_NUMBERS) + 1)
        )
    finally:
        d128_cleanup(db, stamp)
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_reading_list where name like %s", (f"{stamp}%",)
        )
        assert cur.fetchone()[0] == 0, "a list this test made was left behind"
    assert snapshot(db) == before, "the test leaked a list, an entry or a read mark"
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == log_before, "a bulk add spent ComicVine budget"


def test_d128_a_forced_failure_still_restores_the_fixture(
    client: httpx.Client,
    server: str,
    db: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cleanup is in `finally`: a red UI step still takes every row back."""
    before = snapshot(db)
    calls: list[str] = []

    def boom(*_args: object, **_kwargs: object) -> None:
        calls.append("jsdom")
        raise RuntimeError("forced D128 UI failure")

    monkeypatch.setitem(globals(), "jsdom", boom)
    with pytest.raises(RuntimeError, match="forced D128 UI failure"):
        test_d128_a_volume_and_a_range_are_appended_from_the_modal(client, server, db)
    assert calls == ["jsdom"], "the failure did not come from the UI step"
    with db.cursor() as cur:
        cur.execute(
            "select (select count(*) from canonical_issue where gcd_issue_id = any(%s)),"
            " (select count(*) from canonical_series where cv_volume_id = %s),"
            " (select count(*) from gcd.gcd_issue where series_id = %s),"
            " (select count(*) from gcd.gcd_series where id = %s),"
            " (select count(*) from gcd.gcd_publisher where id = %s)",
            (
                list(D128_ISSUES),
                D128_VOLUME,
                D128_SERIES,
                D128_SERIES,
                D128_PUBLISHER,
            ),
        )
        counts = cur.fetchone()
    assert counts == (0, 0, 0, 0, 0), counts
    assert snapshot(db) == before, "the forced failure leaked a list or an entry"
