"""D167: the split-volume pairing, as a dry run and as an apply.

cv volume 773 ("Superman", DC, 1939) holds #1-#423 of the 1939 run and #650-#714 of the
2006 one; GCD split that run into series 116 (1939-1986, #2-#423) and 16530 (2006-2011,
#650-#714). No schema change is needed — `volume_crosswalk` keeps one primary per volume
and `issue_crosswalk` is per issue — so this script only exercises the new matcher
policy: a number the paired series has no row for is looked up in its same-named
siblings.

    python scripts/d167_split.py            # dry run: before, a rolled-back apply, after
    python scripts/d167_split.py --apply    # the pairs, committed, then the counts

Local only: the matcher reads the stored dump, so `cv.request_log` cannot move.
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
from longbox.matching import volumes

#: The owner's volume: one ComicVine volume, two GCD series of the same name.
CV_VOLUME = 773
GCD_PRIMARY = 116
GCD_SIBLING = 16530


def counts(conn: psycopg.Connection) -> dict[str, object]:
    """What the volume's issues resolve to, per GCD series, and the budget."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select coalesce(g.series_id::text, 'unpaired') as series,
                   count(*),
                   min(i.issue_number),
                   max(i.issue_number)
            from cv.issue i
            left join issue_crosswalk ic
              on ic.cv_issue_id = i.cv_issue_id and ic.orphaned_at is null
            left join gcd.gcd_issue g on g.id = ic.gcd_issue_id
            where i.cv_volume_id = %s
            group by 1 order by 2 desc
            """,
            (CV_VOLUME,),
        )
        by_series = cur.fetchall()
        cur.execute(
            "select gcd_series_id, method, notes from volume_crosswalk "
            "where cv_volume_id = %s and orphaned_at is null",
            (CV_VOLUME,),
        )
        volume_rows = cur.fetchall()
        cur.execute(
            """
            select count(*) from cv.issue i
            where i.cv_volume_id = %s
              and not exists (select 1 from canonical_issue ci
                              where ci.cv_issue_id = i.cv_issue_id)
            """,
            (CV_VOLUME,),
        )
        no_canonical = cur.fetchone()[0]
        cur.execute("select count(*) from cv.request_log")
        log = cur.fetchone()[0]
    return {
        "by_series": by_series,
        "volume_crosswalk": volume_rows,
        "issues_without_a_canonical_row": no_canonical,
        "request_log": log,
    }


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  cv 773's issues by the GCD series they resolve to:")
    for row in data["by_series"]:  # type: ignore[misc]
        series, rows, first, last = row
        print(f"    series {series:<10} {rows:>4} issues   #{first} .. #{last}")
    print(f"  volume_crosswalk: {data['volume_crosswalk']}")
    print(f"  issues with no canonical row: {data['issues_without_a_canonical_row']}")
    print(f"  cv.request_log: {data['request_log']}")


def summarise(proposals: list[volumes.Proposal]) -> dict[str, object]:
    """The plan in one line each: the decision, the primary, and where the split went."""
    rows = []
    for proposal in proposals:
        split: dict[int, int] = {}
        for pair in proposal.pairs:
            if pair.split_series_id is not None:
                split[pair.split_series_id] = split.get(pair.split_series_id, 0) + 1
        rows.append(
            {
                "cv_volume_id": proposal.volume.cv_volume_id,
                "decision": proposal.decision,
                "primary": proposal.candidate.series.series_id
                if proposal.candidate
                else None,
                "pairs": len(proposal.pairs),
                "of": len(proposal.volume.issues),
                "split": split,
                "note": proposal.note,
            }
        )
    return {"proposals": rows}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the pairs")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        show("before", counts(conn))
        planned = volumes.plan_volumes(conn, only=CV_VOLUME)
        if not planned:
            print("cv 773 is not in the plan: it is already paired, or it has no issues")
            return 0
        proposals = volumes.build_plan(conn, planned)
        print("plan:", summarise(proposals))
        if args.apply:
            print("apply:", volumes.apply(conn, proposals))
            show("after (committed)", counts(conn))
        else:
            with conn.transaction(force_rollback=True):
                print("rolled-back apply:", volumes.apply(conn, proposals))
                show("after (rolled back)", counts(conn))
            show("still before (nothing kept)", counts(conn))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
