"""The owner's pen for an edition's kind: `db/edition_kind_overrides.yaml` to a table.

D12 derives the kind first; an override wins where it names one."""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OVERRIDES = ROOT / "db" / "edition_kind_overrides.yaml"

#: The words a badge may carry, in the same vocabulary the table's CHECK uses.
KINDS = (
    "omnibus",
    "compendium",
    "trade",
    "single",
    "hardcover",
    "paperback",
    "squarebound",
    "stapled",
)

#: How many candidates `--find` prints before it stops being a list and starts being
#: a catalogue.
FIND_LIMIT = 12


@dataclass(frozen=True, slots=True)
class Override:
    gcd_issue_id: int
    kind: str
    note: str


@dataclass(frozen=True, slots=True)
class Resolved:
    """One override, once the GCD id has found its edition row."""

    edition_id: int
    gcd_issue_id: int
    kind: str
    note: str
    display_title: str
    derived: str | None


def load_overrides(path: Path) -> list[Override]:
    """Read the yaml. A missing file is an empty pen, never an error.

    A malformed entry is an error and names itself: a silent skip would leave the
    owner believing a book was corrected when it was not.
    """
    if not path.exists():
        return []

    import yaml

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    unknown = set(raw) - {"overrides"}
    if unknown:
        raise ValueError(f"{path.name}: unknown sections {sorted(unknown)}")

    entries: list[Override] = []
    for index, entry in enumerate(raw.get("overrides") or [], start=1):
        if not isinstance(entry, dict) or "edition" not in entry or "kind" not in entry:
            raise ValueError(f"{path.name}: entry {index} needs edition and kind")
        kind = str(entry["kind"]).strip().lower()
        if kind not in KINDS:
            raise ValueError(
                f"{path.name}: entry {index} kind {kind!r} is not one of {list(KINDS)}"
            )
        entries.append(
            Override(
                gcd_issue_id=_parse_ref(entry["edition"]),
                kind=kind,
                note=str(entry.get("note", "")).strip(),
            )
        )
    seen: set[int] = set()
    for entry in entries:
        if entry.gcd_issue_id in seen:
            raise ValueError(f"{path.name}: gcd:{entry.gcd_issue_id} is named twice")
        seen.add(entry.gcd_issue_id)
    return entries


def _parse_ref(value: object) -> int:
    """`gcd:123456`, or a bare integer read as a GCD issue id."""
    text = str(value).strip()
    if ":" in text:
        kind, _, number = text.partition(":")
        if kind.strip().lower() != "gcd":
            raise ValueError(f"{value!r} is not a gcd: reference")
        text = number
    try:
        return int(text)
    except ValueError as error:
        raise ValueError(f"{value!r} is not a GCD issue id") from error


def resolve(conn: psycopg.Connection, entries: list[Override]) -> tuple[list[Resolved], list[int]]:
    """Find the edition row each override names, and the ids that name nothing.

    An unresolvable entry is reported and not written: a row pointing at a missing
    edition would be a foreign-key failure at commit time, which is a worse way to
    learn that a book was rebuilt.
    """
    if not entries:
        return [], []
    wanted = [entry.gcd_issue_id for entry in entries]
    with conn.cursor() as cur:
        cur.execute(
            "select e.gcd_issue_id, e.id, v.display_title, v.kind"
            " from canonical_edition e"
            " join v_edition v on v.edition_id = e.id"
            " where e.gcd_issue_id = any(%s)",
            (wanted,),
        )
        found = {row[0]: row for row in cur.fetchall()}
    resolved: list[Resolved] = []
    missing: list[int] = []
    for entry in entries:
        row = found.get(entry.gcd_issue_id)
        if row is None:
            missing.append(entry.gcd_issue_id)
            continue
        resolved.append(
            Resolved(
                edition_id=row[1],
                gcd_issue_id=entry.gcd_issue_id,
                kind=entry.kind,
                note=entry.note,
                display_title=row[2],
                derived=row[3],
            )
        )
    return resolved, missing


def apply_overrides(conn: psycopg.Connection, rows: list[Resolved]) -> dict[str, int]:
    """Make the table equal the file: upsert what it names, delete what it does not."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("select canonical_edition_id from edition_kind_override")
        existing = {row[0] for row in cur.fetchall()}
        for row in rows:
            cur.execute(
                "insert into edition_kind_override (canonical_edition_id, kind, note)"
                " values (%s, %s, %s)"
                " on conflict (canonical_edition_id) do update set"
                " kind = excluded.kind, note = excluded.note, updated_at = now()",
                (row.edition_id, row.kind, row.note),
            )
        keep = [row.edition_id for row in rows]
        cur.execute(
            "delete from edition_kind_override"
            " where not (canonical_edition_id = any(%s))",
            (keep,),
        )
        cur.execute("select count(*) from edition_kind_override")
        total = cur.fetchone()[0]
    return {
        "written": len(rows),
        "removed": len(existing - set(keep)),
        "total": total,
    }


def find(conn: psycopg.Connection, text: str) -> list[dict[str, object]]:
    """Candidates for a title: the id to paste, and what the derivation says now."""
    with conn.cursor() as cur:
        cur.execute(
            "select e.gcd_issue_id, e.id, v.display_title, v.kind, v.format,"
            "       v.pages, e.is_collection"
            " from canonical_edition e"
            " join v_edition v on v.edition_id = e.id"
            " where lower(v.display_title) like '%%' || lower(%s) || '%%'"
            " order by lower(v.display_title), e.id"
            " limit %s",
            (text, FIND_LIMIT),
        )
        return [
            {
                "edition": f"gcd:{row[0]}",
                "display_title": row[2],
                "kind": row[3],
                "binding": row[4],
                "pages": row[5],
                "collection": row[6],
            }
            for row in cur.fetchall()
        ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Load the owner's edition-kind overrides into the database."
    )
    parser.add_argument("--apply", action="store_true", help="commit; the default is a dry run")
    parser.add_argument("--overrides", type=Path, default=DEFAULT_OVERRIDES)
    parser.add_argument(
        "--find",
        metavar="TEXT",
        help="print the editions whose title contains TEXT, with the id to paste",
    )
    parser.add_argument("--quiet", action="store_true", help="no JSON summary")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        if args.find:
            payload = {"mode": "find", "query": args.find, "results": find(conn, args.find)}
            if not args.quiet:
                print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))
            return 0

        entries = load_overrides(args.overrides)
        rows, missing = resolve(conn, entries)
        result = {"written": 0, "removed": 0, "total": 0}
        if args.apply:
            result = apply_overrides(conn, rows)
        payload = {
            "mode": "apply" if args.apply else "dry-run",
            "overrides": len(entries),
            "resolved": [
                {
                    "edition": f"gcd:{row.gcd_issue_id}",
                    "display_title": row.display_title,
                    "derived": row.derived,
                    "kind": row.kind,
                    "note": row.note,
                }
                for row in rows
            ],
            "unresolved": [f"gcd:{item}" for item in missing],
            **result,
        }
        if not args.quiet:
            print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
