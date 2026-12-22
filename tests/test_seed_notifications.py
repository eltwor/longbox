"""T1: seed notification events for bell and push testing, with no database.

Every test uses a fake connection/cursor that records SQL and returns canned
rows. Nothing here connects to Postgres or loads a real DSN from `.env`.
"""

from __future__ import annotations

import io
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(TESTS))

import seed_notifications as seed  # noqa: E402
from synthetic_dsn import synthetic_dsn  # noqa: E402

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
#: Fake targets built by the shared helper: this file spells no connection string
#: of its own. Nothing here connects, and the hosts are reserved names.
DSN = synthetic_dsn("db.example.test", port=6543, password="secret-pw")
SECRET_DSN = synthetic_dsn(
    "ep-neon.example.test",
    port=5432,
    password="really-secret-password",
    query={"sslmode": "require"},
)

ROWS = [
    (91098, "Batman", 501, 5_000_001, "105"),
    (166619, "Nightwing", 502, 5_000_002, "87"),
    (796, "Superman", 503, 5_000_003, "6"),
    (123456, "Wonder Woman", 504, 5_000_004, "12"),
]


class FakeCursor:
    def __init__(self, conn: FakeConnection) -> None:
        self.conn = conn
        self.rows: list[tuple[Any, ...]] = []

    def __enter__(self) -> FakeCursor:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False

    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> None:
        self.conn.sql.append((sql, params))
        self.rows = self.conn.answer(sql, params)

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.rows[0] if self.rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self.rows)


class FakeConnection:
    """Records SQL and answers canned rows; no socket, no real database."""

    def __init__(
        self,
        *,
        candidate_rows: list[Any] | None = None,
        existing_max: int | None = None,
        inserted_ids: list[int] | None = None,
        seed_ids: list[int] | None = None,
        deleted_ids: list[int] | None = None,
        visible: int = 0,
        unread: int = 0,
    ) -> None:
        self.sql: list[tuple[str, tuple[Any, ...] | None]] = []
        self.candidate_rows = list(candidate_rows or [])
        self.existing_max = existing_max
        self.inserted_ids = list(inserted_ids or [])
        self.seed_ids = list(seed_ids or [])
        self.deleted_ids = list(deleted_ids or [])
        self.visible = visible
        self.unread = unread
        self.commits = 0
        self._next_insert = 1000

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        self.commits += 1

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False

    def answer(
        self, sql: str, params: tuple[Any, ...] | None
    ) -> list[tuple[Any, ...]]:
        if sql == seed.MAX_SEED_SQL:
            return [(self.existing_max,)]
        if sql == seed.CANDIDATE_SQL:
            return list(self.candidate_rows)
        if sql == seed.INSERT_SQL:
            if self.inserted_ids:
                event_id = self.inserted_ids.pop(0)
            else:
                self._next_insert += 1
                event_id = self._next_insert
            return [(event_id,)]
        if sql == seed.CLEAR_SQL:
            return [(event_id,) for event_id in self.deleted_ids]
        if sql == seed.SEED_IDS_SQL:
            return [(event_id,) for event_id in self.seed_ids]
        if sql == seed.VISIBLE_COUNT_SQL:
            return [(self.visible,)]
        if sql == seed.UNREAD_COUNT_SQL:
            return [(self.unread,)]
        raise AssertionError(f"unexpected SQL: {sql} / params={params}")


def run_main(
    conn: FakeConnection,
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    now: datetime = NOW,
) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = seed.main(
        argv,
        env={} if env is None else env,
        connect=lambda _dsn: conn,
        out=out,
        err=err,
        now=now,
    )
    return code, out.getvalue(), err.getvalue()


def write_statements(conn: FakeConnection) -> list[tuple[str, tuple[Any, ...] | None]]:
    writes = (seed.INSERT_SQL, seed.CLEAR_SQL)
    return [(sql, params) for sql, params in conn.sql if sql in writes]


def test_default_count_inserts_three_events_spread_over_three_days() -> None:
    conn = FakeConnection(candidate_rows=ROWS, existing_max=None)
    code, out, err = run_main(
        conn, ["--dsn", DSN, "--yes"], env={}, now=NOW
    )
    assert code == 0
    assert err == ""
    inserts = [(sql, params) for sql, params in conn.sql if sql == seed.INSERT_SQL]
    assert len(inserts) == 3
    assert conn.commits == 1
    assert [params[3] for _sql, params in inserts] == [
        900_000_001,
        900_000_002,
        900_000_003,
    ]
    assert [params[0] for _sql, params in inserts] == ["new_issues"] * 3
    assert [params[5] for _sql, params in inserts] == [
        NOW,
        NOW - timedelta(days=1.5),
        NOW - timedelta(days=3),
    ]
    assert "inserted 3 seed event(s):" in out
    assert "newest_cv_issue_id=900000001" in out
    assert "volume='Batman'" in out
    assert f"target: {seed.target_host(DSN)}" in out
    assert seed.BELL_URL in out


def test_yes_gate_refuses_seed_and_clear_without_writing() -> None:
    conn = FakeConnection(
        candidate_rows=ROWS[:1], existing_max=None, seed_ids=[7, 8]
    )
    code, out, err = run_main(conn, ["--dsn", DSN, "--count", "1"], env={})
    assert code != 0
    assert "refusing to write without --yes" in err
    assert "would insert 1 seed event(s):" in out
    assert "volume='Batman'" in out
    assert f"target: {seed.target_host(DSN)}" in out
    assert write_statements(conn) == []
    assert conn.commits == 0
    assert not any(
        "insert into notification_event" in sql.lower() for sql, _ in conn.sql
    )

    conn = FakeConnection(seed_ids=[7, 8])
    code, out, err = run_main(conn, ["--clear", "--dsn", DSN], env={})
    assert code != 0
    assert "refusing to write without --yes" in err
    assert "would delete 2 seed event(s): ids 7, 8" in out
    assert write_statements(conn) == []
    assert conn.commits == 0
    assert not any(
        "delete from notification_event" in sql.lower() for sql, _ in conn.sql
    )


def test_clear_deletes_only_the_synthetic_id_range() -> None:
    conn = FakeConnection(deleted_ids=[11, 12])
    code, out, err = run_main(
        conn, ["--clear", "--yes", "--dsn", DSN], env={}
    )
    assert code == 0
    assert err == ""
    clears = [(sql, params) for sql, params in conn.sql if sql == seed.CLEAR_SQL]
    assert len(clears) == 1
    sql, params = clears[0]
    assert "newest_cv_issue_id >= %s" in sql
    assert params == (900_000_000,)
    assert len(write_statements(conn)) == 1
    assert conn.commits == 1
    assert "deleted 2 seed event(s): ids 11, 12" in out


def test_payload_keys_match_record_new_issue_event_shape() -> None:
    conn = FakeConnection(
        candidate_rows=[(91098, "Batman", 501, 5_000_001, "105")],
        existing_max=None,
        inserted_ids=[77],
    )
    rows = seed.seed_events(conn, count=1, now=NOW)
    assert len(rows) == 1
    payload = rows[0]["payload"]
    assert set(payload) == {
        "cv_volume_id",
        "volume_name",
        "canonical_series_id",
        "new_issues",
    }
    assert payload == {
        "cv_volume_id": 91098,
        "volume_name": "Batman",
        "canonical_series_id": 501,
        "new_issues": [{"cv_issue_id": 5_000_001, "issue_number": "105"}],
    }
    assert set(payload["new_issues"][0]) == {"cv_issue_id", "issue_number"}
    _sql, params = [
        pair for pair in conn.sql if pair[0] == seed.INSERT_SQL
    ][0]
    assert json.loads(params[4]) == payload
    assert params[1] == 91098
    assert params[2] == 501
    assert params[3] == 900_000_001


def test_malformed_candidate_rows_are_skipped() -> None:
    candidates: list[Any] = [
        None,
        "junk",
        (1, "Short row", 2, 3),
        (1, "   ", 2, 3, "1"),
        (True, "Bool volume", 2, 3, "1"),
        (4, "Missing series", None, 3, "1"),
        (4, "Bad issue", 3, 3, "   "),
        (4, "Bad issue id", 3, -1, "1"),
        ROWS[0],
        ROWS[1],
        ROWS[2],
    ]
    conn = FakeConnection(candidate_rows=candidates, existing_max=None)
    rows = seed.seed_events(conn, count=2, now=NOW)
    assert [row["payload"]["volume_name"] for row in rows] == [
        "Batman",
        "Nightwing",
    ]
    assert [row["newest_cv_issue_id"] for row in rows] == [
        900_000_001,
        900_000_002,
    ]
    inserts = [pair for pair in conn.sql if pair[0] == seed.INSERT_SQL]
    assert len(inserts) == 2


def test_host_only_output_never_leaks_the_dsn_password() -> None:
    conn = FakeConnection(
        candidate_rows=ROWS[:1], seed_ids=[5], visible=2, unread=1
    )
    code, out, err = run_main(
        conn, ["--list"], env={"DATABASE_URL": SECRET_DSN}
    )
    assert code == 0
    assert f"target: {seed.target_host(SECRET_DSN)}" in out
    assert seed.BELL_URL in out
    assert "really-secret-password" not in out
    assert "really-secret-password" not in err
    assert SECRET_DSN not in out
    assert SECRET_DSN not in err
    assert "owner" not in out
    assert "sslmode" not in out


def test_list_reports_visible_unread_counts_and_seed_ids() -> None:
    conn = FakeConnection(visible=5, unread=3, seed_ids=[41, 42])
    code, out, err = run_main(conn, ["--list", "--dsn", DSN], env={})
    assert code == 0
    assert err == ""
    assert "visible: 5" in out
    assert "unread: 3" in out
    assert "seed ids: 41, 42" in out
    assert write_statements(conn) == []
    assert conn.commits == 0


def test_seed_events_returns_created_rows_and_avoids_used_ids() -> None:
    conn = FakeConnection(
        candidate_rows=ROWS[:2],
        existing_max=900_000_005,
        inserted_ids=[101, 102],
    )
    rows = seed.seed_events(conn, count=2, days=1, now=NOW)
    assert [row["id"] for row in rows] == [101, 102]
    assert [row["newest_cv_issue_id"] for row in rows] == [
        900_000_006,
        900_000_007,
    ]
    assert [row["payload"]["volume_name"] for row in rows] == [
        "Batman",
        "Nightwing",
    ]
    assert [row["created_at"] for row in rows] == [
        NOW,
        NOW - timedelta(days=1),
    ]
    assert all(row["kind"] == "new_issues" for row in rows)
    assert conn.commits == 1
