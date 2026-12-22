"""M1 done-check: the shelf adapter emits one row per CSV row, byte-stably.

Run: python scripts/check_m1.py
Exits 0 only when both halves of the claim hold.
"""

from __future__ import annotations

import csv
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from longbox.ingest.comiclib import read_shelf, write_shelf

EXPORT = ROOT / "data" / "comiclib-issues.csv"
FIXTURE = ROOT / "fixtures" / "comiclib-sample.csv"


def csv_row_count(path: Path) -> int:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        next(reader, None)
        return sum(1 for row in reader if any(cell.strip() for cell in row))


def main() -> int:
    if not EXPORT.exists():
        print(f"FAIL: missing shelf export at {EXPORT}")
        return 1

    failures: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)

        expected = csv_row_count(EXPORT)
        batch = read_shelf(EXPORT)
        real_out = tmp_path / "real.jsonl"
        write_shelf(batch.issues, real_out)
        emitted = len(real_out.read_text(encoding="utf-8").splitlines())
        written = len(batch.issues)

        print(f"real export rows: {expected}")
        print(f"normalised rows:  {written}")
        print(f"output lines:     {emitted}")
        print(f"duplicates dropped: {batch.duplicates_dropped}")
        if not (written == emitted == expected):
            failures.append("real export row count does not match emitted rows")

        ids = [issue.issue_id for issue in batch.issues]
        if len(ids) != len(set(ids)):
            failures.append("duplicate issue_id survived normalisation")

        fixture_batch = read_shelf(FIXTURE)
        first = tmp_path / "fixture-a.jsonl"
        second = tmp_path / "fixture-b.jsonl"
        write_shelf(fixture_batch.issues, first)
        write_shelf(read_shelf(FIXTURE).issues, second)
        same_bytes = first.read_bytes() == second.read_bytes()
        print(f"fixture rows: {len(fixture_batch.issues)}, byte-stable: {same_bytes}")
        if not same_bytes:
            failures.append("fixture output is not byte-stable across runs")

        for line in first.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if not isinstance(record["issue_number"], str):
                failures.append("issue_number is not a string")
                break

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print("PASS: M1 shelf adapter")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
