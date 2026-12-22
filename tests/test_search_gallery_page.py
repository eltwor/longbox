"""D10 done-check: no id, no "1 results", no source word — on the search page."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator

import httpx
import psycopg
import pytest
from user_state import Touched, restoring

from support import FRONTEND, jsdom, token as _token

SECRET = "d10-search-gallery-secret"

#: The card grid's page size, from `frontend/src/GalleryView.tsx`.
PAGE_SIZE = 50

#: A series the search row has to describe, and a creator reached by name.
SERIES_NAME = "52"
CREATOR_QUERY = "mark waid"
CREATOR_NAME = "Mark Waid"

#: Every user table this module can write, through the page or the fixtures.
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


SERVER_SECRET = SECRET


@pytest.fixture(scope="module")
def client(server: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=server, timeout=120.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        # The gate is live, so this proves the cookie works before anything else
        # depends on it.
        assert http.get("/search", params={"q": "batman"}).status_code == 200
        yield http


@pytest.fixture(scope="module", autouse=True)
def restore_user_state(db: psycopg.Connection) -> Iterator[Touched]:
    """Put back the marks these pages wrote, and only those (D42)."""
    with restoring(db, USER_TABLES) as touched:
        yield touched


def _search(client: httpx.Client, query: str) -> dict:
    response = client.get("/search", params={"q": query, "limit": 50})
    assert response.status_code == 200, response.text
    return response.json()


def test_the_search_rows_describe_themselves(client: httpx.Client) -> None:
    """D10's backend half: a series has a face, a creator has a read count."""
    payload = _search(client, "batman")
    assert payload["series"], "batman matches a series"
    covered = [row for row in payload["series"] if row["cover_url"]]
    assert covered, "a series row can show a cover"
    assert all(
        row["cover_url"] is None or row["cover_url"].startswith("https://")
        for row in payload["series"]
    )
    # The counts are the row's own, and never negative.
    assert all(row["issue_count"] >= row["read_count"] >= 0 for row in payload["series"])

    creators = _search(client, CREATOR_QUERY)["creators"]
    waid = next(row for row in creators if row["name"] == CREATOR_NAME)
    # A count of read issues, not a count of credits: 168 after the 2026-11-25
    # library.json re-import, which read six more issues he wrote.
    assert waid["read_issues"] == 168, "Mark Waid wrote 168 of the read issues (D7)"


def test_every_group_can_answer_with_one_row(client: httpx.Client) -> None:
    """The "1 results" bug needs a query with exactly one result to be provable."""
    query, name = _single_result_query(client)
    assert query and name
    payload = _search(client, query)
    assert len(payload["series"]) + len(payload["characters"]) + len(payload["creators"]) == 1


def _single_result_query(client: httpx.Client) -> tuple[str, str]:
    """Find a name whose whole answer is one row: series first, then a character."""
    for name in _candidate_names():
        payload = _search(client, name)
        rows = payload["series"] + payload["characters"] + payload["creators"]
        if len(rows) == 1:
            return name, rows[0]["name"]
    raise AssertionError("no single-result query was found")


def _candidate_names() -> list[str]:
    """Exact series names, longest first: the likeliest to match only themselves."""
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute(
            "select name from canonical_series"
            " where name ~ '^[A-Za-z0-9 ]+$'"
            " order by length(name) desc"
        )
        return [row[0] for row in cur.fetchall()]


def test_pluralise_is_shared_not_reimplemented() -> None:
    """One helper decides "1 issue" and "26 issues", and the pages use it."""
    text = (FRONTEND / "src" / "lib" / "text.ts").read_text(encoding="utf-8")
    assert "export function pluralise" in text
    # D146: the wall's page went with the wall, so the volume page is the card grid
    # that prints counts now; the search page wraps the same helper in `./lib/search`.
    pages = {
        "VolumeView.tsx": "./lib/text",
        "SearchView.tsx": "./lib/search",
    }
    for page, module in pages.items():
        source = (FRONTEND / "src" / page).read_text(encoding="utf-8")
        assert f'from "{module}"' in source, page
        # No page may build a count by hand: `${n} issues` never appears.
        assert "} issues`" not in source, page
        assert "} results`" not in source, page


