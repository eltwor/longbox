"""M13: editions are derived from GCD reprint links, not from a hand list."""

from __future__ import annotations

import os

import psycopg
import pytest
from dotenv import load_dotenv
from longbox.editions import sync_editions

ROOT = os.path.dirname(os.path.dirname(__file__))
load_dotenv(os.path.join(ROOT, ".env"))

# The reversed join (shelf issue as the *target* of a reprint) lands here. If a
# future change makes the module that number, the direction is backwards.
REVERSED_JOIN = 505


#: Every persistent table this module's database work can move: the two
#: tables sync_editions rebuilds, the ownership table restore_owned rewrites,
#: and every table the truncate's CASCADE reaches — the cascade-action FKs
#: and the set-null FKs, transitively — including the tables no gate covers
#: (edition_kind_override, edition_cover, user_reading_list_group).
EDITION_TABLES = (
    "canonical_edition",
    "edition_issue",
    "user_edition_owned",
    "edition_kind_override",
    "edition_cover",
    "user_edition",
    "user_edition_issue",
    "user_reading_list_group",
    "user_reading_list_issue",
)


def digest(conn: psycopg.Connection, table: str) -> tuple[str, int]:
    """A byte-level fingerprint of a table, so a write cannot hide."""
    with conn.cursor() as cur:
        cur.execute(
            f"select md5(string_agg(t::text, '|' order by t::text)), count(*)"
            f" from {table} t"
        )
        return cur.fetchone()


@pytest.fixture(scope="module")
def conn():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    connection = psycopg.connect(url)
    try:
        # T41: one explicit rollback boundary around the module's whole life.
        # psycopg's connection context manager COMMITS on clean exit
        # (Connection.__exit__ calls commit()), and this module's own
        # conn.commit() calls committed real work — the truncate + rebuild in
        # test_rebuild_from_scratch_reproduces_identical_tables and the
        # sync_editions calls around them: the driver-proven 2026-12-21 07:38
        # hazard. force_rollback discards the lot instead: the rebuild still
        # runs, so every test measures exactly what it measured before, but
        # nothing of it is kept. psycopg 3.3.9 raises ProgrammingError on an
        # explicit commit() inside a Transaction context, so the module's two
        # conn.commit() calls are removed — every assertion reads through this
        # same connection and measures identically without them.
        with connection.transaction(force_rollback=True):
            with connection.cursor() as cur:
                cur.execute("select to_regclass('gcd.gcd_reprint')")
                if cur.fetchone()[0] is None:
                    pytest.skip("the GCD dump is not loaded")
                cur.execute("select to_regclass('canonical_issue')")
                if cur.fetchone()[0] is None:
                    pytest.skip("canonical tables are not migrated")
                cur.execute("select to_regclass('canonical_edition')")
                if cur.fetchone()[0] is None:
                    pytest.skip("run python scripts/migrate.py for migration 0009")
            before = {
                table: digest(connection, table) for table in EDITION_TABLES
            }
            yield connection
        after = {
            table: digest(connection, table) for table in EDITION_TABLES
        }
        assert after == before, "the module's rebuild was not rolled back"
    finally:
        connection.close()


def content(conn: psycopg.Connection) -> list[tuple]:
    """Every edition with its owned issues, in a form two runs can be compared by."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select ce.gcd_issue_id, ce.name, ce.number, ce.publisher_id,
                   ce.language_id, ce.page_count, ce.year, ce.isbn,
                   ce.is_collection,
                   coalesce(
                       array_agg(ei.canonical_issue_id order by ei.canonical_issue_id)
                       filter (where ei.canonical_issue_id is not null),
                       '{}'
                   )
            from canonical_edition ce
            left join edition_issue ei on ei.canonical_edition_id = ce.id
            group by ce.id
            order by ce.gcd_issue_id
            """
        )
        return [tuple(row) for row in cur.fetchall()]


def edition_ids(conn: psycopg.Connection) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_issue_id, id, updated_at from canonical_edition "
            "order by gcd_issue_id"
        )
        return [tuple(row) for row in cur.fetchall()]


def owned_snapshot(conn: psycopg.Connection) -> list[tuple[int, object]]:
    """Ownership keyed by the stable gcd_issue_id, not the id a rebuild moves."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select ce.gcd_issue_id, ueo.owned_at
            from user_edition_owned ueo
            join canonical_edition ce on ce.id = ueo.canonical_edition_id
            order by ce.gcd_issue_id
            """
        )
        return [tuple(row) for row in cur.fetchall()]


