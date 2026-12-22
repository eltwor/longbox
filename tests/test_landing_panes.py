"""D62 done-check: the jumps land, the panes move, the jobs say how far."""

from __future__ import annotations

import os
import shutil
import subprocess

import httpx
import psycopg

from support import FRONTEND, token as _token

SECRET = "d62-landing-panes-secret"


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


def test_the_landing_the_panes_and_the_jobs_hold_their_beats(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The done-check, on fake clocks: the landing, the panes, the chip, the track."""
    mark = request_log_mark(db)
    result = vitest(client, ["src/landing_panes.test.tsx"])
    assert result.returncode == 0, result.stdout + result.stderr
    # D89 added five: the Jump group's own threshold, on a 57-issue scroller.
    # D132 added one: the pending pane waits 150ms to dim, then brightens on arrival.
    # D162 and D170 each added tests of their own without moving this count; 21 is what
    # the file runs today.
    assert "21 passed" in result.stdout, result.stdout
    # Jumping around a scroller is not a source call.
    assert request_log_mark(db) == mark, "a jump spent the ComicVine budget"


def test_the_surfaces_still_work_inside_the_real_page(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The page-level half: the same primitives inside the real page over this server."""
    mark = request_log_mark(db)
    result = vitest(client, ["src/kitchen.test.tsx"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert request_log_mark(db) == mark, "a page view spent the ComicVine budget"


def test_the_header_folds_its_nav_into_a_hamburger_below_the_breakpoint(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D104: the shell's nav at both widths, against the real page over this server."""
    mark = request_log_mark(db)
    result = vitest(client, ["src/nav_menu.test.tsx"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "10 passed" in result.stdout, result.stdout
    assert request_log_mark(db) == mark, "opening the nav drawer spent the ComicVine budget"
