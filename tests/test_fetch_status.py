"""D43 done-check: one deep fetch at a time, and a counter the page can read."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import unquote

import fetches
import httpx
import longbox.api.routers.volume_fetch as fetch_routes
import longbox.api.routers.volumes as volume_routes
import psycopg
import pytest
from fastapi.testclient import TestClient
from longbox.api import fetch_jobs
from longbox.api.app import app
from longbox.api.deps import get_fetch_transport
from longbox.api.library import _GALLERY_ROWS
from longbox.api.volumes import PairingOutcome
from longbox.canonical import ensure_cv_issue_rows, sync_canonical
from longbox.comicvine.client import RecordedDiscoveryTransport
from longbox.matching import pairing
from gcd_pairing_fixture import (
    DerivedRestore,
    GCD_PAIRING_ISSUES,
    GCD_PAIRING_NAME,
    GCD_PAIRING_PUBLISHER_NAME,
    GCD_PAIRING_SERIES,
    delete_gcd_pairing_fixture,
    seed_gcd_pairing_fixture,
)

from support import database_url, jsdom, serve

#: T44: the cv cache tables this module's app paths can rewrite in place. The app
#: upserts them on its own connections and commits there — `upsert_volumes`
#: rewrites pulled metadata, the issue upsert sets `fetched_at = now()` on
#: conflict, the status upsert sets `checked_at = now()` — so a cleanup that only
#: deletes the rows a test inserted cannot undo the move. Snapshot every column
#: keyed by primary key when the module starts, diff-restore at teardown, and
#: assert the tables are byte-exact again.
CV_CACHE_TABLES = ("cv.volume", "cv.issue", "cv.issue_status")

#: Child-first delete order and parent-first insert/update order. None of the
#: three tables carries a foreign key, so the order is determinism, not necessity.
CV_CACHE_DELETE_ORDER = ("cv.issue_status", "cv.issue", "cv.volume")
CV_CACHE_WRITE_ORDER = ("cv.volume", "cv.issue", "cv.issue_status")


def _cv_qualified(table: str) -> str:
    return ".".join(f'"{part}"' for part in table.split("."))


def _cv_primary_key(conn: psycopg.Connection, table: str) -> tuple[str, ...]:
    """The table's primary key, read from the catalog rather than typed here."""
    with conn.cursor() as cur:
        cur.execute(
            "select a.attname"
            " from pg_index i"
            " join pg_attribute a"
            "   on a.attrelid = i.indrelid and a.attnum = any(i.indkey)"
            " where i.indrelid = to_regclass(%s) and i.indisprimary"
            " order by array_position(i.indkey, a.attnum::smallint)",
            (table,),
        )
        key = tuple(row[0] for row in cur.fetchall())
    assert key, f"{table} has no primary key, so no row can be named"
    return key


class _CvSnapshot:
    """One cv cache table as it was: every column, indexed by primary key."""

    def __init__(self, conn: psycopg.Connection, table: str) -> None:
        self.table = table
        self.key = _cv_primary_key(conn, table)
        with conn.cursor() as cur:
            cur.execute(f"select * from {_cv_qualified(table)}")
            self.columns = tuple(description.name for description in cur.description)
            self.key_indexes = tuple(self.columns.index(column) for column in self.key)
            self.rows: dict[tuple, tuple] = {}
            for row in cur.fetchall():
                self.rows[self.key_of(row)] = row

    def key_of(self, row: tuple) -> tuple:
        return tuple(row[index] for index in self.key_indexes)


class CvCacheRestore:
    """Full-row snapshot/diff restore for the cv cache tables (T44).

    The snapshot is taken before the module's first test. `restore` puts back
    only the rows that moved — added rows deleted, missing rows re-inserted,
    changed rows updated — then re-reads every table and asserts exact equality
    with the pre-image, so an app-rewritten row a cleanup missed fails loudly
    instead of leaving the copy drifted. Any failure rolls the connection back
    before it propagates, so no partial restore can be committed by the fixture
    teardown.
    """

    def __init__(self, conn: psycopg.Connection) -> None:
        conn.rollback()
        self.snapshots = {table: _CvSnapshot(conn, table) for table in CV_CACHE_TABLES}
        conn.rollback()

    def restore(self, conn: psycopg.Connection) -> None:
        conn.rollback()
        try:
            with conn.cursor() as cur:
                diffs: dict[str, tuple[list[tuple], list[tuple], list[tuple]]] = {}
                for table, snapshot in self.snapshots.items():
                    cur.execute(f"select * from {_cv_qualified(table)}")
                    if tuple(d.name for d in cur.description) != snapshot.columns:
                        raise AssertionError(f"{table} columns moved during the run")
                    current = {snapshot.key_of(row): row for row in cur.fetchall()}
                    extra = sorted(set(current) - set(snapshot.rows), key=repr)
                    missing = sorted(set(snapshot.rows) - set(current), key=repr)
                    changed = sorted(
                        (
                            key
                            for key in set(snapshot.rows) & set(current)
                            if snapshot.rows[key] != current[key]
                        ),
                        key=repr,
                    )
                    diffs[table] = (extra, missing, changed)

                for table in CV_CACHE_DELETE_ORDER:
                    extra, _, _ = diffs[table]
                    if not extra:
                        continue
                    snapshot = self.snapshots[table]
                    where = " and ".join(f'"{column}" = %s' for column in snapshot.key)
                    cur.executemany(
                        f"delete from {_cv_qualified(table)} where {where}", extra
                    )

                for table in CV_CACHE_WRITE_ORDER:
                    snapshot = self.snapshots[table]
                    _, missing, changed = diffs[table]
                    if missing:
                        columns = ", ".join(f'"{c}"' for c in snapshot.columns)
                        placeholders = ", ".join(["%s"] * len(snapshot.columns))
                        cur.executemany(
                            f"insert into {_cv_qualified(table)} ({columns})"
                            f" values ({placeholders})",
                            [snapshot.rows[key] for key in missing],
                        )
                    if changed:
                        non_key = [
                            index
                            for index, column in enumerate(snapshot.columns)
                            if column not in snapshot.key
                        ]
                        assignments = ", ".join(
                            f'"{snapshot.columns[index]}" = %s' for index in non_key
                        )
                        where = " and ".join(
                            f'"{column}" = %s' for column in snapshot.key
                        )
                        parameters = [
                            tuple(snapshot.rows[key][index] for index in non_key)
                            + tuple(
                                snapshot.rows[key][snapshot.columns.index(column)]
                                for column in snapshot.key
                            )
                            for key in changed
                        ]
                        cur.executemany(
                            f"update {_cv_qualified(table)} set {assignments}"
                            f" where {where}",
                            parameters,
                        )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

        summary = {
            table: tuple(len(part) for part in diffs[table]) for table in CV_CACHE_TABLES
        }
        print(f"T44 cv-cache restore (extra, missing, changed): {summary}")

        # Re-read every table and assert exact equality with the pre-image.
        problems = []
        with conn.cursor() as cur:
            for table, snapshot in self.snapshots.items():
                cur.execute(f"select * from {_cv_qualified(table)}")
                current = {snapshot.key_of(row): row for row in cur.fetchall()}
                if current != snapshot.rows:
                    moved = (set(current) ^ set(snapshot.rows)) | {
                        key
                        for key in set(snapshot.rows) & set(current)
                        if snapshot.rows[key] != current[key]
                    }
                    problems.append(f"{table}: {len(moved)} rows differ")
        conn.rollback()
        assert not problems, "cv cache did not restore exactly: " + "; ".join(problems)


SECRET = "d43-fetch-status-secret"

#: A real 200-issue volume with no issue pages stored: the pass is one full slice.
VOLUME = 1683
VOLUME_NAME = "The Brave and the Bold"

#: D206: a synthetic book whose contents mix a fetched issue (cv.issue row present,
#: so `fetched_at` is set) and an unfetched one (canonical row with a cv_issue_id and
#: no cv.issue row — which the recorded fixture above holds a page for).
D206_VOLUME = 994_000_100
D206_NAME = "D206 Synthetic Book"
D206_GCD_PUBLISHER = 994_000_001
D206_GCD_SERIES = 994_000_002
D206_EDITION_GCD_ISSUE = 994_000_011
D206_FETCHED_CV = 994_000_201
D206_UNFETCHED_CV = 994_000_202
#: D14's own bound, restated here so the pin is visible: this is what one pass takes.
DEEP_BATCH = 25
#: How many pages the recorded fixture holds. More than one pass, so the batch is the
#: bound and not the fixture.
RECORDED_PAGES = 30
#: The rows this module writes into `cv.request_log` to fill the rolling hour.
BUDGET_ENDPOINT = "d43-test-budget"


def queue_of(db: psycopg.Connection, limit: int | None = None) -> list[int]:
    """The volume's unfetched issues, in the order `plan_volume_details` uses."""
    sql = (
        "select i.cv_issue_id from cv.issue i "
        "where i.cv_volume_id = %s "
        "  and not exists ("
        "      select 1 from cv.credit_fetch f "
        "      where f.kind = 'issue' and f.target_id = i.cv_issue_id"
        "  ) "
        "order by case when i.issue_number ~ '^[0-9]' then 0 else 1 end, "
        "    nullif(substring(i.issue_number from '^[0-9]+'), '')::numeric, "
        "    lower(i.issue_number), i.cv_issue_id"
    )
    args: tuple[object, ...] = (VOLUME,)
    if limit is not None:
        sql += " limit %s"
        args = (VOLUME, limit)
    with db.cursor() as cur:
        cur.execute(sql, args)
        return [row[0] for row in cur.fetchall()]


def stored_pages(db: psycopg.Connection) -> set[int]:
    """This module's own footprint: the credit markers for the recorded issues."""
    with db.cursor() as cur:
        cur.execute(
            "select target_id from cv.credit_fetch where kind = 'issue' "
            "and target_id in (select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (VOLUME,),
        )
        return {row[0] for row in cur.fetchall()}