def restore_owned(conn: psycopg.Connection, rows: list[tuple]) -> None:
    """Put ownership back on whatever id the rebuilt edition now has."""
    if not rows:
        return
    with conn.cursor() as cur:
        cur.executemany(
            """
            insert into user_edition_owned (canonical_edition_id, owned_at)
            select id, %s from canonical_edition where gcd_issue_id = %s
            on conflict (canonical_edition_id) do nothing
            """,
            [(owned_at, gcd_issue_id) for gcd_issue_id, owned_at in rows],
        )
    # T41: no commit — the fixture's outer rollback boundary owns the
    # transaction; the restore rolls back at teardown with everything else,
    # and the assert after the call reads it through this same connection.


def read_digest(conn: psycopg.Connection) -> tuple[str | None, int]:
    """A byte-level fingerprint of user_issue_read, so a write cannot hide."""
    with conn.cursor() as cur:
        cur.execute(
            "select md5(string_agg(t::text, '|' order by t.canonical_issue_id)), "
            "count(*) from user_issue_read t"
        )
        return cur.fetchone()


def test_rebuild_from_scratch_reproduces_identical_tables(conn) -> None:
    sync_editions(conn)
    before = content(conn)
    before_reads = read_digest(conn)
    # Ownership hangs off canonical_edition.id, so the truncate takes it too. That
    # cascade is intended (M13b), and ownership is restored below from the gcd id
    # that survives a rebuild, which is the whole point of keying the upsert on it.
    owned = owned_snapshot(conn)

    with conn.cursor() as cur:
        cur.execute("truncate edition_issue, canonical_edition restart identity cascade")
    # T41: no commit here — the fixture's outer force_rollback boundary owns
    # the transaction (psycopg 3.3.9 raises ProgrammingError on an explicit
    # commit() inside a Transaction context). Every assert reads through this
    # same connection, so it measures exactly what it measured before; only
    # persistence changes — the truncate and the rebuild roll back at
    # teardown instead of committing.
    assert content(conn) == []
    with conn.cursor() as cur:
        cur.execute("select count(*) from user_edition_owned")
        assert cur.fetchone()[0] == 0

    result = sync_editions(conn)

    after = content(conn)
    assert result["editions"] == len(after) == len(before)
    assert after == before
    assert {row[0] for row in after} == {row[0] for row in before}

    restore_owned(conn, owned)
    assert owned_snapshot(conn) == owned
    assert read_digest(conn) == before_reads


def test_every_target_is_kept_and_classified(conn) -> None:
    sync_editions(conn)
    rows = content(conn)
    assert len(rows) >= 8000
    collections = [row for row in rows if row[8]]
    singletons = [row for row in rows if not row[8]]
    # is_collection classifies; it never filters.
    assert collections and singletons
    assert len(collections) + len(singletons) == len(rows)
    # A collection reprints many owned issues; a single issue reprints a few.
    assert sum(len(row[9]) for row in collections) / len(collections) > 2
    assert sum(len(row[9]) for row in singletons) / len(singletons) < 4


def test_second_run_inserts_nothing_and_moves_no_id(conn) -> None:
    sync_editions(conn)
    before = edition_ids(conn)

    result = sync_editions(conn)

    assert result["editions_inserted"] == 0
    assert result["editions_updated"] == 0
    assert result["editions_removed"] == 0
    assert result["edition_issues_inserted"] == 0
    assert result["edition_issues_cleared"] == 0
    assert edition_ids(conn) == before


def test_direction_is_origin_to_target(conn) -> None:
    sync_editions(conn)
    with conn.cursor() as cur:
        cur.execute("select count(distinct canonical_issue_id) from edition_issue")
        forward = cur.fetchone()[0]
        cur.execute(
            """
            select count(distinct ci.gcd_issue_id)
            from canonical_issue ci
            join gcd.gcd_reprint r on r.target_issue_id = ci.gcd_issue_id
            where ci.gcd_issue_id is not null
            """
        )
        reversed_join = cur.fetchone()[0]
    assert forward > 4000
    assert reversed_join == REVERSED_JOIN
    assert forward != reversed_join


def test_read_marks_are_untouched(conn) -> None:
    before = read_digest(conn)
    assert before[1] > 0
    sync_editions(conn)
    after = read_digest(conn)
    assert after == before, (
        "sync_editions changed user_issue_read; it must never write a read mark"
    )


def test_every_owned_origin_is_linked(conn) -> None:
    sync_editions(conn)
    with conn.cursor() as cur:
        cur.execute(
            """
            select count(*)
            from (
                select distinct ci.id
                from canonical_issue ci
                join gcd.gcd_reprint r on r.origin_issue_id = ci.gcd_issue_id
                where ci.gcd_issue_id is not null
                  and not exists (
                      select 1 from edition_issue ei
                      where ei.canonical_issue_id = ci.id
                  )
            ) unlinked
            """
        )
        assert cur.fetchone()[0] == 0
