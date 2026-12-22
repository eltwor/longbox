"""D24 done-check: every read can name its own issue, and find its series."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date

import httpx
import psycopg
import pytest

from longbox.canonical import link_series_from_cv
from longbox.comicvine.client import (
    ComicVineClient,
    ComicVineIssue,
    RecordedKeyedTransport,
    fetch_issue,
)
from longbox.comicvine.identify import (
    IssueSource,
    main,
    name_volumes,
    pending,
    plan_identify,
    run_identify,
    volumes_without_rows,
)
from longbox.comicvine.queue import VolumeMeta
from longbox.comicvine.store import store_issues

from support import jsdom, token as _token

SECRET = "d24-identify-secret"
MONTH = "2026-11"

#: The series and issues these tests make. The ComicVine ids are fake, and every row
#: this module writes can be found again by them.
SERIES_CV_ID = 999_000_777
SERIES_NAME = "Synthetic Quarterly"
#: A volume with no series at all: the owner's Robin and Detective Comics case.
UNLISTED_CV_ID = 999_000_778
UNLISTED_NAME = "Synthetic Unlisted"
ISSUE_ONE = 999_000_101
ISSUE_TWO = 999_000_102
ISSUE_THREE = 999_000_103
ISSUE_FOUR = 999_000_104
FAKE_ISSUES = (ISSUE_ONE, ISSUE_TWO, ISSUE_THREE, ISSUE_FOUR)


SERVER_SECRET = SECRET


COUNT_SQL = {
    "reads": "select count(*) from user_issue_read",
    "canonical_issues": "select count(*) from canonical_issue",
    "series": "select count(*) from canonical_series",
    "volumes": "select count(*) from cv.volume",
    "cv_issues": "select count(*) from cv.issue",
    "request_log": "select count(*) from cv.request_log",
}


def counts(db: psycopg.Connection) -> dict[str, int]:
    state: dict[str, int] = {}
    with db.cursor() as cur:
        for name, sql in COUNT_SQL.items():
            cur.execute(sql)
            state[name] = cur.fetchone()[0]
    return state


def wipe(db: psycopg.Connection) -> None:
    """Remove everything this module made, by its fake ids."""
    with db.cursor() as cur:
        cur.execute(
            "delete from notification_event where cv_volume_id in (%s, %s)",
            (SERIES_CV_ID, UNLISTED_CV_ID),
        )
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in "
            "(select id from canonical_issue where cv_issue_id = any(%s))",
            (list(FAKE_ISSUES),),
        )
        cur.execute(
            "delete from canonical_issue where cv_issue_id = any(%s)",
            (list(FAKE_ISSUES),),
        )
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s", (SERIES_CV_ID,)
        )
        cur.execute(
            "delete from cv.issue_status where cv_issue_id = any(%s)",
            (list(FAKE_ISSUES),),
        )
        cur.execute(
            "delete from cv.issue where cv_issue_id = any(%s)", (list(FAKE_ISSUES),)
        )
        cur.execute(
            "delete from cv.volume where cv_volume_id in (%s, %s)",
            (SERIES_CV_ID, UNLISTED_CV_ID),
        )
    db.commit()


@pytest.fixture(scope="module", autouse=True)
def synthetic_reads(db: psycopg.Connection) -> Iterator[dict[str, object]]:
    """Reads ComicVine can name and GCD never has: the owner's case, four ways."""
    wipe(db)
    before = counts(db)
    issues: dict[int, int] = {}
    with db.cursor() as cur:
        cur.execute(
            "insert into canonical_series (cv_volume_id, name) values (%s, %s) "
            "returning id",
            (SERIES_CV_ID, SERIES_NAME),
        )
        series_id = cur.fetchone()[0]
        cur.execute(
            "insert into cv.volume (cv_volume_id, name, cv_publisher_id, "
            "publisher_name, count_of_issues) values (%s, %s, 0, 'Synthetic', 3)",
            (UNLISTED_CV_ID, UNLISTED_NAME),
        )
        cur.execute(
            "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number, "
            "cover_date, store_date, issue_name, cover_url) "
            "values (%s, %s, '12', '1999-12-01', '1999-11-25', 'Unlisted one', %s)",
            (ISSUE_FOUR, UNLISTED_CV_ID, f"https://example.invalid/{ISSUE_FOUR}.jpg"),
        )
        for cv_issue_id, read_at in (
            (ISSUE_ONE, date(2026, 11, 18)),
            (ISSUE_TWO, date(2026, 11, 20)),
            (ISSUE_THREE, date(2026, 11, 22)),
            (ISSUE_FOUR, date(2026, 11, 24)),
        ):
            cur.execute(
                "insert into canonical_issue (cv_issue_id) values (%s) returning id",
                (cv_issue_id,),
            )
            issue_id = cur.fetchone()[0]
            cur.execute(
                "insert into user_issue_read (canonical_issue_id, read_at) values (%s, %s)",
                (issue_id, read_at),
            )
            issues[cv_issue_id] = issue_id
    db.commit()
    state: dict[str, object] = {"series": series_id, "issues": issues, "before": before}
    try:
        yield state
    finally:
        wipe(db)
        after = counts(db)
        assert after == before, f"the module left rows behind: {before} → {after}"


