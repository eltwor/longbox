"""Load the GCD SQLite dump into Postgres as raw source tables.

Usage:
    python scripts/load_gcd.py [--sqlite PATH] [--table NAME ...] [--replace]

The dump defines the schema, so the tables are generated from the dump rather
than hand-written. Declared SQLite types collapse to three Postgres types:
integer to bigint, decimal(p,s) to numeric(p,s), everything else to text. Text
keeps the dump's dates, flags and padded strings exactly as they arrived.

Nothing is merged or filtered here: every row of every loaded table is copied,
including the `deleted` flag. That is decision 0001's raw layer.

Loading is idempotent. A new table is created and copied. An existing table is
merged: rows whose primary key vanished from the dump are deleted, rows whose
keys are new are inserted, and changed rows are updated. `--replace` still drops
and recreates a table instead.

After a load, crosswalk rows whose GCD target no longer exists are flagged
orphaned (never deleted), and their shelf rows are recorded as unmatched.

D124: a successful load then re-pairs what the new dump made findable. Every
ComicVine volume no crosswalk row reaches goes through the matcher the fetch path
already runs, and only the verdicts its runtime gate would apply by itself are
written; everything else goes to the candidates file for review. Canonical and
editions are re-derived after, so a volume the dump has just described becomes a
page with its issues and its reprints.

Owner decision (the D75 note, restated here because this is where it acts): when
GCD publishes a dump newer than 2026-11-15, re-run this script and the re-pairing
happens in the same run — no second command. `--no-pair` skips it.

M18: `--slim` is the hosted database's load. It keeps the publishers named in
`SLIM_PUBLISHERS` — DC (54), whose imprints Vertigo and WildStorm are, plus the
targeted non-DC publisher D219 adds for the owner's specials — and creates each
table with the columns in `SLIM_COLUMNS` instead of the dump's full row, because
most of the dump's 7.9 GB is columns nothing reads. Every load with `--slim`
replaces its tables, so the filter applies again on every later dump: a load into
a slim database cannot re-bloat it, and a table the allowlist does not name is
dropped rather than left behind. Views over `gcd` are captured and recreated
around the load, since replacing a table drops what depends on it.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg import sql

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

# D124: the post-load pass is the matcher the fetch path runs, imported rather than
# restated, so the two cannot disagree about what a pair is.
from longbox import canonical, editions
from longbox.matching import pairing, stragglers, volumes

DEFAULT_SQLITE = ROOT / "data" / "gcd" / "2026-11-15.db"
DEFAULT_SCHEMA = "gcd"
DEFAULT_CANDIDATES = volumes.DEFAULT_CSV

INDEXES: dict[str, tuple[tuple[str, tuple[str, ...]], ...]] = {
    "gcd_series": (
        ("gcd_series_publisher_idx", ("publisher_id",)),
        ("gcd_series_name_idx", ("name",)),
    ),
    "gcd_issue": (
        ("gcd_issue_series_idx", ("series_id",)),
        ("gcd_issue_series_number_idx", ("series_id", "number")),
    ),
    "gcd_story": (("gcd_story_issue_idx", ("issue_id",)),),
    "gcd_reprint": (
        ("gcd_reprint_origin_issue_idx", ("origin_issue_id",)),
        ("gcd_reprint_target_issue_idx", ("target_issue_id",)),
    ),
    "gcd_issue_credit": (("gcd_issue_credit_issue_idx", ("issue_id",)),),
    "gcd_story_character": (("gcd_story_character_story_idx", ("story_id",)),),
}


#: M18: the publishers the slim load keeps. Vertigo, WildStorm and the other DC
#: imprints are publisher 54 in GCD, so they stay; a crossover published by somebody
#: else is out of scope for v1, which is recorded in the milestone rather than
#: silently dropped.
#:
#: D219 (owner decision 2026-12-09, "targeted publishers"): the set may name a
#: publisher beyond DC, and only one the owner's shelf actually needs — never a
#: "keep everything non-DC" widening. Each non-DC id carries its own comment saying
#: which issue needs it. The ids are read from the dump's own `gcd_publisher`, never
#: guessed: a wrong id keeps a whole publisher's catalog for nothing, and the size
#: bar is the only place that shows up.
SLIM_PUBLISHERS: tuple[int, ...] = (
    54,  # DC, and the DC imprints filed under it
    # 3707 "DC; Wizard" — series 20087 `Wizard Presents: Batman: Dark Victory` (its
    # issue 315723 is canonical 64367) and series 30344 `Wizard Presents: Nightwing`
    # (issue 514433 is canonical 4009596). Five series, six issues in the dump.
    3707,
    # 2576 "Wizard Entertainment" — series 86771 `Wizard: The Comics Magazine`, whose
    # issue 1677096 is the GCD counterpart of Batman #616a (canonical 6). Twenty
    # series, 699 issues in the dump.
    2576,
)

#: The rows a slim load keeps, per dump table: the columns a row is tested on, and the
#: ids it must hold. The sets are worked out once per load by `slim_filters`, in the
#: dump's own order, and a test column missing from a set means "keep nothing".
#:
#: A table no entry names keeps every row: the character tables stay global (76k
#: characters, about 26 MB) because a character page is not a publisher's property,
#: and the little vocabularies are the same size either way.
SLIM_KEEPS: dict[str, tuple[str, ...]] = {
    "gcd_publisher": ("id",),
    "gcd_series": ("publisher_id",),
    "gcd_issue": ("series_id",),
    "gcd_story": ("issue_id",),
    "gcd_story_character": ("story_id",),
    "gcd_issue_credit": ("issue_id",),
    # The collected edition has to be DC-published too, which is what drops the
    # reprint links into somebody else's book.
    "gcd_reprint": ("origin_issue_id", "target_issue_id"),
    "gcd_creator": ("id",),
    "gcd_creator_name_detail": ("creator_id",),
}

#: The tables a slim database has, and the only columns of each it has. Built from
#: what the app reads: every identifier in a statement that binds one of these tables
#: (from `backend/`, `scripts/`, `tests/` and the migrations) is here, and the rest of
#: the dump's row is cut. `SLIM_DROPPED` is the cut itself, kept as data so the guard
#: test can fail on a statement that names a column the load does not create.
SLIM_COLUMNS: dict[str, tuple[str, ...]] = {
    "gcd_publisher": ("id", "name", "year_began", "year_ended", "issue_count", "deleted"),
    "gcd_series": (
        "id", "name", "format", "year_began", "year_ended", "is_current",
        "publisher_id", "language_id", "notes", "issue_count", "deleted", "binding",
        "publishing_format",
    ),
    "gcd_issue": (
        "id", "number", "volume", "series_id", "key_date", "sort_code", "page_count",
        "notes", "deleted", "isbn", "variant_of_id", "title", "on_sale_date",
    ),
    "gcd_story": (
        "id", "title", "sequence_number", "issue_id", "characters", "notes",
        "type_id", "deleted",
    ),
    "gcd_story_type": ("id", "name", "sort_code"),
    "gcd_story_character": (
        "id", "deleted", "notes", "character_id", "role_id", "story_id",
    ),
    "gcd_character": (
        "id", "deleted", "name", "disambiguation", "year_first_published",
        "language_id",
    ),
    "gcd_character_name_detail": (
        "id", "deleted", "name", "character_id", "is_official_name",
    ),
    "gcd_character_relation": (
        "id", "from_character_id", "relation_type_id", "to_character_id",
    ),
    "gcd_creator": ("id", "gcd_official_name", "deleted"),
    "gcd_creator_name_detail": ("id", "name", "deleted", "creator_id"),
    "gcd_issue_credit": ("id", "deleted", "creator_id", "credit_type_id", "issue_id"),
    "gcd_credit_type": ("id", "name"),
    "gcd_reprint": ("id", "origin_issue_id", "target_issue_id"),
}

SLIM_DROPPED: dict[str, tuple[str, ...]] = {
    "gcd_publisher": (
        "country_id", "notes", "url", "brand_count", "indicia_publisher_count",
        "series_count", "created", "modified", "year_began_uncertain",
        "year_ended_uncertain", "year_overall_began", "year_overall_began_uncertain",
        "year_overall_ended", "year_overall_ended_uncertain",
    ),
    "gcd_series": (
        "sort_name", "year_began_uncertain", "year_ended_uncertain",
        "publication_dates", "first_issue_id", "last_issue_id", "country_id",
        "tracking_notes", "has_gallery", "created", "modified",
        "has_indicia_frequency", "has_isbn", "has_barcode", "has_issue_title",
        "has_volume", "is_comics_publication", "color", "dimensions", "paper_stock",
        "has_rating", "publication_type_id", "is_singleton", "has_about_comics",
        "has_indicia_printer", "has_publisher_code_number",
    ),
    "gcd_issue": (
        "no_volume", "display_volume_with_number", "indicia_publisher_id",
        "indicia_pub_not_printed", "no_brand", "publication_date", "price",
        "page_count_uncertain", "indicia_frequency", "no_indicia_frequency",
        "editing", "no_editing", "created", "modified", "is_indexed", "valid_isbn",
        "no_isbn", "variant_name", "barcode", "no_barcode", "no_title",
        "on_sale_date_uncertain", "rating", "no_rating", "volume_not_printed",
        "indicia_printer_not_printed", "variant_cover_status",
        "indicia_printer_sourced_by",
    ),
    "gcd_story": (
        "title_inferred", "feature", "page_count", "script", "pencils", "inks",
        "colors", "letters", "editing", "genre", "synopsis", "reprint_notes",
        "created", "modified", "no_script", "no_pencils", "no_inks", "no_colors",
        "no_letters", "no_editing", "page_count_uncertain", "job_number", "first_line",
    ),
    "gcd_story_type": (),
    "gcd_story_character": (
        "created", "modified", "is_flashback", "is_origin", "is_death", "universe_id",
        "group_universe_id",
    ),
    "gcd_character": (
        "created", "modified", "sort_name", "year_first_published_uncertain",
        "description", "notes", "universe_id",
    ),
    "gcd_character_name_detail": ("created", "modified", "sort_name"),
    "gcd_character_relation": ("created", "modified", "notes"),
    "gcd_creator": (
        "whos_who", "birth_country_uncertain", "birth_province",
        "birth_province_uncertain", "birth_city", "birth_city_uncertain",
        "death_country_uncertain", "death_province", "death_province_uncertain",
        "death_city", "death_city_uncertain", "bio", "notes", "created", "modified",
        "birth_country_id", "birth_date_id", "death_country_id", "death_date_id",
        "sort_name", "disambiguation",
    ),
    "gcd_creator_name_detail": (
        "created", "modified", "type_id", "sort_name", "is_official_name",
        "in_script_id", "family_name", "given_name",
    ),
    "gcd_issue_credit": (
        "created", "modified", "is_credited", "uncertain", "credited_as",
        "credit_name", "is_sourced", "sourced_by",
    ),
    "gcd_credit_type": ("sort_code",),
    "gcd_reprint": ("origin_id", "target_id", "notes", "created", "modified"),
}


@dataclass(frozen=True)
class Column:
    name: str
    declared: str
    not_null: bool
    pk_position: int


def pg_type(declared: str) -> str:
    kind = declared.strip().lower()
    if kind in {"integer", "int", "bigint", "smallint"}:
        return "bigint"
    if kind.startswith("decimal"):
        inner = kind.removeprefix("decimal").strip("() ")
        precision, _, scale = inner.partition(",")
        if precision.isdigit() and scale.isdigit():
            return f"numeric({precision},{scale})"
        return "numeric"
    return "text"


def sqlite_tables(con: sqlite3.Connection) -> list[str]:
    return [
        row[0]
        for row in con.execute(
            "select name from sqlite_master "
            "where type='table' and name not like 'sqlite_%' order by name"
        )
    ]


def sqlite_columns(con: sqlite3.Connection, table: str) -> list[Column]:
    rows = con.execute(
        'select name, type, "notnull", pk from pragma_table_info(?)', (table,)
    ).fetchall()
    return [
        Column(
            name=name, declared=declared or "", not_null=bool(not_null), pk_position=pk
        )
        for name, declared, not_null, pk in rows
    ]


def primary_key(columns: list[Column]) -> list[str]:
    primary = sorted(
        (column for column in columns if column.pk_position > 0),
        key=lambda column: column.pk_position,
    )
    if not primary:
        raise RuntimeError("dump table has no primary key")
    return [column.name for column in primary]


def create_table(
    cur: psycopg.Cursor, schema: str, table: str, columns: list[Column], replace: bool
) -> None:
    target = sql.Identifier(schema, table)
    if replace:
        cur.execute(sql.SQL("drop table if exists {} cascade").format(target))
    definitions = [
        sql.SQL("{} {}").format(
            sql.Identifier(column.name), sql.SQL(pg_type(column.declared))
        )
        for column in columns
    ]
    primary = [column for column in columns if column.pk_position > 0]
    if primary:
        primary.sort(key=lambda column: column.pk_position)
        definitions.append(
            sql.SQL("primary key ({})").format(
                sql.SQL(", ").join(sql.Identifier(column.name) for column in primary)
            )
        )
    cur.execute(
        sql.SQL("create table {} ({})").format(target, sql.SQL(", ").join(definitions))
    )


def table_exists(pg: psycopg.Connection, schema: str, table: str) -> bool:
    with pg.cursor() as cur:
        cur.execute("select to_regclass(%s)", (f"{schema}.{table}",))
        return cur.fetchone()[0] is not None


def copy_rows(
    pg: psycopg.Connection,
    lite: sqlite3.Connection,
    table: str,
    columns: list[Column],
    target: sql.Composable,
    keep: Callable[[tuple[object, ...]], bool] | None = None,
) -> int:
    names = [column.name for column in columns]
    select = sql.SQL("select {} from {}").format(
        sql.SQL(", ").join(sql.Identifier(name) for name in names),
        sql.Identifier(table),
    )
    statement = sql.SQL("copy {} ({}) from stdin").format(
        target,
        sql.SQL(", ").join(sql.Identifier(name) for name in names),
    )
    copied = 0
    with pg.cursor() as cur, cur.copy(statement) as copy:
        for row in lite.execute(select.as_string()):
            if keep is not None and not keep(row):
                continue
            copy.write_row(row)
            copied += 1
    return copied


def merge_table(
    pg: psycopg.Connection,
    lite: sqlite3.Connection,
    schema: str,
    table: str,
    columns: list[Column],
) -> tuple[int, int, int]:
    """Upsert the dump's rows into an existing table, deleting keys it lost."""
    target = sql.Identifier(schema, table)
    incoming = sql.Identifier("_gcd_incoming")
    names = [column.name for column in columns]
    primary = primary_key(columns)
    non_primary = [name for name in names if name not in primary]
    columns_sql = sql.SQL(", ").join(sql.Identifier(name) for name in names)
    conflict = sql.SQL(", ").join(sql.Identifier(name) for name in primary)
    same_row = sql.SQL(" and ").join(
        sql.SQL("s.{} = t.{}").format(sql.Identifier(name), sql.Identifier(name))
        for name in primary
    )
    copied = deleted = written = 0
    with pg.transaction():
        with pg.cursor() as cur:
            cur.execute(
                sql.SQL("create temp table {} (like {})").format(incoming, target)
            )
        copied = copy_rows(pg, lite, table, columns, incoming)
        with pg.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "delete from {} as t where not exists "
                    "(select 1 from {} as s where {})"
                ).format(target, incoming, same_row)
            )
            deleted = cur.rowcount
            if non_primary:
                updates = sql.SQL(", ").join(
                    sql.SQL("{} = excluded.{}").format(
                        sql.Identifier(name), sql.Identifier(name)
                    )
                    for name in non_primary
                )
                old_row = sql.SQL("({})").format(
                    sql.SQL(", ").join(
                        sql.SQL("t.{}").format(sql.Identifier(name)) for name in names
                    )
                )
                new_row = sql.SQL("({})").format(
                    sql.SQL(", ").join(
                        sql.SQL("excluded.{}").format(sql.Identifier(name))
                        for name in names
                    )
                )
                cur.execute(
                    sql.SQL(
                        "insert into {} as t ({}) select {} from {} "
                        "on conflict ({}) do update set {} "
                        "where {} is distinct from {}"
                    ).format(
                        target,
                        columns_sql,
                        columns_sql,
                        incoming,
                        conflict,
                        updates,
                        old_row,
                        new_row,
                    )
                )
            else:
                cur.execute(
                    sql.SQL(
                        "insert into {} ({}) select {} from {} "
                        "on conflict ({}) do nothing"
                    ).format(target, columns_sql, columns_sql, incoming, conflict)
                )
            written = cur.rowcount
            cur.execute(sql.SQL("drop table {}").format(incoming))
    return copied, deleted, written


def create_indexes(pg: psycopg.Connection, schema: str, table: str) -> None:
    for name, columns in INDEXES.get(table, ()):
        with pg.cursor() as cur:
            cur.execute(
                sql.SQL("create index if not exists {} on {} ({})").format(
                    sql.Identifier(name),
                    sql.Identifier(schema, table),
                    sql.SQL(", ").join(sql.Identifier(column) for column in columns),
                )
            )
    pg.commit()


def slim_columns(table: str, columns: list[Column]) -> list[Column]:
    """The dump's columns for a slim load: the allowlist, in the dump's own order.

    A column the allowlist names but the dump does not carry is an error rather than
    a silent gap: the code reading it would fail much later, somewhere unrelated.
    """
    allowed = SLIM_COLUMNS[table]
    present = {column.name for column in columns}
    missing = [name for name in allowed if name not in present]
    if missing:
        raise RuntimeError(
            f"this dump's {table} has no {', '.join(missing)}; "
            "the allowlist and the dump disagree"
        )
    return [column for column in columns if column.name in allowed]


def slim_keep(
    columns: list[Column], tested: tuple[str, ...], wanted: set[int]
) -> Callable[[tuple[object, ...]], bool]:
    """One row's test: every column in `tested` holds an id the load keeps."""
    positions = {column.name: index for index, column in enumerate(columns)}
    missing = [name for name in tested if name not in positions]
    if missing:
        raise RuntimeError(
            f"{', '.join(missing)} is not in the allowlist, so no row can be tested on it"
        )
    return lambda row: all(row[positions[name]] in wanted for name in tested)


