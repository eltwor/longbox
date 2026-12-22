"""D226c: bring the android Red Tornado and Kathy Sutton back, and only their rows.

The owner's report on `#/issues/3450` and `#/issues/3898610` is one sentence: every issue
page prints one pill per person. The D226b rebuild broke it twice, and both breaks are
data, not display:

  * **the android Red Tornado.** gcd 36274 "Red Tornado | androïde" had no structured
    credit, no member row and no story row of its own, so the rebuild's prune removed
    canonical 33060880 — correctly, by its own rule. With the row gone the word "red
    tornado" re-derived onto gcd 10677 "The Red Tornado | Ma Hunkel", a 1940 woman, and
    `GET /characters/33071412` read **110 catalog / 84 read**: the android's 34
    text-named issues (1979-2025) and ComicVine's 76.

  * **Kathy Sutton.** The word fell through the trailing-word fallback to gcd 40976
    "Kathy Carter | The teen-age tornado" (a different woman), while ComicVine's 33254
    became a canonical row of its own (39250209) because neither of her own filings —
    gcd 33140 "Kathy Sutton | Red Tornado's wife" (1973) and 70065, the French
    duplicate — had a canonical row to pair with. `#/issues/3898610` printed her twice.

The files now say what the dump already knows (`db/character_overrides.yaml`: `stand_alone`
gcd 36274 and gcd 33140, `cv_link` 36274 -> cv 1688 and 33140 -> cv 33254, and the `text:`
pins "red tornado" / "kathy sutton"; `db/character_crosswalk_overrides.yaml`: cv 1688 ->
gcd 36274 and cv 33254 -> gcd 33140). Three of the steps those entries need are not a
command, which is why this script exists:

  1. **The rows.** Neither gcd row carries a `gcd_story_character` credit, so no
     structured credit can create its canonical row; D142's materialise step is the
     mechanism and it runs inside the rebuild. Here it runs for the two rows the entries
     name, in D142's own SQL. (A rebuild would also create gcd 4437 — `named_gcd_ids`
     reads the `cv:` half of D176's `keep: cv:4437` as a GCD id — which is not D226c's.)

  2. **The text.** The pins are read by `story_characters.sync`, the rebuild's step: it
     re-resolves every story's `characters` field through them and rewrites
     `issue_story_character` by diff, so a second run writes nothing.

  3. **The appearances.** `character_issue` is folded from the story text *inside* the
     rebuild, so on its own step 2 moves the words and leaves the pages where they were
     (D226's stated residue). This block may not run the rebuild — D226b's prune is what
     it is repairing — so the fold is done here for exactly the rows the two words moved:
     the affected issues, the affected canonicals, `source = 'gcd'`, and never a row a
     structured credit also supports.

The rest is the two commands the block names, and this script does not repeat them:

    python -m longbox.character_merge --apply        # the stand_alone memberships
    python -m longbox.comicvine.credits --merge-only  # the crosswalk pins and cv_link,
                                                     # the re-projection, the stats
    (run that last one twice: the first run cannot put cv 1688 on the android's row
     while gcd 10677's canonical still holds it — D175/D226's two-pass shape)

    python scripts/d226c_red_tornado.py             # dry run: before, a rolled-back
                                                    # apply, after
    python scripts/d226c_red_tornado.py --apply     # the writes, committed

Local only: no write here calls ComicVine, so `cv.request_log` must not move.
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
from longbox import character_stats, story_characters

#: The two GCD rows the milestone names — the android's, and Red Tornado's wife's.
ANDROID_GCD = 36274
KATHY_GCD = 33140

#: Their filings and the two rows the words used to land on, so the dry run and the
#: apply print the same family either side of the write.
FAMILY_GCD = (6051, 32625, 36274, 19606, 10677, 72447, 40976, 33140, 70065)

#: The two words whose story rows move, and the canonicals that hold them today.
WORDS = ("Red Tornado", "Kathy Sutton")
OLD_CANONICALS = (33041679, 33075898)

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

STATE_SQL = [
    (
        "family",
        """
