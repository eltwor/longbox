"""M14b: ComicVine character credits, offline against recorded pages."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from longbox import character_stats
from longbox.comicvine.characters import (
    build_character_crosswalk,
    merge_character_credits,
)
from longbox.comicvine.client import (
    ComicVineClient,
    RecordedKeyedTransport,
    RecordingBudget,
    RequestBudget,
)
from longbox.comicvine.credits import (
    CreditSource,
    run_backfill,
    split_run,
    store_issue_credits,
    store_volume_characters,
)
from longbox.comicvine.queue import plan_character_backfill

from support import ROOT
FIXTURE = ROOT / "fixtures" / "comicvine" / "credits-sample.json"

CV_VOLUME = 9901010
CV_VOLUME_CROSSWALK = 9901010
CV_ISSUE_A = 9902001
CV_ISSUE_B = 9902002
CV_CHAR_MATCH = 9900005
CV_CHAR_ALIAS = 9900006
CV_CHAR_ONLY = 9900007
CV_PERSON = 9900004
GCD_CHAR_MATCH = 9901234
GCD_CHAR_ALIAS = 9901235
GCD_SERIES = 990999
SERIES_VOLUME = 9909980
CV_CHARACTERS = (CV_CHAR_MATCH, CV_CHAR_ALIAS, CV_CHAR_ONLY)
GCD_CHARACTERS = (GCD_CHAR_MATCH, GCD_CHAR_ALIAS)
# Every synthetic GCD id lives in this band; a failed run cannot leak one.
GCD_BAND = "gcd_character_id between 9901234 and 9901999"
# ComicVine ids are past 1.2M for issues and 198k for characters, so the
# synthetic band has to sit above the live one: an id inside it deleted a
# real character row while this milestone was being built.
CV_ISSUES = (CV_ISSUE_A, CV_ISSUE_B)


def recorded_source() -> tuple[CreditSource, RecordedKeyedTransport]:
    transport = RecordedKeyedTransport.from_file(FIXTURE)
    client = ComicVineClient("recorded", transport=transport, budget=RecordingBudget())
    return CreditSource(client), transport


def cleanup(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "delete from character_issue where canonical_character_id in ("
            "  select id from canonical_character"
            f"  where {GCD_BAND} or cv_character_id = any(%s))",
            (list(CV_CHARACTERS),),
        )
        cur.execute(
            "delete from canonical_character_name where canonical_character_id in ("
            f"  select id from canonical_character where {GCD_BAND}"
            "  or cv_character_id = any(%s))",
            (list(CV_CHARACTERS),),
        )
        cur.execute(
            f"delete from canonical_character where {GCD_BAND}"
            " or cv_character_id = any(%s)",
            (list(CV_CHARACTERS),),
        )
        cur.execute(
            "delete from character_crosswalk where cv_character_id = any(%s)",
            (list(CV_CHARACTERS),),
        )
        # A row an aborted run left with no ids left to recognise it by.
        cur.execute(
            "delete from canonical_character "
            "where gcd_character_id is null and cv_character_id is null "
            "and name like 'Synthetic %'"
        )
        cur.execute(
            "delete from cv.issue_character where cv_issue_id = any(%s)",
            (list(CV_ISSUES),),
        )
        cur.execute(
            "delete from cv.volume_character where cv_volume_id = %s", (CV_VOLUME,)
        )
        cur.execute(
            "delete from cv.issue_person where cv_issue_id = any(%s)",
            (list(CV_ISSUES),),
        )
        cur.execute(
            "delete from cv.character where cv_character_id = any(%s)",
            (list(CV_CHARACTERS),),
        )
        cur.execute("delete from cv.person where cv_person_id = %s", (CV_PERSON,))
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' and target_id = any(%s)",
            (list(CV_ISSUES),),
        )
        cur.execute(
            "delete from cv.credit_fetch where kind = 'volume' and target_id = %s",
            (CV_VOLUME,),
        )
        cur.execute(
            "delete from canonical_issue where cv_issue_id = any(%s)",
            (list(CV_ISSUES),),
        )
        cur.execute(
            "delete from issue_crosswalk where cv_issue_id = any(%s)",
            (list(CV_ISSUES),),
        )
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s", (SERIES_VOLUME,)
        )
        cur.execute(
            "delete from volume_crosswalk where cv_volume_id = %s",
            (CV_VOLUME_CROSSWALK,),
        )
        cur.execute(
            "delete from cv.request_log where requested_at < '2021-01-01T00:00:00Z'"
        )
    conn.commit()


def reset_credits(conn: psycopg.Connection) -> None:
    """Drop only what a recorded run derives, keeping the seeded GCD characters."""
    with conn.cursor() as cur:
        cur.execute(
            "delete from character_issue where canonical_character_id in ("
            f"  select id from canonical_character where {GCD_BAND}"
            "  or cv_character_id = any(%s))",
            (list(CV_CHARACTERS),),
        )
        cur.execute(
            "delete from canonical_character "
            "where gcd_character_id is null and cv_character_id = any(%s)",
            (list(CV_CHARACTERS),),
        )
        cur.execute(
            f"update canonical_character set cv_character_id = null where {GCD_BAND}",
        )
        cur.execute(
            "delete from character_crosswalk where cv_character_id = any(%s)",
            (list(CV_CHARACTERS),),
        )
        # A row an aborted run left with no ids left to recognise it by.
        cur.execute(
            "delete from canonical_character "
            "where gcd_character_id is null and cv_character_id is null "
            "and name like 'Synthetic %'"
        )
        cur.execute(
            "delete from cv.issue_character where cv_issue_id = any(%s)",
            (list(CV_ISSUES),),
        )
        cur.execute(
            "delete from cv.volume_character where cv_volume_id = %s", (CV_VOLUME,)
        )
        cur.execute(
            "delete from cv.issue_person where cv_issue_id = any(%s)",
            (list(CV_ISSUES),),
        )
        cur.execute(
            "delete from cv.character where cv_character_id = any(%s)",
            (list(CV_CHARACTERS),),
        )
        cur.execute("delete from cv.person where cv_person_id = %s", (CV_PERSON,))
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' and target_id = any(%s)",
            (list(CV_ISSUES),),
        )
        cur.execute(
            "delete from cv.credit_fetch where kind = 'volume' and target_id = %s",
            (CV_VOLUME,),
        )
    conn.commit()


def seed_pair_index(conn: psycopg.Connection) -> None:
    """The index state a fetch assumes: ComicVine's characters known, the pairs named."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into cv.character (cv_character_id, name) values "
            "(%s, 'Synthetic Batwoman'), (%s, 'Synthetic Cop Alias'), "
            "(%s, 'Synthetic Nobody') on conflict do nothing",
            (CV_CHAR_MATCH, CV_CHAR_ALIAS, CV_CHAR_ONLY),
        )
        # `v_character_issue` reaches a GCD-backed person through `character_member`,
        # and `longbox.characters` rebuilds a self-row for every GCD-backed canonical
        # row (`MEMBERS_SQL`). Seeded here because the rebuild does not run in a test.
        cur.execute(
            "insert into character_member"
            " (gcd_character_id, canonical_id, method, confidence, notes)"
            " select gcd_character_id, id, 'backfill', 1.000, 'self'"
            f" from canonical_character where {GCD_BAND}"
            " on conflict (gcd_character_id) do nothing"
        )
    conn.commit()
    build_character_crosswalk(conn)


def free_gcd_issues(conn: psycopg.Connection, count: int) -> list[int]:
    with conn.cursor() as cur:
        cur.execute(
            "select g.id from gcd.gcd_issue g "
            "where not exists ("
            "  select 1 from canonical_issue ci where ci.gcd_issue_id = g.id"
            ") order by g.id limit %s",
            (count,),
        )
        return [row[0] for row in cur.fetchall()]


