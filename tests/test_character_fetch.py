"""D41 done-check: the character page fetches one portrait from ComicVine."""

from __future__ import annotations

import os
from collections.abc import Iterator

import fetches
import httpx
import psycopg
import pytest

from support import ROOT, jsdom, token as _token

SECRET = "d41-character-fetch-secret"

#: Two linked characters, addressed by their ComicVine ids because a rebuild of
#: `canonical_character` renumbers the shelf's own ids.
FETCH_CV = 68910
FETCH_NAME = "Plutonium Man"
BROKEN_CV = 80940
#: Already imaged, and not touched: the "nothing to ask for" half of the button.
IMAGED_CV = 4438

#: Batman's GCD row: C1 folded the persona into a person with no ComicVine row of
#: its own, which is the unlinked case, addressed by a source id that survives a
#: rebuild.
UNLINKED_GCD = 7414

UNKNOWN = 999_999_999

RECORDED = ROOT / "fixtures" / "comicvine" / "character-detail-sample.json"
#: The URL the recording answers for FETCH_CV, and the marker the budget test adds.
PORTRAIT = "https://example.invalid/portrait/d41-plutonium-man.jpg"
BUDGET_ENDPOINT = "d41-test-budget"


SERVER_SECRET = SECRET
SERVER_ENV = {"LONGBOX_CV_RECORDED_CHARACTERS": str(RECORDED)}


@pytest.fixture(scope="module")
def client(server: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=server, timeout=180.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        # The gate is live, so this proves the cookie works before anything else.
        assert http.get("/characters/most-read").status_code == 200
        yield http


@pytest.fixture(scope="module")
def db() -> Iterator[psycopg.Connection]:
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    with psycopg.connect(url) as conn:
        try:
            yield conn
        finally:
            conn.rollback()


def canonical_of(db: psycopg.Connection, cv_character_id: int) -> int:
    """The page's own id for a ComicVine character."""
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_character where cv_character_id = %s"
            " order by id limit 1",
            (cv_character_id,),
        )
        row = cur.fetchone()
    assert row is not None, f"cv {cv_character_id} is not linked to a character"
    return row[0]


def entry_of_gcd(db: psycopg.Connection, gcd_character_id: int) -> int:
    """The entry a merged persona now points at: the survivor C1 chose."""
    with db.cursor() as cur:
        cur.execute(
            "select coalesce(m.canonical_id, cc.id) from canonical_character cc"
            " left join character_member m"
            "   on m.gcd_character_id = cc.gcd_character_id"
            " where cc.gcd_character_id = %s",
            (gcd_character_id,),
        )
        row = cur.fetchone()
    assert row is not None, f"gcd {gcd_character_id} is not in the index"
    return row[0]


def portrait_of(db: psycopg.Connection, cv_character_id: int) -> str | None:
    with db.cursor() as cur:
        cur.execute(
            "select image_url from cv.character where cv_character_id = %s",
            (cv_character_id,),
        )
        row = cur.fetchone()
    assert row is not None, f"cv {cv_character_id} is not in the catalogue"
    return row[0]


def set_portrait(
    db: psycopg.Connection, cv_character_id: int, url: str | None
) -> None:
    """Write one ComicVine row's picture. Committed: the server reads per request."""
    with db.cursor() as cur:
        cur.execute(
            "update cv.character set image_url = %s where cv_character_id = %s",
            (url, cv_character_id),
        )
    db.commit()


def clear_portraits(db: psycopg.Connection) -> None:
    """The state the button is for: linked, and no picture anywhere."""
    for cv_character_id in (FETCH_CV, BROKEN_CV):
        set_portrait(db, cv_character_id, None)


def log_mark(db: psycopg.Connection) -> int:
    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        return cur.fetchone()[0]


def log_since(db: psycopg.Connection, mark: int) -> list[str]:
    with db.cursor() as cur:
        cur.execute("select endpoint from cv.request_log where id > %s", (mark,))
        return [row[0] for row in cur.fetchall()]


def fetched_for_real(db: psycopg.Connection, mark: int) -> list[str]:
    """New log rows that name one of this module's character pages."""
    watched = (f"character/4005-{FETCH_CV}", f"character/4005-{BROKEN_CV}")
    added = [row for row in log_since(db, mark) if "character/" in row]
    return [row for row in added if any(key in row for key in watched)]


@pytest.fixture(scope="module", autouse=True)
def restore_rows(db: psycopg.Connection) -> Iterator[None]:
    """Put back the two portrait rows this module writes, and only those (D42)."""
    before = {cv: portrait_of(db, cv) for cv in (FETCH_CV, BROKEN_CV)}
    mark = log_mark(db)
    clear_portraits(db)
    yield
    for cv_character_id, url in before.items():
        set_portrait(db, cv_character_id, url)
    for cv_character_id, url in before.items():
        assert portrait_of(db, cv_character_id) == url, (
            f"the portrait on cv {cv_character_id} did not come back"
        )
    with db.cursor() as cur:
        cur.execute("delete from cv.request_log where endpoint = %s", (BUDGET_ENDPOINT,))
    db.commit()
    fetched = fetched_for_real(db, mark)
    assert fetched == [], f"a character page was fetched for real budget: {fetched}"


