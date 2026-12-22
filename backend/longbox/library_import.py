"""One-off import of the library.json user-state snapshot.

The file is read, never written. `ignored`, `ongoing`, `nextRelease` and any
`editions` field are deliberately not imported: they are not user-state
entities for this milestone, and `ignored` marks volumes that are not on the
shelf at all.

Run: python -m longbox.library_import --file C:\\path\\to\\library.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from longbox import character_stats
from longbox.canonical import sync_canonical

ROOT = Path(__file__).resolve().parents[2]


@dataclass
class ImportReport:
    read_marks: int = 0
    read_issues_created: int = 0
    series_created: int = 0
    reading: int = 0
    tags: int = 0
    favourite_series: int = 0
    favourite_creators: int = 0
    ignored_volumes_skipped: int = 0
    ongoing_flags_skipped: int = 0
    next_release_skipped: int = 0


def _ensure_series(cur: psycopg.Cursor, cv_volume_id: int) -> tuple[int, bool]:
    cur.execute(
        "select id from canonical_series where cv_volume_id = %s", (cv_volume_id,)
    )
    row = cur.fetchone()
    if row is not None:
        return row[0], False
    cur.execute(
        "insert into canonical_series (cv_volume_id) values (%s) returning id",
        (cv_volume_id,),
    )
    return cur.fetchone()[0], True


def _ensure_issue(cur: psycopg.Cursor, cv_issue_id: int) -> tuple[int, bool]:
    """The read's own canonical row, with its series from the volume it came from.

    D200: the import knows only a ComicVine issue id, and the series is not left to
    the crosswalk — an issue newer than the GCD dump never gets one, and the library
    counts a shelf by `canonical_series_id`. The subselect answers "which series is
    this issue's volume?", which is `null` only when the volume was never paired.
    """
    cur.execute("select id from canonical_issue where cv_issue_id = %s", (cv_issue_id,))
    row = cur.fetchone()
    if row is not None:
        return row[0], False
    cur.execute(
        """
        insert into canonical_issue (cv_issue_id, canonical_series_id)
        values (
            %s,
            (
                select cs.id
                from cv.issue i
                join canonical_series cs on cs.cv_volume_id = i.cv_volume_id
                where i.cv_issue_id = %s
            )
        )
        returning id
        """,
        (cv_issue_id, cv_issue_id),
    )
    return cur.fetchone()[0], True


def _ensure_creator(cur: psycopg.Cursor, cv_creator_id: int) -> tuple[int, bool]:
    cur.execute(
        "select id from canonical_creator where cv_creator_id = %s", (cv_creator_id,)
    )
    row = cur.fetchone()
    if row is not None:
        return row[0], False
    cur.execute(
        "insert into canonical_creator (cv_creator_id) values (%s) returning id",
        (cv_creator_id,),
    )
    return cur.fetchone()[0], True


def _normalise_tags(tags: list[str]) -> list[str]:
    return sorted({tag.strip() for tag in tags if tag.strip()})


def import_library(conn: psycopg.Connection, path: Path) -> ImportReport:
    data = json.loads(path.read_text(encoding="utf-8"))
    volumes = data.get("volumes") or {}
    issues = data.get("issues") or {}
    favourites = data.get("favourites") or {}
    report = ImportReport()

    sync_canonical(conn)

    with conn.transaction(), conn.cursor() as cur:
        for key, state in issues.items():
            read_at = date.fromisoformat(state["readAt"])
            issue_id, created = _ensure_issue(cur, int(key))
            report.read_issues_created += int(created)
            cur.execute(
                "insert into user_issue_read (canonical_issue_id, read_at) "
                "values (%s, %s) on conflict (canonical_issue_id) do nothing",
                (issue_id, read_at),
            )
            report.read_marks += cur.rowcount

        for key, state in volumes.items():
            if state.get("ignored"):
                report.ignored_volumes_skipped += 1
                continue
            if state.get("ongoing"):
                report.ongoing_flags_skipped += 1
            if state.get("nextRelease"):
                report.next_release_skipped += 1
            tags = _normalise_tags(state.get("tags") or [])
            reading = bool(state.get("reading"))
            if not tags and not reading:
                continue
            series_id, created = _ensure_series(cur, int(key))
            report.series_created += int(created)
            if reading:
                cur.execute(
                    "insert into user_series_reading (canonical_series_id) "
                    "values (%s) on conflict (canonical_series_id) do nothing",
                    (series_id,),
                )
                report.reading += cur.rowcount
            for tag in tags:
                cur.execute(
                    "insert into user_series_tag (canonical_series_id, tag) "
                    "values (%s, %s) on conflict do nothing",
                    (series_id, tag),
                )
                report.tags += cur.rowcount

        for cv_volume_id in favourites.get("volumes") or []:
            series_id, created = _ensure_series(cur, int(cv_volume_id))
            report.series_created += int(created)
            cur.execute(
                "insert into user_series_favourite (canonical_series_id) "
                "values (%s) on conflict (canonical_series_id) do nothing",
                (series_id,),
            )
            report.favourite_series += cur.rowcount

        for cv_creator_id in favourites.get("creators") or []:
            creator_id, _ = _ensure_creator(cur, int(cv_creator_id))
            cur.execute(
                "insert into user_creator_favourite (canonical_creator_id) "
                "values (%s) on conflict (canonical_creator_id) do nothing",
                (creator_id,),
            )
            report.favourite_creators += cur.rowcount

    # D53: an import is thousands of read marks, so the stats are rebuilt once at the
    # end rather than refreshed per mark. Nothing reads this table mid-import.
    character_stats.recompute(conn, dry_run=False, measure=False)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import the user-state snapshot.")
    parser.add_argument("--file", required=True, type=Path)
    args = parser.parse_args(argv)
    if not args.file.exists():
        print(f"missing snapshot: {args.file}", file=sys.stderr)
        return 2
    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    with psycopg.connect(url) as conn:
        report = import_library(conn, args.file)
    print(json.dumps(asdict(report), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
