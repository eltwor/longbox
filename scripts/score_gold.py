"""Score the crosswalk against fixtures/gold.csv.

Run after the matcher:
    python scripts/score_gold.py
Reports coverage and precision per stratum, with and without manual rows.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from longbox.matching.score import (
    classify,
    load_claims,
    load_orphans,
    print_report,
    read_gold,
    read_shelf_ids,
)

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Score the crosswalk against the gold set."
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
    shelf_count = len(read_shelf_ids(args.shelf))

    with psycopg.connect(url) as conn:
        claims = load_claims(conn)
        orphans = load_orphans(conn)
        with conn.cursor() as cur:
            cur.execute(
                "select method, count(*) from issue_crosswalk group by 1 order by 1"
            )
            methods = cur.fetchall()
            cur.execute("select count(*) from volume_crosswalk")
            volume_rows = cur.fetchone()[0]

    print(
        f"crosswalk: {len(claims)} valid issue rows, {len(orphans)} orphaned, "
        f"{volume_rows} volume rows"
    )
    print("methods:", ", ".join(f"{method}={count}" for method, count in methods))
    manual_claims = sum(1 for claim in claims.values() if claim["method"] == "manual")
    print(
        f"shelf coverage: all={len(claims) / shelf_count:.1%} "
        f"({len(claims)}/{shelf_count}), rules-only="
        f"{(len(claims) - manual_claims) / shelf_count:.1%} "
        f"({len(claims) - manual_claims}/{shelf_count})"
    )

    print_report("with manual rows", classify(gold_rows, claims, include_manual=True))
    print_report("rules only", classify(gold_rows, claims, include_manual=False))
    print(
        "\nconfidence distribution:",
        dict(
            sorted(
                Counter(
                    round(claim["confidence"], 2) for claim in claims.values()
                ).items()
            )
        ),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
