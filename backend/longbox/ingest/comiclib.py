"""ComicLib shelf CSV adapter: one normalised row per owned issue.

`issue_number` stays a string, so `23.10` and `23.1` remain different issues."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

REQUIRED_COLUMNS = (
    "issue_id",
    "volume_id",
    "issue_number",
    "publisher",
    "volume_name",
    "volume_start_year",
    "published_date",
    "cover_date",
    "issue_name",
    "writer",
)

_ID_PATTERN = re.compile(r"\d+")
_YEAR_PATTERN = re.compile(r"\d{4}")
_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")


class ShelfFormatError(ValueError):
    """A row in the shelf export cannot be normalised."""


@dataclass(frozen=True, slots=True)
class ShelfIssue:
    issue_id: int
    volume_id: int
    issue_number: str
    publisher: str
    volume_name: str
    volume_start_year: int
    store_date: date | None
    cover_date: date | None
    issue_name: str | None
    writers: tuple[str, ...]

    def to_record(self) -> dict[str, object]:
        return {
            "issue_id": self.issue_id,
            "volume_id": self.volume_id,
            "issue_number": self.issue_number,
            "publisher": self.publisher,
            "volume_name": self.volume_name,
            "volume_start_year": self.volume_start_year,
            "store_date": None
            if self.store_date is None
            else self.store_date.isoformat(),
            "cover_date": None
            if self.cover_date is None
            else self.cover_date.isoformat(),
            "issue_name": self.issue_name,
            "writers": list(self.writers),
        }


@dataclass(frozen=True, slots=True)
class ShelfBatch:
    issues: tuple[ShelfIssue, ...]
    rows_read: int
    duplicates_dropped: int


def _text(value: str | None) -> str | None:
    """Collapse whitespace; blank input becomes ``None``."""
    if value is None:
        return None
    collapsed = " ".join(value.split())
    return collapsed or None


def _required(row: dict[str, str | None], column: str, path: Path, line: int) -> str:
    value = _text(row.get(column))
    if value is None:
        raise ShelfFormatError(f"{path}:{line}: required column {column!r} is empty")
    return value


def _identifier(row: dict[str, str | None], column: str, path: Path, line: int) -> int:
    value = _required(row, column, path, line)
    if not _ID_PATTERN.fullmatch(value):
        raise ShelfFormatError(
            f"{path}:{line}: {column!r} is not an integer id: {value!r}"
        )
    return int(value)


def _date(
    row: dict[str, str | None], column: str, path: Path, line: int
) -> date | None:
    value = _text(row.get(column))
    if value is None:
        return None
    if not _DATE_PATTERN.fullmatch(value):
        raise ShelfFormatError(
            f"{path}:{line}: {column!r} is not YYYY-MM-DD: {value!r}"
        )
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ShelfFormatError(
            f"{path}:{line}: {column!r} is not a valid date: {value!r}"
        ) from exc


def _writers(row: dict[str, str | None]) -> tuple[str, ...]:
    raw = row.get("writer") or ""
    return tuple(
        name for name in (" ".join(part.split()) for part in raw.split(",")) if name
    )


def _normalise(row: dict[str | None, str | None], path: Path, line: int) -> ShelfIssue:
    issue_number = _required(row, "issue_number", path, line).strip()
    start_year = _required(row, "volume_start_year", path, line)
    if not _YEAR_PATTERN.fullmatch(start_year):
        raise ShelfFormatError(
            f"{path}:{line}: 'volume_start_year' is not a four-digit year: {start_year!r}"
        )
    return ShelfIssue(
        issue_id=_identifier(row, "issue_id", path, line),
        volume_id=_identifier(row, "volume_id", path, line),
        issue_number=issue_number,
        publisher=_required(row, "publisher", path, line),
        volume_name=_required(row, "volume_name", path, line),
        volume_start_year=int(start_year),
        store_date=_date(row, "published_date", path, line),
        cover_date=_date(row, "cover_date", path, line),
        issue_name=_text(row.get("issue_name")),
        writers=_writers(row),
    )


def read_shelf(path: Path) -> ShelfBatch:
    """Read and normalise a ComicLib export from ``path``."""
    issues: list[ShelfIssue] = []
    seen: set[int] = set()
    rows_read = 0
    duplicates = 0
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames or []
        missing = [column for column in REQUIRED_COLUMNS if column not in header]
        if missing:
            raise ShelfFormatError(
                f"{path}: missing required columns: {', '.join(missing)}"
            )
        for row in reader:
            rows_read += 1
            issue = _normalise(row, path, reader.line_num)
            if issue.issue_id in seen:
                duplicates += 1
                continue
            seen.add(issue.issue_id)
            issues.append(issue)
    return ShelfBatch(tuple(issues), rows_read, duplicates)


def write_shelf(issues: Iterable[ShelfIssue], path: Path) -> None:
    """Write normalised issues as JSON Lines, LF terminated, in the given order."""
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for issue in issues:
            handle.write(
                json.dumps(issue.to_record(), ensure_ascii=False, separators=(",", ":"))
            )
            handle.write("\n")


def read_shelf_jsonl(path: Path) -> tuple[ShelfIssue, ...]:
    """Read the JSON Lines written by :func:`write_shelf`."""
    issues: list[ShelfIssue] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            record = json.loads(line)
            issues.append(
                ShelfIssue(
                    issue_id=record["issue_id"],
                    volume_id=record["volume_id"],
                    issue_number=record["issue_number"],
                    publisher=record["publisher"],
                    volume_name=record["volume_name"],
                    volume_start_year=record["volume_start_year"],
                    store_date=_date_from_json(record["store_date"]),
                    cover_date=_date_from_json(record["cover_date"]),
                    issue_name=record["issue_name"],
                    writers=tuple(record["writers"]),
                )
            )
    return tuple(issues)


def _date_from_json(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m longbox.ingest.comiclib",
        description="Normalise a ComicLib issue export into JSON Lines.",
    )
    parser.add_argument("--input", required=True, type=Path, help="ComicLib CSV export")
    parser.add_argument(
        "--output", required=True, type=Path, help="JSON Lines output path"
    )
    args = parser.parse_args(argv)

    try:
        batch = read_shelf(args.input)
    except (OSError, ShelfFormatError) as exc:
        print(exc, file=sys.stderr)
        return 2

    write_shelf(batch.issues, args.output)
    summary = {
        "rows_read": batch.rows_read,
        "rows_written": len(batch.issues),
        "duplicates_dropped": batch.duplicates_dropped,
    }
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
