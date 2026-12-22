"""M6 regression gate. Every later milestone runs this after the matcher.

    python scripts/check_regression.py

Fails if shelf coverage falls below the M6 baseline, gold precision is below
100%, any unmatched shelf row lacks a reason code, or the unmatched table has
rows that do not correspond to an unmatched shelf row.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from longbox.matching.regression import Baselines, Snapshot, regression_failures
from longbox.matching.score import (
    REASONS,
    classify,
    load_claims,
    load_orphans,
    load_unmatched_reasons,
    read_gold,
    read_shelf_ids,
)

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check the quality metrics against M6."
    )
    parser.add_argument("--gold", type=Path, default=ROOT / "fixtures" / "gold.csv")
    parser.add_argument(
        "--shelf", type=Path, default=ROOT / "data" / "derived" / "shelf.jsonl"
    )
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    gold_rows = read_gold(args.gold)
    shelf_ids = read_shelf_ids(args.shelf)
    with psycopg.connect(url) as conn:
        claims = load_claims(conn)
        orphans = load_orphans(conn)
        reasons = load_unmatched_reasons(conn)

    overall = classify(gold_rows, claims, include_manual=True).stats["overall"]
    unmatched_shelf = [issue_id for issue_id in shelf_ids if issue_id not in claims]
    missing = sorted(
        issue_id for issue_id in unmatched_shelf if issue_id not in reasons
    )
    unknown = sorted(
        issue_id
        for issue_id in reasons
        if issue_id not in shelf_ids or issue_id in claims
    )
    invalid = sorted(
        issue_id for issue_id, (reason, _) in reasons.items() if reason not in REASONS
    )
    distribution = Counter(
        reasons[issue_id][0] for issue_id in unmatched_shelf if issue_id in reasons
    )

    snapshot = Snapshot(
        shelf_rows=len(shelf_ids),
        shelf_matched=len(claims),
        gold_claims=overall.claims,
        gold_correct=overall.correct,
        gold_precision=overall.precision,
        unmatched_rows=len(unmatched_shelf),
        unmatched_with_reason=len(unmatched_shelf) - len(missing),
    )
    baseline = Baselines()

    print(
        f"shelf coverage:    {snapshot.shelf_matched}/{snapshot.shelf_rows} "
        f"({snapshot.shelf_matched / snapshot.shelf_rows:.1%}) "
        f"baseline {baseline.shelf_matched}/{baseline.shelf_rows}"
    )
    print(
        f"gold precision:    {snapshot.gold_correct}/{overall.judged} "
        f"({snapshot.gold_precision:.1%}) baseline {baseline.gold_precision:.1%}"
    )
    print(
        f"unmatched reasons: {snapshot.unmatched_with_reason}/{snapshot.unmatched_rows} "
        f"({snapshot.unmatched_reason_share:.1%}) "
        f"baseline {baseline.unmatched_reason_share:.1%}"
    )
    print(f"orphaned crosswalk rows (excluded from coverage): {len(orphans)}")
    print("reason distribution:", dict(sorted(distribution.items())))

    failures = regression_failures(snapshot, baseline)
    if missing:
        failures.append(f"unmatched shelf rows without a reason: {missing}")
    if unknown:
        failures.append(
            f"reason rows that do not match an unmatched shelf row: {unknown}"
        )
    if invalid:
        failures.append(f"reason codes outside the vocabulary: {invalid}")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print("PASS: no metric below the M6 baseline")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
