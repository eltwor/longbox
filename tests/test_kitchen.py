"""D1 done-check: the kit exists, renders at three widths, and is dev-only."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import psycopg
import pytest

from support import BACKEND, FRONTEND, ROOT

#: M27 is live, so the server this test starts wants a secret. The kitchen never
#: uses it; the library route in the second Vitest test does get refused, which is
#: the honest state of an unauthenticated tab.
SECRET = "d1-kitchen-secret"

#: The user's own state. D1 may not touch it.
USER_TABLES = (
    "user_issue_read",
    "user_series_reading",
    "user_series_favourite",
    "user_series_tag",
    "user_edition_owned",
    "user_reading_list",
    "user_reading_list_issue",
    "user_edition",
    "user_edition_issue",
    "user_creator_favourite",
)


SERVER_SECRET = SECRET
SERVER_DEADLINE = 30.0


def digest(conn: psycopg.Connection, table: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by t::text), '')) from {table} t"
        )
        return cur.fetchone()


@pytest.fixture(scope="module", autouse=True)
def untouched_user_state(db: psycopg.Connection):
    before = {table: digest(db, table) for table in USER_TABLES}
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = cur.fetchone()[0]
    yield
    after = {table: digest(db, table) for table in USER_TABLES}
    assert after == before, "D1 wrote to a user table"
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == log_before, "D1 spent ComicVine budget"


def vitest(files: list[str], env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    binary = shutil.which("node")
    assert binary, "node is not installed"
    runner = FRONTEND / "node_modules" / "vitest" / "vitest.mjs"
    assert runner.exists(), "frontend dependencies are not installed; run npm install"
    env = os.environ.copy()
    env["NODE_ENV"] = "test"
    env.update(env_extra or {})
    return subprocess.run(
        [binary, str(runner), "run", *files],
        cwd=FRONTEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )


def test_the_kitchen_renders_every_component(server: str) -> None:
    result = vitest(["src/kitchen.test.tsx"], {"LONGBOX_API_BASE": server})
    printed = [line for line in result.stdout.splitlines() if "RENDERED" in line]
    assert result.returncode == 0, result.stdout + result.stderr
    assert printed, "the kitchen test printed no component count"
    # The count is the component list's own length, so this cannot go quietly
    # stale: D1 shipped 22, and D0d added the figure strip, the section heading
    # and the empty state.
    count = re.search(r"RENDERED (\d+) components × 3 layouts", printed[0])
    assert count, printed[0]
    assert int(count.group(1)) >= 25, printed[0]
    print(printed[0].strip())


def test_the_kitchen_renders_every_d0c_pattern(server: str) -> None:
    """D0d's claim: every pattern D0c wrote is on the kitchen, at all three widths."""
    result = vitest(["src/kitchen.test.tsx"], {"LONGBOX_API_BASE": server})
    assert result.returncode == 0, result.stdout + result.stderr
    printed = [line for line in result.stdout.splitlines() if "PATTERNS" in line]
    assert printed, "the kitchen test printed no pattern list"
    line = printed[0]
    for pattern in (
        "type-roles",
        "serif-figures",
        "figure-strip",
        "gallery-card",
        "gallery-wall",
        "monogram",
        "day-strip",
        "empty-state",
    ):
        assert pattern in line, f"the kitchen lost the {pattern} pattern"
    assert "× 3 layouts" in line
    print(line.strip())


def test_the_pure_logic_has_unit_tests() -> None:
    # The trailing slash matters: vitest filters by substring, so "src/lib"
    # also collects "src/library_gallery.test.tsx", which needs a live server.
    result = vitest(["src/lib/"])
    assert result.returncode == 0, result.stdout + result.stderr
    # Vitest colours its output, including the numbers; strip before matching.
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
    # 18 assertions across the two pure modules, at the time of writing.
    match = re.search(r"Tests\s+(\d+) passed", plain)
    assert match, plain
    assert int(match.group(1)) >= 18
    print(f"unit tests: {match.group(1)} passed")


def test_the_motion_foundation_has_unit_tests() -> None:
    """D57: the primitives, reduced motion and the navigate wrapper, without a server."""
    result = vitest(["src/motion_foundation.test.tsx"])
    assert result.returncode == 0, result.stdout + result.stderr
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
    match = re.search(r"Tests\s+(\d+) passed", plain)
    assert match, plain
    assert int(match.group(1)) >= 19
    print(f"motion foundation: {match.group(1)} passed")