select g.id, g.name, g.disambiguation, cc.id, cc.cv_character_id,
       m.canonical_id, m.method
from gcd.gcd_character g
left join canonical_character cc on cc.gcd_character_id = g.id
left join character_member m on m.gcd_character_id = g.id
where g.id = any(%s)
order by g.id
""",
    ),
    (
        "pages",
        """
select cc.id, cc.name, cc.disambiguation, cc.cv_character_id, cc.gcd_character_id,
       st.catalog_issues, st.owned_issues, st.read_issues,
       (select count(*) from character_issue chi
         where chi.canonical_character_id = cc.id) as ci_rows
from canonical_character cc
left join character_stats st on st.canonical_id = cc.id
where cc.id = any(%s)
order by st.catalog_issues desc nulls last, cc.id
""",
    ),
    (
        "text",
        """
select s.name, s.canonical_character_id, count(*) as rows
from issue_story_character s
where lower(s.name) in ('red tornado', 'kathy sutton')
group by 1, 2
order by 3 desc
""",
    ),
    (
        "word pages",
        """
select g.id, g.name, g.disambiguation, cc.id, cc.name,
       (select count(*) from issue_story_character s
         where s.name = g.name and s.canonical_character_id = cc.id) as text_rows
from gcd.gcd_character g
left join canonical_character cc on cc.gcd_character_id = g.id
where g.id = any(%s)
order by g.id
""",
    ),
]


def measure(cur: psycopg.Cursor, label: str, canonicals: list[int]) -> None:
    print(f"\n===== {label} =====")
    cur.execute(STATE_SQL[0][1], (list(FAMILY_GCD),))
    print("gcd | name | disambiguation | canonical | cv | member -> | method")
    for row in cur.fetchall():
        print("  ", row)
    cur.execute(STATE_SQL[1][1], (canonicals,))
    print("page | name | disambiguation | cv | gcd | catalog / shelf / read | ci rows")
    for row in cur.fetchall():
        print("  ", row)
    cur.execute(STATE_SQL[2][1])
    print("story text rows, by canonical:", cur.fetchall())
    cur.execute(STATE_SQL[3][1], (list(FAMILY_GCD),))
    print("the word's pages (gcd | name | dis | canonical | page name | text rows)")
    for row in cur.fetchall():
        print("  ", row)
    cur.execute("select count(*), coalesce(max(id), 0) from cv.request_log")
    print("cv.request_log (count, max id):", cur.fetchone())


def _new_canonicals(cur: psycopg.Cursor) -> dict[int, int]:
    """`{gcd id: the canonical row it now has}`, for the two rows this block names."""
    cur.execute(
        "select gcd_character_id, id from canonical_character"
        " where gcd_character_id = any(%s)",
        ([ANDROID_GCD, KATHY_GCD],),
    )
    return {int(gcd): int(cid) for gcd, cid in cur.fetchall()}


#: The text's own pairs for the canonicals the words now name, in the rebuild's shape:
#: one row per (character, issue), with the story count and the most prominent story.
TEXT_PAIRS_SQL = """
create temporary table _d226c_text as
select s.canonical_character_id,
       s.gcd_issue_id,
       count(distinct s.story_id)::int as story_count,
       (array_agg(s.role order by s.story_id))[1] as role,
       (array_agg(s.story_id order by s.story_id))[1] as story_id,
       (array_agg(s.story_type order by s.story_id))[1] as story_type
from issue_story_character s
where s.canonical_character_id = any(%s)
  and s.gcd_issue_id = any(%s)
group by 1, 2
"""

#: The issues either side of the move: the ones the words sit on now, and the ones the
#: rows they used to earn sit on.
AFFECTED_ISSUES_SQL = """
create temporary table _d226c_issues as
select distinct gcd_issue_id from issue_story_character
 where canonical_character_id = any(%s)
union
select distinct gcd_issue_id from character_issue
 where canonical_character_id = any(%s)
