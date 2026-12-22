"""D11 done-check: is_current is stated on every owned volume, and the refresh is planned."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import psycopg
import pytest
from user_state import Touched, restoring, rows_for

from support import BACKEND, ROOT, free_port, jsdom, read_log, token as _token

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


SECRET = "d11-ongoing-secret"

#: conftest's `client` signs in with this, and this file's own fixture
#: builds the server with it.
SERVER_SECRET = SECRET

#: A volume GCD still calls current, and one with no series link at all.
CURRENT_VOLUME = 91098  # Detective Comics
CURRENT_NAME = "Detective Comics"
UNLINKED_VOLUME = 166392  # Catwoman, no GCD series
UNLINKED_NAME = "Catwoman"

#: The marker the budget-refusal test writes into `cv.request_log`, then deletes.
LOG_MARKER = "d11-refusal-probe"

USER_TABLES = (
    "user_issue_read",
    "user_series_reading",
    "user_series_favourite",
    "user_series_hidden",
    "user_series_tag",
    "user_creator_favourite",
    "user_edition_owned",
    "user_reading_list",
    "user_reading_list_issue",
)


def _rows(db: psycopg.Connection, table: str) -> list[tuple]:
    with db.cursor() as cur:
        cur.execute(f"select * from {table}")
        return sorted(cur.fetchall(), key=repr)


def _request_log_mark(db: psycopg.Connection) -> int:
    """A mark on the log, not a count of it: the owner's own pulls move a count."""
    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        return cur.fetchone()[0]


def _current_volume_ids(db: psycopg.Connection) -> list[str]:
    """The cv volume ids the `only=current` plan would fetch, as strings."""
    with db.cursor() as cur:
        cur.execute(
            "select distinct cs.cv_volume_id from canonical_series cs"
            " join gcd.gcd_series gs on gs.id = cs.gcd_series_id"
            " where coalesce(gs.is_current, 0) = 1 and cs.cv_volume_id is not null"
        )
        return [str(row[0]) for row in cur.fetchall()]


def _owned_volume_count(db: psycopg.Connection) -> int:
    """The shelf's owned volumes, as `load_owned` counts them: live crosswalk rows."""
    with db.cursor() as cur:
        cur.execute(
            "select count(distinct cv_volume_id) from volume_crosswalk"
            " where orphaned_at is null"
        )
        return cur.fetchone()[0]


def _spent(db: psycopg.Connection, mark: int, watched: list[str]) -> list[str]:
    """New log rows that would mean the refresh fetched what it planned."""
    with db.cursor() as cur:
        cur.execute("select endpoint from cv.request_log where id > %s", (mark,))
        added = [row[0] for row in cur.fetchall()]
    scoped = [row for row in added if "issue/" in row or "volume/" in row]
    return [row for row in scoped if any(value in row for value in watched)]


@pytest.fixture(scope="module")
def planned(db: psycopg.Connection) -> dict:
    """The recorded page the refresh will be served, built from the shelf itself."""
    with db.cursor() as cur:
        # D115 re-pin: the page must state the counts we *hold*, which is `cv.issue`,
        # not `cv.volume.count_of_issues`. The catalogue's own count moves whenever the
        # owner enriches a volume, so three current volumes already differed at HEAD and
        # the plan's "issue lists changed" count drifted from one to four. Read from the
        # stored rows, the premise holds and the diff is exactly the one bump below.
        cur.execute(
            "select distinct on (v.cv_volume_id)"
            "       v.cv_volume_id, v.name, v.cv_publisher_id, v.publisher_name,"
            "       (select count(*) from cv.issue i"
            "         where i.cv_volume_id = v.cv_volume_id),"
            "       (select max(i.cv_issue_id) from cv.issue i"
            "         where i.cv_volume_id = v.cv_volume_id),"
            "       v.date_last_updated"
            " from cv.volume v"
            " join volume_crosswalk vc on vc.cv_volume_id = v.cv_volume_id"
            " join gcd.gcd_series gs on gs.id = vc.gcd_series_id"
            " where vc.orphaned_at is null and coalesce(gs.is_current, 0) = 1"
            " order by v.cv_volume_id"
        )
        rows = cur.fetchall()
    assert rows, "the shelf has no current volume to plan for"
    results = []
    for index, row in enumerate(rows):
        count = row[4]
        results.append(
            {
                "id": row[0],
                "name": row[1],
                "publisher": {"id": row[2] or 0, "name": row[3] or ""},
                # The first volume gains an issue ComicVine knows about and we do not.
                "count_of_issues": (count or 0) + (1 if index == 0 else 0),
                "last_issue": {"id": row[5]} if row[5] else None,
                "date_last_updated": (
                    row[6].strftime("%Y-%m-%d %H:%M:%S") if row[6] else None
                ),
            }
        )
    return {
        "ids": [row[0] for row in rows],
        "changed": rows[0][0],
        "page": {
            "status_code": 1,
            "error": "OK",
            "limit": 100,
            "offset": 0,
            "number_of_page_results": len(results),
            "number_of_total_results": len(results),
            "results": results,
        },
    }


