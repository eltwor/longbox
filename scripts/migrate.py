"""Apply SQL migrations in filename order, once each.

Usage:
    python scripts/migrate.py [--database-url-env DATABASE_URL]
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS = ROOT / "migrations"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply pending SQL migrations.")
    parser.add_argument("--env-var", default="DATABASE_URL")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get(args.env_var)
    if not url:
        print(f"{args.env_var} is not set", file=sys.stderr)
        return 2

    files = sorted(MIGRATIONS.glob("*.sql"))
    if not files:
        print("no migrations found", file=sys.stderr)
        return 1

    with psycopg.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "create table if not exists schema_migrations ("
                "name text primary key, applied_at timestamptz not null default now())"
            )
        conn.commit()

        for path in files:
            with conn.cursor() as cur:
                cur.execute(
                    "select 1 from schema_migrations where name = %s", (path.name,)
                )
                if cur.fetchone():
                    print(f"skip {path.name}")
                    continue
                cur.execute(path.read_text(encoding="utf-8"))
                cur.execute(
                    "insert into schema_migrations (name) values (%s)", (path.name,)
                )
            conn.commit()
            print(f"apply {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
