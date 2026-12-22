"""One database for the suite, and it is never the live one (D102).

The suite used to boot its uvicorns against the owner's database. `tests/user_state.py`
(D42) existed to put back the rows a test wrote, because the server writes from its own
connections and a transaction on this side can never cover them. It mostly worked, and
then on 2026-11-27 D97's scratch repro deleted a pre-existing read mark on volume 134140:
one row the restore never named, gone, and nothing failed. A restore list cannot be made
complete by care alone. So the database itself is the boundary now:

- `LONGBOX_TEST_DSN` is the one variable the suite reads. When it is absent the default
  is still the test database — the live DSN with `_test` on its name — so a developer
  who sets nothing gets isolation rather than the owner's data.
- `assert_not_live` refuses any connection string that names the live database, and
  `dsn()` runs it on every answer. A test file cannot opt back into the live database
  without failing first.
- `ensure()` builds the copy when it is missing and refreshes it when the live schema
  has moved on. The copy is a full clone (`create database ... template`), not a
  schema-only skeleton: 66 of the suite's 74 files read live-shaped rows, and a
  schema-only copy would only relocate the problem into a re-pinning programme the
  size of D101. What it must never be is the same database, and it is not.
- The copy persists between sessions. Cloning 8 GB takes minutes, and paying that on
  every `pytest` invocation would be worse than the drift it prevents. `--refresh`
  rebuilds on demand, `LONGBOX_TEST_REFRESH=1` rebuilds at session start, and
  `LONGBOX_TEST_DROP=1` drops it when the session ends. `ensure()` reports a stale
  copy rather than silently testing against last week's rows.
- CI-2 adds an explicit preprovisioned mode: `LONGBOX_TEST_PREPROVISIONED=1` with a
  required `LONGBOX_TEST_DSN` naming the disposable child branch and the non-secret
  production host `LONGBOX_LIVE_HOST` (+ `LONGBOX_LIVE_PORT`, default 5432, reported
  and validated only). There `assert_not_live` refuses the production host by
  normalized hostname regardless of port or database name, `ensure()` only validates
  the supplied child (including live-shaped minimum row counts), and
  `production_dsn()`, `live_counts()`, local build/refresh/restore/snapshot/drop and
  live comparisons all refuse to run. The workflow helper (`scripts/ci_neon.py`)
  owns that branch and its deletion.

`tests/conftest.py` is what points the session here; `scripts/test_db.py` is the same
functions with a command line. Nothing in this module is imported by the app.

    from harness import dsn, connect            # a test's own handle
    with connect() as conn: ...                # refuses the live database

Building the copy needs the right to create a database. `LONGBOX_TEST_ADMIN_DSN` names a
connection that has it (kept in `.env`, never committed); without one, `build` explains
the two ways to grant it.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import psycopg
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent

#: What the app and every test read for their connection (unchanged, D0).
LIVE_ENV = "DATABASE_URL"
#: The suite's one variable. Absent, the default is still the test database.
TEST_ENV = "LONGBOX_TEST_DSN"
#: An explicit statement of which database is live, for a machine whose `.env` is
#: not the live one. Only the guards read it.
LIVE_OVERRIDE_ENV = "LONGBOX_LIVE_DSN"
#: A connection with the right to create a database. `.env` only, never committed.
ADMIN_ENV = "LONGBOX_TEST_ADMIN_DSN"
#: `1` rebuilds the copy at session start; `1` drops it when the session ends.
REFRESH_ENV = "LONGBOX_TEST_REFRESH"
DROP_ENV = "LONGBOX_TEST_DROP"

#: CI-2: explicit preprovisioned mode. `1` means the workflow supplied a disposable
#: child branch; the suite then never clones, never reads live, and refuses the
#: production endpoint by host identity.
PREPROVISIONED_ENV = "LONGBOX_TEST_PREPROVISIONED"
#: CI-2: the production endpoint's non-secret host and port, used only to refuse it.
LIVE_HOST_ENV = "LONGBOX_LIVE_HOST"
LIVE_PORT_ENV = "LONGBOX_LIVE_PORT"
DEFAULT_PORT = 5432

#: CI-2: a preprovisioned child must be the full live-shaped clone, not an empty or
#: schema-only branch. Same minimums as `tests/test_harness.py`'s skeleton check.
MIN_CANONICAL_ISSUES = 1000
MIN_READ_MARKS = 100
MIN_CATALOGUE_VOLUMES = 1000

#: What the suite's copy is called: the live name with this on the end.
SUFFIX = "_test"

#: `DATABASE_URL` as it stood when this module was first imported, before conftest
#: rewrote it. The last guess at the live DSN, and only a guard ever reads it.
_INHERITED = os.environ.get(LIVE_ENV)

#: What `ensure()` found, for the session-start note.
NOTES: list[str] = []

#: The tables the guard test counts. User rows and the counters a write touches.
WATCHED = (
    "user_issue_read",
    "user_edition_owned",
    "user_series_favourite",
    "user_creator_favourite",
    "user_series_reading",
    "user_series_tag",
    "character_stats",
    "cv.request_log",
    "issue_crosswalk",
    "volume_crosswalk",
)


class HarnessError(RuntimeError):
    """The suite cannot say which database it is on, so it must not run."""


class LiveDatabaseRefused(HarnessError):
    """A connection string named the live database. The suite stops here."""


def database_name(url: str) -> str:
    """The database a connection string names."""
    return urlsplit(url).path.lstrip("/") or ""


def with_database(url: str, name: str) -> str:
    """The same connection string, pointing at another database."""
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{name}"))


def preprovisioned() -> bool:
    """Whether the workflow preprovisioned the child branch for this session (CI-2).

    Unset or `0` is the ordinary local-copy mode. `1` turns the mode on; any other
    value fails closed rather than guessing which mode was meant.
    """
    raw = os.environ.get(PREPROVISIONED_ENV)
    if raw in (None, "", "0"):
        return False
    if raw == "1":
        return True
    raise HarnessError(
        f"{PREPROVISIONED_ENV} must be `1` (preprovisioned) or unset, not {raw!r}"
    )


def normalized_host(host: str) -> str:
    """A bare hostname, lower-cased, without a trailing dot. Never a credential."""
    value = host.strip().lower().rstrip(".")
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    if not value or any(ch in value for ch in "/@?#") or any(ch.isspace() for ch in value):
        raise HarnessError(f"{host!r} is not a plain hostname")
    return value


def endpoint_identity(url: str) -> tuple[str, int]:
    """A connection string's normalized (host, port) identity. Never echoes credentials."""
    parts = urlsplit(url)
    host = parts.hostname
    if not host:
        raise HarnessError("a connection string with no host cannot be checked")
    try:
        port = parts.port
    except ValueError:
        raise HarnessError("a connection string with an invalid port cannot be checked") from None
    return normalized_host(host), int(port or DEFAULT_PORT)


