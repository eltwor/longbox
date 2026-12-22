"""M13b done-check: owning an edition, and the history it regroups."""

from __future__ import annotations

import os
import shutil

import httpx
import psycopg

from support import FRONTEND, jsdom

# The 52 Omnibus: 1,224 pages, 52 shelf issues, all of 52 #1-#52.
EDITION_ID = 4854
EDITION_LABEL = "The 52 Omnibus"
# 52 #1, a 100-page trade reprinting four shelf issues. It is the more specific
# edition for those four, which is the rule under test.
SMALLER_EDITION_ID = 2315
UNKNOWN_EDITION = 999_999_999


SERVER_DEADLINE = 30.0


def owned_rows(conn: psycopg.Connection) -> list[tuple[int, object]]:
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_edition_id, owned_at from user_edition_owned "
            "order by canonical_edition_id"
        )
        return cur.fetchall()


def read_rows(conn: psycopg.Connection) -> dict[int, object]:
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_issue_id, read_at from user_issue_read "
            "order by canonical_issue_id"
        )
        return {row[0]: row[1] for row in cur.fetchall()}


def table_digest(conn: psycopg.Connection, table: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by t::text), '')) from {table} t"
        )
        return cur.fetchone()


def restore_owned(conn: psycopg.Connection, snapshot: list[tuple[int, object]]) -> None:
    keep = [row[0] for row in snapshot] or [0]
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_edition_owned where canonical_edition_id <> all(%s)",
            (keep,),
        )
        for edition_id, owned_at in snapshot:
            cur.execute(
                "insert into user_edition_owned (canonical_edition_id, owned_at) "
                "values (%s, %s) on conflict (canonical_edition_id) do nothing",
                (edition_id, owned_at),
            )
    conn.commit()


def edition_issue_ids(conn: psycopg.Connection, edition_id: int) -> set[int]:
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_issue_id from edition_issue "
            "where canonical_edition_id = %s",
            (edition_id,),
        )
        return {row[0] for row in cur.fetchall()}


def busiest_month(conn: psycopg.Connection, edition_id: int) -> tuple[str, int]:
    """The month with the most read issues from that edition, and the count."""
    with conn.cursor() as cur:
        cur.execute(
            "select to_char(r.read_at, 'YYYY-MM') as month, count(*) "
            "from user_issue_read r "
            "join edition_issue ei on ei.canonical_issue_id = r.canonical_issue_id "
            "where ei.canonical_edition_id = %s "
            "group by 1 order by 2 desc, 1 desc limit 1",
            (edition_id,),
        )
        row = cur.fetchone()
    assert row is not None, "the edition has no read issues to group"
    return row[0], row[1]


def groups_of(history: dict) -> dict[str, dict]:
    return {group["label"]: group for group in history["groups"]}


def display_title_of(conn: psycopg.Connection, edition_id: int) -> str:
    with conn.cursor() as cur:
        cur.execute(
            "select display_title from v_edition where edition_id = %s", (edition_id,)
        )
        return cur.fetchone()[0]


def history_labels(server: str, month: str) -> list[str]:
    history = httpx.get(
        f"{server}/history", params={"month": month}, timeout=60.0
    ).json()
    return [group["label"] for group in history["groups"]]


def group_of(server: str, month: str, issue_id: int) -> tuple[str, int]:
    history = httpx.get(
        f"{server}/history", params={"month": month}, timeout=60.0
    ).json()
    for group in history["groups"]:
        for item in group["issues"]:
            if item["canonical_issue_id"] == issue_id:
                return group["kind"], group["id"]
    raise AssertionError("the issue is missing from that month")