def test_the_search_page_shows_no_ids_and_pluralises_counts(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    payload = _search(client, SERIES_NAME)
    series = next(row for row in payload["series"] if row["name"] == SERIES_NAME)
    creator_query, creator_name, creator_read = _creator_with_reads(client)
    single_query, single_name = _single_result_query(client)

    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        log_mark = cur.fetchone()[0]

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_SINGLE_QUERY": single_query,
            "LONGBOX_TEST_SINGLE_NAME": single_name,
            "LONGBOX_TEST_SERIES_NAME": SERIES_NAME,
            "LONGBOX_TEST_SERIES_ISSUES": str(series["issue_count"]),
            "LONGBOX_TEST_SERIES_READ": str(series["read_count"]),
            "LONGBOX_TEST_CREATOR_QUERY": creator_query,
            "LONGBOX_TEST_CREATOR_NAME": creator_name,
            "LONGBOX_TEST_CREATOR_READ": str(creator_read),
        }
    )
    result = jsdom("src/search_gallery_page.test.tsx", env=env, timeout=900)
    # Three phases, named by the jsdom test because the order is the point: what the
    # page asked for *before any pointer event*, the address the pointer warmed, and
    # the whole run. D55: the pin is "a page does not fetch on its own — only on
    # intent", so the phases are checked separately instead of one flat allow-list.
    requests: list[dict] = []
    render_requests: list[dict] = []
    for line in result.stdout.splitlines():
        if "RENDER_REQUESTS" in line:
            render_requests = json.loads(
                line.split("RENDER_REQUESTS", 1)[1].strip()
            )
        elif "REQUESTS" in line:
            requests = json.loads(line.split("REQUESTS", 1)[1].strip())
    assert result.returncode == 0, result.stdout + result.stderr
    for line in result.stdout.splitlines():
        if "REQUESTS" in line:
            print(line.strip())

    # R3 approved narrow exception: the header bell reads the local unread count on
    # mount and again on every route change (LibraryPage's effect is keyed on
    # route.path). This test mounts at `/library` and clicks through to `/search`, so
    # the captured run has exactly one fresh `GET /notifications?limit=50` at plain
    # render and exactly two in total (mount + the route change to Search). It is not
    # a broad `/notifications` allowance: only this exact local GET is pinned, and
    # every other notification URL, non-GET, or external fetch must still fail.
    base_url = str(client.base_url).rstrip("/")
    notification_url = f"{base_url}/notifications?limit=50"
    local_origin = f"{base_url}/"

    def header_notification_read(call: dict) -> bool:
        return call["url"] == notification_url and call["method"] == "GET"

    def external(calls: list[dict]) -> list[dict]:
        return [call for call in calls if not call["url"].startswith(local_origin)]

    # The search page is a read: one `/library` payload for its header, and not a
    # single write. The card it used to hover and toggle left with the wall.
    library_reads = [call for call in requests if call["url"].endswith("/library")]
    assert len(library_reads) == 1
    writes = [call for call in requests if call["method"] != "GET"]
    assert not writes, f"the search page wrote something: {writes}"

    # Searching and browsing are local: not one ComicVine call. The page's own call
    # list is pinned instead of the log's row count — the owner's --live pulls move a
    # count, and this file is not allowed to fail for their traffic (D42).
    def off_catalogue(calls: list[dict]) -> list[dict]:
        return [
            call
            for call in calls
            if not any(
                path in call["url"]
                for path in ("/library", "/search", "/read", "/health")
            )
            and not header_notification_read(call)
        ]

    # D55, first half: on its own the page asks for nothing but the catalogue and the
    # one approved header notification read. A fetch here would be the "it loaded, so
    # it fetched" the milestone forbids.
    assert render_requests, "the jsdom test did not report its plain render"
    assert not external(render_requests), (
        f"the plain render fetched outside the local API: {external(render_requests)}"
    )
    on_load = off_catalogue(render_requests)
    assert not on_load, f"the page fetched on its own: {[c['url'] for c in on_load]}"
    render_notifications = [
        call for call in render_requests if header_notification_read(call)
    ]
    assert len(render_notifications) == 1, (
        "plain render must contain exactly one approved header GET "
        f"{notification_url}: {[call['url'] for call in render_requests]}"
    )
    assert all(
        call["method"] == "GET" for call in render_requests
    ), "the page wrote something before it was asked to"

    # D55, second half: nothing on this page buys a read it was not asked for. The
    # pointer-intent half of this pin — one GET for the card the test hovered — went
    # with the wall D146 dropped: no pointer event left on the page reads anything.
    assert not external(requests), (
        f"a fetch went outside the local API: {external(requests)}"
    )
    off_catalogue_calls = off_catalogue(requests)
    assert not off_catalogue_calls, (
        "a read arrived that no hover asked for: "
        f"{[call['url'] for call in off_catalogue_calls]}"
    )
    notification_reads = [
        call for call in requests if header_notification_read(call)
    ]
    assert len(notification_reads) == 2, (
        "expected exactly two approved header GETs across the run "
        "(mount at /library + route change to /search): "
        f"{[call['url'] for call in requests]}"
    )
    assert all(call["status"] == 200 for call in notification_reads), (
        f"an approved header notification read failed: {notification_reads}"
    )
    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        assert cur.fetchone()[0] >= log_mark, "the log lost rows mid-run"


def _creator_with_reads(client: httpx.Client) -> tuple[str, str, int]:
    """A creator whose row has a non-zero read count that the page can print."""
    query = CREATOR_QUERY
    payload = _search(client, query)
    row = next(row for row in payload["creators"] if row["read_issues"] > 0)
    return query, row["name"], row["read_issues"]