def seed(conn: psycopg.Connection) -> list[int]:
    cleanup(conn)
    gcd_issues = free_gcd_issues(conn, len(CV_ISSUES))
    assert len(gcd_issues) == len(CV_ISSUES)
    with conn.cursor() as cur:
        # The GCD side. One character matches ComicVine by name, one only by alias.
        cur.execute(
            "insert into canonical_character "
            "(gcd_character_id, name, language_id) values (%s, 'Synthetic Batwoman', 25)",
            (GCD_CHAR_MATCH,),
        )
        cur.execute(
            "insert into canonical_character "
            "(gcd_character_id, name, language_id) values (%s, 'Synthetic Cop', 25)",
            (GCD_CHAR_ALIAS,),
        )
        cur.execute(
            "insert into canonical_character_name "
            "(canonical_character_id, name) "
            "select id, 'Synthetic Cop Alias' from canonical_character "
            "where gcd_character_id = %s",
            (GCD_CHAR_ALIAS,),
        )
        # The ComicVine side.
        cur.execute(
            "insert into cv.character (cv_character_id, name) values "
            "(%s, 'Synthetic Batwoman'), (%s, 'Synthetic Cop Alias'), "
            "(%s, 'Synthetic Nobody')",
            (CV_CHAR_MATCH, CV_CHAR_ALIAS, CV_CHAR_ONLY),
        )
        # Owned volume and the shelf rows its issues hang off.
        cur.execute(
            "insert into volume_crosswalk "
            "(cv_volume_id, gcd_series_id, method, confidence) "
            "values (%s, %s, 'manual', 1.0)",
            (CV_VOLUME_CROSSWALK, GCD_SERIES),
        )
        cur.execute(
            "insert into canonical_series (cv_volume_id, gcd_series_id, name) "
            "values (%s, %s, 'Synthetic Series')",
            (SERIES_VOLUME, GCD_SERIES),
        )
        for cv_issue, gcd_issue in zip(CV_ISSUES, gcd_issues, strict=True):
            cur.execute(
                "insert into issue_crosswalk "
                "(cv_issue_id, gcd_issue_id, method, confidence) "
                "values (%s, %s, 'manual', 1.0)",
                (cv_issue, gcd_issue),
            )
            cur.execute(
                "insert into canonical_issue "
                "(cv_issue_id, gcd_issue_id, canonical_series_id) "
                "select %s, %s, id from canonical_series where cv_volume_id = %s",
                (cv_issue, gcd_issue, SERIES_VOLUME),
            )
    conn.commit()
    return gcd_issues


@pytest.fixture(scope="module")
def conn():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    with psycopg.connect(url) as connection:
        with connection.cursor() as cur:
            cur.execute("select to_regclass('cv.character')")
            if cur.fetchone()[0] is None:
                pytest.skip("run python scripts/migrate.py for migration 0011")
            cur.execute("select to_regclass('gcd.gcd_issue')")
            if cur.fetchone()[0] is None:
                pytest.skip("the GCD dump is not loaded")
        seed(connection)
        yield connection
        cleanup(connection)


def test_volume_characters_are_stored_with_counts(conn) -> None:
    reset_credits(conn)
    source, _ = recorded_source()
    page = source.volume_characters(CV_VOLUME)
    assert [character_id for character_id, _, _ in page.characters] == [
        CV_CHAR_MATCH,
        CV_CHAR_ONLY,
    ]

    written = store_volume_characters(conn, page)

    assert written["rows_inserted"] == 2
    with conn.cursor() as cur:
        cur.execute(
            "select character_id, count from ("
            "  select cv_character_id as character_id, appearance_count as count"
            "  from cv.volume_character where cv_volume_id = %s) x"
            " order by character_id",
            (CV_VOLUME,),
        )
        assert cur.fetchall() == [(CV_CHAR_MATCH, 7), (CV_CHAR_ONLY, 2)]
        cur.execute(
            "select name from cv.character where cv_character_id = %s",
            (CV_CHAR_ONLY,),
        )
        assert cur.fetchone()[0] == "Synthetic Nobody"
        cur.execute(
            "select count(*) from cv.credit_fetch where kind = 'volume' and target_id = %s",
            (CV_VOLUME,),
        )
        assert cur.fetchone()[0] == 1


def test_issue_credits_are_stored(conn) -> None:
    reset_credits(conn)
    source, _ = recorded_source()
    page = source.issue_credits(CV_ISSUE_A)
    assert set(page.characters) == {
        (CV_CHAR_MATCH, "Synthetic Batwoman"),
        (CV_CHAR_ALIAS, "Synthetic Cop Alias"),
    }

    written = store_issue_credits(conn, page)

    assert written["rows_inserted"] == 2
    assert written["people_created"] == 1
    with conn.cursor() as cur:
        cur.execute(
            "select cv_character_id from cv.issue_character "
            "where cv_issue_id = %s order by cv_character_id",
            (CV_ISSUE_A,),
        )
        assert [row[0] for row in cur.fetchall()] == [CV_CHAR_MATCH, CV_CHAR_ALIAS]
        cur.execute(
            "select p.name, ip.role from cv.issue_person ip "
            "join cv.person p on p.cv_person_id = ip.cv_person_id "
            "where ip.cv_issue_id = %s",
            (CV_ISSUE_A,),
        )
        assert cur.fetchall() == [("Synthetic Writer", "writer")]
        cur.execute(
            "select count(*) from cv.credit_fetch where kind = 'issue' and target_id = %s",
            (CV_ISSUE_A,),
        )
        assert cur.fetchone()[0] == 1


def test_second_recorded_run_inserts_nothing(conn) -> None:
    reset_credits(conn)
    source, _transport = recorded_source()
    plan = plan_character_backfill(
        conn, volume_ids=[CV_VOLUME], issue_ids=list(CV_ISSUES)
    )
    assert len(plan.volume_calls) == 1
    assert len(plan.issue_calls) == 2

    first = run_backfill(
        conn,
        source,
        plan,
        len(plan.volume_calls),
        len(plan.issue_calls),
        progress=lambda *a, **k: None,
    )
    assert first.volume_calls_made == 1
    assert first.issue_calls_made == 2
    assert first.volume_character_rows == 2
    assert first.issue_character_rows == 3
    assert first.stopped is None

    # The queue remembers the pages, so the next plan asks for nothing.
    replay = plan_character_backfill(
        conn, volume_ids=[CV_VOLUME], issue_ids=list(CV_ISSUES)
    )
    assert replay.volume_calls == []
    assert replay.issue_calls == []

    second = run_backfill(conn, source, replay, 0, 0, progress=lambda *a, **k: None)
    assert second.volume_calls_made == 0
    assert second.issue_calls_made == 0
    assert second.volume_character_rows == 0
    assert second.issue_character_rows == 0
    assert second.characters_created == 0
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue_character where cv_issue_id = any(%s)",
            (list(CV_ISSUES),),
        )
        assert cur.fetchone()[0] == 3
        cur.execute(
            "select count(*) from cv.credit_fetch where target_id = any(%s)",
            (list(CV_ISSUES),),
        )
        assert cur.fetchone()[0] == 2


def test_budget_guard_stops_before_calling(conn) -> None:
    reset_credits(conn)
    frozen = datetime(2020, 6, 1, 12, 0, tzinfo=UTC)
    cleanup_request_log(conn)
    with conn.cursor() as cur:
        for offset in range(200):
            cur.execute(
                "insert into cv.request_log (requested_at, endpoint, status) "
                "values (%s, 'issue/4000-synthetic/', 200)",
                (frozen - timedelta(minutes=offset),),
            )
    conn.commit()

    probe = RequestBudget(conn, clock=lambda: frozen)
    # Rows are only lower-bounded by the clock, so older real rows count too.
    assert probe.hourly_count() >= probe.limit
    volume_limit, issue_limit, stop = split_run(
        1, 10, probe.hourly_count(), probe.limit
    )
    assert (volume_limit, issue_limit) == (0, 0)
    assert stop == "the rolling hour cannot hold the volume calls"

    # And the queue itself refuses before it calls, not after: no new log rows.
    _source, transport = recorded_source()
    plan = plan_character_backfill(conn, volume_ids=[CV_VOLUME])
    assert len(plan.volume_calls) == 1
    budget = RequestBudget(conn, clock=lambda: frozen, wait_on_limit=False, max_calls=1)
    client = ComicVineClient("recorded", transport=transport, budget=budget)
    totals = run_backfill(
        conn, CreditSource(client), plan, 1, 0, progress=lambda *a, **k: None
    )
    assert totals.stopped
    assert totals.volume_calls_made == 0
    assert transport.requested == []
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from cv.credit_fetch where kind = 'volume' and target_id = %s",
            (CV_VOLUME,),
        )
        assert cur.fetchone()[0] == 0
    cleanup_request_log(conn)


def cleanup_request_log(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "delete from cv.request_log where requested_at < '2021-01-01T00:00:00Z'"
        )
    conn.commit()


def test_crosswalk_has_method_confidence_and_orphans(conn) -> None:
    reset_credits(conn)
    source, _ = recorded_source()
    store_issue_credits(conn, source.issue_credits(CV_ISSUE_A))
    store_issue_credits(conn, source.issue_credits(CV_ISSUE_B))

    build_character_crosswalk(conn)

    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id, method, confidence::float8, orphaned_at "
            "from character_crosswalk where cv_character_id = %s",
            (CV_CHAR_MATCH,),
        )
        assert cur.fetchone()[:3] == (GCD_CHAR_MATCH, "exact", pytest.approx(0.95))
        cur.execute(
            "select gcd_character_id, method, confidence::float8 "
            "from character_crosswalk where cv_character_id = %s",
            (CV_CHAR_ALIAS,),
        )
        assert cur.fetchone()[:3] == (GCD_CHAR_ALIAS, "fuzzy", pytest.approx(0.85))
        cur.execute(
            "select count(*) from character_crosswalk where cv_character_id = %s",
            (CV_CHAR_ONLY,),
        )
        assert cur.fetchone()[0] == 0

        # A rebuild of the GCD index drops the character (no appearances left):
        # the crosswalk row is marked and kept, not deleted.
        cur.execute(
            "delete from canonical_character where gcd_character_id = %s",
            (GCD_CHAR_MATCH,),
        )
    conn.commit()
    build_character_crosswalk(conn)
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id, orphaned_at from character_crosswalk "
            "where cv_character_id = %s",
            (CV_CHAR_MATCH,),
        )
        gcd_character_id, orphaned_at = cur.fetchone()
        assert gcd_character_id == GCD_CHAR_MATCH
        assert orphaned_at is not None
        # ... and it comes back when the target does.
        cur.execute(
            "insert into canonical_character "
            "(gcd_character_id, name, language_id) "
            "values (%s, 'Synthetic Batwoman', 25)",
            (GCD_CHAR_MATCH,),
        )
    conn.commit()
    build_character_crosswalk(conn)
    with conn.cursor() as cur:
        cur.execute(
            "select orphaned_at from character_crosswalk where cv_character_id = %s",
            (CV_CHAR_MATCH,),
        )
        assert cur.fetchone()[0] is None
        cur.execute(
            "select count(*) from canonical_character where gcd_character_id = any(%s)",
            (list(GCD_CHARACTERS),),
        )
        assert cur.fetchone()[0] == 2, "a crosswalk row never drops a GCD character"


def test_merge_keeps_both_sources(conn) -> None:
    reset_credits(conn)
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_issue_id from canonical_issue where cv_issue_id = %s",
            (CV_ISSUE_A,),
        )
        gcd_issue_a = cur.fetchone()[0]

    source, _ = recorded_source()
    store_issue_credits(conn, source.issue_credits(CV_ISSUE_A))
    store_issue_credits(conn, source.issue_credits(CV_ISSUE_B))
    build_character_crosswalk(conn)

    # GCD already has this character on this issue, with a story grain.
    with conn.cursor() as cur:
        cur.execute(
            "insert into character_issue "
            "(canonical_character_id, gcd_issue_id, source, story_count) "
            "select id, %s, 'gcd', 3 from canonical_character "
            "where gcd_character_id = %s",
            (gcd_issue_a, GCD_CHAR_MATCH),
        )
    conn.commit()

    merged = merge_character_credits(conn)

    with conn.cursor() as cur:
        cur.execute(
            "select chi.source, chi.story_count "
            "from character_issue chi "
            "join canonical_character cc on cc.id = chi.canonical_character_id "
            "where cc.gcd_character_id = %s and chi.gcd_issue_id = %s "
            "order by chi.source",
            (GCD_CHAR_MATCH, gcd_issue_a),
        )
        rows = cur.fetchall()
        # D68 made ComicVine the fallback list rather than a second opinion: where GCD
        # already credits the issue, the ComicVine row for it is not written at all, so
        # the pair is one row rather than two. This assertion predates D68 and has been
        # failing since it landed (checked at D75 against HEAD); the rule that holds is
        # the one asserted here, and the D68 suite pins the same thing on live data.
        assert rows == [("gcd", 3)]
        assert merged["comicvine_rows_inserted"] > 0

        # A ComicVine character with no GCD match gets its own row.
        cur.execute(
            "select gcd_character_id, name from canonical_character "
            "where cv_character_id = %s",
            (CV_CHAR_ONLY,),
        )
        gcd_character_id, name = cur.fetchone()
        assert gcd_character_id is None
        assert name == "Synthetic Nobody"
        cur.execute(
            "select count(*) from character_issue chi "
            "join canonical_character cc on cc.id = chi.canonical_character_id "
            "where cc.cv_character_id = %s and chi.source = 'comicvine'",
            (CV_CHAR_ONLY,),
        )
        assert cur.fetchone()[0] == 1

    # Idempotent: the same merge again writes nothing new.
    again = merge_character_credits(conn)
    assert again["comicvine_rows_inserted"] == 0
    assert again["comicvine_rows_cleared"] == 0
    assert again["characters_created"] == 0


def test_merge_writes_nothing_outside_its_own_tables(conn) -> None:
    reset_credits(conn)

    def snapshot() -> dict[str, tuple]:
        with conn.cursor() as cur:
            result: dict[str, tuple] = {}
            cur.execute(
                "select md5(string_agg(t::text, '|' order by t.canonical_issue_id)),"
                " count(*) from user_issue_read t"
            )
            result["user_issue_read"] = cur.fetchone()
            cur.execute(
                "select md5(string_agg(t::text, '|' order by t.id)), count(*) "
                "from canonical_issue t"
            )
            result["canonical_issue"] = cur.fetchone()
            cur.execute(
                "select md5(string_agg(t::text, '|' order by t.cv_issue_id)), count(*) "
                "from issue_crosswalk t"
            )
            result["issue_crosswalk"] = cur.fetchone()
            cur.execute(
                "select md5(string_agg(t::text, '|' order by t.id)), count(*) "
                "from canonical_edition t"
            )
            result["canonical_edition"] = cur.fetchone()
            cur.execute(
                "select md5(string_agg(t::text, '|' order by t.canonical_edition_id,"
                " t.canonical_issue_id)), count(*) from edition_issue t"
            )
            result["edition_issue"] = cur.fetchone()
            cur.execute(
                "select md5(string_agg(t::text, '|' order by t.canonical_character_id,"
                " t.gcd_issue_id)), count(*) from character_issue t "
                "where t.source = 'gcd'"
            )
            result["gcd_character_rows"] = cur.fetchone()
            return result

    before = snapshot()
    assert before["user_issue_read"][1] > 0
    merge_character_credits(conn)
    after = snapshot()
    assert after == before, "the merge wrote outside the tables it owns"


