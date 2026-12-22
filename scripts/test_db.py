"""Status, build, refresh or drop the database the suite runs against (D102).

    python scripts/test_db.py            # where the suite will run, and whether it is current
    python scripts/test_db.py --refresh  # rebuild the copy from the live database
    python scripts/test_db.py --snapshot # cache the clean copy in data/ (D181)
    python scripts/test_db.py --restore  # put the copy back from that cache (D181)
    python scripts/test_db.py --drop     # remove the copy

The suite writes to a copy, never to the live database; `tests/harness.py` holds the
reasoning and `tests/conftest.py` makes the switch. This is the same functions with a
command line, for the two moments a person wants to say something about the copy: when
it is stale, and when it is in the way.

Building needs the right to create a database. The default arrangement (owner decision
2026-11-27) is the one-time grant `alter role longbox createdb;` run as a superuser, so
the app role itself builds the copy and no admin credential lives in `.env`.
`LONGBOX_TEST_ADMIN_DSN` remains the alternative for a role that must not have it
(`.env`, never committed). Cloning this database takes about a minute with
`strategy = file_copy`, and the template must have no other connection open — so this
is not a thing to run while the app is up.

D181: `--snapshot` caches a clean copy's `pg_dump -Fc` in `data/longbox_test.dump`
(gitignored) and `--restore` puts it back with terminate/drop/create + `pg_restore`.
That pair never reads the live database, so it works while the app is up — the case
that stops `--refresh` — and it is the way back to a known-good copy after a run that
wrote to it (or a run that was killed mid-transaction).

CI-2: when `LONGBOX_TEST_PREPROVISIONED=1` the workflow supplied a disposable child
branch. `status` prints only the child and the production identity it must refuse,
and `--refresh`, `--snapshot`, `--restore` and `--drop` are refused: the workflow
helper (`scripts/ci_neon.py`) owns creating and deleting that branch.
"""

from __future__ import annotations

import argparse
import datetime
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
sys.path.insert(0, str(ROOT / "tests"))

import harness


def status() -> int:
    """One screen on the two databases, and whether the suite's copy is current."""
    if harness.preprovisioned():
        # CI-2: never read the live DSN or counts here; the helper owns the branch.
        child_host, child_port = harness.endpoint_identity(harness.test_dsn())
        live_host, live_port = harness.live_identity()
        applied = harness.migrations(harness.dsn())
        print("mode      preprovisioned (CI-2 disposable child supplied by the workflow)")
        print(f"child     host {child_host} port {child_port}  ({harness.TEST_ENV})")
        print(f"schema    {len(applied)} migrations on the child")
        print(f"live host {live_host} port {live_port}  ({harness.LIVE_HOST_ENV})")
        print(
            "delete    the workflow helper (scripts/ci_neon.py) owns the branch;"
            " --refresh/--snapshot/--restore/--drop are refused"
        )
        return 0
    live = harness.production_dsn()
    copy = harness.test_dsn()
    live_name = harness.database_name(live)
    copy_name = harness.database_name(copy)
    print(f"live      {live_name}")
    print(f"copy      {copy_name}  ({harness.TEST_ENV})")
    admin = "(set)" if os.environ.get(harness.ADMIN_ENV) else "(the live role itself)"
    print(f"admin     {harness.ADMIN_ENV} {admin}")
    if harness.SNAPSHOT.exists():
        stat = harness.SNAPSHOT.stat()
        size = stat.st_size / (1024 * 1024)
        stamp = datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
        print(f"snapshot  {harness.SNAPSHOT.name}  ({size:.0f} MB, {stamp})  --restore")
    else:
        print("snapshot  none  --snapshot caches a clean copy")

    if not harness.exists(copy_name):
        print(f"\n{copy_name} does not exist: the first test session builds it."
              f" `python scripts/test_db.py --refresh` does it now.")
        return 0

    here = harness.migrations(copy)
    there = harness.migrations(live)
    if here == there:
        print(f"\nschema    current ({len(here)} migrations)")
    else:
        behind = sorted(set(there) - set(here))
        ahead = sorted(set(here) - set(there))
        print(f"\nschema    behind: missing {behind or '-'}, extra {ahead or '-'}")
        print("          the next test session rebuilds it")

    try:
        mine = harness.counts(copy)
        theirs = harness.live_counts()
    except psycopg.Error as error:
        print(f"\ncounts    not compared: {error}")
        return 0
    drifted = {t: (mine[t], theirs[t]) for t in mine if mine[t] != theirs[t]}
    if not drifted:
        print("rows      the copy matches the live database on every watched table")
        return 0
    print("rows      the copy is behind the live database:")
    for table, (mine_count, live_count) in drifted.items():
        print(f"          {table}: {mine_count} vs {live_count}")
    print("          `python scripts/test_db.py --refresh` brings it back in line")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--refresh", action="store_true", help="rebuild the copy")
    parser.add_argument("--snapshot", action="store_true", help="cache the copy in data/")
    parser.add_argument("--restore", action="store_true", help="put the copy back from the cache")
    parser.add_argument("--drop", action="store_true", help="remove the copy")
    args = parser.parse_args(argv)

    try:
        if args.refresh:
            print(harness.refresh())
        elif args.snapshot:
            print(harness.snapshot())
        elif args.restore:
            print(harness.restore())
        elif args.drop:
            print(harness.drop())
        else:
            return status()
    except harness.HarnessError as error:
        print(f"\n{error}", file=sys.stderr)
        return 2
    except psycopg.errors.ObjectInUse as error:
        print(f"\n{error}\nStop the app first: a template cannot have another connection.",
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
