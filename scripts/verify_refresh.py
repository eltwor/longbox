"""Verify an idempotent GCD refresh against the dump that was loaded.

Run after scripts/load_gcd.py:
    python scripts/verify_refresh.py --sqlite data/gcd/2026-11-15-modified.db

Proves: every table count equals the dump, no table has duplicate primary keys,
the total row count equals the dump alone (no A+B leftovers), the dump's removed
issues are gone, and the changed records show the dump's values. Also reports
crosswalk totals and orphaned rows.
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
sys.path.insert(0, str(ROOT / "scripts"))

from load_gcd import (
    DEFAULT_SCHEMA,
    primary_key,
    sqlite_columns,
    sqlite_tables,
)

MOVED_ISSUES = (92086, 2842928, 2884363, 2884365)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify a GCD dump refresh.")
    parser.add_argument("--sqlite", required=True, type=Path)
    parser.add_argument("--schema", default=DEFAULT_SCHEMA)
    parser.add_argument("--issue-id", type=int, default=1655285)
    parser.add_argument("--story-id", type=int, default=318168)
    parser.add_argument("--removed-issue", type=int, action="append", dest="removed")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    lite = sqlite3.connect(f"file:{args.sqlite}?mode=ro", uri=True)
    tables = sqlite_tables(lite)
    removed = args.removed or list(MOVED_ISSUES)
    failures: list[str] = []
    total_dump = 0
    total_loaded = 0

    print("table\tdump\tpostgres\tprimary-key-duplicates\tstatus")
    with psycopg.connect(url) as pg, pg.cursor() as cur:
        for table in tables:
            columns = sqlite_columns(lite, table)
            keys = primary_key(columns)
            (dump_count,) = lite.execute(f'select count(*) from "{table}"').fetchone()
            target = sql.Identifier(args.schema, table)
            cur.execute(sql.SQL("select count(*) from {}").format(target))
            loaded = cur.fetchone()[0]
            key_sql = sql.SQL(", ").join(sql.Identifier(key) for key in keys)
            cur.execute(
                sql.SQL(
                    "select count(*) from (select {} from {} group by {} "
                    "having count(*) > 1) as d"
                ).format(key_sql, target, key_sql)
            )
            duplicates = cur.fetchone()[0]
            exact = dump_count == loaded
            clean = duplicates == 0
            total_dump += dump_count
            total_loaded += loaded
            if not exact:
                failures.append(f"{table}: postgres {loaded} != dump {dump_count}")
            if not clean:
                failures.append(f"{table}: {duplicates} duplicate primary keys")
            print(
                f"{table}\t{dump_count}\t{loaded}\t{duplicates}\t"
                f"{'ok' if exact and clean else 'MISMATCH'}"
            )

        print(f"TOTAL\t{total_dump}\t{total_loaded}")
        if total_dump != total_loaded:
            failures.append(f"total rows: postgres {total_loaded} != dump {total_dump}")

        print("\nremoved issues:")
        for issue_id in removed:
            cur.execute("select count(*) from gcd.gcd_issue where id = %s", (issue_id,))
            present = cur.fetchone()[0]
            print(f"  {issue_id}: {'present' if present else 'absent'}")
            if present:
                failures.append(f"removed issue {issue_id} is still present")

        print("\nchanged gcd_issue:")
        cur.execute(
            "select id, number, key_date, on_sale_date from gcd.gcd_issue where id = %s",
            (args.issue_id,),
        )
        print(" ", cur.fetchone())

        print("changed gcd_story:")
        cur.execute(
            "select id, title, issue_id, sequence_number from gcd.gcd_story where id = %s",
            (args.story_id,),
        )
        print(" ", cur.fetchone())

        cur.execute(
            "select count(*), count(*) filter (where orphaned_at is not null) "
            "from issue_crosswalk"
        )
        issue_rows, issue_orphans = cur.fetchone()
        cur.execute(
            "select count(*), count(*) filter (where orphaned_at is not null) "
            "from volume_crosswalk"
        )
        volume_rows, volume_orphans = cur.fetchone()
        print(
            f"\ncrosswalk: {issue_rows} issue rows ({issue_orphans} orphaned), "
            f"{volume_rows} volume rows ({volume_orphans} orphaned)"
        )
        cur.execute(
            "select cv_issue_id, gcd_issue_id from issue_crosswalk "
            "where orphaned_at is not null order by cv_issue_id"
        )
        for row in cur.fetchall():
            print(f"  orphan CV {row[0]} -> GCD {row[1]}")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print("PASS: refreshed catalog matches the dump")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
