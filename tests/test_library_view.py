from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from longbox.api.app import app

from support import FRONTEND


@pytest.fixture(scope="module")
def library_payload():
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL is not set")
    with TestClient(app) as client:
        response = client.get("/library")
    assert response.status_code == 200
    return response.json()


def db_read_marks(issue_ids: list[int]) -> set[int]:
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute(
            "select canonical_issue_id from user_issue_read "
            "where canonical_issue_id = any(%s)",
            (issue_ids,),
        )
        return {row[0] for row in cur.fetchall()}


def test_library_lists_the_shelf_not_the_read_subset(library_payload) -> None:
    issues = library_payload["issues"]
    # Every canonical issue, crosswalk or not (D13) — so the count is read from
    # the table rather than pinned: the 2026-11-25 library.json re-import took it
    # from 4,597 to 4,607, and the next import will move it again.
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute("select count(*) from canonical_issue")
        shelf_rows = cur.fetchone()[0]
        # D74: the series list is every canonical series — `SERIES_SQL` has no filter —
        # so the number is the table's, not yesterday's. It was pinned at 110; D72's
        # volume-level matching created three more series, and the next run will create
        # more still.
        cur.execute("select count(*) from canonical_series")
        series_rows = cur.fetchone()[0]
    assert len(issues) == shelf_rows
    assert len(library_payload["series"]) == series_rows
    # The page must show every shelf row, and the read marks it shows must be
    # exactly the read marks the database holds for those rows. A pinned count
    # only breaks when the shelf is read from, which is normal use.
    shown = {issue["canonical_issue_id"] for issue in issues if issue["read"]}
    assert shown, "the shelf has read marks; the page shows none"
    assert shown == db_read_marks([issue["canonical_issue_id"] for issue in issues])
    assert all(issue["series_name"] for issue in library_payload["issues"])
    assert all(
        "cover_url" in issue and "title" in issue for issue in library_payload["issues"]
    )


def test_unlinked_series_have_names_and_zero_or_more_issues(library_payload) -> None:
    """A series with no GCD side still prints a name, and the flag is the table's."""
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL is not set")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute(
            "select coalesce(nullif(cs.name, ''), nullif(cv.name, ''),"
            "                'CV volume ' || cs.cv_volume_id) as name"
            " from canonical_series cs"
            " left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id"
            " where cs.gcd_series_id is null"
        )
        expected = {row[0] for row in cur.fetchall()}
    unlinked = [series for series in library_payload["series"] if not series["linked"]]
    assert {series["name"] for series in unlinked} == expected
    assert all(series["name"].strip() for series in unlinked)


def test_both_payloads_are_sorted_by_the_last_read() -> None:
    """D115: the wall opens on what the reader read last, not on the alphabet."""
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL is not set")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute(
            """
            select cs.id,
                   coalesce(nullif(cs.name, ''), nullif(cv.name, ''),
                            'CV volume ' || cs.cv_volume_id) as name,
                   (
                       select max(r.read_at)
                       from canonical_issue ci
                       join user_issue_read r on r.canonical_issue_id = ci.id
                       where ci.canonical_series_id = cs.id
                   ) as last_read
            from canonical_series cs
            left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id
            """
        )
        rows = cur.fetchall()
    expected = [
        row[0]
        for row in sorted(
            rows,
            # `last_read desc nulls last, name, id`, stated in Python so the pin is
            # not a copy of the query's own text.
            key=lambda row: (
                row[2] is None,
                -row[2].toordinal() if row[2] is not None else 0,
                row[1],
                row[0],
            ),
        )
    ]
    assert len(expected) == len(rows)
    assert any(row[2] is not None for row in rows), "nothing on the shelf is read"

    with TestClient(app) as client:
        gallery = client.get("/library/gallery")
        library = client.get("/library")
    assert gallery.status_code == 200
    assert library.status_code == 200
    gallery_ids = [card["canonical_series_id"] for card in gallery.json()["volumes"]]
    series_ids = [row["canonical_series_id"] for row in library.json()["series"]]
    assert gallery_ids == expected
    assert series_ids == expected
    # And the payload carries the key itself, so a client can sort without a guess.
    first_read = next(card for card in gallery.json()["volumes"] if card["last_read"])
    assert first_read["last_read"] == max(
        row[2].isoformat() for row in rows if row[2] is not None
    )


def test_the_rendered_page_is_the_gallery_and_not_a_table(
    library_payload, tmp_path: Path
) -> None:
    """D3's claim, at the markup level and without a server."""
    binary = (
        FRONTEND / "node_modules" / ".bin" / ("tsx.cmd" if os.name == "nt" else "tsx")
    )
    if not binary.exists():
        pytest.skip("frontend dependencies are not installed; run npm install")

    payload = tmp_path / "library.json"
    payload.write_text(json.dumps(library_payload), encoding="utf-8")
    command = [str(binary), "render.tsx", str(payload)]
    if os.name == "nt":
        command = ["cmd.exe", "/c", *command]
    result = subprocess.run(
        command,
        cwd=FRONTEND,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    rendered = result.stdout

    assert 'data-view-panel="library"' in rendered
    # The page is a gallery: no table, and not one row per issue or per series.
    assert "<table" not in rendered
    assert "data-issue-row=" not in rendered
    assert "data-series-row=" not in rendered
    assert "data-volume-card=" not in rendered, "the cards need the API, not the prop"
    # The eight tabs are there before any data arrives, so the page has a shape
    # while it loads.
    for name in (
        "All",
        "Favourites",
        "Reading",
        "To read",
        "Caught up",
        "Partial",
        "Finished",
        "Lists",
    ):
        assert f">{name}" in rendered, f"the {name} tab is missing"


# ---------------------------------------------------------------------------
# D123: the shelf states what ComicVine has and we do not.
# ---------------------------------------------------------------------------


def test_d123_every_card_carries_comicvines_count_and_the_difference() -> None:
    """`cv_count_of_issues` and `new_issues`, against the database's own arithmetic."""
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL is not set")
    with TestClient(app) as client:
        gallery = client.get("/library/gallery").json()
    volumes = gallery["volumes"]
    assert volumes, "the shelf is empty"

    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute(
            "select cs.cv_volume_id,"
            "       (select count_of_issues from cv.volume v"
            "         where v.cv_volume_id = cs.cv_volume_id),"
            "       (select count(*) from cv.issue i"
            "         where i.cv_volume_id = cs.cv_volume_id)"
            " from canonical_series cs"
        )
        truth = {row[0]: (row[1], row[2]) for row in cur.fetchall()}

    for volume in volumes:
        assert "cv_count_of_issues" in volume and "new_issues" in volume
        cv_count, stored = truth[volume["cv_volume_id"]]
        assert volume["cv_count_of_issues"] == cv_count, volume["name"]
        assert volume["new_issues"] == max(0, (cv_count or 0) - stored), volume["name"]
        # The marker is a count of what a fetch would add, never a negative number
        # and never more than ComicVine claims to have.
        assert 0 <= volume["new_issues"] <= (cv_count or 0)
