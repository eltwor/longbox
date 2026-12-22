"""D60 done-check: the panels leave, and focus comes back."""

from __future__ import annotations

import os
import shutil
import subprocess

import httpx
import psycopg

from support import FRONTEND, token as _token

SECRET = "d60-popover-motion-secret"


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


def test_the_panels_leave_and_focus_comes_back(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The done-check, on fake clocks: twenty cycles, no stuck overlay, focus restored."""
    mark = request_log_mark(db)
    result = vitest(client, ["src/presence_motion.test.tsx"])
    assert result.returncode == 0, result.stdout + result.stderr
    # D162's portal and D113's shifted-panel recipes added the two tests this count had
    # not caught up with; 14 is what the file runs today.
    assert "14 passed" in result.stdout, result.stdout
    # A panel opening is not a source call.
    assert request_log_mark(db) == mark, "opening a menu spent the ComicVine budget"


def test_the_surfaces_still_work_inside_the_real_page(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The page-level half: the kitchen's popover, modal and toast over this server."""
    mark = request_log_mark(db)
    result = vitest(client, ["src/kitchen.test.tsx"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert request_log_mark(db) == mark, "a page view spent the ComicVine budget"