def test_owning_an_edition_regroups_history_in_the_ui(
    server: str, db: psycopg.Connection
) -> None:
    owned_before = owned_rows(db)
    reads_before = read_rows(db)
    owned_digest = table_digest(db, "user_edition_owned")
    read_digest = table_digest(db, "user_issue_read")
    month, expected = busiest_month(db, EDITION_ID)
    volume_id = _volume_of(db, EDITION_ID)
    month_reads = month_read_count(db, month)
    edition_read_in_month = {
        issue_id
        for issue_id in edition_issue_ids(db, EDITION_ID)
        if reads_before.get(issue_id) is not None
        and f"{reads_before[issue_id]:%Y-%m}" == month
    }

    try:
        binary = shutil.which("node")
        assert binary, "node is not installed"
        vitest = FRONTEND / "node_modules" / "vitest" / "vitest.mjs"
        assert vitest.exists(), (
            "frontend dependencies are not installed; run npm install"
        )

        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": server,
                "LONGBOX_TEST_EDITION_ID": str(EDITION_ID),
                # The owner owns books too, so the page's count is relative to
                # what the table held before this run, not to zero.
                "LONGBOX_TEST_OWNED_BEFORE": str(len(owned_before)),
                "LONGBOX_TEST_EDITION_NAME": EDITION_LABEL,
                "LONGBOX_TEST_MONTH": month,
                "LONGBOX_TEST_VOLUME_LABEL": "52",
                "LONGBOX_TEST_EDITION_ISSUES": str(expected),
            }
        )
        result = jsdom("src/editions.test.tsx", env=env, timeout=300)
        for line in result.stdout.splitlines():
            if "REQUESTS" in line:
                print(line.strip())
        assert result.returncode == 0, result.stdout + result.stderr

        # The UI owned it, read the history, then un-owned it: the issues are
        # back under their volume and the ownership table is where it started.
        history = httpx.get(
            f"{server}/history", params={"month": month}, timeout=60.0
        ).json()
        groups = groups_of(history)
        assert EDITION_LABEL not in groups
        assert groups["52"]["kind"] == "volume"
        assert groups["52"]["id"] == volume_id
        # The same issues, under their volume: not one added, not one lost.
        volume_issues = {item["canonical_issue_id"] for item in groups["52"]["issues"]}
        assert edition_read_in_month <= volume_issues
        assert len(edition_read_in_month) == expected
        assert sum(group["issue_count"] for group in history["groups"]) == month_reads
    finally:
        restore_owned(db, owned_before)

    assert owned_rows(db) == owned_before
    assert table_digest(db, "user_edition_owned") == owned_digest
    assert read_rows(db) == reads_before
    assert table_digest(db, "user_issue_read") == read_digest


def month_read_count(conn: psycopg.Connection, month: str) -> int:
    """Read shelf issues of a month, defined exactly as the endpoint defines it."""
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from user_issue_read r "
            "join canonical_issue ci on ci.id = r.canonical_issue_id "
            "where to_char(r.read_at, 'YYYY-MM') = %s",
            (month,),
        )
        return cur.fetchone()[0]


def _volume_of(conn: psycopg.Connection, edition_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "select ci.canonical_series_id from edition_issue ei "
            "join canonical_issue ci on ci.id = ei.canonical_issue_id "
            "where ei.canonical_edition_id = %s limit 1",
            (edition_id,),
        )
        return cur.fetchone()[0]


