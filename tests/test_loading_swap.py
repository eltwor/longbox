"""D59 done-check: a swap keeps the old results, and the dim is a function of the wait."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator

import httpx
import psycopg
import pytest

from support import BACKEND, ROOT, database_url, free_port, jsdom, read_log, token as _token

SECRET = "d59-loading-swap-secret"

#: conftest's `client` signs in with this, and this file's own fixture
#: builds the server with it.
SERVER_SECRET = SECRET

#: How much slower the second page's read is than the first, in milliseconds.
SLOW_MS = "800"


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    database_url()
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
    env["LONGBOX_SESSION_SECRET"] = SECRET
    env["LONGBOX_COOKIE_SECURE"] = "0"
    env.pop("COMICVINE_API_KEY", None)
    # D92: the page asks this server for its covers, so the cache is this run's own.
    env["LONGBOX_COVER_CACHE"] = str(tmp_path_factory.mktemp("d92-covers"))
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "longbox.api.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            cwd=ROOT,
            env={**env, "PATH": os.environ.get("PATH", "")},
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
        )
        deadline = time.monotonic() + 60
        try:
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"uvicorn exited early:\n{read_log(log)}")
                try:
                    if httpx.get(f"{base}/health", timeout=1.0).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
            else:
                raise RuntimeError(f"uvicorn did not start:\n{read_log(log)}")
            yield base
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


def request_log_mark(db: psycopg.Connection) -> int:
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return int(cur.fetchone()[0])


def vitest(client: httpx.Client, files: list[str]) -> subprocess.CompletedProcess:
    return jsdom(
        *files,
        env={
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_SLOW_MS": SLOW_MS,
        },
    )


def test_the_primitives_hold_their_timings() -> None:
    """The skeleton, the swap and the pointer rest, on fake clocks: no server needed."""
    env = {**os.environ, "NODE_ENV": "test"}
    result = jsdom("src/loading_swap.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_swap_keeps_the_old_grid(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """The done-check: 800ms of API shows page one dimmed, never blank."""
    mark = request_log_mark(db)
    result = vitest(client, ["src/discover_swap.test.tsx"])
    requests: list[dict] = []
    for line in result.stdout.splitlines():
        if "REQUESTS" in line:
            print(line.strip())
            requests.extend(__import__("json").loads(line.split("REQUESTS", 1)[1].strip()))
    assert result.returncode == 0, result.stdout + result.stderr

    # Both renders are in one run: the slowed page-two read and the fast one.
    page_two = [call for call in requests if "page=2" in call["url"]]
    assert page_two, "the jsdom test never asked for page two"
    assert all(call["status"] == 200 for call in page_two)
    assert all(call["method"] == "GET" for call in requests)
    # Reading a page of the catalogue is not a source call.
    assert request_log_mark(db) == mark, "a page view spent the ComicVine budget"
