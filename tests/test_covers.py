"""D18 done-check: every volume surface shows a cover, and the owner can overrule it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from longbox.api import cover_proxy

from support import BACKEND, ROOT, free_port, jsdom, read_log, token as _token

SECRET = "d18-cover-secret"

#: conftest's `client` signs in with this, and this file's own fixture
#: builds the server with it.
SERVER_SECRET = SECRET

#: The volume the owner asked about: no catalogue cover, fifteen issue covers.
VOLUME = 166619
SERIES = 85
LABEL = "Batman"
UNKNOWN_SERIES = 999_999_999
UNKNOWN_VOLUME = 999_999_999

CUSTOM = "https://example.invalid/d18-cover.jpg"

#: D85: a character whose shelf holds this very series, so the character page's group
#: can be held to the same picture every other surface shows.
CHARACTER = 33054378

#: What the recorded catalogue says about this volume — the payload the single
#: `volume/4050-<id>/` call answers with.
ENRICHED_COVER = "https://comicvine.gamespot.com/a/uploads/scale_large/d18-enriched.jpg"
RECORDED_DETAIL = {
    "status_code": 1,
    "error": "OK",
    "results": {
        "id": VOLUME,
        "name": LABEL,
        "count_of_issues": 15,
        "start_year": 2016,
        "date_last_updated": "2026-11-20 10:00:00",
        "image": {"medium_url": ENRICHED_COVER},
        "deck": "The run the owner asked about.",
        "publisher": {"id": 10, "name": "DC Comics"},
    },
}

#: The Discover grid's page size (`PAGE_SIZE` in DiscoverView.tsx), so the page this
#: module computes is the page the component opens.
DISCOVER_PAGE_SIZE = 50


@pytest.fixture(scope="module")
def cover_cache(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The disk cache this module's server writes to, so `data/covers` is not used."""
    return tmp_path_factory.mktemp("d92-covers")


@pytest.fixture(scope="module")
def server(cover_cache: Path) -> Iterator[str]:
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL is not set")
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
    env["LONGBOX_SESSION_SECRET"] = SECRET
    env["LONGBOX_COOKIE_SECURE"] = "0"
    # No live key, and a recorded page: the enrich action cannot reach ComicVine.
    env.pop("COMICVINE_API_KEY", None)
    with tempfile.TemporaryDirectory() as folder:
        recorded = Path(folder) / "volume.json"
        recorded.write_text(json.dumps({"pages": [RECORDED_DETAIL]}), encoding="utf-8")
        env["LONGBOX_CV_RECORDED"] = str(recorded)
        # D92: the cover cache lives here, not in `data/covers`.
        env["LONGBOX_COVER_CACHE"] = str(cover_cache)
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


def first_issue_cover(conn: psycopg.Connection, volume: int) -> str | None:
    """The fallback, defined here the way the queries define it."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select i.cover_url
            from cv.issue i
            where i.cv_volume_id = %s and i.cover_url is not null
            order by
                case when i.issue_number ~ '^[0-9]' then 0 else 1 end,
                coalesce(
                    nullif(substring(i.issue_number from '^[0-9]+'), '')::numeric,
                    999999999999
                ),
                lower(i.issue_number),
                i.cv_issue_id
            limit 1
            """,
            (volume,),
        )
        row = cur.fetchone()
    return row[0] if row is not None else None


def catalog_row(conn: psycopg.Connection, volume: int) -> dict[str, Any]:
    """The one catalogue row an enrich rewrites, by column name."""
    with conn.cursor() as cur:
        cur.execute("select * from cv.catalog_volume where cv_volume_id = %s", (volume,))
        row = cur.fetchone()
        if row is None:
            return {}
        names = [column.name for column in cur.description]
    return dict(zip(names, row, strict=True))


def request_log_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


def gallery_card(client: httpx.Client, series_id: int) -> dict:
    payload = client.get("/library/gallery").json()
    return next(
        volume for volume in payload["volumes"] if volume["canonical_series_id"] == series_id
    )


