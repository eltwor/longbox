"""D143: the `text:` pin's dry run and apply for the Artemis case, on live.

The pin lives in `db/character_overrides.yaml` (`text:` -> artemis -> gcd:6004) and is
read by `story_characters.sync`. This script only measures and, with `--apply`, runs the
sync that moves the rows; it writes nothing of its own.

    python scripts/d143_artemis.py            # dry run: before, a rolled-back sync, after
    python scripts/d143_artemis.py --apply    # the sync, committed, then the counts

Local only: `sync_characters` makes no ComicVine call.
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
from longbox import story_characters
from longbox.characters import sync_characters

MARVEL_GCD = 5465  # "Artemis | Lindsey Stirling's Artemis" — the lowest id, the tie-break's pick
DC_GCD = 6004  # D107's DC persona, the row the owner means
MARVEL_CANONICAL = 33056501
DC_CANONICAL = 34292017


def counts(conn: psycopg.Connection) -> dict[str, object]:
    with conn.cursor() as cur:
        cur.execute(
            """
            select coalesce(s.canonical_character_id::text, 'unresolved') as who,
                   count(*),
                   count(distinct s.gcd_issue_id)
            from issue_story_character s
            where s.name = 'Artemis'
            group by 1 order by 2 desc
            """
        )
        story = cur.fetchall()
        cur.execute(
            """
            select cc.gcd_character_id, ci.source, count(*)
            from character_issue ci
            join canonical_character cc on cc.id = ci.canonical_character_id
            where cc.gcd_character_id = any(%s)
            group by 1, 2 order by 1, 2
            """,
            ([MARVEL_GCD, DC_GCD],),
        )
        pairs = cur.fetchall()
        cur.execute(
            """
            select count(*), count(distinct s.gcd_issue_id)
            from issue_story_character s
            join gcd.gcd_issue i on i.id = s.gcd_issue_id
            join gcd.gcd_series gs on gs.id = i.series_id
            join gcd.gcd_publisher gp on gp.id = gs.publisher_id
            where s.name = 'Artemis'
              and s.canonical_character_id = %s
              and gp.name = 'DC'
            """,
            (MARVEL_CANONICAL,),
        )
        dc_rows, dc_issues = cur.fetchone()
        cur.execute("select count(*) from cv.request_log")
        log = cur.fetchone()[0]
    return {
        "story": story,
        "pairs": pairs,
        "dc_on_marvel": (dc_rows, dc_issues),
        "request_log": log,
    }


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  issue_story_character naming 'Artemis', by canonical id:")
    for who, rows, issues in data["story"]:  # type: ignore[misc]
        print(f"    {who:<12} {rows:>4} rows  {issues:>4} issues")
    print("  character_issue (gcd id, source, rows):")
    for gcd_id, source, rows in data["pairs"]:  # type: ignore[misc]
        print(f"    {gcd_id:>6} {source:<10} {rows:>5}")
    rows, issues = data["dc_on_marvel"]  # type: ignore[misc]
    print(f"  DC-published rows printed on the Marvel persona: {rows} rows / {issues} issues")
    print(f"  cv.request_log: {data['request_log']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="run the sync, committed")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    print("pins:", story_characters.text_pins())
    with psycopg.connect(url) as conn:
        show("before", counts(conn))
        if args.apply:
            result = sync_characters(conn)
            print(
                "sync:",
                {
                    key: result[key]
                    for key in (
                        "story_text_pins",
                        "story_text_pins_skipped",
                        "story_characters_inserted",
                        "story_characters_cleared",
                        "appearances_inserted",
                        "appearances_cleared",
                    )
                },
            )
            show("after (committed)", counts(conn))
        else:
            with conn.transaction(force_rollback=True):
                result = sync_characters(conn)
                print(
                    "rolled-back sync:",
                    {
                        key: result[key]
                        for key in (
                            "story_text_pins",
                            "story_text_pins_skipped",
                            "story_characters_inserted",
                            "story_characters_cleared",
                            "appearances_inserted",
                            "appearances_cleared",
                        )
                    },
                )
                show("after (rolled back)", counts(conn))
            show("still before (nothing kept)", counts(conn))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