def live_identity() -> tuple[str, int]:
    """The production endpoint's host and port: what preprovisioned mode must refuse."""
    host = os.environ.get(LIVE_HOST_ENV, "").strip()
    if not host:
        raise HarnessError(
            f"{PREPROVISIONED_ENV}=1 requires {LIVE_HOST_ENV}, the production endpoint host"
        )
    port_raw = os.environ.get(LIVE_PORT_ENV, "").strip()
    if not port_raw:
        return normalized_host(host), DEFAULT_PORT
    if not (port_raw.isascii() and port_raw.isdigit()):
        raise HarnessError(f"{LIVE_PORT_ENV} must be a port number")
    port = int(port_raw)
    if not 1 <= port <= 65535:
        raise HarnessError(f"{LIVE_PORT_ENV} must be a port number")
    return normalized_host(host), port


def _refuse_preprovisioned(action: str) -> None:
    """Local-clone and live-comparison work has no place in preprovisioned mode (CI-2)."""
    if preprovisioned():
        raise HarnessError(
            f"{action} is local-clone work and is refused in preprovisioned mode"
            f" ({PREPROVISIONED_ENV}=1): the workflow helper (scripts/ci_neon.py) owns"
            f" the disposable branch"
        )


def production_dsn() -> str:
    """The live database's connection string: what the suite must never reach.

    `LONGBOX_LIVE_DSN` first, then the `.env` the app itself reads, then whatever
    `DATABASE_URL` held before this session rewrote it. It is read, never written,
    and the only connection any test makes with it is a count taken outside the
    test database to prove a write did not land there.

    In preprovisioned mode (CI-2) there is no production DSN at all: the suite must
    refuse the production endpoint by host identity, never by reading credentials.
    """
    if preprovisioned():
        raise HarnessError(
            f"{PREPROVISIONED_ENV}=1 has no production DSN: this session never reads"
            f" live, and {LIVE_OVERRIDE_ENV} / {LIVE_ENV} are not consulted"
        )
    override = os.environ.get(LIVE_OVERRIDE_ENV)
    if override:
        return override
    from_env_file = dotenv_values(ROOT / ".env").get(LIVE_ENV)
    if from_env_file:
        return str(from_env_file)
    if _INHERITED:
        return _INHERITED
    raise HarnessError(
        f"no live DSN is known, so the suite cannot prove it is not using one:"
        f" set {LIVE_ENV} in .env, or {LIVE_OVERRIDE_ENV} in the environment"
    )


