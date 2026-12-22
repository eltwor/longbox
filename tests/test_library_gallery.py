"""D3 done-check: the Library is 110 cards, the tabs filter, and no table remains."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date

import httpx
import psycopg
import pytest
from longbox.api.next_release import resolve
from support import jsdom
from support import token as _token
from user_state import Touched, restoring

SECRET = "d3-library-secret"

#: The card grid's page size, from `frontend/src/lib/library.ts`.
PAGE_SIZE = 24

#: The marks this module writes, and restores.
MARK_TABLES = (
    "user_series_favourite",
    "user_series_hidden",
    "user_series_reading",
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


#: The ComicVine ids of the volumes these tests act on. A new `cv.request_log` row
#: naming one of them in a volume/issue fetch is this file spending budget; anything
#: else in the window is the owner's own traffic, which a count cannot tell apart.
WATCHED: set[str] = set()


@pytest.fixture(scope="module", autouse=True)
def restore_user_state(db: psycopg.Connection) -> Iterator[Touched]:
    """Put back the marks these tests wrote, and only those (D42)."""
    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        log_mark = cur.fetchone()[0]
    with restoring(db, MARK_TABLES) as touched:
        yield touched
    with db.cursor() as cur:
        # The log is marked, not counted: the owner's own --live runs move a count.
        cur.execute("select endpoint from cv.request_log where id > %s", (log_mark,))
        added = [row[0] for row in cur.fetchall()]
    scoped = [endpoint for endpoint in added if "issue/" in endpoint or "volume/" in endpoint]
    offenders = [e for e in scoped if any(value in e for value in WATCHED)]
    assert not offenders, f"the Library spent ComicVine budget on what it showed: {offenders}"


def _gallery(client: httpx.Client) -> dict:
    response = client.get("/library/gallery")
    assert response.status_code == 200
    return response.json()


#: The six volume tab counts the Library prints, in the order the tabs name them.
#: D20 made `reading` (the stored flag) into `in_reading` (the flag with something
#: read and something left), which is what the Reading tab shows.
TAB_FLAGS = ("favourite", "in_reading", "to_read", "finished", "caught_up", "partial")


def _tab_counts(db: psycopg.Connection) -> dict[str, int]:
    """The tab counts, restated in SQL from the tables the page derives them from."""
    with db.cursor() as cur:
        cur.execute(
            """
            with base as (
                select ci.canonical_series_id as series_id,
                       count(*) as issues,
                       count(r.canonical_issue_id) as reads
                from canonical_issue ci
                left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
                left join user_issue_read r on r.canonical_issue_id = ci.id
                where ci.canonical_series_id is not null
                  and (gi.id is null or gi.variant_of_id is null)
                group by 1
            ),
            flags as (
                select cs.id,
                       coalesce(base.issues, 0) as issues,
                       coalesce(base.reads, 0) as reads,
                       exists (select 1 from user_series_reading sr
                               where sr.canonical_series_id = cs.id) as reading,
                       exists (select 1 from user_series_favourite sf
                               where sf.canonical_series_id = cs.id) as favourite,
                       coalesce(gs.is_current, 0) = 1 as current
                from canonical_series cs
                left join gcd.gcd_series gs on gs.id = cs.gcd_series_id
                left join base on base.series_id = cs.id
                where not exists (select 1 from user_series_hidden h
                                  where h.canonical_series_id = cs.id)
                  -- D220: and neither is an ignored ComicVine volume (D218), or the
                  -- tab counts would name a card the wall does not draw.
                  and not exists (select 1 from user_cv_volume_hidden h
                                  where h.cv_volume_id = cs.cv_volume_id)
            )
            select count(*) filter (where favourite),
                   count(*) filter (where reading and reads > 0 and reads < issues),
                   count(*) filter (where reading and reads = 0),
                   count(*) filter (where issues > 0 and reads = issues and not current),
                   count(*) filter (where current and issues > 0 and reads = issues),
                   count(*) filter (where reads > 0 and reads < issues and not reading)
            from flags
            """
        )
        row = cur.fetchone()
    assert row is not None
    return dict(zip(TAB_FLAGS, row, strict=True))


def test_the_gallery_is_the_whole_shelf(client: httpx.Client, db: psycopg.Connection) -> None:
    payload = _gallery(client)
    volumes = payload["volumes"]

    # D74: no pinned shelf count. The card list is one volume per canonical series, so
    # the number is the table's (`assert len(volumes) == series` below), not the 110 it
    # was before D72's volume-level matching created three more series.
    assert sum(volume["issue_count"] for volume in volumes) == payload["total_issues"]
    assert sum(volume["read_count"] for volume in volumes) == payload["total_read"]

    # The numbers are the shelf's own, counted here without the module's help.
    # D13: counted over canonical issues. Five of them have no GCD twin, so the
    # crosswalk join this used to make under-reported both counts. Scoped to the
    # issues a volume links, because a card needs a volume to sit on: the ten
    # issues the 2026-11-25 library.json re-import added have no series link yet.
    # D220: scoped again to the volumes the wall still draws a card for. D218 takes an
    # ignored ComicVine volume off the page and its issues with it, so a count that
    # ignores the flag is a count of a different page — the way this pin read 7,050
    # issues against 7,049 cards on the D219 build. The hidden rows are counted too,
    # so the arithmetic below still accounts for every row in the table.
    with db.cursor() as cur:
        cur.execute(
            """
            select count(*) filter (where not hidden),
                   count(r.canonical_issue_id) filter (where not hidden),
                   count(distinct scoped.canonical_series_id) filter (where not hidden),
                   count(*) filter (where hidden),
                   count(r.canonical_issue_id) filter (where hidden)
            from (
                select ci.id as issue_id,
                       ci.canonical_series_id,
                       exists (
                           select 1 from user_cv_volume_hidden h
                           where h.cv_volume_id = cs.cv_volume_id
                       ) as hidden
                from canonical_issue ci
                left join canonical_series cs on cs.id = ci.canonical_series_id
                left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
                where ci.canonical_series_id is not null
                  and (gi.id is null or gi.variant_of_id is null)
            ) scoped
            left join user_issue_read r on r.canonical_issue_id = scoped.issue_id
            """
        )
        issues, reads, series_with_issues, hidden_issues, hidden_reads = cur.fetchone()
        cur.execute(
            """
            select count(*)
            from canonical_series cs
            where not exists (
                select 1 from user_cv_volume_hidden h
                where h.cv_volume_id = cs.cv_volume_id
            )
            """
        )
        series = cur.fetchone()[0]
        cur.execute(
            "select count(distinct canonical_series_id), count(*) from user_series_tag"
        )
        tagged_series, _tags = cur.fetchone()
        # The issues no volume links yet: no card can show them, so they are the other
        # half of the accounting, and a flag cannot reach them either.
        cur.execute(
            """
            select count(*), count(r.canonical_issue_id)
            from canonical_issue ci
            left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
            left join user_issue_read r on r.canonical_issue_id = ci.id
            where ci.canonical_series_id is null
              and (gi.id is null or gi.variant_of_id is null)
            """
        )
        unlinked, unlinked_reads = cur.fetchone()

    assert payload["total_issues"] == issues
    assert payload["total_read"] == reads
    # Every read mark is either on a card, on an ignored volume (which has no card), or
    # on an issue no volume links yet: 827 + 10 = the 837 the table held after the
    # 2026-11-25 re-import, plus whatever an ignored volume took off the page.
    with db.cursor() as cur:
        cur.execute("select count(*) from user_issue_read")
        assert cur.fetchone()[0] == reads + unlinked_reads + hidden_reads
    # The gallery cannot show an issue no volume links, so the page is short by
    # exactly those rows — stated, never silently dropped. `/library` lists every
    # canonical issue (D13), so the two together account for the whole shelf.
    assert issues == sum(volume["issue_count"] for volume in volumes)
    assert issues + hidden_issues + unlinked == len(client.get("/library").json()["issues"])
    # Data-relative, like the shelf count: some series hold no shelf issue at all
    # (Catwoman was the one when this was written), and which ones is the shelf's
    # business. The counts below compare the payload to this SQL, not to a number.
    assert 0 < series_with_issues < series
    # One volume per series the wall still draws, including the empty one: the page
    # shows what the library holds, and a volume with nothing in it is still a volume.
    # D220: an ignored ComicVine volume is not one of them — its row is gone, not empty.
    assert len(volumes) == series
    assert sum(1 for volume in volumes if volume["issue_count"] == 0) == series - series_with_issues

    # Every card can be drawn: a name, and a face or initials.
    assert all(volume["name"].strip() for volume in volumes)
    assert all(
        volume["cover_url"] is None or volume["cover_url"].startswith("https://")
        for volume in volumes
    )
    assert sum(1 for volume in volumes if volume["cover_url"]) >= len(volumes) - 4

    # The tag row: the shelf's own tags, each with how many volumes carry it.
    tag_counts = {entry["tag"]: entry["series_count"] for entry in payload["tags"]}
    assert len(tag_counts) <= 12, "the tag row is a chip row, not a scroll (pattern 8)"
    assert sum(tag_counts.values()) >= tagged_series
    for volume in volumes:
        for name in volume["tags"]:
            assert name in tag_counts


def test_the_derived_states_come_from_the_read_counts(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    payload = _gallery(client)
    volumes = {volume["canonical_series_id"]: volume for volume in payload["volumes"]}

    for volume in volumes.values():
        read, issues = volume["read_count"], volume["issue_count"]
        # Derived in SQL, and each one says exactly what it means.
        assert volume["finished"] == (
            issues > 0 and read == issues and not volume["ongoing"]
        ), volume["name"]
        # D11 made `ongoing` tri-state: null (no series link) is not current, and a
        # null must never read as caught up.
        assert volume["caught_up"] == (
            volume["ongoing"] is True and issues > 0 and read == issues
        )
        assert volume["partial"] == (
            0 < read < issues and not volume["reading"]
        ), volume["name"]
        # D20: the Reading button is one stored flag and the tabs split that flag by
        # how far the volume has got. Reading is the flag with something read and
        # something left; To read is the flag with nothing read. A volume with
        # nothing read and no flag is in neither (ComicLib's "untouched").
        assert volume["in_reading"] == (
            volume["reading"] and 0 < read < issues
        ), volume["name"]
        assert volume["to_read"] == (volume["reading"] and read == 0), volume["name"]
        assert not (volume["in_reading"] and volume["to_read"]), volume["name"]
        # A derived state is never also a stored one claiming the opposite.
        if volume["finished"] or volume["caught_up"]:
            assert read == issues
        assert volume["ongoing"] in (True, False, None)

    # The tab counts the milestone's Done-check is about, counted here from the
    # tables rather than pinned: the shelf is imported into between sessions
    # (D17's 2026-11-25 re-import moved every one of them), and a literal here
    # would report the import rather than a defect. The rules themselves are
    # asserted card by card above, so what is left to check is the arithmetic.
    def count(flag: str) -> int:
        return sum(1 for volume in volumes.values() if volume[flag])

    assert {flag: count(flag) for flag in TAB_FLAGS} == _tab_counts(db)

    # The 52 series read to its end is finished, and is the page's clearest card.
    series_52 = next(volume for volume in volumes.values() if volume["name"] == "52")
    assert series_52["issue_count"] == 52
    assert series_52["read_count"] == 52
    assert series_52["finished"] is True


def test_the_to_read_pile_is_derived_and_has_no_stored_mark(
    client: httpx.Client,
) -> None:
    """D20: To read is the Reading flag with zero reads. There is no separate mark."""
    payload = _gallery(client)
    volume = next(
        item
        for item in payload["volumes"]
        if item["read_count"] > 0 and not item["reading"]
    )
    assert volume["to_read"] is False
    assert {item["canonical_series_id"] for item in payload["volumes"] if item["to_read"]} == {
        item["canonical_series_id"]
        for item in payload["volumes"]
        if item["reading"] and item["read_count"] == 0
    }
    # The endpoints went with the table: the path does not answer at all.
    series_id = volume["canonical_series_id"]
    assert client.put(f"/series/{series_id}/to-read").status_code == 404
    assert client.delete(f"/series/{series_id}/to-read").status_code == 404
    assert client.get(f"/series/{series_id}/to-read").status_code == 404


def test_the_page_is_the_whole_shelf_in_cards_and_no_table(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    payload = _gallery(client)
    volumes = payload["volumes"]
    counts = {flag: sum(1 for volume in volumes if volume[flag]) for flag in TAB_FLAGS}
    tags = sorted(payload["tags"], key=lambda entry: (-entry["series_count"], entry["tag"]))
    assert tags, "the tag row needs at least one tag to prove it filters"

    # The volume a card on page 1 can star, and the one the stored mark test uses.
    to_read_candidate = next(
        volume["canonical_series_id"]
        for volume in volumes
        if volume["issue_count"] > 0 and not volume["to_read"]
    )

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_VOLUMES": str(len(volumes)),
            "LONGBOX_TEST_ISSUES": str(payload["total_issues"]),
            "LONGBOX_TEST_READ": str(payload["total_read"]),
            "LONGBOX_TEST_FAVOURITES": str(counts["favourite"]),
            "LONGBOX_TEST_READING": str(counts["in_reading"]),
            "LONGBOX_TEST_TO_READ": str(counts["to_read"]),
            "LONGBOX_TEST_CAUGHT_UP": str(counts["caught_up"]),
            "LONGBOX_TEST_PARTIAL": str(counts["partial"]),
            "LONGBOX_TEST_FINISHED": str(counts["finished"]),
            "LONGBOX_TEST_LISTS": str(len(payload["lists"])),
            "LONGBOX_TEST_TAG": tags[0]["tag"],
            "LONGBOX_TEST_TAG_COUNT": str(tags[0]["series_count"]),
            "LONGBOX_TEST_TO_READ_ID": str(to_read_candidate),
        }
    )
    result = jsdom("src/library_gallery.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_caught_up_card_carries_the_series_next_release(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D229: the pill beside the year is the volume page's own date, read in batches.

    The gallery answers 125 cards in one response, so it must not ask the next-release
    question 125 times: `resolve()` is the volume page's own function and stays where it
    is, and the shelf's dates arrive from two set-based reads (the overrides, then the
    anchors). What is pinned here is that the batched answer IS the page's answer, card
    for card — a date and a source that agree with `resolve_next_release`, or the card
    would promise a date its own page contradicts.
    """
    payload = _gallery(client)
    volumes = payload["volumes"]
    assert volumes, "the shelf is empty"

    assert all("next_release" in volume for volume in volumes), (
        "a card with no next_release cannot draw the pill"
    )
    assert {volume["next_release"]["source"] for volume in volumes} <= {
        "none",
        "estimate",
        "override",
    }

    # The page's own answer, computed per volume the slow way: the owner's override if
    # there is one, else the estimate from the book's dates, else nothing at all.
    today = date.today()
    for volume in volumes:
        expected = resolve(
            db, volume["canonical_series_id"], volume["cv_volume_id"], today
        ).as_dict()
        assert volume["next_release"] == expected, volume["name"]

    # The pin needs a caught-up volume that a date can be drawn for, or it proves nothing.
    dated = [v for v in volumes if v["caught_up"] and v["next_release"]["date"]]
    assert dated, "no caught-up volume on the shelf has a next release to draw"
    # D123: the date is a statement beside the card, never a third fact — the derived
    # states are unchanged by it, and the pill cannot make a volume caught up.
    assert all(
        volume["caught_up"] is (volume["ongoing"] is True and 0 < volume["issue_count"] == volume["read_count"])
        for volume in volumes
    ), "a next-release date moved a card's caught_up flag"

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
        }
    )
    # Run the release assertions independently of the shelf interaction checks.
    result = jsdom("src/library_gallery.test.tsx", "-t", "D229", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_caught_up_tab_leads_with_the_nearest_next_release(
    client: httpx.Client,
) -> None:
    """D231: the Caught up tab sorts by the date the cards already carry.

    The owner asked for the tab to put "the comics that gonna come out this week first".
    The payload keeps D115's wall order — that is the order every other tab shows, and
    the frontend sorts only this tab — so what is pinned here is that the shelf can tell
    the two apart: two caught-up cards with different dates, arriving in an order that is
    not the answer. The jsdom spec checks the rendered order.
    """
    payload = _gallery(client)
    volumes = payload["volumes"]
    caught = [volume for volume in volumes if volume["caught_up"]]
    assert caught, "no caught-up volume to order"

    dated = [volume for volume in caught if volume["next_release"]["date"]]
    assert len({volume["next_release"]["date"] for volume in dated}) > 1, (
        "the caught-up cards carry no two dates to put in order"
    )

    # D231's order, stated in Python: the dates ascending, then the cards nothing dates.
    wall = [volume["next_release"]["date"] for volume in caught]
    ordered = sorted(volume["next_release"]["date"] for volume in dated) + [None] * (
        len(caught) - len(dated)
    )
    assert wall != ordered, (
        "the wall's caught-up order is already the answer; this pin would prove nothing"
    )

    # The counts are the flags, not the order: a caught-up card is counted once whatever
    # place it takes, and this block moves nothing else.
    counts = {flag: sum(1 for volume in volumes if volume[flag]) for flag in TAB_FLAGS}

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_CAUGHT_UP": str(counts["caught_up"]),
            "LONGBOX_TEST_READING": str(counts["in_reading"]),
        }
    )
    result = jsdom("src/library_gallery.test.tsx", "-t", "D231", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr
