"""D172: write the five relation-fold member rows the plan already computes.

The owner's answer to D169's open question was "apply the full sync". Live's
`character_member` is five rows behind its own plan — relation folds the last full sync
never wrote — and the plan has been asking for them since the relations were imported.
`propose` derives all five from `gcd.gcd_character_relation` (`republished as`, `alias
of`), the driver verified each target on 2026-11-28 as the row with the name, and this
script is the write:

  * `propose` + `apply_members` — the member sync, which is the whole pass: it writes only
    the rows whose verdict differs from what the table holds, and this milestone's claim is
    that the set is exactly the five below.
  * `character_stats.recompute` — the page's own numbers come from that table (D53), so a
    fold that moves appearances has to refresh it in the same transaction.

The two sides of each fold are both real rows and both keep their identities: the *member*
row stops being a page (its appearances move) and the target gains them. Nothing is
deleted, so `v_character_issue` is the only thing that changes shape.

    python scripts/d172_sync.py            # dry run: before, rolled-back apply, after
    python scripts/d172_sync.py --apply    # the member sync, committed, then the after

`--apply` refuses to write if the plan's differences are anything other than the five
rows the milestone names: a full sync against live is safe because the set was measured,
and a sixth unexplained row means the measurement is stale, not that the plan improved.

Local only: no ComicVine call is made, so `cv.request_log` must not move — 1714 / 66677 at
the time of writing.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "backend"))

import psycopg
from dotenv import load_dotenv
from longbox import character_merge, character_stats

#: The five rows, member GCD -> the canonical page it belongs on. Measured on live
#: 2026-11-28 and verified by the driver, row by row; the block names the same five.
EXPECTED: dict[int, int] = {
    # "176-176" (no disambiguation) -> the named Disney / Beagle Boys row.
    37167: 33045223,
    # "Brother Brimstone" -> "Frère Brimstone": both filed "Vince Sterling, Marvel".
    77499: 33094180,
    # "Lazarus Lane" -> the named El Diablo (DC western) row.
    6526: 33041109,
    # "Green Lantern | Mogo" -> "Green Lantern | DC, Mogo" — Mogo's own page, not Hal's.
    63590: 33071850,
    11022: 33071850,
}

#: The member rows on one side and the pages they move onto on the other, for the tables.
MEMBER_GCD = tuple(sorted(EXPECTED))
TARGETS = tuple(sorted(set(EXPECTED.values())))


def load_plan(conn: psycopg.Connection) -> character_merge.Plan:
    """The derived plan for the whole library — the same call the CLI sync makes."""
    rows = character_merge.load_characters(conn)
    overrides = character_merge.resolve_overrides(
        character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES),
        {row.cv_id: row for row in rows if row.cv_id is not None},
        {row.gcd_id: row for row in rows if row.gcd_id is not None},
    )
    return character_merge.propose(
        rows,
        character_merge.load_series_names(conn),
        overrides,
        character_merge.load_relations(conn),
        character_merge.load_manual(conn),
    )


def differences(conn: psycopg.Connection, plan: character_merge.Plan) -> dict[int, int]:
    """The rows `apply_members` would write: each verdict the stored row does not hold.

    A whole plan carries thirteen thousand verdicts and almost all of them are already the
    table's own state; what a sync *writes* is this set, which is why it is the claim.
    """
    with conn.cursor() as cur:
        cur.execute("select gcd_character_id, canonical_id from character_member")
        stored = {int(gcd): int(canonical) for gcd, canonical in cur.fetchall()}
    return {
        proposal.member.gcd_id: proposal.keep.id
        for proposal in plan.proposals
        if proposal.decision in {"auto", "stand alone"}
        and proposal.method
        and proposal.member.gcd_id is not None
        and stored.get(proposal.member.gcd_id) != proposal.keep.id
    }


def watch_rows(conn: psycopg.Connection) -> list[tuple]:
    """`character_member` for the five member rows, with the method that decided them."""
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id, canonical_id, method, coalesce(notes, '')"
            " from character_member where gcd_character_id = any(%s)"
            " order by gcd_character_id",
            (list(MEMBER_GCD),),
        )
        return cur.fetchall()


def pages(conn: psycopg.Connection) -> list[tuple]:
    """Both sides of the folds, as the tables hold them after a sync.

    `issues`/`shelf`/`reads` are `character_issue`'s own count and the view's, so a row that
    lost its appearances reads 0 while still existing: the member is not deleted.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select cc.id, cc.gcd_character_id, cc.name, cc.disambiguation,"
            " cc.cv_character_id,"
            " (select count(*) from character_issue ci"
            "   where ci.canonical_character_id = cc.id) as credits,"
            " (select count(distinct ci.gcd_issue_id) from character_issue ci"
            "   where ci.canonical_character_id = cc.id) as issues,"
            " (select count(*) from v_character_issue v"
            "   where v.canonical_id = cc.id and v.on_shelf) as shelf,"
            " (select count(*) from v_character_issue v"
            "   where v.canonical_id = cc.id and v.read) as reads,"
            " (select count(*) from character_member m"
            "   where m.canonical_id = cc.id) as members"
            " from canonical_character cc"
            " where cc.id = any(%s) or cc.gcd_character_id = any(%s)"
            " order by cc.id",
            (list(TARGETS), list(MEMBER_GCD)),
        )
        return cur.fetchall()