def clear_pages(db: psycopg.Connection) -> None:
    """Start a pass from the plan's own premise: nothing stored for this volume."""
    with db.cursor() as cur:
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' "
            "and target_id in (select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (VOLUME,),
        )
    db.commit()


def user_state(db: psycopg.Connection) -> tuple[int, int]:
    with db.cursor() as cur:
        cur.execute("select count(*) from user_issue_read")
        reads = cur.fetchone()[0]
        cur.execute("select count(*) from user_series_cover")
        covers = cur.fetchone()[0]
    return reads, covers


#: D201: the SQL the endpoint's own list is measured against, computed here
#: straight from the tables so the pin cannot pass by agreeing with itself.
D201_MISSING_SQL = """
    select i.cv_issue_id
    from user_issue_read r
    join canonical_issue ci on ci.id = r.canonical_issue_id
    join cv.issue i on i.cv_issue_id = ci.cv_issue_id
    where not exists (
            select 1 from cv.issue_person p where p.cv_issue_id = i.cv_issue_id
          )
       or not exists (
            select 1 from cv.issue_character c where c.cv_issue_id = i.cv_issue_id
          )
    order by r.read_at desc, ci.id desc
"""


def missing_cv_ids(db: psycopg.Connection) -> list[int]:
    """The read issues missing credit rows, newest read first (D201)."""
    with db.cursor() as cur:
        cur.execute(D201_MISSING_SQL)
        return [row[0] for row in cur.fetchall()]


@pytest.fixture(scope="module")
def d201_target() -> int:
    """The read issue the D201 pin stores a recorded page for."""
    url = database_url()
    with psycopg.connect(url) as conn, conn.cursor() as cur:
        cur.execute(
            """
            select i.cv_issue_id
            from user_issue_read r
            join canonical_issue ci on ci.id = r.canonical_issue_id
            join cv.issue i on i.cv_issue_id = ci.cv_issue_id
            where (not exists (
                       select 1 from cv.issue_person p where p.cv_issue_id = i.cv_issue_id
                   )
                or not exists (
                       select 1 from cv.issue_character c where c.cv_issue_id = i.cv_issue_id
                   ))
              and not exists (
                       select 1 from issue_crosswalk x
                       where x.cv_issue_id = i.cv_issue_id and x.orphaned_at is null
                   )
            order by r.read_at desc, ci.id desc
            limit 1
            """
        )
        row = cur.fetchone()
    assert row is not None, "no read issue is missing its credit rows"
    return int(row[0])


@pytest.fixture(scope="module")
def recorded(tmp_path_factory: pytest.TempPathFactory, d201_target: int) -> Path:
    """A fixture of synthetic issue pages for the front of this volume's queue."""
    url = database_url()
    with psycopg.connect(url) as conn:
        plan = queue_of(conn, RECORDED_PAGES)
    assert len(plan) == RECORDED_PAGES, (
        f"the volume has {len(plan)} unfetched issues, fewer than the fixture's "
        f"{RECORDED_PAGES}"
    )
    pages = {
        f"issue/4000-{issue_id}": {
            "status_code": 1,
            "error": "OK",
            "results": {
                "id": issue_id,
                "deck": None,
                "description": None,
                "character_credits": [],
                "person_credits": [],
                "team_credits": [],
                "story_arc_credits": [],
                "_comment": "D43: a replayed page, not ComicVine's copy.",
            },
        }
        for issue_id in plan
    }
    with psycopg.connect(url) as conn, conn.cursor() as cur:
        cur.execute(
            "select cv_volume_id, issue_number, deck, description, cover_date, store_date "
            "from cv.issue where cv_issue_id = %s",
            (d201_target,),
        )
        volume, number, deck, description, cover_date, store_date = cur.fetchone()
        cur.execute("select cv_person_id, name from cv.person order by cv_person_id limit 1")
        person_id, person_name = cur.fetchone()
        cur.execute(
            "select cv_character_id, name from cv.character order by cv_character_id limit 1"
        )
        character_id, character_name = cur.fetchone()
    pages[f"issue/4000-{d201_target}"] = {
        "status_code": 1,
        "error": "OK",
        "results": {
            "id": d201_target,
            "deck": deck,
            "description": description,
            "issue_number": number,
            "cover_date": cover_date,
            "store_date": store_date,
            "name": None,
            "image": None,
            "volume": {"id": volume},
            "character_credits": [{"id": character_id, "name": character_name}],
            "person_credits": [
                {"id": person_id, "name": person_name, "role": "writer"}
            ],
            "team_credits": [],
            "story_arc_credits": [],
            "_comment": "D201: a replayed page that fills the credit rows.",
        },
    }
    # D206: the unfetched issue of the seeded book gets a page too (empty credits are
    # enough — the pin is the stored page, i.e. `fetched_at` appearing).
    pages[f"issue/4000-{D206_UNFETCHED_CV}"] = {
        "status_code": 1,
        "error": "OK",
        "results": {
            "id": D206_UNFETCHED_CV,
            "deck": None,
            "description": None,
            "issue_number": "2",
            "cover_date": None,
            "store_date": None,
            "name": None,
            "image": None,
            "volume": {"id": D206_VOLUME},
            "character_credits": [],
            "person_credits": [],
            "team_credits": [],
            "story_arc_credits": [],
            "_comment": "D206: a replayed page for the book's unfetched issue.",
        },
    }
    path = tmp_path_factory.mktemp("d43") / "issue-pages.json"
    path.write_text(json.dumps({"pages": pages}, indent=2), encoding="utf-8")
    return path


SERVER_SECRET = SECRET


@pytest.fixture(scope="module")
def server(recorded: Path) -> Iterator[str]:
    """The gate on, and the issue pages replayed from this module's fixture."""
    with serve(
        {
            "LONGBOX_SESSION_SECRET": SECRET,
            "LONGBOX_COOKIE_SECURE": "0",
            "LONGBOX_CV_RECORDED_ISSUES": str(recorded),
        }
    ) as base:
        yield base


@pytest.fixture(scope="module", autouse=True)
def restored(db: psycopg.Connection, d201_target: int) -> Iterator[None]:
    """Track the credit markers this module writes, and only those (D42).

    T44: also snapshot the cv cache tables this module's app paths rewrite in
    place, and diff-restore them at teardown with an exact-equality assert.
    """
    cv_cache = CvCacheRestore(db)
    before = stored_pages(db)
    reads = user_state(db)
    with db.cursor() as cur:
        cur.execute(
            "select credits from cv.credit_fetch where kind = 'issue' and target_id = %s",
            (d201_target,),
        )
        row = cur.fetchone()
    d201_marker_before = row[0] if row is not None else None
    # D201: the re-check stores with `overwrite`, which deletes the target's credit
    # rows before inserting the page's — so the rows the copy already had are
    # captured here and put back, exactly the D42 rule: added rows deleted, found
    # rows left alone.
    with db.cursor() as cur:
        cur.execute(
            "select cv_issue_id, cv_person_id, role from cv.issue_person where cv_issue_id = %s",
            (d201_target,),
        )
        d201_people_before = cur.fetchall()
        cur.execute(
            "select cv_issue_id, cv_character_id from cv.issue_character where cv_issue_id = %s",
            (d201_target,),
        )
        d201_characters_before = cur.fetchall()
    yield
    with db.cursor() as cur:
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' "
            "and target_id in (select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (VOLUME,),
        )
        if before:
            cur.execute(
                "insert into cv.credit_fetch (kind, target_id, credits) "
                "select 'issue', unnest(%s::bigint[]), 0 on conflict do nothing",
                (list(before),),
            )
        # D201: the re-check pin's rows for the target issue — its credit rows and
        # the marker the pass rewrote — go back to exactly what they were.
        cur.execute(
            "delete from cv.issue_person where cv_issue_id = %s", (d201_target,)
        )
        cur.execute(
            "delete from cv.issue_character where cv_issue_id = %s", (d201_target,)
        )
        if d201_people_before:
            cur.execute(
                "insert into cv.issue_person (cv_issue_id, cv_person_id, role) "
                "select * from unnest(%s::bigint[], %s::bigint[], %s::text[])",
                (
                    [row[0] for row in d201_people_before],
                    [row[1] for row in d201_people_before],
                    [row[2] for row in d201_people_before],
                ),
            )
        if d201_characters_before:
            cur.execute(
                "insert into cv.issue_character (cv_issue_id, cv_character_id) "
                "select * from unnest(%s::bigint[], %s::bigint[])",
                (
                    [row[0] for row in d201_characters_before],
                    [row[1] for row in d201_characters_before],
                ),
            )
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' and target_id = %s",
            (d201_target,),
        )
        if d201_marker_before is not None:
            cur.execute(
                "insert into cv.credit_fetch (kind, target_id, credits) values ('issue', %s, %s)",
                (d201_target, d201_marker_before),
            )
    db.commit()
    cv_cache.restore(db)
    assert user_state(db) == reads, "the module wrote a user table"


