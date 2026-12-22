"""M14: character appearances are derived from GCD story credits."""

from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv
from longbox.api.characters import search_characters
from longbox.characters import (
    prune_sql,
    stand_alone_ids,
    sync_characters,
    text_only_credits_ids,
)
from longbox.comicvine.characters import sync_comicvine_characters
from longbox.story_characters import STORY_CONTENT_TYPES, TRIBUTE_PATTERN

ROOT = os.path.dirname(os.path.dirname(__file__))
load_dotenv(os.path.join(ROOT, ".env"))

# The same derivation, written independently of the module, so a change that
# quietly changes the grain disagrees with it.
#: D68's rule, restated from the tables: a shelf issue's pairs are the characters its
#: stories' own text names (resolved), plus the structured rows of the stories that
#: have no text; a non-shelf issue is every structured row it credits. Cover, cover
#: reprint, backcover and letters-page stories are not the cast.
SHELF_CLAUSE = """
      and (
        not exists (
            select 1 from issue_crosswalk ic
            where ic.gcd_issue_id = st.issue_id and ic.orphaned_at is null
        )
        or (
            coalesce(st.type_id, 0) <> all(array[3, 6, 7, 12])
            and coalesce(st.characters, '') = ''
        )
      )
"""

#: D94 and D110 are part of the rule, not decoration: a story's cast counts when the
#: story is story content, and a tribute page is not a story. The restatement below went
#: without them for two milestones, which is why it counted 1,215,654 pairs against the
#: projection's 926,453 on 2026-11-28 — every cover, letters page and tribute cast in
#: the catalogue. With both clauses it lands on the projection's number exactly.
#:
#: D184 is the third clause: a row the owner's file marks `text_only_credits` (Batwoman,
#: gcd 5873) keeps a structured credit only where the story's own text names the row or
#: the series carries its name. Without it the restatement counts 2,552 pairs the
#: projection no longer writes — the bucket the milestone takes off her page.
TEXT_ONLY_CLAUSE = """
      and not (
        cc.gcd_character_id = any(%s)
        and coalesce(st.characters, '') not ilike '%%' || cc.name || '%%'
        and coalesce(se.name, '') not ilike '%%' || cc.name || '%%'
      )
"""
EXPECTED_PAIRS = f"""
select count(*)
from (
    select distinct s.canonical_character_id as character_id,
                    s.gcd_issue_id as issue_id
    from issue_story_character s
    where s.canonical_character_id is not null
    union
    select distinct cc.id, st.issue_id
    from gcd.gcd_story_character sc
    join gcd.gcd_story st on st.id = sc.story_id
    join gcd.gcd_story_type t on t.id = st.type_id
    join canonical_character cc on cc.gcd_character_id = sc.character_id
    left join gcd.gcd_issue gi on gi.id = st.issue_id
    left join gcd.gcd_series se on se.id = gi.series_id
    where coalesce(sc.deleted, 0) = 0
      and coalesce(st.deleted, 0) = 0
      and st.issue_id is not null
      and t.name = any(%s)
      and coalesce(st.notes, '') !~* %s
      {SHELF_CLAUSE}
      {TEXT_ONLY_CLAUSE}
) pairs
"""


#: Every persistent table `sync_characters` rebuilds. The fixture digests them
#: before its rebuild and re-digests them once the rollback boundary has
#: closed, so restoration is asserted, not assumed — including the tables no
#: gate covers (canonical_character_name and the story table
#: issue_story_character).
SYNC_TABLES = (
    "canonical_character",
    "canonical_character_name",
    "character_issue",
    "character_member",
    "character_person",
    "character_stats",
    "issue_story_character",
)


@pytest.fixture(scope="module")
def conn():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    connection = psycopg.connect(url)
    try:
        # T40: one explicit rollback boundary around the module's whole life.
        # psycopg's connection context manager COMMITS on clean exit
        # (Connection.__exit__ calls commit()), and that commit is what used to
        # persist this module's rebuilds: the first select opened one outer
        # transaction, the fixture's sync_characters call and the unwrapped
        # calls ran inside it, and teardown committed all of it — the
        # 2026-12-20 morning rebuild and the driver-proven 2026-12-21 damage.
        # force_rollback discards the lot instead: the rebuild still runs, so
        # every test measures exactly what it measured before, but nothing of
        # it is kept.
        with connection.transaction(force_rollback=True):
            with connection.cursor() as cur:
                cur.execute("select to_regclass('gcd.gcd_story_character')")
                if cur.fetchone()[0] is None:
                    pytest.skip("the GCD dump is not loaded")
                cur.execute("select to_regclass('canonical_issue')")
                if cur.fetchone()[0] is None:
                    pytest.skip("canonical tables are not migrated")
                cur.execute("select to_regclass('canonical_character')")
                if cur.fetchone()[0] is None:
                    pytest.skip("run python scripts/migrate.py for migration 0010")
            before = {
                table: digest(connection, table, "t::text") for table in SYNC_TABLES
            }
            sync_characters(connection)
            yield connection
        after = {
            table: digest(connection, table, "t::text") for table in SYNC_TABLES
        }
        assert after == before, "a sync_characters rebuild was not rolled back"
    finally:
        connection.close()


