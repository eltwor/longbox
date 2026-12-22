"""Shared synthetic GCD pairing fixture for the T23 dependents.

One high-ID test-only publisher, series and three issues carry a unique synthetic
identity (1936, #3-#5) with no normalized publisher or series-word collision in
the full GCD dump, so the fixture stays unique on slim and full copies. The rows
are synthetic, the ids are far above any real GCD row, and every seed fails
closed before it writes if any proposed row or reference already exists.

The committed wrappers also use ``DerivedRestore``: before a successful pair
runs they snapshot every derived table that pair can rewrite (including every
pre-existing ``character_stats`` timestamp), and afterwards they restore only
the rows whose values moved, removing only rows the test created.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import psycopg

#: The synthetic GCD publisher/series/issues block. Driver read-only probes
#: verified these ids are absent both as rows and references in ``longbox_test``.
GCD_PAIRING_PUBLISHER = 993_910_001
GCD_PAIRING_SERIES = 993_910_002
GCD_PAIRING_ISSUES = (993_910_011, 993_910_012, 993_910_013)
GCD_PAIRING_NAME = "Longbox Synthetic Pairing Magazine"
GCD_PAIRING_PUBLISHER_NAME = "Longbox Synthetic Pairing Publisher"
GCD_PAIRING_YEAR = 1936
GCD_PAIRING_ISSUE_ROWS = (
    (GCD_PAIRING_ISSUES[0], "3", "1936-07-00"),
    (GCD_PAIRING_ISSUES[1], "4", "1936-08-00"),
    (GCD_PAIRING_ISSUES[2], "5", "1936-09-00"),
)
_ISSUE_IDS = list(GCD_PAIRING_ISSUES)


def _absence_queries() -> tuple[tuple[str, str, tuple[Any, ...]], ...]:
    return (
        (
            "gcd.gcd_publisher row",
            "select count(*) from gcd.gcd_publisher where id = %s",
            (GCD_PAIRING_PUBLISHER,),
        ),
        (
            "gcd.gcd_series row or publisher reference",
            "select count(*) from gcd.gcd_series"
            " where id = %s or publisher_id = %s",
            (GCD_PAIRING_SERIES, GCD_PAIRING_PUBLISHER),
        ),
        (
            "gcd.gcd_issue row or series reference",
            "select count(*) from gcd.gcd_issue"
            " where id = any(%s) or series_id = %s or variant_of_id = any(%s)",
            (_ISSUE_IDS, GCD_PAIRING_SERIES, _ISSUE_IDS),
        ),
        (
            "gcd.gcd_reprint reference",
            "select count(*) from gcd.gcd_reprint"
            " where origin_issue_id = any(%s) or target_issue_id = any(%s)",
            (_ISSUE_IDS, _ISSUE_IDS),
        ),
        (
            "issue_crosswalk reference",
            "select count(*) from issue_crosswalk where gcd_issue_id = any(%s)",
            (_ISSUE_IDS,),
        ),
        (
            "volume_crosswalk reference",
            "select count(*) from volume_crosswalk where gcd_series_id = %s",
            (GCD_PAIRING_SERIES,),
        ),
        (
            "canonical_series reference",
            "select count(*) from canonical_series where gcd_series_id = %s",
            (GCD_PAIRING_SERIES,),
        ),
        (
            "canonical_issue reference",
            "select count(*) from canonical_issue where gcd_issue_id = any(%s)",
            (_ISSUE_IDS,),
        ),
        (
            "canonical_edition reference",
            "select count(*) from canonical_edition where gcd_issue_id = any(%s)",
            (_ISSUE_IDS,),
        ),
        (
            "character_issue reference",
            "select count(*) from character_issue where gcd_issue_id = any(%s)",
            (_ISSUE_IDS,),
        ),
        (
            "creator_issue reference",
            "select count(*) from creator_issue where gcd_issue_id = any(%s)",
            (_ISSUE_IDS,),
        ),
    )


def assert_gcd_pairing_fixture_absent(conn: psycopg.Connection) -> None:
    """Fail closed unless every proposed synthetic row and reference is absent."""
    with conn.cursor() as cur:
        for label, sql, params in _absence_queries():
            cur.execute(sql, params)
            if cur.fetchone()[0]:
                raise AssertionError(
                    f"GCD pairing fixture collision: {label} already exists"
                )


def seed_gcd_pairing_fixture(
    conn: psycopg.Connection, *, commit: bool = False
) -> None:
    """Seed the shared high-ID synthetic publisher, series and three issues.

    The caller owns the surrounding transaction unless ``commit=True``. Seeding
    inside a rollback transaction is the rule for the rollback-only tests.
    """
    assert_gcd_pairing_fixture_absent(conn)
    with conn.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_publisher (id, name) values (%s, %s)",
            (GCD_PAIRING_PUBLISHER, GCD_PAIRING_PUBLISHER_NAME),
        )
        cur.execute(
            "insert into gcd.gcd_series"
            " (id, name, publisher_id, year_began, is_current)"
            " values (%s, %s, %s, %s, 0)",
            (
                GCD_PAIRING_SERIES,
                GCD_PAIRING_NAME,
                GCD_PAIRING_PUBLISHER,
                GCD_PAIRING_YEAR,
            ),
        )
        cur.executemany(
            "insert into gcd.gcd_issue (id, series_id, number, key_date)"
            " values (%s, %s, %s, %s)",
            [
                (issue_id, GCD_PAIRING_SERIES, number, key_date)
                for issue_id, number, key_date in GCD_PAIRING_ISSUE_ROWS
            ],
        )
    if commit:
        conn.commit()


def delete_gcd_pairing_fixture(conn: psycopg.Connection) -> None:
    """Delete the shared synthetic GCD block and any rows still keyed to it.

    Only the synthetic ids are addressed; pre-existing derived rows are left to
    the caller's wrapper cleanup and ``DerivedRestore``. Caller transactions
    that wrap a rollback test simply discard the seed instead.
    """
    with conn.cursor() as cur:
        cur.execute(
            "delete from gcd.gcd_reprint"
            " where origin_issue_id = any(%s) or target_issue_id = any(%s)",
            (_ISSUE_IDS, _ISSUE_IDS),
        )
        cur.execute(
            "delete from character_issue where gcd_issue_id = any(%s)", (_ISSUE_IDS,)
        )
        cur.execute(
            "delete from creator_issue where gcd_issue_id = any(%s)", (_ISSUE_IDS,)
        )
        cur.execute(
            "delete from canonical_edition where gcd_issue_id = any(%s)",
            (_ISSUE_IDS,),
        )
        cur.execute(
            "delete from issue_crosswalk where gcd_issue_id = any(%s)", (_ISSUE_IDS,)
        )
        cur.execute(
            "delete from canonical_issue"
            " where gcd_issue_id = any(%s)"
            " or canonical_series_id in ("
            "   select id from canonical_series where gcd_series_id = %s)",
            (_ISSUE_IDS, GCD_PAIRING_SERIES),
        )
        cur.execute(
            "delete from volume_crosswalk where gcd_series_id = %s",
            (GCD_PAIRING_SERIES,),
        )
        cur.execute(
            "delete from canonical_series where gcd_series_id = %s",
            (GCD_PAIRING_SERIES,),
        )
        cur.execute(
            "delete from gcd.gcd_issue where id = any(%s) or series_id = %s",
            (_ISSUE_IDS, GCD_PAIRING_SERIES),
        )
        cur.execute(
            "delete from gcd.gcd_series where id = %s", (GCD_PAIRING_SERIES,)
        )
        cur.execute(
            "delete from gcd.gcd_publisher where id = %s", (GCD_PAIRING_PUBLISHER,)
        )


#: Tables whose pre-existing rows the successful pair/derived syncs can rewrite
#: (or add to). Every committed wrapper snapshots these and restores only the
#: rows whose tuples changed, plus removes added rows and restores missing ones.
RESTORED_TABLES = (
    "canonical_series",
    "canonical_issue",
    "issue_crosswalk",
    "volume_crosswalk",
    "volume_pairing",
    "canonical_edition",
    "edition_issue",
    "canonical_creator",
    "creator_crosswalk",
    "creator_issue",
    "character_crosswalk",
    "canonical_character",
    "character_issue",
    "character_stats",
    "user_issue_read",
    "user_edition_owned",
    "user_edition",
    "user_edition_issue",
    "user_reading_list_issue",
    "cv.issue_status",
    "notification_event",
)

#: Child-before-parent delete order and parent-before-child insert/update order
#: for the foreign keys in RESTORED_TABLES. Only rows named by the diff are
#: addressed, never the whole table.
_DELETE_ORDER = (
    "character_stats",
    "character_issue",
    "character_crosswalk",
    "creator_issue",
    "creator_crosswalk",
    "edition_issue",
    "user_issue_read",
    "user_edition_issue",
    "user_reading_list_issue",
    "user_edition_owned",
    "user_edition",
    "notification_event",
    "cv.issue_status",
    "volume_pairing",
    "volume_crosswalk",
    "issue_crosswalk",
    "canonical_edition",
    "canonical_issue",
    "canonical_series",
    "canonical_character",
    "canonical_creator",
)
_INSERT_ORDER = (
    "canonical_series",
    "canonical_issue",
    "issue_crosswalk",
    "volume_crosswalk",
    "volume_pairing",
    "canonical_edition",
    "edition_issue",
    "canonical_creator",
    "creator_crosswalk",
    "creator_issue",
    "character_crosswalk",
    "canonical_character",
    "character_issue",
    "character_stats",
    "user_issue_read",
    "user_edition_owned",
    "user_edition",
    "user_edition_issue",
    "user_reading_list_issue",
    "cv.issue_status",
    "notification_event",
)
_UPDATE_ORDER = _INSERT_ORDER


@dataclass
class _TableSnapshot:
    table: str
    columns: tuple[str, ...]
    key: tuple[str, ...]
    key_indexes: tuple[int, ...]
    rows: dict[tuple[Any, ...], tuple[Any, ...]]

    def key_of(self, row: tuple[Any, ...]) -> tuple[Any, ...]:
        return tuple(row[index] for index in self.key_indexes)


def _qualified(table: str) -> str:
    return ".".join(f'"{part}"' for part in table.split("."))


def _primary_key(conn: psycopg.Connection, table: str) -> tuple[str, ...]:
    with conn.cursor() as cur:
        cur.execute(
            "select a.attname"
            " from pg_index i"
            " join pg_attribute a"
            "   on a.attrelid = i.indrelid and a.attnum = any(i.indkey)"
            " where i.indrelid = to_regclass(%s) and i.indisprimary"
            " order by array_position(i.indkey, a.attnum::smallint)",
            (table,),
        )
        key = tuple(row[0] for row in cur.fetchall())
    assert key, f"{table} has no primary key, so no row can be named"
    return key


def _load(conn: psycopg.Connection, table: str) -> _TableSnapshot:
    key = _primary_key(conn, table)
    with conn.cursor() as cur:
        cur.execute(f"select * from {_qualified(table)}")
        columns = tuple(description.name for description in cur.description)
        key_indexes = tuple(columns.index(column) for column in key)
        snapshot = _TableSnapshot(table, columns, key, key_indexes, {})
        for row in cur.fetchall():
            snapshot.rows[snapshot.key_of(row)] = row
    return snapshot


class DerivedRestore:
    """Snapshot pre-existing derived rows and restore only what moved."""

    def __init__(self, conn: psycopg.Connection) -> None:
        conn.rollback()
        self.snapshots = {table: _load(conn, table) for table in RESTORED_TABLES}
        conn.rollback()

    def restore(self, conn: psycopg.Connection) -> None:
        """Restore every row that differs from the snapshot, then verify exact."""
        conn.rollback()
        diffs: dict[str, tuple[list[tuple], list[tuple], list[tuple]]] = {}
        with conn.cursor() as cur:
            for table, snapshot in self.snapshots.items():
                cur.execute(f"select * from {_qualified(table)}")
                columns = tuple(description.name for description in cur.description)
                if columns != snapshot.columns:
                    raise AssertionError(f"{table} columns moved during the run")
                current = {
                    snapshot.key_of(row): row for row in cur.fetchall()
                }
                extra = sorted(set(current) - set(snapshot.rows), key=repr)
                missing = sorted(set(snapshot.rows) - set(current), key=repr)
                changed = sorted(
                    (
                        key
                        for key in set(snapshot.rows) & set(current)
                        if snapshot.rows[key] != current[key]
                    ),
                    key=repr,
                )
                diffs[table] = (extra, missing, changed)

            for table in _DELETE_ORDER:
                extra, _, _ = diffs[table]
                if not extra:
                    continue
                snapshot = self.snapshots[table]
                where = " and ".join(
                    f'"{column}" = %s' for column in snapshot.key
                )
                cur.executemany(
                    f"delete from {_qualified(table)} where {where}", extra
                )

            for table in _INSERT_ORDER:
                _, missing, _ = diffs[table]
                if not missing:
                    continue
                snapshot = self.snapshots[table]
                columns = ", ".join(f'"{column}"' for column in snapshot.columns)
                placeholders = ", ".join(["%s"] * len(snapshot.columns))
                cur.executemany(
                    f"insert into {_qualified(table)} ({columns})"
                    f" values ({placeholders})",
                    [snapshot.rows[key] for key in missing],
                )

            for table in _UPDATE_ORDER:
                _, _, changed = diffs[table]
                if not changed:
                    continue
                snapshot = self.snapshots[table]
                non_key = [
                    index
                    for index, column in enumerate(snapshot.columns)
                    if column not in snapshot.key
                ]
                key_indexes = [
                    snapshot.columns.index(column) for column in snapshot.key
                ]
                assignments = ", ".join(
                    f'"{snapshot.columns[index]}" = %s' for index in non_key
                )
                where = " and ".join(
                    f'"{column}" = %s' for column in snapshot.key
                )
                parameters = [
                    tuple(snapshot.rows[key][index] for index in non_key)
                    + tuple(snapshot.rows[key][index] for index in key_indexes)
                    for key in changed
                ]
                cur.executemany(
                    f"update {_qualified(table)} set {assignments}"
                    f" where {where}",
                    parameters,
                )

            for table, snapshot in self.snapshots.items():
                cur.execute(f"select * from {_qualified(table)}")
                current = {
                    snapshot.key_of(row): row for row in cur.fetchall()
                }
                if current != snapshot.rows:
                    moved = (
                        set(current) ^ set(snapshot.rows)
                    ) | {
                        key
                        for key in set(snapshot.rows) & set(current)
                        if snapshot.rows[key] != current[key]
                    }
                    raise AssertionError(
                        f"{table} did not restore exactly: {len(moved)} rows differ"
                    )
        conn.commit()
