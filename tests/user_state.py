"""Put back the rows a test wrote, and leave every other row alone (D42).

Since D102 this is a convenience, not the safety net. The suite runs against a copy of
the database (`tests/harness.py`), so a row that escapes the restore cannot reach the
owner's library any more; what the restore still buys is independence *inside* one
session, where the next test in the file should find the rows the last one started
with. Keep naming the rows you write — a test that writes silently still muddies the
copy, and D97's incident is the reason not to rely on care alone.

The suite used to snapshot a user table and, at teardown, `delete from` it and
re-insert the snapshot. That is a whole-table claim made by a test that only ever
wrote a handful of rows, and it silently undid anything the owner did while the file
was open: on 2026-11-25 a read-via the owner set was reverted that way, and the
database showed zero overrides afterwards with no test having failed.

So the shape is "touched rows": the fixture keeps a snapshot for reference, the tests
name every row they write, and teardown puts back exactly those rows —

- a touched key that existed before is rewritten from the snapshot;
- a touched key the tests inserted is deleted;
- every other key is not addressed at all, so a concurrent owner write survives.

The equality check at the end is over the touched keys, not over the table, and it
says nothing about a row no test touched. `cv.request_log` is still the caller's to
assert.

    snapshots = {table: load(conn, table) for table in TABLES}
    touched = Touched(TABLES)
    touched.add("user_issue_read", 1234)
    ...
    restore(conn, snapshots, touched)
    assert problems(conn, snapshots, touched) == []
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field

import psycopg


def primary_key(conn: psycopg.Connection, table: str) -> tuple[str, ...]:
    """The table's primary key, read from the catalog rather than typed here."""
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


@dataclass
class Snapshot:
    """One table as it was, indexed by primary key."""

    table: str
    columns: tuple[str, ...]
    key: tuple[str, ...]
    rows: dict[tuple, tuple] = field(default_factory=dict)

    def value(self, row: tuple, column: str) -> object:
        return row[self.columns.index(column)]

    def restore(self, conn: psycopg.Connection, keys: Iterable[tuple]) -> None:
        """Rewrite these keys: from the snapshot when it had them, absent otherwise."""
        placeholders = ", ".join(["%s"] * len(self.columns))
        insert = (
            f"insert into {self.table} ({', '.join(self.columns)})"
            f" values ({placeholders})"
        )
        where = " and ".join(f"{column} = %s" for column in self.key)
        delete = f"delete from {self.table} where {where}"
        with conn.cursor() as cur:
            for key in keys:
                cur.execute(delete, tuple(key))
                row = self.rows.get(tuple(key))
                if row is not None:
                    cur.execute(insert, row)

    def current(self, conn: psycopg.Connection, keys: Iterable[tuple]) -> dict[tuple, tuple]:
        """The rows now, for the keys a caller cares about — never the whole table."""
        wanted = {tuple(key) for key in keys}
        if not wanted:
            return {}
        columns = ", ".join(self.columns)
        where = " and ".join(f"{column} = %s" for column in self.key)
        found: dict[tuple, tuple] = {}
        with conn.cursor() as cur:
            for key in wanted:
                cur.execute(
                    f"select {columns} from {self.table} where {where}", tuple(key)
                )
                row = cur.fetchone()
                if row is not None:
                    found[key] = row
        return found


def load(conn: psycopg.Connection, table: str) -> Snapshot:
    """Read one table into a `Snapshot`, keyed by its primary key."""
    key = primary_key(conn, table)
    with conn.cursor() as cur:
        cur.execute(f"select * from {table}")
        columns = tuple(description.name for description in cur.description)
        snapshot = Snapshot(table=table, columns=columns, key=key)
        for row in cur.fetchall():
            snapshot.rows[tuple(row[columns.index(column)] for column in key)] = row
    return snapshot


def rows_for(conn: psycopg.Connection, table: str, keys: Iterable[tuple]) -> dict[tuple, tuple]:
    """The rows at `keys` right now: a pin on those rows, not on the whole table."""
    key = primary_key(conn, table)
    with conn.cursor() as cur:
        cur.execute(f"select * from {table} where false")
        columns = tuple(description.name for description in cur.description)
    return Snapshot(table=table, columns=columns, key=key).current(conn, keys)


class Touched:
    """The rows the tests wrote, by table and primary key.

    A test adds a key the moment it writes the row — insert or update, the restore
    is the same — and nothing else is ever addressed at teardown.
    """

    def __init__(self, tables: Sequence[str]) -> None:
        self.tables = tuple(tables)
        self.keys: dict[str, set[tuple]] = {table: set() for table in self.tables}
        self.arities: dict[str, int] = {}

    def add(self, table: str, *key: object) -> None:
        if table not in self.keys:
            raise KeyError(f"{table} is not in this fixture's tables")
        arity = self.arities.get(table)
        if arity is not None and len(key) != arity:
            raise ValueError(
                f"{table}'s primary key is {arity} column(s), {len(key)} given: {key}"
            )
        self.keys[table].add(tuple(key))

    def add_all(self, table: str, keys: Iterable[tuple]) -> None:
        for key in keys:
            self.add(table, *key)

    def count(self, table: str | None = None) -> int:
        if table is not None:
            return len(self.keys[table])
        return sum(len(keys) for keys in self.keys.values())


@contextmanager
def restoring(conn: psycopg.Connection, tables: Sequence[str]) -> Iterator[Touched]:
    """Snapshot `tables`, hand the registry to the test, put back only what it named.

    A fixture that only needs the mechanism is two lines:

        with restoring(db, MARK_TABLES) as touched:
            yield touched

    The restore runs even when the test raised, and the equality check over the
    touched keys runs only on a clean exit, so a failure reports its own reason.
    """
    snapshots = {table: load(conn, table) for table in tables}
    touched = Touched(tables)
    touched.arities = {table: len(snapshot.key) for table, snapshot in snapshots.items()}
    try:
        yield touched
    finally:
        restore(conn, snapshots, touched)
    found = problems(conn, snapshots, touched)
    assert not found, "; ".join(found)


def restore(
    conn: psycopg.Connection,
    snapshots: dict[str, Snapshot],
    touched: Touched,
) -> None:
    """Put back every row the tests named, and no other row."""
    for table, keys in touched.keys.items():
        if keys:
            snapshots[table].restore(conn, keys)
    conn.commit()


def problems(
    conn: psycopg.Connection,
    snapshots: dict[str, Snapshot],
    touched: Touched,
) -> list[str]:
    """What is still wrong among the touched rows. Empty means restored."""
    found: list[str] = []
    for table, keys in touched.keys.items():
        if not keys:
            continue
        snapshot = snapshots[table]
        current = snapshot.current(conn, keys)
        for key in sorted(keys, key=repr):
            was = snapshot.rows.get(key)
            now = current.get(key)
            if was is None and now is not None:
                found.append(f"{table} {key}: the row this test inserted is still there")
            elif was is not None and now is None:
                found.append(f"{table} {key}: the row this test wrote is gone")
            elif was != now:
                found.append(f"{table} {key}: not restored")
    return found