def request_log(conn: psycopg.Connection) -> tuple[int, int | None]:
    with conn.cursor() as cur:
        cur.execute("select count(*), max(id) from cv.request_log")
        return cur.fetchone()


def show(label: str, conn: psycopg.Connection) -> None:
    print(f"--- {label}")
    print("  character_member (gcd row -> canonical, method, note):")
    for gcd, canonical, method, notes in watch_rows(conn):
        print(f"    gcd {gcd:<6} -> {canonical} [{method}] {notes[:96]}")
    print(
        "  pages (id, gcd, name, disambiguation, cv, credits, issues, shelf, reads, members):"
    )
    for row in pages(conn):
        print(f"    {row}")
    print(f"  cv.request_log (rows, max id): {request_log(conn)}")


def sync(conn: psycopg.Connection, plan: character_merge.Plan) -> dict[str, object]:
    """The member sync and the numbers it refreshes — D172's whole write."""
    written = character_merge.apply_members(conn, plan)
    stats = character_stats.recompute(conn, dry_run=False)
    return {"members": written, "stats_drift_before": stats}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="the member sync, committed")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        plan = load_plan(conn)
        diff = differences(conn, plan)
        print(f"plan verdicts: {len(plan.proposals)}, persons: {len(plan.persons)}")
        print(f"the plan's differences from character_member: {diff}")
        if diff != EXPECTED:
            unexpected = {
                gcd: target for gcd, target in diff.items() if EXPECTED.get(gcd) != target
            }
            missing = {gcd: t for gcd, t in EXPECTED.items() if diff.get(gcd) != t}
            print(f"  unexpected rows: {unexpected or 'none'}", file=sys.stderr)
            print(f"  expected rows not in the plan: {missing or 'none'}", file=sys.stderr)
            if args.apply:
                print(
                    "refusing to apply: the plan's differences are not the five rows"
                    " this milestone measured",
                    file=sys.stderr,
                )
                return 3

        show("before", conn)
        if args.apply:
            with conn.transaction():
                print("passes:", sync(conn, plan))
            show("after (committed)", conn)
            print("differences now:", differences(conn, load_plan(conn)))
        else:
            with conn.transaction(force_rollback=True):
                print("passes (rolled back):", sync(conn, plan))
                show("after (rolled back, still inside the transaction)", conn)
                print("differences after (rolled back):", differences(conn, load_plan(conn)))
            show("still before (nothing kept)", conn)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