"""

#: A text row goes only when the text no longer names the pair — and never when a
#: structured credit of the same GCD row supports that issue, because that credit is
#: not the text's to move.
CLEAR_SQL = """
delete from character_issue ci
where ci.source = 'gcd'
  and ci.canonical_character_id = any(%s)
  and ci.gcd_issue_id in (select gcd_issue_id from _d226c_issues)
  and not exists (
      select 1 from _d226c_text t
      where t.canonical_character_id = ci.canonical_character_id
        and t.gcd_issue_id = ci.gcd_issue_id
  )
  and not exists (
      select 1
      from gcd.gcd_story_character sc
      join gcd.gcd_story st on st.id = sc.story_id
      join canonical_character cc on cc.id = ci.canonical_character_id
      where sc.character_id = cc.gcd_character_id
        and st.issue_id = ci.gcd_issue_id
  )
"""

#: And the pairs the text now names, added where nothing already holds them. A pair a
#: structured credit already writes keeps its own row (and its own `basis`), so the one
#: reading cannot overwrite the other.
FILL_SQL = """
insert into character_issue
    (canonical_character_id, gcd_issue_id, source, story_count, basis, role,
     story_id, story_type)
select t.canonical_character_id, t.gcd_issue_id, 'gcd', t.story_count, 'text',
       t.role, t.story_id, t.story_type
from _d226c_text t
where not exists (
    select 1 from character_issue ci
    where ci.canonical_character_id = t.canonical_character_id
      and ci.gcd_issue_id = t.gcd_issue_id
)
"""

#: A row that has lost every appearance keeps a count the view no longer answers for;
#: `refresh_characters` only ever sets rows, so the zero is written here.
ZERO_SQL = """
update character_stats s
   set catalog_issues = 0, owned_issues = 0, read_issues = 0, updated_at = now()
 where s.canonical_id = any(%s)
   and not exists (
       select 1 from v_character_issue v where v.canonical_id = s.canonical_id
   )
"""


def reproject(cur: psycopg.Cursor, canonicals: list[int]) -> dict[str, int]:
    """Move the two words' text rows into `character_issue`, for those rows only."""
    cur.execute(AFFECTED_ISSUES_SQL, (canonicals, canonicals))
    cur.execute("select count(*) from _d226c_issues")
    issues = cur.fetchone()[0]
    cur.execute(
        "select array_agg(gcd_issue_id) from _d226c_issues",
    )
    issue_ids = cur.fetchone()[0] or []
    cur.execute(TEXT_PAIRS_SQL, (canonicals, issue_ids))
    cur.execute(CLEAR_SQL, (canonicals,))
    cleared = cur.rowcount
    cur.execute(FILL_SQL)
    filled = cur.rowcount
    cur.execute(ZERO_SQL, (canonicals,))
    zeroed = cur.rowcount
    character_stats.refresh_characters(cur.connection, canonicals)
    cur.execute("drop table if exists _d226c_text")
    cur.execute("drop table if exists _d226c_issues")
    return {
        "issues_in_scope": issues,
        "rows_cleared": cleared,
        "rows_written": filled,
        "stats_zeroed": zeroed,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="D226c: the android Red Tornado's and Kathy Sutton's rows."
    )
    parser.add_argument(
        "--apply", action="store_true", help="commit; the default rolls back"
    )
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        conn.autocommit = False
        with conn.cursor() as cur:
            before = _new_canonicals(cur)
            measure(cur, "before", sorted({*OLD_CANONICALS, *before.values()}))
            created = 0
            for gcd_id in (ANDROID_GCD, KATHY_GCD):
                cur.execute(MATERIALISE_SQL, (gcd_id,))
                created += cur.rowcount
            rows = _new_canonicals(cur)
            print(f"\nmaterialise: created {created} row(s) -> {sorted(rows.items())}")
            text = story_characters.sync(conn, cur)
            print("story text:", json.dumps(text, sort_keys=True))
            canonicals = sorted({*OLD_CANONICALS, *rows.values()})
            print(
                "re-projection:",
                json.dumps(reproject(cur, canonicals), sort_keys=True),
            )
            measure(cur, "after (this script's writes)", canonicals)
        if args.apply:
            conn.commit()
            print("\ncommitted.")
        else:
            conn.rollback()
            print("\nrolled back; nothing written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
