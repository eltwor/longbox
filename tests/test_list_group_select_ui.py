"""D210b done-check: grouping scattered runs from the selection bar, on the real page.

The owner's report was not "the button is missing" but "it did not group them": his
Crisis Era list's Green Lantern block is ten consecutive *runs* of ten different series,
so naming one run an omnibus was the wrong shape. This spec drives the page the way he
does — reorder mode, tick two runs of different volumes, type a name, press Group — and
then asserts the pane behind draws one row for the block, and that pressing it again with
a second tick *joins* the same group instead of making a second one.
"""

from __future__ import annotations

import os
from datetime import datetime

import httpx
import psycopg
from support import jsdom
from support import token as _token

SECRET = "d210b-selection-secret"
TABLES = ("user_reading_list", "user_reading_list_issue", "user_reading_list_group")

#: Two volumes with three issues between them — the omnibus shape in miniature.
D210B_PUBLISHER = 9_983_500
D210B_GCD_SERIES = (9_983_501, 9_983_502)
D210B_CV_VOLUMES = (9_983_600, 9_983_700)
D210B_ISSUES = (9_983_510, 9_983_511, 9_983_512)
D210B_CV_ISSUES = (9_983_610, 9_983_611, 9_983_612)
D210B_NUMBERS = ("1", "2", "3")
D210B_GROUP = "Green Lantern Omnibus"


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


def d210b_cleanup(db: psycopg.Connection) -> None:
    """Take the synthetic catalogue rows back. Lists are the test's own `finally`.

    The list is deliberately not matched by name here: seeding runs before the entries
    are written, and a cleanup that dropped every `d210b-` list would take the very list
    it is about to fill.
    """
    db.rollback()
    with db.cursor() as cur:
        cur.execute(
            "delete from canonical_issue where gcd_issue_id = any(%s)",
            (list(D210B_ISSUES),),
        )
        cur.execute(
            "delete from canonical_series where gcd_series_id = any(%s)",
            (list(D210B_GCD_SERIES),),
        )
        cur.execute(
            "delete from gcd.gcd_issue where series_id = any(%s)",
            (list(D210B_GCD_SERIES),),
        )
        cur.execute(
            "delete from gcd.gcd_series where id = any(%s)", (list(D210B_GCD_SERIES),)
        )
        cur.execute("delete from gcd.gcd_publisher where id = %s", (D210B_PUBLISHER,))
    db.commit()


def d210b_seed(db: psycopg.Connection, list_id: int) -> list[int]:
    """Two volumes, three issues, appended in order; returns the canonical issue ids."""
    d210b_cleanup(db)
    with db.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_publisher (id, name) values (%s, %s)",
            (D210B_PUBLISHER, "Synthetic D210b"),
        )
        series_ids: list[int] = []
        for index, series in enumerate(D210B_GCD_SERIES):
            cur.execute(
                "insert into gcd.gcd_series (id, name, publisher_id, year_began) "
                "values (%s, %s, %s, 1990)",
                (series, f"Synthetic D210b {index + 1}", D210B_PUBLISHER),
            )
            cur.execute(
                "insert into canonical_series (cv_volume_id, gcd_series_id, name) "
                "values (%s, %s, %s) returning id",
                (D210B_CV_VOLUMES[index], series, f"Synthetic D210b {index + 1}"),
            )
            series_ids.append(int(cur.fetchone()[0]))
        issue_ids: list[int] = []
        for index, number in enumerate(D210B_NUMBERS):
            # Issue #1 alone in volume one, #2 and #3 in volume two: two runs, which is
            # the smallest block a single run could not be named after.
            series = series_ids[0] if index == 0 else series_ids[1]
            gcd_series = D210B_GCD_SERIES[0] if index == 0 else D210B_GCD_SERIES[1]
            cur.execute(
                "insert into gcd.gcd_issue (id, series_id, number, sort_code) "
                "values (%s, %s, %s, %s)",
                (D210B_ISSUES[index], gcd_series, number, index + 1),
            )
            cur.execute(
                "insert into canonical_issue (cv_issue_id, gcd_issue_id, "
                "canonical_series_id) values (%s, %s, %s) returning id",
                (D210B_CV_ISSUES[index], D210B_ISSUES[index], series),
            )
            issue_ids.append(int(cur.fetchone()[0]))
        for issue_id in issue_ids:
            cur.execute(
                "insert into user_reading_list_issue "
                "(list_id, canonical_issue_id, position) "
                "select %s, %s, coalesce(max(position), 0) + 1 "
                "from user_reading_list_issue where list_id = %s",
                (list_id, issue_id, list_id),
            )
    db.commit()
    return issue_ids


def test_the_selection_bar_groups_scattered_runs(
    client: httpx.Client, server: str, db: psycopg.Connection
) -> None:
    stamp = f"d210b-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"
    before = snapshot(db)
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]

    created = client.post("/lists", json={"name": stamp})
    assert created.status_code == 201, created.text
    list_id = created.json()["id"]
    # The fixture writes from its own connection, so the list row has to be visible to it
    # before the entries can reference it (the server commits on its own connection, but
    # this handle is a different session and needs its snapshot refreshed).
    db.commit()
    try:
        issue_ids = d210b_seed(db, list_id)
        assert len({row["series_id"] for row in client.get(f"/lists/{list_id}").json()["issues"]}) == 2

        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": server,
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_LIST_ID": str(list_id),
                "LONGBOX_TEST_GROUP": D210B_GROUP,
            }
        )
        result = jsdom("src/list_group_select.test.tsx", env=env, timeout=600)
        assert result.returncode == 0, result.stdout + result.stderr

        # --- what the bar wrote ----------------------------------------------
        body = client.get(f"/lists/{list_id}").json()
        assert len(body["groups"]) == 1, body["groups"]
        group = body["groups"][0]
        assert group["name"] == D210B_GROUP
        # Both runs, which is the whole point: one group over two volumes.
        assert group["issue_count"] == len(issue_ids)
        assert {issue["group_id"] for issue in body["issues"]} == {group["id"]}
        assert len({issue["series_id"] for issue in body["issues"]}) == 2
        # Nothing was reordered by grouping.
        assert [issue["position"] for issue in body["issues"]] == [1, 2, 3]

        # M27: the bar's two routes are writes, behind the cookie like the rest.
        assert (
            httpx.post(
                f"{server}/lists/{list_id}/groups",
                json={"name": "x", "canonical_issue_ids": []},
                timeout=30.0,
            ).status_code
            == 401
        )
    finally:
        client.delete(f"/lists/{list_id}")
        db.rollback()

    d210b_cleanup(db)
    assert snapshot(db) == before, "the test leaked a list, an entry or a read mark"
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == log_before, "grouping spent ComicVine budget"