def test_dsn() -> str:
    """Where the suite's connections go: `LONGBOX_TEST_DSN`, else the copy's name.

    The default is derived from the live DSN rather than defaulting to it, so an
    unset variable is isolation instead of the owner's database. In preprovisioned
    mode (CI-2) the variable is required: a missing child fails closed.
    """
    if preprovisioned():
        url = os.environ.get(TEST_ENV)
        if not url:
            raise HarnessError(
                f"{PREPROVISIONED_ENV}=1 requires an explicit {TEST_ENV} naming the"
                f" disposable child branch"
            )
        return url
    override = os.environ.get(TEST_ENV)
    if override:
        return override
    live = production_dsn()
    name = database_name(live)
    if not name:
        raise HarnessError(f"{LIVE_ENV} names no database: {live!r}")
    return with_database(live, name + SUFFIX)


def assert_not_live(url: str) -> str:
    """Refuse a connection string that names the live database; return it otherwise.

    Preprovisioned mode (CI-2) compares the normalized hostname, not the port or
    database name: the production host is refused even under another database
    name or port, while a child carrying the same `longbox` name on its own host
    is allowed. The port is still parsed and validated as part of the endpoint.
    """
    if preprovisioned():
        host, _port = endpoint_identity(url)
        live_host, live_port = live_identity()
        if host == live_host:
            raise LiveDatabaseRefused(
                f"this connection string names the production host"
                f" {live_host} (configured port {live_port}), whatever the port or"
                f" database name; the preprovisioned session never touches it (CI-2)."
            )
        return url
    live = production_dsn()
    if database_name(url) == database_name(live):
        where = f"{urlsplit(url).hostname}:{urlsplit(url).port}"
        raise LiveDatabaseRefused(
            f"this is the live database ({database_name(live)} at {where}), and the"
            f" suite does not write to it (D102). Point {TEST_ENV} at a copy, or"
            f" unset it and let the default ({database_name(live) + SUFFIX}) stand."
        )
    return url


def dsn() -> str:
    """The connection string a test or its server should use. Never the live one."""
    return assert_not_live(test_dsn())


def connect(**kwargs: Any) -> psycopg.Connection:
    """A handle on the copy, refusing the live database like every other path."""
    return psycopg.connect(dsn(), **kwargs)


def _maintenance(url: str) -> str:
    """The same server's `postgres` database, for the statements a clone needs."""
    return with_database(url, "postgres")


def exists(name: str) -> bool:
    """Whether the server holds a database by that name."""
    _refuse_preprovisioned("exists")
    with psycopg.connect(
        _maintenance(production_dsn()), connect_timeout=10
    ) as conn, conn.cursor() as cur:
        cur.execute("select 1 from pg_database where datname = %s", (name,))
        return cur.fetchone() is not None