@pytest.fixture(scope="module")
def server(planned: dict) -> Iterator[str]:
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL is not set")
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
    # The gate is on, and the cookie is plain because this server has no TLS.
    env["LONGBOX_SESSION_SECRET"] = SECRET
    env["LONGBOX_COOKIE_SECURE"] = "0"
    # A recorded transport: no request leaves this machine, and no budget is spent.
    env.pop("COMICVINE_API_KEY", None)
    with tempfile.TemporaryDirectory() as folder:
        recorded = Path(folder) / "refresh.json"
        recorded.write_text(json.dumps({"pages": [planned["page"]]}), encoding="utf-8")
        env["LONGBOX_CV_RECORDED"] = str(recorded)
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as log:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "longbox.api.app:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--log-level",
                    "warning",
                ],
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
            )
            deadline = time.monotonic() + 60
            try:
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError(f"uvicorn exited early:\n{read_log(log)}")
                    try:
                        if httpx.get(f"{base}/health", timeout=1.0).status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.1)
                else:
                    raise RuntimeError(f"uvicorn did not start:\n{read_log(log)}")
                yield base
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)


@pytest.fixture(scope="module", autouse=True)
def restore_written_state(db: psycopg.Connection) -> Iterator[Touched]:
    """Put back the rows these tests wrote, and only those (D42).

    T44: also snapshot the cv cache tables the refresh paths rewrite in place,
    and diff-restore them at teardown with an exact-equality assert.
    """
    cv_cache = CvCacheRestore(db)
    with db.cursor() as cur:
        cur.execute("delete from cv.request_log where endpoint = %s", (LOG_MARKER,))
    db.commit()
    with restoring(db, USER_TABLES) as touched:
        yield touched
    with db.cursor() as cur:
        cur.execute("delete from cv.request_log where endpoint = %s", (LOG_MARKER,))
    db.commit()
    cv_cache.restore(db)


def test_the_flag_is_three_valued(client: httpx.Client, db: psycopg.Connection) -> None:
    """Current, finished and unknown, counted from the tables without the module's help."""
    with db.cursor() as cur:
        cur.execute(
            "select cs.id, coalesce(gs.is_current, 0) = 1, cs.gcd_series_id is null"
            " from canonical_series cs"
            " left join gcd.gcd_series gs on gs.id = cs.gcd_series_id"
        )
        rows = cur.fetchall()
    current = {row[0] for row in rows if not row[2] and row[1]}
    finished = {row[0] for row in rows if not row[2] and not row[1]}
    unknown = {row[0] for row in rows if row[2]}
    # Three sets, no overlap, every series once: that is the three-valued flag.
    assert current and finished and unknown, "a value has no series left to prove it"
    assert not (current & finished) and not (current & unknown) and not (finished & unknown)
    assert len(current) + len(finished) + len(unknown) == len(rows)

    volumes = client.get("/library/gallery").json()["volumes"]
    assert len(volumes) == len(rows), "a series on the shelf has no card"
    assert {item["canonical_series_id"] for item in volumes if item["ongoing"] is True} == current
    assert {item["canonical_series_id"] for item in volumes if item["ongoing"] is False} == finished
    assert {item["canonical_series_id"] for item in volumes if item["ongoing"] is None} == unknown


def test_the_header_and_the_detail_state_the_same_flag(client: httpx.Client) -> None:
    page = client.get(f"/volumes/{CURRENT_VOLUME}/page")
    assert page.status_code == 200
    header = page.json()["header"]
    assert header["name"] == CURRENT_NAME
    assert header["ongoing"] is True

    unlinked = client.get(f"/volumes/{UNLINKED_VOLUME}/page").json()["header"]
    assert unlinked["name"] == UNLINKED_NAME
    assert unlinked["ongoing"] is None, "no series link is unknown, never ongoing"

    detail = client.get(f"/volumes/{CURRENT_VOLUME}").json()
    assert detail["ongoing"] is True
    assert client.get(f"/volumes/{UNLINKED_VOLUME}").json()["ongoing"] is None


