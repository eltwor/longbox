"""Index character appearances from GCD story credits.

An appearance is a distinct (character, issue) pair, deduplicated across stories."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from longbox import character_stats, story_characters

ROOT = Path(__file__).resolve().parents[2]

#: D94: story content is an allow-list, and `story_characters` owns it. The blocklist
#: this replaced named four GCD types and let the rest through, so a promo from the
#: publisher and an in-house column counted as appearances.
_STORY_CONTENT_TYPES = list(story_characters.STORY_CONTENT_TYPES)

# `distinct` is not optional: story rows repeat, and 2,184,377 rows are only
# 2,179,557 (character, story) pairs. The role is carried so an issue can say how a
# character was billed; `distinct` over it can only add rows when the dump bills the
# same character twice in one story with two roles, which the fold below resolves.
PAIRS_SQL = """
select distinct sc.character_id, sc.story_id, sc.role_id
from gcd.gcd_story_character sc
where coalesce(sc.deleted, 0) = 0
"""

# One row per (character, issue, story), with the story's type and the GCD role.
#
# D68: a shelf issue's stories are read from their own `characters` text instead —
# except the ones with no text, which fall back to these rows.
#
# D94: either way the story has to be *content*, and the allow-list is
# `story_characters.STORY_CONTENT_TYPES` joined by name. The structured half used to
# take every type on a non-shelf issue — 275,775 of the shelf's own appearances were
# cover credits, promos, columns and ads — so a character's count included things no
# reader would call an appearance.
APPEARANCES_SQL = """
select p.character_id as gcd_character_id,
       st.issue_id as gcd_issue_id,
       p.story_id,
       st.type_id as story_type,
       p.role_id
from _character_pairs p
join gcd.gcd_story st on st.id = p.story_id
join gcd.gcd_story_type t on t.id = st.type_id
where coalesce(st.deleted, 0) = 0
  and st.issue_id is not null
  and t.name = any(%s)
  -- D110: a tribute page is not a story, so it is not an appearance either — the same
  -- rule `story_characters.STORIES_SQL` applies to the cast, kept here so a character's
  -- count and the page's list cannot disagree.
  and coalesce(st.notes, '') !~* %s
  and (
      -- The catalogue: no crosswalk, so these rows are the only source it has.
      not exists (
          select 1 from issue_crosswalk ic
          where ic.gcd_issue_id = st.issue_id and ic.orphaned_at is null
      )
      -- The shelf: D68's rule stands — the story text is the cast, and these rows
      -- answer only for a story whose text is empty. Applied here as well as in
      -- `_character_role`'s union, because the allow-list must not quietly become a
      -- way for over-tagged rows to add people the text did not name.
      or coalesce(st.characters, '') = ''
  )
"""

# The character set is the catalogue's, not the appearances': D68 reads a shelf
# issue's cast from story text, but a character the text names still has to exist as
# a row before the text can resolve to it — and a character whose only credits are on
# shelf issues must not disappear from the index because a story's text omits them.
# So this set stays "every id the structured credits reference, anywhere".
CATALOG_SQL = """
select distinct sc.character_id
from gcd.gcd_story_character sc
where coalesce(sc.deleted, 0) = 0
"""

# Left join, not inner: 13,361 of the 66,455 character ids that story credits
# reference have no row in gcd.gcd_character at all, so the dump holds references
# to characters it cannot name. Dropping them would silently lose 102,510
# appearances. They are stored with an empty name, and counted.
CHARACTERS_SQL = """
select a.gcd_character_id,
       coalesce(g.name, '') as name,
       nullif(coalesce(g.disambiguation, ''), '') as disambiguation,
       g.year_first_published::int as year_first_published,
       g.language_id,
       g.id is not null as known
from (select distinct character_id as gcd_character_id from _character_catalog) a
left join gcd.gcd_character g
  on g.id = a.gcd_character_id and coalesce(g.deleted, 0) = 0
"""

# Joined through a small materialized id set on purpose: joined straight to
# `canonical_character`, the planner can (and with stale statistics does) pick a
# nested loop that scans the 93,951 alias rows once per character.
NAMES_SQL = """
select d.character_id as gcd_character_id,
       d.name,
       bool_or(coalesce(d.is_official_name, 0) = 1) as is_official_name
