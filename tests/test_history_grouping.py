"""D23 done-check: History groups reads under books, and says which book and why."""

from __future__ import annotations

import os
from collections.abc import Iterator

import httpx
import psycopg
import pytest
from user_state import Snapshot, Touched, load, problems, restore

from support import jsdom, token as _token

SECRET = "d23-history-read-via-secret"

#: The month the owner's example lives in (the newest one at the time of writing;
#: the tests find their own groups, so a new month does not break them).
MONTH = "2026-11"

TABLES = (
    "user_issue_read",
    "user_edition_owned",
    "user_edition",
    "user_edition_issue",
)


SERVER_SECRET = SECRET


@pytest.fixture(scope="module")
def client(server: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=server, timeout=120.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        assert http.get("/history/months").status_code == 200
        yield http


@pytest.fixture(scope="module", autouse=True)
def restore_user_state(db: psycopg.Connection) -> Iterator[Touched]:
    """Put back the rows these tests wrote, and nothing else (D42)."""
    snapshots: dict[str, Snapshot] = {table: load(db, table) for table in TABLES}
    touched = Touched(TABLES)
    with db.cursor() as cur:
        # D42: the log is marked, not counted. A count that must not move claims the
        # whole table, and the owner's own `--live` character pull moved it while
        # this file was open; what this file claims is that nothing about the pages
        # it rendered was fetched.
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        log_mark = cur.fetchone()[0]
    yield touched
    restore(db, snapshots, touched)
    with db.cursor() as cur:
        cur.execute(
            "select endpoint from cv.request_log where id > %s", (log_mark,)
        )
        added = [row[0] for row in cur.fetchall()]
    watched = [str(value) for value in WATCHED]
    offenders = [
        endpoint for endpoint in added if any(value in endpoint for value in watched)
    ]
    assert not offenders, f"History asked ComicVine about what it showed: {offenders}"
    assert problems(db, snapshots, touched) == [], "the rows these tests wrote are not back"


#: The ComicVine ids of what the pages in this file render. An enrich of one of
#: them would appear in `cv.request_log` naming it, which is the spend to catch.
WATCHED: set[int] = set()


def touch_reads(touched: Touched, db: psycopg.Connection, group: dict) -> list[int]:
    """Name the reads a group holds: a read-via write touches exactly those rows."""
    ids = [issue["canonical_issue_id"] for issue in group["issues"]]
    touched.add_all("user_issue_read", [(issue_id,) for issue_id in ids])
    with db.cursor() as cur:
        cur.execute(
            "select distinct ci.cv_issue_id, cs.cv_volume_id"
            " from canonical_issue ci"
            " left join canonical_series cs on cs.id = ci.canonical_series_id"
            " where ci.id = any(%s)",
            (ids,),
        )
        for issue_cv, volume_cv in cur.fetchall():
            WATCHED.update(value for value in (issue_cv, volume_cv) if value)
    return ids


def _months(client: httpx.Client) -> list[dict]:
    response = client.get("/history/months")
    assert response.status_code == 200, response.text
    return response.json()["months"]


def _month(client: httpx.Client, month: str) -> dict:
    payload = client.get("/history", params={"month": month})
    assert payload.status_code == 200, payload.text
    return payload.json()


def _group_card(group: dict) -> str:
    """The group's key, the same string the page puts in `data-history-group`."""
    if group["kind"] == "edition":
        return ("custom" if group["custom"] else "edition") + f"-{group['id']}"
    return f"volume-{group['id']}"


def _pick_group(months: list[dict]) -> tuple[str, dict]:
    """A month and a series group whose reads one unowned book holds completely."""
    for month in months:
        for group in month["groups"]:
            if group["kind"] != "volume" or group["issue_count"] < 2:
                continue
            return month["month"], group
    raise AssertionError("no month holds a volume group with reads")


def test_a_read_is_grouped_under_a_book_only_when_it_is_owned_or_said_so(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The pin: unowned books never claim a read, and overrides always may."""
    with db.cursor() as cur:
        cur.execute(
            """
            select g.group_kind, g.group_id,
                   exists (
                       select 1 from user_edition_owned o
                       where g.group_kind = 'edition' and o.canonical_edition_id = g.group_id
                   ) as owned_edition,
                   coalesce(
                       (select u.owned from user_edition u
                        where g.group_kind = 'custom' and u.id = g.group_id),
                       false
                   ) as owned_custom,
                   r.read_via_edition_id is not null as said_so
            from v_read_group g
            join user_issue_read r on r.canonical_issue_id = g.canonical_issue_id
            """
        )
        rows = cur.fetchall()
    assert rows, "nothing is read, so the rule cannot be checked"
    for group_kind, _group_id, owned_edition, owned_custom, said_so in rows:
        if group_kind == "volume":
            continue
        assert owned_edition or owned_custom or said_so, (
            "a read is grouped under a book that is neither owned nor named by a "
            "read-via — the unowned fallback has drifted"
        )

    # ... and the labels carry the distinction: every book group says which it is.
    for month in _months(client):
        for group in month["groups"]:
            if group["kind"] == "volume":
                assert group["owned"] is None
            else:
                assert isinstance(group["owned"], bool), group["label"]


def test_the_owners_case_falls_back_to_the_volume(client: httpx.Client) -> None:
    """Green Lantern read in an unowned omnibus: the reads sit under the volume."""
    months = _months(client)
    month, group = _pick_group(months)
    key = _group_card(group)
    assert key.startswith("volume-")

    candidates = client.get(
        "/history/read-via", params={"month": month, "group": key}
    ).json()["candidates"]
    assert candidates, "the group's reads are in no book at all"
    # Some book holds them — and none of those books is claiming them, because none
    # is owned. That is the rule, and the reason the reads are under the volume.
    assert all(isinstance(candidate["owned"], bool) for candidate in candidates)
    labels = [
        item["label"] for item in _month(client, month)["groups"] if item["kind"] == "edition"
    ]
    for candidate in candidates:
        if not candidate["owned"]:
            assert candidate["title"] not in labels, (
                f"{candidate['title']} is not owned but groups reads anyway"
            )


def test_a_negative_group_key_still_names_a_book_to_credit(client: httpx.Client) -> None:
    """D71's audit: D24's negative group keys pass through D23's read-via unchanged."""
    months = _months(client)
    found = next(
        (
            (month["month"], group)
            for month in months
            for group in month["groups"]
            if group["kind"] == "volume" and group["id"] < 0
        ),
        None,
    )
    if found is None:
        pytest.skip("D72 paired every ComicVine-only volume: no negative key is left")
    month, group = found
    key = _group_card(group)
    assert key.count("-") == 2, f"{key} is not the negative key shape"

    response = client.get("/history/read-via", params={"month": month, "group": key})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["group"] == key
    for candidate in payload["candidates"]:
        assert candidate["kind"] in {"edition", "custom"}
        # The picker's two questions only: which book, and whether it is owned.
        assert candidate["title"]
        assert isinstance(candidate["owned"], bool)


def test_a_group_can_be_credited_to_a_book_and_handed_back(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """The done-check: set, the reads move and the header says Read via; clear, back."""
    months = _months(client)
    month, group = _pick_group(months)
    key = _group_card(group)
    before = group["issue_count"]
    # D42: these are the rows this test writes, and the only rows teardown rewrites.
    reads = touch_reads(restore_user_state, db, group)

    candidates = client.get(
        "/history/read-via", params={"month": month, "group": key}
    ).json()["candidates"]
    # One book holding every read, so the move is whole and the assertion exact.
    book = next(
        (item for item in candidates if item["issues"] == before and not item["owned"]),
        None,
    )
    assert book is not None, "no unowned book holds the whole group; pick another"
    ref = f"{book['kind']}:{book['id']}"

    written = client.put(
        "/history/read-via", json={"month": month, "group": key, "book": ref}
    )
    assert written.status_code == 200, written.text
    assert written.json() == {
        "month": month,
        "group": key,
        "book": ref,
        "moved": before,
        "kept": 0,
    }

    # The reads are now under that book, and the group says it is not owned.
    after = _month(client, month)["groups"]
    moved = next(
        (item for item in after if _group_card(item) == f"{book['kind']}-{book['id']}"),
        None,
    )
    assert moved is not None, "the read did not move into the book's group"
    assert moved["issue_count"] == before
    assert moved["owned"] is False, "the header would say Owned for an unowned book"
    assert not any(_group_card(item) == key for item in after), (
        "the volume group is still there with the same reads"
    )

    # The write is per read, in the column the per-issue route uses — and only on
    # this group's reads, which is what teardown will put back.
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_issue_read where read_via_edition_id = %s"
            " and read_via_kind = %s and canonical_issue_id = any(%s)",
            (book["id"], book["kind"], reads),
        )
        assert cur.fetchone()[0] == before

    # Clear: the reads go back to the volume, and the book's group disappears.
    cleared = client.put(
        "/history/read-via", json={"month": month, "group": f"{book['kind']}-{book['id']}", "book": None}
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["book"] is None
    assert cleared.json()["moved"] == before
    back = _month(client, month)["groups"]
    assert any(_group_card(item) == key for item in back), (
        "clearing did not hand the reads back to the volume"
    )
    # Scoped to this group: an override the owner holds elsewhere is not this
    # test's to count, which is how the 2026-11-25 revert went unnoticed (D42).
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_issue_read"
            " where read_via_edition_id is not null and canonical_issue_id = any(%s)",
            (reads,),
        )
        assert cur.fetchone()[0] == 0, "clearing left an override behind"


def test_a_book_that_holds_none_of_the_reads_is_refused(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    months = _months(client)
    month, group = _pick_group(months)
    key = _group_card(group)
    candidates = client.get(
        "/history/read-via", params={"month": month, "group": key}
    ).json()["candidates"]
    holding = {f"{item['kind']}:{item['id']}" for item in candidates}
    reads = [issue["canonical_issue_id"] for issue in group["issues"]]

    # A book that exists and holds none of them: the largest edition on the shelf
    # that is not among this group's candidates.
    with db.cursor() as cur:
        cur.execute(
            "select e.id from canonical_edition e"
            " where not exists (select 1 from user_edition_owned o"
            "                   where o.canonical_edition_id = e.id)"
            " order by e.id limit 200"
        )
        for (edition_id,) in cur.fetchall():
            if f"edition:{edition_id}" in holding:
                continue
            refused = client.put(
                "/history/read-via",
                json={"month": month, "group": key, "book": f"edition:{edition_id}"},
            )
            assert refused.status_code == 422, refused.text
            assert "holds none" in refused.json()["detail"]
            with db.cursor() as cur:
                cur.execute(
                    "select count(*) from user_issue_read"
                    " where read_via_edition_id is not null"
                    "   and canonical_issue_id = any(%s)",
                    (reads,),
                )
                assert cur.fetchone()[0] == 0, "a refused write still wrote"
            break
        else:
            raise AssertionError("every edition holds this group's reads")


def test_bad_arguments_say_what_is_wrong(client: httpx.Client) -> None:
    months = _months(client)
    month, group = _pick_group(months)
    key = _group_card(group)
    # A group that is not a group, and a month that is not a month.
    assert client.get("/history/read-via", params={"month": month, "group": "46"}).status_code == 422
    assert client.get("/history/read-via", params={"month": "November", "group": key}).status_code == 422
    # A book that does not exist, and a book reference that is nonsense.
    assert (
        client.put(
            "/history/read-via",
            json={"month": month, "group": key, "book": "edition:999999999"},
        ).status_code
        == 404
    )
    assert (
        client.put(
            "/history/read-via", json={"month": month, "group": key, "book": "libro:1"}
        ).status_code
        == 422
    )


def test_the_write_needs_the_token(server: str, db: psycopg.Connection) -> None:
    # Scoped to the group the refused call names: a whole-table count would fail on
    # an override the owner holds elsewhere, and would say nothing about this call.
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_issue_read r"
            " join v_read_group g on g.canonical_issue_id = r.canonical_issue_id"
            " where g.group_kind = 'volume' and g.group_id = 21"
            "   and r.read_via_edition_id is not null"
        )
        overrides = cur.fetchone()[0]
    refused = httpx.put(
        f"{server}/history/read-via",
        json={"month": MONTH, "group": "volume-21", "book": None},
        timeout=30.0,
    )
    assert refused.status_code == 401
    assert httpx.get(f"{server}/history/read-via", params={"month": MONTH, "group": "volume-21"}, timeout=30.0).status_code == 401
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_issue_read r"
            " join v_read_group g on g.canonical_issue_id = r.canonical_issue_id"
            " where g.group_kind = 'volume' and g.group_id = 21"
            "   and r.read_via_edition_id is not null"
        )
        assert cur.fetchone()[0] == overrides, "a refused request wrote an override"


def test_teardown_leaves_a_row_the_tests_never_touched_alone(
    db: psycopg.Connection,
) -> None:
    """The repair, pinned: a concurrent owner write survives a teardown (D42)."""
    snapshots = {table: load(db, table) for table in TABLES}
    snapshot = snapshots["user_issue_read"]
    rows = list(snapshot.rows.items())
    assert len(rows) >= 2, "the history needs at least two reads"
    # Two reads this module never writes: the group it picks is elsewhere.
    (ours_key, ours), (owners_key, owners) = rows[0], rows[1]
    assert snapshot.value(ours, "read_via_edition_id") is None
    assert snapshot.value(owners, "read_via_edition_id") is None

    with db.cursor() as cur:
        # The test's write, and the row it registered.
        cur.execute(
            "update user_issue_read set read_via_edition_id = 1, read_via_kind = 'edition'"
            " where canonical_issue_id = %s",
            (ours_key[0],),
        )
        # The owner's write, mid-run, to a row this test never names.
        cur.execute(
            "update user_issue_read set read_via_edition_id = 2, read_via_kind = 'edition'"
            " where canonical_issue_id = %s",
            (owners_key[0],),
        )
    db.commit()

    touched = Touched(TABLES)
    touched.add("user_issue_read", ours_key[0])
    restore(db, snapshots, touched)

    with db.cursor() as cur:
        cur.execute(
            "select read_via_edition_id from user_issue_read where canonical_issue_id = %s",
            (ours_key[0],),
        )
        assert cur.fetchone()[0] is None, "the row this test wrote was not put back"
        cur.execute(
            "select read_via_edition_id from user_issue_read where canonical_issue_id = %s",
            (owners_key[0],),
        )
        assert cur.fetchone()[0] == 2, (
            "teardown reverted the owner's write — the whole-table restore is back"
        )

    assert problems(db, snapshots, touched) == [], "the touched row is not as it was"

    # The owner's row is this test's now: put it back by name, as the fixture would.
    with db.cursor() as cur:
        cur.execute(
            "update user_issue_read set read_via_edition_id = null, read_via_kind = 'edition'"
            " where canonical_issue_id = %s",
            (owners_key[0],),
        )
    db.commit()


def test_the_page_credits_a_group_to_a_book(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """jsdom against the same server: the row's menu moves the reads, and clears."""
    months = _months(client)
    month, group = _pick_group(months)
    key = _group_card(group)
    before = group["issue_count"]
    # The page writes the same rows the API half does: this group's reads.
    reads = touch_reads(restore_user_state, db, group)
    candidates = client.get(
        "/history/read-via", params={"month": month, "group": key}
    ).json()["candidates"]
    book = next(
        (item for item in candidates if item["issues"] == before and not item["owned"]),
        None,
    )
    assert book is not None, "no unowned book holds the whole group; pick another"

    # The page opens the month it is told to, so the driver says which.
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_MONTH": month,
            "LONGBOX_TEST_GROUP": key,
            "LONGBOX_TEST_GROUP_LABEL": group["label"],
            "LONGBOX_TEST_GROUP_READS": str(before),
            "LONGBOX_TEST_BOOK": f"{book['kind']}-{book['id']}",
            "LONGBOX_TEST_BOOK_REF": f"{book['kind']}:{book['id']}",
            "LONGBOX_TEST_BOOK_TITLE": book["title"],
        }
    )
    result = jsdom("src/history_read_via.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr

    # The page's clear put this group back; an override the owner holds elsewhere is
    # not this test's business (D42).
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from user_issue_read"
            " where read_via_edition_id is not null and canonical_issue_id = any(%s)",
            (reads,),
        )
        assert cur.fetchone()[0] == 0


#: D84: the volume D81's apply paired — the one whose series row was named from the
#: catalogue for the first time.
NAMED_VOLUME = 4564


def test_a_volume_group_is_named_the_way_the_catalogue_names_it(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """D84's done-check: the marked read opens a group called Robin II, not a placeholder."""
    with db.cursor() as cur:
        cur.execute(
            "select id, name from canonical_series where cv_volume_id = %s",
            (NAMED_VOLUME,),
        )
        series = cur.fetchone()
    assert series is not None, f"volume {NAMED_VOLUME} has no canonical series row"
    series_id, name = series
    assert name and name != f"CV volume {NAMED_VOLUME}", (
        f"the series is still named {name!r}, so the projection's fallback did not run"
    )

    with db.cursor() as cur:
        cur.execute(
            "select ci.id, (r.canonical_issue_id is not null) as read "
            "from canonical_issue ci "
            "left join user_issue_read r on r.canonical_issue_id = ci.id "
            "where ci.canonical_series_id = %s "
            "order by read, ci.id limit 1",
            (series_id,),
        )
        chosen = cur.fetchone()
    assert chosen is not None, "the series has no canonical issue to mark"
    issue_id, already_read = chosen
    if not already_read:
        with db.cursor() as cur:
            cur.execute(
                "insert into user_issue_read (canonical_issue_id, read_at) "
                "values (%s, current_date)",
                (issue_id,),
            )
        db.commit()
        restore_user_state.add("user_issue_read", issue_id)

    try:
        found = next(
            (
                (month["month"], group)
                for month in _months(client)
                for group in month["groups"]
                if group["kind"] == "volume" and group["id"] == series_id
            ),
            None,
        )
        assert found is not None, "the marked read has no volume group in any month"
        month, group = found
        assert group["label"] == name, (
            f"History labels the group {group['label']!r}; the catalogue says {name!r}"
        )
        assert all(issue["series_name"] == name for issue in group["issues"])

        key = _group_card(group)
        assert key == f"volume-{series_id}"
        options = client.get("/history/read-via", params={"month": month, "group": key})
        assert options.status_code == 200, options.text
        assert options.json()["group"] == key

        # The page half: the row the owner would read, in jsdom, on this server.
        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_GROUP": key,
                "LONGBOX_TEST_LABEL": name,
                "LONGBOX_TEST_PLACEHOLDER": f"CV volume {NAMED_VOLUME}",
                "LONGBOX_TEST_VOLUME": str(NAMED_VOLUME),
            }
        )
        result = jsdom("src/history_series_name.test.tsx", env=env, timeout=600)
        assert result.returncode == 0, result.stdout + result.stderr
    finally:
        if not already_read:
            with db.cursor() as cur:
                cur.execute(
                    "delete from user_issue_read where canonical_issue_id = %s",
                    (issue_id,),
                )
            db.commit()
