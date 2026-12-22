"""P6: one atomic mutation request per reading-list selection.

The claim: sending hand-picked issues to a list, or removing a run, costs one
mutation request per selection, succeeds atomically, and leaves the existing
single, range, series and book routes untouched. These tests drive the two new
additive routes over a real uvicorn — `POST /lists/{id}/issues/batch` and
`DELETE /lists/{id}/issues/batch` — and replay the handlers in-process under a
counting cursor to prove the SQL stays constant as the selection grows.
"""

from __future__ import annotations

import os
import time
from datetime import datetime
from typing import Any

import httpx
import psycopg

from support import SECRET

#: The conftest server fixture reads this to turn the gate on.
SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": ""}

UNKNOWN_ID = 999_999_999
#: Action Comics on the scratch copy: 864 canonical issues, enough for 100.
SERIES_ID = 19
TABLES = (
    "user_reading_list",
    "user_reading_list_issue",
    "user_reading_list_group",
    "user_issue_read",
)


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


def series_issues(conn: psycopg.Connection, limit: int) -> list[int]:
    """Canonical issue ids of the fixture series, in id order."""
    with conn.cursor() as cur:
        cur.execute(
            "select ci.id from canonical_issue ci"
            " where ci.canonical_series_id = %s order by ci.id limit %s",
            (SERIES_ID, limit),
        )
        return [int(row[0]) for row in cur.fetchall()]


STAMP = f"p6-{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"


def make_list(client: httpx.Client, name: str) -> int:
    created = client.post("/lists", json={"name": name})
    assert created.status_code == 201, created.text
    return int(created.json()["id"])


def detail(client: httpx.Client, list_id: int) -> dict:
    response = client.get(f"/lists/{list_id}")
    assert response.status_code == 200, response.text
    return response.json()


