"""D169: Batwoman becomes her own page, and modern Kate Kane folds into her.

The owner's decision (2026-11-28, on D158's open question) is two entries in
`db/character_overrides.yaml`:

  * `stand_alone` gcd:5873, so Batwoman's own row stops folding into the Kathy Kane
    persona (gcd 5875, canonical 33068911) and becomes the persona its ComicVine id
    (9052) and portrait were already pinned to.
  * `merge` keep gcd:5873 / member gcd:5876, so the modern Kate Kane row
    (canonical 33073803) becomes a member of that page instead of a page of its own.

Both are membership decisions, so the pass is the member sync and the table derived
from the view: `propose` + `apply_members` write `character_member` and
`character_person`, `v_character_issue` is what moves the reads, and
`character_stats.recompute` refreshes the page's own numbers from it (D53: the
detail payload's `read_issues` is that table, not the view). No ComicVine call is
made — the 9052 pin D158 wrote, and the portrait behind it, are already on the row.

    python scripts/d169_batwoman.py            # dry run: before, rolled-back after
    python scripts/d169_batwoman.py --apply    # the member sync, committed

The numbers the block asks for are printed both times: membership per gcd row before
and after, and the read split per gcd row (each row's own credits, story rows and
read issues) beside the personas' totals.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "backend"))

import psycopg
from dotenv import load_dotenv
from longbox import character_merge, character_stats

OVERRIDES_FILE = ROOT / "db" / "character_overrides.yaml"

#: Batwoman's own row, her new persona (canonical 33083686 today).
BATWOMAN = 5873
#: The Kathy Kane persona's own row (canonical 33068911), which keeps its identity.
KATHY = 5875
#: The modern Kate Kane row (canonical 33073803), which folds into Batwoman.
KATE = 5876

#: Every gcd row either page involves, for the before/after table.
WATCHED = (5873, 5875, 5876, 39422, 39433)


def file_entries() -> tuple[list[tuple[str, int]], list[tuple[tuple[str, int], int]]]:
    """The two entries this milestone needs, read back from the committed file."""
    raw = character_merge.load_overrides(OVERRIDES_FILE)
    alone = [(kind, gcd) for (kind, gcd), _note in raw.stand_alone]
    merges = [(keep, member) for keep, member, _note in raw.merge]
    if ("gcd", BATWOMAN) not in alone:
        raise SystemExit(f"{OVERRIDES_FILE.name} has no stand_alone for gcd {BATWOMAN}")
    if (("gcd", BATWOMAN), KATE) not in merges:
        raise SystemExit(
            f"{OVERRIDES_FILE.name} has no merge keep gcd {BATWOMAN} / member gcd {KATE}"
        )
    return alone, merges


def membership(conn: psycopg.Connection) -> list[tuple]:
    """`character_member` rows for the watched rows: who folds into whom."""
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id, canonical_id, method, coalesce(notes, '')"
            " from character_member where gcd_character_id = any(%s)"
            " order by gcd_character_id",
            (list(WATCHED),),
        )
        return cur.fetchall()


def rows(conn: psycopg.Connection) -> list[tuple]:
    """Per gcd row: identity, credits, story rows, and the issues its own rows name.

    The last three columns are the row's *own* evidence — distinct issues, of them on
    the shelf, of them read — which is what the read split is made of once the rows are
    a persona and its members.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            select cc.gcd_character_id, cc.id, cc.name, cc.disambiguation,
                   cc.cv_character_id,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id) as credits,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id
                       and ci.source = 'comicvine') as cv_credits,
                   (select count(*) from issue_story_character s
                     where s.canonical_character_id = cc.id) as story_rows,
                   (select count(*) from (
                        select ci.gcd_issue_id from character_issue ci
                        where ci.canonical_character_id = cc.id
                        group by 1) x) as issues,
                   (select count(*) from (
                        select ci.gcd_issue_id from character_issue ci
                        where ci.canonical_character_id = cc.id
                          and exists (
                            select 1 from issue_crosswalk ic
                            where ic.gcd_issue_id = ci.gcd_issue_id
                              and ic.orphaned_at is null)
                        group by 1) y) as on_shelf,
                   (select count(*) from (
                        select ci.gcd_issue_id from character_issue ci
                        where ci.canonical_character_id = cc.id
                          and exists (
                            select 1 from canonical_issue can
                            join user_issue_read r on r.canonical_issue_id = can.id
                            where can.gcd_issue_id = ci.gcd_issue_id)
                        group by 1) z) as reads
            from canonical_character cc
            where cc.gcd_character_id = any(%s)
            order by cc.gcd_character_id
            """,
            (list(WATCHED),),
        )
        return cur.fetchall()


def personas(conn: psycopg.Connection, canonical_ids: list[int]) -> list[tuple]:
    """The view's own totals per persona: distinct issues, of them on shelf and read."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select canonical_id, count(*) as issues,
                   count(*) filter (where on_shelf) as on_shelf,
                   count(*) filter (where read) as read
            from v_character_issue
            where canonical_id = any(%s)
            group by 1
            order by 1
            """,
            (canonical_ids,),
        )
        return cur.fetchall()


#: Every *other* filing the name pass had grouped under the Kate Kane row: the same
#: woman by the rules' own reading, still pointing at a canonical row that is now a
#: member. Printed so the report can say what they cost.
SIBLINGS = (5874, 31102, 31103, 37139, 38155)


def siblings(conn: psycopg.Connection) -> list[tuple]:
    """The other Kate Kane filings, and the appearances only a dead id would list."""
    with conn.cursor() as cur:
        cur.execute(
            """select cc.gcd_character_id, cc.id, cc.name, cc.disambiguation,
                      (select count(*) from v_character_issue v where v.canonical_id = cc.id)
               from canonical_character cc
               where cc.gcd_character_id = any(%s)
               order by 1""",
            (list(SIBLINGS),),
        )
        return cur.fetchall()

def request_log(conn: psycopg.Connection) -> tuple[int, int | None]:
    with conn.cursor() as cur:
        cur.execute("select count(*), max(id) from cv.request_log")
        return cur.fetchone()


def snapshot(conn: psycopg.Connection) -> dict[str, object]:
    table = rows(conn)
    return {
        "membership": membership(conn),
        "rows": table,
        "personas": personas(conn, sorted(row[1] for row in table)),
        "siblings": siblings(conn),
        "request_log": request_log(conn),
    }


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  character_member (gcd row -> canonical, method, note):")
    for gcd, canonical, method, notes in data["membership"]:  # type: ignore[misc]
        print(f"    gcd {gcd:<6} -> {canonical} [{method}] {notes}")
    print(
        "  canonical rows (gcd, id, name, disambiguation, cv, credits, of them cv,"
        " story rows, issues, on shelf, reads):"
    )
    for row in data["rows"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  v_character_issue (canonical, issues, on shelf, reads):")
    for row in data["personas"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  the other Kate Kane filings (gcd, canonical, name, disambiguation, view rows):")
    for row in data["siblings"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  cv.request_log (rows, max id): {data['request_log']}")


def sync(conn: psycopg.Connection) -> dict[str, int]:
    """The member sync: the plan from the file, written to character_member."""
    rows_ = character_merge.load_characters(conn)
    series = character_merge.load_series_names(conn)
    by_cv = {row.cv_id: row for row in rows_ if row.cv_id is not None}
    by_gcd = {row.gcd_id: row for row in rows_ if row.gcd_id is not None}
    overrides = character_merge.resolve_overrides(
        character_merge.load_overrides(OVERRIDES_FILE), by_cv, by_gcd
    )
    plan = character_merge.propose(
        rows_,
        series,
        overrides,
        character_merge.load_relations(conn),
        character_merge.load_manual(conn),
    )
    #: This milestone's rows: the two the file names, and the five other Kate Kane
    #: filings that had folded into the modern row. A member is not a page — the pen
    #: moves them with the row they follow, or their appearances sit on a dead id.
    #: The plan also carries relation folds the last full sync never applied
    #: ("republished as" pairs); they are somebody else's change and are printed, not
    #: written.
    mine = [
        p
        for p in plan.proposals
        if p.decision in {"auto", "stand alone"}
        and (
            (p.method == "manual" and p.member.gcd_id in (BATWOMAN, KATE))
            or p.member.gcd_id in SIBLINGS
        )
    ]
    named = {p.member.gcd_id for p in mine}
    with conn.cursor() as cur:
        cur.execute("select gcd_character_id, canonical_id from character_member")
        stored = dict(cur.fetchall())
    #: Only the verdicts the applied state does not already hold: a person fold the last
    #: full sync wrote is not a difference, and listing thousands of them hides the few
    #: that are.
    others = [
        p
        for p in plan.proposals
        if p.decision in {"auto", "stand alone"}
        and p.method
        and p.member.gcd_id is not None
        and p.member.gcd_id not in named
        and stored.get(p.member.gcd_id) != p.keep.id
    ]
    if others:
        print(
            "left alone (unrelated plan folds, nothing written):",
            [(p.member.gcd_id, p.keep.id, p.method) for p in others],
        )
    members = character_merge.apply_members(
        conn, dataclasses.replace(plan, proposals=mine)
    )
    stats = character_stats.recompute(conn, dry_run=False)
    return {
        "members": members,
        "stats_drift_before": dataclasses.asdict(stats),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="the member sync, committed")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    alone, merges = file_entries()
    print(f"stand_alone entries in the file: {alone}")
    print(f"last merge entry in the file: {merges[-1]}")

    with psycopg.connect(url) as conn:
        show("before", snapshot(conn))
        if args.apply:
            with conn.transaction():
                print("passes:", sync(conn))
            show("after (committed)", snapshot(conn))
        else:
            with conn.transaction(force_rollback=True):
                print("passes (rolled back):", sync(conn))
                show("after (rolled back, still inside the transaction)", snapshot(conn))
            show("still before (nothing kept)", snapshot(conn))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
