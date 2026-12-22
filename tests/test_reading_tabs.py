"""D20 done-check: the Reading flag is one button, and the tabs split it by progress."""

from __future__ import annotations

import os
from collections.abc import Iterator

import httpx
import psycopg
import pytest
from user_state import Touched, restoring

from support import jsdom, token as _token

SECRET = "d20-reading-tabs-secret"

#: The three volumes the milestone names, by shelf name: a flagged volume with
#: nothing read, one flagged and read to the end, and one flagged mid-run.
EXEMPLARS = ("Absolute Batman", "Absolute Power", "Detective Comics")

#: Every user table either half of this module could write, snapshotted.
MARK_TABLES = (
    "user_series_reading",
    "user_series_hidden",
    "user_series_favourite",
    "user_series_tag",
    "user_issue_read",
)


SERVER_SECRET = SECRET


@pytest.fixture(scope="module")
def client(server: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=server, timeout=120.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        assert http.get("/library/gallery").status_code == 200
        yield http


#: The ComicVine ids of the volumes these tests click on. A new `cv.request_log` row
#: naming one of them in a volume/issue fetch is this file spending budget; anything
#: else in the window is the owner's own traffic, which a count cannot tell apart.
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
    assert not offenders, f"the tabs spent ComicVine budget: {offenders}"


def _gallery(client: httpx.Client) -> dict:
    response = client.get("/library/gallery")
    assert response.status_code == 200
    return response.json()


def _by_name(client: httpx.Client) -> dict[str, dict]:
    volumes = _gallery(client)["volumes"]
    found: dict[str, dict] = {}
    for name in EXEMPLARS:
        cards = [volume for volume in volumes if volume["name"] == name]
        assert cards, f"{name} is not in the Library"
        # Two "Detective Comics" volumes are on the shelf; the milestone's exemplar
        # is the flagged 1937 run, not the unread 2011 one.
        found[name] = next((card for card in cards if card["reading"]), cards[0])
    return found


def test_the_flag_and_the_counts_alone_decide_the_two_piles(
    client: httpx.Client,
) -> None:
    """Every card: Reading needs progress, To read needs the flag, full read wins."""
    for volume in _gallery(client)["volumes"]:
        read, issues = volume["read_count"], volume["issue_count"]
        name = volume["name"]
        assert volume["in_reading"] == (volume["reading"] and 0 < read < issues), name
        assert volume["to_read"] == (volume["reading"] and read == 0), name
        # Mutually exclusive, and a finished volume is in neither however flagged.
        assert not (volume["in_reading"] and volume["to_read"]), name
        if volume["finished"] or volume["caught_up"]:
            assert not volume["in_reading"], f"{name} is read to the end and in Reading"
            assert not volume["to_read"], f"{name} is read to the end and in To read"


def test_the_three_named_volumes_sit_where_their_counts_say(client: httpx.Client) -> None:
    cards = _by_name(client)
    # All three carry the Reading flag; only their progress differs.
    for name in EXEMPLARS:
        assert cards[name]["reading"] is True, f"{name} is not flagged Reading"

    cold = cards["Absolute Batman"]
    assert cold["read_count"] == 0, "the cold exemplar now has reads; pick another"
    assert cold["to_read"] is True, "a flagged 0-read volume is not under To read"
    assert cold["in_reading"] is False, "a flagged 0-read volume is under Reading"

    done = cards["Absolute Power"]
    assert done["read_count"] == done["issue_count"] > 0, "the finished exemplar moved"
    assert (done["finished"] or done["caught_up"]) is True
    assert done["in_reading"] is False, "a fully read volume is under Reading"
    assert done["to_read"] is False

    part = cards["Detective Comics"]
    assert 0 < part["read_count"] < part["issue_count"], "the mid-run exemplar moved"
    assert part["in_reading"] is True, "a flagged mid-run volume is not under Reading"
    assert part["to_read"] is False


def test_no_pile_holds_a_volume_that_is_read_to_the_end(client: httpx.Client) -> None:
    volumes = _gallery(client)["volumes"]
    reading = [
        volume["name"]
        for volume in volumes
        if volume["in_reading"] and volume["read_count"] == volume["issue_count"]
    ]
    assert reading == [], f"fully read volumes still in Reading: {reading}"


def test_the_tabs_agree_with_the_cards(client: httpx.Client) -> None:
    """The page counts what it shows: `in_reading` and `to_read` are the tab counts."""
    volumes = _gallery(client)["volumes"]
    counted = {
        "reading": sum(1 for volume in volumes if volume["in_reading"]),
        "to_read": sum(1 for volume in volumes if volume["to_read"]),
    }
    flags = sum(1 for volume in volumes if volume["reading"])
    # Reading lost the cold volumes and the finished ones; To read kept the cold
    # half. Both are inside the flag, and they never add up to more than it.
    assert counted["reading"] + counted["to_read"] <= flags
    assert counted["to_read"] >= 1, "Absolute Batman alone should be in To read"


def test_the_pages_and_the_button_in_the_ui(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """The real pages in jsdom: tab membership for the three, button state both ways."""
    payload = _gallery(client)
    volumes = payload["volumes"]
    cards = _by_name(client)
    counts = {
        "reading": sum(1 for volume in volumes if volume["in_reading"]),
        "to_read": sum(1 for volume in volumes if volume["to_read"]),
    }
    target = cards["Detective Comics"]
    cold = cards["Absolute Batman"]
    done = cards["Absolute Power"]
    # The button's other state needs a volume with no flag on it.
    idle = next(
        volume
        for volume in volumes
        if not volume["reading"] and volume["issue_count"] > 0
    )
    # The button writes one flag per volume it is pressed on; these are the volumes.
    for volume in (target, cold, done, idle):
        restore_user_state.add("user_series_reading", volume["canonical_series_id"])
        WATCHED.add(str(volume["cv_volume_id"]))

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_VOLUMES": str(len(volumes)),
            "LONGBOX_TEST_READING": str(counts["reading"]),
            "LONGBOX_TEST_TO_READ": str(counts["to_read"]),
            "LONGBOX_TEST_READING_VOLUME": str(target["cv_volume_id"]),
            "LONGBOX_TEST_READING_SERIES": str(target["canonical_series_id"]),
            "LONGBOX_TEST_READING_NAME": target["name"],
            "LONGBOX_TEST_COLD_VOLUME": str(cold["cv_volume_id"]),
            "LONGBOX_TEST_COLD_SERIES": str(cold["canonical_series_id"]),
            "LONGBOX_TEST_COLD_NAME": cold["name"],
            "LONGBOX_TEST_DONE_VOLUME": str(done["cv_volume_id"]),
            "LONGBOX_TEST_DONE_SERIES": str(done["canonical_series_id"]),
            "LONGBOX_TEST_DONE_NAME": done["name"],
            "LONGBOX_TEST_IDLE_VOLUME": str(idle["cv_volume_id"]),
            "LONGBOX_TEST_IDLE_NAME": idle["name"],
        }
    )
    result = jsdom("src/reading_tabs.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr
