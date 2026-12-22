"""D53 done-check: the character counts are materialized, and identical."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from typing import Any

import httpx
import psycopg
import pytest
from longbox import character_stats
from longbox.api import characters as characters_api
from longbox.character_stats import drift
from longbox.characters import sync_characters
from longbox.comicvine.characters import merge_issue_credits

from tests.user_state import Touched, restoring

from support import BACKEND, ROOT, database_url

SECRET = "d53-character-stats-secret"

#: The tables this file writes. `character_stats` is derived but written by the API's
#: refresh, so it is a user table for the purposes of teardown.
MARK_TABLES = ("user_issue_read", "character_stats")

#: The view's own counts, computed here rather than by importing the module's SQL: a
#: test that asked the module what the module does would prove nothing.
VIEW_COUNTS_SQL = """
select count(*),
       count(*) filter (where vi.on_shelf),
       count(*) filter (where vi.read)
  from v_character_issue vi
 where vi.canonical_id = %s
"""


SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": None}


#: The source's own log, read once as this module's connection opens: no endpoint in
#: this file may ask ComicVine anything, so the mark has to be the same at the end.
SOURCE_MARK: dict[str, tuple[int, int]] = {}


@pytest.fixture(scope="module")
def db(server: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(database_url()) as conn:
        SOURCE_MARK["before"] = request_log_mark(conn)
        yield conn


def request_log_mark(db: psycopg.Connection) -> tuple[int, int]:
    with db.cursor() as cur:
        cur.execute("select count(*), coalesce(max(id), 0) from cv.request_log")
        count, newest = cur.fetchone()
    return int(count), int(newest)


def view_counts(db: psycopg.Connection, character_id: int) -> tuple[int, int, int]:
    with db.cursor() as cur:
        cur.execute(VIEW_COUNTS_SQL, (character_id,))
        catalog, owned, read = cur.fetchone()
    return int(catalog), int(owned), int(read)


def stats_row(
    db: psycopg.Connection, character_id: int
) -> tuple[int, int, int, int] | None:
    with db.cursor() as cur:
        cur.execute(
            "select catalog_issues, owned_issues, read_issues, persona_shelf_issues"
            " from character_stats where canonical_id = %s",
            (character_id,),
        )
        row = cur.fetchone()
    return None if row is None else tuple(int(value) for value in row)


def an_unread_shelf_issue(db: psycopg.Connection) -> tuple[int, list[int]]:
    """A shelf issue nobody has read, and the characters who appear in it."""
    with db.cursor() as cur:
        cur.execute(
            "select ci.id, array_agg(distinct vi.canonical_id)"
            " from canonical_issue ci"
            " join v_character_issue vi on vi.issue_id = ci.gcd_issue_id"
            " where exists (select 1 from issue_crosswalk ic"
            "                where ic.gcd_issue_id = ci.gcd_issue_id"
            "                  and ic.orphaned_at is null)"
            "   and not exists (select 1 from user_issue_read r"
            "                    where r.canonical_issue_id = ci.id)"
            " group by ci.id"
            " having count(distinct vi.canonical_id) >= 2"
            " order by count(distinct vi.canonical_id) desc, ci.id"
            " limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "no unread shelf issue has two characters; nothing to move"
    return int(row[0]), [int(value) for value in row[1]]


def test_the_table_agrees_with_the_view(db: psycopg.Connection) -> None:
    """Every view character has a row, and a sample of them carries the view's counts."""
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from v_character_issue vi"
            " where not exists (select 1 from character_stats s"
            "                    where s.canonical_id = vi.canonical_id)"
        )
        missing = int(cur.fetchone()[0])
        # A deterministic slice, not the first page: the ordering-worst characters
        # (the ones with the most appearances) are the ones a lazy aggregate would
        # get wrong.
        cur.execute(
            "select canonical_id, catalog_issues, owned_issues, read_issues"
            " from character_stats where catalog_issues > 0"
            " order by catalog_issues desc, canonical_id limit 200"
        )
        sampled = cur.fetchall()
        cur.execute(
            "select canonical_id, catalog_issues, owned_issues, read_issues"
            " from character_stats where catalog_issues > 0"
            " order by canonical_id limit 200 offset 30000"
        )
        sampled += cur.fetchall()

    assert missing == 0, f"{missing} characters have no stats row"
    assert len(sampled) >= 200, "the sample came back short"
    wrong = []
    for character_id, catalog, owned, read in sampled:
        truth = view_counts(db, int(character_id))
        if truth != (int(catalog), int(owned), int(read)):
            wrong.append((character_id, (catalog, owned, read), truth))
    assert not wrong, f"{len(wrong)} rows disagree with the view, e.g. {wrong[:3]}"


def test_d97_no_character_disagrees_with_the_view(db: psycopg.Connection) -> None:
    """D97's pin: every character's three counts, compared with the view."""
    report = drift(db)
    assert report.missing == 0, f"{report.missing} characters have no stats row"
    assert report.extra == 0, f"{report.extra} rows claim appearances nothing holds"
    assert report.changed == 0, f"{report.changed} characters disagree with the view"
    assert report.persona_missing == 0, report
    assert report.persona_changed == 0, report
    assert report.characters > 0, "the view is empty; nothing was compared"


def test_a_read_mark_moves_the_number_and_unmarking_moves_it_back(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The write path, end to end: mark, refresh, agree, unmark, agree again."""
    issue_id, character_ids = an_unread_shelf_issue(db)
    before = {cid: stats_row(db, cid) for cid in character_ids}
    needs_a_row = [cid for cid, row in before.items() if row is None]
    assert not needs_a_row, f"no stats row for {needs_a_row[:3]}"

    with restoring(db, MARK_TABLES) as touched:
        touched.add("user_issue_read", issue_id)
        touched.add_all("character_stats", [(cid,) for cid in character_ids])

        marked = client.put(f"/issues/{issue_id}/read")
        assert marked.status_code == 200, marked.text

        # The refresh ran inside the endpoint's transaction, so the row is already
        # right by the time the response is written.
        for character_id in character_ids:
            _, _, read_truth = view_counts(db, character_id)
            assert int(before[character_id][2]) + 1 == read_truth
            assert stats_row(db, character_id)[2] == read_truth
            detail = client.get(f"/characters/{character_id}")
            assert detail.status_code == 200, detail.text
            assert detail.json()["read_issues"] == read_truth

        cleared = client.delete(f"/issues/{issue_id}/read")
        assert cleared.status_code == 200, cleared.text
        for character_id in character_ids:
            assert stats_row(db, character_id) == before[character_id]
            detail = client.get(f"/characters/{character_id}")
            assert detail.json()["read_issues"] == before[character_id][2]


def a_small_unread_volume(db: psycopg.Connection) -> tuple[int, list[int], list[int]]:
    """A shelf volume with unread issues, those issues, and the characters on them."""
    with db.cursor() as cur:
        cur.execute(
            "select cs.cv_volume_id"
            " from canonical_issue ci"
            " join canonical_series cs on cs.id = ci.canonical_series_id"
            " left join user_issue_read r on r.canonical_issue_id = ci.id"
            " where cs.cv_volume_id is not null"
            " group by cs.cv_volume_id"
            " having count(*) between 2 and 8"
            "    and count(*) filter (where r.canonical_issue_id is null) >= 1"
            " order by count(*) filter (where r.canonical_issue_id is null) desc, 1"
            " limit 1"
        )
        row = cur.fetchone()
        assert row is not None, "no small volume on the shelf still has an unread issue"
        volume = int(row[0])
        cur.execute(
            "select ci.id, ci.gcd_issue_id"
            " from canonical_issue ci"
            " join canonical_series cs on cs.id = ci.canonical_series_id"
            " left join user_issue_read r on r.canonical_issue_id = ci.id"
            " where cs.cv_volume_id = %s and r.canonical_issue_id is null",
            (volume,),
        )
        unread = cur.fetchall()
    issue_ids = [int(issue) for issue, _ in unread]
    gcd_ids = [int(gcd) for _, gcd in unread if gcd is not None]
    characters = character_stats.characters_on(db, gcd_ids)
    assert characters, "the volume's unread issues credit nobody; nothing to move"
    return volume, issue_ids, characters


def test_d97_a_bulk_read_mark_recounts_the_volume_s_characters(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D97: "Mark all read" writes a mark per issue, and every count follows."""
    volume, issue_ids, character_ids = a_small_unread_volume(db)
    before = {cid: stats_row(db, cid) for cid in character_ids}

    with restoring(db, MARK_TABLES) as touched:
        for issue_id in issue_ids:
            touched.add("user_issue_read", issue_id)
        touched.add_all("character_stats", [(cid,) for cid in character_ids])

        marked = client.post(f"/volumes/{volume}/read-all")
        assert marked.status_code == 200, marked.text
        assert marked.json()["marked"] == len(issue_ids), marked.json()

        # The recount ran inside the endpoint's transaction, so the table is already
        # the view's by the time the response is written.
        moved = 0
        for character_id in character_ids:
            truth = view_counts(db, character_id)
            counted = stats_row(db, character_id)
            assert counted[:3] == truth, (
                f"character {character_id} is counted {counted[:3]} and appears {truth}"
            )
            if before[character_id] is None or before[character_id][:3] != truth:
                moved += 1
        assert moved, "the mark moved no character's count; there was nothing to prove"


#: `character_issue` is derived data, not a user table, so D42's registry does not
#: hold it: the fixture below takes one issue's ComicVine cast out and puts it back
#: itself, and recounts what it touched before it leaves.
CAST_COLUMNS = (
    "canonical_character_id, gcd_issue_id, story_count, source, basis, role,"
    " story_id, story_type"
)


def a_read_issue_with_a_projected_cast(db: psycopg.Connection) -> tuple[int, int]:
    """A read shelf issue that already carries a projected ComicVine cast."""
    with db.cursor() as cur:
        cur.execute(
            "select ci.cv_issue_id, ci.gcd_issue_id"
            " from user_issue_read r"
            " join canonical_issue ci on ci.id = r.canonical_issue_id"
            " join character_issue g on g.gcd_issue_id = ci.gcd_issue_id"
            "                      and g.source = 'comicvine'"
            " group by 1, 2"
            " order by count(*), 1"
            " limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "no read issue carries a projected cast"
    return int(row[0]), int(row[1])


def test_d97_a_projected_cast_recounts_the_issue_s_characters(
    db: psycopg.Connection,
) -> None:
    """D97: D94's projection writes `character_issue` rows, and the counts follow."""
    cv_issue, gcd_issue = a_read_issue_with_a_projected_cast(db)
    with db.cursor() as cur:
        cur.execute(
            f"select {CAST_COLUMNS} from character_issue"
            " where source = 'comicvine' and gcd_issue_id = %s",
            (gcd_issue,),
        )
        cast = cur.fetchall()
        cur.execute(
            "delete from character_issue"
            " where source = 'comicvine' and gcd_issue_id = %s",
            (gcd_issue,),
        )
    db.commit()
    characters = set(character_stats.characters_on(db, [gcd_issue]))

    with restoring(db, MARK_TABLES) as touched:
        try:
            projected = merge_issue_credits(db, cv_issue)
            assert projected["comicvine_rows_inserted"], projected
            characters |= set(character_stats.characters_on(db, [gcd_issue]))
            touched.add_all("character_stats", [(cid,) for cid in characters])
            for character_id in sorted(characters):
                counted = stats_row(db, character_id)
                assert counted[:3] == view_counts(db, character_id), (
                    f"character {character_id} is counted {counted[:3]} after the cast"
                    " was projected"
                )
        finally:
            with db.cursor() as cur:
                cur.executemany(
                    f"insert into character_issue ({CAST_COLUMNS})"
                    " values (%s, %s, %s, %s, %s, %s, %s, %s)"
                    " on conflict do nothing",
                    cast,
                )
            db.commit()

    # The cast is back, so the table is the view's again: a fixture that took real
    # rows apart owes the database the count those rows make, not just their return.
    character_stats.refresh_characters(db, sorted(characters))
    db.commit()


def test_the_landing_orders_by_the_same_counts(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The most-read grid's numbers and order are the table's, and the table is the view's."""
    response = client.get("/characters/most-read", params={"limit": 24, "offset": 0})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["items"], "the landing has no cards"
    reads = [item["read_issues"] for item in payload["items"]]
    assert reads == sorted(reads, reverse=True), "the grid is not ordered by reads"
    for item in payload["items"]:
        character_id = item["canonical_character_id"]
        _catalog, owned, read = view_counts(db, character_id)
        assert (item["read_issues"], item["owned_issues"]) == (read, owned)
        row = stats_row(db, character_id)
        assert (row[2], row[1]) == (read, owned)


def test_the_browse_statement_answers_the_generic_one(db: psycopg.Connection) -> None:
    """The empty-query fast path returns exactly the rows the generic statement does."""
    for scope, limit in (("all", 50), ("shelf", 16), ("catalog", 16)):
        params = {
            "pat": "%%",
            "exact": "",
            "prefix": "%",
            "scope": scope,
            "limit": limit,
            "offset": 0,
        }
        with db.cursor() as cur:
            cur.execute(characters_api.SEARCH_BROWSE_SQL, params)
            browse = cur.fetchall()
            cur.execute(characters_api.SEARCH_SQL, params)
            generic = cur.fetchall()
        assert len(browse) == limit, f"{scope}: the browse statement returned a short page"
        assert browse == generic, f"{scope}: the fast path disagrees with the generic one"


#: D101's four cases, with ids far outside the live range and a name that no ingest
#: will ever produce. `character_member` and `canonical_character` are the only tables
#: the fixture writes; `restoring` deletes exactly these keys at teardown.
FIXTURE_TABLES = ("canonical_character", "character_member")
NAMELESS = 990_101_001
PERSON = 990_101_002
ORPHAN = 990_101_003
COMICVINE_ONLY = 990_101_004
FIXTURE_CHARACTERS = (NAMELESS, PERSON, ORPHAN, COMICVINE_ONLY)
#: The membership row's own key: the GCD character it folds.
FIXTURE_MEMBER = 990_101_101


def a_controlled_family(db: psycopg.Connection, touched: Touched) -> None:
    """D101: the four shapes the two statements have to read identically."""
    with db.cursor() as cur:
        cur.executemany(
            "insert into canonical_character"
            " (id, gcd_character_id, name, cv_character_id)"
            " values (%s, %s, %s, %s)",
            [
                (NAMELESS, 990_101_101, "", None),
                (PERSON, 990_101_102, "D101 Fixture Person", None),
                (ORPHAN, 990_101_103, "D101 Fixture Orphan", None),
                (COMICVINE_ONLY, None, "D101 Fixture ComicVine Only", 990_101_104),
            ],
        )
        cur.execute(
            "insert into character_member"
            " (gcd_character_id, canonical_id, method, confidence, notes)"
            " values (%s, %s, 'person', 1.0, 'D101 fixture')",
            (FIXTURE_MEMBER, PERSON),
        )
    db.commit()
    touched.add_all("canonical_character", [(cid,) for cid in FIXTURE_CHARACTERS])
    touched.add("character_member", FIXTURE_MEMBER)


def both_statements(db: psycopg.Connection) -> dict[str, dict[int, tuple]]:
    """Every row of each statement for an empty term, indexed by character id."""
    params = {
        "pat": "%%",
        "exact": "",
        "prefix": "%",
        "scope": "all",
        "limit": 100_000,
        "offset": 0,
    }
    with db.cursor() as cur:
        cur.execute(characters_api.SEARCH_BROWSE_SQL, params)
        browse = {row[0]: row for row in cur.fetchall()}
        cur.execute(characters_api.SEARCH_SQL, params)
        generic = {row[0]: row for row in cur.fetchall()}
    return {"browse": browse, "generic": generic}


def test_d101_the_empty_term_ranks_a_person_by_their_own_name(
    db: psycopg.Connection,
) -> None:
    """A nameless relative must not drag a named person to the top of the browse page."""
    with restoring(db, FIXTURE_TABLES) as touched:
        a_controlled_family(db, touched)
        rows = both_statements(db)
        browse, generic = rows["browse"], rows["generic"]

        assert PERSON in browse and PERSON in generic, "the person is missing from a page"
        assert browse[PERSON][-1] == 1, "browse ranked a named person as nameless"
        assert generic[PERSON][-1] == 1, (
            "the generic statement ranked a named person as nameless"
        )
        assert generic[PERSON] == browse[PERSON], "the two statements disagree on the row"
        # The nameless persona itself is absorbed into the person, so neither lists it.
        assert NAMELESS not in browse and NAMELESS not in generic


def test_d101_a_character_with_no_membership_row_is_still_findable(
    db: psycopg.Connection,
) -> None:
    """Membership is how a family is discovered, not how a character may exist."""
    term = {
        "pat": "%d101 fixture orphan%",
        "exact": "d101 fixture orphan",
        "prefix": "d101 fixture orphan%",
        "scope": "all",
        "limit": 20,
        "offset": 0,
    }
    with restoring(db, FIXTURE_TABLES) as touched:
        a_controlled_family(db, touched)
        rows = both_statements(db)
        assert ORPHAN in rows["browse"], "browse lost a character"
        assert ORPHAN in rows["generic"], "an empty term lost a character with no member row"

        with db.cursor() as cur:
            cur.execute(characters_api.SEARCH_SQL, term)
            found = [row[0] for row in cur.fetchall()]
            cur.execute(characters_api.SEARCH_TOTALS_SQL, term)
            shelf_total, catalog_total = cur.fetchone()
        assert found == [ORPHAN], "a term search must find a character with no member row"
        assert shelf_total + catalog_total == 1, "the totals must count the same row"


def test_the_cli_dry_run_reports_no_drift() -> None:
    """`python -m longbox.character_stats` measures the table and writes nothing."""
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
    result = subprocess.run(
        [sys.executable, "-m", "longbox.character_stats"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    report: dict[str, Any] = json.loads(result.stdout.strip().splitlines()[-1])
    assert report["applied"] is False
    assert report["missing"] == 0, report
    assert report["extra"] == 0, report
    assert report["changed"] == 0, report
    assert report["persona_missing"] == 0, report
    assert report["persona_changed"] == 0, report
    assert report["characters"] > 0, report


def test_a_rebuild_of_canonical_character_leaves_the_counts_correct(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D56: the cascade is fine as long as the rebuild pairs it with a refresh."""
    with db.cursor() as cur:
        cur.execute(
            "select cc.id from canonical_character cc"
            " where cc.gcd_character_id is not null"
            "   and exists (select 1 from character_stats s"
            "                where s.canonical_id = cc.id and s.catalog_issues > 0)"
            " order by cc.gcd_character_id limit 40"
        )
        band = [int(row[0]) for row in cur.fetchall()]
    assert len(band) == 40, "the shelf lost the characters this test needs"
    for character in band:
        assert view_counts(db, character)[0] > 0

    with db.transaction(force_rollback=True):
        with db.cursor() as cur:
            cur.execute("delete from canonical_character where id = any(%s)", (band,))
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from character_stats where canonical_id = any(%s)",
                (band,),
            )
            assert cur.fetchone()[0] == 0, "the cascade left counts behind"

        summary = sync_characters(db)
        assert summary["stats_rebuilt"] is True, "the rebuild did not refresh the counts"

        report = drift(db)
        assert report.missing == 0, f"the rebuild left characters without counts: {report}"
        assert report.extra == 0, f"the rebuild left stale counts behind: {report}"
        assert report.changed == 0, f"the rebuild left wrong counts behind: {report}"
        assert report.persona_missing == 0, report
        assert report.persona_changed == 0, report

    # Rolled back: the live table is as it was, and what the API serves is the view.
    assert drift(db).total == 0
    sample = band[0]
    _catalog, owned, read = view_counts(db, sample)
    detail = client.get(f"/characters/{sample}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert (body["owned_issues"], body["read_issues"]) == (owned, read), body


def test_no_endpoint_asked_a_source(db: psycopg.Connection) -> None:
    """Everything above reads local tables: `cv.request_log` has not moved."""
    assert request_log_mark(db) == SOURCE_MARK["before"]