def test_a_stored_page_projects_its_cast_where_the_page_reads_it(conn) -> None:
    """D94: the fetch writes the ComicVine cast into `character_issue`, not only `cv.*`."""
    reset_credits(conn)
    seed_pair_index(conn)
    with conn.cursor() as cur:
        cur.execute("select coalesce(max(requested_at), now()) from cv.request_log")
        log_mark_at = cur.fetchone()[0]
        cur.execute(
            "select gcd_issue_id from issue_crosswalk "
            "where cv_issue_id = %s and orphaned_at is null",
            (CV_ISSUE_A,),
        )
        gcd_issue = cur.fetchone()[0]
    source, _ = recorded_source()

    written = store_issue_credits(conn, source.issue_credits(CV_ISSUE_A))

    assert written["rows_inserted"] == 2
    assert written["character_issues_inserted"] == 2, "the cast was not projected"
    assert written["character_issues_cleared"] == 0
    with conn.cursor() as cur:
        cur.execute(
            "select cc.name from character_issue chi"
            " join canonical_character cc on cc.id = chi.canonical_character_id"
            " where chi.gcd_issue_id = %s and chi.source = 'comicvine'"
            " order by cc.name",
            (gcd_issue,),
        )
        assert [row[0] for row in cur.fetchall()] == [
            "Synthetic Batwoman",
            "Synthetic Cop",
        ]
        # And the page's own reader agrees: one row per person, labelled ComicVine.
        cur.execute(
            "select cc.name, vi.source, vi.on_shelf from v_character_issue vi"
            " join canonical_character cc on cc.id = vi.canonical_id"
            " where vi.issue_id = %s order by cc.name",
            (gcd_issue,),
        )
        assert cur.fetchall() == [
            ("Synthetic Batwoman", "comicvine", True),
            ("Synthetic Cop", "comicvine", True),
        ]

    # A credited character the index cannot name is *not* invented here: an early
    # ComicVine-only row would block its own GCD pairing later (see
    # `merge_character_credits`'s linking step). Issue B credits exactly such a person.
    second_page = store_issue_credits(conn, source.issue_credits(CV_ISSUE_B))
    assert second_page["rows_inserted"] == 1
    assert second_page["character_issues_inserted"] == 0
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from canonical_character where cv_character_id = %s",
            (CV_CHAR_ONLY,),
        )
        assert cur.fetchone()[0] == 0, "the projection invented a person"
        cur.execute(
            "select count(*) from cv.issue_character where cv_issue_id = %s",
            (CV_ISSUE_B,),
        )
        assert cur.fetchone()[0] == 1, "the credit itself was not stored"

    # Twice is once: the delete is scoped to this issue and the insert conflicts with
    # nothing, so a refetch writes no row in either direction.
    again = store_issue_credits(conn, source.issue_credits(CV_ISSUE_A), overwrite=True)
    assert again["character_issues_inserted"] == 0
    assert again["character_issues_cleared"] == 0
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from character_issue"
            " where gcd_issue_id = %s and source = 'comicvine'",
            (gcd_issue,),
        )
        assert cur.fetchone()[0] == 2, "a refetch lost or doubled the cast"
        # The projection is local: it spent nothing and asked for nothing. Counted from
        # this page's own mark, not the rolling hour — the hour may already hold a
        # sanctioned call from the milestone that ran before (D134's one portrait).
        cur.execute(
            "select count(*) from cv.request_log where requested_at > %s",
            (log_mark_at,),
        )
        assert cur.fetchone()[0] == 0


def test_a_pair_gcd_already_credits_is_not_written_twice(conn) -> None:
    """D94: one row per (person, issue) — the projection refuses a pair GCD has."""
    reset_credits(conn)
    seed_pair_index(conn)
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_issue_id from issue_crosswalk "
            "where cv_issue_id = %s and orphaned_at is null",
            (CV_ISSUE_A,),
        )
        gcd_issue = cur.fetchone()[0]
        cur.execute(
            "select id from canonical_character where gcd_character_id = %s",
            (GCD_CHAR_MATCH,),
        )
        matched = cur.fetchone()[0]
        cur.execute(
            "insert into character_issue"
            " (canonical_character_id, gcd_issue_id, source, story_count, basis)"
            " values (%s, %s, 'gcd', 1, 'text')",
            (matched, gcd_issue),
        )
    conn.commit()
    source, _ = recorded_source()

    written = store_issue_credits(conn, source.issue_credits(CV_ISSUE_A))

    assert written["character_issues_inserted"] == 1, "the refused pair was written"
    with conn.cursor() as cur:
        cur.execute(
            "select cc.name, chi.source from character_issue chi"
            " join canonical_character cc on cc.id = chi.canonical_character_id"
            " where chi.gcd_issue_id = %s order by cc.name",
            (gcd_issue,),
        )
        assert cur.fetchall() == [
            ("Synthetic Batwoman", "gcd"),
            ("Synthetic Cop", "comicvine"),
        ]
        # One row for her, not two: the label is GCD's and the count cannot double.
        cur.execute(
            "select count(*) from character_issue"
            " where gcd_issue_id = %s and canonical_character_id = %s",
            (gcd_issue, matched),
        )
        assert cur.fetchone()[0] == 1
        # And the page's view says GCD, because that is the row that exists.
        cur.execute(
            "select source from v_character_issue"
            " where issue_id = %s and canonical_id = %s",
            (gcd_issue, matched),
        )
        assert cur.fetchone()[0] == "gcd"


# ---------------------------------------------------------------------------
# D75: the pick among rows that share a name, and the owner's pen.
#
# Pure: no connection, no fixture, no server. What the live database cannot say is
# exactly what these cases say — every ComicVine character in the dump has an empty
# `real_name`, so the disambiguation rule fires only on rows built by hand.
# ---------------------------------------------------------------------------


def candidate(gcd: int, name: str, disambiguation: str = "", language: int | None = 25):
    from longbox.comicvine.characters import Candidate

    return Candidate(
        gcd_id=gcd, name=name, disambiguation=disambiguation, language_id=language
    )


def test_the_candidate_that_names_the_real_name_wins() -> None:
    """Two Supermans, one ComicVine row that knows the man behind the cape."""
    from longbox.comicvine.characters import choose

    clark = candidate(20, "Superman", "Clark Kent / Kal-El / Kal-L")
    jon = candidate(6557, "Superman", "Jon Kent, Lois and Clark's son")
    by_gcd = {row.gcd_id: row for row in (clark, jon)}
    pick = choose("Superman", "Clark Kent", [jon, clark], by_gcd, [])
    assert pick.gcd_id == 20
    assert pick.method == "exact"
    assert "real_name" in pick.notes


def test_a_relation_tie_to_the_real_name_row_is_evidence_too() -> None:
    """The row that never repeats the name can still be the one GCD ties to it."""
    from longbox.comicvine.characters import choose

    clark = candidate(20, "Superman", "Kal-El")
    jon = candidate(6557, "Superman", "Jon Kent")
    named = candidate(99, "Clark Kent", "Superman")
    by_gcd = {row.gcd_id: row for row in (clark, jon, named)}
    # "Superman | Kal-El" is an alias of the row actually filed "Clark Kent".
    pick = choose("Superman", "Clark Kent", [jon, clark], by_gcd, [(2, 20, 99)])
    assert pick.gcd_id == 20
    assert "relations tie it" in pick.notes


