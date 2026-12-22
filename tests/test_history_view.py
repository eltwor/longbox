"""D2 done-check: History is months of accordions, not a table of issues."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from datetime import date

import httpx
import psycopg
import pytest
from user_state import Snapshot, Touched, load, problems, restore

from support import jsdom, token as _token

SECRET = "d2-history-secret"

#: The month the done-check names, and the series it names a pill for.
NOVEMBER = date(2026, 11, 1)
BIG_SERIES = "52"


SERVER_SECRET = SECRET

#: The pill rules, replicated from frontend/src/lib/pills.ts (T31R), so the page
#: half's run and chip expectations derive from the payload's own numbers instead
#: of pins written against one month's data.
NUMBERED = re.compile(r"^[1-9]\d*$")
SORTABLE = re.compile(r"^[1-9]\d*(\.\d+)?$")
COLLAPSE_AT = 3
UNNUMBERED = "[nn]"


def display_number(number: str) -> str:
    """D189's display rule: the unnumbered placeholder prints as #1."""
    return "1" if number.strip().lower() == UNNUMBERED else number


def sort_numbers(numbers: list[str]) -> list[str]:
    """sortNumbers: countable numbers ascending, then the rest in arrival order."""
    unique = list(dict.fromkeys(numbers))
    sortable = sorted((value for value in unique if SORTABLE.match(value)), key=float)
    rest = [value for value in unique if not SORTABLE.match(value)]
    return sortable + rest


def collapse_runs(numbers: list[str]) -> list[tuple[list[str], bool]]:
    """collapseRuns: consecutive integers chain; COLLAPSE_AT or more folds to a pill."""
    runs: list[tuple[list[str], bool]] = []
    current: list[str] = []

    def close() -> None:
        nonlocal current
        if current:
            runs.append((current, len(current) >= COLLAPSE_AT))
            current = []

    for number in sort_numbers(numbers):
        if not NUMBERED.match(number):
            close()
            runs.append(([number], False))
            continue
        value = int(number)
        previous = int(current[-1]) if current and NUMBERED.match(current[-1]) else None
        if previous is not None and value == previous + 1:
            current.append(number)
        else:
            close()
            current = [number]
    close()
    return runs


def run_label(numbers: list[str]) -> str:
    """runLabel: `#24–#27` for a run, `#24` for one number, D189's display rule."""
    if len(numbers) == 1:
        return f"#{display_number(numbers[0])}"
    return f"#{display_number(numbers[0])}–#{display_number(numbers[-1])}"


def spanning_book(payload: dict) -> tuple[dict, dict, str]:
    """D188: the first edition group (newest month first) whose series interleave,
    and its first interleaved series — the block a run-split would break."""
    for entry in payload["months"]:
        for group in entry["groups"]:
            if group["kind"] != "edition":
                continue
            names = [issue["series_name"] for issue in group["issues"]]
            if len(set(names)) <= 1:
                continue
            positions: dict[str, list[int]] = {}
            for index, name in enumerate(names):
                positions.setdefault(name, []).append(index)
            series = next(
                (
                    name
                    for name, indexes in positions.items()
                    if indexes[-1] - indexes[0] + 1 != len(indexes)
                ),
                None,
            )
            if series is not None:
                return entry, group, series
    raise AssertionError("no month has a book whose reads interleave several series")


@pytest.fixture(scope="module")
def client(server: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=server, timeout=120.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        # The cookie arrives from the response, as a browser would keep it.
        assert _token(http), "the session response set no token"
        # The gate is live, so this proves the cookie works before anything else
        # depends on it.
        assert http.get("/history/months").status_code == 200
        yield http


def expected_months(db: psycopg.Connection) -> list[dict]:
    """The months and counts the page must show, straight from the read marks."""
    with db.cursor() as cur:
        cur.execute(
            """
            select date_trunc('month', r.read_at)::date as month, count(*)
            from user_issue_read r
            join canonical_issue ci on ci.id = r.canonical_issue_id
            group by 1 order by 1 desc
            """
        )
        return [{"month": row[0], "issues": row[1]} for row in cur.fetchall()]


#: D39 writes no user row, but the book-group fixture may own one book to make the
#: group the claim is about, and the cover test sets one book's jacket. Only the rows
#: this file opens are put back (D42), so an owner marking another book owned while
#: the file runs keeps their write.
TOUCHED = ("user_edition_owned", "edition_cover")


@pytest.fixture(scope="module", autouse=True)
def restore_user_state(db: psycopg.Connection) -> Iterator[Touched]:
    snapshots: dict[str, Snapshot] = {table: load(db, table) for table in TOUCHED}
    touched = Touched(TOUCHED)
    yield touched
    restore(db, snapshots, touched)
    assert problems(db, snapshots, touched) == [], (
        "the owned books this file wrote did not come back as they were"
    )


def book_group(
    db: psycopg.Connection, client: httpx.Client, touched: Touched
) -> tuple[str, int]:
    """The newest month whose reads group under a book, and that book's id."""

    def find() -> tuple[str, int] | None:
        with db.cursor() as cur:
            cur.execute(
                """
                select to_char(r.read_at, 'YYYY-MM') as month, g.group_id, count(*)
                from user_issue_read r
                join v_read_group g on g.canonical_issue_id = r.canonical_issue_id
                where g.group_kind = 'edition'
                group by 1, 2
                order by 1 desc, 3 desc
                limit 1
                """
            )
            row = cur.fetchone()
        return None if row is None else (row[0], row[1])

    found = find()
    if found is None:
        with db.cursor() as cur:
            cur.execute(
                """
                select ei.canonical_edition_id, count(*) as reads
                from user_issue_read r
                join edition_issue ei on ei.canonical_issue_id = r.canonical_issue_id
                where date_trunc('month', r.read_at) = (
                    select max(date_trunc('month', read_at)) from user_issue_read
                )
                group by 1 order by 2 desc limit 1
                """
            )
            book = cur.fetchone()
        assert book is not None, "no read is in any book, so there is nothing to group"
        touched.add("user_edition_owned", book[0])
        assert client.put(f"/editions/{book[0]}/owned").status_code == 200
        found = find()
        assert found is not None, "owning a book gave History no book group"
    month, book_id = found
    # The link's other half: the Editions page opens the book in its Owned panel,
    # which lists owned books. A book group reached only by read-via would render a
    # pane nothing could open, so it is owned for this run.
    touched.add("user_edition_owned", book_id)
    assert client.put(f"/editions/{book_id}/owned").status_code == 200
    return month, book_id


def test_the_aggregate_counts_every_month(client: httpx.Client, db: psycopg.Connection) -> None:
    months = expected_months(db)
    payload = client.get("/history/months").json()

    assert [entry["month"] for entry in payload["months"]] == [
        entry["month"].strftime("%Y-%m") for entry in months
    ], "months are newest first"
    assert payload["month_count"] == len(months)
    assert payload["total_issues"] == sum(entry["issues"] for entry in months)
    for entry, month in zip(payload["months"], months, strict=True):
        assert entry["issue_count"] == month["issues"]
        assert entry["group_count"] == len(entry["groups"])
        assert sum(group["issue_count"] for group in entry["groups"]) == entry["issue_count"]
        # Ordered by issue count descending, then by name: the month exists to be
        # looked through, not alphabetised.
        keys = [(-group["issue_count"], group["label"].lower()) for group in entry["groups"]]
        assert keys == sorted(keys)
        # Every group carries a face and a kind, and its issues are in reading
        # order rather than by the date they were read.
        for group in entry["groups"]:
            assert group["kind"] in {"volume", "edition"}
            # A face when ComicVine has one, and nothing rather than a broken
            # image when it does not: VolumeGroupRow draws initials then.
            if group["cover"] is not None:
                assert group["cover"].startswith("https://"), group["cover"]
            numbers = [issue["issue_number"] for issue in group["issues"]]
            countable = [float(number) for number in numbers if number.isdigit()]
            assert countable == sorted(countable)

    # The thumbnails the design asks for are actually there: all but a handful of
    # rows have cover art, so the initials fallback stays the exception. The
    # 2026-11-25 library.json re-import added reads on cover-less volumes, so the
    # handful is five now.
    groups = [group for entry in payload["months"] for group in entry["groups"]]
    covered = sum(1 for group in groups if group["cover"])
    assert covered >= len(groups) - 5, f"{len(groups) - covered} rows without a face"


def test_november_is_the_month_the_done_check_names(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    payload = client.get("/history/months").json()
    november = next(
        entry for entry in payload["months"] if entry["month"] == "2026-11"
    )
    # The count is whatever the live read marks say (105 at D13, more after the
    # 2026-11-25 library.json re-import), in far fewer rows: the page's claim.
    expected = next(
        entry for entry in expected_months(db) if entry["month"].strftime("%Y-%m") == "2026-11"
    )
    assert november["issue_count"] == expected["issues"]
    assert november["group_count"] < 25

    big = november["groups"][0]
    assert big["label"] == BIG_SERIES, "the biggest book of the month is not the 52 series"
    assert big["issue_count"] == 52
    numbers = [issue["issue_number"] for issue in big["issues"]]
    assert numbers == [str(index) for index in range(1, 53)], "not #1..#52 in order"


def test_a_group_row_knows_the_page_it_opens(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D39: a row says which page it opens, and says nothing when there is no page."""
    payload = client.get("/history/months").json()
    groups = [group for month in payload["months"] for group in month["groups"]]
    series = [g for g in groups if g["kind"] == "volume" and g["id"] > 0]
    unlisted = [g for g in groups if g["kind"] == "volume" and g["id"] < 0]
    books = [g for g in groups if g["kind"] == "edition"]
    assert series and books, "the live data no longer has series and book rows"

    with db.cursor() as cur:
        for group in series:
            cur.execute(
                "select cv_volume_id from canonical_series where id = %s", (group["id"],)
            )
            assert group["cv_volume_id"] == cur.fetchone()[0], (
                "a series group does not name its own volume"
            )
        for group in unlisted:
            # The key is the volume, negated: -4563 is ComicVine volume 4563.
            cur.execute(
                """
                select cvi.cv_volume_id
                from canonical_issue ci
                join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
                join v_read_group g on g.canonical_issue_id = ci.id
                where g.group_kind = 'volume' and g.group_id = %s
                order by ci.id
                limit 1
                """,
                (group["id"],),
            )
            assert group["cv_volume_id"] == cur.fetchone()[0], (
                f"{group['label']} does not name the volume its key holds"
            )
            assert group["cv_volume_id"] == -group["id"]
            assert (
                client.get(f"/volumes/{group['cv_volume_id']}/page").status_code == 200
            ), f"a {group['label']} row points at a page that does not answer"
    for group in books:
        assert group["cv_volume_id"] is None, "a book group was given a volume page"


def test_a_book_group_wears_the_editions_own_cover(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """A History row for a book wears the jacket set on the Editions page, not the
    first collected issue's cover (the D37 chain applied per group)."""
    month, book_id = book_group(db, client, restore_user_state)
    custom = "https://example.invalid/history-jacket.jpg"
    response = client.put(f"/editions/{book_id}/cover", json={"cover_url": custom})
    assert response.status_code == 200, response.text

    payload = client.get("/history/months").json()
    entry = next(m for m in payload["months"] if m["month"] == month)
    group = next(
        g for g in entry["groups"] if g["kind"] == "edition" and g["id"] == book_id
    )
    assert group["cover"] == custom, (
        f"the book group's face is {group['cover']!r}, not the edition's own jacket"
    )
    # The restore fixture runs at module end; clear now so the page-half test below
    # sees the book's own fallback cover, not this test's jacket.
    cleared = client.put(f"/editions/{book_id}/cover", json={"cover_url": None})
    assert cleared.status_code == 200, cleared.text
    assert next(
        g
        for m in client.get("/history/months").json()["months"]
        if m["month"] == month
        for g in m["groups"]
        if g["kind"] == "edition" and g["id"] == book_id
    )["cover"] != custom


def test_the_csv_is_a_file_with_no_plumbing_in_it(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    response = client.get("/history/export.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]

    lines = response.text.strip().splitlines()
    assert lines[0] == "month,read_on,series,issue,read_in"
    total = client.get("/history/months").json()["total_issues"]
    assert len(lines) - 1 == total, "the export has one row per read issue"
    # No ids, no sources, no sync vocabulary: an export is read outside the app.
    body = response.text.lower()
    for word in ("canonical", "comicvine", "crosswalk", "fetched_at", "gcd_"):
        assert word not in body, f"{word} leaked into the export"


def test_the_page_folds_months_into_accordions(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    payload = client.get("/history/months").json()
    # T31R: every page-half expectation derives from the payload itself — the
    # newest month is months[0] and its biggest group is groups[0] (the API orders
    # groups by issue count descending, then name). No month is named by hand: the
    # read marks move on, and the pins must move with them.
    newest = payload["months"][0]
    big = newest["groups"][0]
    numbers = [issue["issue_number"] for issue in big["issues"]]
    runs = collapse_runs(numbers)
    collapsed_labels = [run_label(run) for run, folded in runs if folded]
    open_chips = sum(len(run) for run, folded in runs if not folded)
    ordered = sort_numbers(numbers)
    by_number = {issue["issue_number"]: issue for issue in big["issues"]}
    # D39: the three rows the page half opens — a series, a book, and a ComicVine
    # volume no catalogue row answers for. D71 checks the one the owner reported by
    # hand (Robin, cv 4563) when any month still holds it, and any negative group
    # otherwise, so the assertion does not depend on a month's worth of reads lasting.
    # D72 pairs those volumes, after which no negative group is left at all: the row
    # is then a series group, and the page half checks that case instead.
    flat = [(entry, group) for entry in payload["months"] for group in entry["groups"]]
    unlisted_pair = next((pair for pair in flat if pair[1]["id"] == -4563), None)
    if unlisted_pair is None:
        unlisted_pair = next((pair for pair in flat if pair[1]["id"] < 0), None)
    book_month, book_id = book_group(db, client, restore_user_state)
    # D188: a book whose reads span several series, and interleave — the page half
    # proves the blocks group across the whole group and that a block's label links
    # to its volume. The month, book and series are all selected from the payload:
    # the first edition group (newest month first) whose series interleave.
    spanning_entry, spanning, block_series = spanning_book(payload)
    block_issues = [
        issue for issue in spanning["issues"] if issue["series_name"] == block_series
    ]
    block_numbers = [issue["issue_number"] for issue in block_issues]
    assert len(set(block_numbers)) == len(block_numbers), (
        "the selected series block repeats an issue number"
    )
    block_ordered = sort_numbers(block_numbers)
    block_volume = next(
        (
            issue["cv_volume_id"]
            for issue in block_issues
            if issue.get("cv_volume_id") is not None
        ),
        None,
    )
    assert block_volume is not None, "the selected series block names no volume"

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_TOTAL": str(payload["total_issues"]),
            "LONGBOX_TEST_MONTHS": str(payload["month_count"]),
            # D22: the two months the page half opens at once.
            "LONGBOX_TEST_NEWEST_MONTH": newest["month"],
            "LONGBOX_TEST_SECOND_MONTH": payload["months"][1]["month"],
            "LONGBOX_TEST_NEWEST_ISSUES": str(newest["issue_count"]),
            "LONGBOX_TEST_NEWEST_GROUPS": str(newest["group_count"]),
            # The newest month's biggest group, and the runs its numbers fold into.
            "LONGBOX_TEST_BIG_GROUP": big["label"],
            "LONGBOX_TEST_RUN_SIZE": str(big["issue_count"]),
            "LONGBOX_TEST_RUNS": json.dumps(collapsed_labels),
            "LONGBOX_TEST_OPEN_CHIPS": str(open_chips),
            "LONGBOX_TEST_FIRST_CHIP": display_number(ordered[0]),
            "LONGBOX_TEST_LAST_CHIP": display_number(ordered[-1]),
            "LONGBOX_TEST_READ_TITLE": f"Read {_read_day(by_number[ordered[0]]['read_at'])}",
            # D39: what each row's name opens.
            "LONGBOX_TEST_SERIES_GROUP": f"volume-{big['id']}",
            "LONGBOX_TEST_SERIES_VOLUME": str(big["cv_volume_id"]),
            # D71: empty when D72 has paired every unlisted volume, which is the
            # page half's signal to check the series row instead.
            "LONGBOX_TEST_NEGATIVE_GROUP": (
                f"volume-{unlisted_pair[1]['id']}" if unlisted_pair else ""
            ),
            "LONGBOX_TEST_NEGATIVE_VOLUME": (
                str(unlisted_pair[1]["cv_volume_id"]) if unlisted_pair else ""
            ),
            "LONGBOX_TEST_NEGATIVE_MONTH": (
                _month_title(unlisted_pair[0]["month"]) if unlisted_pair else ""
            ),
            "LONGBOX_TEST_BOOK_GROUP": f"edition-{book_id}",
            "LONGBOX_TEST_BOOK_ID": str(book_id),
            "LONGBOX_TEST_BOOK_MONTH": _month_title(book_month),
            # D188: the interleaved book, its month, one series' block and its volume.
            "LONGBOX_TEST_BLOCK_GROUP": f"edition-{spanning['id']}",
            "LONGBOX_TEST_BLOCK_MONTH": _month_title(spanning_entry["month"]),
            "LONGBOX_TEST_BLOCK_KEY": spanning_entry["month"],
            "LONGBOX_TEST_BLOCK_SERIES": block_series,
            "LONGBOX_TEST_BLOCK_VOLUME": str(block_volume),
            "LONGBOX_TEST_BLOCK_COUNT": str(len(block_ordered)),
            "LONGBOX_TEST_BLOCK_FIRST": display_number(block_ordered[0]),
            "LONGBOX_TEST_BLOCK_LAST": display_number(block_ordered[-1]),
        }
    )
    result = jsdom("src/history.test.tsx", env=env, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr


#: D201: the missing-cv claim computed straight from the tables, so the endpoint's
#: answer is measured against an independent reading of the same rows.
D201_MISSING_SQL = """
    select ci.id, i.cv_issue_id, i.issue_number, i.cv_volume_id,
           coalesce(
               nullif(v.name, ''),
               nullif(cs.name, ''),
               'CV volume ' || i.cv_volume_id
           ),
           r.read_at,
           not exists (
               select 1 from cv.issue_person p where p.cv_issue_id = i.cv_issue_id
           ),
           not exists (
               select 1 from cv.issue_character c where c.cv_issue_id = i.cv_issue_id
           )
    from user_issue_read r
    join canonical_issue ci on ci.id = r.canonical_issue_id
    join cv.issue i on i.cv_issue_id = ci.cv_issue_id
    left join cv.volume v on v.cv_volume_id = i.cv_volume_id
    left join canonical_series cs on cs.id = ci.canonical_series_id
    where not exists (
              select 1 from cv.issue_person p where p.cv_issue_id = i.cv_issue_id
          )
       or not exists (
              select 1 from cv.issue_character c where c.cv_issue_id = i.cv_issue_id
          )
    order by r.read_at desc, ci.id desc
"""


def missing_cv_expected(db: psycopg.Connection) -> list[tuple]:
    """The missing-cv rows the endpoint must answer with, from the tables directly."""
    with db.cursor() as cur:
        cur.execute(D201_MISSING_SQL)
        return cur.fetchall()


def test_d201_missing_cv_answers_exactly_the_read_issues_without_credit_rows(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D201: the list is the live claim, newest read first, count included."""
    payload = client.get("/reads/missing-cv").json()
    expected = missing_cv_expected(db)
    assert expected, "the live data no longer has a read issue missing credit rows"

    assert payload["count"] == len(payload["issues"]) == len(expected)
    assert [issue["canonical_issue_id"] for issue in payload["issues"]] == [
        row[0] for row in expected
    ], "not the same issues in the same order"
    read_ats = [issue["read_at"] for issue in payload["issues"]]
    assert read_ats == sorted(read_ats, reverse=True), "not newest read first"
    for issue, row in zip(payload["issues"], expected, strict=True):
        assert issue["cv_issue_id"] == row[1]
        assert issue["issue_number"] == row[2]
        assert issue["cv_volume_id"] == row[3]
        assert issue["volume_name"] == row[4]
        assert issue["read_at"] == row[5].isoformat()
        assert issue["missing_credits"] == row[6]
        assert issue["missing_characters"] == row[7]
        assert issue["missing_credits"] or issue["missing_characters"]


def test_d201_a_bare_read_issue_appears_and_a_credited_one_does_not(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D201: the two halves of the pin — absence is what makes an issue listed."""
    with db.cursor() as cur:
        cur.execute(
            """
            select ci.id, i.cv_issue_id
            from user_issue_read r
            join canonical_issue ci on ci.id = r.canonical_issue_id
            join cv.issue i on i.cv_issue_id = ci.cv_issue_id
            where not exists (
                select 1 from cv.issue_person p where p.cv_issue_id = i.cv_issue_id
            )
            order by r.read_at desc, ci.id desc limit 1
            """
        )
        bare = cur.fetchone()
        cur.execute(
            """
            select ci.id
            from user_issue_read r
            join canonical_issue ci on ci.id = r.canonical_issue_id
            join cv.issue i on i.cv_issue_id = ci.cv_issue_id
            where exists (
                      select 1 from cv.issue_person p where p.cv_issue_id = i.cv_issue_id
                  )
              and exists (
                      select 1 from cv.issue_character c where c.cv_issue_id = i.cv_issue_id
                  )
            limit 1
            """
        )
        credited = cur.fetchone()
    assert bare is not None, "no read issue is missing its person rows"
    assert credited is not None, "no read issue has both credit tables filled"

    payload = client.get("/reads/missing-cv").json()
    by_canonical = {issue["canonical_issue_id"]: issue for issue in payload["issues"]}
    entry = by_canonical.get(bare[0])
    assert entry is not None, "a read issue with no issue_person rows is not listed"
    assert entry["cv_issue_id"] == bare[1]
    assert entry["missing_credits"] is True
    assert credited[0] not in by_canonical, "a fully credited read issue is listed"


#: The month names the page prints, so a test can name what it is looking for.
MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def _month_title(value: str) -> str:
    """`2026-07` → `July 2026`, which is what the accordion's heading says."""
    year, month = (int(part) for part in value.split("-"))
    return f"{MONTH_NAMES[month - 1]} {year}"


def _read_day(value: str) -> str:
    """`2026-11-06` → `6 November 2026`, which is what the pill's title says."""
    year, month, day = (int(part) for part in value.split("-"))
    return f"{day} {MONTH_NAMES[month - 1]} {year}"