def slim_filters(lite: sqlite3.Connection) -> dict[str, set[int]]:
    """The ids a slim load keeps, per dump table, worked out once and in dump order.

    Written as Python sets rather than SQL predicates because the dump carries no
    indexes: `story_id in (select ...)` over 2.2M rows re-reads the story table for
    every row, and one pass per table is minutes faster. Each set is a full scan of
    the table it descends from, so the order matters — the series, then their issues,
    then their stories, then the creators their credits name.
    """
    publishers = set(SLIM_PUBLISHERS)
    if not publishers:
        raise ValueError("SLIM_PUBLISHERS is empty, so a slim load would keep no series")
    placeholders = ", ".join(["?"] * len(publishers))
    series = {
        row[0]
        for row in lite.execute(
            f"select id from gcd_series where publisher_id in ({placeholders})",
            tuple(sorted(publishers)),
        )
    }
    issues = {
        row[0]
        for row in lite.execute("select id, series_id from gcd_issue")
        if row[1] in series
    }
    stories = {
        row[0]
        for row in lite.execute("select id, issue_id from gcd_story")
        if row[1] in issues
    }
    creators = {
        row[0]
        for row in lite.execute("select creator_id, issue_id from gcd_issue_credit")
        if row[1] in issues
    }
    return {
        "gcd_publisher": publishers,
        "gcd_series": publishers,
        "gcd_issue": series,
        "gcd_story": issues,
        "gcd_story_character": stories,
        "gcd_issue_credit": issues,
        "gcd_reprint": issues,
        "gcd_creator": creators,
        "gcd_creator_name_detail": creators,
    }


