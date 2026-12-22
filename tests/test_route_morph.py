"""D63 done-check: route transitions and the shared cover."""

from __future__ import annotations

import os
import shutil
import subprocess

import httpx
import psycopg

from support import FRONTEND, token as _token

SECRET = "d63-route-morph-secret"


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


def test_the_route_change_and_the_shared_cover_hold_their_contract(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The done-check, on fake View Transitions: the name, its release, and the cap."""
    mark = request_log_mark(db)
    result = vitest(client, ["src/route_morph.test.tsx"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "12 passed" in result.stdout, result.stdout
    # A route change is not a source call.
    assert request_log_mark(db) == mark, "a route change spent the ComicVine budget"