def migrations(url: str) -> list[str]:
    """The migration names a database has applied, in order."""
    with psycopg.connect(url, connect_timeout=30) as conn, conn.cursor() as cur:
        cur.execute("select name from public.schema_migrations order by name")
        return [row[0] for row in cur.fetchall()]


def counts(url: str, tables: tuple[str, ...] = WATCHED) -> dict[str, int]:
    """Row counts over `tables`. On the live DSN this is a read, and only a read."""
    found: dict[str, int] = {}
    with psycopg.connect(url, connect_timeout=30) as conn, conn.cursor() as cur:
        for table in tables:
            cur.execute(f"select count(*) from {table}")
            found[table] = cur.fetchone()[0]
    return found


def live_counts() -> dict[str, int]:
    """The live database's counts, read from outside the test database (D102).

    This is the one legitimate connection to the live database in the suite: the
    guard test takes these before and after a write and compares them, which is how
    the D97 incident stops being possible rather than merely unlikely.

    In preprovisioned mode (CI-2) there are no live counts: there is no live DSN,
    and the child never compares itself against production.
    """
    if preprovisioned():
        raise HarnessError(
            f"{PREPROVISIONED_ENV}=1 never reads live counts: there is no live DSN in"
            f" this mode, and comparing against production is what the disposable"
            f" branch replaces"
        )
    return counts(production_dsn())


def _disconnect(cur: psycopg.Cursor, name: str) -> None:
    """Kill the copy's client sessions, and leave autovacuum alone.

    D181: `pg_terminate_backend` on an autovacuum worker is refused for a role without
    `pg_signal_autovacuum_worker`, and the refusal aborts the whole statement — so the
    drop behind it never ran and `--refresh` reported "permission denied to terminate
    process" instead of rebuilding the copy. A database that only autovacuum holds open
    drops fine, so the filter is the fix rather than a retry.
    """
    cur.execute(
        "select pg_terminate_backend(pid) from pg_stat_activity"
        " where datname = %s and pid <> pg_backend_pid()"
        " and backend_type = 'client backend'",
        (name,),
    )


def build() -> str:
    """Clone the live database into the suite's copy; return what happened.

    `create database ... template ... strategy = file_copy` is a file-level copy of
    8 GB and takes about a minute. The default strategy — WAL-logging the whole
    copy — took over ten minutes on the same database, which is the difference
    between a refresh the owner will run and one they will not. The template must
    have no other connection open, so the live connection this needs for its own
    facts is closed before the clone starts.
    """
    _refuse_preprovisioned("build")
    live = production_dsn()
    name = database_name(test_dsn())
    source = database_name(live)
    admin = os.environ.get(ADMIN_ENV) or with_database(live, "postgres")
    owner = _role(live)

    if name == source:
        raise LiveDatabaseRefused(f"refusing to clone {source} over itself")

    try:
        with psycopg.connect(
            admin, autocommit=True, connect_timeout=10
        ) as conn, conn.cursor() as cur:
            _disconnect(cur, name)
            cur.execute(f'drop database if exists "{name}"')
            started = time.monotonic()
            cur.execute(
                f'create database "{name}" template "{source}" owner "{owner}"'
                f" strategy = file_copy"
            )
            print(
                f"built {name} from {source} in {time.monotonic() - started:.0f} s",
                file=sys.stderr,
                flush=True,
            )
    except psycopg.errors.InsufficientPrivilege as error:
        raise HarnessError(
            f"{_role(admin)} may not create a database, so the copy cannot be built."
            f" Either grant it once — `alter role {_role(admin)} createdb;` as a"
            f" superuser — or put a connection that has the right in {ADMIN_ENV}"
            f" (in .env, never committed). Underlying error: {error}"
        ) from error
    except psycopg.errors.ObjectInUse as error:
        raise HarnessError(
            f"{source} has another connection open, so it cannot be a template."
            f" Stop the app (or this session's psql) and try again: {error}"
        ) from error
    except psycopg.errors.SyntaxError as error:
        raise HarnessError(
            f"this server does not know `strategy = file_copy` (Pg 15+), so the copy"
            f" must be taken another way: {error}"
        ) from error

    url = test_dsn()
    if not migrations(url):
        raise HarnessError(f"{name} was built but has no schema_migrations rows")
    tune(url)
    return f"built {name} from {source}"


