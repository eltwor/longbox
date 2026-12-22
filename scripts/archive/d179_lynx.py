"""D179: "Lynx" stops meaning Wildcat, and the two Wildcat pages become one.

The owner reported /characters/33070293 (Ted Grant) on 2026-11-28 because Batman: Legends of
the Dark Knight #122 was listed on it. The cause: GCD row 49098 is "Wildcat | DC, Ted Grant"
and carries a NON-official name detail "Lynx" (and "Chat Sauvage", which is French for
Wildcat), so the bare word "Lynx" in a story's cast answered that row — and one person hop
landed it on Ted Grant's page. Measured on live 2026-11-28: nine bare "Lynx" rows, all DC
books (Batman 467-469 "Shadow Box", Robin 2-5, Batman: Battle for the Cowl 3, LoDK 122).

The file gains three entries:

* `text: lynx -> gcd:76297`, DC's Lynx (Ling, canonical 33065676), which is where the
  bracketed "Lynx [Ling]" spelling already lands. Not the Marvel Lynx the driver's default
  named: every one of the nine rows is a DC book, and putting Robin's and Batman's Lynx on a
  Marvel character's page is the mistake D165 fixed in the other direction.
* `never_merge: keep gcd:76297 / member gcd:49098`, so the Wildcat row's "Lynx" alias can
  never fold the two together.
* `merge: keep gcd:7770 / member gcd:72349`, the owner's explicit 2026-11-28 call that the
  two Wildcat pages are one character. reports/D179.md states the conflict: gcd 72349's own
  row is named "Tom Bronson" (DC's Wildcat II, "Son of Ted Grant") even though its credits
  are Wildcat's — 52, JLA, Brave and the Bold, Kingdom Come, and 20 issues shared with
  Ted Grant's page.

One pass, because no ComicVine id moves.

    python scripts/d179_lynx.py            # dry run: before, a rolled-back apply, after
    python scripts/d179_lynx.py --apply    # the pass, committed, then the counts

No ComicVine call anywhere in this script, so `cv.request_log` must not move.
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
from longbox import character_stats
from longbox.characters import sync_characters

#: The pages this milestone touches or moves: the two Wildcat pages, the Wildcat row that
#: filed the "Lynx" alias, the Lynx page the word belongs on, and the Marvel Lynx it does not.
PAGES = (33070293, 33065177, 33078024, 33065676, 33090139)
#: Every GCD row whose membership can move.
ROWS = (7770, 72349, 49098, 49101, 65731, 65732, 12314, 12315, 12316, 76297, 76296)


def file_entries() -> dict[str, object]:
    """The three entries this milestone needs, read back from the committed file."""
    from longbox import character_merge

    entries = character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES)
    pins = {name: gcd for name, gcd, _note in entries.text}
    nevers = {(kind, gcd) for (kind, gcd), _member, _note in entries.never}
    if pins.get("lynx") != 76297:
        raise SystemExit(f"the lynx pin is {pins.get('lynx')}, not gcd 76297")
    if (("gcd", 7770), 72349) not in {(k, mb) for k, mb, _n in entries.merge}:
        raise SystemExit("the Wildcat fold (keep gcd 7770 / member gcd 72349) is missing")
    if ("gcd", 76297) not in nevers:
        raise SystemExit("the lynx never_merge floor is missing")
    return {"text": "lynx -> gcd 76297", "merge": "gcd 7770 <- gcd 72349", "never": "76297 / 49098"}


def counts(conn: psycopg.Connection) -> dict[str, object]:
    with conn.cursor() as cur:
        cur.execute(
            """
            select cc.id, cc.gcd_character_id, cc.name, cc.disambiguation,
                   (select count(*) from v_character_issue vi
                     where vi.canonical_id = cc.id) catalog,
                   (select count(*) from v_character_issue vi
                     where vi.canonical_id = cc.id and vi.on_shelf) shelf,
                   (select count(*) from v_character_issue vi
                     where vi.canonical_id = cc.id and vi.read) read
            from canonical_character cc
            where cc.id = any(%s) or cc.gcd_character_id = any(%s)
            order by cc.id
            """,
            (list(PAGES), list(ROWS)),
        )
        pages = cur.fetchall()
        cur.execute(
            "select gcd_character_id, canonical_id, method from character_member"
            " where gcd_character_id = any(%s) order by 1",
            (list(ROWS),),
        )
        members = cur.fetchall()
        cur.execute(
            """
            select cc.id, cc.name, se.name, gi.number, lower(s.name)
            from issue_story_character s
            join canonical_character cc on cc.id = s.canonical_character_id
            join gcd.gcd_issue gi on gi.id = s.gcd_issue_id
            join gcd.gcd_series se on se.id = gi.series_id
            where lower(s.name) like '%%lynx%%' order by se.name, gi.number
            """
        )
        lynx_text = cur.fetchall()
        cur.execute(
            """
            select cc.id, lower(s.name), count(*), count(distinct s.gcd_issue_id)
            from issue_story_character s
            join canonical_character cc on cc.id = s.canonical_character_id
            where lower(s.name) like '%%wildcat%%' group by 1, 2 order by 1
            """
        )
        wildcat_text = cur.fetchall()
        cur.execute("select count(*) from character_stats")
        stats_total = cur.fetchone()[0]
        cur.execute("select count(*), max(id) from cv.request_log")
        log = cur.fetchone()
    return {
        "pages": pages,
        "members": members,
        "lynx_text": lynx_text,
        "wildcat_text": wildcat_text,
        "stats_total": stats_total,
        "request_log": log,
    }


def apply_pass(conn: psycopg.Connection) -> dict[str, object]:
    story = sync_characters(conn)
    drift = character_stats.drift(conn)
    return {
        "merge": story["merge"],
        "characters_removed": story["characters_removed"],
        "appearances_inserted": story["appearances_inserted"],
        "appearances_cleared": story["appearances_cleared"],
        "story_characters_inserted": story["story_characters_inserted"],
        "story_characters_cleared": story["story_characters_cleared"],
        "stats_rebuilt": story["stats_rebuilt"],
        "drift": {
            "characters": drift.characters,
            "missing": drift.missing,
            "extra": drift.extra,
            "changed": drift.changed,
            "persona_missing": drift.persona_missing,
            "persona_changed": drift.persona_changed,
        },
    }


def show(label: str, data: dict[str, object]) -> None:
    print(f"--- {label}")
    print("  pages (canonical, gcd, name, disambiguation, catalog, on shelf, read):")
    for row in data["pages"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  membership of the rows involved (gcd row -> canonical, method):")
    for row in data["members"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  story text that says lynx (canonical, name, series, number, entry):")
    for row in data["lynx_text"]:  # type: ignore[misc]
        print(f"    {row}")
    print("  story text that says wildcat (canonical, entry, rows, issues):")
    for row in data["wildcat_text"]:  # type: ignore[misc]
        print(f"    {row}")
    print(f"  stats rows {data['stats_total']}, cv.request_log {data['request_log']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="run the pass, committed")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    print("file entries:", file_entries())
    with psycopg.connect(url) as conn:
        show("before", counts(conn))
        if args.apply:
            with conn.transaction():
                print("pass:", apply_pass(conn))
            show("after (committed)", counts(conn))
        else:
            with conn.transaction(force_rollback=True):
                print("rolled-back pass:", apply_pass(conn))
                show("after (rolled back, still inside the transaction)", counts(conn))
            show("still before (nothing kept)", counts(conn))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