def characters_content(conn: psycopg.Connection) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            """
            select gcd_character_id, name, disambiguation,
                   year_first_published, language_id
            from canonical_character
            where gcd_character_id is not null
            order by gcd_character_id
            """
        )
        return [tuple(row) for row in cur.fetchall()]


def names_content(conn: psycopg.Connection) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            """
            select cc.gcd_character_id, n.name, n.is_official_name
            from canonical_character_name n
            join canonical_character cc on cc.id = n.canonical_character_id
            where cc.gcd_character_id is not null
            order by cc.gcd_character_id, n.name
            """
        )
        return [tuple(row) for row in cur.fetchall()]


def appearances_content(conn: psycopg.Connection) -> list[tuple]:
    """One fingerprint per character, so 1.2M rows compare without being fetched."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select cc.gcd_character_id,
                   count(*) as issues,
                   sum(ci.story_count) as stories,
                   md5(string_agg(
                       ci.gcd_issue_id || ':' || ci.story_count,
                       ',' order by ci.gcd_issue_id
                   ))
            from character_issue ci
            join canonical_character cc on cc.id = ci.canonical_character_id
            where cc.gcd_character_id is not null and ci.source = 'gcd'
            group by cc.gcd_character_id
            order by cc.gcd_character_id
            """
        )
        return [tuple(row) for row in cur.fetchall()]


def comicvine_half(conn: psycopg.Connection) -> tuple:
    """The rows M14b owns: ComicVine-only characters and 'comicvine' appearances."""
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from canonical_character where gcd_character_id is null"
        )
        cv_only = cur.fetchone()[0]
        # Keyed on the source ids, not on canonical ids: a rebuild moves the ids.
        cur.execute(
            "select count(*), md5(string_agg("
            "  coalesce('gcd:' || cc.gcd_character_id, 'cv:' || cc.cv_character_id)"
            "  || ':' || t.gcd_issue_id, ',' order by"
            "  coalesce('gcd:' || cc.gcd_character_id, 'cv:' || cc.cv_character_id),"
            "  t.gcd_issue_id))"
            " from character_issue t"
            " join canonical_character cc on cc.id = t.canonical_character_id"
            " where t.source = 'comicvine'"
        )
        return (cv_only, cur.fetchone())


def character_ids(conn: psycopg.Connection) -> list[tuple[int | None, int]]:
    with conn.cursor() as cur:
        # id breaks the tie among ComicVine-only rows, whose gcd key is null.
        cur.execute(
            "select gcd_character_id, id from canonical_character "
            "order by gcd_character_id nulls last, id"
        )
        return [tuple(row) for row in cur.fetchall()]


def digest(conn: psycopg.Connection, table: str, order: str) -> tuple[str, int]:
    """A byte-level fingerprint of a table, so a write cannot hide."""
    with conn.cursor() as cur:
        cur.execute(
            f"select md5(string_agg(t::text, '|' order by {order})), count(*) from {table} t"
        )
        return cur.fetchone()


#: D126: the two people GCD files under "Wonder Woman", and the canonical id D107
#: repaired in place. `gcd 531` is the whole reason the prune needed a rule: it has no
#: structured credit anywhere in the dump.
D126_DIANA = 33055372
D126_GCD = 531
D126_ARTEMIS_GCD = 6004
D126_ARTEMIS = 34292017

#: Synthetic rows for the prune's own pin, in a band nothing else uses.
D126_TEXT_GCD = 9_902_601
D126_DECIDED_GCD = 9_902_602
D126_STAND_ALONE_GCD = 9_902_603
D126_UNBACKED_GCD = 9_902_604


