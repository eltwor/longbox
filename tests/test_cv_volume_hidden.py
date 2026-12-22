"""D218: a wrong ComicVine volume is ignored as a volume, everywhere it surfaces.

The owner's report (2026-12-09): the four "52" paperbacks — canonical_issue
3343442-3343445, cv_issue 235426/235696/235932/236001, all from cv_volume 35601 —
sit on Pending under "Issues without a GCD match", and "Remove from shelf" cannot
move them because `user_series_hidden` keys on `canonical_series_id`, which all four
rows leave NULL. So the flag this module pins keys on the CV volume: one row drops
every issue of that volume out of the surfaces that offer or pull it, and the
volume page still answers so the owner can put it back.

What stays: a read issue in a hidden volume is still a read issue. Section 3 of
Pending ("Read, with no cast or credits") and History are untouched by design —
hiding a series never erased what had already been read (D4b, D205), and this is
the same rule one level down.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator

import httpx
import psycopg
import pytest
from support import database_url, jsdom

SECRET = "d218-cv-volume-hidden"

#: The volume whose issues Pending lists: a catalogue row (for Discover), a shelf row
#: (for the Library's card and the reading-list candidates) and a series, exactly the
#: shape the owner's 35601 has *except* the series link — its issue below has
#: `canonical_series_id` NULL, which is what made the series hide useless.
CV_VOLUME = 993_960
CV_VOLUME_NAME = "Synthetic Ignored Quarterly"
CV_VOLUME_YEAR = 2027
CV_PUBLISHER = 993_900_401
CV_ISSUE = 993_960_001
CV_ISSUE_NUMBER = "1"

#: Its own volume, untouched by the Pending test above: the volume page's menu toggle
#: starts from a visible volume every time this module runs.
TOGGLE_VOLUME = 993_961
TOGGLE_VOLUME_NAME = "Synthetic Toggle Quarterly"
TOGGLE_ISSUE = 993_961_001

#: D220's control: a ComicVine id nothing on the shelf carries — no series row, no
#: catalogue row, no issue, no volume. One ignored row for it may not change a single
#: surface, and on the shipped D218 predicate it emptied all of them.
UNRELATED_VOLUME = 993_955

HIDDEN_TABLES = (
    "user_cv_volume_hidden",
    "user_issue_read",
    "user_reading_list",
)


def seed(conn: psycopg.Connection) -> None:
    """Two CV volumes, one CV-only issue each, and the list the candidates read."""
    with conn.cursor() as cur:
        for cv_volume_id, name, cv_issue_id, number in (
            (CV_VOLUME, CV_VOLUME_NAME, CV_ISSUE, CV_ISSUE_NUMBER),
            (TOGGLE_VOLUME, TOGGLE_VOLUME_NAME, TOGGLE_ISSUE, "2"),
        ):
            cur.execute(
                "insert into cv.volume"
                " (cv_volume_id, name, cv_publisher_id, publisher_name, count_of_issues)"
                " values (%s, %s, %s, %s, 1)",
                (cv_volume_id, name, CV_PUBLISHER, CV_VOLUME_NAME + " House"),
            )
            cur.execute(
                "insert into cv.catalog_volume"
                " (cv_volume_id, name, publisher_name, start_year, count_of_issues)"
                " values (%s, %s, %s, %s, 1)",
                (cv_volume_id, name, CV_VOLUME_NAME + " House", CV_VOLUME_YEAR),
            )
            cur.execute(
                "insert into canonical_series (cv_volume_id, name) values (%s, %s)",
                (cv_volume_id, name),
            )
            cur.execute(
                "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number)"
                " values (%s, %s, %s)",
                (cv_issue_id, cv_volume_id, number),
            )
        # The 35601 shape: a canonical row with a CV issue and no series and no GCD
        # identity at all, which is why no series-keyed flag could ever name it.
        cur.execute(
            "insert into canonical_issue (cv_issue_id, canonical_series_id, gcd_issue_id)"
            " values (%s, NULL, NULL) returning id",
            (CV_ISSUE,),
        )
        issue_id = cur.fetchone()[0]
        # Read, so the same row also answers section 3 — the list hiding must not touch.
        cur.execute(
            "insert into user_issue_read (canonical_issue_id, read_at)"
            " values (%s, '2026-12-01')",
            (issue_id,),
        )
    conn.commit()


def cleanup(conn: psycopg.Connection) -> None:
    """Take the fixture back out, hidden flag included."""
    volumes = [CV_VOLUME, TOGGLE_VOLUME]
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_cv_volume_hidden where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in"
            " (select id from canonical_issue where cv_issue_id = any(%s))",
            ([CV_ISSUE, TOGGLE_ISSUE],),
        )
        cur.execute(
            "delete from user_reading_list where name like 'D218%' or name like 'D220%'",
        )
        cur.execute(
            "delete from canonical_issue where cv_issue_id = any(%s)",
            ([CV_ISSUE, TOGGLE_ISSUE],),
        )
        cur.execute(
            "delete from canonical_series where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute("delete from cv.issue where cv_volume_id = any(%s)", (volumes,))
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = any(%s)", (volumes,)
        )
        cur.execute("delete from cv.volume where cv_volume_id = any(%s)", (volumes,))
    conn.commit()


@pytest.fixture(scope="module")
def db() -> Iterator[psycopg.Connection]:
    with psycopg.connect(database_url()) as conn:
        cleanup(conn)
        seed(conn)
        try:
            yield conn
        finally:
            cleanup(conn)


#: The conftest's own server fixture reads this to turn the gate on.
SERVER_SECRET = SECRET


def request_log_mark(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        return cur.fetchone()[0]


def spent_since(conn: psycopg.Connection, mark: int) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            "select endpoint from cv.request_log where id > %s order by id", (mark,)
        )
        return [row[0] for row in cur.fetchall()]


def canonical_issue_id(conn: psycopg.Connection, cv_issue_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where cv_issue_id = %s", (cv_issue_id,)
        )
        row = cur.fetchone()
    assert row is not None, f"cv issue {cv_issue_id} has no canonical row"
    return int(row[0])


def gallery_card(client: httpx.Client, series_name: str) -> dict | None:
    payload = client.get("/library/gallery").json()
    return next(
        (card for card in payload["volumes"] if card["name"] == series_name), None
    )


def gallery_volume_ids(client: httpx.Client) -> list[int]:
    """Every card on the wall, in the order it is drawn."""
    payload = client.get("/library/gallery").json()
    return [card["cv_volume_id"] for card in payload["volumes"]]


def discovery_volume(client: httpx.Client, name: str) -> tuple[dict | None, int]:
    """The catalogue row for the hidden volume, and the total the same filter states."""
    payload = client.get(
        "/discovery/volumes", params={"q": name, "page_size": 100}
    ).json()
    found = next(
        (item for item in payload["items"] if item["cv_volume_id"] == CV_VOLUME), None
    )
    return found, int(payload["total"])


def test_hiding_a_cv_volume_takes_it_off_every_list_that_offers_it(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """Five surfaces, one flag: Pending's two lists, the Library, candidates, Discover."""
    mark = request_log_mark(db)
    issue_id = canonical_issue_id(db, CV_ISSUE)
    list_id = client.post("/lists", json={"name": "D218 hidden volume"}).json()["id"]

    # --- visible: every surface names the volume or its issue -------------------
    pending = client.get("/pending").json()
    assert issue_id in {
        item["canonical_issue_id"] for item in pending["cv_only_issues"]
    }, "the CV-only issue is not on Pending to begin with"
    listed = next(
        item for item in pending["cv_only_issues"] if item["canonical_issue_id"] == issue_id
    )
    # D218: the row carries the volume the ignore action writes, or the page cannot
    # offer the action at all.
    assert listed["cv_volume_id"] == CV_VOLUME
    assert CV_VOLUME in {
        item["cv_volume_id"] for item in pending["cv_only_volumes"]
    }, "the volume is not in Pending's volumes section to begin with"
    assert gallery_card(client, CV_VOLUME_NAME) is not None, "no Library card"
    shelf = client.get(f"/lists/{list_id}/candidates").json()["shelf"]
    assert CV_VOLUME in {item["cv_volume_id"] for item in shelf}, "not a candidate"
    found, total = discovery_volume(client, CV_VOLUME_NAME)
    assert found is not None, "Discover does not list the volume"

    # --- the owner's own report and the action it asks for ----------------------
    hidden = client.post(f"/cv-volumes/{CV_VOLUME}/hide")
    assert hidden.status_code == 200, hidden.text
    assert hidden.json() == {"cv_volume_id": CV_VOLUME, "hidden": True}
    # Idempotent: a second press is not an error either.
    assert client.post(f"/cv-volumes/{CV_VOLUME}/hide").json() == {
        "cv_volume_id": CV_VOLUME,
        "hidden": True,
    }

    pending = client.get("/pending").json()
    assert issue_id not in {
        item["canonical_issue_id"] for item in pending["cv_only_issues"]
    }, "a hidden CV volume's issue is still listed as GCD-less"
    assert CV_VOLUME not in {
        item["cv_volume_id"] for item in pending["cv_only_volumes"]
    }, "a hidden CV volume is still listed under volumes without a match"
    assert gallery_card(client, CV_VOLUME_NAME) is None, "the card is still on the Library"
    shelf = client.get(f"/lists/{list_id}/candidates").json()["shelf"]
    assert CV_VOLUME not in {
        item["cv_volume_id"] for item in shelf
    }, "a hidden volume is still offered to a reading list"
    after, after_total = discovery_volume(client, CV_VOLUME_NAME)
    assert after is None, "Discover still lists a hidden volume"
    assert after_total == total - 1, "Discover's total did not follow its rows"

    # The volume page still answers, and says so: that is the way back.
    page = client.get(f"/volumes/{CV_VOLUME}/page")
    assert page.status_code == 200
    assert page.json()["header"]["cv_volume_hidden"] is True
    assert client.get(f"/cv-volumes/{CV_VOLUME}/hide").json() == {
        "cv_volume_id": CV_VOLUME,
        "hidden": True,
    }

    # --- a read issue in a hidden volume is still a read issue ------------------
    missing = {item["canonical_issue_id"] for item in pending["read_issues_missing_data"]}
    assert issue_id in missing, "hiding a volume erased what had already been read"

    # --- unhidden: everything comes back ---------------------------------------
    restored = client.delete(f"/cv-volumes/{CV_VOLUME}/hide")
    assert restored.status_code == 200
    assert restored.json() == {"cv_volume_id": CV_VOLUME, "hidden": False}
    assert client.delete(f"/cv-volumes/{CV_VOLUME}/hide").json() == {
        "cv_volume_id": CV_VOLUME,
        "hidden": False,
    }
    pending = client.get("/pending").json()
    assert issue_id in {
        item["canonical_issue_id"] for item in pending["cv_only_issues"]
    }
    assert CV_VOLUME in {item["cv_volume_id"] for item in pending["cv_only_volumes"]}
    assert gallery_card(client, CV_VOLUME_NAME) is not None
    assert CV_VOLUME in {
        item["cv_volume_id"] for item in client.get(f"/lists/{list_id}/candidates").json()["shelf"]
    }
    found, back_total = discovery_volume(client, CV_VOLUME_NAME)
    assert found is not None and back_total == total

    # Nothing here can spend: five reads of local tables and two flag writes.
    assert not spent_since(db, mark), "the CV-volume hide route called ComicVine"


def test_an_ignored_volume_nothing_carries_leaves_the_gallery_alone(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D220: one row in the flag table is one volume gone, not the whole wall.

    Live Neon, 2026-12-09 19:34 UTC: the first row (cv 35601) landed and
    `/library/gallery` has answered 0 volumes / 0 issues ever since, while `/library`
    still lists 151 series and 7,056 issues. The shipped predicate emitted
    `h.cv_volume_id = cv_volume_id`; the unqualified right-hand name binds to the flag
    table itself, so it read `h.cv_volume_id = h.cv_volume_id` — true for every row, so
    `not exists` was false the moment the table held anything. The copy holds no rows,
    which is why every D218 pin above was satisfied by an empty table.
    """
    mark = request_log_mark(db)
    shelf = gallery_volume_ids(client)
    assert shelf, "the copy's shelf has no cards to compare against"
    issue_id = canonical_issue_id(db, CV_ISSUE)
    list_id = client.post("/lists", json={"name": "D220 unrelated row"}).json()["id"]

    with db.cursor() as cur:
        cur.execute(
            "insert into user_cv_volume_hidden (cv_volume_id) values (%s)",
            (UNRELATED_VOLUME,),
        )
    db.commit()
    try:
        # --- the wall the live page lost ---------------------------------------
        assert gallery_volume_ids(client) == shelf, (
            "one ignored volume emptied the gallery: the predicate is not correlated"
        )
        assert client.get("/library/gallery").json()["total_issues"] > 0

        # --- and one row does not empty the other three surfaces either --------
        pending = client.get("/pending").json()
        assert issue_id in {
            item["canonical_issue_id"] for item in pending["cv_only_issues"]
        }, "one ignored volume emptied Pending's CV-only list"
        assert CV_VOLUME in {
            item["cv_volume_id"] for item in pending["cv_only_volumes"]
        }, "one ignored volume emptied Pending's volumes list"
        assert CV_VOLUME in {
            item["cv_volume_id"]
            for item in client.get(f"/lists/{list_id}/candidates").json()["shelf"]
        }, "one ignored volume emptied the reading-list candidates"
        found, total = discovery_volume(client, CV_VOLUME_NAME)
        assert found is not None and total > 0, "one ignored volume emptied Discover"

        # --- the volume the page *does* carry takes exactly its own card -------
        with db.cursor() as cur:
            cur.execute(
                "insert into user_cv_volume_hidden (cv_volume_id) values (%s)",
                (CV_VOLUME,),
            )
        db.commit()
        assert gallery_volume_ids(client) == [
            volume for volume in shelf if volume != CV_VOLUME
        ], "ignoring one volume took a card it does not own"
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from user_cv_volume_hidden where cv_volume_id = any(%s)",
                ([UNRELATED_VOLUME, CV_VOLUME],),
            )
        db.commit()

    assert gallery_volume_ids(client) == shelf, "the flag came out and the card did not"
    assert not spent_since(db, mark), "the gallery read spent ComicVine budget"


def test_the_catalogue_group_never_offers_a_hidden_volume() -> None:
    """D157's second group is a ComicVine reply, so the filter is pure — no call."""
    from longbox.api.library import catalogue_candidates

    payload = {
        "results": [
            {"id": 5, "name": "On the shelf", "count_of_issues": 6},
            {"id": CV_VOLUME, "name": "A wrong pull", "count_of_issues": 4},
            {"id": 7, "name": "A real volume", "count_of_issues": 12},
        ]
    }
    offered = {row.cv_volume_id for row in catalogue_candidates(payload, {5}, hidden={CV_VOLUME})}
    assert offered == {7}, "a hidden CV volume is still offered as addable"
    # An unshown set means "nothing hidden", so the older call sites are unchanged.
    assert len(catalogue_candidates(payload, {5})) == 2


def test_the_predicate_correlates_on_the_outer_table() -> None:
    """D220: the exclusion names the outer column, so it cannot compare the table to itself.

    Pure, so this needs no database: the string is the whole rule, and the shape that
    broke live is the one with a bare column on the right-hand side.
    """
    from longbox.api import discovery, library, pending
    from longbox.api.cv_volume_hidden import not_hidden

    assert not_hidden("flags", "cv_volume_id") == (
        "not exists (select 1 from user_cv_volume_hidden h"
        " where h.cv_volume_id = flags.cv_volume_id)"
    ), "the predicate stopped correlating on the alias it is handed"

    # Every shipped query that consults the flag: the right-hand side of the
    # correlation carries a table, which is the only way this predicate stays a filter
    # rather than a constant. A new call site with a bare column fails here.
    shipped = {
        "GALLERY_SQL": library.GALLERY_SQL,
        "CANDIDATES_SQL": library.CANDIDATES_SQL,
        "CV_ONLY_VOLUMES_SQL": pending.CV_ONLY_VOLUMES_SQL,
        "CV_ONLY_ISSUES_SQL": pending.CV_ONLY_ISSUES_SQL,
        "VOLUMES_SQL": discovery.VOLUMES_SQL,
        "TOTAL_SQL": discovery.TOTAL_SQL,
        "ONGOING_TOTAL_SQL": discovery.ONGOING_TOTAL_SQL,
    }
    for name, sql in shipped.items():
        correlated = re.findall(r"h\.cv_volume_id = ([\w.]+)", sql)
        assert correlated, f"{name} never consults the flag"
        assert all("." in reference for reference in correlated), (
            f"{name} correlates the flag against a bare column: {correlated}"
        )


def test_an_unknown_volume_is_a_404(client: httpx.Client) -> None:
    missing = 999_999_998
    assert client.get(f"/cv-volumes/{missing}/hide").status_code == 404
    assert client.post(f"/cv-volumes/{missing}/hide").status_code == 404
    assert client.delete(f"/cv-volumes/{missing}/hide").status_code == 404


def test_the_routes_are_behind_the_session_gate(server: str) -> None:
    """M27: bare, all three answer 401 and nothing else."""
    with httpx.Client(base_url=server, timeout=30.0) as anonymous:
        for method, path in (
            ("GET", f"/cv-volumes/{CV_VOLUME}/hide"),
            ("POST", f"/cv-volumes/{CV_VOLUME}/hide"),
            ("DELETE", f"/cv-volumes/{CV_VOLUME}/hide"),
        ):
            refused = anonymous.request(method, path)
            assert refused.status_code == 401, f"{method} {path}: {refused.text}"
            assert refused.json() == {"detail": "session token required"}


def test_the_page_half_ignores_a_row_and_flips_the_volume_toggle(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """jsdom mounts `#/pending` and the volume page against this uvicorn."""
    issue_id = canonical_issue_id(db, CV_ISSUE)
    token = ""
    for cookie in client.cookies.jar:
        if cookie.name == "longbox_session":
            token = str(cookie.value)
    assert token, "the session response set no token"

    mark = request_log_mark(db)
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": token,
            "LONGBOX_TEST_IGNORED_VOLUME": str(CV_VOLUME),
            "LONGBOX_TEST_IGNORED_ISSUE": str(issue_id),
            "LONGBOX_TEST_TOGGLE_VOLUME": str(TOGGLE_VOLUME),
            "LONGBOX_TEST_TOGGLE_NAME": TOGGLE_VOLUME_NAME,
        }
    )
    result = jsdom("src/cv_volume_hidden.test.tsx", env=env, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr

    # What the browser half wrote: the Pending row ignored its volume (and the row
    # left), and the volume page's toggle set its own flag and put it back.
    with db.cursor() as cur:
        cur.execute(
            "select cv_volume_id from user_cv_volume_hidden where cv_volume_id = any(%s)",
            ([CV_VOLUME, TOGGLE_VOLUME],),
        )
        assert [row[0] for row in cur.fetchall()] == [CV_VOLUME], (
            "the page half did not leave exactly the volume its row ignored hidden"
        )
    assert not spent_since(db, mark), "the recorded pass wrote a request row"
