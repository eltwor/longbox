"""D239/D240/CI-2/CI-3: the CI gate and disposable-database workflow contracts.

Reads only committed manifests and the workflow YAML. No database, `.env`,
secrets or network are needed. It does import PyYAML, which the workflows'
`pip install -e ".[dev]"` step provides, so the gate runs this test *after*
that install — not before the gate installs anything.

Both workflows are pinned the same strict way: top-level permissions only
`contents: read`, no job-level `if`, `continue-on-error`, `env`, `permissions`,
an exact ordered `uses:` allowlist, and no step-level `continue-on-error`.
`ci-db.yml` additionally has one serialized concurrency group, a two-shard
matrix (`fail-fast: false`, `max-parallel: 2`), a single `if: always()` cleanup
step last per matrix job, and an allowlisted step `env` that can never carry a
DSN.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = {
    "ci": ROOT / ".github" / "workflows" / "ci.yml",
    "ci-db": ROOT / ".github" / "workflows" / "ci-db.yml",
}
WORKFLOW = WORKFLOWS["ci"]

# D240: every npm operation goes through this exact prefix. `packageManager` in
# package.json is metadata only; setup-node may ship a different bundled npm.
NPM = "npm exec --yes --package=npm@11.20.0 -- npm"
# CI-2: the version check fails unless npm prints exactly `11.20.0` — printing
# whatever npm exec runs would exit 0 for any version.
NPM_VERSION_CHECK = f'test "$({NPM} --version)" = "11.20.0"'
# CI-2: the pinned nested npm form the Neon CLI is invoked through (no global install).
NEON = (
    "npm exec --yes --package=npm@11.20.0 --"
    " npm exec --yes --package=neon@9.10.0 -- neon"
)

PURE_SPECS = [
    "src/lib/characters.test.ts",
    "src/lib/creators.test.ts",
    "src/lib/editions.test.ts",
    "src/lib/history.test.ts",
    "src/lib/issue.test.ts",
    "src/lib/lists.test.ts",
    "src/lib/pills.test.ts",
    "src/lib/search.test.ts",
    "src/lib/text.test.ts",
    "src/lib/volume.test.ts",
]

# The gate is this exact ordered list. A removed, reordered, duplicated or
# supplemented step changes it, so the contract bites.
EXPECTED_RUNS = [
    'python -m pip install -e ".[dev]"',
    "python -m ruff check backend scripts tests",
    "python -m pytest --noconftest tests/test_ci_workflow.py -q",
    NPM_VERSION_CHECK,
    f"{NPM} ci --prefix frontend",
    f"{NPM} --prefix frontend run build",
    f"{NPM} --prefix frontend run test -- " + " ".join(PURE_SPECS),
]

# CI-3: the DB-backed full-suite workflow's exact ordered run commands, per
# matrix shard job.
CI_DB_SHARD_RUN = (
    "python scripts/ci_neon.py run -- python scripts/ci_shard.py run"
    " --shard ${{ matrix.shard }} -- python -m pytest -q --durations=0"
)
CI_DB_RUNS = [
    'python -m pip install -e ".[dev]"',
    f"{NPM} ci --prefix frontend",
    CI_DB_SHARD_RUN,
    "python scripts/ci_neon.py cleanup",
]

# Both workflows pin the same exact ordered `uses:` allowlist: three official
# setup actions, never a Neon action (D240/CI-2).
USES_ALLOWLIST = [
    "actions/checkout@v4",
    "actions/setup-python@v5",
    "actions/setup-node@v4",
]

# Top-level keys either workflow may carry. `permissions` is required and pinned
# to `contents: read`; `concurrency` belongs to ci-db only.
ALLOWED_TOP_LEVEL = {"name", "on", "permissions", "concurrency", "jobs"}

# CI-3: ci-db's only added job-level key is the shard matrix strategy.
ALLOWED_JOB_KEYS = {
    "ci": {"runs-on", "steps"},
    "ci-db": {"runs-on", "strategy", "steps"},
}

# ci-db step env allowlist: only Neon settings and the non-secret branch outputs.
NEON_SETTINGS = {
    "NEON_API_KEY": "${{ secrets.NEON_API_KEY }}",
    "NEON_PROJECT_ID": "${{ vars.NEON_PROJECT_ID }}",
    "NEON_PARENT_BRANCH": "${{ vars.NEON_PARENT_BRANCH }}",
    "NEON_PARENT_BRANCH_ID": "${{ vars.NEON_PARENT_BRANCH_ID }}",
    "NEON_DATABASE": "${{ vars.NEON_DATABASE }}",
    "NEON_PRODUCTION_HOST": "${{ vars.NEON_PRODUCTION_HOST }}",
    "NEON_PRODUCTION_PORT": "${{ vars.NEON_PRODUCTION_PORT }}",
}
SHARD_SETTING = {"LONGBOX_CI_SHARD": "${{ matrix.shard }}"}
PROVISION_SETTINGS = {**NEON_SETTINGS, **SHARD_SETTING}
CLEANUP_SETTINGS = {
    "NEON_API_KEY": "${{ secrets.NEON_API_KEY }}",
    "NEON_PROJECT_ID": "${{ vars.NEON_PROJECT_ID }}",
    "NEON_PARENT_BRANCH_ID": "${{ vars.NEON_PARENT_BRANCH_ID }}",
    "LONGBOX_CI_BRANCH_ID": "${{ steps.neon.outputs.branch_id }}",
    "LONGBOX_CI_BRANCH_NAME": "${{ steps.neon.outputs.branch_name }}",
    **SHARD_SETTING,
}
ALLOWED_ENV_KEYS = (
    set(NEON_SETTINGS)
    | {"LONGBOX_CI_BRANCH_ID", "LONGBOX_CI_BRANCH_NAME", "LONGBOX_CI_SHARD"}
)
ALLOWED_ENV_VALUES = set(PROVISION_SETTINGS.values()) | set(CLEANUP_SETTINGS.values())
# Anything that would put a credential or connection string into step env.
DSN_MARKERS = (
    "postgres" + "ql://",
    "postgres" + "://",
    "LONGBOX_TEST_DSN",
    "DATABASE_URL",
    "LONGBOX_LIVE_DSN",
)


def load_workflow(name: str = "ci") -> dict[str, Any]:
    path = WORKFLOWS[name]
    assert path.is_file(), f"{path} is missing"
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(doc, dict), f"{path} did not parse as a mapping"
    return doc


def workflow_text(name: str = "ci") -> str:
    return WORKFLOWS[name].read_text(encoding="utf-8")


def triggers(doc: dict[str, Any]) -> dict[str, Any]:
    """The `on:` block. PyYAML is YAML 1.1, so a bare `on:` loads as `True`."""
    block = doc.get("on", doc.get(True))
    assert isinstance(block, dict), "no `on:` block"
    return block


def only_job(doc: dict[str, Any]) -> dict[str, Any]:
    jobs = doc["jobs"]
    assert isinstance(jobs, dict) and len(jobs) == 1, "each CI workflow has one job"
    return next(iter(jobs.values()))


def run_commands(doc: dict[str, Any]) -> list[str]:
    return [step["run"] for step in only_job(doc)["steps"] if "run" in step]


def normalized_commands(doc: dict[str, Any]) -> list[str]:
    return [" ".join(cmd.split()) for cmd in run_commands(doc)]


def uses_steps(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return [step for step in only_job(doc)["steps"] if "uses" in step]


# ---------------------------------------------------------------------------
# Shared contract: both workflows.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_triggers_are_push_main_pull_request_and_manual_dispatch(name: str) -> None:
    block = triggers(load_workflow(name))
    assert set(block) == {"push", "pull_request", "workflow_dispatch"}
    assert block["push"] == {"branches": ["main"]}
    assert block["pull_request"] in (None, {})
    assert block["workflow_dispatch"] in (None, {})


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_top_level_keys_and_permissions_are_pinned(name: str) -> None:
    doc = load_workflow(name)
    # PyYAML's YAML 1.1 resolver loads the bare `on:` key as boolean True.
    keys = {"on" if key is True else key for key in doc}
    assert keys <= ALLOWED_TOP_LEVEL, keys - ALLOWED_TOP_LEVEL
    assert doc["permissions"] == {"contents": "read"}


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_no_job_level_bypasses_or_permissions(name: str) -> None:
    doc = load_workflow(name)
    for job_name, job in doc["jobs"].items():
        assert isinstance(job, dict)
        for forbidden in ("if", "continue-on-error", "env", "permissions"):
            assert forbidden not in job, f"{name}:{job_name} sets job-level {forbidden}"
        assert set(job) == ALLOWED_JOB_KEYS[name], (
            f"{name}:{job_name} keys {sorted(job)}"
        )
        assert job["runs-on"] == "ubuntu-latest"
        for step in job["steps"]:
            assert "continue-on-error" not in step, (name, step)


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_exact_ordered_uses_allowlist(name: str) -> None:
    doc = load_workflow(name)
    assert [step["uses"] for step in uses_steps(doc)] == USES_ALLOWLIST
    assert "neondatabase" not in workflow_text(name).lower()
    for match in re.finditer(r"uses:\s*(\S+)", workflow_text(name)):
        assert match.group(1) in USES_ALLOWLIST, (name, match.group(1))


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_python_is_3_13_matching_the_dockerfile(name: str) -> None:
    steps = [
        step
        for step in uses_steps(load_workflow(name))
        if str(step["uses"]).startswith("actions/setup-python@")
    ]
    assert len(steps) == 1, "one explicit Python setup step"
    assert str(steps[0]["with"]["python-version"]) == "3.13"
    first = (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()[0]
    assert first.strip() == "FROM python:3.13-slim"


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_node_comes_from_nvmrc_26_13_0(name: str) -> None:
    assert (ROOT / ".nvmrc").read_text(encoding="utf-8").strip() == "26.13.0"
    steps = [
        step
        for step in uses_steps(load_workflow(name))
        if str(step["uses"]).startswith("actions/setup-node@")
    ]
    assert len(steps) == 1, "one Node setup step"
    assert steps[0]["with"]["node-version-file"] == ".nvmrc"


@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_workflow_never_mentions_comicvine_or_webhooks(name: str) -> None:
    text = workflow_text(name).lower()
    assert "comicvine" not in text
    assert "webhook" not in text


# ---------------------------------------------------------------------------
# CI-1 (`ci.yml`): the DB-free gate.
# ---------------------------------------------------------------------------


def test_bootstrap_installs_from_committed_manifests_and_locked_npm_ci():
    doc = load_workflow("ci")
    commands = normalized_commands(doc)
    assert any("actions/checkout@" in str(step["uses"]) for step in uses_steps(doc))
    assert doc["permissions"] == {"contents": "read"}
    assert any(
        cmd.startswith("python -m pip install") and '".[dev]"' in cmd
        for cmd in commands
    ), "Python deps install from pyproject.toml's [dev] extra"
    assert f"{NPM} ci --prefix frontend" in commands
    assert not any("npm install" in cmd for cmd in commands)


def test_ordered_run_commands_are_exactly_the_gate():
    assert normalized_commands(load_workflow("ci")) == EXPECTED_RUNS
    assert len(PURE_SPECS) == 10


def test_no_step_is_disabled_or_conditional():
    for step in only_job(load_workflow("ci"))["steps"]:
        assert "continue-on-error" not in step, step
        assert "if" not in step, step


def test_every_npm_operation_uses_the_enforced_npm_11_20_0():
    commands = normalized_commands(load_workflow("ci"))
    npm_commands = [cmd for cmd in commands if "npm" in cmd]
    assert len(npm_commands) == 4, npm_commands
    for cmd in npm_commands:
        assert NPM in cmd, cmd
        assert "npm@11.20.0" in cmd
    assert NPM_VERSION_CHECK in commands


def test_npm_version_step_fails_unless_output_is_exactly_11_20_0():
    commands = normalized_commands(load_workflow("ci"))
    assert NPM_VERSION_CHECK in commands
    # CI-2: printing the version (or running it unwrapped) exits 0 for any output;
    # the step must compare the complete command substitution to the exact string.
    assert f"{NPM} --version" not in commands
    assert NPM_VERSION_CHECK == (
        'test "$(npm exec --yes --package=npm@11.20.0 -- npm --version)" = "11.20.0"'
    )


def test_gate_requires_no_postgres_env_file_or_secrets():
    doc = load_workflow("ci")
    job = only_job(doc)
    assert "services" not in job, "no Postgres service container"
    assert not any("env" in step for step in job["steps"])
    run_text = "\n".join(run_commands(doc))
    for forbidden in ("postgres", "psql", "DATABASE_URL", ".env", "neon"):
        assert forbidden.lower() not in run_text.lower(), forbidden
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "secrets." not in text
    assert "comicvine" not in text.lower()
    assert "webhook" not in text.lower()


def test_python_direct_dependencies_and_tools_are_exact_pins():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]
    # R7: pywebpush==2.5.0 joined project.dependencies (Web Push, server side).
    assert set(project["dependencies"]) == {
        "fastapi==0.167.0",
        "psycopg[binary]==3.3.9",
        "uvicorn[standard]==0.56.0",
        "pillow==13.0.0",
        "python-dotenv==1.2.4",
        "pywebpush==2.5.0",
    }
    assert set(project["optional-dependencies"]["dev"]) == {
        "pytest==9.2.0",
        "ruff==0.17.7",
        "httpx==0.29.0",
        "pyyaml==6.0.4",
    }


def test_ruff_baseline_is_explicit_and_narrow():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    ruff = data["tool"]["ruff"]
    assert ruff["extend-exclude"] == ["scripts/archive"]
    assert "exclude" not in ruff, "extend-exclude keeps Ruff's default exclusions"
    lint = ruff["lint"]
    assert lint["select"] == ["E4", "E7", "E9", "F"]
    assert lint["ignore"] == ["E402"]


def test_frontend_manifest_pins_exact_versions_and_matches_the_lockfile_root():
    manifest = json.loads((ROOT / "frontend" / "package.json").read_text("utf-8"))
    lock = json.loads((ROOT / "frontend" / "package-lock.json").read_text("utf-8"))
    assert manifest["packageManager"] == "npm@11.20.0"
    root = lock["packages"][""]
    for section in ("dependencies", "devDependencies"):
        direct = manifest[section]
        assert direct, section
        for name, version in direct.items():
            assert version[0].isdigit(), f"{name} must be an exact version"
            assert root[section][name] == version, f"lock root metadata for {name}"
            assert lock["packages"][f"node_modules/{name}"]["version"] == version


# ---------------------------------------------------------------------------
# CI-2 (`ci-db.yml`): the disposable Neon full-suite workflow.
# ---------------------------------------------------------------------------


def test_ci_db_serializes_concurrency_without_cancelling():
    doc = load_workflow("ci-db")
    concurrency = doc.get("concurrency")
    assert isinstance(concurrency, dict), "ci-db serializes runs through concurrency"
    assert set(concurrency) == {"group", "cancel-in-progress"}
    assert concurrency["cancel-in-progress"] is False
    # One constant group across every run and ref: non-default computes do not
    # accumulate side by side, and an in-progress run is never cancelled.
    assert concurrency["group"] == "ci-db-disposable-neon"


def test_ci_db_runs_the_ordered_bootstrap_full_suite_and_cleanup():
    doc = load_workflow("ci-db")
    assert normalized_commands(doc) == CI_DB_RUNS
    assert only_job(doc)["runs-on"] == "ubuntu-latest"
    steps = only_job(doc)["steps"]
    assert steps[-1]["run"] == "python scripts/ci_neon.py cleanup"
    assert steps[-1]["name"] == "Delete the disposable Neon branch"
    assert steps[-1]["if"] == "always()"
    for step in steps[:-1]:
        assert "if" not in step, step
    provision = next(step for step in steps if step.get("id") == "neon")
    assert provision["run"] == CI_DB_SHARD_RUN
    assert steps.index(provision) == len(steps) - 2
    assert "services" not in only_job(doc)
    assert "outputs" not in only_job(doc), "no job outputs that could carry a DSN"


def test_ci_db_matrix_is_exactly_two_deterministic_shards():
    job = only_job(load_workflow("ci-db"))
    strategy = job["strategy"]
    assert set(strategy) == {"fail-fast", "max-parallel", "matrix"}
    assert strategy["fail-fast"] is False
    assert strategy["max-parallel"] == 2
    assert strategy["matrix"] == {"shard": [1, 2]}


def test_ci_db_runs_the_shard_planner_with_durations_and_shard_env():
    steps = only_job(load_workflow("ci-db"))["steps"]
    provision = next(step for step in steps if step.get("id") == "neon")
    assert "scripts/ci_shard.py run --shard ${{ matrix.shard }}" in provision["run"]
    assert "--durations=0" in provision["run"]
    assert provision["env"]["LONGBOX_CI_SHARD"] == "${{ matrix.shard }}"
    assert steps[-1]["env"]["LONGBOX_CI_SHARD"] == "${{ matrix.shard }}"


def test_ci_db_step_env_is_allowlisted_and_carries_no_dsn():
    doc = load_workflow("ci-db")
    steps = only_job(doc)["steps"]
    provision = next(step for step in steps if step.get("id") == "neon")
    cleanup = steps[-1]
    assert provision["env"] == PROVISION_SETTINGS
    assert cleanup["env"] == CLEANUP_SETTINGS
    for step in steps:
        if step is provision or step is cleanup:
            continue
        assert "env" not in step, step
    for step in (provision, cleanup):
        env = step["env"]
        assert set(env) <= ALLOWED_ENV_KEYS, set(env) - ALLOWED_ENV_KEYS
        for key, value in env.items():
            assert isinstance(value, str), (key, value)
            assert value in ALLOWED_ENV_VALUES, (key, value)
    text = workflow_text("ci-db")
    for marker in DSN_MARKERS:
        assert marker not in text, f"ci-db must never mention {marker}"
    assert "NEON_API_KEY" not in "\n".join(run_commands(doc)), "never echo the key"
    assert "secrets." in text
    assert set(re.findall(r"secrets\.(\w+)", text)) == {"NEON_API_KEY"}
    assert set(re.findall(r"inputs\.(\w+)", text)) == set()
    assert "::add-mask::" not in text, "masking belongs to the helper, not the YAML"