def capture_views(pg: psycopg.Connection) -> list[tuple[str, str]]:
    """Every view in the database, by name and definition.

    A slim load replaces the `gcd` tables, and a replaced table takes everything that
    depends on it — `v_edition` reads `gcd.gcd_issue`, and `v_read_group` reads
    `v_edition`, so dropping the one cascades to the other. They are put back
    afterwards from their own definitions, which is why all of them are captured and
    not only the ones that name `gcd`.
    """
    with pg.cursor() as cur:
        cur.execute(
            "select c.oid::regclass::text, pg_get_viewdef(c.oid, true) "
            "from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where c.relkind = 'v' and n.nspname not in "
            "('pg_catalog', 'information_schema') "
            "and c.relname not like 'pg_%' order by c.oid"
        )
        return [(name, definition) for name, definition in cur.fetchall()]


def drop_views(pg: psycopg.Connection, views: list[tuple[str, str]]) -> None:
    """Drop them deepest-first, without `cascade`.

    `cascade` would take a view that depends on another captured view, and the capture
    is what puts them back — but a view the capture missed (because somebody else's
    restore dropped it) would then be gone for good. Plain drops fail until their
    dependents have gone, so the loop retries instead of reaching for cascade.
    """
    pending = list(views)
    while pending:
        refused: list[tuple[str, str]] = []
        last: psycopg.Error | None = None
        for name, definition in pending:
            try:
                with pg.cursor() as cur:
                    cur.execute(
                        sql.SQL("drop view if exists {}").format(sql.SQL(name))
                    )
            except psycopg.Error as error:
                pg.rollback()
                refused.append((name, definition))
                last = error
        if len(refused) == len(pending):
            raise RuntimeError(f"could not drop {refused[0][0]}: {last}")
        pending = refused
    pg.commit()