def page(
    cv_issue_id: int, number: str, name: str, volume_id: int = SERIES_CV_ID
) -> dict:
    """One `/issue/4000-Y/` page, in the shape the client parses."""
    return {
        "status_code": 1,
        "error": "OK",
        "results": {
            "id": cv_issue_id,
            "issue_number": number,
            "name": name,
            "cover_date": "2026-09-01",
            "store_date": "2026-08-25",
            "image": {"super_url": f"https://example.invalid/{cv_issue_id}.jpg"},
            "volume": {"id": volume_id},
        },
    }


def recorded(pages: dict[str, dict]) -> IssueSource:
    return IssueSource(ComicVineClient("recorded", transport=RecordedKeyedTransport(pages)))


def identify_one(
    db: psycopg.Connection,
    cv_issue_id: int,
    number: str,
    name: str = "An issue",
    volume_id: int = SERIES_CV_ID,
) -> None:
    """Give one fake read its row through a recorded page, once."""
    with db.cursor() as cur:
        cur.execute("select 1 from cv.issue where cv_issue_id = %s", (cv_issue_id,))
        if cur.fetchone() is not None:
            return
    target = next(
        (item for item in plan_identify(db) if item.cv_issue_id == cv_issue_id), None
    )
    assert target is not None, f"issue {cv_issue_id} was not planned"
    run_identify(
        db,
        recorded(
            {
                f"issue/4000-{cv_issue_id}": page(
                    cv_issue_id, number, name, volume_id
                )
            }
        ),
        [target],
    )


def history_group(client: httpx.Client, label: str) -> dict | None:
    payload = client.get("/history", params={"month": MONTH})
    assert payload.status_code == 200, payload.text
    for group in payload.json()["groups"]:
        if group["display_title"] == label or group["label"] == label:
            return group
    return None


def test_the_plan_is_the_reads_with_no_row_of_their_own(
    db: psycopg.Connection, synthetic_reads: dict
) -> None:
    targets = plan_identify(db)
    planned = {target.cv_issue_id for target in targets}
    assert {ISSUE_ONE, ISSUE_TWO, ISSUE_THREE} <= planned
    # The one with a row already is not a target: identifying it is done.
    assert ISSUE_FOUR not in planned
    assert pending(db) == len(targets)
    # Oldest read first: a bounded run fixes the part of the page most likely seen.
    read_at = [target.read_at for target in targets]
    assert read_at == sorted(read_at)


def test_the_dry_run_plans_and_writes_nothing(db: psycopg.Connection) -> None:
    """`--dry-run` prints the queue and stops: the issue it named still has no row."""
    assert main(["--dry-run"]) == 0
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.issue where cv_issue_id = %s", (ISSUE_THREE,)
        )
        assert cur.fetchone()[0] == 0


def test_one_recorded_page_names_the_read_and_its_series(
    db: psycopg.Connection, client: httpx.Client, synthetic_reads: dict
) -> None:
    source = recorded(
        {f"issue/4000-{ISSUE_ONE}": page(ISSUE_ONE, "7", "The quiet part")}
    )
    target = next(item for item in plan_identify(db) if item.cv_issue_id == ISSUE_ONE)
    totals = run_identify(db, source, [target])
    assert totals.identified == 1 and totals.linked == 1
    assert totals.failed == 0

    with db.cursor() as cur:
        cur.execute(
            "select issue_number, cover_date, store_date, issue_name, cover_url, "
            "cv_volume_id from cv.issue where cv_issue_id = %s",
            (ISSUE_ONE,),
        )
        number, cover_date, store_date, name, cover, volume = cur.fetchone()
        assert (number, cover_date, store_date, name) == (
            "7",
            "2026-09-01",
            "2026-08-25",
            "The quiet part",
        )
        assert cover.endswith(f"{ISSUE_ONE}.jpg")
        assert volume == SERIES_CV_ID
        cur.execute(
            "select canonical_series_id from canonical_issue where id = %s",
            (synthetic_reads["issues"][ISSUE_ONE],),
        )
        assert cur.fetchone()[0] == synthetic_reads["series"]

    # The read no longer needs identifying...
    assert ISSUE_ONE not in {item.cv_issue_id for item in plan_identify(db)}

    # ... and the page groups it under its series, showing its own number.
    group = history_group(client, SERIES_NAME)
    assert group is not None, "the read is not grouped under its series"
    numbers = [issue["issue_number"] for issue in group["issues"]]
    assert "7" in numbers
    ours = next(issue for issue in group["issues"] if issue["issue_number"] == "7")
    assert ours["read_at"] == "2026-11-18"
    assert all(number for number in numbers)


def test_a_volume_fetch_links_the_reads_it_lists(
    db: psycopg.Connection, synthetic_reads: dict
) -> None:
    with db.cursor() as cur:
        cur.execute(
            "select gcd_series_id from canonical_series where gcd_series_id is not null "
            "order by id limit 1"
        )
        gcd_series_id = cur.fetchone()[0]
    listed = ComicVineIssue(
        cv_issue_id=ISSUE_TWO,
        cv_volume_id=SERIES_CV_ID,
        issue_number="8",
        cover_date="2026-10-01",
        store_date="2026-09-25",
        issue_name="Second of two",
        cover_url=f"https://example.invalid/{ISSUE_TWO}.jpg",
    )
    store_issues(db, [listed], gcd_series_id)

    with db.cursor() as cur:
        cur.execute(
            "select issue_number from cv.issue where cv_issue_id = %s", (ISSUE_TWO,)
        )
        assert cur.fetchone()[0] == "8"
        cur.execute(
            "select canonical_series_id from canonical_issue where id = %s",
            (synthetic_reads["issues"][ISSUE_TWO],),
        )
        assert cur.fetchone()[0] == synthetic_reads["series"], (
            "a volume fetch did not link the read it listed"
        )
    assert ISSUE_TWO not in {item.cv_issue_id for item in plan_identify(db)}


def test_a_read_from_an_unlisted_volume_gets_its_own_named_row(
    client: httpx.Client, synthetic_reads: dict
) -> None:
    """The owner's Robin / Detective Comics case: no series, but still a name."""
    group = history_group(client, UNLISTED_NAME)
    assert group is not None, "the unlisted volume's read has no row of its own"
    assert group["kind"] == "volume"
    # Minus the volume, so it can never be mistaken for a canonical series id.
    assert group["id"] == -UNLISTED_CV_ID
    numbers = [issue["issue_number"] for issue in group["issues"]]
    assert "12" in numbers, numbers
    ours = next(issue for issue in group["issues"] if issue["issue_number"] == "12")
    assert ours["read_at"] == "2026-11-24"

    # The page's own key for that row is accepted by the read-via picker, so the
    # row is not a dead end just because its id is negative.
    options = client.get(
        "/history/read-via", params={"month": MONTH, "group": f"volume-{-UNLISTED_CV_ID}"}
    )
    assert options.status_code == 200, options.text
    assert options.json()["group"] == f"volume-{-UNLISTED_CV_ID}"


def test_nothing_is_invented_for_an_unknown_series(db: psycopg.Connection) -> None:
    """No series row, no crosswalk row: the volume is named, the series is not faked."""
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from canonical_series where cv_volume_id in (%s, %s)",
            (SERIES_CV_ID, UNLISTED_CV_ID),
        )
        assert cur.fetchone()[0] == 1, "a series row was invented for an unlisted volume"
        cur.execute("select name from cv.volume where cv_volume_id = %s", (UNLISTED_CV_ID,))
        assert cur.fetchone()[0] == UNLISTED_NAME


def test_the_crosswalk_is_never_touched(db: psycopg.Connection) -> None:
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from issue_crosswalk where cv_issue_id = any(%s)",
            (list(FAKE_ISSUES),),
        )
        assert cur.fetchone()[0] == 0, "a crosswalk row was invented for a CV-only issue"
        cur.execute(
            "select is_nullable from information_schema.columns "
            "where table_name = 'issue_crosswalk' and column_name = 'gcd_issue_id'"
        )
        assert cur.fetchone()[0] == "NO", "the crosswalk constraint was relaxed"
        # A canonical issue with no GCD twin is exactly what D13 made normal.
        cur.execute(
            "select count(*) from canonical_issue where cv_issue_id = any(%s) "
            "and gcd_issue_id is null",
            (list(FAKE_ISSUES),),
        )
        assert cur.fetchone()[0] == len(FAKE_ISSUES)


def test_the_link_only_fills_a_null(
    db: psycopg.Connection, synthetic_reads: dict
) -> None:
    """An issue that already has a series is not moved by a later link pass."""
    with db.cursor() as cur:
        cur.execute(
            "select canonical_series_id from canonical_issue where id = %s",
            (synthetic_reads["issues"][ISSUE_ONE],),
        )
        assert cur.fetchone()[0] == synthetic_reads["series"]
    assert link_series_from_cv(db, [ISSUE_ONE]) == 0


def test_a_replay_spends_no_budget(
    db: psycopg.Connection, synthetic_reads: dict
) -> None:
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        before = cur.fetchone()[0]
    transport = RecordedKeyedTransport(
        {f"issue/4000-{ISSUE_THREE}": page(ISSUE_THREE, "9", "Third of three")}
    )
    comic_vine = ComicVineClient("recorded", transport=transport)
    issue = fetch_issue(comic_vine, ISSUE_THREE)
    assert issue.issue_number == "9" and issue.cv_volume_id == SERIES_CV_ID
    assert transport.requested == [f"issue/4000-{ISSUE_THREE}"]
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == before


def test_the_namer_stores_the_volumes_it_is_given(
    db: psycopg.Connection, synthetic_reads: dict
) -> None:
    """The batched volume call, replayed: one call, and the row it writes."""

    class FakeVolumes:
        def __init__(self) -> None:
            self.asked: list[list[int]] = []

        def volumes_by_ids(self, ids):
            self.asked.append(list(ids))
            return [
                VolumeMeta(
                    cv_volume_id=UNLISTED_CV_ID,
                    name=UNLISTED_NAME,
                    cv_publisher_id=0,
                    publisher_name="",
                    count_of_issues=3,
                    last_issue_id=None,
                    date_last_updated=None,
                )
            ]

    source = FakeVolumes()
    with db.cursor() as cur:
        cur.execute("delete from cv.volume where cv_volume_id = %s", (UNLISTED_CV_ID,))
    db.commit()
    assert UNLISTED_CV_ID in volumes_without_rows(db, [ISSUE_FOUR])
    assert name_volumes(db, source, [UNLISTED_CV_ID]) == 1
    assert source.asked == [[UNLISTED_CV_ID]]
    with db.cursor() as cur:
        cur.execute("select name from cv.volume where cv_volume_id = %s", (UNLISTED_CV_ID,))
        assert cur.fetchone()[0] == UNLISTED_NAME
    assert UNLISTED_CV_ID not in volumes_without_rows(db, [ISSUE_FOUR])


def test_no_read_is_left_with_a_numberless_pill(
    client: httpx.Client, synthetic_reads: dict
) -> None:
    """The pin the owner's complaint reduces to: no read lacks a number."""
    fake = set(int(value) for value in synthetic_reads["issues"].values())
    payload = client.get("/history/months")
    assert payload.status_code == 200, payload.text
    blank = [
        (month["month"], group["label"], issue["canonical_issue_id"])
        for month in payload.json()["months"]
        for group in month["groups"]
        for issue in group["issues"]
        if not issue["issue_number"].strip()
        and issue["canonical_issue_id"] not in fake
    ]
    assert blank == [], f"reads with no issue number: {blank[:5]}"


def test_no_live_read_is_left_as_unknown_series(
    client: httpx.Client, synthetic_reads: dict
) -> None:
    """Every live read's row says which volume it came from, not "Unknown series"."""
    fake = set(int(value) for value in synthetic_reads["issues"].values())
    payload = client.get("/history/months")
    assert payload.status_code == 200, payload.text
    unnamed = [
        (month["month"], group["label"], group["issue_count"])
        for month in payload.json()["months"]
        for group in month["groups"]
        if group["label"] == "Unknown series"
        and any(
            issue["canonical_issue_id"] not in fake for issue in group["issues"]
        )
    ]
    assert unnamed == [], f"rows still called Unknown series: {unnamed}"


def test_the_page_shows_the_number_and_the_day_it_was_read(
    client: httpx.Client, db: psycopg.Connection, synthetic_reads: dict
) -> None:
    """jsdom against the same server: a series row and an unlisted-volume row."""
    # Every actionable read, so the month has no unknown row left: the rest would
    # otherwise sit in one. Two land in the series' group and two in the unlisted
    # volume's, and two chips never collapse into a run — so each number is its own
    # chip, which is what this test is about.
    identify_one(db, ISSUE_ONE, "7", "The quiet part")
    identify_one(db, ISSUE_TWO, "8", "Second of two")
    identify_one(db, ISSUE_THREE, "9", "Third of three", UNLISTED_CV_ID)

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_MONTH": MONTH,
            "LONGBOX_TEST_GROUP": SERIES_NAME,
            "LONGBOX_TEST_NUMBER": "7",
            "LONGBOX_TEST_READ_TITLE": "Read 18 November 2026",
            "LONGBOX_TEST_ISSUE": str(synthetic_reads["issues"][ISSUE_ONE]),
            "LONGBOX_TEST_VOLUME_GROUP": UNLISTED_NAME,
            "LONGBOX_TEST_VOLUME_NUMBER": "12",
            "LONGBOX_TEST_VOLUME_READ_TITLE": "Read 24 November 2026",
            "LONGBOX_TEST_VOLUME_ISSUE": str(synthetic_reads["issues"][ISSUE_FOUR]),
        }
    )
    result = jsdom("src/history_identify.test.tsx", env=env, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
