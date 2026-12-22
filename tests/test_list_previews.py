"""P4: bounded reading-list previews for Up Next — GET /lists/previews.

Up Next used to read GET /lists and then one GET /lists/{id} detail per
unfinished list — up to seven requests and per-list SQL for six rows. P4 adds
one protected, bounded read: the first six lists in the server's own order,
carrying the same counts GET /lists prints and each list's first unread issue
in stored position order, in a constant two statements whatever the data
holds. The ordinary list API — summaries, details, groups — is unchanged.

Synthetic lists are seeded only in the suite's disposable copy and removed in
teardown; pre-existing rows are digested before and after, and
``cv.request_log`` is asserted unchanged around every test.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import psycopg
import pytest

from support import SECRET, database_url

from longbox.api import session

#: The conftest server fixture reads this to turn the gate on.
SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": None}
SERVER_DEADLINE = 60.0

LIST_PREFIX = "00 P4 Preview Synthetic "
LIST_NAMES = tuple(f"{LIST_PREFIX}{index:02d}" for index in range(1, 9))

SWEEP_PREFIX = "00 P4 Preview Sweep "
SWEEP_NAMES = tuple(f"{SWEEP_PREFIX}{index:02d}" for index in range(1, 7))

TABLES = (
    "user_reading_list",
    "user_reading_list_issue",
    "user_reading_list_group",
    "user_issue_read",
)

PREVIEW_KEYS = {"id", "name", "issue_count", "read_count", "first_unread"}
PREVIEW_ISSUE_KEYS = {"canonical_issue_id", "series_name", "issue_number", "cover_url"}
SUMMARY_KEYS = {"id", "name", "issue_count", "created_at", "read_count"}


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


def request_log_mark(conn: psycopg.Connection) -> tuple[int, int]:
    with conn.cursor() as cur:
        cur.execute("select count(*), coalesce(max(id), 0) from cv.request_log")
        rows, newest = cur.fetchone()
        return int(rows), int(newest)


@pytest.fixture(autouse=True)
def zero_comicvine_calls() -> Iterator[None]:
    """cv.request_log count and max id must not move for any test here."""
    with psycopg.connect(database_url()) as conn:
        before = request_log_mark(conn)
    yield
    with psycopg.connect(database_url()) as conn:
        after = request_log_mark(conn)
    assert after == before, "a preview test moved cv.request_log"


def cleanup_named(conn: psycopg.Connection, names: tuple[str, ...]) -> None:
    """Remove the lists this module seeded, with their entries and groups."""
    with conn.cursor() as cur:
        cur.execute(
            "select id from user_reading_list where name = any(%s)",
            (list(names),),
        )
        ids = [int(row[0]) for row in cur.fetchall()]
        if ids:
            cur.execute(
                "delete from user_reading_list_issue where list_id = any(%s)",
                (ids,),
            )
            cur.execute(
                "delete from user_reading_list_group where list_id = any(%s)",
                (ids,),
            )
            cur.execute("delete from user_reading_list where id = any(%s)", (ids,))
    conn.commit()


def unread_numbered(
    conn: psycopg.Connection, direction: str, limit: int
) -> list[tuple[int, str]]:
    """Unread numbered issues, extremes first — the wrong-number-order trap."""
    with conn.cursor() as cur:
        cur.execute(
            "select ci.id, coalesce(gi.number, cvi.issue_number) as num "
            "from canonical_issue ci "
            "left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id "
            "left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id "
            "left join user_issue_read r on r.canonical_issue_id = ci.id "
            "where r.canonical_issue_id is null "
            "and coalesce(gi.number, cvi.issue_number) ~ '^[0-9]+$' "
            f"order by cast(coalesce(gi.number, cvi.issue_number) as int) {direction} "
            "limit %s",
            (limit,),
        )
        return [(int(row[0]), str(row[1])) for row in cur.fetchall()]


def read_issue_ids(conn: psycopg.Connection, limit: int) -> list[int]:
    with conn.cursor() as cur:
        cur.execute(
            "select ci.id from canonical_issue ci "
            "join user_issue_read r on r.canonical_issue_id = ci.id "
            "order by ci.id limit %s",
            (limit,),
        )
        return [int(row[0]) for row in cur.fetchall()]


def seed_lists(conn: psycopg.Connection) -> dict[str, Any]:
    """Eight synthetic lists: one unfinished in a wrong number order, one
    fully read, six empty — sorting ahead of any pre-existing list."""
    read_ids = read_issue_ids(conn, 2)
    assert len(read_ids) == 2, "the test copy needs two existing read issues"
    hi = unread_numbered(conn, "desc", 1)
    lo = unread_numbered(conn, "asc", 1)
    assert hi and lo, "the test copy needs unread numbered issues"
    (hi_id, hi_num), (lo_id, lo_num) = hi[0], lo[0]
    assert hi_id != lo_id and int(hi_num) > int(lo_num), (
        "need two distinct unread issues whose number order differs from position"
    )

    ids: dict[str, int] = {}
    with conn.cursor() as cur:
        for name in LIST_NAMES:
            cur.execute(
                "insert into user_reading_list (name) values (%s) returning id",
                (name,),
            )
            ids[name] = int(cur.fetchone()[0])
        position_id = ids[LIST_NAMES[0]]
        done_id = ids[LIST_NAMES[1]]
        cur.executemany(
            "insert into user_reading_list_issue "
            "(list_id, canonical_issue_id, position) values (%s, %s, %s)",
            [
                # Position order puts the larger-numbered unread issue first,
                # so a number-sorted preview would pick the wrong one.
                (position_id, read_ids[0], 1),
                (position_id, hi_id, 2),
                (position_id, lo_id, 3),
                (done_id, read_ids[0], 1),
                (done_id, read_ids[1], 2),
            ],
        )
    conn.commit()
    return {
        "position_id": position_id,
        "done_id": done_id,
        "first_issue": hi_id,
        "first_number": hi_num,
        "later_issue": lo_id,
        "later_number": lo_num,
        "empty_ids": [ids[name] for name in LIST_NAMES[2:6]],
        "hidden_ids": [ids[name] for name in LIST_NAMES[6:8]],
    }


def first_unread_of(detail: dict[str, Any]) -> dict[str, Any] | None:
    """The detail's own first unread, in the array's stored position order."""
    for issue in detail["issues"]:
        if not issue["read"]:
            return issue
    return None


def test_preview_route_is_behind_the_session_gate(
    server: str, client: httpx.Client
) -> None:
    """No OPEN_PATHS exception: 401 without a token, 200 with one."""
    assert "/lists/previews" not in session.OPEN_PATHS
    assert not session.is_open_path("/lists/previews")
    with httpx.Client(base_url=server, timeout=30.0) as anonymous:
        refused = anonymous.get("/lists/previews")
        assert refused.status_code == 401, refused.text
        assert refused.json() == {"detail": "session token required"}
    answered = client.get("/lists/previews")
    assert answered.status_code == 200, answered.text
    assert isinstance(answered.json(), list)


def test_previews_match_the_first_six_summaries_and_their_first_unread(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """Parity with the ordinary API, bounded to the first six in server order.

    Counts equal GET /lists row for row; each first_unread equals the first
    unread entry of GET /lists/{id} in stored position order — including the
    seeded trap where position order and number order disagree — and is null
    for caught-up and empty lists. Rows past the sixth are excluded, and the
    ordinary summary and detail shapes are unchanged.
    """
    before = snapshot(db)
    cleanup_named(db, LIST_NAMES)
    try:
        seeded = seed_lists(db)

        summaries = client.get("/lists", timeout=30.0)
        assert summaries.status_code == 200, summaries.text
        all_lists = summaries.json()
        assert len(all_lists) > 6, "the seeded lists did not land"
        for row in all_lists:
            assert set(row.keys()) == SUMMARY_KEYS, row
        assert [row["name"] for row in all_lists[:6]] == list(LIST_NAMES[:6]), (
            "the synthetic lists did not sort into the first six"
        )

        response = client.get("/lists/previews", timeout=30.0)
        assert response.status_code == 200, response.text
        previews = response.json()
        # Bounded: six rows whatever the table holds; the seventh, eighth and
        # every pre-existing list are excluded.
        assert len(previews) == 6, previews
        assert [p["id"] for p in previews] == [row["id"] for row in all_lists[:6]]
        hidden = set(seeded["hidden_ids"]) | {row["id"] for row in all_lists[6:]}
        assert not hidden & {p["id"] for p in previews}

        for preview, summary in zip(previews, all_lists[:6]):
            assert set(preview.keys()) == PREVIEW_KEYS, preview
            assert preview["name"] == summary["name"]
            assert preview["issue_count"] == summary["issue_count"]
            assert preview["read_count"] == summary["read_count"]

            # Parity with the ordinary detail read, issue for issue.
            detail_response = client.get(f"/lists/{preview['id']}", timeout=30.0)
            assert detail_response.status_code == 200, detail_response.text
            detail = detail_response.json()
            assert set(detail.keys()) == {
                "id",
                "name",
                "created_at",
                "groups",
                "issues",
            }
            assert len(detail["issues"]) == preview["issue_count"]
            assert (
                sum(1 for issue in detail["issues"] if issue["read"])
                == (preview["read_count"])
            )
            expected = first_unread_of(detail)
            if expected is None:
                assert preview["first_unread"] is None, preview
            else:
                found = preview["first_unread"]
                assert found is not None, preview
                assert set(found.keys()) == PREVIEW_ISSUE_KEYS, found
                assert found["canonical_issue_id"] == expected["canonical_issue_id"]
                assert found["series_name"] == expected["series_name"]
                assert found["issue_number"] == expected["issue_number"]
                assert found["cover_url"] == expected["cover_url"]

        # The trap: stored position order, never number order.
        position = next(p for p in previews if p["id"] == seeded["position_id"])
        assert position["first_unread"] is not None
        assert position["first_unread"]["canonical_issue_id"] == seeded["first_issue"]
        assert position["first_unread"]["issue_number"] == seeded["first_number"]
        assert position["read_count"] == 1 and position["issue_count"] == 3

        # Caught up and empty states carry a null first_unread.
        done = next(p for p in previews if p["id"] == seeded["done_id"])
        assert done["first_unread"] is None
        assert done["read_count"] == done["issue_count"] == 2
        for empty_id in seeded["empty_ids"]:
            empty = next(p for p in previews if p["id"] == empty_id)
            assert empty["first_unread"] is None
            assert empty["issue_count"] == 0 and empty["read_count"] == 0
    finally:
        cleanup_named(db, LIST_NAMES)
    assert snapshot(db) == before, "pre-existing rows moved or synthetic rows leaked"


class CountingCursor:
    """A cursor proxy that records every statement and its parameters."""

    def __init__(self, inner: Any, log: list[tuple[str, Any]]) -> None:
        self._inner = inner
        self._log = log

    def __enter__(self) -> "CountingCursor":
        return self

    def __exit__(self, *_exc: object) -> bool:
        self._inner.close()
        return False

    def execute(self, sql: str, params: Any = None) -> None:
        self._log.append((str(sql), params))
        if params is None:
            self._inner.execute(sql)
        else:
            self._inner.execute(sql, params)

    def fetchone(self) -> Any:
        return self._inner.fetchone()

    def fetchall(self) -> Any:
        return self._inner.fetchall()


class CountingConnection:
    """A connection proxy whose cursors record their SQL."""

    def __init__(self, inner: psycopg.Connection) -> None:
        self._inner = inner
        self.log: list[tuple[str, Any]] = []

    def cursor(self) -> CountingCursor:
        return CountingCursor(self._inner.cursor(), self.log)


def test_the_preview_handler_runs_two_statements_for_zero_to_six_unfinished(
    db: psycopg.Connection,
) -> None:
    """Constant SQL: two statements whatever zero to six lists hold unread.

    The sweep seeds six lists sorting ahead of everything else and gives the
    first n of them one unread entry, for n in 0..6; every replay runs exactly
    two statements — the bounded six-list read and one first-unread read over
    those ids as a single array parameter, never per-list SQL. A rolled-back
    delete of every list proves the empty answer is the same two statements.
    """
    from longbox.api.routers.lists import load_list_previews

    before = snapshot(db)
    cleanup_named(db, SWEEP_NAMES)
    try:
        unread = unread_numbered(db, "asc", 1)
        assert unread, "the test copy needs an unread numbered issue"
        issue_id = unread[0][0]
        with db.cursor() as cur:
            sweep_ids: list[int] = []
            for name in SWEEP_NAMES:
                cur.execute(
                    "insert into user_reading_list (name) values (%s) returning id",
                    (name,),
                )
                sweep_ids.append(int(cur.fetchone()[0]))
        db.commit()

        counting = CountingConnection(db)
        for n in range(0, 7):
            with db.cursor() as cur:
                cur.execute(
                    "delete from user_reading_list_issue where list_id = any(%s)",
                    (sweep_ids,),
                )
                cur.executemany(
                    "insert into user_reading_list_issue "
                    "(list_id, canonical_issue_id, position) values (%s, %s, 1)",
                    [(list_id, issue_id) for list_id in sweep_ids[:n]],
                )
            db.commit()

            counting.log.clear()
            previews = load_list_previews(counting)  # type: ignore[arg-type]
            assert len(counting.log) == 2, (n, counting.log)
            bounded_sql, first_sql = counting.log[0][0], counting.log[1][0]
            assert "limit" in bounded_sql.lower()
            assert "any(" in first_sql.lower()
            # One array parameter over at most six ids, not per-list parameters.
            params = counting.log[1][1]
            assert isinstance(params, tuple) and len(params) == 1
            assert isinstance(params[0], list) and len(params[0]) <= 6
            assert len(previews) == 6
            assert [p.id for p in previews] == sweep_ids
            unfinished = [p for p in previews if p.first_unread is not None]
            assert len(unfinished) == n, (n, previews)
            for preview in unfinished:
                assert preview.first_unread is not None
                assert preview.first_unread.canonical_issue_id == issue_id

        # The empty answer: no lists at all, inside a transaction that rolls
        # back, so no pre-existing row is touched.
        class _Rollback(Exception):
            pass

        try:
            with db.transaction():
                with db.cursor() as cur:
                    cur.execute("delete from user_reading_list_issue")
                    cur.execute("delete from user_reading_list_group")
                    cur.execute("delete from user_reading_list")
                counting.log.clear()
                previews = load_list_previews(counting)  # type: ignore[arg-type]
                assert previews == []
                assert len(counting.log) == 2, counting.log
                raise _Rollback()
        except _Rollback:
            pass
    finally:
        cleanup_named(db, SWEEP_NAMES)
    assert snapshot(db) == before, "pre-existing rows moved or synthetic rows leaked"