def test_removing_the_token_block_still_fails_the_stylesheet_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = importlib.util.spec_from_file_location(
        "test_frontend_tokens", ROOT / "tests" / "test_frontend_tokens.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    css = (FRONTEND / "src" / "index.css").read_text(encoding="utf-8")
    assert "@theme" in css
    stripped = re.sub(r"@theme\s*\{.*?\}", "", css, flags=re.DOTALL)
    copy = tmp_path / "index.css"
    copy.write_text(stripped, encoding="utf-8")

    monkeypatch.setattr(module, "CSS", copy)
    with pytest.raises(AssertionError):
        module.test_theme_tokens_are_declared_exactly()

    # And the real stylesheet still passes, so the copy is what failed.
    monkeypatch.setattr(module, "CSS", FRONTEND / "src" / "index.css")
    module.test_theme_tokens_are_declared_exactly()


def test_the_kitchen_is_not_in_the_production_bundle() -> None:
    binary = shutil.which("node")
    assert binary, "node is not installed"
    vite = FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"
    assert vite.exists(), "frontend dependencies are not installed; run npm install"

    tsc = subprocess.run(
        [binary, str(FRONTEND / "node_modules" / "typescript" / "bin" / "tsc"), "--noEmit"],
        cwd=FRONTEND,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert tsc.returncode == 0, tsc.stdout + tsc.stderr

    build = subprocess.run(
        [binary, str(vite), "build"],
        cwd=FRONTEND,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert build.returncode == 0, build.stdout + build.stderr

    bundle = "\n".join(
        path.read_text(encoding="utf-8", errors="ignore")
        for path in (FRONTEND / "dist" / "assets").glob("*.js")
    )
    assert bundle, "the build produced no javascript"
    assert "data-kitchen" not in bundle
    assert "Kitchen" not in bundle

def token_for(server: str) -> str:
    """A session token from the real gate: M27 is live on this server too."""
    with httpx.Client(base_url=server, timeout=30.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        for cookie in http.cookies.jar:
            if cookie.name == "longbox_session":
                return str(cookie.value)
    raise AssertionError("the session response set no token")


def test_the_kitchen_links_to_the_tint_prototype() -> None:
    """D98: the prototype has a door, and it is the address `App` answers on."""
    app = (FRONTEND / "src" / "App.tsx").read_text(encoding="utf-8")
    kitchen = (FRONTEND / "src" / "kitchen" / "Kitchen.tsx").read_text(encoding="utf-8")
    assert 'export const TINT_PATH = "/__kitchen/tint";' in app
    assert "route.path === TINT_PATH" in app, "App has no branch for the tint path"
    assert 'href="#/__kitchen/tint"' in kitchen, "the kitchen lost the tint link"
    assert 'data-kit-tint-reel' in kitchen
    assert "DEV" in app.split("TINT_PATH")[0], "the tint route is not behind the DEV gate"


def test_the_tint_reel_draws_real_shelf_volumes(server: str) -> None:
    """D98's jsdom half: the prototype renders real volumes in their own colours."""
    url = os.environ.get("DATABASE_URL")
    assert url, "DATABASE_URL is not set"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
    tints = subprocess.run(
        [sys.executable, "-m", "longbox.tints", "--shelf", "--limit", "6"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert tints.returncode == 0, tints.stdout + tints.stderr
    report = json.loads(tints.stdout.strip().splitlines()[-1])
    print("tints:", report)
    assert report["volumes"] == 6, report

    with psycopg.connect(url) as conn, conn.cursor() as cur:
        cur.execute(
            "select count(*) from ("
            "  select cv.cv_volume_id, cv.tint"
            "    from canonical_series cs"
            "    join cv.catalog_volume cv on cv.cv_volume_id = cs.cv_volume_id"
            "   order by cs.id limit 6"
            ") shelf where shelf.tint is not null"
        )
        tinted = int(cur.fetchone()[0])
    assert tinted == 6, f"only {tinted} of the first six shelf volumes got a tint"

    result = vitest(
        ["src/kitchen/tint_reel.test.tsx"],
        {
            "LONGBOX_API_BASE": server,
            "LONGBOX_TEST_TOKEN": token_for(server),
            "LONGBOX_TEST_TINT_VOLUMES": "6",
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
    print("tint reel: rendered")
