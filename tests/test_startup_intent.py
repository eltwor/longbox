"""P6a done-check: Library startup spends requests on the gallery and the bell only.

The spec (frontend/src/startup_intent.test.tsx) mounts the real `App` against a
real uvicorn with a pass-through recorder and counts what the browser puts on the
wire: default and direct Library startup (gallery + unread bell, no unsolicited
History/Discover/Editions read, no size-48 request, never the full shelf), direct
routes keeping their own reads, Discover's first page at the real size 50 with
page 2 warmed behind it, and the first navigation with and without intent. This
module gate-checks the P6A-MEASURE lines the spec prints and proves the run
spent no ComicVine budget.
"""

from __future__ import annotations

import json
import os

import httpx
import psycopg

from support import jsdom, printed, token as _token

SECRET = "p6a-startup-intent-secret"

SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": None}


def request_log_mark(db: psycopg.Connection) -> tuple[int, int]:
    with db.cursor() as cur:
        cur.execute("select count(*), coalesce(max(id), 0) from cv.request_log")
        count, newest = cur.fetchone()
    return int(count), int(newest)


def test_the_startup_spends_requests_on_the_gallery_and_the_bell_only(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    before = request_log_mark(db)
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
        }
    )
    result = jsdom("src/startup_intent.test.tsx", env=env, timeout=900)

    measures = {}
    for line in printed(result, "P6A-MEASURE"):
        payload = json.loads(line.split("P6A-MEASURE", 1)[1].strip())
        measures[payload.pop("case")] = payload

    assert result.returncode == 0, result.stdout + result.stderr
    assert set(measures) == {
        "default-startup",
        "direct-library",
        "direct-history",
        "discover-direct",
        "nav-without-intent",
        "nav-with-intent",
    }, f"the spec printed cases {sorted(measures)}"

    # Startup, default and direct: the gallery and the bell, and nothing else.
    for case in ("default-startup", "direct-library"):
        startup = measures[case]
        assert startup["gallery"] == 1, (case, startup)
        assert startup["bell"] == 1, (case, startup)
        assert startup["history"] == 0, (case, startup)
        assert startup["discover"] == 0, (case, startup)
        assert startup["editions"] == 0, (case, startup)
        assert startup["pageSize48"] == 0, (case, startup)
        assert startup["shelf"] == 0, (case, startup)

    # Direct routes keep their own reads; Discover asks the real size 50 and
    # warms page 2, and no size-48 request exists anywhere.
    assert measures["direct-history"]["historyMonths"] >= 1
    discover = measures["discover-direct"]
    assert discover["pageSize48"] == 0, discover
    assert discover["page1Size50"] >= 1, discover
    assert discover["page2Size50"] >= 1, discover

    # The first navigation without intent: nothing before the click, the view's
    # own cold read after it. With intent: the hover warmed the page, the body
    # was cached at click time, and the click cost only the one revalidate.
    without = measures["nav-without-intent"]
    assert without["beforeClick"] == 0, without
    assert without["page1AfterClick"] == 1, without
    assert without["page2"] >= 1, without
    with_intent = measures["nav-with-intent"]
    assert with_intent["beforeClick"] == 1, with_intent
    assert with_intent["cachedAtClick"] is True, with_intent
    assert with_intent["page1Total"] == 2, with_intent
    assert with_intent["page2"] >= 1, with_intent

    assert request_log_mark(db) == before, "a view asked a source for something"
