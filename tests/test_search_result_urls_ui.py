"""A search result carries its URL (M29).

The owner's report: on the Search tab, clicking a series result opened the volume page
while the address bar stayed at ``#/search?q=...`` — so there was no link to copy, and
Browser Back had nothing to return to.

The spec stubs ``fetch``, so this runner starts no server and passes no
``LONGBOX_API_BASE``: what is under test is the address the click writes, not what the
API answers.
"""

from __future__ import annotations

import os

from support import jsdom

SPEC = "src/search_result_urls.test.tsx"


def test_a_search_result_navigates_to_its_own_address():
    env = os.environ.copy()
    env["NODE_ENV"] = "test"
    result = jsdom(SPEC, env=env, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
    # Six walks, all named: the three groups, the modified click, Back, and the search
    # itself — which must keep working, not be traded for the URL.
    assert "6 passed" in result.stdout, result.stdout
