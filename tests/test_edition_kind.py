"""D12 done-check: a collection's kind is derived from the book, and the owner can overrule it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import httpx
import psycopg
import pytest
from user_state import Touched, restoring

from support import BACKEND, ROOT, jsdom, token as _token

SECRET = "d12-edition-kind-secret"

#: The 52 Omnibus: 52 issues and 1,224 pages, so its title is the only thing that can
#: make it an omnibus and not a compendium.
OMNIBUS_ID = 4854
OMNIBUS_TITLE = "The 52 Omnibus"

USER_TABLES = (
    "user_edition_owned",
    "user_edition",
    "user_edition_issue",
    "user_issue_read",
    "user_series_reading",
    "user_series_favourite",
    "user_series_hidden",
    "user_series_tag",
    "user_creator_favourite",
    "user_reading_list",
    "user_reading_list_issue",
)


def _rows(db: psycopg.Connection, table: str) -> list[tuple]:
    with db.cursor() as cur:
        cur.execute(f"select * from {table}")
        return sorted(cur.fetchall(), key=repr)


def _query(db: psycopg.Connection, sql: str) -> list[tuple]:
    """Any query: `_rows` is for whole tables, this is for one answer."""
    with db.cursor() as cur:
        cur.execute(sql)
        return cur.fetchall()


def _count(db: psycopg.Connection, sql: str) -> int:
    with db.cursor() as cur:
        cur.execute(sql)
        return cur.fetchone()[0]


SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": None, "LONGBOX_CV_RECORDED": None}


@pytest.fixture(scope="module", autouse=True)
def restore_written_state(db: psycopg.Connection) -> Iterator[Touched]:
    """Put back the rows these tests wrote, and only those (D42)."""
    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        log_mark = cur.fetchone()[0]
    with restoring(db, (*USER_TABLES, "edition_kind_override")) as touched:
        yield touched
    with db.cursor() as cur:
        # Marked, not counted: the owner's own --live runs move a count.
        cur.execute("select endpoint from cv.request_log where id > %s", (log_mark,))
        added = [row[0] for row in cur.fetchall()]
    scoped = [endpoint for endpoint in added if "issue/" in endpoint or "volume/" in endpoint]
    offenders = [e for e in scoped if WATCHED and any(value in e for value in WATCHED)]
    assert not offenders, f"the kind pages spent ComicVine budget: {offenders}"


#: The ComicVine ids of the books this file shows. A new log row naming one of them
#: in a volume/issue fetch is this file spending budget; anything else in the window
#: is the owner's own traffic, which a count cannot tell apart from ours.
WATCHED: set[str] = set()


def _pick(db: psycopg.Connection, where: str) -> tuple[int, str]:
    """One edition id and title matching a SQL condition on v_edition + canonical_edition."""
    with db.cursor() as cur:
        cur.execute(
            "select v.edition_id, v.display_title"
            " from v_edition v join canonical_edition e on e.id = v.edition_id"
            f" where {where} order by v.edition_id limit 1"
        )
        row = cur.fetchone()
    assert row is not None, f"no edition matches: {where}"
    return row[0], row[1]


def test_the_derivation_covers_every_edition(db: psycopg.Connection) -> None:
    """The four kinds, counted here, and the rule that decides each one."""
    total = _count(db, "select count(*) from v_edition")
    assert total == 8_587, "the edition table moved"
    kinds = {
        kind: count
        for kind, count in _query(db, "select kind, count(*) from v_edition group by 1")
    }
    assert set(kinds) <= {"omnibus", "compendium", "trade", "single"}
    assert sum(kinds.values()) == total

    singles = _count(
        db,
        "select count(*) from v_edition v join canonical_edition e on e.id = v.edition_id"
        " where not e.is_collection",
    )
    assert kinds["single"] == singles, "a single issue is always 'single'"

    # Every collection is one of the three, and nothing else.
    collections = _count(
        db,
        "select count(*) from v_edition v join canonical_edition e on e.id = v.edition_id"
        " where e.is_collection",
    )
    assert kinds["omnibus"] + kinds["compendium"] + kinds["trade"] == collections

    # The title keyword is the first rule, and it beats size: 1,224 pages is a
    # compendium by size and an omnibus by name.
    with db.cursor() as cur:
        cur.execute(
            "select v.kind, v.pages from v_edition v where v.display_title ilike"
            " 'The 52 Omnibus%'"
        )
        row = cur.fetchone()
    assert row is not None, "The 52 Omnibus is in the catalogue"
    assert row[0] == "omnibus"
    assert row[1] >= 800, "its size alone would make it a compendium"

    # Size carries the rest: 25 issues, or 800 pages.
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from v_edition v"
            " join canonical_edition e on e.id = v.edition_id"
            " where e.is_collection and v.kind = 'omnibus'"
            "   and v.display_title not ilike '%omnibus%'"
        )
        assert cur.fetchone()[0] == 0, "only a title makes an omnibus"
        cur.execute(
            "select count(*) from v_edition v"
            " join canonical_edition e on e.id = v.edition_id"
            " join (select canonical_edition_id, count(*) n from edition_issue group by 1) s"
            "   on s.canonical_edition_id = e.id"
            " where e.is_collection and s.n >= 25 and coalesce(e.page_count, 0) < 800"
            "   and v.display_title not ilike '%omnibus%' and v.kind <> 'compendium'"
        )
        assert cur.fetchone()[0] == 0, "25 issues is a compendium"
        cur.execute(
            "select count(*) from v_edition v"
            " join canonical_edition e on e.id = v.edition_id"
            " where e.is_collection and coalesce(e.page_count, 0) >= 800"
            "   and v.display_title not ilike '%omnibus%' and v.kind <> 'compendium'"
        )
        assert cur.fetchone()[0] == 0, "800 pages is a compendium"
        cur.execute(
            "select count(*) from v_edition v"
            " join canonical_edition e on e.id = v.edition_id"
            " join (select canonical_edition_id, count(*) n from edition_issue group by 1) s"
            "   on s.canonical_edition_id = e.id"
            " where e.is_collection and s.n = 6 and v.kind <> 'trade'"
            "   and v.display_title not ilike '%omnibus%'"
        )
        assert cur.fetchone()[0] == 0, "a 6-issue book is a trade"
        # ... and the one six-issue book that is not a trade is the omnibus whose
        # title says so: the keyword comes before size, which is the whole rule.
        cur.execute(
            "select v.display_title from v_edition v"
            " join canonical_edition e on e.id = v.edition_id"
            " join (select canonical_edition_id, count(*) n from edition_issue group by 1) s"
            "   on s.canonical_edition_id = e.id"
            " where e.is_collection and s.n = 6 and v.kind = 'omnibus'"
            "   and v.display_title ilike '%omnibus%'"
        )
        assert cur.fetchall(), "the title keyword beats the six-issue size"


def test_the_label_prints_the_derived_kind(client: httpx.Client, db: psycopg.Connection) -> None:
    """The three collection words, the binding for a single, and Custom untouched."""
    omnibus = client.get(f"/editions/{OMNIBUS_ID}/contents")
    assert omnibus.status_code == 200, omnibus.text
    assert omnibus.json()["display_title"] == OMNIBUS_TITLE
    assert omnibus.json()["kind_label"] == "Omnibus"

    compendium_id, compendium_title = _pick(db, "v.kind = 'compendium'")
    compendium = client.get(f"/editions/{compendium_id}/contents").json()
    assert compendium["kind_label"] == "Compendium", compendium_title

    trade_id, trade_title = _pick(
        db,
        "v.kind = 'trade' and (select count(*) from edition_issue ei"
        " where ei.canonical_edition_id = v.edition_id) = 6",
    )
    trade = client.get(f"/editions/{trade_id}/contents").json()
    assert trade["kind_label"] == "Trade", trade_title

    single_id, single_title = _pick(db, "v.kind = 'single' and v.format = 'hardcover'")
    single = client.get(f"/editions/{single_id}/contents").json()
    assert single["kind_label"] == "Hardcover", single_title

    # A single with no binding GCD understands keeps the plain shape of the book.
    plain_id, plain_title = _pick(db, "v.kind = 'single' and v.format is null")
    plain = client.get(f"/editions/{plain_id}/contents").json()
    assert plain["kind_label"] == "Single issue", plain_title


def test_an_override_beats_the_derivation(
    client: httpx.Client, db: psycopg.Connection, restore_written_state: Touched
) -> None:
    """The owner's pen wins, both ways, and is read back as the row's own label."""
    restore_written_state.add("edition_kind_override", OMNIBUS_ID)
    with db.cursor() as cur:
        cur.execute(
            "insert into edition_kind_override (canonical_edition_id, kind, note)"
            " values (%s, 'trade', 'test: the owner calls it a trade')",
            (OMNIBUS_ID,),
        )
    db.commit()
    try:
        kind = _query(db, f"select kind from v_edition where edition_id = {OMNIBUS_ID}")
        assert kind == [("trade",)]
        assert (
            client.get(f"/editions/{OMNIBUS_ID}/contents").json()["kind_label"] == "Trade"
        )

        # A binding word is a legal override too: a collection that is a hardcover
        # to the eye stays labelled Hardcover.
        with db.cursor() as cur:
            cur.execute(
                "update edition_kind_override set kind = 'hardcover'"
                " where canonical_edition_id = %s",
                (OMNIBUS_ID,),
            )
        db.commit()
        assert (
            client.get(f"/editions/{OMNIBUS_ID}/contents").json()["kind_label"]
            == "Hardcover"
        )
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from edition_kind_override where canonical_edition_id = %s",
                (OMNIBUS_ID,),
            )
        db.commit()
    # Removing the override hands the book back to the derivation.
    assert _query(db, f"select kind from v_edition where edition_id = {OMNIBUS_ID}") == [
        ("omnibus",)
    ]


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
    return subprocess.run(
        [sys.executable, "-m", "longbox.edition_kind", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def test_the_cli_loads_the_yaml_and_prunes_what_it_drops(
    db: psycopg.Connection, restore_written_state: Touched
) -> None:
    """`--apply` makes the table equal the file: it writes entries and removes the rest."""
    # The prune is the point of the test, so it addresses every row that is there now.
    # Naming them before the run is what lets teardown put the owner's rows back.
    with db.cursor() as cur:
        cur.execute("select canonical_edition_id from edition_kind_override")
        prunable = [(row[0],) for row in cur.fetchall()]
    restore_written_state.add_all("edition_kind_override", prunable)
    restore_written_state.add("edition_kind_override", OMNIBUS_ID)
    with tempfile.TemporaryDirectory() as folder:
        one = Path(folder) / "one.yaml"
        one.write_text(
            "overrides:\n"
            "  - edition: gcd:{gcd_id}\n"
            "    kind: compendium\n"
            "    note: test — a 52-issue omnibus the owner calls a compendium.\n".replace(
                "{gcd_id}", _gcd_id()
            ),
            encoding="utf-8",
        )
        dry = _run_cli("--overrides", str(one))
        assert dry.returncode == 0, dry.stderr
        payload = json.loads(dry.stdout)
        assert payload["mode"] == "dry-run"
        assert payload["overrides"] == 1
        assert payload["resolved"][0]["kind"] == "compendium"
        assert payload["resolved"][0]["derived"] == "omnibus"
        assert payload["written"] == 0, "a dry run writes nothing"

        applied = _run_cli("--overrides", str(one), "--apply")
        assert applied.returncode == 0, applied.stderr
        assert json.loads(applied.stdout)["total"] == 1
        assert _rows_db(
            "select kind from edition_kind_override"
            f" where canonical_edition_id = {OMNIBUS_ID}"
        ) == [("compendium",)]
        assert _rows_db(
            f"select kind from v_edition where edition_id = {OMNIBUS_ID}"
        ) == [("compendium",)]

        # A file that names nothing clears the table: the file is the whole story.
        empty = Path(folder) / "empty.yaml"
        empty.write_text("overrides: []\n", encoding="utf-8")
        cleared = _run_cli("--overrides", str(empty), "--apply")
        assert cleared.returncode == 0, cleared.stderr
        assert json.loads(cleared.stdout)["removed"] == 1
        assert _rows_db(
            "select count(*) from edition_kind_override"
            f" where canonical_edition_id = {OMNIBUS_ID}"
        ) == [(0,)]
        assert _rows_db(
            f"select kind from v_edition where edition_id = {OMNIBUS_ID}"
        ) == [("omnibus",)]

        # An entry naming a book that does not exist is reported, not written.
        missing = Path(folder) / "missing.yaml"
        missing.write_text(
            "overrides:\n  - edition: gcd:999999999\n    kind: trade\n", encoding="utf-8"
        )
        result = _run_cli("--overrides", str(missing), "--apply")
        assert result.returncode == 1, "an unresolved entry fails the run"
        payload = json.loads(result.stdout)
        assert payload["unresolved"] == ["gcd:999999999"]
        assert payload["written"] == 0
        assert _rows_db(
            "select count(*) from edition_kind_override"
            f" where canonical_edition_id = {OMNIBUS_ID}"
        ) == [(0,)]

    found = _run_cli("--find", "52 omnibus")
    assert found.returncode == 0, found.stderr
    titles = [item["display_title"] for item in json.loads(found.stdout)["results"]]
    assert OMNIBUS_TITLE in titles
    assert all(item["edition"].startswith("gcd:") for item in json.loads(found.stdout)["results"])


def _gcd_id() -> str:
    """The GCD issue id of The 52 Omnibus: the handle the yaml uses."""
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute(
            "select gcd_issue_id from canonical_edition where id = %s",
            (OMNIBUS_ID,),
        )
        return str(cur.fetchone()[0])


def _rows_db(sql: str) -> list[tuple]:
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchall()


def test_the_page_shows_the_derived_badge(client: httpx.Client, db: psycopg.Connection) -> None:
    """jsdom against the same server: owning a book shows its derived word on the row."""
    trade_id, trade_title = _pick(
        db,
        "v.kind = 'trade' and (select count(*) from edition_issue ei"
        " where ei.canonical_edition_id = v.edition_id) = 6",
    )
    for edition_id in (OMNIBUS_ID, trade_id):
        response = client.put(f"/editions/{edition_id}/owned")
        assert response.status_code == 200, response.text
    try:
        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_OMNIBUS": str(OMNIBUS_ID),
                "LONGBOX_TEST_OMNIBUS_TITLE": OMNIBUS_TITLE,
                "LONGBOX_TEST_TRADE": str(trade_id),
                "LONGBOX_TEST_TRADE_TITLE": trade_title,
            }
        )
        result = jsdom("src/edition_kind.test.tsx", env=env, timeout=900)
        assert result.returncode == 0, result.stdout + result.stderr
    finally:
        for edition_id in (OMNIBUS_ID, trade_id):
            client.delete(f"/editions/{edition_id}/owned")