def test_history_groups_under_the_owned_edition_holding_the_month(
    server: str, db: psycopg.Connection
) -> None:
    owned_before = owned_rows(db)
    owned_digest = table_digest(db, "user_edition_owned")
    read_digest = table_digest(db, "user_issue_read")
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]
    month, month_total = busiest_month(db, EDITION_ID)

    omnibus = edition_issue_ids(db, EDITION_ID)
    trade = edition_issue_ids(db, SMALLER_EDITION_ID)
    assert len(trade) == 4
    assert trade <= omnibus

    # 52 #1 lives in both editions: the 1,224-page omnibus and a 100-page trade.
    with db.cursor() as cur:
        cur.execute(
            "select ci.id from edition_issue ei "
            "join canonical_issue ci on ci.id = ei.canonical_issue_id "
            "join canonical_series cs on cs.id = ci.canonical_series_id "
            "left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id "
            "where ei.canonical_edition_id = %s and cs.name = '52' "
            "and gi.number = '1'",
            (EDITION_ID,),
        )
        issue_id = cur.fetchone()[0]
        cur.execute(
            "select count(*) from user_issue_read where canonical_issue_id = any(%s) "
            "and to_char(read_at, 'YYYY-MM') = %s",
            (list(trade), month),
        )
        cur.fetchone()

    try:
        assert (
            httpx.put(f"{server}/editions/{EDITION_ID}/owned", timeout=30.0).status_code
            == 200
        )
        assert group_of(server, month, issue_id) == ("edition", EDITION_ID)

        assert (
            httpx.put(
                f"{server}/editions/{SMALLER_EDITION_ID}/owned", timeout=30.0
            ).status_code
            == 200
        )
        # C2: with both owned, the edition holding the most of that month's reads
        # wins. The omnibus holds all 52 issues of the month and the trade 4 of
        # them, so every issue of the month lands in the omnibus and the trade
        # keeps no group of its own.
        trade_title = display_title_of(db, SMALLER_EDITION_ID)
        assert group_of(server, month, issue_id) == ("edition", EDITION_ID)
        groups = groups_of(
            httpx.get(f"{server}/history", params={"month": month}, timeout=60.0).json()
        )
        assert trade_title not in groups
        assert groups[EDITION_LABEL]["issue_count"] == month_total

        # An edition group is named by the display title `v_edition` derives, and
        # carries the mono subtitle every other page prints for the same book.
        assert groups[EDITION_LABEL]["display_title"] == EDITION_LABEL
        assert groups[EDITION_LABEL]["subtitle"].startswith("Collection · ")
        assert len(groups) == len(set(history_labels(server, month)))

        # The explicit override wins over the month's guess, and clearing it
        # hands the issue back to the guess without touching the read mark.
        assert (
            httpx.put(
                f"{server}/issues/{issue_id}/read-via",
                json={"edition_id": SMALLER_EDITION_ID},
                timeout=30.0,
            ).status_code
            == 200
        )
        assert group_of(server, month, issue_id) == ("edition", SMALLER_EDITION_ID)
        groups = groups_of(
            httpx.get(f"{server}/history", params={"month": month}, timeout=60.0).json()
        )
        # The override makes the trade the home of exactly the one issue.
        assert groups[trade_title]["issue_count"] == 1
        assert groups[trade_title]["display_title"] == trade_title
        assert groups[EDITION_LABEL]["issue_count"] == month_total - 1
        assert (
            httpx.put(
                f"{server}/issues/{issue_id}/read-via",
                json={"edition_id": None},
                timeout=30.0,
            ).status_code
            == 200
        )
        assert group_of(server, month, issue_id) == ("edition", EDITION_ID)

        # Un-owning both puts the issue back under its volume.
        for edition_id in (SMALLER_EDITION_ID, EDITION_ID):
            assert (
                httpx.delete(
                    f"{server}/editions/{edition_id}/owned", timeout=30.0
                ).status_code
                == 200
            )
        assert group_of(server, month, issue_id) == (
            "volume",
            _volume_of(db, EDITION_ID),
        )

        # 404 on both verbs for an unknown edition.
        assert (
            httpx.put(
                f"{server}/editions/{UNKNOWN_EDITION}/owned", timeout=30.0
            ).status_code
            == 404
        )
        assert (
            httpx.delete(
                f"{server}/editions/{UNKNOWN_EDITION}/owned", timeout=30.0
            ).status_code
            == 404
        )

        # 422 on a month that is not YYYY-MM, and on bad paging.
        for bad in ("2026-13", "2026-1", "November", "2026-11-01", "", "202611"):
            assert (
                httpx.get(
                    f"{server}/history", params={"month": bad}, timeout=30.0
                ).status_code
                == 422
            ), bad
        for params in (
            {"page": 0},
            {"page": -1},
            {"page_size": 0},
            {"page_size": 500},
        ):
            assert (
                httpx.get(f"{server}/editions", params=params, timeout=30.0).status_code
                == 422
            ), params
        assert (
            httpx.get(
                f"{server}/editions", params={"collection": "maybe"}, timeout=30.0
            ).status_code
            == 422
        )

        # Serving editions and history is a database read, not an API call.
        with db.cursor() as cur:
            cur.execute("select count(*) from cv.request_log")
            assert cur.fetchone()[0] == log_before
    finally:
        restore_owned(db, owned_before)

    assert owned_rows(db) == owned_before
    assert table_digest(db, "user_edition_owned") == owned_digest
    assert table_digest(db, "user_issue_read") == read_digest