from gcd.gcd_character_name_detail d
join _character_ids c on c.gcd_character_id = d.character_id
where coalesce(d.deleted, 0) = 0
group by 1, 2
"""


# C1's membership table is derived too, and it is keyed on the GCD character id. A
# rebuild that replaces rows must restore the self-mapping or every character page
# would go blank, so it runs here as part of the same transaction. Merges
# (`method <> 'backfill'`) are decisions, not derivations: a rebuild leaves them
# alone when ids survive and the merge script puts them back when they do not.
#
# D177: the `never_index` rows are left out. Their canonical row survives — it is in
# the dump's credits — but a self-mapping is exactly what the collector below takes
# away, so writing it here would put the row back on every rebuild.
MEMBERS_SQL = """
insert into character_member (gcd_character_id, canonical_id, method, confidence, notes)
select cc.gcd_character_id, cc.id, 'backfill', 1.000, 'self'
from canonical_character cc
where cc.gcd_character_id is not null
  and cc.gcd_character_id <> all(%s::bigint[])
on conflict (gcd_character_id) do update
   set canonical_id = excluded.canonical_id, method = excluded.method,
       confidence = excluded.confidence, notes = excluded.notes
 where character_member.canonical_id <> excluded.canonical_id
   and character_member.method = 'backfill'
