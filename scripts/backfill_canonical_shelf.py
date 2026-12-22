"""Backfill canonical series names and issue links from the M1 shelf output.

The canonical sync can only link issues whose volume came through cv.issue, which
covers two fetched volumes. The shelf export has the volume for every owned
issue, so it fills the rest and names the four series that exist only to anchor
user state.

Run: python scripts/backfill_canonical_shelf.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SHELF = ROOT / "data" / "derived" / "shelf.jsonl"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Link canonical issues to shelf volumes."
    )
    parser.add_argument("--shelf", type=Path, default=DEFAULT_SHELF)
    args = parser.parse_args(argv)
    if not args.shelf.exists():
        print(f"missing shelf export: {args.shelf}", file=sys.stderr)
        return 2
    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    rows = [
        json.loads(line)
        for line in args.shelf.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    volumes = {}
    for row in rows:
        volumes.setdefault(row["volume_id"], row["volume_name"])

    created = renamed = linked = 0
    with psycopg.connect(url) as conn, conn.transaction(), conn.cursor() as cur:
        series_by_volume: dict[int, int] = {}
        for cv_volume_id, name in sorted(volumes.items()):
            cur.execute(
                "select id, name from canonical_series where cv_volume_id = %s",
                (cv_volume_id,),
            )
            existing = cur.fetchone()
            if existing is None:
                cur.execute(
                    "insert into canonical_series (cv_volume_id, name) "
                    "values (%s, %s) returning id",
                    (cv_volume_id, name),
                )
                series_by_volume[cv_volume_id] = cur.fetchone()[0]
                created += 1
                continue
            series_by_volume[cv_volume_id] = existing[0]
            if not existing[1]:
                cur.execute(
                    "update canonical_series set name = %s where id = %s",
                    (name, existing[0]),
                )
                renamed += 1

        for row in rows:
            series_id = series_by_volume[row["volume_id"]]
            cur.execute(
                "update canonical_issue set canonical_series_id = %s "
                "where cv_issue_id = %s "
                "and canonical_series_id is distinct from %s",
                (series_id, row["issue_id"], series_id),
            )
            linked += cur.rowcount

    print(
        json.dumps(
            {
                "series_created": created,
                "series_named": renamed,
                "issues_linked": linked,
                "shelf_issues": len(rows),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
