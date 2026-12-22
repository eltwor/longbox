"""M18: the slim database's guard, in three parts."""

from __future__ import annotations

import ast
import re
import sqlite3
import sys
from pathlib import Path

import harness
import psycopg
import pytest

from support import ROOT
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import load_gcd

#: Where SQL lives: the app, the scripts, the tests, and the migrations that create the
#: views over `gcd`.
CODE_DIRS = ("backend", "scripts", "tests")
MIGRATIONS = ROOT / "migrations"

#: `gcd.<table>`, in code or in a migration.
TABLE_REF = re.compile(r"\bgcd\.(gcd_[a-z0-9_]+)", re.IGNORECASE)

#: `from gcd.<table> [as] <alias>`, which is how a statement's aliases are named.
BINDING = re.compile(
    r"\b(?:from|join|into|update)\s+gcd\.(gcd_[a-z0-9_]+)(?:\s+(?:as\s+)?([a-z_][a-z0-9_]*))?",
    re.IGNORECASE,
)

#: A word in a statement: what a column reference looks like once quoting is gone.
IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]*")

#: Words that follow a table name without being its alias.
NOT_AN_ALIAS = {
    "on", "using", "where", "left", "right", "inner", "outer", "full", "cross",
    "join", "group", "order", "and", "or", "set", "select", "limit", "as", "union",
    "having", "offset", "window", "returning", "values", "do", "nothing", "conflict",
    "is", "not", "null", "when", "then", "else", "end", "case", "desc", "asc",
}

#: The one file allowed to name the removed path, because it asserts the path is gone.
TO_READ_EXEMPT = {
    "tests/test_library_gallery.py": "asserts /to-read answers 404 since M18",
    "tests/test_slim_load.py": "is the guard itself",
}


def python_sources() -> list[Path]:
    return sorted(
        [path for directory in CODE_DIRS for path in (ROOT / directory).rglob("*.py")]
    )


def sql_statements() -> list[tuple[Path, int, str]]:
    """Every string literal that mentions `gcd.`, with where it came from."""
    found: list[tuple[Path, int, str]] = []
    for path in python_sources():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:  # pragma: no cover - a broken file fails its own tests
            continue
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and "gcd." in node.value
            ):
                found.append((path, node.lineno, node.value))
    return found


def bindings(statement: str) -> dict[str, str]:
    """alias -> table for one statement, plus the table names themselves."""
    bound: dict[str, str] = {}
    for match in BINDING.finditer(statement):
        table, alias = match.group(1).lower(), (match.group(2) or "").lower()
        bound[table] = table
        if alias and alias not in NOT_AN_ALIAS:
            bound[alias] = table
    return bound


def test_every_gcd_table_the_code_names_is_in_the_allowlist() -> None:
    allowlist = set(load_gcd.SLIM_COLUMNS)
    assert allowlist, "the allowlist is empty, which cannot be a slim database"
    missing: list[str] = []
    for path in python_sources():
        for name in TABLE_REF.findall(path.read_text(encoding="utf-8", errors="replace")):
            if name.lower() not in allowlist:
                missing.append(f"{path.relative_to(ROOT)}: gcd.{name}")
    for path in sorted(MIGRATIONS.glob("*.sql")):
        for name in TABLE_REF.findall(path.read_text(encoding="utf-8", errors="replace")):
            if name.lower() not in allowlist:
                missing.append(f"{path.relative_to(ROOT)}: gcd.{name}")
    assert not missing, (
        "these references name a gcd table the slim load does not create:\n  "
        + "\n  ".join(sorted(set(missing)))
    )


