"""D37 done-check: a book has a jacket, and the owner can set it."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

from support import jsdom, serve, token as _token

SECRET = "d37-edition-cover-secret"

#: The volume whose shelf the fixture book sits on — "52" (2006), whose Collected in
#: row is what the volume page draws cards from.
VOLUME = 18053
UNKNOWN_EDITION = 999_999_999

CUSTOM = "https://example.invalid/d37-jacket.jpg"

#: D206: a synthetic issue with a cv_issue_id but no cv.issue row — the book's one
#: "missing CV data" entry while seeded. The recorded fixture holds its page.
D206_CV_ISSUE = 900_000_301


@pytest.fixture(scope="module")
def recorded(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One recorded page for the D206 synthetic issue (empty credits are enough —
    the pin is the stored page, i.e. `fetched_at` appearing on the cv.issue row)."""
    pages = {
        f"issue/4000-{D206_CV_ISSUE}": {
            "status_code": 1,
            "error": "OK",
            "results": {
                "id": D206_CV_ISSUE,
                "deck": None,
                "description": None,
                "issue_number": "99",
                "cover_date": None,
                "store_date": None,
                "name": None,
                "image": None,
                "volume": {"id": VOLUME},
                "character_credits": [],
                "person_credits": [],
                "team_credits": [],
                "story_arc_credits": [],
                "_comment": "D206: a replayed page for the book's unfetched issue.",
            },
        }
    }
    path = tmp_path_factory.mktemp("d206") / "issue-pages.json"
    path.write_text(json.dumps({"pages": pages}, indent=2), encoding="utf-8")
    return path

#: The tables this module touches: the one it writes, and the two the page's own
#: controls can reach (the card carries an Own toggle and the editor's Save is a
#: write too).
TOUCHED = (
    "edition_cover",
    "user_edition_owned",
    "user_series_cover",
)


SERVER_SECRET = SECRET


@pytest.fixture(scope="module")
def server(recorded: Path) -> Iterator[str]:
    """The gate on, no ComicVine key, and the pages replayed from this fixture."""
    with serve(
        {
            "LONGBOX_SESSION_SECRET": SECRET,
            "LONGBOX_COOKIE_SECURE": "0",
            "COMICVINE_API_KEY": None,
            "LONGBOX_CV_RECORDED_ISSUES": str(recorded),
        }
    ) as base:
        yield base


def digest(conn: psycopg.Connection) -> dict[str, int]:
    """A count per touched table, which is what a restore has to reproduce."""
    counts: dict[str, int] = {}
    with conn.cursor() as cur:
        for table in TOUCHED:
            cur.execute(f"select count(*) from {table}")
            counts[table] = cur.fetchone()[0]
    return counts


def snapshot(conn: psycopg.Connection) -> tuple[dict[str, int], list[tuple[int, str]]]:
    with conn.cursor() as cur:
        cur.execute("select canonical_edition_id, cover_url from edition_cover")
        covers = cur.fetchall()
    return digest(conn), covers


@pytest.fixture(scope="module", autouse=True)
def restored(db: psycopg.Connection) -> Iterator[None]:
    """The table this milestone writes, put back exactly as it was found."""
    _counts, covers = snapshot(db)
    with db.cursor() as cur:
        cur.execute("delete from edition_cover")
    db.commit()
    yield
    with db.cursor() as cur:
        cur.execute("delete from edition_cover")
        for edition_id, cover_url in covers:
            cur.execute(
                "insert into edition_cover (canonical_edition_id, cover_url) "
                "values (%s, %s)",
                (edition_id, cover_url),
            )
    db.commit()


def first_issue_cover(conn: psycopg.Connection, edition_id: int) -> str | None:
    """The fallback, defined here the way the queries define it."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select i.cover_url
            from edition_issue ei
            join canonical_issue ci on ci.id = ei.canonical_issue_id
            join cv.issue i on i.cv_issue_id = ci.cv_issue_id
            where ei.canonical_edition_id = %s and i.cover_url is not null
            order by
                case when i.issue_number ~ '^[0-9]' then 0 else 1 end,
                nullif(substring(i.issue_number from '^[0-9]+'), '')::numeric,
                lower(i.issue_number),
                i.cv_issue_id
            limit 1
            """,
            (edition_id,),
        )
        row = cur.fetchone()
    return row[0] if row is not None else None


def request_log_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


@pytest.fixture(scope="module")
def book(client: httpx.Client, db: psycopg.Connection) -> dict[str, Any]:
    """The first card of the volume's Collected in row, and its fallback cover."""
    page = client.get(f"/volumes/{VOLUME}/page").json()
    card = page["editions"][0]
    fallback = first_issue_cover(db, card["edition_id"])
    assert fallback, "the fixture book has no first-issue cover to fall back to"
    return {
        "edition_id": card["edition_id"],
        "name": card["name"],
        "fallback": fallback,
        "first_number": card["first_number"],
    }


def test_the_premise_is_a_book_with_no_jacket_of_its_own(
    client: httpx.Client, db: psycopg.Connection, book: dict[str, Any]
) -> None:
    """The case exists while no `edition_cover` row holds this book."""
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from edition_cover where canonical_edition_id = %s",
            (book["edition_id"],),
        )
        assert cur.fetchone()[0] == 0
    state = client.get(f"/editions/{book['edition_id']}/cover").json()
    assert state == {
        "canonical_edition_id": book["edition_id"],
        "cover_url": None,
        "source": "none",
    }


def test_every_surface_falls_back_to_the_first_issues_cover(
    client: httpx.Client, db: psycopg.Connection, book: dict[str, Any]
) -> None:
    log_before = request_log_count(db)
    expected = book["fallback"]

    card = next(
        row
        for row in client.get(f"/volumes/{VOLUME}/page").json()["editions"]
        if row["edition_id"] == book["edition_id"]
    )
    assert card["cover_url"] == expected, "the volume page's card falls back"
    # The card's number and the cover are the same issue: the first of the run.
    assert card["first_number"] is not None

    browse = client.get("/editions", params={"edition_id": book["edition_id"]}).json()
    assert browse["items"][0]["cover_url"] == expected, "Browse's row falls back"
    pane = client.get(f"/editions/{book['edition_id']}/contents").json()
    assert pane["cover_url"] == expected, "the pane falls back"

    # The issue page's Collected in row carries the same chain.
    issue_id = next(
        row["canonical_issue_id"]
        for row in client.get(f"/volumes/{VOLUME}/page").json()["issues"]
        if row["canonical_issue_id"] is not None
    )
    detail = client.get(f"/issues/{issue_id}/detail").json()
    same = [
        row for row in detail["editions"] if row["canonical_edition_id"] == book["edition_id"]
    ]
    if same:
        assert same[0]["cover_url"] == expected

    assert request_log_count(db) == log_before, "reading a cover costs nothing"


def test_the_write_sets_clears_and_refuses(
    client: httpx.Client, db: psycopg.Connection, server: str, book: dict[str, Any]
) -> None:
    """The D18 rules, on the book: 401, 404, 422, set, read back, clear."""
    log_before = request_log_count(db)
    edition_id = book["edition_id"]
    path = f"/editions/{edition_id}/cover"

    # The gate is live: no cookie, no write.
    assert httpx.put(f"{server}{path}", json={"cover_url": CUSTOM}, timeout=30.0).status_code == 401
    # A book that does not exist is a 404, and a page address is a 422.
    assert client.put(f"/editions/{UNKNOWN_EDITION}/cover", json={"cover_url": CUSTOM}).status_code == 404
    blank_scheme = client.put(path, json={"cover_url": "example.invalid/nope.jpg"})
    assert blank_scheme.status_code == 422
    assert "http:// or https://" in blank_scheme.json()["detail"]
    too_long = client.put(
        path, json={"cover_url": "https://example.invalid/" + "a" * 2100}
    )
    assert too_long.status_code == 422

    stored = client.put(path, json={"cover_url": CUSTOM})
    assert stored.status_code == 200, stored.text
    assert stored.json() == {
        "canonical_edition_id": edition_id,
        "cover_url": CUSTOM,
        "source": "custom",
    }
    with db.cursor() as cur:
        cur.execute(
            "select cover_url from edition_cover where canonical_edition_id = %s",
            (edition_id,),
        )
        assert cur.fetchone() == (CUSTOM,)

    # Every surface reads the owner's word, and the fallback is still there behind it.
    assert client.get(path).json()["cover_url"] == CUSTOM
    card = next(
        row
        for row in client.get(f"/volumes/{VOLUME}/page").json()["editions"]
        if row["edition_id"] == edition_id
    )
    assert card["cover_url"] == CUSTOM
    browse = client.get("/editions", params={"edition_id": edition_id}).json()
    assert browse["items"][0]["cover_url"] == CUSTOM
    assert client.get(f"/editions/{edition_id}/contents").json()["cover_url"] == CUSTOM

    cleared = client.put(path, json={"cover_url": None})
    assert cleared.status_code == 200
    assert cleared.json()["source"] == "none"
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from edition_cover where canonical_edition_id = %s",
            (edition_id,),
        )
        assert cur.fetchone()[0] == 0, "clearing deletes the row rather than nulling it"
    browse = client.get("/editions", params={"edition_id": edition_id}).json()
    assert browse["items"][0]["cover_url"] == book["fallback"]
    assert request_log_count(db) == log_before