def recreate_views(pg: psycopg.Connection, views: list[tuple[str, str]]) -> int:
    """Put the views back, in whatever order their dependencies allow."""
    pending = list(views)
    created = 0
    while pending:
        refused: list[tuple[str, str]] = []
        last: psycopg.Error | None = None
        for name, definition in pending:
            try:
                with pg.cursor() as cur:
                    cur.execute(
                        sql.SQL("create view {} as {}").format(
                            sql.SQL(name), sql.SQL(definition)
                        )
                    )
                created += 1
            except psycopg.Error as error:
                pg.rollback()
                refused.append((name, definition))
                last = error
        if len(refused) == len(pending):
            raise RuntimeError(f"could not recreate {refused[0][0]}: {last}")
        pending = refused
    pg.commit()
    return created


def drop_unlisted_tables(pg: psycopg.Connection, schema: str) -> list[str]:
    """Drop every table of `schema` the allowlist does not name.

    This is what makes a second load into a slim database safe: a table the app does
    not read (the dump has 79 of them) cannot arrive and stay.
    """
    with pg.cursor() as cur:
        cur.execute("select tablename from pg_tables where schemaname = %s", (schema,))
        present = {row[0] for row in cur.fetchall()}
        extra = sorted(present - set(SLIM_COLUMNS))
        for table in extra:
            cur.execute(
                sql.SQL("drop table if exists {} cascade").format(
                    sql.Identifier(schema, table)
                )
            )
    pg.commit()
    return extra


