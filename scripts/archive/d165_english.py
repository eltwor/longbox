"""D165: pin the three language-variant story-text words to the English rows.

D164's audit found three English words whose resolved row is a language variant of the
same person: "Superman [Clark Kent]" and "Superman [also appears as Clark Kent]" land on
gcd 5510, the German "Supermann" row, and "Green Lantern [Hal Jordan]" lands on gcd 6667,
the Spanish "Lanterna Verde" row. The pins name the resolver's own keys — the bracket
contents — because a composite spelling loads and then matches nothing (see `PINS`). The owner's decision (2026-11-28): pin to the English
rows. The foreign rows are not deleted — a German reprint series and a Spanish edition
have their own credits — they just stop absorbing the English words' story rows.

The pins live in `db/character_overrides.yaml` (`text:`), and this script is the D164
shape with the ComicVine half removed: there is no cv id to move and no crosswalk pair to
write, so the only pass is `characters.sync_characters`, which re-resolves the story text
through the pins and rebuilds `character_issue` in the same transaction. No ComicVine
call, so `cv.request_log` must not move (1623 / 66586 at the time of writing).

    python scripts/d165_english.py            # dry run: before, a rolled-back sync, after
    python scripts/d165_english.py --apply    # the sync, committed, then the counts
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

#: The words the owner pinned, the GCD row each must resolve to, and the canonical row
#: that GCD id is — checked against the database before anything runs.
#:
#: The block names the bracketed words ("superman [clark kent]", ...). `parse_story` turns
#: such a word into its bracket contents plus its plain part, and `resolve` only ever sees
#: those variants — so the pin that does the work is "clark kent", which covers both
#: "Superman [Clark Kent]" and "Superman [also appears as Clark Kent]". The first cut of
#: this file pinned the bracketed spellings, they loaded, and nothing moved.
PINS: dict[str, tuple[int, int]] = {
    "clark kent": (7321, 33061867),
    "hal jordan": (7530, 33089065),
}

#: The rows the before/after table watches: the two English rows and the two foreign ones.
WATCHED = (33061867, 33089065, 33070635, 33081865)


def file_pins() -> dict[str, int]:
    """The pins the committed file holds, and a check that each names the row it should."""
    pins = story_characters.text_pins()
    for word, (gcd, _canonical) in PINS.items():
        key = story_characters.normalise(word)
        if pins.get(key) != gcd:
            raise SystemExit(
                f"db/character_overrides.yaml pins '{word}' to {pins.get(key)}, not gcd {gcd}"
            )
    return pins


def counts(conn: psycopg.Connection) -> dict[str, object]:
    with conn.cursor() as cur:
        cur.execute(
            """
            select cc.id, cc.gcd_character_id, cc.name, cc.disambiguation,
                   cc.cv_character_id,
                   (select count(*) from character_issue ci
                     where ci.canonical_character_id = cc.id) as credits,
                   (select count(distinct r.canonical_issue_id)
                      from character_issue ci
                      join canonical_issue i on i.gcd_issue_id = ci.gcd_issue_id
                      join user_issue_read r on r.canonical_issue_id = i.id
                     where ci.canonical_character_id = cc.id) as read_issues
            from canonical_character cc
            where cc.id = any(%s)
            order by cc.id
            """,
            (list(WATCHED),),
        )
        rows = cur.fetchall()
        cur.execute(
            """
            select lower(s.name), coalesce(cc.id::text, 'unresolved'), cc.name,
                   cc.disambiguation, cc.gcd_character_id, count(*) as rows
            from issue_story_character s
            left join canonical_character cc on cc.id = s.canonical_character_id
            where lower(s.name) = any(%s)
            group by 1, 2, 3, 4, 5
            order by 1
            """,
            (list(PINS),),
        )
        story = cur.fetchall()
        cur.execute("select count(*), max(id) from cv.request_log")
        log = cur.fetchone()
    return {"rows": rows, "story": story, "request_log": log}


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  rows (canonical, gcd, name, disambiguation, cv, credits, read issues):")
    for row in data["rows"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  story text (word -> canonical, name, disambiguation, gcd, rows):")
    for row in data["story"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  cv.request_log (rows, max id): {data['request_log']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="run the sync, committed")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    print("text pins in the file:", {w: file_pins()[story_characters.normalise(w)] for w in PINS})
    with psycopg.connect(url) as conn:
        show("before", counts(conn))
        if args.apply:
            with conn.transaction():
                print("sync:", sync_characters(conn))
            show("after (committed)", counts(conn))
        else:
            with conn.transaction(force_rollback=True):
                print("rolled-back sync:", sync_characters(conn))
                show("after (rolled back, still inside the transaction)", counts(conn))
            show("still before (nothing kept)", counts(conn))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