def test_editions_list_is_paginated_and_filtered(
    server: str, db: psycopg.Connection
) -> None:
    with db.cursor() as cur:
        cur.execute("select count(*) from user_edition_owned")
        owned_before = cur.fetchone()[0]
        cur.execute(
            "select count(distinct e.id) from canonical_edition e "
            "join edition_issue ei on ei.canonical_edition_id = e.id "
            "join canonical_issue ci on ci.id = ei.canonical_issue_id "
            "join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id "
            "and ic.orphaned_at is null"
        )
        expected_total = cur.fetchone()[0]

    first = httpx.get(f"{server}/editions", timeout=60.0).json()
    assert first["page"] == 1
    assert first["page_size"] == 50
    assert len(first["items"]) == 50
    assert first["total"] == expected_total

    second = httpx.get(f"{server}/editions", params={"page": 2}, timeout=60.0).json()
    assert second["total"] == first["total"]
    ids_first = {item["canonical_edition_id"] for item in first["items"]}
    ids_second = {item["canonical_edition_id"] for item in second["items"]}
    assert ids_first.isdisjoint(ids_second)

    # Order is lower(name), number, id, as Postgres sorts it.
    with db.cursor() as cur:
        cur.execute(
            "select e.id from canonical_edition e "
            "join (select ei.canonical_edition_id as id from edition_issue ei "
            "      join canonical_issue ci on ci.id = ei.canonical_issue_id "
            "      join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id "
            "      and ic.orphaned_at is null group by 1) s on s.id = e.id "
            "order by lower(e.name), e.number, e.id limit 100"
        )
        expected = [row[0] for row in cur.fetchall()]
    assert [
        item["canonical_edition_id"] for item in first["items"] + second["items"]
    ] == expected

    filtered = httpx.get(
        f"{server}/editions",
        params={"q": "the 52 omnibus", "page_size": 100},
        timeout=60.0,
    ).json()
    assert 0 < filtered["total"] < first["total"]
    assert all("52 omnibus" in item["name"].lower() for item in filtered["items"])

    collections = httpx.get(
        f"{server}/editions",
        params={"collection": "only", "page_size": 100},
        timeout=60.0,
    ).json()
    singles = httpx.get(
        f"{server}/editions",
        params={"collection": "exclude", "page_size": 100},
        timeout=60.0,
    ).json()
    assert all(item["is_collection"] for item in collections["items"])
    assert not any(item["is_collection"] for item in singles["items"])
    assert collections["total"] + singles["total"] == first["total"]

    # The row the UI toggles carries what the page renders: a shelf count.
    row = next(
        item for item in filtered["items"] if item["canonical_edition_id"] == EDITION_ID
    )
    assert row["name"] == EDITION_LABEL
    assert row["number"] == "[nn]"
    assert row["is_collection"] is True
    assert row["shelf_issue_count"] == len(edition_issue_ids(db, EDITION_ID))
    assert row["owned"] is False

    with db.cursor() as cur:
        cur.execute("select count(*) from user_edition_owned")
        assert cur.fetchone()[0] == owned_before
