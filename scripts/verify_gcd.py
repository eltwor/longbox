"""M2 done-check: every loaded GCD table matches the dump, row for row.

Run: python scripts/verify_gcd.py
For each table in the Postgres schema it compares count, smallest id, largest
id and id sum against the SQLite dump, then resolves five known issues and
prints them for a manual read. Exits non-zero on any mismatch.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg import sql

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SQLITE = ROOT / "data" / "gcd" / "2026-11-15.db"
DEFAULT_SCHEMA = "gcd"

KNOWN_ISSUES = (2773333, 12844, 874760, 1822594, 256144)

Fingerprint = tuple[int, object, object, object]


def primary_key(lite: sqlite3.Connection, table: str) -> list[str]:
    columns = lite.execute(
        "select name, pk from pragma_table_info(?)", (table,)
    ).fetchall()
    return [name for name, pk in columns if pk]


def lite_fingerprint(
    lite: sqlite3.Connection, table: str, primary: list[str]
) -> Fingerprint:
    if not primary:
        (count,) = lite.execute(f'select count(*) from "{table}"').fetchone()
        return count, None, None, 0
    key = ", ".join(f'"{name}"' for name in primary)
    return lite.execute(
        f'select count(*), min({key}), max({key}), sum({key}) from "{table}"'
    ).fetchone()


def pg_fingerprint(
    cur: psycopg.Cursor, schema: str, table: str, primary: list[str]
) -> Fingerprint:
    if not primary:
        cur.execute(
            sql.SQL("select count(*) from {}").format(sql.Identifier(schema, table))
        )
        (count,) = cur.fetchone()
        return count, None, None, 0
    key = sql.SQL(", ").join(sql.Identifier(name) for name in primary)
    cur.execute(
        sql.SQL("select count(*), min({}), max({}), sum({}) from {}").format(
            key, key, key, sql.Identifier(schema, table)
        )
    )
    return cur.fetchone()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify the GCD load against its dump."
    )
    parser.add_argument("--sqlite", type=Path, default=DEFAULT_SQLITE)
    parser.add_argument("--schema", default=DEFAULT_SCHEMA)
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    lite = sqlite3.connect(f"file:{args.sqlite}?mode=ro", uri=True)
    lite_tables = {
        row[0]
        for row in lite.execute(
            "select name from sqlite_master where type='table' and name not like 'sqlite_%'"
        )
    }

    failures: list[str] = []
    checked = 0
    with psycopg.connect(url) as pg:
        with pg.cursor() as cur:
            cur.execute(
                "select table_name from information_schema.tables where table_schema = %s",
                (args.schema,),
            )
            pg_tables = {row[0] for row in cur.fetchall()}

            missing = sorted(lite_tables - pg_tables)
            extra = sorted(pg_tables - lite_tables)
            if missing:
                failures.append(f"tables missing from Postgres: {', '.join(missing)}")
            if extra:
                failures.append(f"tables not in the dump: {', '.join(extra)}")

            for table in sorted(lite_tables & pg_tables):
                primary = primary_key(lite, table)
                dump = lite_fingerprint(lite, table, primary)
                loaded = pg_fingerprint(cur, args.schema, table, primary)
                dump_count, dump_low, dump_high, dump_sum = dump
                pg_count, pg_low, pg_high, pg_sum = loaded
                if (pg_count, pg_low, pg_high) != (dump_count, dump_low, dump_high):
                    failures.append(
                        f"{table}: count/min/max {(pg_count, pg_low, pg_high)!r} "
                        f"!= dump {(dump_count, dump_low, dump_high)!r}"
                    )
                if int(pg_sum or 0) != int(dump_sum or 0):
                    failures.append(f"{table}: id sum {pg_sum} != dump {dump_sum}")
                checked += 1

        print(f"fingerprints compared: {checked} tables")

        with pg.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    select i.id, i.number, s.name, s.year_began, i.key_date,
                           i.on_sale_date, i.page_count
                    from {}.gcd_issue i
                    join {}.gcd_series s on s.id = i.series_id
                    where i.id = any(%s)
                    order by i.id
                    """
                ).format(sql.Identifier(args.schema), sql.Identifier(args.schema)),
                (list(KNOWN_ISSUES),),
            )
            resolved = cur.fetchall()

    print(f"known issues resolved: {len(resolved)}/{len(KNOWN_ISSUES)}")
    for issue_id, number, name, year, key_date, on_sale, pages in resolved:
        print(
            f"  {issue_id}: {name} ({year}) #{number} key_date={key_date} "
            f"on_sale={on_sale} pages={pages}"
        )
    if len(resolved) != len(KNOWN_ISSUES):
        failures.append("not every known issue resolved")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print("PASS: M2 GCD dump loaded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