def test_discover_counts_the_ongoing_chip(client: httpx.Client) -> None:
    page = client.get("/discovery/volumes", params={"page_size": 50}).json()
    assert page["ongoing_total"] == 12
    # Nothing off the shelf can be current: a catalogue row has no series link.
    assert all(item["ongoing"] is None for item in page["items"] if not item["owned"])

    filtered = client.get(
        "/discovery/volumes", params={"on_shelf": "true", "ongoing": "true"}
    ).json()
    assert filtered["total"] == 12
    assert len(filtered["items"]) == 12
    assert all(item["owned"] and item["ongoing"] is True for item in filtered["items"])
    assert [item["cv_volume_id"] for item in filtered["items"]].count(CURRENT_VOLUME) == 1


def test_the_refresh_plans_only_the_current_volumes(
    client: httpx.Client, db: psycopg.Connection, planned: dict
) -> None:
    log_mark = _request_log_mark(db)
    watched = _current_volume_ids(db)
    response = client.post("/volumes/refresh", params={"only": "current"})
    assert response.status_code == 202, response.text
    plan = response.json()
    assert plan["scope"] == "current"
    assert plan["queued"] is True
    # D115 re-pin: the numbers are the tables', not yesterday's. One id-batch call
    # covers fifty volumes, and the plan covers every current owned volume.
    assert plan["volumes"] == len(_current_volume_ids(db))
    assert plan["planned_calls"] == -(-plan["volumes"] // 50)
    assert plan["queued_volumes"] == 1, "the fixture bumped exactly one volume's count"
    assert plan["reason"] is None
    # A recorded run spends no budget at all: no new log row names a current volume.
    assert _spent(db, log_mark, watched) == []

    # `only=all` is the whole shelf, in one batch per fifty volumes.
    shelf = _owned_volume_count(db)
    every = client.post("/volumes/refresh", params={"only": "all"}).json()
    assert every["scope"] == "all"
    assert every["volumes"] == shelf
    assert every["planned_calls"] == -(-shelf // 50)
    assert _spent(db, log_mark, watched) == []


def test_the_refresh_refuses_without_a_token(server: str) -> None:
    with httpx.Client(base_url=server, timeout=60.0) as anonymous:
        refused = anonymous.post("/volumes/refresh", params={"only": "current"})
    assert refused.status_code == 401
    assert refused.json() == {"detail": "session token required"}


def test_the_refresh_refuses_when_the_hour_is_full(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """A full rolling hour is a 202 with a reason: nothing broke, it cannot run yet."""
    log_mark = _request_log_mark(db)
    watched = _current_volume_ids(db)
    # The rows the plan would have written, keyed: the refusal must leave these.
    volumes_before = rows_for(db, "cv.volume", [(int(value),) for value in watched])
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.request_log"
            " where requested_at > now() - interval '1 hour'"
        )
        hourly = cur.fetchone()[0]
        cur.execute(
            "insert into cv.request_log (endpoint, status)"
            " select %s, 200 from generate_series(1, %s)",
            (LOG_MARKER, max(0, 200 - hourly)),
        )
    # The API reads with its own connection: the rows must be committed to fill
    # the hour, not merely written.
    db.commit()
    try:
        response = client.post("/volumes/refresh", params={"only": "current"})
        assert response.status_code == 202, response.text
        plan = response.json()
        assert plan["queued"] is False
        assert plan["volumes"] == 12
        assert plan["reason"] is not None and plan["reason"].startswith(
            "rolling hour is full"
        )
        # A refusal writes nothing: the rows it would have fetched are untouched,
        # compared key for key rather than as a whole table, so the owner's own
        # import of a different volume cannot fail this (D42).
        assert rows_for(db, "cv.volume", list(volumes_before)) == volumes_before, (
            "the refusal wrote a volume row it planned to fetch"
        )
    finally:
        with db.cursor() as cur:
            cur.execute("delete from cv.request_log where endpoint = %s", (LOG_MARKER,))
        db.commit()
    assert _spent(db, log_mark, watched) == []


def test_the_page_shows_the_badge_and_plans_the_refresh(
    client: httpx.Client, planned: dict
) -> None:
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_CURRENT_VOLUME": str(CURRENT_VOLUME),
            "LONGBOX_TEST_CURRENT_NAME": CURRENT_NAME,
            "LONGBOX_TEST_UNLINKED_VOLUME": str(UNLINKED_VOLUME),
            "LONGBOX_TEST_UNLINKED_NAME": UNLINKED_NAME,
            "LONGBOX_TEST_ONGOING": "12",
            "LONGBOX_TEST_UNKNOWN": "4",
        }
    )
    result = jsdom("src/ongoing.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr
