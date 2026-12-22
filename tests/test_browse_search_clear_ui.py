"""The Browse search takes the chosen book back down on the first keystroke.

The owner's report: search editions, click a result's title, and the address becomes
``#/editions?ed=<id>`` with the list narrowed to that one book and its pane open
underneath — after which the search box did nothing until "Back to results" was pressed.

The spec stubs ``fetch``, so this runner starts no server and passes no
``LONGBOX_API_BASE``: the reads the page builds (and whether they carry ``edition_id``)
are what is under test.
"""

from __future__ import annotations

import os

from support import jsdom

SPEC = "src/browse_search_clear.test.tsx"


def test_the_browse_search_clears_the_chosen_book():
    env = os.environ.copy()
    env["NODE_ENV"] = "test"
    result = jsdom(SPEC, env=env, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
    # Three walks, all of them named: the keystroke that clears, the shared link that
    # does the same, and the plain search that must not change.
    assert "3 passed" in result.stdout, result.stdout