def test_d203_an_issues_own_cover_can_be_set_as_the_books(
    client: httpx.Client, db: psycopg.Connection, book: dict[str, Any]
) -> None:
    """D203: PUT with a contents issue's raw cover_url stores exactly cv.issue.cover_url."""
    log_before = request_log_count(db)
    edition_id = book["edition_id"]
    contents = client.get(f"/editions/{edition_id}/contents").json()
    issues = [i for g in contents["groups"] for i in g["issues"] if i["cover"]]
    assert issues, "the fixture book has no covered issue in its contents"
    chosen = next((i for i in issues if i["cover"] != book["fallback"]), issues[0])

    # The payload's cover is the raw cv.issue URL, not a proxied form.
    with db.cursor() as cur:
        cur.execute(
            "select i.cover_url from cv.issue i "
            "join canonical_issue ci on ci.cv_issue_id = i.cv_issue_id "
            "where ci.id = %s",
            (chosen["canonical_issue_id"],),
        )
        raw = cur.fetchone()[0]
    assert raw == chosen["cover"], "the contents cover is not the raw cv.issue url"

    path = f"/editions/{edition_id}/cover"
    stored = client.put(path, json={"cover_url": chosen["cover"]})
    assert stored.status_code == 200, stored.text
    assert stored.json()["cover_url"] == raw
    with db.cursor() as cur:
        cur.execute(
            "select cover_url from edition_cover where canonical_edition_id = %s",
            (edition_id,),
        )
        assert cur.fetchone() == (raw,), "the row is not exactly cv.issue.cover_url"
    assert client.get(path).json()["cover_url"] == raw
    assert client.get(f"/editions/{edition_id}/contents").json()["cover_url"] == raw

    cleared = client.put(path, json={"cover_url": None})
    assert cleared.status_code == 200
    assert client.get(f"/editions/{edition_id}/contents").json()["cover_url"] == book["fallback"]
    assert request_log_count(db) == log_before, "setting a cover called ComicVine"


def test_the_page_draws_the_chain(
    client: httpx.Client, db: psycopg.Connection, book: dict[str, Any]
) -> None:
    """The real page in jsdom: fallback on the card, Save, Clear, fallback again."""
    _counts, covers_before = snapshot(db)

    # D203: a contents issue whose cover is not the fallback — the row the jsdom
    # half clicks to set it as the book's cover.
    contents = client.get(f"/editions/{book['edition_id']}/contents").json()
    covered = [i for g in contents["groups"] for i in g["issues"] if i["cover"]]
    assert covered, "the fixture book has no covered issue in its contents"
    cover_issue = next((i for i in covered if i["cover"] != book["fallback"]), covered[0])

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_VOLUME": str(VOLUME),
            "LONGBOX_TEST_EDITION": str(book["edition_id"]),
            "LONGBOX_TEST_EDITION_NAME": book["name"],
            "LONGBOX_TEST_FALLBACK": book["fallback"],
            "LONGBOX_TEST_CUSTOM": CUSTOM,
            "LONGBOX_TEST_COVER_ISSUE": str(cover_issue["canonical_issue_id"]),
            "LONGBOX_TEST_COVER_URL": cover_issue["cover"],
        }
    )
    result = jsdom("src/edition_covers.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr

    # What the page asked for while it ran: not one ComicVine route.
    asked: list[str] = []
    for line in result.stdout.splitlines():
        if "REQUESTS" in line:
            print(line.strip())
            asked = json.loads(line.split("REQUESTS", 1)[1].strip())
    assert asked, "the page recorded no requests at all"
    forbidden = ("/enrich", "/fetch", "/deep-fetch", "/refresh", "/deep-fetch")
    assert not [
        url for url in asked if any(url.endswith(path) or path in url for path in forbidden)
    ], asked

    # The UI's last act was Clear: no row, and the card is the fallback's again.
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from edition_cover where canonical_edition_id = %s",
            (book["edition_id"],),
        )
        assert cur.fetchone()[0] == 0
    card = next(
        row
        for row in client.get(f"/volumes/{VOLUME}/page").json()["editions"]
        if row["edition_id"] == book["edition_id"]
    )
    assert card["cover_url"] == book["fallback"]
    # Nothing else moved: the restore fixture proves the rest, this proves the run.
    _counts, covers_after = snapshot(db)
    assert covers_after == covers_before
    # And the reads the test itself made — the payloads behind that card — spent
    # nothing, which is the half of this claim that can be attributed exactly.
    log_before = request_log_count(db)
    client.get(f"/volumes/{VOLUME}/page")
    client.get("/editions", params={"edition_id": book["edition_id"]})
    assert request_log_count(db) == log_before


