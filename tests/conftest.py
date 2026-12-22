"""Point the whole suite at a copy of the database, and keep it ungated.

## The database (D102)

`tests/harness.py` holds the reasoning; this file is what acts on it. Both
assignments below happen at import, before pytest collects anything, and before any
test module's `load_dotenv` runs — `load_dotenv` does not overwrite a variable that is
already set, so the value here is the one every test, every spawned uvicorn and every
direct `psycopg` handle sees. That is the whole switch: the suite has always read
`DATABASE_URL` and nothing else.

- `LONGBOX_TEST_DSN` states where the copy is. Unset, the default is still the copy —
  the live DSN's name with `_test` on the end — so an unset variable is isolation.
- `harness.dsn()` refuses a connection string that names the live database, so a
  developer who exports `LONGBOX_TEST_DSN` at the live database is stopped at
  collection with `LiveDatabaseRefused`, not at teardown with a missing row.
- The session fixture builds the copy when it is missing, refreshes it when the live
  schema has moved on, and reports a copy whose user rows have drifted rather than
  rebuilding 8 GB unasked. `LONGBOX_TEST_REFRESH=1` forces a rebuild at session
  start; `LONGBOX_TEST_DROP=1` drops the copy when the session ends.

The owner's data is never reachable from a test. The one connection to the live
database in the suite is the guard in `tests/test_harness.py`, which counts its rows
before and after a write to prove the write landed elsewhere.

## The gate

Every end-to-end test spawns its own uvicorn with a copy of `os.environ`, and each test
module loads `.env` into it. If `LONGBOX_SESSION_SECRET` ever appears in `.env`, a
dozen milestones would suddenly get 401 for reasons that have nothing to do with them.
An empty secret means "gate off" in `longbox/api/session.py`, and `load_dotenv` does not
overwrite a variable that is already set, so setting it here — before any test module
runs — is enough.

The gate is tested by `tests/test_access_gate.py`, which starts its own server with a
real secret.
"""

from __future__ import annotations

import os
import sys
import warnings
from collections.abc import Iterator
from pathlib import Path

import httpx
import psycopg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import harness
import support

os.environ["LONGBOX_SESSION_SECRET"] = ""

# R7: the same reasoning for Web Push. `.env` holds the real VAPID private key
# (gitignored), and a test that recorded a notification event while a
# subscription row existed would otherwise build the real sender and open a
# socket to a push service. "off" makes the dispatch a no-op unless a test
# injects a fake sender explicitly; no real push call ever leaves the suite.
os.environ["LONGBOX_PUSH_MODE"] = "off"

# D102: the copy, before anything reads DATABASE_URL. `harness.dsn()` refuses the
# live database, so a misconfigured LONGBOX_TEST_DSN fails here rather than in a
# teardown three minutes from now.
_TEST_DSN = harness.dsn()
os.environ[harness.TEST_ENV] = _TEST_DSN
os.environ[harness.LIVE_ENV] = _TEST_DSN


@pytest.fixture(scope="session", autouse=True)
def test_database() -> Iterator[str]:
    """The copy exists, is current, and is not the live database."""
    line = harness.ensure()
    for note in harness.NOTES:
        warnings.warn(note, pytest.PytestWarning, stacklevel=1)
    yield line
    if os.environ.get(harness.DROP_ENV) == "1":
        harness.drop()


# ---------------------------------------------------------------------------
# The plumbing every end-to-end file used to carry a copy of (M2).
#
# A module tunes the shared server with three module-level names, all optional:
# `SERVER_SECRET` turns the gate on with that secret, `SERVER_ENV` adds or removes
# environment variables (`None` removes), and `SERVER_DEADLINE` is how long to wait
# for /health. A module whose server needs work done first — a temporary directory,
# a recorded fixture written out of the database — keeps its own fixture and calls
# `support.serve()` directly.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def db() -> Iterator[psycopg.Connection]:
    """A connection to the copy, open for the module's whole life."""
    with psycopg.connect(support.database_url()) as connection:
        yield connection


@pytest.fixture
def conn() -> Iterator[psycopg.Connection]:
    """A connection whose writes roll back when the test ends."""
    with psycopg.connect(support.database_url()) as connection:
        yield connection
        connection.rollback()


@pytest.fixture(scope="module")
def server(request: pytest.FixtureRequest) -> Iterator[str]:
    """A real uvicorn on its own port, and never the live database."""
    module = request.module
    env = dict(getattr(module, "SERVER_ENV", None) or {})
    secret = getattr(module, "SERVER_SECRET", "")
    if secret:
        env.setdefault("LONGBOX_SESSION_SECRET", secret)
        env.setdefault("LONGBOX_COOKIE_SECURE", "0")
    deadline = getattr(module, "SERVER_DEADLINE", 60.0)
    with support.serve(env, deadline=deadline) as base:
        yield base


@pytest.fixture(scope="module")
def client(request: pytest.FixtureRequest, server: str) -> Iterator[httpx.Client]:
    """A client for that server, signed in when the module set `SERVER_SECRET`."""
    secret = getattr(request.module, "SERVER_SECRET", "")
    with support.session(server, secret) as http:
        if secret:
            assert support.token(http), "the session response set no token"
        yield http