def test_d126_a_rebuild_keeps_the_row_only_story_text_names(
    conn: psycopg.Connection,
) -> None:
    """D110's second half: the rebuild used to delete Diana, and her credits with her."""
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from gcd.gcd_story_character "
            "where character_id = %s and coalesce(deleted, 0) = 0",
            (D126_GCD,),
        )
        structured = cur.fetchone()[0]
        assert structured == 0, "gcd 531 has structured credits; the fixture is stale"

        cur.execute(
            "select id, cv_character_id from canonical_character"
            " where gcd_character_id = %s",
            (D126_GCD,),
        )
        row = cur.fetchone()
        assert row is not None, "the rebuild deleted the row story text names"
        assert row[0] == D126_DIANA, f"Diana's canonical row moved to {row[0]}"
        assert row[1] == 2048, "her ComicVine id went with it"

        cur.execute(
            "select count(*) from character_issue where canonical_character_id = %s",
            (D126_DIANA,),
        )
        assert cur.fetchone()[0] > 0, "the rebuild left her no appearances"

        cur.execute(
            "select count(*) from issue_story_character"
            " where canonical_character_id = %s",
            (D126_DIANA,),
        )
        assert cur.fetchone()[0] > 0, "the text no longer resolves to her"

        cur.execute(
            "select id from canonical_character where gcd_character_id = %s",
            (D126_ARTEMIS_GCD,),
        )
        artemis = cur.fetchone()
        assert artemis is not None and artemis[0] == D126_ARTEMIS


def test_d126_the_prune_keeps_a_text_row_a_decided_row_and_a_stand_alone_row(
    conn: psycopg.Connection,
) -> None:
    """The rule itself, on four rows the dump knows nothing about."""
    inserted = (
        D126_TEXT_GCD,
        D126_DECIDED_GCD,
        D126_STAND_ALONE_GCD,
        D126_UNBACKED_GCD,
    )
    with conn.transaction(force_rollback=True), conn.cursor() as cur:
        cur.execute(
            "insert into canonical_character (gcd_character_id, name)"
            " select id, 'D126 synthetic' from unnest(%s::bigint[]) as id",
            (list(inserted),),
        )
        cur.execute(
            "select gcd_character_id, id from canonical_character"
            " where gcd_character_id = any(%s)",
            (list(inserted),),
        )
        ids = dict(cur.fetchall())
        assert len(ids) == len(inserted)

        # The derivation the rebuild builds from structured credits: empty, so every
        # row below is a candidate for deletion.
        cur.execute("drop table if exists _character_derived")
        cur.execute("create temporary table _character_derived (gcd_character_id bigint)")

        # 1. story text names it.
        cur.execute(
            "insert into issue_story_character"
            " (story_id, position, gcd_issue_id, name, canonical_character_id)"
            " values (%s, 0, 1, 'D126 synthetic', %s)",
            (9_902_601_001, ids[D126_TEXT_GCD]),
        )
        # 2. a person decided it: a member row that is not the backfill's.
        cur.execute(
            "insert into character_member"
            " (gcd_character_id, canonical_id, method, confidence, notes)"
            " values (%s, %s, 'manual', 1.000, 'D126 fixture')",
            (D126_DECIDED_GCD, ids[D126_DECIDED_GCD]),
        )
        # 3. a stand_alone entry, which arrives as the query's parameter, as it does in
        #    the rebuild. 4. nothing at all.

        cur.execute(prune_sql(members=True), ([D126_STAND_ALONE_GCD],))

        cur.execute(
            "select gcd_character_id from canonical_character"
            " where gcd_character_id = any(%s) order by 1",
            (list(inserted),),
        )
        left = [row[0] for row in cur.fetchall()]
    assert left == sorted(
        [D126_TEXT_GCD, D126_DECIDED_GCD, D126_STAND_ALONE_GCD]
    ), "the prune took a row it had no right to take, or kept the one it should not"

    # The rebuild reads the same list off the owner's file.
    assert D126_ARTEMIS_GCD in stand_alone_ids()


def test_rebuild_from_scratch_reproduces_identical_tables(conn) -> None:
    """D142: a rebuild from an empty table now lands on the table it replaced."""
    # The copy's ComicVine half may lag a full projection (nothing forces a run after a
    # refresh), and a lag would be measured as a rebuild defect. Normalised inside the
    # rollback, so nothing of it is kept.
    before_reads = digest(conn, "user_issue_read", "t.canonical_issue_id")

    # Only the GCD half is M14's to rebuild. The ComicVine half (M14b) is restored
    # below from `cv.*` through the crosswalk, which is exactly what makes the two
    # sources separable.
    #
    # D134: the wipe runs inside a transaction that is rolled back. It used to commit,
    # which left the copy's character rows renumbered with fresh ids for every test that
    # ran after it in the same session — `canonical_character.id` is assigned by the
    # ingester, so the pages tests downstream were failing on ids that no longer existed.
    # The rebuild is measured here; nothing of it is kept.
    with conn.transaction(force_rollback=True):
        sync_comicvine_characters(conn)
        before = (
            characters_content(conn),
            appearances_content(conn),
            names_content(conn),
        )
        cv_before = comicvine_half(conn)

        with conn.cursor() as cur:
            cur.execute(
                "delete from canonical_character where gcd_character_id is not null"
            )
        assert characters_content(conn) == []

        sync_characters(conn)

        after = (characters_content(conn), appearances_content(conn), names_content(conn))

        # D142's claims, named so a regression says which one broke rather than that a
        # 66,456-row compare moved: Diana is back with her appearances, Artemis is not
        # carrying them, and the two tables agree row for row.
        rebuilt = {row[0]: row for row in after[0]}
        pairs = {row[0]: row[1] for row in after[1]}
        before_pairs = {row[0]: row[1] for row in before[1]}
        assert D126_GCD in rebuilt, "the rebuild deleted the row story text names"
        assert rebuilt[D138_ARTEMIS_GCD][1] == D138_ARTEMIS_NAME, (
            "the rebuild printed the dump's name, not the owner's"
        )
        assert pairs[D126_GCD] == before_pairs[D126_GCD], (
            f"gcd {D126_GCD} lost appearances: "
            f"{before_pairs[D126_GCD]} -> {pairs.get(D126_GCD)}"
        )
        assert pairs[D126_ARTEMIS_GCD] == before_pairs[D126_ARTEMIS_GCD], (
            f"gcd {D126_ARTEMIS_GCD} took on somebody else's appearances: "
            f"{before_pairs[D126_ARTEMIS_GCD]} -> {pairs[D126_ARTEMIS_GCD]}"
        )
        assert pairs[D126_ARTEMIS_GCD] < pairs[D126_GCD], (
            "Artemis holds more Wonder Woman issues than Diana: the mantle folded again"
        )

        assert after[0] == before[0], "the rebuild rewrote the character table"
        assert after[1] == before[1], "the rebuild moved an appearance"
        assert after[2] == before[2], "the rebuild rewrote the alias table"

        sync_comicvine_characters(conn)
        assert comicvine_half(conn) == cv_before, (
            "a rebuild from an empty table changed the ComicVine half: "
            f"{cv_before} -> {comicvine_half(conn)}"
        )
        assert digest(conn, "user_issue_read", "t.canonical_issue_id") == before_reads


def test_second_run_writes_nothing_and_moves_no_id(conn) -> None:
    # The fixture (and the rebuild test) already left a completed run behind, so
    # this is a second run over a correct table.
    before = character_ids(conn)

    # T40: measured inside a rollback boundary — pre-fix this call's writes
    # joined the fixture's outer transaction and teardown committed them. The
    # ids are read inside the boundary too, so the last assert still compares
    # the post-run state rather than the restored one.
    with conn.transaction(force_rollback=True):
        result = sync_characters(conn)
        after = character_ids(conn)

    assert result["characters_inserted"] == 0
    assert result["characters_updated"] == 0
    assert result["characters_removed"] == 0
    assert result["appearances_inserted"] == 0
    assert result["appearances_cleared"] == 0
    assert result["names_inserted"] == 0
    assert result["names_cleared"] == 0
    assert after == before


def test_grain_is_the_distinct_character_issue_pair(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("select count(*) from character_issue where source = 'gcd'")
        stored = cur.fetchone()[0]
        cur.execute(
            EXPECTED_PAIRS,
            (list(STORY_CONTENT_TYPES), TRIBUTE_PATTERN, text_only_credits_ids()),
        )
        expected = cur.fetchone()[0]
    # Far below the 2.18M a row count would give, and above the floor the projection
    # sits at since D94 and D110 stopped crediting promo, letters and tribute stories:
    # 926,453 pairs when this line was last pinned (it was above a million before them).
    assert stored > 900_000
    assert stored < 1_300_000
    assert stored == expected


def test_owned_and_read_are_derived_not_stored(conn) -> None:
    with conn.cursor() as cur:
        # A character the shelf actually holds issues for, chosen from the data.
        cur.execute(
            """
            select cc.gcd_character_id, cc.name
            from character_issue ci
            join canonical_character cc on cc.id = ci.canonical_character_id
            join canonical_issue i on i.gcd_issue_id = ci.gcd_issue_id
            where ci.source = 'gcd'
            group by cc.id
            order by count(*) desc, cc.gcd_character_id
            limit 1
            """
        )
        character_id, name = cur.fetchone()
        assert name, "the top owned character should be a named one"

        cur.execute(
            """
            select count(*)
            from character_issue ci
            join canonical_issue i on i.gcd_issue_id = ci.gcd_issue_id
            where ci.source = 'gcd' and ci.canonical_character_id = (
                select id from canonical_character where gcd_character_id = %s
            )
            """,
            (character_id,),
        )
        stored_owned = cur.fetchone()[0]

        cur.execute(
            """
            select count(*)
            from character_issue ci
            join canonical_issue i on i.gcd_issue_id = ci.gcd_issue_id
            join user_issue_read r on r.canonical_issue_id = i.id
            where ci.source = 'gcd' and ci.canonical_character_id = (
                select id from canonical_character where gcd_character_id = %s
            )
            """,
            (character_id,),
        )
        stored_read = cur.fetchone()[0]

        # D68: the same two numbers straight from the tables — the story text the
        # shelf's issues name them in, plus the structured rows of the stories with no
        # text of their own, which is what `character_issue` now stores.
        direct_sources = f"""
            select issue_id from (
                select s.gcd_issue_id as issue_id
                from issue_story_character s
                join canonical_character cc on cc.id = s.canonical_character_id
                where cc.gcd_character_id = %(character)s
                union
                select st.issue_id
                from gcd.gcd_story_character sc
                join gcd.gcd_story st on st.id = sc.story_id
                where coalesce(sc.deleted, 0) = 0
                  and coalesce(st.deleted, 0) = 0
                  and sc.character_id = %(character)s
                  {SHELF_CLAUSE}
            ) credited
        """
        cur.execute(
            f"""
            select count(distinct credited.issue_id)
            from ({direct_sources}) credited
            join canonical_issue i on i.gcd_issue_id = credited.issue_id
            """,
            {"character": character_id},
        )
        direct_owned = cur.fetchone()[0]

        cur.execute(
            f"""
            select count(distinct credited.issue_id)
            from ({direct_sources}) credited
            join canonical_issue i on i.gcd_issue_id = credited.issue_id
            join user_issue_read r on r.canonical_issue_id = i.id
            """,
            {"character": character_id},
        )
        direct_read = cur.fetchone()[0]

    assert stored_owned == direct_owned
    assert stored_read == direct_read
    assert stored_owned > stored_read


def test_never_writes_anything_it_does_not_own(conn) -> None:
    before = {
        "user_issue_read": digest(conn, "user_issue_read", "t.canonical_issue_id"),
        "canonical_issue": digest(conn, "canonical_issue", "t.id"),
        "issue_crosswalk": digest(conn, "issue_crosswalk", "t.cv_issue_id"),
    }
    assert before["user_issue_read"][1] > 0

    # T40: measured inside a rollback boundary, with the after-digests read
    # inside it too — pre-fix the call's writes joined the fixture's outer
    # transaction and teardown committed them, and reading `after` outside the
    # boundary would compare the restored state and prove nothing.
    with conn.transaction(force_rollback=True):
        sync_characters(conn)
        after = {
            "user_issue_read": digest(conn, "user_issue_read", "t.canonical_issue_id"),
            "canonical_issue": digest(conn, "canonical_issue", "t.id"),
            "issue_crosswalk": digest(conn, "issue_crosswalk", "t.cv_issue_id"),
        }
    assert after == before, "sync_characters touched a table it does not own"


def test_shelf_coverage_is_not_empty(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            select count(distinct ci.gcd_issue_id)
            from character_issue chi
            join canonical_issue ci on ci.gcd_issue_id = chi.gcd_issue_id
            """
        )
        shelf_issues = cur.fetchone()[0]
        cur.execute(
            "select count(*) from canonical_character"
            " where gcd_character_id is not null"
        )
        characters = cur.fetchone()[0]
        # Every character id the credits reference is stored, named or not, so a
        # character cannot be silently skipped for having no name.
        cur.execute("select count(distinct character_id) from gcd.gcd_story_character")
        indexed_characters = cur.fetchone()[0]
        # D126: the table is the structured index *plus* the characters story text
        # names — gcd 531, the 1941 Wonder Woman, has no structured credit at all — so
        # the claim is containment, not equality: nothing the credits reference is
        # missing, and the extra rows are the ones a story named.
        cur.execute(
            "select count(*) from"
            " (select distinct character_id from gcd.gcd_story_character) s"
            " where not exists ("
            "   select 1 from canonical_character cc"
            "   where cc.gcd_character_id = s.character_id)"
        )
        missing = cur.fetchone()[0]
        cur.execute("select count(*) from canonical_character_name")
        names = cur.fetchone()[0]
    assert shelf_issues >= 1000
    assert missing == 0, f"{missing} characters the credits reference have no row"
    assert characters >= indexed_characters
    assert names > 0


# ---------------------------------------------------------------------------
# D122: a cv_link entry — the one the file states, and the one the script writes.
# ---------------------------------------------------------------------------


def test_d122_a_cv_link_is_read_by_the_loader_the_merge_uses(tmp_path: Path) -> None:
    """One parse, one place to be wrong: `character_merge.load_overrides`."""
    from longbox.character_merge import load_overrides

    path = tmp_path / "overrides.yaml"
    path.write_text(
        "cv_link:\n"
        "  - gcd: 5875\n"
        "    cv: 9052\n"
        "    note: the persona opens Batwoman\n"
        "  - gcd: gcd:6004\n"
        "    cv: 9052\n",
        encoding="utf-8",
    )
    assert load_overrides(path).cv_link == [
        (5875, 9052, "the persona opens Batwoman"),
        (6004, 9052, ""),
    ]

    # Half an entry is an error that names itself, not a silent miss.
    path.write_text("cv_link:\n  - gcd: 5875\n", encoding="utf-8")
    with pytest.raises(ValueError, match="every cv_link entry needs gcd and cv"):
        load_overrides(path)


def test_d122_the_committed_file_pins_the_kathy_row() -> None:
    """The entry D109 needed is in the repo, not only in a report."""
    from longbox.character_merge import DEFAULT_OVERRIDES, load_overrides

    links = {gcd: cv for gcd, cv, _ in load_overrides(DEFAULT_OVERRIDES).cv_link}
    assert links[5873] == 9052, f"gcd 5873 opens {links.get(5873)}, not Batwoman"
    assert 5875 not in links, f"gcd 5875 still opens {links.get(5875)}; D158 moved it"
    assert DEFAULT_OVERRIDES.exists()


def test_d122_a_recorded_cv_link_is_idempotent_and_keeps_the_prose(
    tmp_path: Path,
) -> None:
    """The script's writer: text, not a YAML round trip, so the file keeps its words."""
    from longbox.character_merge import load_overrides, record_cv_link

    path = tmp_path / "overrides.yaml"
    assert record_cv_link(path, 5875, 9052, "a note") is True
    written = path.read_text(encoding="utf-8")
    assert load_overrides(path).cv_link == [(5875, 9052, "a note")]

    # A second identical call writes nothing at all.
    assert record_cv_link(path, 5875, 9052, "a note") is False
    assert path.read_text(encoding="utf-8") == written

    # A new row joins the section without disturbing what is already there.
    assert record_cv_link(path, 6004, 9000, "second") is True
    assert load_overrides(path).cv_link == [(5875, 9052, "a note"), (6004, 9000, "second")]

    # Changing a value edits the number; the line's own comment is the owner's.
    hand = tmp_path / "hand.yaml"
    hand.write_text(
        "# the owner's prose\n"
        "cv_link:\n"
        "  - gcd: 5875       # Kathy Kane\n"
        "    cv: 81174       # Kathy's own ComicVine row\n"
        "    note: old\n",
        encoding="utf-8",
    )
    assert record_cv_link(hand, 5875, 9052, "old") is True
    edited = hand.read_text(encoding="utf-8")
    assert "  - gcd: 5875       # Kathy Kane" in edited
    assert "    cv: 9052       # Kathy's own ComicVine row" in edited
    assert "    note: old" in edited
    assert load_overrides(hand).cv_link == [(5875, 9052, "old")]


#: D134: the DC Artemis persona's GCD row, and the ComicVine page it opens.
D134_PERSONA_GCD = 6004
D134_DC_CV = 2359


def test_d134_the_cv_link_pin_is_the_thing_that_keeps_her_comicvine_row(
    tmp_path: Path,
) -> None:
    """`cv_link` is read by the merge, and it is the only reason the id survives."""
    from longbox.comicvine.characters import cv_links

    assert cv_links()[D134_PERSONA_GCD] == D134_DC_CV

    bare = tmp_path / "character_overrides.yaml"
    bare.write_text("cv_link: []\n", encoding="utf-8")
    assert D134_PERSONA_GCD not in cv_links(bare)


# ---------------------------------------------------------------------------
# D138: what the row is CALLED, from the file, and what a rebuild does with it.
# ---------------------------------------------------------------------------

#: D138: D107 renamed this row by hand; the file is what makes a rebuild print it.
D138_ARTEMIS_GCD = 6004
D138_ARTEMIS_NAME = "Artemis"
#: A GCD id no dump row carries, for the "skipped, not resurrected" half.
D138_MISSING_GCD = 9_903_801


def test_d138_a_rename_entry_is_parsed_by_the_loader_the_rebuild_uses(
    tmp_path: Path,
) -> None:
    """One parse, one place to be wrong — `character_merge.load_overrides` again."""
    from longbox.character_merge import load_overrides

    path = tmp_path / "character_overrides.yaml"
    path.write_text(
        "rename:\n"
        "  - id: gcd:6004\n"
        "    name: Artemis\n"
        "    disambiguation: of Bana-Mighdall\n"
        "    note: D107\n"
        "  - id: gcd:531\n"
        "    name: Wonder Woman\n",
        encoding="utf-8",
    )
    assert load_overrides(path).rename == [
        (6004, "Artemis", "of Bana-Mighdall", "D107"),
        (531, "Wonder Woman", None, ""),
    ]

    # A `cv:` ref is an error: the printed name belongs to a GCD row, and only a gcd
    # key finds that row before the merge has run.
    path.write_text("rename:\n  - id: cv:2359\n    name: Artemis\n", encoding="utf-8")
    with pytest.raises(ValueError, match="rename must name a gcd"):
        load_overrides(path)

    # Half an entry, and an empty name, name themselves too.
    path.write_text("rename:\n  - id: gcd:6004\n", encoding="utf-8")
    with pytest.raises(ValueError, match="every rename entry needs an id and a name"):
        load_overrides(path)
    path.write_text(
        "rename:\n  - id: gcd:6004\n    name: '  '\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="has an empty name"):
        load_overrides(path)

    # A file with no rename section parses, and renames nothing.
    path.write_text("never_merge: []\n", encoding="utf-8")
    assert load_overrides(path).rename == []
    path.write_text("", encoding="utf-8")
    assert load_overrides(path).rename == []


def test_d138_the_committed_file_names_the_artemis_row() -> None:
    """The entry D107 needs is in the repo, not only in the live table."""
    from longbox.character_merge import DEFAULT_OVERRIDES, load_overrides

    names = {gcd: name for gcd, name, _dis, _note in load_overrides(DEFAULT_OVERRIDES).rename}
    assert names[D138_ARTEMIS_GCD] == D138_ARTEMIS_NAME
    assert DEFAULT_OVERRIDES.exists()


def test_d138_a_rebuild_without_the_file_prints_the_dumps_name(conn) -> None:
    """The file is load-bearing: without it the rebuild goes back to "Wonder Woman"."""
    from longbox import characters

    with conn.transaction(force_rollback=True):
        with conn.cursor() as cur:
            cur.execute(
                "select name from canonical_character where gcd_character_id = %s",
                (D138_ARTEMIS_GCD,),
            )
            assert cur.fetchone()[0] == D138_ARTEMIS_NAME, (
                "the file's name is not in the table before this test runs"
            )

        # Fake what a file with no rename section would answer.
        real = characters.renames
        characters.renames = lambda: [(D138_MISSING_GCD, "Ghost", None)]
        try:
            result = sync_characters(conn)
        finally:
            characters.renames = real

        assert result["characters_renamed"] == 0, "a rename landed on a row it named"
        with conn.cursor() as cur:
            cur.execute(
                "select name from canonical_character where gcd_character_id = %s",
                (D138_ARTEMIS_GCD,),
            )
            assert cur.fetchone()[0] == "Wonder Woman", "the dump's name did not come back"

            cur.execute(
                "select count(*) from canonical_character where gcd_character_id = %s",
                (D138_MISSING_GCD,),
            )
            assert cur.fetchone()[0] == 0, "a rename created the row it named"


def test_d164_a_comicvine_linked_row_sorts_ahead_of_an_unlinked_one(
    conn: psycopg.Connection,
) -> None:
    """D164: the dump holds one person several times, and credits alone pick a foreign one."""
    page = search_characters(conn, "Hal Jordan", 1, 30)
    hal = [item for item in page.items if item.name == "Hal Jordan"]
    order = [item.disambiguation or "" for item in hal]
    assert "Green Lantern / Parallax / Spectre" in order, order
    assert "Lanterna Verde" in order, order
    assert order.index("Green Lantern / Parallax / Spectre") < order.index(
        "Lanterna Verde"
    ), order


# ---------------------------------------------------------------------------
# D173: the names the file takes AWAY — `drop_name`, `rename`'s other half.
# ---------------------------------------------------------------------------

#: D173: the row the dump files "Wally West" under twice, and the name it is not.
D173_SECOND_WALLY_GCD = 6485
D173_FAMILY_MEMBER_GCD = 73962
D173_WORD = "Wally West"


def _family_names(db: psycopg.Connection, gcd_character_id: int) -> set[str]:
    """What the page prints as aliases: the family's names, as `ALIASES_SQL` reads them."""
    with db.cursor() as cur:
        cur.execute(
            "select distinct btrim(n.name) "
            " from character_member m "
            " join canonical_character cc on cc.id = m.canonical_id "
            " join canonical_character p on p.gcd_character_id = m.gcd_character_id "
            " join canonical_character_name n on n.canonical_character_id = p.id "
            " where cc.gcd_character_id = %s",
            (gcd_character_id,),
        )
        return {row[0] for row in cur.fetchall()}


def test_d173_a_drop_name_entry_is_parsed_by_the_loader_the_rebuild_uses(
    tmp_path: Path,
) -> None:
    """`rename`'s shape, `rename`'s parse: one loader, and the same two errors."""
    from longbox.character_merge import load_overrides

    path = tmp_path / "character_overrides.yaml"
    path.write_text(
        "drop_name:\n"
        "  - id: gcd:6485\n"
        "    name: Wally West\n"
        "    note: D173\n"
        "  - id: gcd:73962\n"
        "    name:   Wally West   \n",
        encoding="utf-8",
    )
    assert load_overrides(path).drop_name == [
        (6485, "Wally West", "D173"),
        (73962, "Wally West", ""),
    ]

    # A `cv:` ref cannot find a `canonical_character_name` row: the names hang off a GCD
    # row, which is also what survives a rebuild.
    path.write_text("drop_name:\n  - id: cv:130018\n    name: Wally West\n", encoding="utf-8")
    with pytest.raises(ValueError, match="drop_name must name a gcd"):
        load_overrides(path)

    path.write_text("drop_name:\n  - id: gcd:6485\n", encoding="utf-8")
    with pytest.raises(ValueError, match="every drop_name entry needs an id and a name"):
        load_overrides(path)
    path.write_text("drop_name:\n  - id: gcd:6485\n    name: '  '\n", encoding="utf-8")
    with pytest.raises(ValueError, match="has an empty name"):
        load_overrides(path)

    # No section, and an empty file, both mean "nothing is taken away".
    path.write_text("rename: []\n", encoding="utf-8")
    assert load_overrides(path).drop_name == []
    path.write_text("", encoding="utf-8")
    assert load_overrides(path).drop_name == []


def test_d173_the_committed_file_takes_wally_west_off_the_second_wally() -> None:
    """Both rows the page reads the name from are in the repo, not only in the live table."""
    from longbox import characters

    dropped = set(characters.dropped_names())
    assert (D173_SECOND_WALLY_GCD, D173_WORD) in dropped, sorted(dropped)
    assert (D173_FAMILY_MEMBER_GCD, D173_WORD) in dropped, sorted(dropped)


def test_d173_the_applied_state_prints_the_dumps_name_nowhere_in_the_family(
    conn: psycopg.Connection,
) -> None:
    """The claim, on the copy: the row and its family no longer answer to "Wally West"."""
    names = _family_names(conn, D173_SECOND_WALLY_GCD)

    assert D173_WORD not in names, sorted(names)
    assert "Wallace West" in names, sorted(names)
    assert "Ace West" in names, sorted(names)
    assert 'Wallace "Ace" West' in names, sorted(names)


def test_d173_a_rebuild_without_the_file_prints_the_dumps_name_again(
    conn: psycopg.Connection,
) -> None:
    """The entry is load-bearing: a rebuild that cannot read it puts the name back."""
    from longbox import characters

    with conn.transaction(force_rollback=True):
        assert D173_WORD not in _family_names(conn, D173_SECOND_WALLY_GCD), (
            "the name is in the copy before this test runs, so nothing is proven"
        )

        real = characters.dropped_names
        characters.dropped_names = list
        try:
            result = sync_characters(conn)
        finally:
            characters.dropped_names = real

        assert result["names_inserted"] >= 1, "the rebuild did not re-derive the dump's names"
        assert D173_WORD in _family_names(conn, D173_SECOND_WALLY_GCD), (
            "the alias did not come back, so the entry is not what keeps it away"
        )


def test_d177_the_never_index_row_is_not_in_the_rebuilt_index(conn) -> None:
    """D177: a rebuild leaves the dump's "Wong" bucket out of the membership index."""
    with conn.cursor() as cur:
        cur.execute(
            "select id from canonical_character where gcd_character_id = %s", (1057,)
        )
        row = cur.fetchone()
        assert row, "the rebuild dropped a row the dump still credits"
        bucket = row[0]

        cur.execute(
            "select count(*) from character_member where gcd_character_id = %s", (1057,)
        )
        assert cur.fetchone()[0] == 0, "a rebuild wrote the bucket's membership back"

        cur.execute(
            "select count(*) from v_character_issue where canonical_id = %s", (bucket,)
        )
        assert cur.fetchone()[0] == 0, "the bucket is still drawing appearances"

        cur.execute(
            "select catalog_issues, owned_issues, read_issues from character_stats"
            " where canonical_id = %s",
            (bucket,),
        )
        assert cur.fetchone() == (0, 0, 0), "the page's counts did not fall to zero"

        # The evidence stays: the verdict reads it, and deleting it would make the row
        # unrecoverable if the owner ever takes the entry out of the file (D100).
        cur.execute(
            "select count(*) from character_issue where canonical_character_id = %s",
            (bucket,),
        )
        assert cur.fetchone()[0] > 2000, "the bucket's credit rows went with the verdict"