def test_no_statement_names_a_column_the_slim_load_cuts() -> None:
    dropped = {table: set(names) for table, names in load_gcd.SLIM_DROPPED.items()}
    allowed = {table: set(names) for table, names in load_gcd.SLIM_COLUMNS.items()}
    offenders: list[str] = []

    def check(where: str, statement: str) -> None:
        bound = bindings(statement)
        tables = {table for table in bound.values() if table in allowed}
        if not tables:
            return
        words = set(IDENTIFIER.findall(statement.lower()))
        for table in tables:
            for name in sorted(words & dropped.get(table, set())):
                offenders.append(f"{where}: {table}.{name}")
        for alias, table in bound.items():
            if table not in allowed:
                continue
            for name in re.findall(rf"\b{re.escape(alias)}\.([a-z_][a-z0-9_]*)", statement.lower()):
                if name not in allowed[table]:
                    offenders.append(f"{where}: {table}.{name} (as {alias}.{name})")

    for path, line, statement in sql_statements():
        check(f"{path.relative_to(ROOT)}:{line}", statement)
    for path in sorted(MIGRATIONS.glob("*.sql")):
        check(str(path.relative_to(ROOT)), path.read_text(encoding="utf-8", errors="replace"))

    assert not offenders, (
        "these references name a gcd column the slim load does not create:\n  "
        + "\n  ".join(sorted(set(offenders)))
    )


def test_nothing_still_reads_or_writes_the_removed_to_read_mark() -> None:
    pattern = re.compile(r"user_series_to_read|/to-read")
    offenders: list[str] = []
    places = [
        path
        for directory in ("backend", "tests")
        for path in (ROOT / directory).rglob("*.py")
    ]
    places += [
        path
        for path in (ROOT / "frontend" / "src").rglob("*")
        if path.suffix in {".ts", ".tsx", ".css"}
    ]
    for path in places:
        relative = path.relative_to(ROOT).as_posix()
        if relative in TO_READ_EXEMPT:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in pattern.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{relative}:{line}: {match.group(0)}")
    assert not offenders, (
        "M18 dropped user_series_to_read and its endpoints; these still name them:\n  "
        + "\n  ".join(offenders)
    )


def test_the_to_read_endpoints_are_gone_from_the_app() -> None:
    """The table cannot be dropped while a route still writes it."""
    source = (ROOT / "backend" / "longbox" / "api" / "app.py").read_text(encoding="utf-8")
    assert "to-read" not in source
    assert "ToReadState" not in source


def test_the_slim_report_is_zero_when_the_database_is_the_slim_build() -> None:
    """The load's own numbers, asked of the database the suite runs against."""
    # `harness.dsn()` is the copy, and it refuses the live database (D102).
    with psycopg.connect(harness.dsn(), connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("select to_regclass('gcd.gcd_series')")
            if cur.fetchone()[0] is None:
                pytest.skip("this database has no gcd schema")
            cur.execute("select tablename from pg_tables where schemaname = 'gcd'")
            present = {row[0] for row in cur.fetchall()}
        if present - set(load_gcd.SLIM_COLUMNS):
            pytest.skip("this copy is the fat build, not the slim one")
        report = load_gcd.slim_report(conn, "gcd")
    leftovers = {label: count for label, count in report.items() if count}
    assert not leftovers, (
        "the slim database has rows or shape outside the allowlist: "
        + ", ".join(f"{label}={count}" for label, count in leftovers.items())
    )


def findable_dump():
    """The five dump tables `slim_filters` descends through, small enough to read."""
    lite = sqlite3.connect(":memory:")
    lite.executescript(
        """
        create table gcd_series (id integer primary key, publisher_id integer);
        create table gcd_issue (id integer primary key, series_id integer);
        create table gcd_story (id integer primary key, issue_id integer);
        create table gcd_story_character (story_id integer);
        create table gcd_issue_credit (creator_id integer, issue_id integer);
        """
    )
    # publisher 54 is DC, 999 a targeted non-DC publisher, 31 nobody asked for, and
    # 3707 / 2576 the two Wizard ids D219 adds.
    lite.executemany(
        "insert into gcd_series values (?, ?)",
        [(1, 54), (2, 999), (3, 31), (4, 3707), (5, 2576)],
    )
    lite.executemany(
        "insert into gcd_issue values (?, ?)",
        [(10, 1), (11, 2), (12, 3), (13, 4), (14, 5)],
    )
    lite.executemany(
        "insert into gcd_story values (?, ?)",
        [(100, 10), (101, 11), (102, 12), (103, 13), (104, 14)],
    )
    lite.executemany(
        "insert into gcd_story_character values (?)",
        [(100,), (101,), (102,), (103,), (104,)],
    )
    lite.executemany(
        "insert into gcd_issue_credit values (?, ?)",
        [(500, 10), (501, 11), (502, 12), (503, 13), (504, 14)],
    )
    return lite


def test_the_slim_filter_keeps_every_publisher_the_set_names(monkeypatch) -> None:
    """D219: the publisher filter is a set, so a targeted publisher is one constant away.

    The set is what `SLIM_PUBLISHERS` names and nothing else — a dump can hold 229,836
    series and the load must keep the chosen publishers' whole descent (series, issues,
    stories, story characters, credits) and never a neighbouring publisher's.
    """
    assert 54 in load_gcd.SLIM_PUBLISHERS, "DC (54) is the publisher the slim load exists for"
    monkeypatch.setattr(load_gcd, "SLIM_PUBLISHERS", (54,))
    dc_only = load_gcd.slim_filters(findable_dump())
    # Each set holds the ids of the rows kept one level above it: `gcd_publisher`
    # and `gcd_series` are tested on the publisher id itself, `gcd_issue` on the
    # series ids, and so down to the creators their credits name.
    assert dc_only["gcd_publisher"] == {54}
    assert dc_only["gcd_series"] == {54}
    assert dc_only["gcd_issue"] == {1}
    assert dc_only["gcd_story"] == {10}
    assert dc_only["gcd_story_character"] == {100}
    assert dc_only["gcd_issue_credit"] == {10}
    assert dc_only["gcd_creator"] == {500}

    monkeypatch.setattr(load_gcd, "SLIM_PUBLISHERS", (54, 999))
    with_target = load_gcd.slim_filters(findable_dump())
    assert with_target["gcd_publisher"] == {54, 999}
    assert with_target["gcd_issue"] == {1, 2}
    assert with_target["gcd_story"] == {10, 11}
    assert with_target["gcd_creator"] == {500, 501}
    assert 3 not in with_target["gcd_issue"], "publisher 31 is not in the set"

    monkeypatch.setattr(load_gcd, "SLIM_PUBLISHERS", ())
    with pytest.raises(ValueError):
        load_gcd.slim_filters(findable_dump())


def test_the_slim_publisher_set_is_dc_plus_the_two_wizard_publishers() -> None:
    """D219: the set is DC and the two Wizard ids the owner's shelf needs — no widening.

    Pinned exactly, because a publisher added to this tuple keeps a whole catalog: it
    is a deliberate edit with an issue behind it, never a side effect, and the size bar
    on the hosted database is the only thing that would notice.
    """
    assert load_gcd.SLIM_PUBLISHERS == (54, 3707, 2576)


def test_the_real_slim_publisher_set_keeps_the_wizard_descent(monkeypatch) -> None:
    """The ids in the constant, against a dump that holds all three publishers."""
    monkeypatch.setattr(load_gcd, "SLIM_PUBLISHERS", (54, 3707, 2576))
    keeps = load_gcd.slim_filters(findable_dump())
    assert keeps["gcd_publisher"] == {54, 3707, 2576}
    assert keeps["gcd_series"] == {54, 3707, 2576}
    assert keeps["gcd_issue"] == {1, 4, 5}
    assert keeps["gcd_story"] == {10, 13, 14}
    assert keeps["gcd_story_character"] == {100, 103, 104}
    assert keeps["gcd_issue_credit"] == {10, 13, 14}
    assert keeps["gcd_creator"] == {500, 503, 504}
    assert 2 not in keeps["gcd_issue"], "publisher 999 is no longer in the set"
    assert 3 not in keeps["gcd_issue"], "publisher 31 is not in the set"
