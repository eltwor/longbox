"""D226: give Kendra Saunders her page, and put the word "Hawkgirl" on it.

The owner reported `#/issues/3898610` (JLA 2007 #4): "this 'Hawkgirl' credit lists to
Hawkiglr by name of Shiera Sanders Hall, but it shouldve been Kendra Saunders". They are
two women, and GCD files five rows of one and six of the other under one word. Measured
live 2026-12-10 before this milestone:

  gcd 5418   "Hawkgirl | Shiera Sanders Hall" (1940)  canonical 33036368, **ComicVine's
                                                     6903** (81 appearances, every one on
                                                     a 2000-or-later GCD issue), 108 issues
  gcd 7227   "Shiera Sanders | Hawkgirl"              canonical 33087573, folded to 33089180
  gcd 53612  "Hawkgirl | DC, Shiera Sanders"          canonical 33058944, folded to 33087573
  gcd 53614  "Shiera Sanders | DC, Hawkgirl"          canonical 33089180, folded to 33087573
  gcd 45859  "Hawkgirl | Shiera Hall"                 canonical 33062702
  gcd 45855  "Shiera Hall | Hawkgirl"                 no canonical row at all
  gcd 12311  "Hawkgirl | Kendra Saunders" (1999)      **no canonical row at all**
  gcd 14159  "Kendra Saunders | Hawkgirl"             no canonical row at all

So the pill the owner clicked printed Shiera's disambiguation on a Kendra story, Shiera
was three pages, and Kendra had no page. The files now say what the dump already knows
(`db/character_crosswalk_overrides.yaml` cv 6903 -> gcd 12311; `db/character_overrides.yaml`
`stand_alone` 5418 and 12311, five `merge` folds onto 5418, one `never_merge` floor,
`cv_link` 12311 -> 6903, and the `text:` pins "hawkgirl"/"kendra saunders"/"kendra").

Two of the steps those entries need are not a command, which is why this script exists:

  1. **The row.** gcd 12311 carries no `gcd_story_character` row, so no structured credit
     can create its canonical row — D142's materialise step is the mechanism, and it runs
     inside the rebuild. Here it runs for the one row the D226 entries name, in D142's own
     SQL. (A rebuild would also create gcd 4437, because `named_gcd_ids` reads the `cv:`
     half of D176's `keep: cv:4437` as a GCD id; that is not D226's row and this script
     does not create it.)

  2. **The text.** The `text:` pins are read by `story_characters.sync`, which is the
     rebuild's step. It re-resolves every story's `characters` field through them and
     rewrites `issue_story_character` by diff — a second run writes nothing.

The rest is the two commands the block names, and this script does not repeat them:

    python -m longbox.character_merge --apply        # the folds and the two anchors
    python -m longbox.comicvine.credits --merge-only  # the crosswalk pin, the cv_link, the
                                                     # 81 appearances, the stats
    (run that last one twice: the first run cannot put cv 6903 on Kendra's row while
    33036368 still holds it, and D175's report records the same two-pass shape)

    python scripts/d226_kendra.py             # dry run: before, a rolled-back apply, after
    python scripts/d226_kendra.py --apply     # the two writes, committed

Then the page counts: `character_issue` is folded from the story text *inside the
rebuild*, so Kendra's own text rows reach her page and Shiera's leave it at the next
`python -m longbox.characters` — this script re-keys `issue_story_character`, it does not
re-fold appearances. That is stated in `reports/D226.md` as the open residue.

Local only: neither write calls ComicVine, so `cv.request_log` must not move.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

import psycopg
from dotenv import load_dotenv
from longbox import story_characters

#: The GCD row the milestone names — "Hawkgirl | Kendra Saunders" (1999).
KENDRA_GCD = 12311

#: The rows the report measures, so the dry run and the apply print the same thing.
FAMILY_GCD = (5418, 7227, 53612, 53614, 45855, 45859, 12311, 14159, 59402, 5982, 63525)

#: ComicVine's Hawkgirl, the bucket that has to end up on Kendra's page.
HAWKGIRL_CV = 6903

#: D142's materialise, for one row: the dump's own character row becomes a canonical one.
MATERIALISE_SQL = """
insert into canonical_character
    (gcd_character_id, name, disambiguation, year_first_published, language_id)
select g.id, coalesce(g.name, ''),
       nullif(coalesce(g.disambiguation, ''), ''),
       g.year_first_published::int, g.language_id
from gcd.gcd_character g
where g.id = %s
  and coalesce(g.deleted, 0) = 0
  and not exists (
      select 1 from canonical_character cc where cc.gcd_character_id = g.id
  )
on conflict (gcd_character_id) do nothing
"""

STATE_SQL = [("family", """
select g.id, g.name, g.disambiguation, cc.id, cc.cv_character_id, m.canonical_id, m.method
from gcd.gcd_character g
left join canonical_character cc on cc.gcd_character_id = g.id
left join character_member m on m.gcd_character_id = g.id
where g.id = any(%s)
order by g.id
"""), ("pages", """
select cc.id, cc.name, cc.disambiguation, cc.cv_character_id, cc.gcd_character_id,
       count(v.*) as catalog,
       count(*) filter (where v.on_shelf) as shelf,
       count(*) filter (where v.read) as reads
from canonical_character cc
left join v_character_issue v on v.canonical_id = cc.id
where cc.cv_character_id = %s or cc.gcd_character_id = any(%s)
group by 1, 2, 3, 4, 5
order by catalog desc, cc.id
"""), ("text", """
select canonical_character_id, count(*)
from issue_story_character
where name ilike '%%hawkgirl%%' or name ilike '%%kendra%%' or name ilike '%%shiera%%'
group by 1
order by 2 desc
""")]


def measure(cur: psycopg.Cursor, label: str) -> None:
    print(f"\n===== {label} =====")
    cur.execute(STATE_SQL[0][1], (list(FAMILY_GCD),))
    print("gcd | name | disambiguation | canonical | cv | member -> | method")
    for row in cur.fetchall():
        print("  ", row)
    cur.execute(STATE_SQL[1][1], (HAWKGIRL_CV, list(FAMILY_GCD)))
    print("page | name | disambiguation | cv | gcd | catalog / shelf / read")
    for row in cur.fetchall():
        print("  ", row)
    cur.execute(STATE_SQL[2][1])
    print("story-text rows by canonical:", cur.fetchall())
    cur.execute(
        "select count(*) from issue_story_character"
        " where name ilike '%kendra%' and canonical_character_id = 33086671"
    )
    print("done-check: '%kendra%' rows on 33086671 =", cur.fetchone()[0])
    cur.execute("select count(*), coalesce(max(id), 0) from cv.request_log")
    print("cv.request_log (count, max id):", cur.fetchone())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="D226: Kendra Saunders's page.")
    parser.add_argument("--apply", action="store_true", help="commit; the default rolls back")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        conn.autocommit = False
        with conn.cursor() as cur:
            measure(cur, "before")
            cur.execute(MATERIALISE_SQL, (KENDRA_GCD,))
            created = cur.rowcount
            cur.execute(
                "select id, name, disambiguation from canonical_character"
                " where gcd_character_id = %s",
                (KENDRA_GCD,),
            )
            print(f"\nmaterialise: created {created} row(s) ->", cur.fetchall())
            text = story_characters.sync(conn, cur)
            print("story text:", json.dumps(text, sort_keys=True))
            measure(cur, "after (this script's two writes)")
        if args.apply:
            conn.commit()
            print("\ncommitted.")
        else:
            conn.rollback()
            print("\nrolled back; nothing written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