def test_the_slot_takes_one_pass_at_a_time(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """A second deep fetch is refused while one runs, and writes nothing."""
    job = None
    for _ in range(5):
        clear_pages(db)
        total = len(queue_of(db))
        assert total > DEEP_BATCH, f"the volume's queue shrank to {total}"

        previous = fetches.fetch_status(client)["last"]
        first = client.post(f"/volumes/{VOLUME}/deep-fetch")
        assert first.status_code == 202, first.text
        plan = first.json()
        assert plan["queued"] is True
        assert plan["planned_calls"] == total
        assert plan["reason"] is None

        second = client.post(f"/volumes/{VOLUME}/deep-fetch")
        assert second.status_code == 202, second.text
        refusal = second.json()
        job = fetches.wait_for_fetch(client, previous=previous)
        if refusal["queued"] is False:
            break
        # The pass closed before the second click landed: a second job is running
        # now, so wait for it before starting the attempt over.
        fetches.wait_for_fetch(client, previous=job)
    else:
        raise AssertionError("two deep fetches ran at the same time, five times running")

    assert refusal["reason"] == "a fetch is already running"
    assert refusal["planned_calls"] > 0, "a refused click reported an empty queue"

    # The pass that held the slot finished its whole batch, and the refused click
    # stored nothing of its own: one batch of markers, not two.
    assert job is not None
    assert job["state"] == "done"
    assert job["scope"] == "volume"
    assert (job["total"], job["done"], job["fetched"]) == (DEEP_BATCH,) * 3
    assert job["failed"] == 0
    assert job["finished_at"] is not None
    assert len(stored_pages(db)) == DEEP_BATCH


def test_the_status_counts_a_pass_while_it_runs(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """`GET /fetches/status` is sampled during the pass: the counters move."""
    clear_pages(db)
    total = len(queue_of(db))
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]

    started = client.post(f"/volumes/{VOLUME}/deep-fetch").json()
    assert started["queued"] is True
    assert started["planned_calls"] == total

    samples: list[dict] = []
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        payload = fetches.fetch_status(client)
        current = payload["current"]
        if current is None:
            samples.append(payload["last"])
            break
        samples.append(current)
        time.sleep(0.005)

    # Every answer was a whole job, never a half-updated one: the counters are read
    # under the same lock the pass updates them with.
    assert samples, "the status endpoint answered nothing"
    running = [sample for sample in samples if sample["state"] == "running"]
    assert running, "the pass was never caught running"
    assert all(sample["total"] == DEEP_BATCH for sample in samples)
    done = [sample["done"] for sample in samples]
    assert done == sorted(done), f"the counter went backwards: {done}"
    assert any(0 < sample["done"] < sample["total"] for sample in running), (
        f"the counter was never seen between the ends: {[s['done'] for s in running]}"
    )

    final = samples[-1]
    assert final["state"] == "done"
    assert final["reason"] is None
    assert final["finished_at"] is not None
    assert (final["done"], final["fetched"], final["failed"]) == (DEEP_BATCH, DEEP_BATCH, 0)
    assert final["scope"] == "volume"
    assert final["label"] == f"volume {VOLUME}"
    # The finished job is kept for the page that asks a moment too late.
    assert fetches.fetch_status(client)["last"] == final
    assert len(stored_pages(db)) == DEEP_BATCH
    # A replay spends nothing: the live budget is untouched.
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == log_before


def test_the_status_answers_without_a_token(server: str) -> None:
    """The counter is not the owner's data, and the page polls it every two seconds."""
    response = httpx.get(f"{server}/fetches/status", timeout=30.0)
    assert response.status_code == 200, response.text
    assert set(response.json()) == {"current", "last"}


def test_the_refusals_answer_as_they_did(
    server: str, client: httpx.Client, db: psycopg.Connection
) -> None:
    """The gate, the unknown volume and the rolling hour are unchanged by D43."""
    with httpx.Client(base_url=server, timeout=60.0) as anonymous:
        for path in (f"/volumes/{VOLUME}/deep-fetch", "/reads/deep-fetch"):
            refused = anonymous.post(path)
            assert refused.status_code == 401, path
            assert refused.json() == {"detail": "session token required"}

    assert (
        client.post("/volumes/999999999/deep-fetch").status_code == 404
    )

    total = len(queue_of(db))
    assert total > 0
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.request_log"
            " where requested_at > now() - interval '1 hour'"
        )
        hourly = cur.fetchone()[0]
        cur.execute(
            "insert into cv.request_log (endpoint, status)"
            " select %s, 200 from generate_series(1, %s)",
            (BUDGET_ENDPOINT, max(0, 200 - hourly)),
        )
    db.commit()
    try:
        response = client.post(f"/volumes/{VOLUME}/deep-fetch")
        assert response.status_code == 202, response.text
        plan = response.json()
        assert plan["queued"] is False
        assert plan["planned_calls"] == total
        assert plan["reason"] is not None
        assert plan["reason"].startswith("rolling hour cannot hold this pass")
        # A refusal starts no job, so the counter keeps naming the last real one.
        assert fetches.fetch_status(client)["current"] is None
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from cv.request_log where endpoint = %s", (BUDGET_ENDPOINT,)
            )
        db.commit()


def test_the_page_prints_the_counter_and_the_toast(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The real VolumeView in jsdom: "Fetching… n of 25", then the completion toast."""
    clear_pages(db)
    assert len(queue_of(db)) > DEEP_BATCH

    token = ""
    for cookie in client.cookies.jar:
        if cookie.name == "longbox_session":
            token = str(cookie.value)
    assert token, "the session response set no token"

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": token,
            "LONGBOX_TEST_VOLUME": str(VOLUME),
            "LONGBOX_TEST_BATCH": str(DEEP_BATCH),
        }
    )
    result = jsdom("src/fetch_progress.test.tsx", env=env, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr

    # The click really fetched: the page waited for the job to close before toasting.
    assert len(stored_pages(db)) == DEEP_BATCH

    # D82: the pass pairs its volume when it ends, and this volume is paired
    # already — `volume_crosswalk` has it. "Never re-pair" means not even the
    # record is written, so the row count here is the pin.
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from volume_pairing where cv_volume_id = %s", (VOLUME,)
        )
        assert cur.fetchone()[0] == 0, "a paired volume was paired again"


def test_the_pass_pairs_its_volume_when_it_ends(monkeypatch) -> None:
    """D82: the hook is the fetch's own last step, on the volume it just stored."""
    calls: list[int] = []

    def stub(conn: psycopg.Connection, cv_volume_id: int) -> pairing.Pairing:
        calls.append(cv_volume_id)
        return pairing.Pairing(pairing.DECISION_PAIRED, True)

    monkeypatch.setattr(pairing, "pair_after_fetch", stub)
    job = fetch_jobs.FetchJob(scope="volume", label=f"volume {VOLUME}", total=0)

    reason = fetch_jobs.run_volume_details(
        job,
        cv_volume_id=VOLUME,
        batch=[],
        transport=None,
        api_key=None,
    )

    assert reason is None
    assert calls == [VOLUME], "the pass ended without pairing its volume"


def test_a_pairing_failure_leaves_the_volume_unpaired_and_the_pass_finished(
    monkeypatch, caplog
) -> None:
    """A matcher that raises is a volume nobody paired, not a fetch that failed."""

    def stub(conn: psycopg.Connection, cv_volume_id: int) -> pairing.Pairing:
        raise RuntimeError("the matcher is unavailable")

    monkeypatch.setattr(pairing, "pair_after_fetch", stub)
    job = fetch_jobs.FetchJob(scope="volume", label=f"volume {VOLUME}", total=0)

    with caplog.at_level("ERROR", logger="longbox.fetch"):
        reason = fetch_jobs.run_volume_details(
            job,
            cv_volume_id=VOLUME,
            batch=[],
            transport=None,
            api_key=None,
        )

    assert reason is None, "a pairing failure was reported as a failed fetch"
    assert any("pairing volume" in record.message for record in caplog.records)


def test_the_issue_page_pairs_its_volume_when_it_lands(monkeypatch) -> None:
    """D117b: a page fetched by id is also the moment its volume can be paired."""
    calls: list[int] = []
    # A synthetic id: the store is stubbed, so nothing is written for it and the id
    # does not have to exist in `cv.issue`.
    issue = 9_100_000

    class Page:
        cv_issue_id = issue
        cv_volume_id = VOLUME
        characters: tuple[tuple[int, str], ...] = ()
        people: tuple[tuple[int, str, str | None], ...] = ()

    class Source:
        def issue_page(self, cv_issue_id: int) -> Page:
            assert cv_issue_id == issue
            return Page()

    def stub(conn: psycopg.Connection, cv_volume_id: int) -> pairing.Pairing:
        calls.append(cv_volume_id)
        return pairing.Pairing(pairing.DECISION_PAIRED, True)

    monkeypatch.setattr(fetch_jobs, "CreditSource", lambda client: Source())
    monkeypatch.setattr(fetch_jobs, "store_issue_credits", lambda *a, **k: {})
    monkeypatch.setattr(fetch_jobs, "clear_failure", lambda conn, issue_id: None)
    monkeypatch.setattr(pairing, "pair_after_fetch", stub)
    job = fetch_jobs.FetchJob(scope="issue", label="this issue", total=1)

    reason = fetch_jobs.run_issue_page(
        job, cv_issue_id=issue, overwrite=False, transport=None, api_key=None
    )

    assert reason is None
    assert calls == [VOLUME], "the page landed without pairing its volume"


#: A catalogue-only volume with no issue rows at all, so the plain refresh route takes
#: its storing path rather than its "already fetched" refusal — and stores nothing once
#: `fetch_issues` is stubbed.
UNFETCHED_VOLUME = 921


#: D120: a catalogue-only volume with no issue rows at all, so a refresh is the first
#: thing to write to it — and a second refresh is what the old route refused.
D120_VOLUME = 923
D120_ISSUES = (9_100_001, 9_100_002, 9_100_003)
D120_NEW = 9_100_004


def d120_page(ids: tuple[int, ...]) -> dict:
    """One issue-list answer, in the shape `fetch_volume_issues` paginates over."""
    return {
        "status_code": 1,
        "error": "OK",
        "limit": 100,
        "offset": 0,
        "number_of_page_results": len(ids),
        "number_of_total_results": len(ids),
        "results": [
            {
                "id": issue_id,
                "issue_number": str(number),
                "cover_date": None,
                "store_date": None,
                "name": None,
            }
            for number, issue_id in enumerate(ids, start=1)
        ],
    }


class D120Transport:
    """Answers each issue-list query with the next page, so a second pull sees more."""

    def __init__(self, pages: list[dict]) -> None:
        self.pages = pages
        self.calls: list[str] = []

    def __call__(
        self, url: str, headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        self.calls.append(url)
        page = self.pages[min(len(self.calls) - 1, len(self.pages) - 1)]
        return 200, {}, json.dumps(page).encode("utf-8")


def d120_stored(conn: psycopg.Connection) -> list[int]:
    with conn.cursor() as cur:
        cur.execute(
            "select cv_issue_id from cv.issue where cv_volume_id = %s "
            "order by case when issue_number ~ '^[0-9]' then 0 else 1 end, "
            "  nullif(substring(issue_number from '^[0-9]+'), '')::numeric, "
            "  lower(issue_number), cv_issue_id",
            (D120_VOLUME,),
        )
        return [row[0] for row in cur.fetchall()]


def d120_cleanup(conn: psycopg.Connection) -> None:
    """Remove exactly what the two refreshes wrote for this volume (D42)."""
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "delete from notification_event where cv_volume_id = %s", (D120_VOLUME,)
        )
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in "
            "(select id from canonical_issue where cv_issue_id in "
            " (select cv_issue_id from cv.issue where cv_volume_id = %s))",
            (D120_VOLUME,),
        )
        cur.execute(
            "delete from canonical_issue where cv_issue_id in "
            "(select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (D120_VOLUME,),
        )
        cur.execute("delete from cv.issue where cv_volume_id = %s", (D120_VOLUME,))
        cur.execute(
            "delete from cv.issue_status where cv_volume_id = %s", (D120_VOLUME,)
        )
        cur.execute(
            "delete from volume_pairing where cv_volume_id = %s", (D120_VOLUME,)
        )
    conn.commit()


