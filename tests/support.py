"""Shared plumbing for the suite: paths, a free port, a spawned server, a vitest run.

`tests/harness.py` owns the database; this module owns the process. Every end-to-end
file used to carry its own copy of `free_port`, `read_log` and a forty-line `server`
fixture — fifty-eight copies of the same spawn — and its own vitest invocation. They
live here once.

    from support import SECRET, database_url, serve, jsdom

    SERVER_SECRET = SECRET           # conftest's `server` reads this at module scope
    SERVER_ENV = {"LONGBOX_COVER_CACHE": str(cache)}   # anything else the app needs

`SERVER_ENV`, `SERVER_SECRET` and `SERVER_DEADLINE` are how a module tunes the shared
`server` fixture. A value of `None` removes the variable. A module whose server needs
work done first (a temporary directory, a recorded fixture written from the database)
keeps its own fixture and calls `serve()` itself.

`conftest.py` imports this module after it has pointed the suite at the copy, so
`load_dotenv` here cannot put the live database back.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
BACKEND = ROOT / "backend"

#: The gate's secret for a test server (M27). A module that needs its own names it as
#: `SERVER_SECRET`; the ones that do not get a server with the gate off.
SECRET = "longbox-test-secret"

#: The variables a spawned server always needs, whatever the module asked for.
PYTHONPATH = os.pathsep.join([str(BACKEND), os.environ.get("PYTHONPATH", "")])

load_dotenv(ROOT / ".env")
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(ROOT / "tests"))


def database_url() -> str:
    """The copy's connection string, or a skip if the machine has none."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    return url


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def read_log(handle) -> str:
    handle.seek(0)
    return handle.read()


@contextmanager
def serve(
    env: Mapping[str, str | None] | None = None,
    *,
    deadline: float = 60.0,
) -> Iterator[str]:
    """Spawn uvicorn on a free port, yield its base URL, and stop it.

    `env` is what this module adds to the inherited environment — a `None` value
    removes the variable rather than setting it, which is how a test says "the app
    must not see a key", not merely "an empty one".
    """
    with spawn(env, deadline=deadline) as running:
        yield running.base


class Running:
    """A spawned server: where it answers, and what it wrote to its own log."""

    def __init__(self, base: str, handle) -> None:
        self.base = base
        self._handle = handle

    def log(self) -> str:
        return read_log(self._handle)


@contextmanager
def spawn(
    env: Mapping[str, str | None] | None = None,
    *,
    deadline: float = 60.0,
    log_level: str = "warning",
    cwd: Path = ROOT,
) -> Iterator[Running]:
    """The spawn itself, for a module that has to read the server's log afterwards."""
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["PYTHONPATH"] = PYTHONPATH
    for name, value in (env or {}).items():
        if value is None:
            environment.pop(name, None)
        else:
            environment[name] = str(value)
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
                log_level,
            ],
            cwd=cwd,
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
        )
        stop = time.monotonic() + deadline
        try:
            while time.monotonic() < stop:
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
            yield Running(base, log)
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


@contextmanager
def session(base: str, secret: str = "", *, timeout: float = 120.0) -> Iterator[httpx.Client]:
    """A client for this server, signed in when the module turned the gate on."""
    with httpx.Client(base_url=base, timeout=timeout) as http:
        if secret:
            response = http.post("/session", json={"secret": secret})
            assert response.status_code == 200, response.text
        yield http


def token(client: httpx.Client) -> str:
    """The session token the cookie jar holds, read past httpx's ambiguity check."""
    for cookie in client.cookies.jar:
        if cookie.name == "longbox_session":
            return str(cookie.value)
    return ""


def jsdom(
    *files: str,
    env: Mapping[str, str] | None = None,
    timeout: float = 900.0,
) -> subprocess.CompletedProcess:
    """Run these Vitest specs against whatever server `env` names.

    The specs are the browser-shaped half of a done-check: jsdom, the real page and a
    real uvicorn, nothing stubbed.
    """
    binary = shutil.which("node")
    assert binary, "node is not installed"
    runner = FRONTEND / "node_modules" / "vitest" / "vitest.mjs"
    assert runner.exists(), "frontend dependencies are not installed; run npm install"
    environment = os.environ.copy()
    environment["NODE_ENV"] = "test"
    environment.update(env or {})
    return subprocess.run(
        [binary, str(runner), "run", *files],
        cwd=FRONTEND,
        env=environment,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def passed(result: subprocess.CompletedProcess) -> subprocess.CompletedProcess:
    """The same result, once the run is known to have passed."""
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def recorded(result: subprocess.CompletedProcess, tag: str = "REQUESTS") -> list[dict]:
    """The request log a spec printed, parsed — every call the page made."""
    for line in result.stdout.splitlines():
        if tag in line:
            return json.loads(line.split(tag, 1)[1].strip())
    return []


def printed(result: subprocess.CompletedProcess, tag: str) -> list[str]:
    """The lines a spec printed under one heading, tag included."""
    return [line.strip() for line in result.stdout.splitlines() if tag in line]


def reported(result: subprocess.CompletedProcess, tag: str = "REQUESTS") -> list[dict]:
    """Print and parse the log, which is what a failing assertion needs to read."""
    for line in result.stdout.splitlines():
        if tag in line and "REQUESTS" in line:
            print(line.strip())
    return recorded(result, tag)
