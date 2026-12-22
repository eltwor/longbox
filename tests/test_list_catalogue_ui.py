"""D157 done-check: the add flow's step 1 reaches the catalogue, through the real pages."""

from __future__ import annotations

import os

from support import jsdom
SPEC = "src/list_catalogue.test.tsx"


def test_d157_the_add_flow_searches_the_catalogue():
    env = os.environ.copy()
    env["NODE_ENV"] = "test"
    result = jsdom(SPEC, env=env, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
    # Six walks, all of them named: the empty query, the debounce, the two groups, the
    # fetch-then-add, the unknown volume, and the unpaired one.
    assert "6 passed" in result.stdout, result.stdout