def test_a_mantle_is_demoted_but_the_people_under_it_are_not() -> None:
    """`identity also held by` demotes the armour; Tony Stark and Jim Rhodes stay."""
    from longbox.comicvine.characters import choose

    mantle = candidate(1, "Iron Man", "")
    stark = candidate(2, "Iron Man", "Tony Stark")
    rhodes = candidate(3, "Iron Man", "Jim Rhodes", language=22)
    by_gcd = {row.gcd_id: row for row in (mantle, stark, rhodes)}
    links = [(4, 1, 2), (4, 1, 3)]
    from longbox.comicvine.characters import score_candidate

    mantle_score, mantle_why = score_candidate(mantle, "", by_gcd, links)
    assert mantle_score < 0
    assert any("mantle" in line for line in mantle_why)
    # ... and the two men under the armour score nothing against each other.
    assert score_candidate(stark, "", by_gcd, links)[0] == 0
    pick = choose("Iron Man", "", [mantle, stark, rhodes], by_gcd, links)
    assert pick.gcd_id == 2
    assert (pick.method, pick.confidence) == ("exact", 0.95)


def test_with_no_evidence_the_old_rule_still_answers() -> None:
    """English first, then the lowest id: deterministic, as it was before D75."""
    from longbox.comicvine.characters import choose

    french = candidate(10, "Mera", "Aquaman's wife", language=34)
    english = candidate(7452, "Mera", "of Atlantis")
    other = candidate(8000, "Mera", "unspecified")
    by_gcd = {row.gcd_id: row for row in (french, english, other)}
    pick = choose("Mera", "", [french, english, other], by_gcd, [])
    assert (pick.gcd_id, pick.method, pick.confidence) == (7452, "exact", 0.95)
    assert "nothing separates them" in pick.notes


def test_a_pin_is_written_where_the_reader_can_check_it() -> None:
    """gcd 20 has no row in this dump, so the pin lands on its live republished-as row."""
    from longbox.comicvine.characters import Pin, resolve_pin

    pin = Pin(cv=1807, gcd=20, note="comics.org/issue/45491/ lists /character/20/")
    live = {6053, 6557}
    links = [(1, 20, 6053), (1, 6557, 44072)]
    target, note = resolve_pin(pin, live, links)
    assert target == 6053
    assert "gcd 20 has no live row" in note
    assert "comics.org/issue/45491/" in note
    # A pin whose row is live is written as it stands.
    assert resolve_pin(Pin(cv=1, gcd=6557, note="n"), live, links) == (6557, "n")


def test_the_pin_file_is_read_and_a_missing_one_is_not_an_error(tmp_path: Path) -> None:
    from longbox.comicvine.characters import load_pins

    assert load_pins(tmp_path / "absent.yaml") == []
    path = tmp_path / "pins.yaml"
    path.write_text(
        "crosswalk:\n  - cv: 1807\n    gcd: 20\n    note: Clark Kent\n", encoding="utf-8"
    )
    pins = load_pins(path)
    assert [(pin.cv, pin.gcd, pin.note) for pin in pins] == [(1807, 20, "Clark Kent")]


# ---------------------------------------------------------------------------
# D122: the owner's cv_link pin, and the two derivation steps that used to undo it.
# ---------------------------------------------------------------------------

#: A band of ids no live row holds: three pinned GCD rows, one control, four
#: ComicVine ids for the crosswalk and two for the pins themselves.
D122_PINNED_GCD = (9_902_401, 9_902_402, 9_902_403)
D122_CONTROL_GCD = 9_902_404
D122_CV = (9_900_028, 9_900_029, 9_900_034, 9_900_035, 9_900_036, 9_900_037, 9_900_038, 9_900_040)
D122_OVERRIDES = """\
# The owner's pen, as `merge_character_credits` reads it.
cv_link:
  - gcd: 9902401
    cv: 9900029
    note: the apply step
  - gcd: 9902402
    cv: 9900036
    note: the nulling step
  - gcd: 9902403
    cv: 9900038
    note: the re-pick step
"""


def seed_d122(conn: psycopg.Connection) -> None:
    """Four shapes, one per statement: apply, nulling, re-pick, and a control."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into canonical_character (gcd_character_id, cv_character_id, name)"
            " values (%s, null, 'Synthetic Pinned'), (%s, %s, 'Synthetic Pinned'),"
            " (%s, %s, 'Synthetic Pinned'), (%s, null, 'Synthetic Control')",
            (
                D122_PINNED_GCD[0],
                D122_PINNED_GCD[1],
                D122_CV[4],
                D122_PINNED_GCD[2],
                D122_CV[6],
                D122_CONTROL_GCD,
            ),
        )
        cur.execute(
            "insert into character_crosswalk"
            " (cv_character_id, gcd_character_id, method, confidence, notes) values"
            " (%s, %s, 'exact', 0.99, 'D122 fixture'),"
            " (%s, %s, 'exact', 0.99, 'D122 fixture'),"
            " (%s, %s, 'exact', 0.99, 'D122 fixture'),"
            " (%s, %s, 'exact', 0.99, 'D122 fixture'),"
            " (%s, %s, 'exact', 0.99, 'D122 fixture')",
            (
                D122_CV[0],
                D122_PINNED_GCD[0],
                D122_CV[2],
                D122_PINNED_GCD[1],
                D122_CV[3],
                D122_PINNED_GCD[1],
                D122_CV[5],
                D122_PINNED_GCD[2],
                D122_CV[7],
                D122_CONTROL_GCD,
            ),
        )


def d122_cv_id(conn: psycopg.Connection, gcd: int) -> int | None:
    with conn.cursor() as cur:
        cur.execute(
            "select cv_character_id from canonical_character where gcd_character_id = %s",
            (gcd,),
        )
        return cur.fetchone()[0]


def test_d122_a_pinned_cv_link_survives_every_step_of_the_merge(
    conn, tmp_path: Path
) -> None:
    """Revert one guard and its own shape fails: apply, nulling, re-pick, in order."""
    overrides = tmp_path / "character_overrides.yaml"
    overrides.write_text(D122_OVERRIDES, encoding="utf-8")
    log_mark = request_log_count(conn)
    try:
        with conn.transaction(force_rollback=True):
            seed_d122(conn)

            merged = merge_character_credits(conn, overrides)
            assert merged["cv_links_applied"] == 1, (
                "the apply step wrote " + str(merged["cv_links_applied"]) + " pins, not 1"
            )

            # 2. the pin the crosswalk cannot confirm, with two pairs so no re-pick
            assert d122_cv_id(conn, D122_PINNED_GCD[1]) == D122_CV[4], (
                "the nulling step took a pinned ComicVine id away"
            )
            # 3. the pin `min(cv)` would have overwritten
            assert d122_cv_id(conn, D122_PINNED_GCD[2]) == D122_CV[6], (
                "the re-pick step overwrote a pinned ComicVine id"
            )
            # 1. the row that had no ComicVine id at all
            assert d122_cv_id(conn, D122_PINNED_GCD[0]) == D122_CV[1], (
                "the apply step did not write the pinned ComicVine id"
            )
            # 4. and the rule still derives what nothing pins
            assert d122_cv_id(conn, D122_CONTROL_GCD) == D122_CV[7], (
                "a row with no pin stopped being linked by min(cv)"
            )
    finally:
        conn.rollback()

    assert request_log_count(conn) == log_mark, "the merge spent ComicVine budget"


def request_log_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


def test_d122_the_kathy_row_keeps_its_batwoman_link_across_a_real_merge(conn) -> None:
    """D158's decision, through the code that used to revert it."""
    from longbox.character_merge import DEFAULT_OVERRIDES, load_overrides

    pins = {gcd: cv for gcd, cv, _ in load_overrides(DEFAULT_OVERRIDES).cv_link}
    assert pins[5873] == 9052, "the file no longer pins Batwoman's row"
    assert 5875 not in pins, "the file still pins the Kathy Kane row to Batwoman"
    log_mark = request_log_count(conn)
    try:
        with conn.transaction(force_rollback=True):
            with conn.cursor() as cur:
                cur.execute(
                    "select cv_character_id from canonical_character"
                    " where gcd_character_id = 5873"
                )
                assert cur.fetchone()[0] == 9052, "the copy is not in D158's state"

            merged = merge_character_credits(conn)
            assert merged["cv_links_applied"] == 0, (
                "the pin was re-written; the row already held it"
            )

            with conn.cursor() as cur:
                # Keyed on the GCD row, not on the canonical id: a rebuild moves
                # ids (D101), and the pin is about the row that survives one.
                cur.execute(
                    "select cv_character_id, name from canonical_character"
                    " where gcd_character_id = 5873"
                )
                cv_id, name = cur.fetchone()
                cur.execute(
                    "select cv_character_id from canonical_character"
                    " where gcd_character_id = 5875"
                )
                kathy_cv = cur.fetchone()[0]
    finally:
        conn.rollback()

    assert cv_id == 9052, f"{name} opens ComicVine {cv_id}, not Batwoman"
    assert kathy_cv == 81174, (
        f"the Kathy Kane row opens {kathy_cv}, not her own entry 81174 — the derivation"
        " re-picks it, and a null here would be a row with no ComicVine link at all"
    )
    assert request_log_count(conn) == log_mark, "the merge spent ComicVine budget"