def log_count(conn: psycopg.Connection) -> int:
    """How many rows `cv.request_log` holds — the budget's own record."""
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


def test_d120_the_refresh_re_pulls_the_list_and_stores_a_new_issue(
    db: psycopg.Connection, monkeypatch
) -> None:
    """D120: refresh re-pulls every time, and ComicVine's new issue lands."""
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_volume_id = %s", (D120_VOLUME,)
        )
        assert cur.fetchone()[0] == 0, "an earlier test left this volume's issues"
    log_before = log_count(db)
    pairs: list[int] = []

    def stub(conn: psycopg.Connection, cv_volume_id: int) -> pairing.Pairing:
        pairs.append(cv_volume_id)
        return pairing.Pairing(pairing.DECISION_NO_ISSUES, False)

    monkeypatch.setattr(pairing, "pair_after_fetch", stub)
    monkeypatch.setenv("COMICVINE_API_KEY", "d120-test")
    try:
        first_transport = D120Transport([d120_page(D120_ISSUES)])
        first = fetch_routes.request_volume_issues(D120_VOLUME, db, first_transport)
        assert first.queued is True, first.reason
        assert first.planned_calls == 1, first
        assert d120_stored(db) == list(D120_ISSUES)
        assert len(first_transport.calls) == 1, "one page of three is one call"

        second_transport = D120Transport([d120_page(D120_ISSUES + (D120_NEW,))])
        second = fetch_routes.request_volume_issues(D120_VOLUME, db, second_transport)
        # The refusal is gone: the same call, one page again, and the new issue stored.
        assert second.queued is True, second
        assert second.reason is None, second
        assert second.planned_calls == 1, second
        assert len(second_transport.calls) == 1
        assert d120_stored(db) == [*D120_ISSUES, D120_NEW]

        # An unchanged list still writes nothing: same answer, no new rows.
        third_transport = D120Transport([d120_page(D120_ISSUES + (D120_NEW,))])
        third = fetch_routes.request_volume_issues(D120_VOLUME, db, third_transport)
        assert third.queued is True, third
        assert d120_stored(db) == [*D120_ISSUES, D120_NEW]

        # D117's hook ran on both refreshes, so the matcher saw this volume twice.
        assert pairs == [D120_VOLUME, D120_VOLUME, D120_VOLUME], pairs
    finally:
        d120_cleanup(db)
    # The recorded transport keeps its calls in memory: the real log did not move.
    assert log_count(db) == log_before
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_volume_id = %s", (D120_VOLUME,)
        )
        assert cur.fetchone()[0] == 0, "the test left issues behind"


def test_d120_the_enrich_route_answers_about_the_record_not_the_list(
    db: psycopg.Connection, monkeypatch
) -> None:
    """D120: only the issue list is unconditional; the catalogue record keeps its shape."""
    with db.cursor() as cur:
        cur.execute(
            "select coalesce(enriched, false) from cv.catalog_volume where cv_volume_id = %s",
            (D120_VOLUME,),
        )
        row = cur.fetchone()
    assert row is not None, "the fixture volume is not in the catalogue"

    transport = D120Transport([d120_page(D120_ISSUES)])
    monkeypatch.delenv("COMICVINE_API_KEY", raising=False)
    refused = volume_routes.enrich_catalogue_volume(D120_VOLUME, db, None)
    assert refused.queued is False
    assert refused.reason == "COMICVINE_API_KEY is not set", refused.reason
    assert transport.calls == [], "a refused enrich spent a call"

def test_the_volume_refresh_route_pairs_after_it_stores(db: psycopg.Connection, monkeypatch) -> None:
    """D117b: the plain volume refresh runs the matcher, not only the deep fetch."""
    calls: list[int] = []

    def stub(conn: psycopg.Connection, cv_volume_id: int) -> pairing.Pairing:
        calls.append(cv_volume_id)
        return pairing.Pairing(pairing.DECISION_PAIRED, True)

    monkeypatch.setenv("COMICVINE_API_KEY", "d117b-test")
    monkeypatch.setattr(fetch_routes, "fetch_issues", lambda conn, client, vid: 0)
    monkeypatch.setattr(fetch_routes, "ensure_cv_issue_rows", lambda conn, vid: 0)
    monkeypatch.setattr(pairing, "pair_after_fetch", stub)

    plan = fetch_routes.request_volume_issues(UNFETCHED_VOLUME, db, None)

    assert plan.queued is True, plan.reason
    assert calls == [UNFETCHED_VOLUME], "the refresh stored without pairing its volume"