def test_batch_add_appends_1_10_and_100_in_selection_order(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """One request per selection; the slots land contiguous, in selection order."""
    ids = series_issues(db, 111)
    assert len(ids) == 111
    list_id = make_list(client, f"{STAMP}-order")
    try:
        sent: list[int] = []
        for size in (1, 10, 100):
            # Reversed slices: the selection order is deliberately NOT id order,
            # so a server that sorted would fail this.
            selection = list(reversed(ids[len(sent) : len(sent) + size]))
            started = time.monotonic()
            response = client.post(
                f"/lists/{list_id}/issues/batch",
                json={"canonical_issue_ids": selection},
            )
            elapsed = (time.monotonic() - started) * 1000
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["list_id"] == list_id
            assert body["added"] == size, body
            assert body["skipped"] == 0, body
            # Contiguous, extending the previous run without gaps.
            assert body["positions"] == list(
                range(len(sent) + 1, len(sent) + size + 1)
            ), body
            print(f"P6-MEASURE add n={size} ms={elapsed:.1f}", flush=True)
            sent.extend(selection)

            # The readback is exactly what was sent, in the order it was sent.
            issues = detail(client, list_id)["issues"]
            assert [i["canonical_issue_id"] for i in issues] == sent
            assert [i["position"] for i in issues] == list(range(1, len(sent) + 1))
    finally:
        client.delete(f"/lists/{list_id}")


def test_batch_add_skips_held_and_repeated_ids(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """Existing entries and repeats inside the request are skipped and counted."""
    ids = series_issues(db, 4)
    list_id = make_list(client, f"{STAMP}-skip")
    try:
        # The existing single add still works and holds the first issue.
        single = client.post(
            f"/lists/{list_id}/issues", json={"canonical_issue_id": ids[0]}
        )
        assert single.status_code == 201, single.text

        # held (ids[0]) + a repeat (ids[1] twice) + two fresh: added 2, skipped 2.
        response = client.post(
            f"/lists/{list_id}/issues/batch",
            json={"canonical_issue_ids": [ids[0], ids[1], ids[1], ids[2]]},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["added"] == 2, body
        assert body["skipped"] == 2, body
        assert body["positions"] == [2, 3], body
        issues = detail(client, list_id)["issues"]
        assert [i["canonical_issue_id"] for i in issues] == ids[:3]
        assert [i["position"] for i in issues] == [1, 2, 3]

        # Idempotent: the same selection again adds nothing and skips all four.
        again = client.post(
            f"/lists/{list_id}/issues/batch",
            json={"canonical_issue_ids": [ids[0], ids[1], ids[1], ids[2]]},
        )
        assert again.status_code == 200
        assert again.json()["added"] == 0
        assert again.json()["skipped"] == 4
        assert again.json()["positions"] == []
        assert len(detail(client, list_id)["issues"]) == 3
    finally:
        client.delete(f"/lists/{list_id}")


def test_batch_add_refuses_unknown_ids_and_writes_nothing(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """Any invalid id refuses the whole selection; nothing partial is saved."""
    ids = series_issues(db, 3)
    list_id = make_list(client, f"{STAMP}-invalid")
    try:
        before = snapshot(db)
        # The unknown id sits in the middle: a per-issue loop would have written
        # the first id before refusing the second.
        response = client.post(
            f"/lists/{list_id}/issues/batch",
            json={"canonical_issue_ids": [ids[0], UNKNOWN_ID, ids[1]]},
        )
        assert response.status_code == 404, response.text
        assert str(UNKNOWN_ID) in response.json()["detail"], response.text
        assert snapshot(db) == before, "a refused batch add still wrote"
        assert detail(client, list_id)["issues"] == []

        # Unknown list, and an empty selection, are refused too.
        assert (
            client.post(
                f"/lists/{UNKNOWN_ID}/issues/batch",
                json={"canonical_issue_ids": [ids[0]]},
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/lists/{list_id}/issues/batch", json={"canonical_issue_ids": []}
            ).status_code
            == 422
        )
        assert snapshot(db) == before
    finally:
        client.delete(f"/lists/{list_id}")


def test_batch_remove_deletes_a_run_compacts_and_prunes_once(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """A multi-entry removal is one request: delete together, compact and prune once."""
    ids = series_issues(db, 10)
    list_id = make_list(client, f"{STAMP}-remove")
    try:
        added = client.post(
            f"/lists/{list_id}/issues/batch",
            json={"canonical_issue_ids": ids},
        )
        assert added.status_code == 200, added.text
        assert added.json()["added"] == 10

        # A group over three of the entries, through the existing group route.
        grouped = client.post(
            f"/lists/{list_id}/groups",
            json={"name": "p6 block", "canonical_issue_ids": ids[7:10]},
        )
        assert grouped.status_code == 201, grouped.text
        assert len(grouped.json()["groups"]) == 1

        # Remove four entries — including the group's whole contents — in one
        # request, with a repeat inside the selection.
        response = client.request(
            "DELETE",
            f"/lists/{list_id}/issues/batch",
            json={"canonical_issue_ids": [ids[1], ids[7], ids[8], ids[9], ids[7]]},
        )
        assert response.status_code == 204, response.text

        body = detail(client, list_id)
        remaining = [i["canonical_issue_id"] for i in body["issues"]]
        assert remaining == [ids[0], ids[2], ids[3], ids[4], ids[5], ids[6]], remaining
        # Compacted once: the survivors are renumbered 1..6 in their old order.
        assert [i["position"] for i in body["issues"]] == [1, 2, 3, 4, 5, 6]
        # The group held only removed entries, so the prune took it back.
        assert body["groups"] == [], body["groups"]

        # A group that keeps entries survives a partial removal of its contents.
        regroup = client.post(
            f"/lists/{list_id}/groups",
            json={"name": "p6 half", "canonical_issue_ids": [ids[2], ids[3]]},
        )
        assert regroup.status_code == 201, regroup.text
        half = client.request(
            "DELETE",
            f"/lists/{list_id}/issues/batch",
            json={"canonical_issue_ids": [ids[2]]},
        )
        assert half.status_code == 204, half.text
        body = detail(client, list_id)
        assert [g["name"] for g in body["groups"]] == ["p6 half"]
        assert body["groups"][0]["issue_count"] == 1
        assert [i["position"] for i in body["issues"]] == [1, 2, 3, 4, 5]
    finally:
        client.delete(f"/lists/{list_id}")


def test_batch_remove_refuses_missing_ids_and_deletes_nothing(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """Any id not in the list refuses the whole removal; nothing partial goes."""
    ids = series_issues(db, 3)
    list_id = make_list(client, f"{STAMP}-missing")
    try:
        added = client.post(
            f"/lists/{list_id}/issues/batch",
            json={"canonical_issue_ids": ids[:2]},
        )
        assert added.status_code == 200, added.text
        before = snapshot(db)

        # ids[2] is a real canonical issue the list does not hold.
        response = client.request(
            "DELETE",
            f"/lists/{list_id}/issues/batch",
            json={"canonical_issue_ids": [ids[0], ids[2]]},
        )
        assert response.status_code == 404, response.text
        assert "not in that list" in response.json()["detail"], response.text
        assert str(ids[2]) in response.json()["detail"], response.text
        assert snapshot(db) == before, "a refused batch remove still deleted"
        assert len(detail(client, list_id)["issues"]) == 2

        # An unknown canonical id, an unknown list, an empty selection.
        unknown = client.request(
            "DELETE",
            f"/lists/{list_id}/issues/batch",
            json={"canonical_issue_ids": [UNKNOWN_ID]},
        )
        assert unknown.status_code == 404
        assert str(UNKNOWN_ID) in unknown.json()["detail"], unknown.text
        assert (
            client.request(
                "DELETE",
                f"/lists/{UNKNOWN_ID}/issues/batch",
                json={"canonical_issue_ids": [ids[0]]},
            ).status_code
            == 404
        )
        assert (
            client.request(
                "DELETE",
                f"/lists/{list_id}/issues/batch",
                json={"canonical_issue_ids": []},
            ).status_code
            == 422
        )
        assert snapshot(db) == before

        # The existing single remove still answers exactly as it did.
        single = client.delete(f"/lists/{list_id}/issues/{ids[0]}")
        assert single.status_code == 204
        assert [i["canonical_issue_id"] for i in detail(client, list_id)["issues"]] == [
            ids[1]
        ]
    finally:
        client.delete(f"/lists/{list_id}")


def test_batch_routes_are_behind_the_session_gate(server: str) -> None:
    """No OPEN_PATHS exception: both new routes answer 401 without a token."""
    from longbox.api import session

    assert not session.is_open_path("/lists/1/issues/batch")
    with httpx.Client(base_url=server, timeout=30.0) as anonymous:
        for method in ("POST", "DELETE"):
            refused = anonymous.request(
                method,
                "/lists/1/issues/batch",
                json={"canonical_issue_ids": [1]},
            )
            assert refused.status_code == 401, f"{method}: {refused.text}"
            assert refused.json() == {"detail": "session token required"}


class _CountingCursor:
    """A cursor proxy that records every statement it executes."""

    def __init__(self, inner: Any, log: list[str]) -> None:
        self._inner = inner
        self._log = log

    def __enter__(self) -> "_CountingCursor":
        return self

    def __exit__(self, *_exc: object) -> bool:
        self._inner.close()
        return False

    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> None:
        self._log.append(str(sql))
        if params is None:
            self._inner.execute(sql)
        else:
            self._inner.execute(sql, params)

    def fetchone(self) -> Any:
        return self._inner.fetchone()

    def fetchall(self) -> Any:
        return self._inner.fetchall()


class _CountingConnection:
    """A connection proxy whose cursors record SQL; commit is a no-op.

    The handlers under test commit themselves, so the replay runs inside one
    real transaction that the test rolls back at the end: nothing persists.
    """

    def __init__(self, inner: psycopg.Connection) -> None:
        self._inner = inner
        self.log: list[str] = []

    def cursor(self) -> _CountingCursor:
        return _CountingCursor(self._inner.cursor(), self.log)

    def transaction(self) -> Any:
        class _Noop:
            def __enter__(self) -> None:
                return None

            def __exit__(self, *_exc: object) -> bool:
                return False

        return _Noop()

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass


def test_batch_handlers_run_constant_sql_for_1_and_100(
    db: psycopg.Connection,
) -> None:
    """The write SQL is constant as the selection grows: no per-issue loops."""
    from longbox.api.routers.lists import (
        ReadingListBatchWrite,
        add_list_issues_batch,
        remove_list_issues_batch,
    )

    ids = series_issues(db, 100)
    counting = _CountingConnection(db)
    try:
        with db.cursor() as cur:
            cur.execute(
                "insert into user_reading_list (name) values ('p6-counting') "
                "returning id"
            )
            list_id = int(cur.fetchone()[0])

        def replay_add(selection: list[int]) -> list[str]:
            counting.log.clear()
            result = add_list_issues_batch(
                list_id,
                counting,  # type: ignore[arg-type]
                ReadingListBatchWrite(canonical_issue_ids=selection),
            )
            assert result.added == len(selection)
            return list(counting.log)

        one = replay_add(ids[:1])
        hundred = replay_add(ids[1:101])
        assert len(one) == len(hundred), (len(one), len(hundred))
        # lock, bulk status read, one set-based insert — whatever the size.
        assert len(hundred) == 3, hundred
        assert any("for update" in sql for sql in hundred)
        assert sum("insert into user_reading_list_issue" in sql for sql in hundred) == 1
        print(f"P6-MEASURE sql add n=1 statements={len(one)}", flush=True)
        print(f"P6-MEASURE sql add n=100 statements={len(hundred)}", flush=True)

        def replay_remove(selection: list[int]) -> list[str]:
            counting.log.clear()
            remove_list_issues_batch(
                list_id,
                counting,  # type: ignore[arg-type]
                ReadingListBatchWrite(canonical_issue_ids=selection),
            )
            return list(counting.log)

        one_rm = replay_remove(ids[:1])
        hundred_rm = replay_remove(ids[1:101])
        assert len(one_rm) == len(hundred_rm), (len(one_rm), len(hundred_rm))
        # lock, bulk status read, one delete, one compact, one prune.
        assert len(hundred_rm) == 5, hundred_rm
        assert (
            sum("delete from user_reading_list_issue" in sql for sql in hundred_rm) == 1
        )
        assert sum("row_number()" in sql for sql in hundred_rm) == 1
        assert (
            sum("delete from user_reading_list_group" in sql for sql in hundred_rm) == 1
        )
        print(f"P6-MEASURE sql remove n=1 statements={len(one_rm)}", flush=True)
        print(f"P6-MEASURE sql remove n=100 statements={len(hundred_rm)}", flush=True)
    finally:
        db.rollback()

    # The replay persisted nothing.
    with db.cursor() as cur:
        cur.execute("select count(*) from user_reading_list where name = 'p6-counting'")
        assert cur.fetchone()[0] == 0