def character_group(
    client: httpx.Client, conn: psycopg.Connection, series_id: int
) -> dict:
    """D85: the character page's row for this series, as its shelf scope returns it."""
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_series_id from canonical_series where id = %s", (series_id,)
        )
        row = cur.fetchone()
    assert row is not None and row[0] is not None, f"series {series_id} is not linked"
    payload = client.get(
        f"/characters/{CHARACTER}/volumes", params={"scope": "shelf"}
    ).json()
    group = next(
        (item for item in payload["groups"] if item["series_id"] == row[0]), None
    )
    assert group is not None, f"the character's shelf does not hold series {series_id}"
    return group


def discovery_row(client: httpx.Client, volume: int) -> tuple[int, dict]:
    """The catalogue row for this volume, and the grid page it sits on."""
    page = 1
    while page <= 20:
        response = client.get(
            "/discovery/volumes",
            params={"q": LABEL, "page": page, "page_size": DISCOVER_PAGE_SIZE},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        for row in payload["items"]:
            if row["cv_volume_id"] == volume:
                return page, row
        if not payload["items"] or page * DISCOVER_PAGE_SIZE >= payload["total"]:
            break
        page += 1
    raise AssertionError(f"{volume} is not in a {LABEL} search of the catalogue")


@pytest.fixture(scope="module", autouse=True)
def restored(db: psycopg.Connection) -> Iterator[None]:
    """The row this milestone writes, and the catalogue row it can touch."""
    with db.cursor() as cur:
        cur.execute(
            "select cover_url from user_series_cover where canonical_series_id = %s",
            (SERIES,),
        )
        row = cur.fetchone()
    covers = [(SERIES, row[0])] if row is not None else []
    catalog = catalog_row(db, VOLUME)
    with db.cursor() as cur:
        cur.execute(
            "delete from user_series_cover where canonical_series_id = %s", (SERIES,)
        )
        # The premise these tests assert — a volume whose only picture is its first
        # issue's cover — stopped being true on this database when 166619 was
        # enriched live on 2026-11-24. The row is snapshotted above, so staging it
        # here makes the premise true by construction rather than by luck, and the
        # teardown puts back exactly what was there.
        cur.execute(
            "update cv.catalog_volume set cover_url = null, enriched = false "
            "where cv_volume_id = %s",
            (VOLUME,),
        )
    db.commit()
    yield
    with db.cursor() as cur:
        cur.execute(
            "delete from user_series_cover where canonical_series_id = %s", (SERIES,)
        )
        for series_id, cover_url in covers:
            cur.execute(
                "insert into user_series_cover (canonical_series_id, cover_url) "
                "values (%s, %s)",
                (series_id, cover_url),
            )
        if catalog:
            columns = sorted(catalog)
            assignments = ", ".join(f"{column} = %s" for column in columns)
            cur.execute(
                f"update cv.catalog_volume set {assignments} where cv_volume_id = %s",
                (*(catalog[column] for column in columns), VOLUME),
            )
    db.commit()


def test_the_premise_is_the_volume_with_no_catalogue_cover(db: psycopg.Connection) -> None:
    """The case only exists while this volume has no catalogue cover of its own."""
    row = catalog_row(db, VOLUME)
    assert row, f"the catalogue does not hold {VOLUME}"
    assert row["cover_url"] is None, (
        f"{VOLUME} now has a catalogue cover; pick another volume for this test"
    )
    assert row["enriched"] is False
    assert first_issue_cover(db, VOLUME) is not None, "the fallback has no picture"


def test_every_surface_falls_back_to_the_first_issues_cover(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    expected = first_issue_cover(db, VOLUME)
    assert expected
    log_before = request_log_count(db)

    assert gallery_card(client, SERIES)["cover_url"] == expected
    _page, row = discovery_row(client, VOLUME)
    assert row["cover_url"] == expected, "the Discover card falls back too"
    # The editor writes by series, so a catalogue row says whether it can be edited.
    assert row["series_id"] == SERIES
    assert client.get(f"/volumes/{VOLUME}").json()["cover_url"] == expected
    assert client.get(f"/volumes/{VOLUME}/page").json()["header"]["cover_url"] == expected
    # D85: and the character page's group for this series, which reads the same chain.
    assert character_group(client, db, SERIES)["cover_url"] == expected
    assert request_log_count(db) == log_before


def test_a_pasted_cover_wins_on_every_surface(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    state = client.put(f"/series/{SERIES}/cover", json={"cover_url": CUSTOM})
    assert state.status_code == 200, state.text
    assert state.json() == {
        "canonical_series_id": SERIES,
        "cover_url": CUSTOM,
        "source": "custom",
    }

    assert gallery_card(client, SERIES)["cover_url"] == CUSTOM
    assert discovery_row(client, VOLUME)[1]["cover_url"] == CUSTOM
    assert client.get(f"/volumes/{VOLUME}").json()["cover_url"] == CUSTOM
    assert client.get(f"/volumes/{VOLUME}/page").json()["header"]["cover_url"] == CUSTOM
    # D85: the owner's cover wins here too, ahead of the catalogue and the issue.
    assert character_group(client, db, SERIES)["cover_url"] == CUSTOM

    # Setting it again keeps one row and moves on.
    again = client.put(f"/series/{SERIES}/cover", json={"cover_url": f"{CUSTOM}?2"})
    assert again.json()["cover_url"] == f"{CUSTOM}?2"
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_series_cover where canonical_series_id = %s",
            (SERIES,),
        )
        assert cur.fetchone()[0] == 1

    assert client.put(f"/series/{SERIES}/cover", json={"cover_url": None}).json()[
        "source"
    ] == "none"


def test_clearing_hands_the_volume_back(client: httpx.Client, db: psycopg.Connection) -> None:
    fallback = first_issue_cover(db, VOLUME)
    for payload in ({"cover_url": None}, {"cover_url": "   "}):
        client.put(f"/series/{SERIES}/cover", json={"cover_url": CUSTOM})
        state = client.put(f"/series/{SERIES}/cover", json=payload)
        assert state.status_code == 200, state.text
        assert state.json()["source"] == "none"
        assert state.json()["cover_url"] is None
        assert gallery_card(client, SERIES)["cover_url"] == fallback
        assert character_group(client, db, SERIES)["cover_url"] == fallback
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from user_series_cover where canonical_series_id = %s",
                (SERIES,),
            )
            assert cur.fetchone()[0] == 0, "clearing left a row behind"


def test_the_cover_route_is_gated_and_checked(
    server: str, client: httpx.Client, db: psycopg.Connection
) -> None:
    """M27, a missing series, and three addresses that are not image addresses."""
    assert (
        httpx.put(
            f"{server}/series/{SERIES}/cover",
            json={"cover_url": CUSTOM},
            timeout=30.0,
        ).status_code
        == 401
    )
    assert (
        client.put(f"/series/{UNKNOWN_SERIES}/cover", json={"cover_url": CUSTOM}).status_code
        == 404
    )
    for bad in ("ftp://example.invalid/x.jpg", "example.invalid/x.jpg", "not a url"):
        response = client.put(f"/series/{SERIES}/cover", json={"cover_url": bad})
        assert response.status_code == 422, bad
        assert "http" in response.json()["detail"]
    # Every refusal stored nothing: the volume is still on its fallback.
    assert gallery_card(client, SERIES)["cover_url"] == first_issue_cover(db, VOLUME)


def test_the_page_lets_the_owner_set_and_clear_a_cover(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The real LibraryPage in jsdom, against this server."""
    fallback = first_issue_cover(db, VOLUME)
    assert fallback
    discover_page, _row = discovery_row(client, VOLUME)

    log_before = request_log_count(db)
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_SERIES": str(SERIES),
            "LONGBOX_TEST_VOLUME": str(VOLUME),
            "LONGBOX_TEST_LABEL": LABEL,
            "LONGBOX_TEST_FALLBACK": fallback,
            "LONGBOX_TEST_CUSTOM": CUSTOM,
            "LONGBOX_TEST_DISCOVER_Q": LABEL,
            "LONGBOX_TEST_DISCOVER_PAGE": str(discover_page),
        }
    )
    result = jsdom("src/covers.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr

    # The UI's last act was Clear: no row, and every surface is the source's again.
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_series_cover where canonical_series_id = %s",
            (SERIES,),
        )
        assert cur.fetchone()[0] == 0
    assert gallery_card(client, SERIES)["cover_url"] == fallback
    assert request_log_count(db) == log_before


def test_fetching_the_volume_details_asks_once(
    client: httpx.Client, db: psycopg.Connection, server: str
) -> None:
    """One budgeted catalogue call, recorded: cover and deck land, the budget does not move."""
    log_before = request_log_count(db)
    assert catalog_row(db, VOLUME)["cover_url"] is None

    plan = client.post(f"/volumes/{VOLUME}/enrich")
    assert plan.status_code == 202, plan.text
    # D144: the enrich path fetches the catalogue record only — no volume-pairing
    # step runs — so `pairing` answers None.
    assert plan.json() == {"planned_calls": 1, "queued": True, "reason": None, "pairing": None}

    row = catalog_row(db, VOLUME)
    assert row["cover_url"] == ENRICHED_COVER
    assert row["deck"] == "The run the owner asked about."
    assert row["enriched"] is True
    assert row["count_of_issues"] == 15
    assert row["start_year"] == 2016
    # The recorded transport spent nothing; the surfaces now read the source cover.
    assert request_log_count(db) == log_before
    assert client.get(f"/volumes/{VOLUME}").json()["cover_url"] == ENRICHED_COVER
    assert gallery_card(client, SERIES)["cover_url"] == ENRICHED_COVER

    assert httpx.post(f"{server}/volumes/{VOLUME}/enrich", timeout=30.0).status_code == 401
    assert client.post(f"/volumes/{UNKNOWN_VOLUME}/enrich").status_code == 404


# --------------------------------------------------------------------------- #
# D92: the cover cache — fetched once, then served from this disk
# --------------------------------------------------------------------------- #

#: A cover address as ComicVine writes them, at the scale a grid cell asks for.
COVER_URL = (
    "https://comicvine.gamespot.com/a/uploads/scale_small/11/110017/9849738-wwww.jpg"
)

#: A JPEG by its first bytes (SOI, APP0, EOI): enough for the magic-number sniff, and
#: small enough that a cap of a few hundred bytes is a real cap.
COVER_BYTES = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
)


def padded(size: int = 100) -> bytes:
    """A PNG-shaped blob of exactly `size` bytes, so eviction is arithmetic."""
    head = b"\x89PNG\r\n\x1a\n"
    return head + b"\x00" * (size - len(head))


@pytest.fixture()
def cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    """An empty cover directory for one test, and a fresh size count."""
    directory = tmp_path / "covers"
    monkeypatch.setenv("LONGBOX_COVER_CACHE", str(directory))
    monkeypatch.delenv("LONGBOX_COVER_CACHE_BYTES", raising=False)
    cover_proxy._sizes.forget()
    yield directory
    cover_proxy._sizes.forget()


@pytest.fixture()
def proxy_client() -> Iterator[TestClient]:
    """The app in this process, so the upstream fetch can be replaced entirely."""
    from longbox.api.app import app

    with TestClient(app) as client:
        yield client


def test_the_cover_is_fetched_once_and_then_read_from_disk(
    cache: Path,
    proxy_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    db: psycopg.Connection,
) -> None:
    """First request upstream, second request from the file, and the log never moves."""
    calls: list[str] = []

    def fetch(url: str) -> bytes:
        calls.append(url)
        return COVER_BYTES

    monkeypatch.setattr(cover_proxy, "fetch_cover_bytes", fetch)
    log_before = request_log_count(db)

    first = proxy_client.get("/covers", params={"src": COVER_URL})
    assert first.status_code == 200, first.text
    assert first.content == COVER_BYTES
    assert first.headers["content-type"] == "image/jpeg"
    assert first.headers["x-cover-source"] == "upstream"
    assert first.headers["cache-control"] == cover_proxy.CACHE_CONTROL
    assert first.headers["etag"] == f'"{cover_proxy.digest(COVER_URL)}"'

    second = proxy_client.get("/covers", params={"src": COVER_URL})
    assert second.status_code == 200
    assert second.content == COVER_BYTES
    assert second.headers["x-cover-source"] == "disk"
    # One fetch for two renders: that is the whole point of the route.
    assert calls == [COVER_URL]

    # One file, named by the address's own hash, in the directory the env named.
    stored = [path.name for path in cache.glob("*")]
    assert stored == [f"{cover_proxy.digest(COVER_URL)}.jpg"]

    # A cover is not an API call: the ComicVine client was never involved.
    assert request_log_count(db) == log_before


def test_the_cover_route_refuses_what_it_must_not_fetch(
    cache: Path, proxy_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scheme, a host that is not a cover source, and an address that is not one."""
    calls: list[str] = []
    monkeypatch.setattr(
        cover_proxy,
        "fetch_cover_bytes",
        lambda url: calls.append(url) or COVER_BYTES,
    )
    for bad in (
        "ftp://comicvine.gamespot.com/a/uploads/scale_small/x.jpg",
        "https://example.invalid/d92.jpg",
        "http://127.0.0.1:5432/covers.jpg",
        "not a url",
        "",
    ):
        response = proxy_client.get("/covers", params={"src": bad})
        assert response.status_code == 404, (bad, response.text)
    assert calls == []
    assert list(cache.glob("*")) == []


def test_the_cache_evicts_the_least_recently_served(
    cache: Path, proxy_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At the cap, the file nobody is reading goes — and a hit counts as reading it."""
    urls = [
        "https://comicvine.gamespot.com/a/uploads/scale_small/d92-a.jpg",
        "https://comicvine.gamespot.com/a/uploads/scale_small/d92-b.jpg",
        "https://comicvine.gamespot.com/a/uploads/scale_small/d92-c.jpg",
    ]
    monkeypatch.setattr(cover_proxy, "fetch_cover_bytes", lambda url: padded())
    # Three 100-byte covers fit; the fourth does not.
    monkeypatch.setenv("LONGBOX_COVER_CACHE_BYTES", "350")

    now = time.time()
    for index, url in enumerate(urls):
        assert proxy_client.get("/covers", params={"src": url}).status_code == 200
        # Distinct write times, so "oldest" is a fact and not a scheduling accident.
        stored = cache / f"{cover_proxy.digest(url)}.png"
        stamp = now - 300 + index * 100
        os.utime(stored, (stamp, stamp))

    # Read the oldest one: a reader is looking at it, so it must survive.
    hit = proxy_client.get("/covers", params={"src": urls[0]})
    assert hit.headers["x-cover-source"] == "disk"

    fourth = "https://comicvine.gamespot.com/a/uploads/scale_small/d92-d.jpg"
    assert proxy_client.get("/covers", params={"src": fourth}).status_code == 200

    left = {path.name for path in cache.glob("*")}
    assert f"{cover_proxy.digest(urls[1])}.png" not in left, "the stale cover stayed"
    assert f"{cover_proxy.digest(urls[0])}.png" in left, "the cover being read went"
    assert f"{cover_proxy.digest(fourth)}.png" in left
    # And an evicted cover is fetched again rather than answered with nothing.
    again = proxy_client.get("/covers", params={"src": urls[1]})
    assert again.status_code == 200
    assert again.headers["x-cover-source"] == "upstream"


def test_the_running_server_hands_out_a_stored_cover(
    server: str, client: httpx.Client, cover_cache: Path, db: psycopg.Connection
) -> None:
    """R10: the real route answers an unauthenticated image fetch from disk.

    The allowlist stays strict: a non-cover host and an internal address are both
    refused without a session, and every other route still demands one.
    """
    log_before = request_log_count(db)
    with httpx.Client(base_url=server, timeout=30.0) as anonymous:
        for refused in (
            "https://example.invalid/x.jpg",
            "http://127.0.0.1:5432/covers.jpg",
        ):
            bad = anonymous.get("/covers", params={"src": refused})
            assert bad.status_code == 404, (refused, bad.text)
        gated = anonymous.get("/library")
        assert gated.status_code == 401, gated.text

        (cover_cache / f"{cover_proxy.digest(COVER_URL)}.jpg").write_bytes(COVER_BYTES)
        response = anonymous.get("/covers", params={"src": COVER_URL})
        assert response.status_code == 200, response.text
        assert response.headers["x-cover-source"] == "disk"
        assert response.headers["content-type"] == "image/jpeg"
        assert response.content == COVER_BYTES

    alone = client.get("/covers", params={"src": COVER_URL})
    assert alone.status_code == 200, alone.text
    assert alone.content == COVER_BYTES
    assert request_log_count(db) == log_before