"""


def _reapply_merge(conn: psycopg.Connection) -> dict[str, int]:
    """Run the character merge inside the rebuild's transaction.

    Imported here rather than at module scope because `character_merge` is a
    follow-up step that reads what this module writes, and importing it up front
    would suggest the dependency runs the other way.
    """
    from longbox import character_merge

    rows = character_merge.load_characters(conn)
    series = character_merge.load_series_names(conn)
    overrides = character_merge.resolve_overrides(
        character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES),
        {row.cv_id: row for row in rows if row.cv_id is not None},
        {row.gcd_id: row for row in rows if row.gcd_id is not None},
    )
    plan = character_merge.propose(
        rows,
        series,
        overrides,
        character_merge.load_relations(conn),
        character_merge.load_manual(conn),
    )
    return character_merge.apply_members(conn, plan)


def stand_alone_ids() -> list[int]:
    """D126: the GCD rows `db/character_overrides.yaml` says are their own persona.

    Read at prune time rather than at import time, so a rebuild picks up an edit to the
    owner's file — and read through `character_merge`'s loader, so this module and the
    merge pass parse one file one way.
    """
    from longbox import character_merge

    entries = character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES)
    return sorted(
        gcd for (kind, gcd), _note in entries.stand_alone if kind == "gcd"
    )


def never_index_ids() -> list[int]:
    """D177: the GCD rows the owner's file says are not characters at all.

    Read through `character_merge`'s loader like `stand_alone_ids`, so the membership
    writer and the collector cannot disagree about which rows are excluded.
    """
    from longbox import character_merge

    entries = character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES)
    return sorted(
        gcd for (kind, gcd), _note in entries.never_index if kind == "gcd"
    )


def text_only_credits_ids() -> list[int]:
    """D184: the GCD rows whose structured credits are held to the story text.

    Read through `character_merge`'s loader like `never_index_ids`, so the filter and the
    file cannot disagree about which rows it is about.
    """
    from longbox import character_merge

    entries = character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES)
    return sorted(
        gcd for (kind, gcd), _note in entries.text_only_credits if kind == "gcd"
    )


def renames() -> list[tuple[int, str, str | None]]:
    """D138: what `db/character_overrides.yaml` says the owner calls a row.

    Read at rebuild time through `character_merge`'s loader, so this module and the
    merge pass parse one file one way, and so an edit to the owner's file lands without
    a code change. A name is display only: nothing here touches `cv_character_id`, the
    membership tables or the crosswalk.
    """
    from longbox import character_merge

    entries = character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES)
    return [(gcd, name, disambiguation) for gcd, name, disambiguation, _note in entries.rename]


def dropped_names() -> list[tuple[int, str]]:
    """D173: the names `db/character_overrides.yaml` says a row is *not* called.

    Read at rebuild time through `character_merge`'s loader for `renames`' reason, and
    the other half of the same problem: `canonical_character_name` is derived from
    `gcd_character_name_detail`, so a name the dump files under the wrong row comes back
    on every rebuild. A `rename` gives a row the right name; this takes the wrong one
    away. Display only, like its twin: nothing here touches `cv_character_id`, the
    membership tables or the crosswalk.
    """
    from longbox import character_merge

    entries = character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES)
    return [(gcd, name) for gcd, name, _note in entries.drop_name]


def named_gcd_ids() -> set[int]:
    """D142: every GCD row the files in `db/` say something about.

    This is the set a rebuild may *create*. A `canonical_character` row whose only
    evidence is a name in a story's text is not a decision the index made — 747 dump
    characters are named that way and no row has ever held them — so the text alone
    must not conjure one. A decision written in a file is the other side of it: it
    survives a wipe that takes every row it was written on, and it is the reason a
    from-empty rebuild can put a character back where the owner left her.

    Read at rebuild time, through each file's own loader, so an edit lands without a
    code change (the same way D126 and D138 read theirs).
    """
    from longbox import character_merge

    entries = character_merge.load_overrides(character_merge.DEFAULT_OVERRIDES)
    # The rows an entry *keeps*: a persona of its own, the entry a fold lands on, the
    # row a name or a ComicVine link is pinned to. Never the rows an entry folds *in* —
    # a member is a row whose canonical the merge deletes on purpose — and never a
    # `character_crosswalk_overrides.yaml` target, which is often a row the index has
    # deliberately never held (gcd 20, the 1938 Clark Kent, is the file's own example).
    ids = {gcd for (_kind, gcd), _note in entries.stand_alone}
    ids |= {keep for ((_kind, keep), _member, _note) in entries.merge + entries.never}
    ids |= {gcd for gcd, _cv, _note in entries.cv_link}
    ids |= {gcd for gcd, _name, _disambiguation, _note in entries.rename}
    return ids


def _materialise_text_only(cur: psycopg.Cursor) -> int:
    """D142: give a character whose only proof of life is story text its row back.

    `_character_derived` is built from the structured credits, so a character with none
    — gcd 531, the 1941 Wonder Woman, is the whole of that set here — has no row to
    insert at all, and `prune_sql` cannot keep a row that does not exist. That is why
    D126's text clause only held while the row survived from an earlier run: a rebuild
    *from an empty table* deleted her, and her appearances cascaded with her.

    The evidence was in hand twice over. `gcd.gcd_character` names the row, and the text
    the rebuild is about to read names her too — so the row is created here from the
    dump's own character table, before the text resolves (it resolves *through* these
    rows) and before the prune, the first step that would delete it. `named_gcd_ids` is
    the limit: a row is created only where the owner's files already say the row is
    something, which is what keeps a from-empty rebuild from inventing the 747
    characters the index has never held.
    """
    named_ids = named_gcd_ids()
    if not named_ids:
        return 0
    cur.execute(
        """
        insert into canonical_character
            (gcd_character_id, name, disambiguation,
             year_first_published, language_id)
        select g.id, coalesce(g.name, ''),
               nullif(coalesce(g.disambiguation, ''), ''),
               g.year_first_published::int, g.language_id
        from gcd.gcd_character g
        where g.id = any(%s::bigint[])
          and coalesce(g.deleted, 0) = 0
          and not exists (
              select 1 from canonical_character cc
              where cc.gcd_character_id = g.id
          )
        on conflict (gcd_character_id) do nothing
        """,
        (sorted(named_ids),),
    )
    created = cur.rowcount
    if not created:
        return 0
    # The owner's `rename` entries were applied to `_character_derived` above, before
    # the upsert; these rows were never in it, so they are renamed here.
    for gcd_id, name, disambiguation in renames():
        cur.execute(
            "update canonical_character set name = %s,"
            " disambiguation = coalesce(%s, disambiguation)"
            " where gcd_character_id = %s"
            "   and (name, disambiguation)"
            "       is distinct from (%s, coalesce(%s, disambiguation))",
            (name, disambiguation, gcd_id, name, disambiguation),
        )
    return created


def prune_sql(*, members: bool) -> str:
    """D126: the predicate that decides which `canonical_character` rows a rebuild drops.

    A derived table that keeps rows the dump no longer supports is no longer derived —
    but "the dump supports it" is wider than the structured credits `_character_derived`
    is built from, and deleting a row is not the small act it looks like: `character_issue`,
    `issue_story_character`, `character_member` and `character_stats` all cascade from it,
    and the row comes back with a new id if it comes back at all. So a row survives on
    any of three more proofs of life:

    * **story text.** `issue_story_character` names it, which is how every character
      whose reach into the shelf comes from a story's own `characters` field is known —
      gcd 531, the 1941 Wonder Woman, is the whole of that set here. Diana's row was
      deleted on every rebuild and her appearances cascaded with it, which is why the
      owner's D107 correction needed a script to put it back.
    * **a person's decision.** `character_member` with a method other than `backfill` is
      a row somebody put there — a merge, an override, D119's `stand_alone`. A derivation
      does not get to delete the owner's answer. (`members` is whether that table exists;
      a dry-run repository has none.)
    * **a `stand_alone` entry**, passed as the query's one parameter: the same decision,
      in the file that survives a rebuild, so no rebuild may remove its row.

    The `_character_derived` temp table is the caller's, built from the dump.
    """
    decision = (
        """
              and not exists (
                  select 1 from character_member m
                  where m.gcd_character_id = cc.gcd_character_id
                    and m.method <> 'backfill'
              )"""
        if members
        else ""
    )
    return (
        """
            delete from canonical_character cc
            where cc.gcd_character_id is not null
              and not exists (
                select 1 from _character_derived d
                where d.gcd_character_id = cc.gcd_character_id
            )
              and not exists (
                select 1 from issue_story_character s
                where s.canonical_character_id = cc.id
            )"""
        + decision
        + """
              and cc.gcd_character_id <> all(%s::bigint[])
            """
    )


#: D184: a row the owner's file marks `text_only_credits` keeps a structured credit only
#: where the story's own `characters` text names the row, or the series it sits in carries
#: the row's name. Batwoman's row (gcd 5873) is the case: 12,198 structured credits, 8,132
#: of them on stories with no text at all, 7 whose text names her, and a page printing
#: 2,693 issues of other people's comics. `never_index` is the stronger verdict for a row
#: that is not a character at all; this one keeps the page and drops the bucket.
TEXT_ONLY_FILTER_SQL = """
delete from _character_appearances a
using canonical_character cc
where cc.gcd_character_id = a.gcd_character_id
  and a.gcd_character_id = any(%s)
  and coalesce(cc.name, '') <> ''
  and not exists (
      select 1 from gcd.gcd_story st
      where st.id = a.story_id
        and coalesce(st.characters, '') ilike '%%' || cc.name || '%%'
  )
  and not exists (
      select 1 from gcd.gcd_story st
      join gcd.gcd_issue gi on gi.id = st.issue_id
      join gcd.gcd_series se on se.id = gi.series_id
      where st.id = a.story_id
        and coalesce(se.name, '') ilike '%%' || cc.name || '%%'
  )
