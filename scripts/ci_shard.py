#!/usr/bin/env python3
"""CI-3: deterministic two-shard planner for the DB-backed pytest suite.

    python scripts/ci_shard.py list --shard 1
    python scripts/ci_shard.py run --shard 1 -- python -m pytest -q --durations=0

The planner is DB-free and pure: it recursively discovers every
`tests/**/test_*.py` under the repo root, sorts repo-relative POSIX paths, and
refuses an empty discovery with `ShardError`. Each module is weighed by a static
test-function count (`max(1, ast FunctionDef/AsyncFunctionDef nodes whose name
starts with test_)`). Modules are assigned whole to shards 1 and 2 with a
deterministic greedy longest-processing-time pass: descending weight, path as
tie-break, and the lowest shard id when totals tie. No randomness, worker
timing, or runtime duration affects placement. There are exactly two shards;
other shard counts or ids are refused. The weight is a static approximation
only; the pytest command must emit `--durations=0` so a real run can measure
actual balance.
"""

from __future__ import annotations

import argparse
import ast
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

ROOT = Path(__file__).resolve().parent.parent
SHARD_COUNT = 2
SHARD_IDS = (1, 2)
WEIGHT_RULE = (
    "max(1, count of ast.FunctionDef/AsyncFunctionDef nodes whose name starts "
    "with 'test_' in the module)"
)


class ShardError(ValueError):
    """A shard count, id, or test module cannot be planned safely."""


def validate_shard_count(count: object) -> int:
    """Accept only the exact two-shard count."""
    if isinstance(count, bool) or count != SHARD_COUNT:
        raise ShardError(f"shard count must be exactly {SHARD_COUNT}")
    return SHARD_COUNT


def parse_shard(raw: str) -> int:
    """Accept only the exact shard ids `1` and `2`."""
    if raw not in ("1", "2"):
        raise ShardError(f"shard id must be 1 or 2, not {raw!r}")
    return int(raw)


def validate_shard_id(shard: object) -> int:
    """Accept only integer shard ids 1 or 2 (never bools or strings)."""
    if isinstance(shard, bool) or shard not in SHARD_IDS:
        raise ShardError(f"shard id must be 1 or 2, not {shard!r}")
    return int(shard)


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def discover_modules(root: Path = ROOT) -> list[Path]:
    """Every `tests/**/test_*.py` file, sorted by repo-relative POSIX path."""
    tests_dir = root / "tests"
    if not tests_dir.is_dir():
        raise ShardError(f"no tests directory at {tests_dir}")
    modules = [
        path
        for path in tests_dir.rglob("test_*.py")
        if path.is_file()
    ]
    if not modules:
        raise ShardError(f"no test modules found under {tests_dir}")
    return sorted(modules, key=lambda path: _relative(path, root))


def module_weight(path: Path) -> int:
    """The documented pure static weight of one test module."""
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (OSError, SyntaxError, UnicodeDecodeError) as error:
        raise ShardError(f"cannot read test module {path}: {error}") from None
    tests = sum(
        1
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    )
    return max(1, tests)


def plan_modules(root: Path = ROOT, shard_count: int = SHARD_COUNT) -> dict[int, list[str]]:
    """Assign every discovered module whole to one of exactly two shards."""
    validate_shard_count(shard_count)
    weighted = [
        (module_weight(path), _relative(path, root))
        for path in discover_modules(root)
    ]
    weighted.sort(key=lambda item: (-item[0], item[1]))
    totals = {shard: 0 for shard in SHARD_IDS}
    assigned: dict[int, list[str]] = {shard: [] for shard in SHARD_IDS}
    for weight, relative in weighted:
        target = min(SHARD_IDS, key=lambda shard: (totals[shard], shard))
        assigned[target].append(relative)
        totals[target] += weight
    return {shard: sorted(assigned[shard]) for shard in SHARD_IDS}


def shard_modules(shard: int, root: Path = ROOT) -> list[str]:
    """The sorted repo-relative module paths assigned to one shard."""
    shard_id = validate_shard_id(shard)
    return plan_modules(root)[shard_id]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ci_shard.py", description=__doc__.splitlines()[0])
    actions = parser.add_subparsers(dest="action", required=True)
    listing = actions.add_parser("list", help="print one shard's repo-relative module paths")
    listing.add_argument("--shard", required=True, help="shard id: 1 or 2")
    runner = actions.add_parser(
        "run", help="run a command with one shard's module paths appended"
    )
    runner.add_argument("--shard", required=True, help="shard id: 1 or 2")
    runner.add_argument("command", nargs=argparse.REMAINDER, help="the command after `--`")
    return parser


def resolve_command(name: str) -> str:
    """Resolve an executable without assuming its filename (`.CMD` on Windows)."""
    found = shutil.which(name)
    if not found:
        raise ShardError(f"{name} is not on PATH")
    return found


def main(
    argv: Sequence[str] | None = None,
    *,
    root: Path = ROOT,
    out: TextIO | None = None,
) -> int:
    stream = out if out is not None else sys.stdout
    args = _parser().parse_args(argv)
    try:
        shard = parse_shard(args.shard)
        if args.action == "list":
            for relative in shard_modules(shard, root):
                stream.write(relative + "\n")
            return 0
        command = list(args.command)
        if command and command[0] == "--":
            command = command[1:]
        if not command:
            stream.write("error: run needs a command after `--`\n")
            return 2
        modules = shard_modules(shard, root)
        full = [resolve_command(command[0]), *command[1:], *modules]
        return subprocess.run(full, check=False).returncode
    except ShardError as error:
        stream.write(f"error: {error}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
