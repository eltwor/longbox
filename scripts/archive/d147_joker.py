"""D147: the `text:` pin's dry run and apply for the Joker case.

The pin lives in `db/character_overrides.yaml` (`text:` -> joker -> gcd:33298) and is
read by `story_characters.sync`; `story_characters.word_family` is what makes one pin
cover "Joker" and "The Joker" both. This script only measures and, with `--apply`, runs
the sync that moves the rows; it writes nothing of its own.

    python scripts/d147_joker.py            # dry run: before, a rolled-back sync, after
    python scripts/d147_joker.py --apply    # the sync, committed, then the counts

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

#: The three rows the word "Joker" reached before the pin.
LEGO_GCD = 26109  # "Joker | LEGO" — the lowest id, which is what "Joker" answered
DC_GCD = 33298  # "Joker | secret identity unknown, Batman villain" — the survivor, cv 1702
STUB_GCD = 32472  # "Joker | DC" — five catalogue issues, no ComicVine id
JOKER_ROWS = (LEGO_GCD, DC_GCD, STUB_GCD)

#: Batman (1940), the volume the owner's report names.
BATMAN = 796

#: Every spelling the parsed text actually writes.
NAMES = ("Joker", "The Joker", "the Joker")


def counts(conn: psycopg.Connection) -> dict[str, object]:
    with conn.cursor() as cur:
        cur.execute(
            """
            select coalesce(s.canonical_character_id::text, 'unresolved') as who,
                   count(*),
                   count(distinct s.gcd_issue_id)
            from issue_story_character s
            where s.name = any(%s)
            group by 1 order by 2 desc
            """,
            (list(NAMES),),
        )
        story = cur.fetchall()
        cur.execute(
            """
            select cc.gcd_character_id, ci.source, ci.basis, count(*)
            from character_issue ci
            join canonical_character cc on cc.id = ci.canonical_character_id
            where cc.gcd_character_id = any(%s)
            group by 1, 2, 3 order by 1, 2, 3
            """,
            (list(JOKER_ROWS),),
        )
        pairs = cur.fetchall()
        # The owner's page: what /volumes/796's Characters section will draw.
        cur.execute(
            """
            select cc.id, cc.gcd_character_id, cc.name, cc.disambiguation,
                   count(distinct ch.gcd_issue_id)
            from character_issue ch
            join canonical_character cc on cc.id = ch.canonical_character_id
            join canonical_issue ci on ci.gcd_issue_id = ch.gcd_issue_id
            join canonical_series cs on cs.id = ci.canonical_series_id
            where cs.cv_volume_id = %s and cc.name ilike 'joker'
            group by 1, 2, 3, 4 order by 5 desc
            """,
            (BATMAN,),
        )
        cast = cur.fetchall()
        cur.execute("select count(*) from cv.request_log")
        log = cur.fetchone()[0]
    return {"story": story, "pairs": pairs, "cast": cast, "request_log": log}


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  issue_story_character naming " + " / ".join(f"'{name}'" for name in NAMES) + ":")
    for who, rows, issues in data["story"]:  # type: ignore[misc]
        print(f"    {who:<12} {rows:>4} rows  {issues:>4} issues")
    print("  character_issue (gcd id, source, basis, rows):")
    for gcd_id, source, basis, rows in data["pairs"]:  # type: ignore[misc]
        print(f"    {gcd_id:>6} {source:<10} {basis:<6} {rows:>5}")
    print(f"  volume {BATMAN}'s cast, Joker rows (canonical, gcd, name, disamb, issues):")
    for row in data["cast"]:  # type: ignore[misc]
        print(f"    {row}")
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