def test_d122_the_script_writes_the_entry_it_pins(conn, tmp_path: Path, monkeypatch) -> None:
    """`scripts/archive/d109_kathy_cv.py` and the files cannot disagree, or drift apart."""
    import importlib.util

    from longbox.character_merge import DEFAULT_OVERRIDES, load_overrides

    spec = importlib.util.spec_from_file_location(
        "d109_kathy_cv", ROOT / "scripts" / "archive" / "d109_kathy_cv.py"
    )
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    report = script.correct(conn, apply=True)
    assert report["batwoman_cv"] == script.BATWOMAN_CV == 9052
    assert report["kathy_cv"] == script.KATHY_CV == 81174
    assert report["cv_link_written"] is False
    assert report["changed"] == 0

    # The files say the same thing the rows do, and a file that stopped would be refused:
    # `cv_links()` reads the committed file through the loader the merge itself uses, so
    # pointing that loader at a bare file is what a wrong pin looks like.
    links = {gcd: cv for gcd, cv, _ in load_overrides(DEFAULT_OVERRIDES).cv_link}
    assert links[script.BATWOMAN_GCD] == script.BATWOMAN_CV
    assert script.KATHY_GCD not in links

    bare = tmp_path / "character_overrides.yaml"
    bare.write_text("cv_link: []\n", encoding="utf-8")
    monkeypatch.setattr(script, "cv_links", dict)
    with pytest.raises(SystemExit):
        script.correct(conn, apply=True)
    assert bare.read_text(encoding="utf-8") == "cv_link: []\n"

# --- D126: the Wonder Woman pin, and the credits that stopped moving ---------------

D126_DIANA = 33055372
D126_GCD = 531
D126_ARTEMIS = 34292017
D126_ARTEMIS_GCD = 6004
D126_CV = 2048


def test_d126_the_committed_file_pins_comicvines_wonder_woman_to_diana() -> None:
    """The pin is a file, so it survives a rebuild that no code ran for."""
    from longbox.comicvine.characters import DEFAULT_OVERRIDES, load_pins

    pins = {pin.cv: pin.gcd for pin in load_pins(DEFAULT_OVERRIDES)}
    assert pins[D126_CV] == D126_GCD, (
        "cv 2048 is still resolved by the derived pass, which picks Artemis: "
        + str(pins.get(D126_CV))
    )


def crosswalk_pair(conn: psycopg.Connection, cv_id: int) -> tuple | None:
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id, method, confidence, orphaned_at is null"
            " from character_crosswalk where cv_character_id = %s",
            (cv_id,),
        )
        return cur.fetchone()


def projected_person(conn: psycopg.Connection, cv_id: int) -> set[int]:
    """The people a ComicVine character's credits project onto, as `CREDITED_SQL` reads it."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select distinct coalesce(m.id, o.id)
            from cv.issue_character x
            left join character_crosswalk cw
              on cw.cv_character_id = x.cv_character_id and cw.orphaned_at is null
            left join canonical_character m on m.gcd_character_id = cw.gcd_character_id
            left join canonical_character o on o.cv_character_id = x.cv_character_id
            where x.cv_character_id = %s and coalesce(m.id, o.id) is not null
            """,
            (cv_id,),
        )
        return {row[0] for row in cur.fetchall()}


def test_d126_the_pin_beats_the_derived_pair_and_keeps_dianas_credits(conn, tmp_path: Path) -> None:
    """D110's first half, end to end: crosswalk, then the merge that reads it."""
    from longbox.comicvine.characters import load_pins

    unpinned = tmp_path / "character_crosswalk_overrides.yaml"
    unpinned.write_text("crosswalk: []\n", encoding="utf-8")
    assert not load_pins(unpinned), "the fixture file is supposed to pin nothing"
    log_mark = request_log_count(conn)
    try:
        with conn.transaction(force_rollback=True):
            # 1. What the rules decide on their own, with the owner's pen removed.
            #
            # The row is reset to the derived shape first: a `manual` row is sticky by
            # design (`where method <> 'manual'`), so seeding the crosswalk earlier in
            # this file can leave the pinned answer behind, and a test that inherited it
            # would be asserting its own setup rather than the rules.
            with conn.cursor() as cur:
                cur.execute(
                    "update character_crosswalk set method = 'exact', confidence = 0.950"
                    " where cv_character_id = %s and method = 'manual'",
                    (D126_CV,),
                )
            build_character_crosswalk(conn, unpinned)
            derived = crosswalk_pair(conn, D126_CV)
            assert derived is not None and derived[1] != "manual", (
                "without the file the pair is supposed to be a guess, not a decision: "
                + str(derived)
            )

            # 2. The committed file, which has the last word.
            build_character_crosswalk(conn)
            pinned = crosswalk_pair(conn, D126_CV)
            assert pinned is not None
            gcd, method, confidence, live = pinned
            assert (gcd, method, live) == (D126_GCD, "manual", True), (
                f"cv {D126_CV} resolves as {pinned}, not to Diana by the owner's pen"
            )
            assert float(confidence) == 1.0

            # 3. The projection: a ComicVine credit for 2048 is Diana's, not Artemis's.
            assert projected_person(conn, D126_CV) == {D126_DIANA}, (
                "2048's credits project onto " + str(projected_person(conn, D126_CV))
            )

            # 4. The merge keeps her ComicVine id and refuses Artemis her own.
            merge_character_credits(conn)
            with conn.cursor() as cur:
                cur.execute(
                    "select cv_character_id from canonical_character"
                    " where gcd_character_id = %s",
                    (D126_GCD,),
                )
                assert cur.fetchone()[0] == D126_CV, "the merge nulled Diana's cv id"
                cur.execute(
                    "select cv_character_id from canonical_character"
                    " where gcd_character_id = %s",
                    (D126_ARTEMIS_GCD,),
                )
                # D134 re-pinned this line: Artemis used to carry no ComicVine id at
                # all, and now carries her own (4005-2359). What must never happen is
                # her taking Diana's, which is the row the merge re-picks without a pin.
                assert cur.fetchone()[0] == 2359, "Artemis took Diana's ComicVine row"
    finally:
        conn.rollback()

    assert request_log_count(conn) == log_mark, "the passes spent ComicVine budget"


