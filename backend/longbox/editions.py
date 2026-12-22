"""Derive collected editions from GCD reprint links.

An edition is a GCD issue that is the target of at least one reprint of a shelf issue."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]

# The one place the rule is written. Used by the sync query below and printed by
# `python -m longbox.editions --explain`.
IS_COLLECTION_SQL = "coalesce(gs.language_id = 25 and gi.page_count >= 100, false)"

# One row per (owned issue, edition issue) pair. `distinct` is not optional:
# 1,579,167 reprint rows collapse to 1,005,028 pairs.
LINKS_SQL = """
select distinct ci.id as canonical_issue_id, r.target_issue_id as gcd_issue_id
from canonical_issue ci
join gcd.gcd_reprint r on r.origin_issue_id = ci.gcd_issue_id
where ci.gcd_issue_id is not null
"""

DERIVED_SQL = f"""
select l.gcd_issue_id,
       coalesce(gs.name, '') as name,
       gi.number,
       gs.publisher_id,
       gs.language_id,
       gi.page_count,
       case
           when gi.key_date ~ '^[0-9]{{4}}' and substring(gi.key_date, 1, 4) <> '0000'
           then substring(gi.key_date, 1, 4)::int
       end as year,
       gi.isbn,
       {IS_COLLECTION_SQL} as is_collection
from (select distinct gcd_issue_id from _edition_links) l
join gcd.gcd_issue gi on gi.id = l.gcd_issue_id
left join gcd.gcd_series gs on gs.id = gi.series_id
"""


def sync_editions(conn: psycopg.Connection) -> dict[str, int]:
    """Rebuild canonical_edition and edition_issue in one transaction."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("drop table if exists _edition_links")
        cur.execute("drop table if exists _edition_derived")
        cur.execute("drop table if exists _edition_link_rows")

        cur.execute(f"create temporary table _edition_links as {LINKS_SQL}")
        cur.execute(f"create temporary table _edition_derived as {DERIVED_SQL}")

        cur.execute("select count(*) from _edition_derived")
        editions = cur.fetchone()[0]
        cur.execute("select count(*) from _edition_links")
        edition_issues = cur.fetchone()[0]
        cur.execute("select count(distinct canonical_issue_id) from _edition_links")
        owned_issues_with_edition = cur.fetchone()[0]

        # Which editions exist already, so "inserted" means inserted rather than
        # touched. The guard on the update keeps a second identical run from
        # writing anything at all, updated_at included.
        cur.execute("select gcd_issue_id from canonical_edition")
        existing = {row[0] for row in cur.fetchall()}
        cur.execute("select gcd_issue_id from _edition_derived")
        inserted = sum(1 for row in cur.fetchall() if row[0] not in existing)

        cur.execute(
            """
            insert into canonical_edition
                (gcd_issue_id, name, number, publisher_id, language_id,
                 page_count, year, isbn, is_collection)
            select gcd_issue_id, name, number, publisher_id, language_id,
                   page_count, year, isbn, is_collection
            from _edition_derived
            on conflict (gcd_issue_id) do update set
                name = excluded.name,
                number = excluded.number,
                publisher_id = excluded.publisher_id,
                language_id = excluded.language_id,
                page_count = excluded.page_count,
                year = excluded.year,
                isbn = excluded.isbn,
                is_collection = excluded.is_collection,
                updated_at = now()
            where (
                canonical_edition.name,
                canonical_edition.number,
                canonical_edition.publisher_id,
                canonical_edition.language_id,
                canonical_edition.page_count,
                canonical_edition.year,
                canonical_edition.isbn,
                canonical_edition.is_collection
            ) is distinct from (
                excluded.name,
                excluded.number,
                excluded.publisher_id,
                excluded.language_id,
                excluded.page_count,
                excluded.year,
                excluded.isbn,
                excluded.is_collection
            )
            """
        )
        touched = cur.rowcount
        updated = touched - inserted

        # A derived table that keeps rows the dump no longer supports is no
        # longer derived. This is the only delete here, and edition_issue rows
        # follow by cascade.
        cur.execute(
            """
            delete from canonical_edition ce
            where not exists (
                select 1 from _edition_derived d
                where d.gcd_issue_id = ce.gcd_issue_id
            )
            """
        )
        removed = cur.rowcount

        cur.execute(
            """
            create temporary table _edition_link_rows as
            select ce.id as canonical_edition_id, l.canonical_issue_id
            from _edition_links l
            join canonical_edition ce on ce.gcd_issue_id = l.gcd_issue_id
            """
        )

        # Replace the links of every edition touched, without rewriting the
        # rows that are already right: a second run inserts nothing and clears
        # nothing.
        cur.execute(
            """
            delete from edition_issue ei
            where not exists (
                select 1 from _edition_link_rows l
                where l.canonical_edition_id = ei.canonical_edition_id
                  and l.canonical_issue_id = ei.canonical_issue_id
            )
            """
        )
        cleared = cur.rowcount

        cur.execute(
            """
            insert into edition_issue (canonical_edition_id, canonical_issue_id)
            select canonical_edition_id, canonical_issue_id
            from _edition_link_rows
            on conflict do nothing
            """
        )
        linked = cur.rowcount

        return {
            "editions": editions,
            "editions_inserted": inserted,
            "editions_updated": updated,
            "editions_removed": removed,
            "edition_issues": edition_issues,
            "edition_issues_inserted": linked,
            "edition_issues_cleared": cleared,
            "owned_issues_with_edition": owned_issues_with_edition,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Derive collected editions from GCD reprint links."
    )
    parser.add_argument(
        "--explain",
        action="store_true",
        help="print the is_collection expression and exit",
    )
    args = parser.parse_args(argv)
    if args.explain:
        print(IS_COLLECTION_SQL)
        return 0
    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    with psycopg.connect(url) as conn:
        print(json.dumps(sync_editions(conn), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