def slim_report(pg: psycopg.Connection, schema: str) -> dict[str, int]:
    """What is left outside the slim filter, as numbers the load prints."""
    report: dict[str, int] = {}
    table = {name: sql.Identifier(schema, name) for name in SLIM_COLUMNS}
    publisher = sql.SQL(", ").join(
        sql.Literal(value) for value in sorted(SLIM_PUBLISHERS)
    )
    series_out = sql.SQL(
        "not exists (select 1 from {series} s where s.id = i.series_id "
        "and s.publisher_id in ({publisher}))"
    ).format(series=table["gcd_series"], publisher=publisher)
    story_out = sql.SQL(
        "not exists (select 1 from {issue} i join {series} s on s.id = i.series_id "
        "where i.id = t.issue_id and s.publisher_id in ({publisher}))"
    ).format(
        issue=table["gcd_issue"], series=table["gcd_series"], publisher=publisher
    )
    checks = {
        "series outside the slim publishers": sql.SQL(
            "select count(*) from {series} where publisher_id not in ({publisher})"
        ).format(series=table["gcd_series"], publisher=publisher),
        "issues whose series is outside the slim publishers": sql.SQL(
            "select count(*) from {issue} i where {out}"
        ).format(issue=table["gcd_issue"], out=series_out),
        "stories whose issue is outside the slim publishers": sql.SQL(
            "select count(*) from {story} t where {out}"
        ).format(story=table["gcd_story"], out=story_out),
        "story characters whose story is outside the slim publishers": sql.SQL(
            "select count(*) from {sc} c where not exists ("
            "select 1 from {story} t join {issue} i on i.id = t.issue_id "
            "join {series} s on s.id = i.series_id "
            "where t.id = c.story_id and s.publisher_id in ({publisher}))"
        ).format(
            sc=table["gcd_story_character"],
            story=table["gcd_story"],
            issue=table["gcd_issue"],
            series=table["gcd_series"],
            publisher=publisher,
        ),
        "issue credits whose issue is outside the slim publishers": sql.SQL(
            "select count(*) from {credit} c where not exists (select 1 from {issue} i "
            "join {series} s on s.id = i.series_id "
            "where i.id = c.issue_id and s.publisher_id in ({publisher}))"
        ).format(
            credit=table["gcd_issue_credit"],
            issue=table["gcd_issue"],
            series=table["gcd_series"],
            publisher=publisher,
        ),
        "reprints with an end outside the slim publishers": sql.SQL(
            "select count(*) from {reprint} r where not exists (select 1 from {issue} i "
            "join {series} s on s.id = i.series_id "
            "where i.id = r.origin_issue_id and s.publisher_id in ({publisher})) "
            "or not exists (select 1 from {issue} i join {series} s "
            "on s.id = i.series_id where i.id = r.target_issue_id "
            "and s.publisher_id in ({publisher}))"
        ).format(
            reprint=table["gcd_reprint"],
            issue=table["gcd_issue"],
            series=table["gcd_series"],
            publisher=publisher,
        ),
        "creators no kept credit names": sql.SQL(
            "select count(*) from {creator} g where not exists "
            "(select 1 from {credit} c where c.creator_id = g.id)"
        ).format(creator=table["gcd_creator"], credit=table["gcd_issue_credit"]),
    }
    with pg.cursor() as cur:
        for label, statement in checks.items():
            cur.execute(statement)
            report[label] = cur.fetchone()[0]
        cur.execute("select tablename from pg_tables where schemaname = %s", (schema,))
        present = {row[0] for row in cur.fetchall()}
        report["tables outside the allowlist"] = len(present - set(SLIM_COLUMNS))
        report["allowlisted tables this database lacks"] = len(
            set(SLIM_COLUMNS) - present
        )
        outside = 0
        for name, allowed in SLIM_COLUMNS.items():
            if name not in present:
                continue
            cur.execute(
                "select column_name from information_schema.columns "
                "where table_schema = %s and table_name = %s",
                (schema, name),
            )
            outside += len({row[0] for row in cur.fetchall()} - set(allowed))
        report["columns outside the allowlist"] = outside
    return report


def sweep_crosswalk(pg: psycopg.Connection, schema: str) -> dict[str, int] | None:
    """Flag crosswalk targets that vanished, clear flags for targets that returned.

    Nothing is deleted from the crosswalk. Orphaned shelf rows are recorded as
    unmatched with `not_in_gcd` so the reason invariant survives a refresh.
    """
    with pg.cursor() as cur:
        cur.execute(
            "select to_regclass('issue_crosswalk'), to_regclass('volume_crosswalk'), "
            "to_regclass('issue_unmatched')"
        )
        issue_crosswalk, volume_crosswalk, issue_unmatched = cur.fetchone()
        cur.execute(
            "select to_regclass(%s), to_regclass(%s)",
            (
                f"{schema}.gcd_issue",
                f"{schema}.gcd_series",
            ),
        )
        issue_table, series_table = cur.fetchone()
    if not issue_crosswalk or not volume_crosswalk:
        return None

    summary = {"issue_orphans": 0, "volume_orphans": 0}
    with pg.transaction(), pg.cursor() as cur:
        if issue_table:
            cur.execute(
                sql.SQL(
                    "update issue_crosswalk as c set orphaned_at = now() "
                    "where c.orphaned_at is null and not exists "
                    "(select 1 from {} as i where i.id = c.gcd_issue_id)"
                ).format(sql.Identifier(schema, "gcd_issue"))
            )
            cur.execute(
                sql.SQL(
                    "update issue_crosswalk as c set orphaned_at = null "
                    "where c.orphaned_at is not null and exists "
                    "(select 1 from {} as i where i.id = c.gcd_issue_id)"
                ).format(sql.Identifier(schema, "gcd_issue"))
            )
        if series_table:
            cur.execute(
                sql.SQL(
                    "update volume_crosswalk as c set orphaned_at = now() "
                    "where c.orphaned_at is null and not exists "
                    "(select 1 from {} as s where s.id = c.gcd_series_id)"
                ).format(sql.Identifier(schema, "gcd_series"))
            )
            cur.execute(
                sql.SQL(
                    "update volume_crosswalk as c set orphaned_at = null "
                    "where c.orphaned_at is not null and exists "
                    "(select 1 from {} as s where s.id = c.gcd_series_id)"
                ).format(sql.Identifier(schema, "gcd_series"))
            )
        if issue_unmatched:
            cur.execute(
                "insert into issue_unmatched (cv_issue_id, reason, notes) "
                "select cv_issue_id, 'not_in_gcd', "
                "'crosswalk target ' || gcd_issue_id || "
                "' is absent from this dump; crosswalk row kept and flagged orphaned' "
                "from issue_crosswalk where orphaned_at is not null "
                "on conflict (cv_issue_id) do update set "
                "reason = excluded.reason, notes = excluded.notes"
            )
            cur.execute(
                "delete from issue_unmatched as u where exists "
                "(select 1 from issue_crosswalk as c "
                "where c.cv_issue_id = u.cv_issue_id and c.orphaned_at is null)"
            )
        cur.execute(
            "select count(*) from issue_crosswalk where orphaned_at is not null"
        )
        summary["issue_orphans"] = cur.fetchone()[0]
        cur.execute(
            "select count(*) from volume_crosswalk where orphaned_at is not null"
        )
        summary["volume_orphans"] = cur.fetchone()[0]
    return summary


