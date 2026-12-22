"""D61 done-check: the accordions open their rows, the underline slides."""

from __future__ import annotations

import os
import shutil
import subprocess

import httpx
import psycopg

from support import FRONTEND, token as _token

SECRET = "d61-accordion-tabs-secret"


SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": None}


def request_log_mark(db: psycopg.Connection) -> int:
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return int(cur.fetchone()[0])


def vitest(client: httpx.Client, files: list[str]) -> subprocess.CompletedProcess:
    binary = shutil.which("node")
    assert binary, "node is not installed"
    runner = FRONTEND / "node_modules" / "vitest" / "vitest.mjs"
    assert runner.exists(), "frontend dependencies are not installed; run npm install"
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
        }
    )
    return subprocess.run(
        [binary, str(runner), "run", *files],
        cwd=FRONTEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )


def test_the_accordion_and_the_underline_hold_their_beats(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The done-check, on fake clocks: rows at base, the fade past sixty, the slide."""
    mark = request_log_mark(db)
    result = vitest(client, ["src/accordion_tabs.test.tsx"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "13 passed" in result.stdout, result.stdout
    # Opening a month is not a source call.
    assert request_log_mark(db) == mark, "opening an accordion spent the ComicVine budget"


def test_the_surfaces_still_work_inside_the_real_page(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The page-level half: the kitchen's tabs, collapse and volume rows over this server."""
    mark = request_log_mark(db)
    result = vitest(client, ["src/kitchen.test.tsx"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert request_log_mark(db) == mark, "a page view spent the ComicVine budget"