def test_d126_the_d107_script_is_an_assertion_and_holds(conn) -> None:
    """`scripts/archive/d107_artemis.py` writes nothing now; its checks are the pin (c)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "d107_artemis", ROOT / "scripts" / "archive" / "d107_artemis.py"
    )
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    log_mark = request_log_count(conn)
    try:
        with conn.transaction(force_rollback=True):
            build_character_crosswalk(conn)
            # The view the script also checks against: a crosswalk build moves which
            # person a ComicVine credit belongs to, and the counts are counts of that.
            character_stats.recompute(conn, dry_run=False, measure=False)
            checks = script.report(conn)
    finally:
        conn.rollback()

    failed = [f"{check.name} ({check.detail})" for check in checks if not check.ok]
    assert not failed, "the assertion script reports: " + "; ".join(failed)
    assert request_log_count(conn) == log_mark


# --- D134: the Artemis bundle, and the publisher gate ------------------------------
#
# The owner's #/characters/33056501 — no portrait, an odd description, X-Men and Deadpool
# appearances on a DC character, and Red Hood and the Outlaws unlinked from the real
# Artemis page — was one wrong pair doing all of it: both ComicVine "Artemis" rows
# pointed at gcd 5465, the Marvel one. The fix is two files and one script, so this half
# asserts what they decide and what the write does.

D134_DC_CV = 2359
D134_MARVEL_CV = 72361
D134_MEMBER_GCD = 6005
D134_MARVEL_GCD = 5465
D134_PERSONA_GCD = 6004
D134_PERSONA = 34292017
D134_MARVEL_PERSONA = 33056501
#: gcd 6005's single `republished as` link: the French duplicate the pin must not reach.
D134_FRENCH_GCD = 32586


def d134_script():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "d134_artemis", ROOT / "scripts" / "archive" / "d134_artemis.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def d134_counts(conn: psycopg.Connection) -> dict[str, int]:
    """ComicVine rows on the two personas, per person — the block's before/after numbers."""
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from character_issue"
            " where canonical_character_id = %s and source = 'comicvine'",
            (D134_PERSONA,),
        )
        persona = cur.fetchone()[0]
        cur.execute(
            "select count(*) from character_issue"
            " where canonical_character_id = %s and source = 'comicvine'",
            (D134_MARVEL_PERSONA,),
        )
        marvel = cur.fetchone()[0]
    return {"persona_cv_rows": int(persona), "marvel_cv_rows": int(marvel)}


def persona_issue_count(
    conn: psycopg.Connection, canonical_id: int, cv_character_id: int
) -> int:
    """How many of that ComicVine character's stored issues this person appears on."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select count(distinct ci.gcd_issue_id)
            from cv.issue_character x
            join canonical_issue ci on ci.cv_issue_id = x.cv_issue_id
            join issue_crosswalk iw
              on iw.cv_issue_id = x.cv_issue_id and iw.orphaned_at is null
            join character_issue g
              on g.gcd_issue_id = ci.gcd_issue_id
             and g.canonical_character_id = %s
            where x.cv_character_id = %s and ci.gcd_issue_id is not null
            """,
            (canonical_id, cv_character_id),
        )
        return int(cur.fetchone()[0])


def test_d134_the_committed_files_decide_both_artemis_rows() -> None:
    """Three decisions, three files: the two pins, the fold, and the persona's cv link."""
    from longbox.character_merge import DEFAULT_OVERRIDES as CHARACTER_FILE
    from longbox.character_merge import load_overrides
    from longbox.comicvine.characters import DEFAULT_OVERRIDES, load_pins

    pins = {pin.cv: pin.gcd for pin in load_pins(DEFAULT_OVERRIDES)}
    assert pins[D134_DC_CV] == D134_MEMBER_GCD, (
        f"cv {D134_DC_CV} resolves as {pins.get(D134_DC_CV)}, not the DC row "
        f"{D134_MEMBER_GCD} — the Marvel Artemis is {D134_MARVEL_GCD}"
    )
    assert pins[D134_MARVEL_CV] == D134_MARVEL_GCD, (
        "the Marvel persona would be left with no ComicVine row of its own: "
        + str(pins.get(D134_MARVEL_CV))
    )

    overrides = load_overrides(CHARACTER_FILE)
    assert (("gcd", D134_PERSONA_GCD), D134_MEMBER_GCD) in [
        (keep, member) for keep, member, _ in overrides.merge
    ], "gcd 6005 is not folded into the DC persona"
    assert (D134_PERSONA_GCD, D134_DC_CV) in [
        (gcd, cv) for gcd, cv, _ in overrides.cv_link
    ], "the DC persona would lose its ComicVine id on the next credits run"


def test_d134_a_pin_to_a_member_row_lands_before_a_republished_as_link(
    conn: psycopg.Connection,
) -> None:
    """The ordering hazard D134 found: 6005 has no canonical row of its own."""
    from longbox.comicvine.characters import (
        LIVE_CHARACTERS_SQL,
        RELATION_OTHER_PERSON,
        RELATION_SAME_PERSON,
        RELATIONS_SQL,
        Pin,
        resolve_pin,
    )

    pin = Pin(D134_DC_CV, D134_MEMBER_GCD, "D134")
    with conn.transaction(force_rollback=True):
        # The copy is a snapshot and may already hold the member row; the hazard is the
        # state *before* it exists, so the test makes that state rather than assuming it.
        with conn.cursor() as cur:
            cur.execute(
                "delete from character_member where gcd_character_id = %s",
                (D134_MEMBER_GCD,),
            )
            cur.execute(LIVE_CHARACTERS_SQL)
            live = {int(row[0]) for row in cur.fetchall()}
            cur.execute(
                RELATIONS_SQL, (sorted(RELATION_SAME_PERSON | RELATION_OTHER_PERSON),)
            )
            links = [(int(row[0]), int(row[1]), int(row[2])) for row in cur.fetchall()]

        assert D134_MEMBER_GCD not in live, "the copy already had a member row"
        wrong, note = resolve_pin(pin, live, links)
        assert wrong == D134_FRENCH_GCD, f"the pin resolved as {wrong} instead"
        assert "republished" in note, note

        # The member row is what makes the row an identity a pin may name.
        assert resolve_pin(pin, live | {D134_MEMBER_GCD}, links) == (D134_MEMBER_GCD, "D134")


def test_d134_the_bundle_moves_the_dc_credits_off_the_marvel_persona(
    conn: psycopg.Connection,
) -> None:
    """The write, on the copy: both pins, the fold, the cv id, and the re-projection."""
    script = d134_script()
    log_mark = request_log_count(conn)
    try:
        with conn.transaction(force_rollback=True):
            result = script.apply(conn, portrait_call=False, commit=False)

            assert crosswalk_pair(conn, D134_DC_CV)[:2] == (D134_MEMBER_GCD, "manual")
            assert crosswalk_pair(conn, D134_MARVEL_CV)[:2] == (D134_MARVEL_GCD, "manual")
            with conn.cursor() as cur:
                cur.execute(
                    "select canonical_id, method from character_member"
                    " where gcd_character_id = %s",
                    (D134_MEMBER_GCD,),
                )
                assert cur.fetchone() == (D134_PERSONA, "manual")
                cur.execute(
                    "select cv_character_id from canonical_character where id = %s",
                    (D134_PERSONA,),
                )
                assert cur.fetchone()[0] == D134_DC_CV

            # The projection is the point: `CREDITED_SQL` resolves 2359 to her now.
            assert projected_person(conn, D134_DC_CV) == {D134_PERSONA}, (
                "2359's credits project onto " + str(projected_person(conn, D134_DC_CV))
            )
            # The copy is a snapshot of a database D134 has been applied to, so the
            # numbers are the end state's rather than a delta's: every one of DC
            # Artemis's projected credits is hers, and the Marvel persona holds none of
            # them (its own 188 GCD rows are evidence and stay).
            #
            # D152: the number of rows that *say* `comicvine` is 13, not 46, and that is
            # not a loss. D143's `text:` pin on gcd 6004 landed on live after this test
            # was written, so 33 of those 46 issues now carry the persona's own story-text
            # row, and `CREDITED_SQL` will not write a second row for a person the issue
            # already credits (D68b). The appearances are the same 46 issues either way,
            # which is what this asks.
            after = d134_counts(conn)
            assert persona_issue_count(conn, D134_PERSONA, D134_DC_CV) == 46, after
            assert after["marvel_cv_rows"] == 0, (
                "the Marvel persona still holds DC Artemis's credits: " + str(after)
            )
            assert result["issues_reprojected"] == 46, result

            # Idempotent: the pins are the same two rows, the fold the same row, and
            # every re-projection a no-op.
            again = script.apply(conn, portrait_call=False, commit=False)
            assert (again["rows_inserted"], again["rows_cleared"]) == (0, 0), again
            assert again["linked"] == 0, again
    finally:
        conn.rollback()
    assert request_log_count(conn) == log_mark, "the bundle spent ComicVine budget"