def rematch(
    pg: psycopg.Connection,
    *,
    only: int | Sequence[int] | None = None,
    csv_path: Path | None = None,
) -> dict[str, object]:
    """Pair what the new dump makes pairable, then re-derive canonical and editions.

    D124: a load merges raw GCD rows and nothing else, so a volume whose series
    arrived in a newer dump stayed ComicVine-only until somebody fetched it. The plan
    is the matcher's own (`plan_volumes` → `build_plan`) and the gate is
    `pairing.verdict` — the verdict the fetch path applies by itself — so a dump load
    cannot write a pair a person would have been asked to review. Everything the gate
    left goes to the candidates file with the usual summary.

    `only` narrows the pass to the volumes named, the convention the matcher's CLI
    keeps; `csv_path` None skips writing the file.

    Nothing here reaches ComicVine: the matcher reads stored cv rows and the dump, so
    `cv.request_log` cannot move.
    """
    planned = volumes.plan_volumes(pg, only=only)
    proposals = volumes.build_plan(pg, planned)
    approved = [
        proposal
        for proposal in proposals
        if pairing.verdict(proposal) == pairing.DECISION_AUTO
    ]
    if csv_path is not None:
        listed = {
            candidate.series.series_id
            for proposal in proposals
            for candidate in volumes.considered(proposal)
        }
        counts = {
            series_id: len(rows)
            for series_id, rows in volumes.series_issues(pg, listed).items()
        }
        volumes.write_csv(csv_path, proposals, counts)

    # `volumes.apply` is the reviewed CLI's own write: the crosswalk, the canonical
    # projection, the character recount and the editions rebuild. With nothing
    # approved there is no crosswalk write, and a load can still have cleared an
    # orphan flag, so the two projections are asked for directly instead of through a
    # recount nothing moved.
    if approved:
        applied = volumes.apply(pg, approved)
        series_rows = applied["canonical_series"]
        issue_rows = applied["canonical_issues"]
        edition_issues = applied["edition_issues_inserted"]
    else:
        projection = canonical.sync_canonical(pg)
        linked = editions.sync_editions(pg)
        series_rows = projection["series"]
        issue_rows = projection["issues"]
        edition_issues = linked["edition_issues_inserted"]
    # D133: the two passes the volume tier cannot make, over the whole database — a
    # volume whose issues the shelf import crosswalked one by one gets its volume row
    # here, and a cv-only issue of a paired volume gets its GCD identity when the new
    # dump finally prints the number and a date. Local only, so `cv.request_log` cannot
    # move; and running it after the loop above means the passes see what this load
    # just paired.
    reconciled = stragglers.reconcile_all(pg)
    return {
        "volumes_scanned": len(planned),
        "paired": len(approved),
        "issues_crosswalked": sum(len(proposal.pairs) for proposal in approved),
        "candidates": len(proposals) - len(approved),
        "canonical_series": series_rows,
        "canonical_issues": issue_rows,
        "edition_issues": edition_issues,
        "volume_rows": reconciled["volume_rows"],
        "straggler_issues": reconciled["issue_rows"],
        "summary": volumes.summarise(proposals),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load the GCD dump into Postgres.")
    parser.add_argument("--sqlite", type=Path, default=DEFAULT_SQLITE)
    parser.add_argument("--schema", default=DEFAULT_SCHEMA)
    parser.add_argument("--table", action="append", dest="tables")
    parser.add_argument("--replace", action="store_true", help="drop each table first")
    parser.add_argument(
        "--slim",
        action="store_true",
        help=(
            "M18: keep the publishers in SLIM_PUBLISHERS (DC plus any targeted one)"
            " and create each table with SLIM_COLUMNS."
            " Replaces its tables, so the filter applies again on every later dump"
        ),
    )
    parser.add_argument(
        "--pair",
        dest="pair",
        action="store_true",
        default=True,
        help="re-pair the volumes the new dump makes pairable (default)",
    )
    parser.add_argument(
        "--no-pair",
        dest="pair",
        action="store_false",
        help="skip the post-load re-match, canonical and editions",
    )
    parser.add_argument(
        "--only",
        default=None,
        help=(
            "comma-separated ComicVine volume ids: re-match these and nothing else,"
            " so one volume can be retried after a partial dump"
        ),
    )
    parser.add_argument(
        "--candidates",
        type=Path,
        default=DEFAULT_CANDIDATES,
        help="where the re-match writes its candidates",
    )
    args = parser.parse_args(argv)
    only = (
        None
        if args.only is None
        else [int(part) for part in str(args.only).split(",") if part.strip()]
    )

    if not args.sqlite.exists():
        print(f"missing SQLite dump: {args.sqlite}", file=sys.stderr)
        return 2
    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    lite = sqlite3.connect(f"file:{args.sqlite}?mode=ro", uri=True)
    all_tables = sqlite_tables(lite)
    selected = args.tables or all_tables
    unknown = [table for table in selected if table not in all_tables]
    if unknown:
        print(f"unknown tables: {', '.join(unknown)}", file=sys.stderr)
        return 2
    if args.slim:
        # A slim database is the allowlist and nothing else, so a dump that does not
        # carry an allowlisted table is a disagreement to raise rather than a table to
        # skip, and asking for one outside the allowlist is a mistake in the command.
        missing = sorted(set(SLIM_COLUMNS) - set(all_tables))
        if missing:
            print(
                "the slim allowlist names tables this dump lacks: "
                + ", ".join(missing),
                file=sys.stderr,
            )
            return 2
        outside = [table for table in (args.tables or []) if table not in SLIM_COLUMNS]
        if outside:
            print(
                "--slim keeps only the allowlisted tables; not loading: "
                + ", ".join(outside),
                file=sys.stderr,
            )
            return 2
        selected = [table for table in all_tables if table in SLIM_COLUMNS]

    started = time.time()
    with psycopg.connect(url) as pg:
        with pg.cursor() as cur:
            cur.execute(
                sql.SQL("create schema if not exists {}").format(
                    sql.Identifier(args.schema)
                )
            )
        pg.commit()

        views: list[tuple[str, str]] = []
        keeps: dict[str, set[int]] = {}
        if args.slim:
            print(
                f"slim load into {pg.info.dbname}: publishers "
                f"{','.join(str(p) for p in SLIM_PUBLISHERS)}, "
                f"{len(selected)} tables, {sum(len(SLIM_COLUMNS[t]) for t in selected)} "
                "columns",
                flush=True,
            )
            # A replaced table takes its dependents with it, so the views go first and
            # come back after the load, from their own definitions.
            views = capture_views(pg)
            drop_views(pg, views)
            keeps = slim_filters(lite)
            print(
                "slim ids: "
                + " ".join(f"{table}={len(ids)}" for table, ids in keeps.items()),
                flush=True,
            )

        for table in selected:
            columns = sqlite_columns(lite, table)
            if args.slim:
                columns = slim_columns(table, columns)
            keep = (
                slim_keep(columns, SLIM_KEEPS[table], keeps[table])
                if args.slim and table in SLIM_KEEPS
                else None
            )
            replace = args.replace or args.slim
            table_started = time.time()
            if table_exists(pg, args.schema, table) and not replace:
                copied, deleted, written = merge_table(
                    pg, lite, args.schema, table, columns
                )
                detail = f"merge copied={copied} deleted={deleted} written={written}"
            else:
                with pg.transaction():
                    with pg.cursor() as cur:
                        create_table(
                            cur, args.schema, table, columns, replace=replace
                        )
                    copied = copy_rows(
                        pg,
                        lite,
                        table,
                        columns,
                        sql.Identifier(args.schema, table),
                        keep=keep,
                    )
                detail = f"load copied={copied}"
            create_indexes(pg, args.schema, table)
            print(
                f"{table}\t{detail}\t{time.time() - table_started:.1f}s",
                flush=True,
            )

        if args.slim:
            extra = drop_unlisted_tables(pg, args.schema)
            if extra:
                print(
                    f"dropped {len(extra)} tables outside the allowlist: "
                    + ", ".join(extra)
                )
            if views:
                print(f"recreated {recreate_views(pg, views)} views")
            report = slim_report(pg, args.schema)
            print(
                "slim check: "
                + " ".join(f"{label}={count}" for label, count in report.items())
            )

        summary = sweep_crosswalk(pg, args.schema)

        print(f"loaded {len(selected)} tables in {time.time() - started:.0f}s")
        if summary is not None:
            print(
                "crosswalk orphans: "
                f"issue={summary['issue_orphans']} volume={summary['volume_orphans']}"
            )
        # D124: the load's last step, in the same run and against the same
        # connection: the pairs the new dump now supports, then the projections.
        if args.pair:
            rematched = rematch(pg, only=only, csv_path=args.candidates)
            print(
                "re-match: "
                + " ".join(
                    f"{key}={value}"
                    for key, value in rematched.items()
                    if key != "summary"
                )
            )
            print(json.dumps(rematched["summary"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