#: D142: the memory the copy's aggregations need, set on the copy at build time.
#:
#: A clone inherits the server's default (4 MB here), and one `group by … having
#: count(*) > 1` over `v_character_issue` — the duplicate check the list and character
#: tests all run — spills across eight partitions and takes over two minutes; at 256 MB
#: the same query is under three seconds. `alter database … set` lives on the database,
#: so a rebuild is exactly what loses it, which is why it is set here.
WORK_MEM = "256MB"

#: The tables a clone has no statistics for. Without them the planner estimates dozens
#: of rows where a table holds a million and picks a nested loop instead of a hash join.
ANALYZE_ON_BUILD = (
    "canonical_character",
    "canonical_issue",
    "canonical_series",
    "character_issue",
    "character_member",
    "character_stats",
    "issue_crosswalk",
    "issue_story_character",
    "user_issue_read",
)


def tune(url: str) -> None:
    """Give the copy the memory and the statistics its first run would otherwise lack."""
    _refuse_preprovisioned("tune")
    assert_not_live(url)
    with psycopg.connect(url, autocommit=True, connect_timeout=10) as conn, conn.cursor() as cur:
        cur.execute("select current_database()")
        name = cur.fetchone()[0]
        # `alter database ... set` takes a literal, not a parameter.
        quota = f"'{WORK_MEM}'"
        cur.execute(f'alter database "{name}" set work_mem = {quota}')
        for table in ANALYZE_ON_BUILD:
            cur.execute(f"analyze {table}")


#: D181: the dump schema's tables that the suite's reads go through. `tune` analyzes the
#: public tables a clone inherits statistics for anyway; a *restore* brings a database
#: nobody has queried, so the planner has no numbers for these either, and the file ran
#: 324 s against a restored copy before they were added (7 s to analyze all six).
ANALYZE_ON_RESTORE = (
    "gcd.gcd_story",
    "gcd.gcd_story_character",
    "gcd.gcd_issue",
    "gcd.gcd_character",
    "gcd.gcd_series",
)


def refresh() -> str:
    """Rebuild the copy from the live database, whatever state it is in."""
    _refuse_preprovisioned("refresh")
    return build()


def drop() -> str:
    """Drop the suite's copy and every connection to it."""
    _refuse_preprovisioned("drop")
    name = database_name(test_dsn())
    assert_not_live(test_dsn())
    with psycopg.connect(
        _maintenance(test_dsn()), autocommit=True
    ) as conn, conn.cursor() as cur:
        _disconnect(cur, name)
        cur.execute(f'drop database if exists "{name}"')
    return f"dropped {name}"


#: D181: the cached copy of the test database, and the two commands that use it.
#:
#: `data/` is gitignored (the dump is the owner's data and must never be committed).
#: A snapshot is `pg_dump -Fc` of the copy as it stands — so it is taken when the copy is
#: *clean*, i.e. after a `--refresh` and before a test run has written anything.
#: `--restore` puts that state back without touching the live database at all, which also
#: lifts the refresh's operational constraint: a clone needs the live database to have no
#: other connection open, so `--refresh` cannot run while the app is up, and `--restore`
#: can.
#:
#: Measured 2026-11-29 on this machine (7,965 MB live, the copy of it): `--refresh` 79 s,
#: `--snapshot` 71 s with a warm page cache (141 s cold) at compression level 1, `--restore`
#: 269-275 s with eight parallel workers (406 s with one). So the template clone is the fast
#: way to *get* a copy; the snapshot is the way to get one back when live is busy, which is
#: the case whenever the API server is running. The file also runs slower against a restored
#: copy — 304 s against 245 s for the same 24 tests — because a restored database has no
#: statistics or vacuum state of its own (`ANALYZE_ON_RESTORE` gives it the tables' numbers,
#: not their dead-tuple maps). Use the snapshot for the case it names, not as a shortcut.
SNAPSHOT = ROOT / "data" / "longbox_test.dump"


def _tool(name: str) -> str:
    """The path to a PostgreSQL client tool, or a HarnessError naming what is missing."""
    import shutil

    found = shutil.which(name)
    if not found:
        raise HarnessError(
            f"{name} is not on PATH, so the snapshot cannot be taken or restored."
            f" It ships with the PostgreSQL client the server was installed from."
        )
    return found


def snapshot(path: Path | None = None) -> str:
    """Write the copy to `data/longbox_test.dump`; say where and how big.

    Custom format (`-Fc`): compressed on disk and restorable with `pg_restore`, which
    is what makes the second half of this pair possible. Level 1 rather than the default
    6: the dump went from 185 s to 141 s for a file a third larger, and slow compression
    buys nothing when the restore has to decompress it again. The connection string is the
    suite's own, run through `assert_not_live`, so even this cannot be pointed at the
    owner's database by a mis-set variable.
    """
    import subprocess
    import time as _time

    _refuse_preprovisioned("snapshot")
    target = path or SNAPSHOT
    target.parent.mkdir(parents=True, exist_ok=True)
    url = dsn()
    started = _time.monotonic()
    result = subprocess.run(
        [
            _tool("pg_dump"),
            "--format=custom",
            "--compress=1",
            f"--file={target}",
            f"--dbname={url}",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise HarnessError(f"pg_dump failed: {result.stderr.strip()}")
    took = _time.monotonic() - started
    size = target.stat().st_size / (1024 * 1024)
    return f"snapshot of {database_name(url)} in {took:.0f} s ({size:.0f} MB) at {target}"


def restore(path: Path | None = None) -> str:
    """Put the copy back to the cached snapshot; never reads the live database.

    Terminate and drop the copy, create an empty one, `pg_restore` into it, then give it
    back the work_mem and the statistics `build` would have (`tune`): a restored database
    is a database nobody tuned, and D142 measured the difference at two minutes per
    aggregation query. Eight parallel workers and no single-transaction flag: the restore
    went from 406 s to 275 s that way, and each table commits as it lands rather than
    every index rebuild happening inside one transaction. The dump schema's six tables are
    analyzed afterwards (`ANALYZE_ON_RESTORE`), because a clone inherits the live
    database's statistics and a restored database has none.
    """
    import os
    import subprocess
    import time as _time

    _refuse_preprovisioned("restore")
    source = path or SNAPSHOT
    if not source.exists():
        raise HarnessError(
            f"there is no snapshot at {source}. Take one with"
            f" `python scripts/test_db.py --snapshot` after a clean `--refresh`,"
            f" or rebuild the copy from live with `--refresh`."
        )
    url = dsn()
    name = database_name(url)
    owner = _role(production_dsn())
    started = _time.monotonic()
    with psycopg.connect(
        _maintenance(url), autocommit=True, connect_timeout=10
    ) as conn, conn.cursor() as cur:
        _disconnect(cur, name)
        cur.execute(f'drop database if exists "{name}"')
        cur.execute(f'create database "{name}" owner "{owner}"')
    result = subprocess.run(
        [
            _tool("pg_restore"),
            "--format=custom",
            "--no-owner",
            "--no-privileges",
            f"--jobs={min(8, os.cpu_count() or 1)}",
            f"--dbname={url}",
            str(source),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise HarnessError(f"pg_restore failed: {result.stderr.strip()}")
    tune(url)
    with psycopg.connect(url, autocommit=True, connect_timeout=10) as conn:
        for table in ANALYZE_ON_RESTORE:
            # M18: a slim copy has the allowlist's tables and no others, so a table
            # this list names may simply not be there.
            if conn.execute("select to_regclass(%s)", (table,)).fetchone()[0] is None:
                continue
            conn.execute(f"analyze {table}")
    took = _time.monotonic() - started
    if not migrations(url):
        raise HarnessError(f"{name} was restored but has no schema_migrations rows")
    return f"restored {name} from {source.name} in {took:.0f} s"


def _preprovisioned_line(url: str) -> str:
    """Validate the supplied child branch and say it is preprovisioned (CI-2).

    Only the child is asked: its name, its login role, that it carries
    `schema_migrations` rows, and that it holds the live-shaped minimum rows
    (canonical issues, read marks, catalogue volumes). Nothing about production
    is read or compared.
    """
    with psycopg.connect(url, connect_timeout=30) as conn, conn.cursor() as cur:
        cur.execute("select current_database(), current_user")
        name, role = cur.fetchone()
        cur.execute("select count(*) from public.schema_migrations")
        applied = int(cur.fetchone()[0])
        cur.execute(
            "select (select count(*) from canonical_issue),"
            " (select count(*) from user_issue_read),"
            " (select count(*) from cv.catalog_volume)"
        )
        issues, reads, catalogue = cur.fetchone()
    if not applied:
        raise HarnessError(f"the preprovisioned database {name} has no schema_migrations rows")
    if (
        int(issues) <= MIN_CANONICAL_ISSUES
        or int(reads) <= MIN_READ_MARKS
        or int(catalogue) <= MIN_CATALOGUE_VOLUMES
    ):
        raise HarnessError(
            f"the preprovisioned database {name} is not live-shaped:"
            f" {int(issues)} canonical issues, {int(reads)} read marks,"
            f" {int(catalogue)} catalogue volumes; refusing a schema-only or empty child"
        )
    return (
        f"preprovisioned {name} as {role} ({applied} migrations;"
        f" {int(issues)} canonical issues, {int(reads)} read marks,"
        f" {int(catalogue)} catalogue volumes);"
        f" the workflow helper owns its deletion"
    )


def ensure() -> str:
    """Make the copy exist and be current; return one line saying which it is.

    Missing, it is built. Present but behind the live schema, it is rebuilt: a copy
    missing a migration tests yesterday's shape and says so by failing somewhere
    unrelated. Present and current, it is reused, and a copy whose user rows have
    drifted from the live ones is reported rather than rebuilt — the owner writes to
    their library all day, and a rebuild per session would cost minutes each time.

    In preprovisioned mode (CI-2) the child is taken as given: never built,
    refreshed, dropped or compared with production. `ensure()` validates it and
    reports that it is preprovisioned.
    """
    del NOTES[:]
    if preprovisioned():
        return _preprovisioned_line(dsn())
    url = dsn()
    name = database_name(url)
    live = database_name(production_dsn())

    if not exists(name):
        line = build()
        NOTES.append(line)
        return line

    try:
        copy_migrations = migrations(url)
    except psycopg.Error:
        line = build()
        NOTES.append(line)
        return line
    live_migrations = migrations(production_dsn())
    if copy_migrations != live_migrations:
        missing = sorted(set(live_migrations) - set(copy_migrations))
        line = build()
        NOTES.append(f"{line} (the copy was behind: {', '.join(missing) or 'extra rows'})")
        return line

    if os.environ.get(REFRESH_ENV) == "1":
        line = build()
        NOTES.append(f"{line} ({REFRESH_ENV}=1)")
        return line

    try:
        here = counts(url)
        there = live_counts()
    except psycopg.Error as error:  # pragma: no cover - a guard, not a path
        NOTES.append(f"the copy's row counts could not be compared: {error}")
        return f"reusing {name}"
    stale = [table for table in WATCHED if here.get(table) != there.get(table)]
    if stale:
        NOTES.append(
            f"the copy at {name} is behind the live {live} in"
            f" {', '.join(f'{t} {here.get(t)} vs {there.get(t)}' for t in stale[:4])}"
            f" — `python scripts/test_db.py --refresh` rebuilds it"
        )
    return f"reusing {name}"


def _role(url: str) -> str:
    """The role a connection string logs in as, as the server spells it."""
    with psycopg.connect(url, connect_timeout=10) as conn, conn.cursor() as cur:
        cur.execute("select current_user")
        return str(cur.fetchone()[0])
