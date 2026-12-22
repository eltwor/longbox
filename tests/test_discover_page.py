"""D9 done-check: Discover's copy and badges are consistent."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time

import httpx
import psycopg
import pytest

from support import BACKEND, ROOT, free_port, jsdom, read_log, token as _token

SECRET = "d9-discover-secret"

#: conftest's `client` signs in with this, and this file's own fixture
#: builds the server with it.
SERVER_SECRET = SECRET
PAGE_SIZE = 50

# Tables Discover touches. The catalogue reads are one half; the other is the one
# user table its card can write — D33's star, which the UI half toggles and toggles
# back, so the digest is the proof that it did not leave a row behind.
TOUCHED = (
    "cv.catalog_volume",
    "cv.volume",
    "user_issue_read",
    "user_edition_owned",
    "user_series_favourite",
)


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory):
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
    # The gate is on, and the cookie is plain because this server has no TLS.
    env["LONGBOX_SESSION_SECRET"] = SECRET
    env["LONGBOX_COOKIE_SECURE"] = "0"
    # D92: covers come through this server's own cache, so a page test never writes
    # into — or is answered from — the owner's real `data/covers`.
    env["LONGBOX_COVER_CACHE"] = str(tmp_path_factory.mktemp("d92-covers"))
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
        deadline = time.monotonic() + 30
        try:
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"uvicorn exited early:\n{read_log(log)}")
                try:
                    # /health is the one path the gate leaves open.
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


@pytest.fixture(scope="module")
def client(server: str):
    with httpx.Client(base_url=server, timeout=180.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        # The gate is live: this fails before anything else depends on the cookie.
        assert http.get("/discovery/volumes", params={"page_size": 1}).status_code == 200
        yield http


def digest(conn: psycopg.Connection, table: str, order: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by {order}), '')) from {table} t"
        )
        return cur.fetchone()[0]


def snapshot(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    orders = {
        "cv.catalog_volume": "t.cv_volume_id",
        "cv.volume": "t.cv_volume_id",
        "user_issue_read": "t.canonical_issue_id",
        "user_edition_owned": "t.canonical_edition_id",
        "user_series_favourite": "t.canonical_series_id",
    }
    return {table: digest(conn, table, orders[table]) for table in TOUCHED}


def request_log_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


def single_issue_volume(conn: psycopg.Connection) -> tuple[str, int]:
    """An enriched volume with exactly one issue, and a name the filter can find."""
    with conn.cursor() as cur:
        cur.execute(
            "select cv.name from cv.catalog_volume cv "
            "where cv.count_of_issues = 1 and cv.enriched "
            "  and (select count(*) from cv.catalog_volume other "
            "       where lower(other.name) like '%%' || lower(cv.name) || '%%') <= %s "
            "order by length(cv.name) desc, lower(cv.name) limit 1",
            (PAGE_SIZE,),
        )
        row = cur.fetchone()
    assert row is not None, "the catalogue has no enriched one-issue volume"
    return row[0], 1


def test_the_api_states_the_numbers_the_header_prints(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    log_before = request_log_count(db)

    first = client.get("/discovery/volumes", params={"page_size": PAGE_SIZE}).json()
    assert first["page"] == 1
    assert len(first["items"]) == PAGE_SIZE
    # The page and its total agree with the catalogue table, not with a guess.
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.catalog_volume")
        catalog = cur.fetchone()[0]
        cur.execute(
            "select count(*) from cv.catalog_volume cv "
            "join cv.volume v on v.cv_volume_id = cv.cv_volume_id"
        )
        on_shelf = cur.fetchone()[0]
    assert first["total"] == catalog
    assert -(-catalog // PAGE_SIZE)  # 195 pages of 50: the header's second number

    # On shelf is a server filter over the same derived join, so the total is the
    # shelf's and every row it returns says owned.
    shelf = client.get(
        "/discovery/volumes", params={"page_size": PAGE_SIZE, "on_shelf": "true"}
    ).json()
    assert shelf["total"] == on_shelf
    assert shelf["total"] < catalog
    assert all(item["owned"] for item in shelf["items"])

    # The two filters compose: a name inside the shelf.
    name = shelf["items"][0]["name"]
    both = client.get(
        "/discovery/volumes",
        params={"q": name, "on_shelf": "true", "page_size": PAGE_SIZE},
    ).json()
    assert both["total"] >= 1
    assert all(item["owned"] and name.lower() in item["name"].lower() for item in both["items"])

    # The count a card prints is the row's own, pluralised in the browser: the wire
    # still carries the number, and it is the catalogue's.
    single_name, _ = single_issue_volume(db)
    one = client.get(
        "/discovery/volumes", params={"q": single_name, "page_size": PAGE_SIZE}
    ).json()
    assert any(
        item["name"] == single_name and item["count_of_issues"] == 1 for item in one["items"]
    )

    # Reading the catalogue is a database read: not one ComicVine call.
    assert request_log_count(db) == log_before


def test_the_page_in_the_ui(client: httpx.Client, db: psycopg.Connection) -> None:
    before = snapshot(db)
    log_before = request_log_count(db)
    single_name, _ = single_issue_volume(db)
    with db.cursor() as cur:
        cur.execute("select count(*), ceil(count(*) / 50.0) from cv.catalog_volume")
        total, pages = cur.fetchone()
        cur.execute(
            "select count(*) from cv.catalog_volume cv "
            "join cv.volume v on v.cv_volume_id = cv.cv_volume_id"
        )
        owned_total = cur.fetchone()[0]

    try:
        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_TOTAL": str(total),
                "LONGBOX_TEST_PAGES": str(int(pages)),
                "LONGBOX_TEST_OWNED_TOTAL": str(owned_total),
                "LONGBOX_TEST_SINGLE_NAME": single_name,
            }
        )
        result = jsdom("src/discover_page.test.tsx", env=env, timeout=600)
        requests: list[str] = []
        for line in result.stdout.splitlines():
            if "REQUESTS" in line:
                print(line.strip())
                requests = json.loads(line.split("REQUESTS", 1)[1].strip())
        assert result.returncode == 0, result.stdout + result.stderr

        # The chips were real requests, and the shelf one reached the server.
        catalogue = [url for url in requests if "/discovery/volumes" in url]
        assert any("on_shelf=true" in url for url in catalogue)
        assert any("on_shelf=false" in url for url in catalogue)
        assert all("page_size=50" in url for url in catalogue)
    finally:
        pass

    after = snapshot(db)
    for table in TOUCHED:
        assert after[table] == before[table], f"{table} moved during the run"
    assert request_log_count(db) == log_before

# --- D91: the catalogue reload -------------------------------------------------

#: The synthetic band the reload fixture uses. ComicVine ids run to about 1.4M, so
#: nothing real lives up here and the rows are removed afterwards.
RELOAD_BAND = 991_000_001
RELOAD_NAME = "zz-d91"
#: The three ids the fixture's publisher page names, in its order.
RELOAD_KNOWN = RELOAD_BAND
RELOAD_NEW = (RELOAD_BAND + 1, RELOAD_BAND + 2)
#: The ordered recorded pages the reload server answers with: the publisher page, the
#: fifty-id volume page, and the publisher page again for the second click.
RELOAD_FIXTURE = ROOT / "fixtures" / "comicvine" / "catalogue-reload.json"


@pytest.fixture(scope="module")
def reload_server(tmp_path_factory: pytest.TempPathFactory):
    """A second uvicorn, with the catalogue's recorded pages wired in."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
    env["LONGBOX_SESSION_SECRET"] = SECRET
    env["LONGBOX_COOKIE_SECURE"] = "0"
    env["LONGBOX_CV_RECORDED"] = str(RELOAD_FIXTURE)
    # D92: covers come through this server's own cache, so a page test never writes
    # into — or is answered from — the owner's real `data/covers`.
    env["LONGBOX_COVER_CACHE"] = str(tmp_path_factory.mktemp("d92-covers"))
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
        deadline = time.monotonic() + 30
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