def test_a_chosen_few_issues_are_the_whole_pass(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D88: three chosen issues are three calls and three markers, nothing else."""
    clear_pages(db)
    recorded = queue_of(db, RECORDED_PAGES)
    assert len(recorded) == RECORDED_PAGES, "the fixture no longer covers the queue"
    chosen = recorded[:3]

    plan, job = fetches.post_and_wait(
        client, f"/volumes/{VOLUME}/deep-fetch", body={"issue_ids": chosen}
    )
    assert plan["planned_calls"] == 3, "the body did not narrow the plan"
    assert plan["queued"] is True and plan["reason"] is None
    assert job is not None and job["state"] == "done"
    assert (job["total"], job["done"], job["fetched"]) == (3, 3, 3)

    # Exactly the chosen three were fetched: the rest of the queue is untouched.
    assert stored_pages(db) == set(chosen)


def test_choosing_everything_is_the_click_it_always_was(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D88's backward compatibility: no body means the whole remaining volume."""
    clear_pages(db)
    queue = queue_of(db)
    assert len(queue) == 200

    whole, first = fetches.post_and_wait(client, f"/volumes/{VOLUME}/deep-fetch")
    assert whole["planned_calls"] == len(queue)
    assert whole["queued"] is True and whole["reason"] is None
    assert first is not None and first["total"] == DEEP_BATCH

    clear_pages(db)
    listed, second = fetches.post_and_wait(
        client, f"/volumes/{VOLUME}/deep-fetch", body={"issue_ids": queue}
    )
    assert listed == whole, "the body changed the pass the plain click plans"
    assert second is not None
    assert (second["total"], second["fetched"]) == (first["total"], first["fetched"])


def test_an_empty_selection_is_refused_politely(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D88: choosing nothing chooses nothing — it is not the whole volume."""
    clear_pages(db)
    before = fetches.fetch_status(client)["last"]
    response = client.post(f"/volumes/{VOLUME}/deep-fetch", json={"issue_ids": []})
    assert response.status_code == 202, response.text
    plan = response.json()
    assert plan["queued"] is False
    assert plan["planned_calls"] == 0
    assert plan["reason"] is not None and "no issue was chosen" in plan["reason"]
    assert fetches.fetch_status(client)["last"] == before, "an empty choice started a job"
    assert stored_pages(db) == set()


def test_a_second_click_plans_only_what_the_first_left(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D88: the chosen set is resumable — a re-click fetches only the remainder."""
    clear_pages(db)
    chosen = queue_of(db, 2)

    plan, job = fetches.post_and_wait(
        client, f"/volumes/{VOLUME}/deep-fetch", body={"issue_ids": chosen}
    )
    assert plan["planned_calls"] == 2
    assert job is not None and job["fetched"] == 2
    assert stored_pages(db) == set(chosen)

    again = client.post(f"/volumes/{VOLUME}/deep-fetch", json={"issue_ids": chosen})
    assert again.status_code == 202, again.text
    repeated = again.json()
    assert repeated["queued"] is False and repeated["planned_calls"] == 0
    assert repeated["reason"] is not None and "already has its page" in repeated["reason"]

    # A foreign id is dropped by the queue, not fetched: of a fetched id, an unfetched
    # one and an id from no volume, the plan is the one that still needs a page.
    remaining = next(issue for issue in queue_of(db, 3) if issue not in chosen)
    mixed = chosen[:1] + [remaining, 900_000_001]
    plan, job = fetches.post_and_wait(
        client, f"/volumes/{VOLUME}/deep-fetch", body={"issue_ids": mixed}
    )
    assert plan["planned_calls"] == 1
    assert job is not None and job["fetched"] == 1
    assert stored_pages(db) == set(chosen) | {remaining}

# --- D91: the catalogue reload -------------------------------------------------

#: Its own synthetic band, so this file and the Discover page's reload test cannot
#: collide in the catalogue. ComicVine ids run to about 1.4M.
CATALOGUE_BAND = 992_000_001
CATALOGUE_NEW = (CATALOGUE_BAND + 1, CATALOGUE_BAND + 2)


def catalogue_publisher(name: str, ids: tuple[int, ...]) -> dict:
    """A publisher page carrying the band's volumes, in the endpoint's own shape."""
    return {
        "status_code": 1,
        "error": "OK",
        "results": {
            "id": 10,
            "name": "DC Comics",
            "volumes": [
                {
                    "id": value,
                    "name": f"{name}-{index}",
                    "api_detail_url": f"https://example.invalid/4050-{value}/",
                    "site_detail_url": f"https://example.invalid/v/{value}/",
                }
                for index, value in enumerate(ids)
            ],
        },
    }


def catalogue_volumes(name: str, ids: tuple[int, ...]) -> dict:
    """The fifty-id page: the details the reload stores, covers and years included."""
    return {
        "status_code": 1,
        "error": "OK",
        "number_of_total_results": len(ids),
        "results": [
            {
                "id": value,
                "name": f"{name}-{index}",
                "count_of_issues": 6,
                "start_year": 2000 + index,
                "date_last_updated": "2026-11-27 09:00:00",
                "image": {"medium_url": f"https://example.invalid/{name}-{index}.jpg"},
                "publisher": {"id": 10, "name": "DC Comics"},
                "deck": f"{name} {index}",
            }
            for index, value in enumerate(ids)
        ],
    }


def clear_catalogue_band(db: psycopg.Connection) -> None:
    with db.cursor() as cur:
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id between %s and %s",
            (CATALOGUE_BAND, CATALOGUE_BAND + 2),
        )
    db.commit()


def wait_for_catalogue_job(client) -> dict:
    """Follow the reload's own job to its end, the way the page's poll does."""
    for _ in range(200):
        status = client.get("/fetches/status").json()
        if status["current"] is None and status["last"] is not None:
            return status["last"]
        time.sleep(0.05)
    raise AssertionError("the catalogue reload never left the slot")


def test_the_catalogue_reload_is_a_publisher_call_then_one_batch(
    db: psycopg.Connection,
) -> None:
    """D91: the slot, the two call kinds, and what the second click costs."""
    clear_catalogue_band(db)
    with db.cursor() as cur:
        cur.execute(
            "insert into cv.catalog_volume (cv_volume_id, name, fetched_at)"
            " values (%s, %s, now())",
            (CATALOGUE_BAND, "zz-d91b-known"),
        )
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]
    db.commit()

    publisher = catalogue_publisher(
        "zz-d91b", (CATALOGUE_BAND, *CATALOGUE_NEW)
    )
    transport = RecordedDiscoveryTransport(
        publisher, [catalogue_volumes("zz-d91b-new", CATALOGUE_NEW)]
    )
    app.dependency_overrides[get_fetch_transport] = lambda: transport
    try:
        with TestClient(app) as client:
            plan = client.post("/discovery/reload")
            assert plan.status_code == 202, plan.text
            body = plan.json()
            assert body["queued"] is True
            # The plan cannot know the count: no request waits on ComicVine (D43).
            assert body["new_volumes"] is None
            assert body["planned_calls"] == 1

            last = wait_for_catalogue_job(client)
            assert last["scope"] == "catalogue"
            assert last["state"] == "done", last
            assert last["new_volumes"] == 2
            assert last["enriched"] == 2
            # One call per step: the publisher page, then one fifty-id batch.
            assert last["total"] == 2
            assert last["done"] == 2

            # The calls themselves, in order and in full.
            assert len(transport.requested) == 2, transport.requested
            probe, batch = transport.requested
            assert probe.startswith("publisher/4010-10/?")
            assert "field_list=id%2Cname%2Cvolumes" in probe
            assert batch.startswith("volumes/?")
            assert (
                "filter=id%3A"
                + "%7C".join(str(value) for value in CATALOGUE_NEW)
                in batch
            ), batch
            assert "limit=50" in batch and "offset=0" in batch

            # The two new volumes are in the catalogue, enriched, with their covers.
            with db.cursor() as cur:
                cur.execute(
                    "select cv_volume_id, enriched, cover_url from cv.catalog_volume"
                    " where cv_volume_id between %s and %s order by cv_volume_id",
                    (CATALOGUE_BAND, CATALOGUE_BAND + 2),
                )
                rows = cur.fetchall()
            assert [row[0] for row in rows] == [CATALOGUE_BAND, *CATALOGUE_NEW]
            assert rows[0][1:] == (False, None)
            for row in rows[1:]:
                assert row[1] is True and row[2]

            # --- the second click: the probe, and nothing else ----------------
            again = client.post("/discovery/reload")
            assert again.status_code == 202, again.text
            assert again.json()["queued"] is True
            last = wait_for_catalogue_job(client)
            assert last["new_volumes"] == 0
            assert last["enriched"] == 0
            assert last["done"] == 1 and last["total"] == 1
            assert len(transport.requested) == 3, transport.requested
            assert transport.requested[-1].startswith("publisher/4010-10/")

        # A recorded run keeps its calls in memory: the rolling hour is untouched.
        with db.cursor() as cur:
            cur.execute("select count(*) from cv.request_log")
            assert cur.fetchone()[0] == log_before
    finally:
        app.dependency_overrides.pop(get_fetch_transport, None)
        clear_catalogue_band(db)


def test_the_reload_refuses_while_the_slot_or_the_hour_is_taken(
    server: str, client: httpx.Client, db: psycopg.Connection
) -> None:
    """D91's refusals: the gate, the rolling hour, and a running pass."""
    with httpx.Client(base_url=server, timeout=60.0) as anonymous:
        refused = anonymous.post("/discovery/reload")
        assert refused.status_code == 401
        assert refused.json() == {"detail": "session token required"}

    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.request_log"
            " where requested_at > now() - interval '1 hour'"
        )
        hourly = cur.fetchone()[0]
        cur.execute(
            "insert into cv.request_log (endpoint, status)"
            " select %s, 200 from generate_series(1, %s)",
            (BUDGET_ENDPOINT, max(0, 200 - hourly)),
        )
    db.commit()
    try:
        response = client.post("/discovery/reload")
        assert response.status_code == 202, response.text
        plan = response.json()
        assert plan["queued"] is False
        assert plan["planned_calls"] == 1
        assert plan["reason"] is not None
        assert plan["reason"].startswith("rolling hour is full")
        # A refusal starts no job, so the counter keeps naming the last real one.
        assert fetches.fetch_status(client)["current"] is None
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from cv.request_log where endpoint = %s", (BUDGET_ENDPOINT,)
            )
        db.commit()

    # Nothing was written by either refusal: the catalogue is where it was.
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.catalog_volume where cv_volume_id between %s and %s",
            (CATALOGUE_BAND, CATALOGUE_BAND + 2),
        )
        assert cur.fetchone()[0] == 0


# ---------------------------------------------------------------------------
# D123: the refresh's plan is kept, and one button spends the calls that answer it.
# ---------------------------------------------------------------------------

#: A volume of this file's own with one issue read, so the shelf calls it Caught up
#: until the drain stores the two ComicVine has and we do not. The name and the issue
#: numbers are the D82 fixture's — the shared synthetic high-ID GCD series, #3-#5,
#: 1936 — because a badge can only move for a volume the matcher can pair: a
#: canonical row the projection leaves cv-only carries no series to be counted under.
D123_VOLUME = 993_821
D123_GCD_SERIES = GCD_PAIRING_SERIES
D123_NAME = GCD_PAIRING_NAME
D123_PUBLISHER = GCD_PAIRING_PUBLISHER_NAME
D123_ISSUES = (
    (993_821_001, "3", "1936-07-00", GCD_PAIRING_ISSUES[0]),
    (993_821_002, "4", "1936-08-00", GCD_PAIRING_ISSUES[1]),
    (993_821_003, "5", "1936-09-00", GCD_PAIRING_ISSUES[2]),
)


def d123_page() -> dict:
    """The fixture's issue list, in the shape `fetch_volume_issues` paginates over."""
    return {
        "status_code": 1,
        "error": "OK",
        "limit": 100,
        "offset": 0,
        "number_of_page_results": len(D123_ISSUES),
        "number_of_total_results": len(D123_ISSUES),
        "results": [
            {
                "id": issue_id,
                "issue_number": number,
                "cover_date": cover_date,
                "store_date": None,
                "name": None,
            }
            for issue_id, number, cover_date, _ in D123_ISSUES
        ],
    }


class D123Transport:
    """Answers issue-list queries, and records what was asked for."""

    def __init__(self, page: dict) -> None:
        self.page = page
        self.calls: list[str] = []

    def __call__(
        self, url: str, headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        self.calls.append(url)
        return 200, {}, json.dumps(self.page).encode("utf-8")


class D123Volumes:
    """Answers volume metadata with the counts already stored, and nothing else."""

    def __init__(self, db: psycopg.Connection) -> None:
        self.calls: list[str] = []
        with db.cursor() as cur:
            cur.execute(
                "select v.cv_volume_id, v.name, v.cv_publisher_id, v.publisher_name,"
                "       v.count_of_issues, v.last_issue_id, v.date_last_updated"
                " from cv.volume v"
                " join volume_crosswalk vc on vc.cv_volume_id = v.cv_volume_id"
                " where vc.orphaned_at is null"
                " order by v.cv_volume_id"
            )
            rows = cur.fetchall()
        self.results = [
            {
                "id": row[0],
                "name": row[1],
                "publisher": {"id": row[2] or 0, "name": row[3] or ""},
                "count_of_issues": row[4],
                "last_issue": {"id": row[5]} if row[5] else None,
                "date_last_updated": (
                    row[6].strftime("%Y-%m-%d %H:%M:%S") if row[6] else None
                ),
            }
            for row in rows
        ]

    def __call__(
        self, url: str, headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        self.calls.append(url)
        # `filter=id:1|2|3` — answer for those ids only, as ComicVine would. A reply
        # that carried the whole shelf would make `run_queue` plan volumes the route
        # never asked about.
        wanted = set()
        query = unquote(url.split("?", 1)[1]) if "?" in url else ""
        for part in query.split("&"):
            if part.startswith("filter=id:"):
                wanted = {int(item) for item in part[len("filter=id:") :].split("|")}
        results = [row for row in self.results if not wanted or row["id"] in wanted]
        page = {
            "status_code": 1,
            "error": "OK",
            "limit": 100,
            "offset": 0,
            "number_of_page_results": len(results),
            "number_of_total_results": len(results),
            "results": results,
        }
        return 200, {}, json.dumps(page).encode("utf-8")


def d123_cleanup(conn: psycopg.Connection) -> None:
    """Remove exactly what this fixture wrote (D42). The synthetic GCD rows are ours."""
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "delete from notification_event where cv_volume_id = %s", (D123_VOLUME,)
        )
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in "
            "(select id from canonical_issue where cv_issue_id in "
            " (select cv_issue_id from cv.issue where cv_volume_id = %s)"
            " or canonical_series_id in (select id from canonical_series"
            "   where cv_volume_id = %s))",
            (D123_VOLUME, D123_VOLUME),
        )
        cur.execute(
            "delete from issue_crosswalk where cv_issue_id in "
            "(select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (D123_VOLUME,),
        )
        cur.execute(
            "delete from canonical_issue where cv_issue_id in "
            "(select cv_issue_id from cv.issue where cv_volume_id = %s)"
            " or canonical_series_id in (select id from canonical_series"
            "   where cv_volume_id = %s)",
            (D123_VOLUME, D123_VOLUME),
        )
        cur.execute("delete from cv.issue where cv_volume_id = %s", (D123_VOLUME,))
        cur.execute(
            "delete from cv.issue_status where cv_volume_id = %s", (D123_VOLUME,)
        )
        cur.execute(
            "delete from volume_pairing where cv_volume_id = %s", (D123_VOLUME,)
        )
        cur.execute(
            "delete from volume_crosswalk where cv_volume_id = %s", (D123_VOLUME,)
        )
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s", (D123_VOLUME,)
        )
        cur.execute("delete from cv.volume where cv_volume_id = %s", (D123_VOLUME,))
    delete_gcd_pairing_fixture(conn)
    conn.commit()


def d123_seed(conn: psycopg.Connection) -> int:
    """A current volume with one issue read and two ComicVine has and we do not."""
    d123_cleanup(conn)
    seed_gcd_pairing_fixture(conn)
    with conn.cursor() as cur:
        cur.execute(
            "insert into cv.volume (cv_volume_id, name, cv_publisher_id,"
            " publisher_name, count_of_issues) values (%s, %s, 1, %s, %s)",
            (D123_VOLUME, D123_NAME, D123_PUBLISHER, len(D123_ISSUES)),
        )
        cur.execute(
            "insert into canonical_series (cv_volume_id, gcd_series_id, name)"
            " values (%s, %s, %s) returning id",
            (D123_VOLUME, D123_GCD_SERIES, D123_NAME),
        )
        series_id = cur.fetchone()[0]
        # No `volume_crosswalk` row on purpose: the drain's own matcher writes it. A
        # pre-paired volume short-circuits `pair_after_fetch` (D117's idempotence), so
        # seeding the pair would leave the new issues cv-only and the badge unmoved —
        # the fixture has to start where a never-fetched volume starts.
        # The one issue on the shelf, read and GCD-linked: issue_count 1, read 1.
        first_issue, _, _, first_gcd_issue = D123_ISSUES[0]
        cur.execute(
            "insert into canonical_issue (cv_issue_id, gcd_issue_id,"
            " canonical_series_id) values (%s, %s, %s) returning id",
            (first_issue, first_gcd_issue, series_id),
        )
        canonical_id = cur.fetchone()[0]
        cur.execute(
            "insert into user_issue_read (canonical_issue_id, read_at)"
            " values (%s, current_date)",
            (canonical_id,),
        )
    conn.commit()
    return series_id


def d123_gallery(conn: psycopg.Connection) -> dict:
    """The fixture's card, as `/library/gallery` states it."""
    from longbox.api.library import load_gallery

    gallery = load_gallery(conn)
    for volume in gallery.volumes:
        if volume.cv_volume_id == D123_VOLUME:
            return volume.model_dump()
    raise AssertionError("the fixture volume is not on the shelf")


def test_d123_the_refresh_keeps_the_plan_instead_of_dropping_it(db: psycopg.Connection) -> None:
    """The owner's report: "3 issue lists changed", and nothing to act on."""
    from longbox.api.volumes import queued_lists

    log_before = log_count(db)
    transport = D123Volumes(db)
    plan = fetch_routes.refresh_volumes(db, transport, "current")

    assert plan.queued is True, plan.reason
    assert transport.calls, "the refresh made no call"
    expected = queued_lists(db)
    assert plan.queued_volumes == len(plan.queue) == len(expected), (
        f"the plan answered {plan.queued_volumes} queued and listed {len(plan.queue)}"
    )
    assert [item.cv_volume_id for item in plan.queue] == [
        item.cv_volume_id for item in expected
    ]
    assert [item.name for item in plan.queue] == [item.name for item in expected]
    assert all(item.reasons for item in plan.queue), "a queued volume stated no reason"
    # A recorded run keeps its calls in memory: the real log did not move.
    assert log_count(db) == log_before


def test_d123_the_drain_route_names_the_queue_and_refuses_without_a_key(
    db: psycopg.Connection, monkeypatch
) -> None:
    """No key is the ordinary refusal, and it costs no call and starts no job."""
    from longbox.api.volumes import queued_lists

    monkeypatch.delenv("COMICVINE_API_KEY", raising=False)
    expected = queued_lists(db)
    assert expected, "nothing is queued, so the refusal cannot be observed"

    planned = fetch_routes.fetch_queued_lists(db, None)

    assert planned.queued is False
    assert planned.reason == "COMICVINE_API_KEY is not set", planned.reason
    assert planned.volumes == len(expected)
    assert planned.planned_calls > 0
    assert fetch_jobs.status().current is None, "a refusal started a job"


def test_d123_the_drain_refuses_a_full_rolling_hour(
    db: psycopg.Connection, monkeypatch
) -> None:
    """The budget guard is the same one every fetch takes, and it fires here too."""
    from longbox.api.volumes import queued_lists

    monkeypatch.setenv("COMICVINE_API_KEY", "d123-test")
    expected = queued_lists(db)
    assert expected
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.request_log"
            " where requested_at > now() - interval '1 hour'"
        )
        hourly = cur.fetchone()[0]
        cur.execute(
            "insert into cv.request_log (endpoint, status)"
            " select %s, 200 from generate_series(1, %s)",
            (BUDGET_ENDPOINT, max(0, 200 - hourly)),
        )
    db.commit()
    try:
        planned = fetch_routes.fetch_queued_lists(db, D123Volumes(db))
        assert planned.queued is False
        assert planned.reason is not None
        assert planned.reason.startswith("rolling hour is full"), planned.reason
        assert planned.volumes == len(expected)
        assert fetch_jobs.status().current is None, "a refusal started a job"
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from cv.request_log where endpoint = %s", (BUDGET_ENDPOINT,)
            )
        db.commit()


def test_d123_the_drain_stores_the_list_canonicalizes_it_and_flips_the_badge(
    db: psycopg.Connection,
) -> None:
    """The whole claim, on a fixture volume: pull, canonicalize, pair, and the badge."""
    log_before = log_count(db)
    restoration = DerivedRestore(db)
    try:
        series_id = d123_seed(db)
        # The fixture pairs to the synthetic 1936 GCD series, and "Caught up" is GCD's
        # editorial flag, so the synthetic series has to be current for the badge to
        # exist at all. Only that one synthetic row is toggled, restored in `finally`.
        with db.cursor() as cur:
            cur.execute(
                "select is_current from gcd.gcd_series where id = %s",
                (D123_GCD_SERIES,),
            )
            row = cur.fetchone()
            assert row is not None, "the synthetic GCD series was not seeded"
            current_flag = row[0]
        try:
            with db.cursor() as cur:
                cur.execute(
                    "update gcd.gcd_series set is_current = 1 where id = %s",
                    (D123_GCD_SERIES,),
                )
            db.commit()

            before = d123_gallery(db)
            assert before["caught_up"] is True, before
            assert before["issue_count"] == 1
            assert before["read_count"] == 1
            assert before["cv_count_of_issues"] == 3
            assert before["new_issues"] == 3, "the count the marker states"

            transport = D123Transport(d123_page())
            job = fetch_jobs.FetchJob(scope="queue", label="the queued issue lists", total=1)
            reason = fetch_jobs.run_queued_issue_lists(
                job,
                cv_volume_ids=[D123_VOLUME],
                transport=transport,
                api_key=None,
            )

            assert reason is None, reason
            assert len(transport.calls) == 1, transport.calls
            assert job.done == 1, f"the queue counted {job.done} of {job.total}"

            with db.cursor() as cur:
                cur.execute(
                    "select cv_issue_id from cv.issue where cv_volume_id = %s order by 1",
                    (D123_VOLUME,),
                )
                stored = [row[0] for row in cur.fetchall()]
                assert stored == [issue for issue, _, _, _ in D123_ISSUES], stored
                # Every stored issue got the canonical row a card and a read key on (D83).
                cur.execute(
                    "select count(*) from canonical_issue where cv_issue_id = any(%s)"
                    " and canonical_series_id = %s",
                    ([issue for issue, _, _, _ in D123_ISSUES], series_id),
                )
                assert cur.fetchone()[0] == len(D123_ISSUES), "an issue kept no canonical row"
                # And the matcher ran (D117): the verdict is recorded either way.
                cur.execute(
                    "select count(*) from volume_pairing where cv_volume_id = %s",
                    (D123_VOLUME,),
                )
                assert cur.fetchone()[0] == 1, "the drain stored without running the matcher"

            after = d123_gallery(db)
            assert after["issue_count"] == 3
            assert after["read_count"] == 1
            assert after["caught_up"] is False, "a volume that gained issues stayed Caught up"
            assert after["partial"] is True, after
            assert after["new_issues"] == 0, "the marker did not clear"
        finally:
            with db.cursor() as cur:
                cur.execute(
                    "update gcd.gcd_series set is_current = %s where id = %s",
                    (current_flag, D123_GCD_SERIES),
                )
            db.commit()
    finally:
        d123_cleanup(db)
        restoration.restore(db)

    # A recorded transport: the real log did not move.
    assert log_count(db) == log_before
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_volume_id = %s", (D123_VOLUME,)
        )
        assert cur.fetchone()[0] == 0, "the test left issues behind"


# ---------------------------------------------------------------------------
# D144: every fetch reports its pairing outcome.
# ---------------------------------------------------------------------------


def test_every_verdict_has_a_sentence() -> None:
    """D144: the record's words, each with a reason a page can print."""
    words = (
        pairing.DECISION_AUTO,
        pairing.DECISION_PAIRED,
        pairing.DECISION_REVIEW,
        pairing.DECISION_NO_ISSUES,
        "no_candidate",
        "ambiguous",
        "series_taken",
        "manual",
    )
    for word in words:
        assert pairing.describe(word), word
    assert pairing.describe("a word from a later build")


def test_a_pass_keeps_the_verdict_it_used_to_throw_away(monkeypatch) -> None:
    """D144: the deep fetch's verdict reaches `job.pairing`, and the status route."""
    verdict = pairing.Pairing(
        pairing.DECISION_REVIEW,
        False,
        (
            {
                "gcd_series_id": D123_GCD_SERIES,
                "name": "The Brave and the Bold",
                "name_score": 0.87,
                "tier": "extended",
                "year_rule": "year",
            },
        ),
        VOLUME,
    )
    monkeypatch.setattr(pairing, "pair_after_fetch", lambda conn, called: verdict)

    job = fetch_jobs.start("volume", f"volume {VOLUME}", total=0)
    try:
        reason = fetch_jobs.run_volume_details(
            job, cv_volume_id=VOLUME, batch=[], transport=None, api_key=None
        )
    finally:
        fetch_jobs.finish(job, state="done")

    assert reason is None
    outcome = job.pairing
    assert outcome is not None, "the pass threw its verdict away again"
    assert outcome.cv_volume_id == VOLUME
    assert outcome.decision == pairing.DECISION_REVIEW
    assert outcome.paired is False
    assert outcome.reason == pairing.describe(pairing.DECISION_REVIEW)
    assert [candidate.gcd_series_id for candidate in outcome.candidates] == [
        D123_GCD_SERIES
    ]

    # The page polls this route, so the verdict has to survive the snapshot.
    last = fetch_jobs.status().last
    assert last is not None and last.pairing is not None
    assert last.pairing.decision == pairing.DECISION_REVIEW


def test_the_drain_counts_the_volumes_it_paired() -> None:
    """D144: a queue drain covers many volumes, so it answers with counts."""
    paired = PairingOutcome(
        cv_volume_id=1, decision="auto", paired=True, reason="paired"
    )
    unpaired = PairingOutcome(
        cv_volume_id=2, decision="ambiguous", paired=False, reason="two candidates"
    )
    job = fetch_jobs.FetchJob(scope="queue", label="the queue", total=2)

    job.count_verdict(paired)
    job.count_verdict(unpaired)
    job.count_verdict(paired)

    assert job.paired_volumes == 2
    assert job.unpaired_volumes == 1
    assert job.pairing is None, "a drain answered with one volume's verdict"

#: D200: a paired volume of this test's own, and the two issues the pins write. The
#: ids are synthetic and far from any real row, because the pins delete exactly what
#: they name (D42).
D200_VOLUME = 924
D200_ISSUES = (9_200_001, 9_200_002)
D200_NAME = "Synthetic D200 Run"


def d200_cleanup(conn: psycopg.Connection) -> None:
    """Remove exactly what the D200 pins wrote."""
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "delete from canonical_issue where cv_issue_id = any(%s)", (list(D200_ISSUES),)
        )
        cur.execute("delete from cv.issue where cv_volume_id = %s", (D200_VOLUME,))
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s", (D200_VOLUME,)
        )
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = %s", (D200_VOLUME,)
        )
    conn.commit()


def d200_seed(conn: psycopg.Connection, *, issues: int = len(D200_ISSUES)) -> int:
    """A volume that is already paired: a canonical series, a catalogue row, issues."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into canonical_series (cv_volume_id, name) values (%s, %s) "
            "returning id",
            (D200_VOLUME, D200_NAME),
        )
        series_id = int(cur.fetchone()[0])
        cur.execute(
            "insert into cv.catalog_volume (cv_volume_id, name) values (%s, %s)",
            (D200_VOLUME, D200_NAME),
        )
        for index, cv_issue in enumerate(D200_ISSUES[:issues], start=1):
            cur.execute(
                "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number) "
                "values (%s, %s, %s)",
                (cv_issue, D200_VOLUME, str(index)),
            )
    conn.commit()
    return series_id


def test_d200_a_fetched_issue_of_a_paired_volume_joins_its_series(
    db: psycopg.Connection,
) -> None:
    """D200: the row is born with its series, and the library counts it."""
    d200_cleanup(db)
    series_id = d200_seed(db)
    try:
        created = ensure_cv_issue_rows(db, D200_VOLUME)
        assert created == len(D200_ISSUES), created

        with db.cursor() as cur:
            cur.execute(
                "select cv_issue_id, canonical_series_id, gcd_issue_id from canonical_issue "
                "where cv_issue_id = any(%s) order by cv_issue_id",
                (list(D200_ISSUES),),
            )
            rows = cur.fetchall()
        assert len(rows) == len(D200_ISSUES)
        for cv_issue, issue_series, gcd_issue in rows:
            assert issue_series == series_id, (
                f"issue {cv_issue} was born without its series"
            )
            # Still CV-only as far as GCD goes: the fix is the series, not a fake match.
            assert gcd_issue is None

        # The library's own query — not a hand-written count — sees both issues.
        with db.cursor() as cur:
            cur.execute(
                f"with gallery as ({_GALLERY_ROWS}) "
                "select issue_count, read_count from gallery where cv_volume_id = %s",
                (D200_VOLUME,),
            )
            issue_count, read_count = cur.fetchone()
        assert issue_count == len(D200_ISSUES), issue_count
        assert read_count == 0

        # A second call is a no-op, and nothing it wrote lost its series.
        assert ensure_cv_issue_rows(db, D200_VOLUME) == 0
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from canonical_issue "
                "where cv_issue_id = any(%s) and canonical_series_id = %s",
                (list(D200_ISSUES), series_id),
            )
            assert cur.fetchone()[0] == len(D200_ISSUES)
    finally:
        d200_cleanup(db)


def test_d200_the_projection_backfills_a_row_left_without_its_series(
    db: psycopg.Connection,
) -> None:
    """D200: an existing null heals on the next `sync_canonical`."""
    d200_cleanup(db)
    series_id = d200_seed(db)
    try:
        # The old shape: a canonical row for a paired volume's issue, series null.
        with db.cursor() as cur:
            cur.execute(
                "insert into canonical_issue (cv_issue_id) values (%s)", (D200_ISSUES[0],)
            )
        db.commit()
        with db.cursor() as cur:
            cur.execute(
                "select canonical_series_id from canonical_issue where cv_issue_id = %s",
                (D200_ISSUES[0],),
            )
            assert cur.fetchone()[0] is None, "the seed must start null"

        sync_canonical(db)

        with db.cursor() as cur:
            cur.execute(
                "select canonical_series_id from canonical_issue where cv_issue_id = %s",
                (D200_ISSUES[0],),
            )
            assert cur.fetchone()[0] == series_id, "the projection left the row stranded"
    finally:
        d200_cleanup(db)


def test_d201_the_missing_cv_fetch_plans_exactly_the_missing_ids(
    client: httpx.Client, db: psycopg.Connection, d201_target: int
) -> None:
    """D201: the re-check POST plans exactly the listed issues, and the pass fills them."""
    expected = missing_cv_ids(db)
    assert d201_target in expected, "the fixture target is not on the missing list"

    before = client.get("/reads/missing-cv").json()
    assert before["count"] == len(expected)
    assert d201_target in [issue["cv_issue_id"] for issue in before["issues"]]

    plan, job = fetches.post_and_wait(client, "/reads/missing-cv/fetch")
    assert plan["planned_calls"] == len(expected), "the plan is not the missing list"
    assert plan["queued"] is True and plan["reason"] is None
    assert job is not None and job["state"] == "done"
    # Only the recorded pages are fetched in a replay, and the fixture holds exactly
    # one missing-cv issue's page — the other recorded pages belong to the volume's
    # queue, not to any read.
    assert job["fetched"] == 1

    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue_person where cv_issue_id = %s", (d201_target,)
        )
        assert cur.fetchone()[0] > 0, "the re-check stored no credit rows"
    after = client.get("/reads/missing-cv").json()
    remaining = [issue["cv_issue_id"] for issue in after["issues"]]
    assert d201_target not in remaining, "a re-fetched issue did not leave the list"
    assert after["count"] == len(expected) - 1


def test_d201_the_missing_cv_fetch_refuses_a_full_rolling_hour(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D201: the re-check is budgeted like every other pass — a full hour refuses."""
    expected = missing_cv_ids(db)
    assert expected, "the live data no longer has a missing-cv read issue"
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]
        cur.execute(
            "select count(*) from cv.request_log"
            " where requested_at > now() - interval '1 hour'"
        )
        hourly = cur.fetchone()[0]
        cur.execute(
            "insert into cv.request_log (endpoint, status)"
            " select %s, 200 from generate_series(1, %s)",
            (BUDGET_ENDPOINT, max(0, 200 - hourly)),
        )
    db.commit()
    try:
        before = fetches.fetch_status(client)["last"]
        response = client.post("/reads/missing-cv/fetch")
        assert response.status_code == 202, response.text
        plan = response.json()
        assert plan["queued"] is False
        assert plan["planned_calls"] == len(expected)
        assert plan["reason"] is not None
        assert plan["reason"].startswith("rolling hour cannot hold this pass")
        assert fetches.fetch_status(client)["last"] == before, "a refusal started a job"
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from cv.request_log where endpoint = %s", (BUDGET_ENDPOINT,)
            )
            cur.execute("select count(*) from cv.request_log")
            assert cur.fetchone()[0] == log_before, "the budget rows were not removed"
        db.commit()


def d206_cleanup(db: psycopg.Connection) -> None:
    """Remove every row the D206 seed added, including what the pass stored."""
    with db.cursor() as cur:
        cur.execute(
            "delete from edition_issue where canonical_edition_id in"
            " (select id from canonical_edition where gcd_issue_id = %s)",
            (D206_EDITION_GCD_ISSUE,),
        )
        cur.execute(
            "delete from user_edition_issue where user_edition_id in"
            " (select id from user_edition where name = %s)",
            (D206_NAME,),
        )
        cur.execute(
            "delete from canonical_edition where gcd_issue_id = %s",
            (D206_EDITION_GCD_ISSUE,),
        )
        cur.execute("delete from user_edition where name = %s", (D206_NAME,))
        cur.execute(
            "delete from canonical_issue where cv_issue_id in (%s, %s)",
            (D206_FETCHED_CV, D206_UNFETCHED_CV),
        )
        cur.execute(
            "delete from cv.issue where cv_issue_id in (%s, %s)",
            (D206_FETCHED_CV, D206_UNFETCHED_CV),
        )
        cur.execute(
            "delete from cv.issue_person where cv_issue_id = %s", (D206_UNFETCHED_CV,)
        )
        cur.execute(
            "delete from cv.issue_character where cv_issue_id = %s", (D206_UNFETCHED_CV,)
        )
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' and target_id = %s",
            (D206_UNFETCHED_CV,),
        )
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s", (D206_VOLUME,)
        )
        cur.execute("delete from cv.volume where cv_volume_id = %s", (D206_VOLUME,))
        cur.execute("delete from gcd.gcd_issue where id = %s", (D206_EDITION_GCD_ISSUE,))
        cur.execute("delete from gcd.gcd_series where id = %s", (D206_GCD_SERIES,))
        cur.execute("delete from gcd.gcd_publisher where id = %s", (D206_GCD_PUBLISHER,))
    db.commit()


def d206_seed(db: psycopg.Connection) -> int:
    """A book with one fetched and one unfetched issue. Returns the edition id."""
    with db.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_publisher (id, name) values (%s, 'D206 House')",
            (D206_GCD_PUBLISHER,),
        )
        cur.execute(
            "insert into gcd.gcd_series (id, name, publisher_id, year_began)"
            " values (%s, %s, %s, 2026)",
            (D206_GCD_SERIES, D206_NAME, D206_GCD_PUBLISHER),
        )
        cur.execute(
            "insert into gcd.gcd_issue (id, series_id, number, key_date, page_count)"
            " values (%s, %s, '1', '2026-01-00', 32)",
            (D206_EDITION_GCD_ISSUE, D206_GCD_SERIES),
        )
        cur.execute(
            "insert into canonical_edition (gcd_issue_id, name, is_collection)"
            " values (%s, %s, true) returning id",
            (D206_EDITION_GCD_ISSUE, D206_NAME),
        )
        edition_id = int(cur.fetchone()[0])
        cur.execute(
            "insert into cv.volume (cv_volume_id, name, cv_publisher_id, publisher_name,"
            " count_of_issues) values (%s, %s, %s, 'D206 House', 2)",
            (D206_VOLUME, D206_NAME, D206_GCD_PUBLISHER),
        )
        cur.execute(
            "insert into canonical_series (cv_volume_id, name) values (%s, %s)"
            " returning id",
            (D206_VOLUME, D206_NAME),
        )
        series_id = int(cur.fetchone()[0])
        # Fetched: the cv.issue row exists, so fetched_at is set by the column default.
        cur.execute(
            "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number)"
            " values (%s, %s, '1')",
            (D206_FETCHED_CV, D206_VOLUME),
        )
        cur.execute(
            "insert into canonical_issue (cv_issue_id, canonical_series_id)"
            " values (%s, %s) returning id",
            (D206_FETCHED_CV, series_id),
        )
        fetched_row = int(cur.fetchone()[0])
        # Unfetched: a canonical row with a cv_issue_id and no cv.issue row at all.
        cur.execute(
            "insert into canonical_issue (cv_issue_id, canonical_series_id)"
            " values (%s, %s) returning id",
            (D206_UNFETCHED_CV, series_id),
        )
        unfetched_row = int(cur.fetchone()[0])
        for canonical_id in (fetched_row, unfetched_row):
            cur.execute(
                "insert into edition_issue (canonical_edition_id, canonical_issue_id)"
                " values (%s, %s)",
                (edition_id, canonical_id),
            )
    db.commit()
    return edition_id


def test_d206_the_fetch_missing_route_plans_and_stores_exactly_the_unfetched(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D206: POST /editions/{id}/fetch-missing plans the book's needs_fetch ids only."""
    d206_cleanup(db)
    edition_id = d206_seed(db)
    try:
        contents = client.get(f"/editions/{edition_id}/contents").json()
        assert contents["missing_cv"] == 1, "the seeded book's count is not 1"
        flags = {
            issue["cv_issue_id"]: issue["needs_fetch"]
            for group in contents["groups"]
            for issue in group["issues"]
        }
        assert flags == {D206_FETCHED_CV: False, D206_UNFETCHED_CV: True}, flags

        plan, job = fetches.post_and_wait(client, f"/editions/{edition_id}/fetch-missing")
        assert plan["planned_calls"] == 1, "the plan is not exactly the unfetched set"
        assert plan["queued"] is True and plan["reason"] is None
        assert job is not None and job["state"] == "done"
        assert job["fetched"] == 1

        with db.cursor() as cur:
            cur.execute(
                "select fetched_at is not null from cv.issue where cv_issue_id = %s",
                (D206_UNFETCHED_CV,),
            )
            assert cur.fetchone()[0] is True, "the recorded page was not stored"
        after = client.get(f"/editions/{edition_id}/contents").json()
        assert after["missing_cv"] == 0, "the count did not drop after the pass"
        assert all(
            not issue["needs_fetch"]
            for group in after["groups"]
            for issue in group["issues"]
        )
    finally:
        d206_cleanup(db)


def test_d206_the_custom_book_variant_plans_the_same_way(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D206: POST /user-editions/{id}/fetch-missing answers the same shape."""
    d206_cleanup(db)
    edition_id = d206_seed(db)
    try:
        # Move the seeded contents onto a custom book instead: same ids, other id space.
        with db.cursor() as cur:
            cur.execute(
                "insert into user_edition (name, format, owned) values (%s, 'custom', false)"
                " returning id",
                (D206_NAME,),
            )
            custom_id = int(cur.fetchone()[0])
            cur.execute(
                "insert into user_edition_issue (user_edition_id, canonical_issue_id, position)"
                " select %s, canonical_issue_id, row_number() over ()"
                " from edition_issue where canonical_edition_id = %s",
                (custom_id, edition_id),
            )
        db.commit()
        contents = client.get(f"/user-editions/{custom_id}/contents").json()
        assert contents["missing_cv"] == 1
        plan, job = fetches.post_and_wait(
            client, f"/user-editions/{custom_id}/fetch-missing"
        )
        assert plan["planned_calls"] == 1 and plan["queued"] is True
        assert job is not None and job["fetched"] == 1
        after = client.get(f"/user-editions/{custom_id}/contents").json()
        assert after["missing_cv"] == 0
        # The derived route on the same seed still plans its one id.
        plan2 = client.post(f"/editions/{edition_id}/fetch-missing")
        assert plan2.status_code == 202
        assert plan2.json()["planned_calls"] == 0
        assert plan2.json()["queued"] is False
        assert "every issue" in plan2.json()["reason"]
    finally:
        d206_cleanup(db)


def test_d206_the_fetch_missing_route_refuses_a_full_rolling_hour(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D206: the refusal shape is /reads/missing-cv/fetch's own — 202, reason, no job."""
    d206_cleanup(db)
    edition_id = d206_seed(db)
    try:
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from cv.request_log"
                " where requested_at > now() - interval '1 hour'"
            )
            hourly = cur.fetchone()[0]
            cur.execute(
                "insert into cv.request_log (endpoint, status)"
                " select %s, 200 from generate_series(1, %s)",
                (BUDGET_ENDPOINT, max(0, 200 - hourly)),
            )
        db.commit()
        try:
            before = fetches.fetch_status(client)["last"]
            response = client.post(f"/editions/{edition_id}/fetch-missing")
            assert response.status_code == 202, response.text
            plan = response.json()
            assert plan["queued"] is False
            assert plan["planned_calls"] == 1
            assert plan["reason"].startswith("rolling hour cannot hold this pass")
            assert fetches.fetch_status(client)["last"] == before, "a refusal started a job"
        finally:
            with db.cursor() as cur:
                cur.execute(
                    "delete from cv.request_log where endpoint = %s", (BUDGET_ENDPOINT,)
                )
            db.commit()
    finally:
        d206_cleanup(db)