def d206_seed_into_book(db: psycopg.Connection, edition_id: int) -> int:
    """Add the synthetic unfetched issue to the book; returns its canonical id."""
    with db.cursor() as cur:
        cur.execute(
            "insert into canonical_issue (cv_issue_id) values (%s) returning id",
            (D206_CV_ISSUE,),
        )
        row_id = int(cur.fetchone()[0])
        cur.execute(
            "insert into edition_issue (canonical_edition_id, canonical_issue_id)"
            " values (%s, %s)",
            (edition_id, row_id),
        )
    db.commit()
    return row_id


def d206_cleanup(db: psycopg.Connection, edition_id: int, row_id: int) -> None:
    """Remove the seeded membership and anything the replayed pass stored."""
    with db.cursor() as cur:
        cur.execute(
            "delete from edition_issue where canonical_edition_id = %s"
            " and canonical_issue_id = %s",
            (edition_id, row_id),
        )
        cur.execute(
            "delete from canonical_issue where cv_issue_id = %s", (D206_CV_ISSUE,)
        )
        cur.execute(
            "delete from cv.issue where cv_issue_id = %s", (D206_CV_ISSUE,)
        )
        cur.execute(
            "delete from cv.issue_person where cv_issue_id = %s", (D206_CV_ISSUE,)
        )
        cur.execute(
            "delete from cv.issue_character where cv_issue_id = %s", (D206_CV_ISSUE,)
        )
        cur.execute(
            "delete from cv.credit_fetch where kind = 'issue' and target_id = %s",
            (D206_CV_ISSUE,),
        )
    db.commit()


def test_d206_contents_report_needs_fetch_and_the_missing_cv_count(
    client: httpx.Client, db: psycopg.Connection, book: dict[str, Any]
) -> None:
    """D206: the contents payload says which issues have no CV page, and counts them."""
    log_before = request_log_count(db)
    row_id = d206_seed_into_book(db, book["edition_id"])
    try:
        payload = client.get(f"/editions/{book['edition_id']}/contents").json()
        flags = {
            issue["cv_issue_id"]: issue["needs_fetch"]
            for group in payload["groups"]
            for issue in group["issues"]
        }
        assert flags[D206_CV_ISSUE] is True, "the cv-less issue is not flagged"
        assert payload["missing_cv"] == 1
        assert all(
            flag is False for cv_id, flag in flags.items() if cv_id != D206_CV_ISSUE
        ), "a fetched issue was flagged"
        assert request_log_count(db) == log_before
    finally:
        d206_cleanup(db, book["edition_id"], row_id)
    after = client.get(f"/editions/{book['edition_id']}/contents").json()
    assert after["missing_cv"] == 0, "cleanup did not restore the count"


def test_d206_the_pane_counts_and_fetches_missing_cv(
    client: httpx.Client, db: psycopg.Connection, book: dict[str, Any]
) -> None:
    """D206, the page half: the pane states the count, marks the row, and one click
    POSTs fetch-missing; after the replayed pass the count re-reads to zero."""
    log_before = request_log_count(db)
    row_id = d206_seed_into_book(db, book["edition_id"])
    total = client.get(f"/editions/{book['edition_id']}/contents").json()["issue_count"]
    try:
        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_VOLUME": str(VOLUME),
                "LONGBOX_TEST_EDITION": str(book["edition_id"]),
                "LONGBOX_TEST_EDITION_NAME": book["name"],
                "LONGBOX_TEST_FALLBACK": book["fallback"],
                "LONGBOX_TEST_CUSTOM": CUSTOM,
                "LONGBOX_TEST_MISSING_ISSUE": str(D206_CV_ISSUE),
                "LONGBOX_TEST_MISSING_TOTAL": str(total),
            }
        )
        result = jsdom("src/edition_covers.test.tsx", "-t", "D206", env=env, timeout=900)
        assert result.returncode == 0, result.stdout + result.stderr
        after = client.get(f"/editions/{book['edition_id']}/contents").json()
        assert after["missing_cv"] == 0, "the replayed pass did not clear the count"
        assert request_log_count(db) == log_before, "the replayed pass wrote a request row"
    finally:
        d206_cleanup(db, book["edition_id"], row_id)
