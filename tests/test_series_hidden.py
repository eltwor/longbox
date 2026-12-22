"""D4b done-check: hiding is a reversible flag, and the status rules are ComicLib's."""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator

import httpx
import psycopg
import pytest
from user_state import Touched, restoring

from support import FRONTEND, jsdom, token as _token

SECRET = "d4b-hidden-secret"

#: Solo (2011): 12 shelf issues, 2 read, one tag — small enough to hide and put back.
SMALL = 11239
SMALL_SERIES = 17

#: Every user table either half of this module can write, snapshotted and restored.
MARK_TABLES = (
    "user_series_hidden",
    "user_series_reading",
    "user_series_favourite",
    "user_series_tag",
    "user_reading_list",
    "user_reading_list_issue",
    "user_issue_read",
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
        assert http.get("/library/gallery").status_code == 200
        yield http


#: The ComicVine ids of the volumes these tests hide and flag. A new `cv.request_log`
#: row naming one of them in a volume/issue fetch is this file spending budget;
#: anything else in the window is the owner's own traffic, which a count cannot tell
#: apart — the 2026-11-25 incident in one sentence.
WATCHED: set[str] = set()


@pytest.fixture(scope="module", autouse=True)
def restore_user_state(db: psycopg.Connection) -> Iterator[Touched]:
    """Put back the flags these tests wrote, and only those (D42)."""
    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        log_mark = cur.fetchone()[0]
    with restoring(db, MARK_TABLES) as touched:
        yield touched
    with db.cursor() as cur:
        # Marked, not counted: the owner's own --live runs move a count.
        cur.execute("select endpoint from cv.request_log where id > %s", (log_mark,))
        added = [row[0] for row in cur.fetchall()]
    scoped = [endpoint for endpoint in added if "issue/" in endpoint or "volume/" in endpoint]
    offenders = [e for e in scoped if any(value in e for value in WATCHED)]
    assert not offenders, f"hiding a volume spent ComicVine budget: {offenders}"


def _gallery(client: httpx.Client) -> dict:
    response = client.get("/library/gallery")
    assert response.status_code == 200
    return response.json()


def _card(client: httpx.Client, series_id: int) -> dict | None:
    return next(
        (
            volume
            for volume in _gallery(client)["volumes"]
            if volume["canonical_series_id"] == series_id
        ),
        None,
    )


def test_hiding_takes_the_card_out_and_restoring_brings_it_back(
    client: httpx.Client, restore_user_state: Touched
) -> None:
    """The flag is the only thing that moves: counts, tags and Reading stay put."""
    restore_user_state.add("user_series_hidden", SMALL_SERIES)
    WATCHED.add(str(SMALL))
    start = _gallery(client)
    total = len(start["volumes"])
    card = _card(client, SMALL_SERIES)
    assert card is not None, "Solo is not in the Library"
    # A volume worth restoring: it has reads, so a lost mark would show.
    assert card["read_count"] > 0
    marks = (card["read_count"], card["issue_count"], card["reading"], card["tags"])

    hidden = client.put(f"/series/{SMALL_SERIES}/hidden")
    assert hidden.status_code == 200, hidden.text
    assert hidden.json() == {"canonical_series_id": SMALL_SERIES, "hidden": True}

    after = _gallery(client)
    assert len(after["volumes"]) == total - 1, "the card is still on the Library"
    assert _card(client, SMALL_SERIES) is None

    # The volume page still answers, and says it is hidden: that is the way back.
    page = client.get(f"/volumes/{SMALL}/page")
    assert page.status_code == 200
    header = page.json()["header"]
    assert header["hidden"] is True
    assert header["on_shelf"] is True
    assert header["read_total"] == marks[0]
    assert header["tags"] == marks[3]

    # ... and the flag is readable on its own, for a client that asks directly.
    state = client.get(f"/series/{SMALL_SERIES}/hidden")
    assert state.status_code == 200
    assert state.json() == {"canonical_series_id": SMALL_SERIES, "hidden": True}

    restored = client.delete(f"/series/{SMALL_SERIES}/hidden")
    assert restored.status_code == 200
    assert restored.json() == {"canonical_series_id": SMALL_SERIES, "hidden": False}

    final = _gallery(client)
    assert len(final["volumes"]) == total
    back = _card(client, SMALL_SERIES)
    assert back is not None, "the card did not come back"
    assert (back["read_count"], back["issue_count"], back["reading"], back["tags"]) == marks


def test_the_flag_is_idempotent(
    client: httpx.Client, restore_user_state: Touched
) -> None:
    """Hiding twice is not an error, and unhiding twice is not either."""
    restore_user_state.add("user_series_hidden", SMALL_SERIES)
    assert client.put(f"/series/{SMALL_SERIES}/hidden").status_code == 200
    second = client.put(f"/series/{SMALL_SERIES}/hidden")
    assert second.status_code == 200
    assert second.json()["hidden"] is True
    assert _card(client, SMALL_SERIES) is None, "a second hide brought the card back"

    assert client.delete(f"/series/{SMALL_SERIES}/hidden").status_code == 200
    third = client.delete(f"/series/{SMALL_SERIES}/hidden")
    assert third.status_code == 200
    assert third.json()["hidden"] is False
    assert _card(client, SMALL_SERIES) is not None


def test_an_unknown_volume_is_a_404(client: httpx.Client) -> None:
    missing = 999_999_999
    assert client.get(f"/series/{missing}/hidden").status_code == 404
    assert client.put(f"/series/{missing}/hidden").status_code == 404
    assert client.delete(f"/series/{missing}/hidden").status_code == 404


def test_the_precedence_is_exactly_comiclibs(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """Five rules, in order, checked against every card the Library serves."""
    payload = _gallery(client)
    volumes = payload["volumes"]

    for volume in volumes:
        read, issues = volume["read_count"], volume["issue_count"]
        name = volume["name"]
        # D11 made `ongoing` tri-state: `null` is a series with no GCD link, which is
        # unknown. It is not current, and it never claims caught up.
        # 1. all read and the series is not current -> Finished
        assert volume["finished"] == (
            issues > 0 and read == issues and volume["ongoing"] is not True
        ), name
        # 2. current, and everything so far read -> Caught up
        assert volume["caught_up"] == (
            volume["ongoing"] is True and issues > 0 and read == issues
        ), name
        # 3. the Reading flag, with something read and something left -> Reading
        assert volume["in_reading"] == (
            volume["reading"] and 0 < read < issues
        ), name
        # 4. some read, not all, not flagged Reading -> Partial
        assert volume["partial"] == (0 < read < issues and not volume["reading"]), name
        # 5. the Reading flag with nothing read -> To read, derived. Nothing read
        #    and no flag is ComicLib's "untouched": in no tab but All.
        assert volume["to_read"] == (volume["reading"] and read == 0), name
        # ... and the three never claim a volume the other should have.
        assert not (volume["in_reading"] and volume["to_read"]), name
        if volume["reading"]:
            assert not volume["partial"], name
        if volume["finished"] or volume["caught_up"]:
            assert not volume["in_reading"], name

    # The stored half of the counts, from the table rather than a literal: the
    # shelf is imported into between sessions and the 2026-11-25 re-import set two
    # more Reading flags. The derived half is already asserted card by card above,
    # so a pinned total here would only report the import (D17); the aggregate
    # lives in `test_library_gallery.py`, derived.
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_series_reading sr "
            "where not exists (select 1 from user_series_hidden h "
            "                  where h.canonical_series_id = sr.canonical_series_id)"
        )
        flagged_reading = cur.fetchone()[0]
    assert sum(1 for volume in volumes if volume["reading"]) == flagged_reading
    # Batman (1940) is the Partial exemplar the milestone names.
    batman = next(volume for volume in volumes if volume["cv_volume_id"] == 796)
    assert batman["partial"] is True
    assert 0 < batman["read_count"] < batman["issue_count"]


def test_the_flag_alone_never_makes_a_volume_reading(
    client: httpx.Client, restore_user_state: Touched
) -> None:
    """D20: the flag with nothing read is To read, and Reading needs progress."""
    payload = _gallery(client)
    cold = next(
        volume
        for volume in payload["volumes"]
        if volume["read_count"] == 0
        and not volume["reading"]
        and volume["issue_count"] > 0
    )
    series_id = cold["canonical_series_id"]
    restore_user_state.add("user_series_reading", series_id)
    WATCHED.add(str(cold["cv_volume_id"]))
    # Nothing read and no flag: in neither pile — the Library's "All" tab only.
    assert cold["to_read"] is False
    assert cold["in_reading"] is False

    before = {
        flag: sum(1 for volume in payload["volumes"] if volume[flag])
        for flag in ("in_reading", "to_read")
    }

    flagged = client.put(f"/series/{series_id}/reading")
    assert flagged.status_code == 200
    after = _gallery(client)
    moved = next(
        volume for volume in after["volumes"] if volume["canonical_series_id"] == series_id
    )
    assert moved["reading"] is True
    # Flagged with nothing read: into To read, never into Reading.
    assert moved["to_read"] is True
    assert moved["in_reading"] is False
    assert moved["read_count"] == 0
    counts = {
        flag: sum(1 for volume in after["volumes"] if volume[flag])
        for flag in ("in_reading", "to_read")
    }
    assert counts == {
        "in_reading": before["in_reading"],
        "to_read": before["to_read"] + 1,
    }

    cleared = client.delete(f"/series/{series_id}/reading")
    assert cleared.status_code == 200
    back = _card(client, series_id)
    assert back is not None
    assert back["reading"] is False
    assert back["to_read"] is False, "unflagging left it in To read"
    assert back["in_reading"] is False


def test_the_hidden_and_to_read_halves_in_the_ui(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """The real pages in jsdom: hide, restore, and the flag moving between tabs."""
    payload = _gallery(client)
    counts = {
        flag: sum(1 for volume in payload["volumes"] if volume[flag])
        for flag in ("in_reading", "to_read")
    }
    target = next(volume for volume in payload["volumes"] if volume["read_count"] > 0)
    read_volume = client.get(f"/volumes/{target['cv_volume_id']}/page").json()["header"]
    assert read_volume["series_id"] == target["canonical_series_id"]
    # D20's untouched volume: nothing read, no flag — the pile the button fills.
    cold = next(
        volume
        for volume in payload["volumes"]
        if volume["read_count"] == 0
        and not volume["reading"]
        and volume["issue_count"] > 0
    )
    # The page toggles Hide and the Reading button on both volumes, and toggles back.
    for volume in (target, cold):
        restore_user_state.add("user_series_hidden", volume["canonical_series_id"])
        restore_user_state.add("user_series_reading", volume["canonical_series_id"])
        WATCHED.add(str(volume["cv_volume_id"]))

    binary = shutil.which("node")
    assert binary, "node is not installed"
    vitest_runner = FRONTEND / "node_modules" / "vitest" / "vitest.mjs"
    assert vitest_runner.exists(), "frontend dependencies are not installed"

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_VOLUMES": str(len(payload["volumes"])),
            "LONGBOX_TEST_TO_READ": str(counts["to_read"]),
            "LONGBOX_TEST_READING": str(counts["in_reading"]),
            "LONGBOX_TEST_VOLUME": str(target["cv_volume_id"]),
            "LONGBOX_TEST_VOLUME_NAME": read_volume["name"],
            "LONGBOX_TEST_SERIES": str(target["canonical_series_id"]),
            "LONGBOX_TEST_VOLUME_READS": str(read_volume["read_total"]),
            "LONGBOX_TEST_VOLUME_ISSUES": str(read_volume["issue_total"]),
            "LONGBOX_TEST_COLD_VOLUME": str(cold["cv_volume_id"]),
            "LONGBOX_TEST_COLD_SERIES": str(cold["canonical_series_id"]),
            "LONGBOX_TEST_COLD_VOLUME_NAME": cold["name"],
        }
    )
    result = jsdom("src/volume_hidden.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr
