"""D180: pin the third Mogo row to the "DC, Mogo" page, and keep it there.

Three GCD rows are filed as Mogo, and the relation pass pairs them by "republished as":
36342 ("Green Lantern | DC, Mogo", canonical 33071850), 11022 ("Green Lantern | Mogo",
canonical 33094815) and 63590 ("Green Lantern | Mogo, Green Lantern von Sektor 2261",
1999, 50 story rows). D172 put 11022 and 63590 on 33071850; the D173 rebuild's fresh
appearance counts moved 63590 back onto 33094815 and even folded 36342 there, so the
pair was mutual — each page carrying the other's rows. The owner's decision
(2026-11-28, answering D173's report): the third row belongs to the Mogo page, 33071850.

The file carries two entries, and the membership pass is the whole mechanism:

  * `stand_alone: gcd:36342` — the "DC, Mogo" row is its own persona. This is not a
    second decision: `propose` resolves a `merge` entry's `keep` through the person and
    relation folds (`entry_for`), so while 36342 is a member of 33094815 every
    "keep: gcd:36342" lands on 33094815. Measured: the bare merge pair moved 63590 from
    one Mogo row to the other and nowhere near the page the owner named.
  * `merge: keep gcd:36342 / member gcd:63590` — the owner's pin, which a rebuild
    cannot re-derive away because the merge pass applies the file last and wins.

No appearance is written and no ComicVine call is made: `apply_members` moves membership
rows and `character_stats.recompute` refreshes the two pages' own numbers from the view
(D53). `cv.request_log` must not move (1714 / 66677 at the time of writing).

    python scripts/d180_mogo.py            # dry run: before, a rolled-back apply, after
    python scripts/d180_mogo.py --apply    # the member pass, committed

A second run must write nothing — that is the C1d invariant the milestone asks for, and
`apply_members`' own counts are the proof (`written: 0, changed: 0`).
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

#: The "DC, Mogo" row, whose canonical row (33071850) the owner calls the Mogo page.
PERSONA = 36342
#: The Mogo row that must fold to it.
MEMBER = 63590
#: The other Mogo row, whose fold direction is left alone (it already points at the persona).
OTHER = 11022

#: Every gcd row the before/after table watches.
WATCHED = (11022, 36342, 63590)


def file_entries() -> tuple[list[tuple[tuple[str, int], str]], list[tuple[tuple[str, int], int]]]:
    """The two entries this milestone needs, read back from the committed file."""
    raw = character_merge.load_overrides(OVERRIDES_FILE)
    alone = [(kind, gcd) for (kind, gcd), _note in raw.stand_alone]
    merges = [(keep, member) for keep, member, _note in raw.merge]
    if ("gcd", PERSONA) not in alone:
        raise SystemExit(f"{OVERRIDES_FILE.name} has no stand_alone for gcd {PERSONA}")
    if (("gcd", PERSONA), MEMBER) not in merges:
        raise SystemExit(
            f"{OVERRIDES_FILE.name} has no merge keep gcd {PERSONA} / member gcd {MEMBER}"
        )
    return alone, merges


def membership(conn: psycopg.Connection) -> list[tuple]:
    """The watched rows' membership: who folds into whom, and why."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select m.gcd_character_id, m.canonical_id, m.method, m.notes,
                   cc.name, cc.disambiguation
            from character_member m
            join canonical_character cc on cc.id = m.canonical_id
            where m.gcd_character_id = any(%s)
            order by m.gcd_character_id
            """,
            (list(WATCHED),),
        )
        return cur.fetchall()


def pages(conn: psycopg.Connection) -> list[tuple]:
    """Both Mogo pages as a reader sees them: the view, the stats row, and the ids."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select cc.id, cc.gcd_character_id, cc.name, cc.disambiguation,
                   (select count(*) from v_character_issue v
                     where v.canonical_id = cc.id) as issues,
                   (select count(*) from v_character_issue v
                     where v.canonical_id = cc.id and v.on_shelf) as on_shelf,
                   (select count(*) from v_character_issue v
                     where v.canonical_id = cc.id and v.read) as read,
                   (select st.owned_issues from character_stats st
                     where st.canonical_id = cc.id) as stats_shelf,
                   (select st.catalog_issues from character_stats st
                     where st.canonical_id = cc.id) as stats_catalog
            from canonical_character cc
            where cc.gcd_character_id in (11022, 36342)
            order by cc.id
            """,
        )
        return cur.fetchall()


def request_log(conn: psycopg.Connection) -> tuple[int, int | None]:
    with conn.cursor() as cur:
        cur.execute("select count(*), max(id) from cv.request_log")
        return cur.fetchone()


def snapshot(conn: psycopg.Connection) -> dict[str, object]:
    return {
        "membership": membership(conn),
        "pages": pages(conn),
        "request_log": request_log(conn),
    }


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  character_member (gcd row -> canonical, method, note, page name | disambiguation):")
    for gcd, canonical, method, notes, name, disambiguation in data["membership"]:  # type: ignore[misc]
        print(f"    gcd {gcd:<6} -> {canonical} [{method}] {name} | {disambiguation}  ({notes})")
    print(
        "  Mogo pages (canonical, gcd, name, disambiguation, issues, on shelf, read,"
        " stats shelf, stats catalog):"
    )
    for row in data["pages"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  cv.request_log (rows, max id): {data['request_log']}")


def plan(conn: psycopg.Connection):
    """The whole membership plan, from the file, with the rows it disagrees with."""
    rows = character_merge.load_characters(conn)
    overrides = character_merge.resolve_overrides(
        character_merge.load_overrides(OVERRIDES_FILE),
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


def sync(conn: psycopg.Connection) -> dict[str, object]:
    """This milestone's two rows, written; everything else printed, not written."""
    full = plan(conn)
    mine = [
        p
        for p in full.proposals
        if p.decision in {"auto", "stand alone"}
        and (
            (p.method == "manual" and p.member.gcd_id in (PERSONA, MEMBER))
            or p.member.gcd_id in (OTHER,)
        )
    ]
    named = {p.member.gcd_id for p in mine}
    with conn.cursor() as cur:
        cur.execute("select gcd_character_id, canonical_id from character_member")
        stored = dict(cur.fetchall())
    others = [
        p
        for p in full.proposals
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
    print(
        "this milestone's proposals:",
        [(p.member.gcd_id, p.keep.id, p.method, p.decision) for p in mine],
    )
    members = character_merge.apply_members(
        conn, dataclasses.replace(full, proposals=mine)
    )
    stats = character_stats.recompute(conn, dry_run=False)
    return {"members": members, "stats_drift_before": dataclasses.asdict(stats)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="the member pass, committed")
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
