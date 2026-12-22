"""D53: the character counts, kept as a table instead of a view scan.

`character_stats` (migration 0033) holds the answers; this module is the only writer."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import psycopg
from dotenv import load_dotenv

# The repository root, not `backend/`: this module reads the root `.env`, like every
# other `python -m longbox.*` entry point (D56 found it pointing one directory short).
ROOT = Path(__file__).resolve().parents[2]

# The characters whose appearances include one of these GCD issues. Folded from
# `character_issue` exactly as the view folds it, and for the reason `api/issues.py`
# gives above `CAST_FOLD_SQL`: the view is a `union all` of two grouped branches, so
# the planner groups the whole table (921,538 groups, spilling) before it can answer
# for one issue — 150 s for a read mark, which made the toggle unusable. Scoped to the
# issue, the same fold answers in a quarter of a second.
CHARACTERS_ON_ISSUES_SQL = """
select distinct coalesce(m.canonical_id, cc.id) as canonical_id
  from character_issue ci
  join canonical_character cc on cc.id = ci.canonical_character_id
  left join character_member m on m.gcd_character_id = cc.gcd_character_id
 where ci.gcd_issue_id = any(%(issues)s::bigint[])
"""

# A read mark names a canonical issue; a character's appearance is keyed by the GCD
# issue behind it. A cv-only row has no GCD issue, and nothing can appear in it.
GCD_ISSUES_SQL = """
select distinct gcd_issue_id
  from canonical_issue
 where id = any(%(issues)s::bigint[])
   and gcd_issue_id is not null
"""

# The view's three counts, for a set of characters (or for all of them, when `ids`
# is null). One statement for both paths so a refresh and a rebuild cannot disagree.
UPSERT_SQL = """
insert into character_stats
       (canonical_id, catalog_issues, owned_issues, read_issues, updated_at)
select vi.canonical_id,
       count(*),
       count(*) filter (where vi.on_shelf),
       count(*) filter (where vi.read),
       now()
  from v_character_issue vi
 where %(ids)s::bigint[] is null or vi.canonical_id = any(%(ids)s::bigint[])
 group by vi.canonical_id
on conflict (canonical_id) do update
   set catalog_issues = excluded.catalog_issues,
       owned_issues = excluded.owned_issues,
       read_issues = excluded.read_issues,
       updated_at = excluded.updated_at
"""

# D46's per-persona shelf count, one level below the view: the persona's own credit
# rows, through the live crosswalk. Covers the folded rows too, which UPSERT_SQL
# cannot reach.
PERSONA_SQL = """
insert into character_stats (canonical_id, persona_shelf_issues, updated_at)
select p.id, count(*), now()
  from canonical_character p
  join character_issue ci on ci.canonical_character_id = p.id
 where (%(ids)s::bigint[] is null or p.id = any(%(ids)s::bigint[]))
   and exists (
           select 1 from issue_crosswalk ic
            where ic.gcd_issue_id = ci.gcd_issue_id
              and ic.orphaned_at is null
       )
 group by p.id
on conflict (canonical_id) do update
   set persona_shelf_issues = excluded.persona_shelf_issues,
       updated_at = excluded.updated_at
"""

# A full rebuild starts from zero, not from what happens to be stored. Every count is
# derived from the view, so a row the view no longer emits must stop claiming
# appearances — and the upsert below only ever *sets* rows, it never clears one. D56
# found this: after a character rebuild, 64 rows whose characters had lost every
# appearance still advertised `catalog_issues > 0`.
RESET_SQL = """
update character_stats
   set catalog_issues = 0, owned_issues = 0, read_issues = 0,
       persona_shelf_issues = 0
"""

# A full rebuild can leave a row behind for a character that no longer appears
# anywhere: a folded row whose credit rows were re-filed, say. `catalog_issues = 0`
# cannot be a view character (the view emits one row per appearance), so this removes
# exactly the rows that have stopped meaning anything.
PRUNE_SQL = (
    "delete from character_stats "
    "where catalog_issues = 0 and persona_shelf_issues = 0"
)

# Drift, as the CLI reports it: every appearance the view has, against what the
# table says. `extra` ignores persona-only rows — those carry no view counts on
# purpose and are checked separately.
DRIFT_SQL = """
with truth as (
    select vi.canonical_id,
           count(*) as catalog_issues,
           count(*) filter (where vi.on_shelf) as owned_issues,
           count(*) filter (where vi.read) as read_issues
      from v_character_issue vi
     group by vi.canonical_id
)
select count(*) filter (where s.canonical_id is null) as missing,
       count(*) filter (where t.canonical_id is null and s.catalog_issues > 0) as extra,
       count(*) filter (
           where t.canonical_id is not null and s.canonical_id is not null
             and (s.catalog_issues <> t.catalog_issues
                  or s.owned_issues <> t.owned_issues
                  or s.read_issues <> t.read_issues)
       ) as changed,
       count(*) as characters
  from truth t
  full join character_stats s on s.canonical_id = t.canonical_id
