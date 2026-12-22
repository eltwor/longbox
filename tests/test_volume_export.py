"""One volume as Obsidian frontmatter: the owner's six-key template."""

from __future__ import annotations

import os
from datetime import date, timedelta

import httpx
import psycopg
import pytest
import yaml

from longbox.api.volumes import ONGOING_WINDOW_DAYS, series_type
from longbox.obsidian import KEY_ORDER, render_frontmatter

from support import jsdom

# 52 (2006): owned, enriched, 52 stored issues, all of them read.
VOLUME = 18053
# A volume that is not in the catalogue at all.
UNKNOWN_VOLUME = 999_999_999

FENCE = "---" + chr(10)


SERVER_DEADLINE = 30.0


def digest(conn: psycopg.Connection, table: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by t::text), '')) from {table} t"
        )
        return cur.fetchone()


def log_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


def parse_block(block: str) -> dict:
    """Read the fenced region, which is what an Obsidian note's header is."""

    assert block.startswith(FENCE), block[:8]
    inner = block[len(FENCE):]
    assert inner.endswith(FENCE), block[-8:]
    return yaml.safe_load(inner[: -len(FENCE)])


def test_volume_export_pins_the_key_set_and_the_filled_values(
    server: str, db: psycopg.Connection
) -> None:
    log_before = log_count(db)
    reads_before = digest(db, "user_issue_read")

    response = httpx.get(f"{server}/volumes/{VOLUME}/export", timeout=60.0)
    assert response.status_code == 200
    payload = response.json()

    # --- The exact key set: the owner's template, in his order ---------------
    parsed = parse_block(payload["yaml"])
    assert list(parsed) == list(KEY_ORDER)
    assert list(KEY_ORDER) == [
        "title",
        "cover",
        "status",
        "rating",
        "tags",
        "app_url",
    ]
    assert payload["yaml"].count("---") == 2
    # The same keys, flat, so the page can render a summary without parsing.
    assert list(payload["fields"]) == list(KEY_ORDER)

    # The keys Longbox does not fill are present and empty, not omitted — a
    # missing line is one the owner would have to type back into every note.
    for mine in ("status", "rating", "tags"):
        assert parsed[mine] is None, mine
        assert f"\n{mine}: null\n" in payload["yaml"], mine

    # --- The three values Longbox fills --------------------------------------
    assert parsed["title"] == "52"
    # The cover is a ComicVine jpg.
    assert parsed["cover"].startswith("https://comicvine.gamespot.com/")
    assert parsed["cover"].endswith(".jpg")
    # The app address, as the hash router writes it.
    assert parsed["app_url"].endswith(f"/#/volumes/{VOLUME}")
    assert payload["fields"]["app_url"] == parsed["app_url"]

    # --- Unknown volume ------------------------------------------------------
    assert (
        httpx.get(f"{server}/volumes/{UNKNOWN_VOLUME}/export", timeout=30.0).status_code
        == 404
    )

    # Serving the export spends no ComicVine budget and moves no read mark.
    assert log_count(db) == log_before
    assert digest(db, "user_issue_read") == reads_before


def test_frontmatter_quoting_survives_a_colon_and_a_quote() -> None:
    """A title with `: ` or a quote stays one string, not a nested mapping."""

    values = {
        "title": 'Batman: The Brave and the Bold, "The Man Who Owned Superman!"',
        "cover": None,
        "app_url": "https://longbox.example.com/#/volumes/25544",
    }
    parsed = parse_block(render_frontmatter(values))
    assert parsed["title"] == values["title"]
    assert parsed["cover"] is None
    assert parsed["app_url"] == values["app_url"]
    # Unknown is `null`, never an empty string, so the shape of the block does
    # not change volume to volume.
    assert "cover: null" in render_frontmatter(values)
    # Every key the owner's template names is printed even when this call omits it —
    # the block is the template, not the subset a caller happened to fill.
    block = render_frontmatter(values)
    for key in ("status", "rating", "tags"):
        assert f"\n{key}: null" in block, key
    # A key outside the owner's schema is refused, not silently dropped.
    with pytest.raises(ValueError):
        render_frontmatter({**values, "finished_date": None})


def test_the_ongoing_window_is_the_edge_it_claims() -> None:
    # `today` is passed in, not defaulted to the wall clock: the edge is a fact
    # about the function, and a test that leans on the real date passes only on
    # the day it was written (it failed the day after, one day past the window).
    today = date(2026, 11, 24)
    assert series_type(None, today) is None
    assert series_type(today, today) == "ongoing"
    assert series_type(today - timedelta(days=ONGOING_WINDOW_DAYS), today) == "ongoing"
    assert (
        series_type(today - timedelta(days=ONGOING_WINDOW_DAYS + 1), today)
        == "completed"
    )
    # A future on-sale date is ongoing, not a negative number of days.
    assert series_type(today + timedelta(days=30), today) == "ongoing"


def test_export_in_the_volume_view(server: str, db: psycopg.Connection) -> None:
    log_before = log_count(db)
    reads_before = digest(db, "user_issue_read")

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": server,
            "LONGBOX_TEST_VOLUME": str(VOLUME),
            "LONGBOX_TEST_VOLUME_NAME": "52",
        }
    )
    result = jsdom("src/export.test.tsx", env=env, timeout=300)
    for line in result.stdout.splitlines():
        if "REQUESTS" in line:
            print(line.strip())
    assert result.returncode == 0, result.stdout + result.stderr

    assert log_count(db) == log_before
    assert digest(db, "user_issue_read") == reads_before