def test_the_rolling_hour_refusal_writes_nothing(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """A full rolling hour is a 202 with a reason: nothing broke, it cannot run yet."""
    clear_portraits(db)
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
    # The API reads with its own connection: the rows must be committed to fill the
    # hour, not merely written.
    db.commit()
    try:
        response = client.post(f"/characters/{canonical_of(db, FETCH_CV)}/fetch-image")
        assert response.status_code == 202, response.text
        plan = response.json()
        assert plan["queued"] is False
        assert plan["planned_calls"] == 1
        assert plan["reason"] is not None and plan["reason"].startswith(
            "rolling hour is full"
        )
        assert portrait_of(db, FETCH_CV) is None, "a refused fetch wrote a portrait"
    finally:
        with db.cursor() as cur:
            cur.execute("delete from cv.request_log where endpoint = %s", (BUDGET_ENDPOINT,))
        db.commit()


def test_a_character_with_no_comicvine_row_is_refused(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The merged person has no ComicVine row, so there is nothing to ask."""
    entry = entry_of_gcd(db, UNLINKED_GCD)
    response = client.post(f"/characters/{entry}/fetch-image")
    assert response.status_code == 202, response.text
    plan = response.json()
    # D144: FetchPlan carries `pairing` now; a character portrait runs no
    # volume-pairing step, so this refusal answers None.
    assert plan == {
        "planned_calls": 0,
        "queued": False,
        "reason": "this character has no ComicVine row to ask",
        "pairing": None,
    }


def test_a_broken_picture_is_stored_as_null(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """ComicVine's `img_broken.png` sentinel is not a portrait (pattern 11)."""
    clear_portraits(db)
    plan, job = fetches.post_and_wait(
        client, f"/characters/{canonical_of(db, BROKEN_CV)}/fetch-image"
    )
    assert plan["planned_calls"] == 1
    assert plan["queued"] is True
    # D43: the pass runs off the request, so "the call happened but there was no
    # picture" is the job's outcome, not the plan's answer.
    assert job is not None
    assert job["state"] == "failed"
    assert job["reason"] == "ComicVine has no portrait for this character"
    assert (job["total"], job["done"], job["fetched"]) == (1, 1, 0)
    # The column stays null and the page keeps its monogram.
    assert portrait_of(db, BROKEN_CV) is None


def test_the_fetch_fills_the_portrait_in_one_call(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The claim: one click, one call, the picture on the page."""
    clear_portraits(db)
    entry = canonical_of(db, FETCH_CV)
    mark = log_mark(db)

    detail = client.get(f"/characters/{entry}").json()
    assert detail["cv_character_id"] == FETCH_CV
    assert detail["cover_url"] is None

    plan, job = fetches.post_and_wait(client, f"/characters/{entry}/fetch-image")
    # D144: the character-portrait path runs no volume-pairing step, so `pairing`
    # rides along as None.
    assert plan == {"planned_calls": 1, "queued": True, "reason": None, "pairing": None}
    assert job is not None
    assert (job["state"], job["done"], job["fetched"]) == ("done", 1, 1)

    # The row, and the read that renders it.
    assert portrait_of(db, FETCH_CV) == PORTRAIT
    assert client.get(f"/characters/{entry}").json()["cover_url"] == PORTRAIT

    # A recorded call spends no budget: no new log row names the character.
    assert fetched_for_real(db, mark) == []


def test_a_second_click_is_refused_as_already_imaged(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """Nothing left to ask for is a reason, not an error."""
    entry = canonical_of(db, FETCH_CV)
    set_portrait(db, FETCH_CV, PORTRAIT)

    response = client.post(f"/characters/{entry}/fetch-image")
    assert response.status_code == 202, response.text
    # D144: this refusal runs no volume-pairing step, so `pairing` is None.
    assert response.json() == {
        "planned_calls": 0,
        "queued": False,
        "reason": "already imaged",
        "pairing": None,
    }
    assert portrait_of(db, FETCH_CV) == PORTRAIT, "the refusal overwrote a portrait"


def test_an_unknown_character_is_a_404(client: httpx.Client) -> None:
    response = client.post(f"/characters/{UNKNOWN}/fetch-image")
    assert response.status_code == 404
    assert response.json() == {"detail": "unknown character"}


def test_the_write_without_the_token_is_a_401(
    server: str, db: psycopg.Connection
) -> None:
    """M27: the gate covers this write like every other one."""
    clear_portraits(db)
    entry = canonical_of(db, FETCH_CV)
    with httpx.Client(base_url=server, timeout=60.0) as anonymous:
        refused = anonymous.post(f"/characters/{entry}/fetch-image")
    assert refused.status_code == 401
    assert refused.json() == {"detail": "session token required"}
    assert portrait_of(db, FETCH_CV) is None, "a refused request wrote a portrait"


def test_the_page_fetches_the_portrait_in_the_ui(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """jsdom against the same server: the button, the click, the picture."""
    clear_portraits(db)
    fetch_entry = canonical_of(db, FETCH_CV)
    imaged_entry = canonical_of(db, IMAGED_CV)
    unlinked_entry = entry_of_gcd(db, UNLINKED_GCD)
    imaged_portrait = portrait_of(db, IMAGED_CV)
    assert imaged_portrait, "the imaged fixture character has no portrait to show"

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_FETCH_CHARACTER": str(fetch_entry),
            "LONGBOX_TEST_FETCH_NAME": FETCH_NAME,
            "LONGBOX_TEST_IMAGED_CHARACTER": str(imaged_entry),
            "LONGBOX_TEST_IMAGED_PORTRAIT": imaged_portrait,
            "LONGBOX_TEST_UNLINKED_CHARACTER": str(unlinked_entry),
            # D46: a merged person borrows the best portrait in their family, so this
            # character may draw one even though it has no ComicVine row of its own.
            "LONGBOX_TEST_UNLINKED_PORTRAIT": (
                client.get(f"/characters/{unlinked_entry}").json()["cover_url"] or ""
            ),
            "LONGBOX_TEST_PORTRAIT": PORTRAIT,
        }
    )
    result = jsdom("src/character_fetch.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr
    # The click is what filled the row: the page asked, the server stored it.
    assert portrait_of(db, FETCH_CV) == PORTRAIT
