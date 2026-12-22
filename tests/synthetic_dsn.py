"""Synthetic connection strings for DB-free tests.

The suite has one real connection string, and `tests/harness.py` owns it. A test
that needs a URL-shaped string to parse — a fake `--dsn` flag, an environment
value a script must read or redact — builds it here from named parts, so the test
file carries no literal of its own and nothing has to split a scheme to dodge the
scanner in `tests/test_harness.py`.

Nothing in this module reads `.env`, imports the app, or opens a socket. Every
host must sit under a reserved documentation suffix, so a synthetic URL cannot
name a database that resolves, and every value is a placeholder.

    from synthetic_dsn import synthetic_dsn
    url = synthetic_dsn("db.example.test", port=6543, password="synthetic-pw")
"""

from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import quote, urlencode, urlunsplit

#: The scheme a Postgres URL carries, stated once for the whole suite.
SCHEME = "postgresql"

#: RFC 2606 / RFC 6761 reserved suffixes: a host under one of these never resolves.
RESERVED_SUFFIXES = (".test", ".invalid", ".example")

DEFAULT_DATABASE = "longbox"
DEFAULT_USER = "synthetic-user"
DEFAULT_PASSWORD = "synthetic-password"


def synthetic_dsn(
    host: str,
    *,
    port: int | None = None,
    database: str = DEFAULT_DATABASE,
    user: str = DEFAULT_USER,
    password: str = DEFAULT_PASSWORD,
    query: Mapping[str, str] | None = None,
) -> str:
    """A connection string assembled from parts that name nothing real.

    `host` must be under a reserved suffix (`.test`, `.invalid`, `.example`), so a
    synthetic URL can never point at a resolvable database. `query` carries the
    flags a test wants the string to be parsed with, such as `sslmode`.
    """
    name = host.strip().lower()
    if not name.endswith(RESERVED_SUFFIXES):
        raise ValueError(
            f"{host!r} is not a reserved documentation host:"
            f" a synthetic DSN must end in {', '.join(RESERVED_SUFFIXES)}"
        )
    if any(character in name for character in "/@?#") or any(
        character.isspace() for character in name
    ):
        raise ValueError(f"{host!r} is not a plain hostname")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError(f"{port!r} is not a port number")
    credentials = f"{quote(user, safe='')}:{quote(password, safe='')}"
    authority = f"{credentials}@{name}" + (f":{port}" if port is not None else "")
    path = f"/{database}"
    return urlunsplit((SCHEME, authority, path, urlencode(dict(query or {})), ""))