def test_d134_a_candidate_from_another_publisher_loses_to_one_from_ours() -> None:
    """The gate, on rows: when the publisher can tell two same-named rows apart, it does."""
    from longbox.comicvine.characters import Candidate, choose, publisher_keys

    ours = publisher_keys(["DC Comics"])
    dc_row = Candidate(D134_MEMBER_GCD, "Artemis", "Wonder Woman / Requiem", 25)
    marvel_row = Candidate(D134_MARVEL_GCD, "Artemis", "Lindsey Stirling's Artemis", 25)
    by_gcd = {row.gcd_id: row for row in (dc_row, marvel_row)}
    published = {
        D134_MEMBER_GCD: publisher_keys(["DC"]),
        D134_MARVEL_GCD: publisher_keys(["Marvel"]),
    }

    # Reverting the gate: the lower id wins, which is the wrong woman.
    assert choose("Artemis", "", [dc_row, marvel_row], by_gcd, []).gcd_id == D134_MARVEL_GCD

    pick = choose(
        "Artemis",
        "",
        [dc_row, marvel_row],
        by_gcd,
        [],
        cv_publishers=ours,
        candidate_publishers=published,
    )
    assert pick.gcd_id == D134_MEMBER_GCD


def test_d134_a_bucket_with_no_same_publisher_candidate_keeps_todays_answer() -> None:
    """Where the publisher cannot discriminate, nothing moves — the guard the dump forces."""
    from longbox.comicvine.characters import Candidate, choose, publisher_keys

    ours = publisher_keys(["DC Comics"])
    dc_row = Candidate(D134_MEMBER_GCD, "Artemis", "Wonder Woman / Requiem", 25)
    marvel_row = Candidate(D134_MARVEL_GCD, "Artemis", "Lindsey Stirling's Artemis", 25)
    by_gcd = {row.gcd_id: row for row in (dc_row, marvel_row)}

    pick = choose(
        "Artemis",
        "",
        [dc_row, marvel_row],
        by_gcd,
        [],
        cv_publishers=ours,
        candidate_publishers={D134_MEMBER_GCD: frozenset(), D134_MARVEL_GCD: publisher_keys(["Marvel"])},
    )
    # Both rows are still candidates and today's tie-break answers — no row is lost.
    assert pick.gcd_id == D134_MARVEL_GCD


#: D152: ComicVine's Joker, the row the owner made the survivor, and the row the word
#: reached before the decision.
D152_CV = 1702
D152_SURVIVOR_GCD = 32472
D152_OLD_GCD = 33298


def test_d152_the_committed_files_move_the_joker_pair_to_the_dc_row() -> None:
    """One decision in three files: the pair, the cv link, and the word."""
    from longbox.character_merge import DEFAULT_OVERRIDES as CHARACTER_FILE
    from longbox.character_merge import load_overrides
    from longbox.comicvine.characters import DEFAULT_OVERRIDES, load_pins

    pins = {pin.cv: pin.gcd for pin in load_pins(DEFAULT_OVERRIDES)}
    assert pins[D152_CV] == D152_SURVIVOR_GCD, (
        f"cv {D152_CV} resolves as {pins.get(D152_CV)}, not the DC-labelled row "
        f"{D152_SURVIVOR_GCD} — the owner's decision moves it off {D152_OLD_GCD}"
    )

    overrides = load_overrides(CHARACTER_FILE)
    assert (D152_SURVIVOR_GCD, D152_CV) in [
        (gcd, cv) for gcd, cv, _ in overrides.cv_link
    ], "the surviving row would lose its ComicVine id on the next credits run"
    words = {name: gcd for name, gcd, _ in overrides.text}
    assert words["joker"] == D152_SURVIVOR_GCD, (
        f"the story-text pin still names {words.get('joker')}"
    )


# --- D226: ComicVine's Hawkgirl is Kendra Saunders, not Shiera Sanders Hall -----------
#
# The owner's report on 2026-12-10 (`#/issues/3898610`, JLA 2007 #4): "this 'Hawkgirl'
# credit lists to Hawkiglr by name of Shiera Sanders Hall, but it shouldve been Kendra
# Saunders". One decision in three files, and the second half is the one this test cannot
# see: Shiera is three pages and Kendra has none, so the files also say who is one woman
# and who is the other.

D226_CV = 6903
D226_KENDRA_GCD = 12311
D226_SHIERA_GCD = 5418
D226_SHIERA_FILINGS = (7227, 53612, 53614, 45859, 45855)
D226_SHAPES = ("hawkgirl", "kendra saunders", "kendra")


def test_d226_the_committed_files_move_comicvines_hawkgirl_to_kendra() -> None:
    """The pair, the cv link, the words, and the two pages Shiera and Kendra are."""
    from longbox.character_merge import DEFAULT_OVERRIDES as CHARACTER_FILE
    from longbox.character_merge import load_overrides
    from longbox.comicvine.characters import DEFAULT_OVERRIDES, load_pins

    pins = {pin.cv: pin.gcd for pin in load_pins(DEFAULT_OVERRIDES)}
    assert pins[D226_CV] == D226_KENDRA_GCD, (
        f"cv {D226_CV} resolves as {pins.get(D226_CV)}, not Kendra Saunders's row "
        f"{D226_KENDRA_GCD} — the derived pass leaves it on Shiera's {D226_SHIERA_GCD}"
    )

    overrides = load_overrides(CHARACTER_FILE)
    assert (D226_KENDRA_GCD, D226_CV) in [
        (gcd, cv) for gcd, cv, _ in overrides.cv_link
    ], "Kendra's page would lose its ComicVine id on the next credits run"

    words = {name: gcd for name, gcd, _ in overrides.text}
    for shape in D226_SHAPES:
        assert words[shape] == D226_KENDRA_GCD, (
            f"the story-text pin for {shape!r} still names {words.get(shape)}"
        )

    alone = {ref[1] for ref, _note in overrides.stand_alone}
    assert D226_KENDRA_GCD in alone, (
        "Kendra's row has no canonical row at all; stand_alone is what creates it (D142)"
    )
    assert D226_SHIERA_GCD in alone, "Shiera's page is not anchored to one row"

    folds = {(keep, member) for keep, member, _note in overrides.merge}
    for member in D226_SHIERA_FILINGS:
        assert (("gcd", D226_SHIERA_GCD), member) in folds, (
            f"gcd {member} is still its own page instead of Shiera's"
        )
    floors = {(keep, member) for keep, member, _note in overrides.never}
    assert (("gcd", D226_SHIERA_GCD), D226_KENDRA_GCD) in floors, (
        "nothing stops a later pass folding Kendra onto Shiera"
    )