"""


def _filter_text_only_credits(cur: psycopg.Cursor) -> int:
    """D184: drop the structured credits of a `text_only_credits` row the text disowns.

    Runs against `_character_appearances` — the structured half the fold is about to read
    — so the page and the story text cannot disagree: what is left is what a reader can
    check against the comic. The text pairs come from `story_characters`, which only reads
    shelf issues, so this asks the dump's own `characters` field directly: it is the same
    question (does the story name this character?) asked of every issue, not just the ones
    on the shelf.
    """
    ids = text_only_credits_ids()
    if not ids:
        return 0
    cur.execute(TEXT_ONLY_FILTER_SQL, (ids,))
    return cur.rowcount


#: D184: the catch-all detector's thresholds, and where the review goes. A row is a
#: catch-all when its structured credits span whole publishers' worth of series and its
#: own story text almost never names it: 1,000 credits across 100 series, under 1% named.
#: Measured 2026-11-29 over the whole dump — 196 rows clear the first two and every one of
#: them is under the third, so the share is the criterion that would bite if the dump
#: changed shape.
CATCHALL_MIN_STORIES = 1000
CATCHALL_MIN_SERIES = 100
CATCHALL_MAX_NAMED_SHARE = 0.01
#: D184: where the review report goes. `--catchalls` writes it; nothing applies it.
DEFAULT_CATCHALLS = ROOT / "reports" / "D184-catchalls.csv"

CATCHALL_COLUMNS = (
    "gcd_id",
    "name",
    "disambiguation",
    "story_credits",
    "series",
    "text_named",
    "named_share_pct",
    "canonical_id",
    "catalog_issues",
    "shelf_issues",
    "read_issues",
    "cv_character_id",
    "verdict",
)

CATCHALL_SQL = """
with credits as (
    select sc.character_id, sc.story_id, gi.series_id,
           coalesce(st.characters, '') as chars, g.name
    from gcd.gcd_story_character sc
    join gcd.gcd_story st on st.id = sc.story_id and coalesce(st.deleted, 0) = 0
    join gcd.gcd_issue gi on gi.id = st.issue_id
    join gcd.gcd_character g on g.id = sc.character_id and coalesce(g.deleted, 0) = 0
    where coalesce(sc.deleted, 0) = 0 and st.issue_id is not null
),
agg as (
    select character_id, name,
           count(distinct story_id) as stories,
           count(distinct series_id) as series,
           count(distinct story_id) filter (
               where name <> '' and chars ilike '%%' || name || '%%'
           ) as text_named
    from credits
    group by 1, 2
)
select a.character_id, a.name, g.disambiguation,
       a.stories, a.series, a.text_named,
       round(100.0 * a.text_named / greatest(a.stories, 1), 2) as named_pct,
       cc.id as canonical_id,
       coalesce(page.catalog, 0) as catalog_issues,
       coalesce(page.shelf, 0) as shelf_issues,
       coalesce(page.read, 0) as read_issues,
       cc.cv_character_id