"""

# D46's column, checked against its own definition.
PERSONA_DRIFT_SQL = """
with truth as (
    select p.id as canonical_id, count(*) as shelf
      from canonical_character p
      join character_issue ci on ci.canonical_character_id = p.id
     where exists (
               select 1 from issue_crosswalk ic
                where ic.gcd_issue_id = ci.gcd_issue_id
                  and ic.orphaned_at is null
           )
     group by p.id
)
select count(*) filter (where s.canonical_id is null) as missing,
       count(*) filter (
           where s.canonical_id is not null
             and s.persona_shelf_issues <> t.shelf
       ) as changed
  from truth t
  left join character_stats s on s.canonical_id = t.canonical_id
"""


@dataclass
class Drift:
    """What a rebuild would change: the dry run's whole output."""

    characters: int = 0
    missing: int = 0
    extra: int = 0
    changed: int = 0
    persona_missing: int = 0
    persona_changed: int = 0
    applied: bool = False

    @property
    def total(self) -> int:
        return self.missing + self.extra + self.changed


def characters_on(conn: psycopg.Connection, gcd_issue_ids: Sequence[int]) -> list[int]:
    """The characters whose appearances include any of these GCD issues."""
    ids = sorted({int(issue_id) for issue_id in gcd_issue_ids})
    if not ids:
        return []
    with conn.cursor() as cur:
        cur.execute(CHARACTERS_ON_ISSUES_SQL, {"issues": ids})
        return [int(row[0]) for row in cur.fetchall()]


def refresh_characters(conn: psycopg.Connection, canonical_ids: Sequence[int]) -> int:
    """Recount these characters from the view. Returns how many were recounted.

    D97: this is the one way a count moves, and every write that changes what an
    issue contributes names the characters it touched and calls this — a mark, an
    unmark, a bulk mark, a projected cast, a canonical link. Before it existed each
    path re-derived "who is affected" for itself, and two of them (`read_all` and
    `merge_issue_credits`) simply did not: their writes left the table describing
    the library as it was before.

    Called inside the caller's transaction, so the write and the count it changes
    commit or roll back together and no reader sees a read that has not counted.
    """
    ids = sorted({int(canonical_id) for canonical_id in canonical_ids})
    if not ids:
        return 0
    with conn.cursor() as cur:
        cur.execute(UPSERT_SQL, {"ids": ids})
    return len(ids)


def refresh_reads(conn: psycopg.Connection, issue_ids: Sequence[int]) -> int:
    """Move the counts one or more read marks can change. Returns characters touched.

    `issue_ids` are canonical issues: a mark names a canonical row, and a character's
    appearance is keyed by the GCD issue behind it.
    """
    ids = sorted({int(issue_id) for issue_id in issue_ids})
    if not ids:
        return 0
    with conn.cursor() as cur:
        cur.execute(GCD_ISSUES_SQL, {"issues": ids})
        gcd_ids = [int(row[0]) for row in cur.fetchall()]
    return refresh_characters(conn, characters_on(conn, gcd_ids))


def drift(conn: psycopg.Connection) -> Drift:
    """Measure the table against the view, without touching either."""
    with conn.cursor() as cur:
        cur.execute(DRIFT_SQL)
        missing, extra, changed, characters = cur.fetchone()
        cur.execute(PERSONA_DRIFT_SQL)
        persona_missing, persona_changed = cur.fetchone()
    return Drift(
        characters=int(characters),
        missing=int(missing),
        extra=int(extra),
        changed=int(changed),
        persona_missing=int(persona_missing),
        persona_changed=int(persona_changed),
    )


def recompute(
    conn: psycopg.Connection, *, dry_run: bool = True, measure: bool = True
) -> Drift:
    """Rebuild the table from the view, or say what a rebuild would change.

    Every shelf change lands here: the crosswalk is rewritten by a matching run, and
    `owned_issues` moves for every character that owns an affected issue. One pass
    over the view is cheap next to the run that caused it.

    `measure` is the pre-rebuild drift, which the CLI reports and an ingest hook does
    not need: measuring it is a second pass over the view.
    """
    before = drift(conn) if (dry_run or measure) else Drift()
    if dry_run:
        return before
    with conn.cursor() as cur:
        # From scratch: every count is cleared first, so a character whose last
        # appearance went away falls back to zero instead of keeping the old number.
        cur.execute(RESET_SQL)
        cur.execute(UPSERT_SQL, {"ids": None})
        cur.execute(PERSONA_SQL, {"ids": None})
        cur.execute(PRUNE_SQL)
    before.applied = True
    return before


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rebuild character_stats from v_character_issue.",
        epilog="A dry run (the default) reports drift and writes nothing.",
    )
    parser.add_argument("--apply", action="store_true", help="write; the default reports")
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    with psycopg.connect(url) as conn:
        report = recompute(conn, dry_run=not args.apply)
        if args.apply:
            conn.commit()
    print(json.dumps(asdict(report), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