@pytest.fixture(scope="module")
def reload_client(reload_server: str):
    with httpx.Client(base_url=reload_server, timeout=180.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        yield http


def band_rows(conn: psycopg.Connection) -> dict[int, tuple]:
    """The synthetic catalogue rows: id -> (name, enriched, cover_url, start_year)."""
    with conn.cursor() as cur:
        cur.execute(
            "select cv_volume_id, name, enriched, cover_url, start_year"
            " from cv.catalog_volume where cv_volume_id between %s and %s"
            " order by cv_volume_id",
            (RELOAD_BAND, RELOAD_BAND + 2),
        )
        return {row[0]: row[1:] for row in cur.fetchall()}


def clear_band(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id between %s and %s",
            (RELOAD_BAND, RELOAD_BAND + 2),
        )
    conn.commit()


def test_the_reload_button_pulls_the_new_volumes(
    reload_client: httpx.Client, db: psycopg.Connection
) -> None:
    """D91: one icon, the publisher page, the volumes it added, and the count."""
    # The band goes first, so the counts below are of a catalogue this test owns.
    clear_band(db)
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]
        cur.execute("select count(*) from cv.catalog_volume")
        catalogue_before = cur.fetchone()[0]
    with db.cursor() as cur:
        cur.execute(
            "insert into cv.catalog_volume (cv_volume_id, name, fetched_at)"
            " values (%s, 'zz-d91-known', now())",
            (RELOAD_KNOWN,),
        )
    db.commit()
    assert band_rows(db) == {RELOAD_KNOWN: ("zz-d91-known", False, None, None)}

    try:
        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": str(reload_client.base_url).rstrip("/"),
                "LONGBOX_TEST_TOKEN": _token(reload_client),
                "LONGBOX_TEST_RELOAD_NAME": RELOAD_NAME,
            }
        )
        # Only the reload case: the D9 half needs its own server's env, and `-t` keeps
        # this run to the one claim.
        result = jsdom(
            "src/discover_page.test.tsx",
            "-t",
            "catalogue reload",
            env=env,
            timeout=600,
        )
        requests: list[str] = []
        for line in result.stdout.splitlines():
            if "REQUESTS" in line:
                print(line.strip())
                requests = json.loads(line.split("REQUESTS", 1)[1].strip())
        assert result.returncode == 0, result.stdout + result.stderr
        assert any("POST" in call and "/discovery/reload" in call for call in requests)
        assert any("/fetches/status" in call for call in requests), (
            "the page never polled the job it started"
        )

        # After the run: the two new volumes are in the catalogue and enriched, the one
        # that was already there is not touched, and the JSON the page drew was theirs.
        rows = band_rows(db)
        assert set(rows) == {RELOAD_KNOWN, *RELOAD_NEW}
        assert rows[RELOAD_KNOWN] == ("zz-d91-known", False, None, None)
        for volume_id, year in zip(RELOAD_NEW, (1997, 1998), strict=True):
            name, enriched, cover, start_year = rows[volume_id]
            assert enriched is True, f"{name} was inserted but not enriched"
            assert cover and f"/{name}." in cover
            assert start_year == year

        # The page's own read of the catalogue agrees with the table.
        listed = reload_client.get(
            "/discovery/volumes", params={"q": RELOAD_NAME, "page_size": 50}
        ).json()
        assert listed["total"] == 3
        by_id = {item["cv_volume_id"]: item for item in listed["items"]}
        for volume_id in RELOAD_NEW:
            item = by_id[volume_id]
            assert item["enriched"] is True
            assert item["cover_url"] and item["cover_url"].endswith(".jpg")

        # Recorded calls only: the rolling hour is untouched by the whole run.
        with db.cursor() as cur:
            cur.execute("select count(*) from cv.request_log")
            assert cur.fetchone()[0] == log_before
    finally:
        clear_band(db)

    with db.cursor() as cur:
        cur.execute("select count(*) from cv.catalog_volume")
        assert cur.fetchone()[0] == catalogue_before