from agg a
join gcd.gcd_character g on g.id = a.character_id
left join canonical_character cc on cc.gcd_character_id = a.character_id
left join lateral (
    select count(*) as catalog,
           count(*) filter (where v.on_shelf) as shelf,
           count(*) filter (where v.read) as read
    from v_character_issue v
    where v.canonical_id = cc.id
) page on true
where a.stories >= %s
  and a.series >= %s
  and a.text_named::numeric / greatest(a.stories, 1) < %s
order by a.stories desc, a.character_id
"""


def catchall_rows(conn: psycopg.Connection) -> list[tuple]:
    """D184: every GCD row the detector flags, with the counts the review prints.

    A read: nothing is written and nothing is applied. The verdict column says what the
    owner's file already does about the row — `never_index`, `text_only_credits`, or
    nothing, which is the list a human has to answer.
    """
    excluded = set(never_index_ids())
    text_only = set(text_only_credits_ids())
    with conn.cursor() as cur:
        cur.execute(
            CATCHALL_SQL,
            (CATCHALL_MIN_STORIES, CATCHALL_MIN_SERIES, CATCHALL_MAX_NAMED_SHARE),
        )
        rows = cur.fetchall()
    found: list[tuple] = []
    for row in rows:
        gcd_id = row[0]
        verdict = (
            "never_index"
            if gcd_id in excluded
            else "text_only_credits"
            if gcd_id in text_only
            else ""
        )
        found.append((*row, verdict))
    return found


def write_catchall_report(conn: psycopg.Connection, path: Path = DEFAULT_CATCHALLS) -> int:
    """D184: write the review CSV. Returns the number of rows written. D67's shape."""
    rows = catchall_rows(conn)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(CATCHALL_COLUMNS)
        writer.writerows(rows)
    return len(rows)


def sync_characters(conn: psycopg.Connection) -> dict[str, int]:
    """Rebuild canonical_character, character_issue and canonical_character_name."""
    with conn.transaction(), conn.cursor() as cur:
        # Was the character merge applied before this rebuild started? Both merge
        # tables cascade from `canonical_character`, so the rebuild drops them with
        # the rows it recreates; the answer decides whether to re-apply it below. A
        # rebuild of a repository that is a deliberate dry run must stay a dry run,
        # which is why the answer is "restore the merge" rather than "introduce it".
        cur.execute(
            "select to_regclass('public.character_member') is not null "
            "and exists (select 1 from character_member where method <> 'backfill')"
        )
        merge_applied = bool(cur.fetchone()[0])

        for name in (
            "_character_pairs",
            "_character_catalog",
            "_character_appearances",
            "_character_derived",
            "_character_rows",
            "_character_names",
            # D68's two folds and the two tables `story_characters.sync` fills. Temp
            # tables live for the session, and a second rebuild in one session would
            # otherwise trip over the first one's.
            "_character_role",
            "_character_ranked",
            "_story_text_pairs",
            "_story_display",
        ):
            cur.execute(f"drop table if exists {name}")

        # The pairs are materialized and analyzed on purpose: without statistics
        # the planner estimates a few dozen rows and probes gcd_story 2.18M times
        # by index, which is twice as slow as the hash join it picks instead.
        cur.execute(f"create temporary table _character_pairs as {PAIRS_SQL}")
        cur.execute("analyze _character_pairs")
        cur.execute(f"create temporary table _character_catalog as {CATALOG_SQL}")
        cur.execute("analyze _character_catalog")
        cur.execute(
            f"create temporary table _character_appearances as {APPEARANCES_SQL}",
            (_STORY_CONTENT_TYPES, story_characters.TRIBUTE_PATTERN),
        )
        cur.execute(f"create temporary table _character_derived as {CHARACTERS_SQL}")
        cur.execute("analyze _character_derived")

        # D138: the names the owner has given a row, applied to the source rather than to
        # the table it lands in. The upsert below writes the dump's name for every row it
        # touches, so a rename written afterwards is undone by the next run and rewritten
        # by the one after it — the row would churn on every rebuild and a second run
        # would report an update it did not mean. Correcting the source instead makes the
        # owner's name the name the rebuild inserts, which is what makes a rebuilt table
        # equal to the one it replaced.
        renamed = 0
        for gcd_id, name, disambiguation in renames():
            cur.execute(
                "update _character_derived set"
                " name = %s,"
                " disambiguation = coalesce(%s, disambiguation)"
                " where gcd_character_id = %s"
                "   and (name, disambiguation)"
                "       is distinct from (%s, coalesce(%s, disambiguation))",
                (name, disambiguation, gcd_id, name, disambiguation),
            )
            renamed += cur.rowcount

        cur.execute("select count(*) from _character_derived")
        characters = cur.fetchone()[0]
        cur.execute("select count(*) from _character_derived where not known")
        without_name = cur.fetchone()[0]

        # Which characters exist already, so "inserted" means inserted rather
        # than touched. The guard on the update keeps a second identical run from
        # writing anything at all, updated_at included.
        cur.execute("select gcd_character_id from canonical_character")
        existing = {row[0] for row in cur.fetchall()}
        cur.execute("select gcd_character_id from _character_derived")
        inserted = sum(1 for row in cur.fetchall() if row[0] not in existing)

        cur.execute(
            """
            insert into canonical_character
                (gcd_character_id, name, disambiguation,
                 year_first_published, language_id)
            select gcd_character_id, name, disambiguation,
                   year_first_published, language_id
            from _character_derived
            on conflict (gcd_character_id) do update set
                name = excluded.name,
                disambiguation = excluded.disambiguation,
                year_first_published = excluded.year_first_published,
                language_id = excluded.language_id,
                updated_at = now()
            where (
                canonical_character.name,
                canonical_character.disambiguation,
                canonical_character.year_first_published,
                canonical_character.language_id
            ) is distinct from (
                excluded.name,
                excluded.disambiguation,
                excluded.year_first_published,
                excluded.language_id
            )
            """
        )
        touched = cur.rowcount
        updated = touched - inserted

        # A derived table that keeps rows the dump no longer supports is no longer
        # derived — but "the dump supports it" is wider than the structured credits
        # this set is built from, and deleting a row is not the small act it looks
        # like: `character_issue`, `issue_story_character`, `character_member` and
        # `character_stats` all cascade from it, and the row comes back with a new id
        # if it comes back at all. D126 added three more proofs of life:
        #
        #   * **story text.** `issue_story_character` names the row, which is how every
        #     character whose reach into the shelf comes from a story's own `characters`
        #     field is known — not from a structured credit. gcd 531, the 1941 Wonder
        #     Woman, is the whole of that set here: Diana's row was deleted on every
        #     rebuild and 383 appearances cascaded with it, which is why the owner's
        #     D107 correction needed a script to put it back.
        #   * **a person's decision.** `character_member` with a method other than
        #     `backfill` is a row somebody put there — a merge, an override, D119's
        #     `stand_alone`. A derivation does not get to delete the owner's answer.
        #   * **a `stand_alone` entry.** The same decision, in the file that survives a
        #     rebuild: `db/character_overrides.yaml` says this row is nobody's persona
        #     but its own, so no rebuild may remove it.
        # D68's story text is read here, BEFORE the prune, and D142 is why: the prune
        # needs these rows, because a text-only character's one proof of life is the
        # `issue_story_character` row this step writes. It used to run after the prune,
        # so a rebuild *from an empty table* had no text rows yet when the prune looked.
        # The crossing is safe the other way too: a row the prune does delete takes its
        # text rows with it by cascade, and the fold below joins `canonical_character`,
        # so a deleted row contributes no appearances.
        #
        # D142: and before either of them, a row the owner's files name is created —
        # because the text resolves *through* these rows. "Wonder Woman" answers with
        # the lowest GCD id that prints the name, and from an empty table the 1941 row
        # (gcd 531) is not there to answer, so her text resolved to a sibling, her row
        # was never created, and both the prune and the fold were looking for a row that
        # did not exist. The upsert above cannot supply it: it writes what the structured
        # credits name, and she has no structured credit anywhere in the dump.
        text_only = _materialise_text_only(cur)
        story_result = story_characters.sync(conn, cur)

        cur.execute("select to_regclass('public.character_member') is not null")
        members_exist = bool(cur.fetchone()[0])
        cur.execute(prune_sql(members=members_exist), (stand_alone_ids(),))
        removed = cur.rowcount

        # D184: before the two readings are folded together, take away the structured
        # credits of every `text_only_credits` row that neither the story text nor the
        # series name supports. It runs here, not in `APPEARANCES_SQL`, because the name
        # it compares against is the one the upsert above just wrote — the owner's
        # `rename` entry if there is one, the dump's otherwise.
        text_only_cleared = _filter_text_only_credits(cur)

        # The two readings of one story, side by side: the text's entries (`basis 0`)
        # and the structured rows the text does not cover (`basis 1`).
        cur.execute(
            """
            create temporary table _character_role as
            select gcd_character_id, gcd_issue_id, story_id, story_type, 0 as basis_rank,
                   role
            from _story_text_pairs
            union all
            select a.gcd_character_id, a.gcd_issue_id, a.story_id, a.story_type, 1,
                   case a.role_id
                       when 1 then 'antagonist'
                       when 2 then 'cameo'
                       when 3 then 'featured'
                       when 4 then 'guest'
                       when 5 then 'supporting'
                       when 6 then 'villain'
                   end
            from _character_appearances a
            """
        )
        cur.execute("analyze _character_role")
        cur.execute(
            """
            create temporary table _character_ranked as
            select r.gcd_character_id, r.gcd_issue_id, r.story_id, r.story_type,
                   r.basis_rank, r.role,
                   case r.role
                       when 'featured' then 0
                       when 'supporting' then 1
                       when 'guest' then 2
                       when 'villain' then 3
                       when 'antagonist' then 4
                       when 'cameo' then 5
                   end as role_rank
            from _character_role r
            """
        )
        cur.execute("analyze _character_ranked")

        # One row per (character, issue): how many of its stories name them, the
        # most prominent role among those, and which story said it. The text wins a
        # tie because the structured rows are the part that was over-tagged.
        cur.execute(
            """
            create temporary table _character_rows as
            select cc.id as canonical_character_id,
                   r.gcd_issue_id,
                   count(distinct r.story_id)::int as story_count,
                   case min(r.basis_rank) when 0 then 'text' else 'rows' end as basis,
                   (array_agg(r.role
                              order by r.basis_rank, r.role_rank nulls last, r.story_id)
                   )[1] as role,
                   (array_agg(r.story_id
                              order by r.basis_rank, r.role_rank nulls last, r.story_id)
                   )[1] as story_id,
                   (array_agg(r.story_type
                              order by r.basis_rank, r.role_rank nulls last, r.story_id)
                   )[1] as story_type
            from _character_ranked r
            join canonical_character cc on cc.gcd_character_id = r.gcd_character_id
            group by 1, 2
            """
        )
        cur.execute("analyze _character_rows")
        cur.execute("select count(*) from _character_rows")
        appearances = cur.fetchone()[0]

        # The stale set is computed as a set difference, not as a correlated
        # `not exists`: the anti-join is the same predicate but its plan depends
        # on the day's statistics, and a nested loop over 1.2M rows turned a
        # three-second step into minutes of waiting. `except` is a hash set
        # operation and cannot be planned badly. The set is normally empty, so
        # the delete that follows usually touches nothing.
        cur.execute("drop table if exists _character_stale")
        cur.execute(
            """
            create temporary table _character_stale as
            select canonical_character_id, gcd_issue_id, basis, role, story_id,
                   story_type, story_count
            from character_issue
            where source = 'gcd'
            except
            select canonical_character_id, gcd_issue_id, basis, role, story_id,
                   story_type, story_count
            from _character_rows
            """
        )
        cur.execute("analyze _character_stale")
        cur.execute(
            """
            delete from character_issue ci
            using _character_stale s
            where ci.canonical_character_id = s.canonical_character_id
              and ci.gcd_issue_id = s.gcd_issue_id
              and ci.source = 'gcd'
            """
        )
        cleared = cur.rowcount
        cur.execute(
            """
            insert into character_issue
                (canonical_character_id, gcd_issue_id, source, story_count,
                 basis, role, story_id, story_type)
            select canonical_character_id, gcd_issue_id, 'gcd', story_count,
                   basis, role, story_id, story_type
            from _character_rows
            on conflict (canonical_character_id, gcd_issue_id, source) do update
               set story_count = excluded.story_count,
                   basis = excluded.basis,
                   role = excluded.role,
                   story_id = excluded.story_id,
                   story_type = excluded.story_type
             where (character_issue.story_count, character_issue.basis,
                    character_issue.role, character_issue.story_id,
                    character_issue.story_type)
               is distinct from
                   (excluded.story_count, excluded.basis, excluded.role,
                    excluded.story_id, excluded.story_type)
            """
        )
        linked = cur.rowcount

        # Replace the aliases wholesale, by diff, so a second run writes nothing.
        cur.execute("drop table if exists _character_ids")
        cur.execute(
            "create temporary table _character_ids as "
            "select gcd_character_id from canonical_character "
            "where gcd_character_id is not null"
        )
        cur.execute("analyze _character_ids")
        cur.execute(f"create temporary table _character_names as {NAMES_SQL}")
        cur.execute("analyze _character_names")
        # D173: the names the owner has taken away, dropped from the derived set before
        # it is compared to the stored table — so the set difference below deletes them
        # from `canonical_character_name` on this run and every run after it.
        for gcd_id, name in dropped_names():
            cur.execute(
                "delete from _character_names"
                " where gcd_character_id = %s and name = %s",
                (gcd_id, name),
            )
        cur.execute("select count(*) from _character_names")
        names = cur.fetchone()[0]
        # The same set difference, for the same reason: the alias rows are
        # resolved to ids once, and what the stored table holds but the dump no
        # longer supports is deleted by a hash join.
        cur.execute("drop table if exists _name_stale")
        cur.execute(
            """
            create temporary table _name_stale as
            select canonical_character_id, name from canonical_character_name
            except
            select cc.id, r.name
            from _character_names r
            join canonical_character cc on cc.gcd_character_id = r.gcd_character_id
            """
        )
        cur.execute("analyze _name_stale")
        cur.execute(
            """
            delete from canonical_character_name n
            using _name_stale s
            where n.canonical_character_id = s.canonical_character_id
              and n.name = s.name
            """
        )
        names_cleared = cur.rowcount
        cur.execute(
            """
            insert into canonical_character_name
                (canonical_character_id, name, is_official_name)
            select cc.id, r.name, r.is_official_name
            from _character_names r
            join canonical_character cc on cc.gcd_character_id = r.gcd_character_id
            on conflict do nothing
            """
        )
        names_inserted = cur.rowcount

        # Refresh the statistics of what was just rewritten. Without this, the
        # next step to read these tables (the ComicVine character merge, or any
        # later join) plans against yesterday's row counts and can pick a nested
        # loop over a million rows.
        for table in (
            "canonical_character",
            "character_issue",
            "canonical_character_name",
        ):
            cur.execute(f"analyze {table}")

        cur.execute("select to_regclass('public.character_member') is not null")
        if cur.fetchone()[0]:
            cur.execute(MEMBERS_SQL, (never_index_ids(),))
            members = cur.rowcount
            # The merge cannot survive a rebuild on its own: `character_member` and
            # `character_person` both cascade from `canonical_character`, and the
            # rows that were absorbed are re-created with new ids. Re-applying the
            # merge here is what makes a rebuild unable to lose it — the ids move,
            # the decisions do not.
            merge_result = _reapply_merge(conn) if merge_applied else {}
            # D94: re-applying the merge re-creates a folded persona's canonical row
            # after the self-mapping above was written, so `character_member` fell one
            # row behind `canonical_character` per fold on every rebuild that re-applied
            # a merge (51 of them at the D94 rebuild). The mapping is derived from the
            # rows, so it is written once more at the end — `MEMBERS_SQL` touches only a
            # missing row or a `backfill` one, so no decision of the owner's moves.
            if merge_result:
                cur.execute(MEMBERS_SQL, (never_index_ids(),))
                members += cur.rowcount
        else:
            members = 0
            merge_result = {}

        # D53/D56: `character_stats` cascades from `canonical_character`, so the rows
        # this rebuild deleted took their materialized counts with them, and the rows it
        # re-created came back with new ids — the old stats rows were already gone with
        # the old rows. Rebuilt here, in the same transaction, so a rebuild can no more
        # lose the counts than it can lose the merge. Only when the run moved something:
        # a second identical run writes nothing and pays nothing.
        moved = bool(
            inserted
            or updated
            or removed
            or linked
            or cleared
            or members
            or merge_result
        )
        if moved:
            character_stats.recompute(conn, dry_run=False, measure=False)

        return {
            "stats_rebuilt": moved,
            "members_restored": members,
            "merge_applied_before": merge_applied,
            "merge": merge_result,
            "characters": characters,
            "characters_inserted": inserted,
            "characters_updated": updated,
            "characters_removed": removed,
            #: D138: rows the owner's `rename` entries moved onto the name they print.
            "characters_renamed": renamed,
            #: D142: rows the rebuild created from story text alone, which the structured
            #: credits never name.
            "characters_from_text": text_only,
            "characters_without_name": without_name,
            "appearances": appearances,
            "appearances_inserted": linked,
            "appearances_cleared": cleared,
            "names": names,
            "names_inserted": names_inserted,
            "names_cleared": names_cleared,
            #: D184: structured credits a `text_only_credits` row lost to the text.
            "text_only_credits_cleared": text_only_cleared,
            **story_result,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Index character appearances from GCD story credits."
    )
    parser.add_argument(
        "--catchalls",
        type=Path,
        default=DEFAULT_CATCHALLS,
        help=f"where the catch-all review goes (default {DEFAULT_CATCHALLS})",
    )
    parser.add_argument(
        "--no-catchalls",
        action="store_true",
        help="skip the catch-all review, which reads 2.2M credit rows",
    )
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    with psycopg.connect(url) as conn:
        summary = sync_characters(conn)
        # D184: the detector rides on the rebuild's own entry point — a rebuild is where a
        # new bucket appears — but not inside `sync_characters`, whose callers include
        # every test that rebuilds and the 20 s of aggregates would be paid there too.
        if not args.no_catchalls:
            summary["catchalls"] = write_catchall_report(conn, args.catchalls)
            summary["catchalls_csv"] = str(args.catchalls)
        print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
