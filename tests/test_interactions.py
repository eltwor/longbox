from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from datetime import date

import httpx
import psycopg
import pytest

from support import FRONTEND, jsdom
from longbox.character_stats import refresh_reads

SERIES_ID = 77
DUPLICATE_SERIES_ID = 1
# Catwoman: no shelf rows and no issue links, so it displays no number to target.
NUMBERLESS_SERIES_ID = 1514
# Superman: no GCD series link, but all 227 shelf rows display a GCD issue number.
UNLINKED_NUMBERED_SERIES_ID = 1511


SERVER_DEADLINE = 30.0


def stats_digest(conn: psycopg.Connection) -> tuple[int, str]:
    """character_stats over its value columns, so a stale count cannot hide.

    updated_at is deliberately absent: it is a D97 write timestamp that every
    refresh re-stamps, and the owner accepted that churn as a class. The
    counts are what the cleanup must bring back byte-exact.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select count(*), md5(coalesce(string_agg(t::text, '|' "
            "order by t.canonical_id), '')) from ("
            "select canonical_id, catalog_issues, owned_issues, read_issues,"
            " persona_shelf_issues from character_stats) t"
        )
        return cur.fetchone()


@pytest.fixture(scope="module", autouse=True)
def stats_restored(db: psycopg.Connection) -> Iterator[None]:
    """T43: character_stats value columns return byte-exact across the module.

    Asserted at teardown so it runs even when a test fails mid-write: each
    test's clear/restore re-converges the counts (D97), and this fingerprint
    proves the module left them where it found them, on every run.
    """
    before = stats_digest(db)
    yield
    assert stats_digest(db) == before, "character_stats moved during the module"


def series_issues(
    conn: psycopg.Connection, series_id: int = SERIES_ID
) -> list[tuple[int, str]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            select ci.id, coalesce(gi.number, '')
            from canonical_issue ci
            join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id
            left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
            where ci.canonical_series_id = %s and ic.orphaned_at is null
            order by coalesce(gi.sort_code, 0), gi.id, ci.id
            """,
            (series_id,),
        )
        return cur.fetchall()


def read_rows(conn: psycopg.Connection, issue_ids: list[int]) -> list[tuple[int, date]]:
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_issue_id, read_at from user_issue_read "
            "where canonical_issue_id = any(%s) order by canonical_issue_id",
            (issue_ids,),
        )
        return cur.fetchall()


def snapshot_reads(
    conn: psycopg.Connection, issue_ids: list[int]
) -> tuple[list[str], list[tuple]]:
    """The full rows of these marks — every column — for the restore (T43).

    read_rows stays the two-column pin the assertions use; the restore needs
    the whole row, because a two-column re-insert re-stamps created_at and
    drops the read-via columns (the driver-proven 2026-12-21 content mismatch).
    """
    with conn.cursor() as cur:
        cur.execute(
            "select * from user_issue_read where canonical_issue_id = any(%s) "
            "order by canonical_issue_id",
            (issue_ids,),
        )
        columns = [description.name for description in cur.description]
        return columns, cur.fetchall()


def restore_reads(
    conn: psycopg.Connection,
    issue_ids: list[int],
    snapshot: tuple[list[str], list[tuple]],
) -> None:
    """Put these marks back exactly and re-converge character_stats (T43).

    The refresh is the D97 maintenance the app's own write path performs —
    refresh_reads maps each canonical issue to its gcd issue and recomputes
    the characters appearing in it — run in the same transaction as the
    restore, before the commit. The app commits its own mark writes on its own
    connection, so without this read_issues stays at the value the app last
    computed. It covers exactly the issues whose mark existence the restore
    changes.
    """
    columns, rows = snapshot
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_issue_id from user_issue_read "
            "where canonical_issue_id = any(%s)",
            (issue_ids,),
        )
        current_ids = {row[0] for row in cur.fetchall()}
        cur.execute(
            "delete from user_issue_read where canonical_issue_id = any(%s)",
            (issue_ids,),
        )
        placeholders = ", ".join(["%s"] * len(columns))
        insert = (
            f"insert into user_issue_read ({', '.join(columns)}) "
            f"values ({placeholders})"
        )
        for row in rows:
            cur.execute(insert, row)
    restored_ids = {row[columns.index("canonical_issue_id")] for row in rows}
    refresh_reads(conn, sorted(current_ids ^ restored_ids))
    conn.commit()


def clear_reads(conn: psycopg.Connection, issue_ids: list[int]) -> None:
    """Start the run from nothing: the shelf is read from by hand between runs.

    T43: the delete re-converges character_stats in the same transaction,
    before the commit (D97) — the app refreshes inside every mark write it
    commits on its own connection, so this direct-SQL delete must too. The
    refresh covers exactly the issues that held a mark.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_issue_id from user_issue_read "
            "where canonical_issue_id = any(%s)",
            (issue_ids,),
        )
        held = [row[0] for row in cur.fetchall()]
        cur.execute(
            "delete from user_issue_read where canonical_issue_id = any(%s)",
            (issue_ids,),
        )
    refresh_reads(conn, held)
    conn.commit()


def read_count(conn: psycopg.Connection, series_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from canonical_issue ci "
            "join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id "
            "join user_issue_read r on r.canonical_issue_id = ci.id "
            "where ci.canonical_series_id = %s and ic.orphaned_at is null",
            (series_id,),
        )
        return cur.fetchone()[0]


def shelf_read_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from user_issue_read r "
            "join canonical_issue ci on ci.id = r.canonical_issue_id "
            "join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id "
            "where ic.orphaned_at is null"
        )
        return cur.fetchone()[0]


def put_progress(base: str, series_id: int, through: str):
    return httpx.put(
        f"{base}/series/{series_id}/progress",
        json={"through": through},
        timeout=10.0,
    )


def test_interactions_end_to_end(server: str, db: psycopg.Connection) -> None:
    issues = series_issues(db)
    assert [number for _, number in issues] == ["1", "2", "3", "4"]
    issue_ids = [issue_id for issue_id, _ in issues]
    # The shelf is read from by hand between runs, so the baseline is whatever
    # the database holds now — recorded, then lifted so the run starts from
    # nothing. What must not move is this test's own footprint.
    shelf_before = shelf_read_count(db)
    snapshot = read_rows(db, issue_ids)
    full_snapshot = snapshot_reads(db, issue_ids)
    clear_reads(db, issue_ids)
    assert read_rows(db, issue_ids) == []
    assert shelf_before > 0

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
                "LONGBOX_TEST_SERIES_ID": str(SERIES_ID),
                "LONGBOX_TEST_ISSUE_ID": str(issue_ids[0]),
                # The bulk mark ("progress through #N") had its input on the
                # Library's series row, which D3 removed; the volume page (D4) is
                # where it returns, so the endpoint keeps its own tests below and
                # the UI half is the read toggle and the card that counts it.
                "LONGBOX_TEST_THROUGH": issues[-1][1],
            }
        )
        result = jsdom("src/interactions.test.tsx", env=env, timeout=180)
        assert result.returncode == 0, result.stdout + result.stderr

        # What the page did, and what it cleanly undid: the read toggle marked
        # one issue and cleared it again, so the UI's own footprint is nothing.
        assert read_rows(db, issue_ids) == []

        # The bulk mark through its endpoint. Its input was on the Library's
        # series row, which D3 removed; the volume page (D4) is where it returns,
        # so the endpoint is driven directly until then.
        first = put_progress(server, SERIES_ID, issues[-1][1])
        assert first.status_code == 200, first.text
        assert first.json()["marked"] == 4
        assert read_count(db, SERIES_ID) == 4
        rows = read_rows(db, issue_ids)
        assert len(rows) == 4

        second = put_progress(server, SERIES_ID, issues[-1][1])
        assert second.status_code == 200, second.text
        payload = second.json()
        assert payload["canonical_series_id"] == SERIES_ID
        assert payload["through"] == issues[-1][1]
        assert payload["marked"] == 0
        assert payload["cleared"] == 0
        assert payload["read_count"] == 4
        assert payload["issue_count"] == 4

        third = put_progress(server, SERIES_ID, issues[-1][1])
        assert third.status_code == 200, third.text
        assert third.json()["marked"] == 0
        assert third.json()["cleared"] == 0
    finally:
        restore_reads(db, issue_ids, full_snapshot)

    assert read_rows(db, issue_ids) == snapshot
    assert read_count(db, SERIES_ID) == len(snapshot)
    assert shelf_read_count(db) == shelf_before


def test_progress_404_and_422_do_not_write(server: str, db: psycopg.Connection) -> None:
    issues = series_issues(db)
    issue_ids = [issue_id for issue_id, _ in issues]
    shelf_before = shelf_read_count(db)
    full_snapshot = snapshot_reads(db, issue_ids)
    clear_reads(db, issue_ids)
    assert read_rows(db, issue_ids) == []

    try:
        missing = put_progress(server, 999_999_999, "1")
        assert missing.status_code == 404

        empty = put_progress(server, SERIES_ID, "   ")
        assert empty.status_code == 422

        unknown_issue = put_progress(server, SERIES_ID, "99")
        assert unknown_issue.status_code == 422

        duplicate_before = read_count(db, DUPLICATE_SERIES_ID)
        duplicate = put_progress(server, DUPLICATE_SERIES_ID, "0")
        assert duplicate.status_code == 422
        assert read_count(db, DUPLICATE_SERIES_ID) == duplicate_before

        numberless_before = read_count(db, NUMBERLESS_SERIES_ID)
        numberless = put_progress(server, NUMBERLESS_SERIES_ID, "1")
        assert numberless.status_code == 422
        assert numberless.json()["detail"].startswith("series displays no issue number")
        assert read_count(db, NUMBERLESS_SERIES_ID) == numberless_before

        assert read_rows(db, issue_ids) == []
        assert read_count(db, SERIES_ID) == 0
    finally:
        restore_reads(db, issue_ids, full_snapshot)

    assert shelf_read_count(db) == shelf_before


def test_progress_targets_an_unlinked_series_that_displays_numbers(
    server: str, db: psycopg.Connection
) -> None:
    issues = series_issues(db, UNLINKED_NUMBERED_SERIES_ID)
    assert len(issues) == 227
    assert [number for _, number in issues[:3]] == ["1", "2", "3"]
    issue_ids = [issue_id for issue_id, _ in issues]
    snapshot = read_rows(db, issue_ids)
    full_snapshot = snapshot_reads(db, issue_ids)
    already = {issue_id for issue_id, _ in snapshot}
    shelf_before = shelf_read_count(db)
    target = 3

    try:
        response = put_progress(server, UNLINKED_NUMBERED_SERIES_ID, "3")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["canonical_series_id"] == UNLINKED_NUMBERED_SERIES_ID
        assert payload["through"] == "3"
        assert payload["issue_count"] == 227
        assert payload["read_count"] == target
        assert payload["marked"] == sum(
            1 for issue_id, _ in issues[:target] if issue_id not in already
        )
        assert payload["cleared"] == sum(
            1 for issue_id, _ in issues[target:] if issue_id in already
        )
        assert len(read_rows(db, issue_ids)) == target

        again = put_progress(server, UNLINKED_NUMBERED_SERIES_ID, "3")
        assert again.status_code == 200
        assert again.json()["marked"] == 0
        assert again.json()["cleared"] == 0
    finally:
        restore_reads(db, issue_ids, full_snapshot)

    assert read_rows(db, issue_ids) == snapshot
    assert shelf_read_count(db) == shelf_before


def test_progress_keeps_dates_and_clears_only_after_target(
    server: str, db: psycopg.Connection
) -> None:
    issues = series_issues(db)
    issue_ids = [issue_id for issue_id, _ in issues]
    shelf_before = shelf_read_count(db)
    snapshot = read_rows(db, issue_ids)
    full_snapshot = snapshot_reads(db, issue_ids)
    clear_reads(db, issue_ids)
    assert read_rows(db, issue_ids) == []

    with db.cursor() as cur:
        cur.execute("select count(*) from canonical_issue")
        canonical_before = cur.fetchone()[0]
        cur.execute("select count(*) from issue_crosswalk")
        crosswalk_before = cur.fetchone()[0]
        cur.execute("select count(*) from gcd.gcd_issue")
        gcd_before = cur.fetchone()[0]

    try:
        first = httpx.put(
            f"{server}/issues/{issue_ids[0]}/read",
            json={"read_at": "2026-08-22"},
            timeout=10.0,
        )
        assert first.status_code == 200
        second = httpx.put(
            f"{server}/issues/{issue_ids[1]}/read",
            json={"read_at": "2026-09-01"},
            timeout=10.0,
        )
        assert second.status_code == 200
        before = read_rows(db, issue_ids)
        assert dict(before) == {
            issue_ids[0]: date(2026, 8, 22),
            issue_ids[1]: date(2026, 9, 1),
        }

        through_two = put_progress(server, SERIES_ID, "2")
        assert through_two.status_code == 200
        assert through_two.json()["marked"] == 0
        assert through_two.json()["cleared"] == 0
        assert dict(read_rows(db, issue_ids)) == dict(before)

        through_four = put_progress(server, SERIES_ID, "4")
        assert through_four.status_code == 200
        assert through_four.json()["marked"] == 2
        assert through_four.json()["cleared"] == 0
        assert through_four.json()["read_count"] == 4

        back_to_two = put_progress(server, SERIES_ID, "2")
        assert back_to_two.status_code == 200
        assert back_to_two.json()["marked"] == 0
        assert back_to_two.json()["cleared"] == 2
        assert back_to_two.json()["read_count"] == 2
        assert dict(read_rows(db, issue_ids)) == dict(before)

        trimmed = put_progress(server, SERIES_ID, " 4 ")
        assert trimmed.status_code == 200
        assert trimmed.json()["through"] == "4"
        assert trimmed.json()["marked"] == 2
        assert trimmed.json()["read_count"] == 4

        again = put_progress(server, SERIES_ID, "4")
        assert again.status_code == 200
        assert again.json()["marked"] == 0
        assert again.json()["cleared"] == 0

        with db.cursor() as cur:
            cur.execute("select count(*) from canonical_issue")
            assert cur.fetchone()[0] == canonical_before
            cur.execute("select count(*) from issue_crosswalk")
            assert cur.fetchone()[0] == crosswalk_before
            cur.execute("select count(*) from gcd.gcd_issue")
            assert cur.fetchone()[0] == gcd_before
    finally:
        restore_reads(db, issue_ids, full_snapshot)

    assert read_rows(db, issue_ids) == snapshot
    assert shelf_read_count(db) == shelf_before
