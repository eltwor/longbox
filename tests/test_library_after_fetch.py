"""D166 done-check: a refreshed volume's Library numbers move with it."""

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

from support import BACKEND, ROOT, free_port, jsdom, read_log, token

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


SECRET = "d166-library-secret"

#: conftest's `client` signs in with this, and this file's own fixture
#: builds the server with it.
SERVER_SECRET = SECRET
#: The issue the seeded gap stands for: stored, in the run, never read.
NEW_ISSUE = 900911
#: A current (ongoing) volume the owner has read to the end: `caught_up` today.
SERIES = 95
VOLUME = 174602


def recorded_page(conn: psycopg.Connection) -> dict:
    """The volume's issue list as ComicVine would answer it: what we hold, plus two."""
    with conn.cursor() as cur:
        cur.execute(
            "select cv_issue_id, issue_number from cv.issue "
            "where cv_volume_id = %s order by cv_issue_id",
            (VOLUME,),
        )
        held = cur.fetchall()
    results = [
        {
            "id": int(issue_id),
            "issue_number": str(number),
            "name": None,
            "store_date": None,
            "cover_date": None,
            "image": None,
            "description": None,
        }
        for issue_id, number in held
    ]
    return {
        "status_code": 1,
        "error": "OK",
        "number_of_total_results": len(results),
        "results": results,
    }


@pytest.fixture(scope="module")
def server(db: psycopg.Connection) -> Iterator[str]:
    page = recorded_page(db)
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
    # M27: the pass is a write, so the gate is live and the spec carries the token.
    env["LONGBOX_SESSION_SECRET"] = SECRET
    env["LONGBOX_COOKIE_SECURE"] = "0"
    # A recorded pass: the refresh answers offline and its calls stay in memory, so
    # `cv.request_log` cannot move. Blanked, not popped — the app loads `.env` at import
    # and dotenv leaves an already-set variable alone.
    env["COMICVINE_API_KEY"] = ""
    with tempfile.TemporaryDirectory() as folder:
        fixture = Path(folder) / "volume-issues.json"
        fixture.write_text(json.dumps({"pages": [page]}), encoding="utf-8")
        env["LONGBOX_CV_RECORDED"] = str(fixture)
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


def gallery(client: httpx.Client) -> dict:
    response = client.get("/library/gallery")
    assert response.status_code == 200, response.text
    rows = response.json()["volumes"]
    for row in rows:
        if row["canonical_series_id"] == SERIES:
            return row
    raise AssertionError("the volume is not in the gallery")


def gallery_row_count(conn: psycopg.Connection) -> int:
    """What `GALLERY_SQL` counts for the series before the pass: its own issue rows."""
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from canonical_issue where canonical_series_id = %s",
            (SERIES,),
        )
        return int(cur.fetchone()[0])


def log_size(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return int(cur.fetchone()[0])


@pytest.fixture(scope="module", autouse=True)
def cv_cache_restored(db: psycopg.Connection) -> Iterator[None]:
    """T44: the recorded refresh rewrites this volume's cv.issue and
    cv.issue_status rows in place on the app's own connection (`fetched_at` and
    `checked_at` become `now()` on conflict), which the test's row deletes cannot
    undo. Snapshot all three cv cache tables before the module's tests run and
    diff-restore them here, asserting byte-exact equality with the pre-image.
    """
    cv_cache = CvCacheRestore(db)
    yield
    cv_cache.restore(db)


def test_d166_a_grown_run_flips_the_library_card(server: str, db: psycopg.Connection):
    def run_phase(phase: int, extra: dict[str, str]) -> None:
        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": server,
                "LONGBOX_TEST_TOKEN": token(client),
                "LONGBOX_TEST_VOLUME": str(VOLUME),
                "LONGBOX_TEST_SERIES": str(SERIES),
                "LONGBOX_TEST_NAME": "Dark Knights of Steel II",
                "LONGBOX_TEST_PHASE": str(phase),
            }
        )
        env.update(extra)
        result = jsdom("src/library_after_fetch.test.tsx", env=env, timeout=900)
        assert result.returncode == 0, result.stdout + result.stderr

    with httpx.Client(base_url=server, timeout=120.0) as client:
        response = client.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert token(client), "the session response set no token"
        client.headers["X-Longbox-Token"] = token(client)

        # --- before: an ongoing volume read to its end ------------------------
        rows = client.get("/library/gallery").json()["volumes"]
        row = next(entry for entry in rows if entry["canonical_series_id"] == SERIES)
        run = row["issue_count"]
        assert row["read_count"] == run, row
        assert row["caught_up"] is True, row
        assert row["in_reading"] is False, row
        caught_up = sum(1 for entry in rows if entry["caught_up"])
        reading = sum(1 for entry in rows if entry["in_reading"])
        request_log = log_size(db)

        # --- (a) the pass settles and the Library's body goes with it ----------
        run_phase(1, {"LONGBOX_TEST_ISSUES_BEFORE": str(run), "LONGBOX_TEST_CAUGHT_UP": str(caught_up), "LONGBOX_TEST_READING": str(reading)})
        assert log_size(db) == request_log, "the recorded pass spent ComicVine budget"

        # --- the gap, seeded between the two runs ------------------------------
        # A fetch on this copy cannot grow a run any more: every current series'
        # projection already holds every issue it has. So the state a catching-up pass
        # leaves — the run one longer than the marks on it — is seeded here, as a fact
        # about the shelf, and the second half pins what a fresh body then says.
        # The run one longer than the marks on it: an issue stored, paired to the series
        # and never read. That is the state a pass that catches a behind-the-shelf volume
        # up leaves, and the copy cannot be grown into it by a fetch any more — every
        # current series' projection already holds every issue it has. Two rows, both
        # undone below.
        with db.cursor() as cur:
            cur.execute(
                "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number) "
                "values (%s, %s, '6')",
                (NEW_ISSUE, VOLUME),
            )
            cur.execute(
                "insert into canonical_issue (cv_issue_id, canonical_series_id) "
                "values (%s, %s) returning id",
                (NEW_ISSUE, SERIES),
            )
            gap = int(cur.fetchone()[0])
        db.commit()
        try:
            grown = next(
                entry
                for entry in client.get("/library/gallery").json()["volumes"]
                if entry["canonical_series_id"] == SERIES
            )
            assert grown["issue_count"] == run + 1, grown
            assert grown["caught_up"] is False, grown
            assert grown["in_reading"] is True, grown

            run_phase(
                2,
                {
                    "LONGBOX_TEST_ISSUES_BEFORE": str(run),
                    "LONGBOX_TEST_ISSUES_AFTER": str(run + 1),
                    "LONGBOX_TEST_CAUGHT_UP": str(caught_up),
                    "LONGBOX_TEST_READING": str(reading),
                },
            )
        finally:
            with db.cursor() as cur:
                cur.execute("delete from canonical_issue where id = %s", (gap,))
                cur.execute("delete from cv.issue where cv_issue_id = %s", (NEW_ISSUE,))
            db.commit()

        # The volume's own route says the same thing the card does.
        page = client.get(f"/volumes/{VOLUME}")
        assert page.status_code == 200, page.text
        assert page.json()["issues"]
