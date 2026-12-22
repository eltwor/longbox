"""D157: step 1's two groups — the shelf first, then ComicVine's catalogue."""

from __future__ import annotations


import httpx
import psycopg
import pytest

from support import ROOT
RECORDED = ROOT / "fixtures" / "comicvine" / "volume_search.json"

#: The one volume in the fixture that the copy's shelf holds, so it must be dropped.
ON_SHELF = 796
#: The fixture's own tail: twenty-two results, one of them on the shelf.
FIXTURE_IDS = list(range(900001, 900022))
UNKNOWN_ID = 999_999_999


SERVER_ENV = {"COMICVINE_API_KEY": None, "LONGBOX_CV_RECORDED": str(RECORDED)}


def request_log(conn: psycopg.Connection) -> tuple[int, int]:
    """The owner's row count and highest id — D103's shape for "did anything move"."""
    with conn.cursor() as cur:
        cur.execute("select count(*), coalesce(max(id), 0) from cv.request_log")
        row = cur.fetchone()
    return int(row[0]), int(row[1])


def any_list(server: str) -> int:
    lists = httpx.get(f"{server}/lists", timeout=30.0)
    assert lists.status_code == 200, lists.text
    rows = lists.json()
    if not rows:
        pytest.skip("the copy holds no reading list to ask about")
    return int(rows[0]["id"])


def test_d157_step_one_answers_the_shelf_then_the_catalogue(server, db):
    list_id = any_list(server)
    before = request_log(db)

    # The empty query: the shelf alone, and ComicVine is not asked. The recorder holds
    # exactly one page, so a call here would leave the term query below with nothing.
    plain = httpx.get(f"{server}/lists/{list_id}/candidates", timeout=30.0)
    assert plain.status_code == 200, plain.text
    body = plain.json()
    assert body["catalogue"] == [], body["catalogue"]
    assert body["shelf"], "the shelf group came back empty"
    shelf_ids = [row["cv_volume_id"] for row in body["shelf"]]
    assert ON_SHELF in shelf_ids, "the fixture's shelf row is not in cv.volume"
    assert request_log(db) == before, "an empty query spent a ComicVine call"

    # The term query: the shelf narrowed by the same name match it always had, plus one
    # search's worth of catalogue. Narrowing is the shelf's own job — the term does not
    # replace it, so the shelf rows stay local and stay cheap.
    found = httpx.get(
        f"{server}/lists/{list_id}/candidates", params={"q": "batman"}, timeout=30.0
    )
    assert found.status_code == 200, found.text
    searched = found.json()
    matched = [row["cv_volume_id"] for row in searched["shelf"]]
    assert set(matched) <= set(shelf_ids), "the term invented a shelf row"
    assert all("batman" in row["name"].lower() for row in searched["shelf"])

    catalogue = searched["catalogue"]
    assert len(catalogue) == 20, [row["cv_volume_id"] for row in catalogue]
    ids = [row["cv_volume_id"] for row in catalogue]
    # Twenty-two results, one of them on the shelf, capped at twenty: 796 is dropped
    # and so are the last two, in the search's own order.
    assert ON_SHELF not in ids
    assert ids == FIXTURE_IDS[:20], ids
    # The search's own order, first row to last: nothing is re-sorted here.
    assert catalogue[0]["start_year"] == 1999
    assert catalogue[-1]["start_year"] == 2028
    for row in catalogue:
        assert row["on_shelf"] is False
        assert row["name"].startswith("Batman Beyond")
        assert isinstance(row["start_year"], int)
        assert row["publisher"] == "DC Comics"
        assert row["issue_count"] is not None and row["issue_count"] >= 1
        assert row["cover_url"] == f"https://example.invalid/{row['cv_volume_id']}.jpg"

    assert request_log(db) == before, "the recorded search wrote a request_log row"

    # An unknown list is still a 404, on both halves of the answer.
    assert (
        httpx.get(f"{server}/lists/{UNKNOWN_ID}/candidates", timeout=30.0).status_code
        == 404
    )


def test_d157_the_catalogue_mapper_drops_drift_and_honours_the_cap():
    """The mapping is pure, so its shape rules are pinned without a network."""
    from longbox.api.library import catalogue_candidates

    payload = {
        "results": [
            {"id": 1, "name": "A"},
            {"id": "2", "name": "B", "publisher": "DC Comics"},
            {"id": 3, "name": "   "},  # no name: a shape drift, not a volume
            {"name": "no id"},  # no id: nothing local could address it
            "not a dict",
            {"id": 4, "name": "C", "publisher": {"id": 10, "name": "Marvel"}},
            {"id": 5, "name": "D", "image": {"small_url": "cover.jpg"}},
            {"id": 6, "name": "E", "image": "not an object"},
        ]
    }
    rows = catalogue_candidates(payload, {5}, limit=20)
    assert [row.cv_volume_id for row in rows] == [1, 2, 4, 6]
    assert rows[0].publisher is None
    assert rows[1].publisher == "DC Comics"
    assert rows[2].publisher == "Marvel"
    assert rows[3].cover_url is None
    assert all(row.on_shelf is False for row in rows)

    assert len(catalogue_candidates(payload, set(), limit=2)) == 2
    assert catalogue_candidates({"results": "nope"}, set()) == []
