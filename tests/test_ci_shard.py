"""CI-3: DB-free contract tests for the deterministic two-shard planner.

The planner only reads committed `tests/**/test_*.py` files with the standard
library. No database, `.env`, secrets, network, or worker timing is involved.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import ci_shard  # noqa: E402


def expected_repo_modules() -> list[str]:
    tests = ROOT / "tests"
    return sorted(
        path.relative_to(ROOT).as_posix()
        for path in tests.rglob("test_*.py")
        if path.is_file()
    )


def write_module(root: Path, name: str, test_functions: int) -> Path:
    tests = root / "tests"
    tests.mkdir(parents=True, exist_ok=True)
    body = "".join(
        f"def test_number_{index}():\n    assert True\n\n"
        for index in range(test_functions)
    )
    path = tests / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def test_every_discovered_module_is_assigned_exactly_once_and_disjoint() -> None:
    expected = expected_repo_modules()
    plan = ci_shard.plan_modules(ROOT)
    assert set(plan) == {1, 2}
    shard_one, shard_two = plan[1], plan[2]
    assert shard_one and shard_two
    assert shard_one == sorted(shard_one)
    assert shard_two == sorted(shard_two)
    assert set(shard_one).isdisjoint(shard_two)
    assert sorted(shard_one + shard_two) == expected
    assert len(shard_one) + len(shard_two) == len(expected)
    for relative in shard_one + shard_two:
        assert relative.startswith("tests/")
        assert "\\" not in relative
        assert Path(relative).name.startswith("test_")
        assert relative.endswith(".py")
        assert (ROOT / relative).is_file()


def test_placement_is_stable_across_calls_and_isolated_hash_seeds() -> None:
    baseline = ci_shard.plan_modules(ROOT)
    for _ in range(5):
        assert ci_shard.plan_modules(ROOT) == baseline
    script = str(ROOT / "scripts" / "ci_shard.py")
    for shard in (1, 2):
        outputs: list[list[str]] = []
        for seed in ("0", "1", "42", "random"):
            env = os.environ.copy()
            env["PYTHONHASHSEED"] = seed
            result = subprocess.run(
                [sys.executable, script, "list", "--shard", str(shard)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert result.returncode == 0, result.stderr
            outputs.append(result.stdout.splitlines())
        assert outputs[0] == baseline[shard]
        assert all(output == outputs[0] for output in outputs)


def test_weight_is_a_static_test_function_count_with_a_floor_of_one(
    tmp_path: Path,
) -> None:
    counted = tmp_path / "tests" / "test_mixed.py"
    counted.parent.mkdir(parents=True)
    counted.write_text(
        "def test_one():\n    pass\n"
        "async def test_two():\n    pass\n"
        "def helper():\n    pass\n"
        "class TestGroup:\n"
        "    def test_three(self):\n        pass\n",
        encoding="utf-8",
    )
    empty = tmp_path / "tests" / "test_no_functions.py"
    empty.write_text("VALUE = 1\n", encoding="utf-8")
    assert ci_shard.module_weight(counted) == 3
    assert ci_shard.module_weight(empty) == 1
    assert "test_" in ci_shard.WEIGHT_RULE


def test_whole_module_greedy_weight_balancing_is_deterministic(tmp_path: Path) -> None:
    write_module(tmp_path, "test_a.py", 5)
    write_module(tmp_path, "test_b.py", 3)
    write_module(tmp_path, "test_c.py", 2)
    write_module(tmp_path, "test_d.py", 1)
    plan = ci_shard.plan_modules(tmp_path)
    assert plan == {
        1: ["tests/test_a.py", "tests/test_d.py"],
        2: ["tests/test_b.py", "tests/test_c.py"],
    }
    assert ci_shard.shard_modules(1, tmp_path) == plan[1]
    assert ci_shard.shard_modules(2, tmp_path) == plan[2]


def test_discovery_recurses_nested_modules_and_ignores_non_test_files(
    tmp_path: Path,
) -> None:
    write_module(tmp_path, "test_root.py", 5)
    write_module(tmp_path, "nested/test_nested.py", 3)
    write_module(tmp_path, "deep/more/test_deep.py", 2)
    non_tests = {
        "tests/helper.py": "def test_not_a_module():\n    pass\n",
        "tests/nested/conftest.py": "def test_conftest():\n    pass\n",
        "tests/nested/notes.txt": "test_notes\n",
        "tests/nested/test_data.json": "{}\n",
    }
    for relative, body in non_tests.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    discovered = [
        path.relative_to(tmp_path).as_posix()
        for path in ci_shard.discover_modules(tmp_path)
    ]
    expected = [
        "tests/deep/more/test_deep.py",
        "tests/nested/test_nested.py",
        "tests/test_root.py",
    ]
    assert discovered == expected
    plan = ci_shard.plan_modules(tmp_path)
    assert plan == {
        1: ["tests/test_root.py"],
        2: ["tests/deep/more/test_deep.py", "tests/nested/test_nested.py"],
    }
    assert set(plan[1]).isdisjoint(plan[2])
    assert sorted(plan[1] + plan[2]) == expected
    assert len(plan[1]) + len(plan[2]) == len(expected)
    assert ci_shard.plan_modules(tmp_path) == plan


def test_empty_discovery_is_refused_without_resolving_or_running(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "tests").mkdir()
    with pytest.raises(ci_shard.ShardError, match="no test modules"):
        ci_shard.discover_modules(tmp_path)
    with pytest.raises(ci_shard.ShardError, match="no test modules"):
        ci_shard.plan_modules(tmp_path)
    calls: list[object] = []

    def fake_resolve(name: str) -> str:
        calls.append(("resolve", name))
        return sys.executable

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[list[str]]:
        calls.append(("run", args, kwargs))
        return subprocess.CompletedProcess([], 0)

    monkeypatch.setattr(ci_shard, "resolve_command", fake_resolve)
    monkeypatch.setattr(ci_shard.subprocess, "run", fake_run)
    import io

    list_out = io.StringIO()
    assert ci_shard.main(["list", "--shard", "1"], root=tmp_path, out=list_out) == 2
    assert "error: no test modules" in list_out.getvalue()
    run_out = io.StringIO()
    code = ci_shard.main(
        ["run", "--shard", "1", "--", sys.executable, "-c", "pass"],
        root=tmp_path,
        out=run_out,
    )
    assert code == 2
    assert "error: no test modules" in run_out.getvalue()
    assert calls == []


def test_only_exactly_two_shards_are_planned(tmp_path: Path) -> None:
    write_module(tmp_path, "test_a.py", 1)
    with pytest.raises(ci_shard.ShardError, match="shard count"):
        ci_shard.plan_modules(tmp_path, shard_count=3)
    for count in (0, 1, 4, True, "2", None):
        with pytest.raises(ci_shard.ShardError):
            ci_shard.plan_modules(tmp_path, shard_count=count)


@pytest.mark.parametrize("raw", ["0", "3", "01", "", " 1", "1.0", "abc", "-1"])
def test_invalid_shard_ids_are_refused(raw: str) -> None:
    with pytest.raises(ci_shard.ShardError, match="shard id"):
        ci_shard.parse_shard(raw)
    with pytest.raises(ci_shard.ShardError, match="shard id"):
        ci_shard.shard_modules(raw, ROOT)


@pytest.mark.parametrize("value", [0, 3, -1, True, "1", None])
def test_invalid_typed_shard_ids_are_refused(value: object) -> None:
    with pytest.raises(ci_shard.ShardError, match="shard id"):
        ci_shard.validate_shard_id(value)


def test_cli_list_refuses_invalid_and_missing_shard_ids(tmp_path: Path) -> None:
    for argv in (
        ["list", "--shard", "0"],
        ["list", "--shard", "3"],
        ["list", "--shard", "abc"],
    ):
        out_lines: list[str] = []
        import io

        out = io.StringIO()
        code = ci_shard.main(argv, root=tmp_path, out=out)
        assert code == 2, argv
        assert "error:" in out.getvalue()
        out_lines.append(out.getvalue())
        for path in out_lines:
            assert "tests/" not in path
    out = io.StringIO()
    with pytest.raises(SystemExit) as stopped:
        ci_shard.main(["list"], root=tmp_path, out=out)
    assert stopped.value.code == 2


def test_run_appends_the_shard_modules_and_propagates_exit_code(tmp_path: Path) -> None:
    for name, count in (("test_a.py", 5), ("test_b.py", 3), ("test_c.py", 2), ("test_d.py", 1)):
        write_module(tmp_path, name, count)
    seen = tmp_path / "seen.json"
    recorder = (
        "import json, pathlib, sys\n"
        "pathlib.Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]), encoding='utf-8')\n"
    )
    out = tmp_path / "out.txt"
    code = ci_shard.main(
        [
            "run",
            "--shard",
            "2",
            "--",
            sys.executable,
            "-c",
            recorder,
            str(seen),
            "--durations=0",
        ],
        root=tmp_path,
        out=out.open("w", encoding="utf-8"),
    )
    assert code == 0
    assert json.loads(seen.read_text(encoding="utf-8")) == [
        "--durations=0",
        "tests/test_b.py",
        "tests/test_c.py",
    ]

    out_code = tmp_path / "exit.txt"
    exit_code = ci_shard.main(
        [
            "run",
            "--shard",
            "1",
            "--",
            sys.executable,
            "-c",
            "import sys; sys.exit(3)",
        ],
        root=tmp_path,
        out=out_code.open("w", encoding="utf-8"),
    )
    assert exit_code == 3


def test_run_refuses_a_missing_command_or_unresolved_executable(
    tmp_path: Path,
) -> None:
    write_module(tmp_path, "test_a.py", 1)
    import io

    out = io.StringIO()
    assert ci_shard.main(["run", "--shard", "1", "--"], root=tmp_path, out=out) == 2
    assert "needs a command" in out.getvalue()
    err = io.StringIO()
    code = ci_shard.main(
        ["run", "--shard", "1", "--", "definitely-not-a-ci-shard-command"],
        root=tmp_path,
        out=err,
    )
    assert code == 2
    assert "not on PATH" in err.getvalue()
