"""M27 done-check: every API route except /health needs a signed session token."""

from __future__ import annotations

import ast
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

import httpx
import psycopg
import pytest

from collections.abc import Iterator

from support import Running as Server, jsdom, spawn


from longbox.api import session  # needs the path above

#: One random secret per run: it cannot collide with anything, and a copy left in
#: a log would be worthless.
SECRET = secrets.token_urlsafe(24)
WRONG_SECRET = secrets.token_urlsafe(24)
WEB_ORIGIN = "https://longbox.example.test"

#: The read mark the write test creates, so teardown can remove exactly it.
TOUCHED: list[int] = []


SERVER_SECRET = SECRET


@pytest.fixture(scope="module")
def server() -> Iterator[Server]:
    """The gate on, the cookie plain (this server has no TLS), and the frontend on
    another origin — the deployment shape."""
    with spawn(
        {
            "LONGBOX_WEB_ORIGIN": WEB_ORIGIN,
            "LONGBOX_SESSION_SECRET": SECRET,
            "LONGBOX_COOKIE_SECURE": "0",
        },
        deadline=30.0,
        log_level="info",
    ) as running:
        yield running


def digest(conn: psycopg.Connection, table: str) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"select count(*), md5(coalesce(string_agg(t::text, '|' "
            f"order by t::text), '')) from {table} t"
        )
        return cur.fetchone()


@pytest.fixture(scope="module", autouse=True)
def restore_user_state(db: psycopg.Connection):
    """Snapshot, and put back exactly what this module touched."""
    before = digest(db, "user_issue_read")
    yield
    with db.cursor() as cur:
        for issue_id in TOUCHED:
            cur.execute(
                "delete from user_issue_read where canonical_issue_id = %s",
                (issue_id,),
            )
    db.commit()
    assert digest(db, "user_issue_read") == before, "a read mark leaked over M27"


def unread_shelf_issue(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "select ci.id from canonical_issue ci "
            "join issue_crosswalk ic on ic.cv_issue_id = ci.cv_issue_id "
            "and ic.orphaned_at is null "
            "where not exists ("
            "  select 1 from user_issue_read r where r.canonical_issue_id = ci.id"
            ") order by ci.id limit 1"
        )
        row = cur.fetchone()
    assert row, "every shelf issue is read; nothing to write against"
    return row[0]


# --- 1. The maths, without HTTP ---------------------------------------------


def test_the_token_is_a_timestamp_and_an_hmac_of_the_secret() -> None:
    now = 1_800_000_000.0
    token = session.issue_token(SECRET, now=now)
    version, issued, signed = token.split(".")
    assert version == "v1"
    assert issued == str(int(now))
    # Recomputed here from first principles, so the test pins the construction
    # rather than trusting the module that produced it.
    expected = hmac.new(
        SECRET.encode("utf-8"),
        f"longbox-session:v1:{issued}".encode(),
        hashlib.sha256,
    ).hexdigest()
    assert signed == expected
    assert len(signed) == 64
    # The secret is an input, never an output.
    assert SECRET not in token
    assert session.token_timestamp(token) == int(now)


def test_a_valid_token_verifies_for_a_month_and_no_longer() -> None:
    now = 1_800_000_000.0
    token = session.issue_token(SECRET, now=now)
    assert session.verify_token(SECRET, token, now=now)
    assert session.verify_token(SECRET, token, now=now + session.TOKEN_TTL_SECONDS)
    assert not session.verify_token(
        SECRET, token, now=now + session.TOKEN_TTL_SECONDS + 1
    )


def test_every_refusal_is_a_false_rather_than_an_exception() -> None:
    now = 1_800_000_000.0
    token = session.issue_token(SECRET, now=now)
    version, issued, signed = token.split(".")

    # Another secret, a tampered digest, a moved timestamp, a future issue time.
    assert not session.verify_token(WRONG_SECRET, token, now=now)
    assert not session.verify_token(SECRET, f"{version}.{issued}.{'0' * 64}", now=now)
    assert not session.verify_token(SECRET, f"{version}.{int(issued) - 5}.{signed}", now=now)
    assert not session.verify_token(
        SECRET,
        session.issue_token(SECRET, now=now + session.CLOCK_SKEW_SECONDS + 1),
        now=now,
    )
    # Nothing that is not a token.
    for rubbish in ["", "v1", "v1.abc.def", "v2.1.x", "....", "a.b.c.d", None]:
        assert session.verify_token(SECRET, rubbish, now=now) is False
    # And with no secret configured there is no gate to open.
    assert session.verify_token("", token, now=now) is False


def test_the_cookie_and_the_secret_attributes(monkeypatch: pytest.MonkeyPatch) -> None:
    # A cross-site cookie must be SameSite=None, which requires Secure.
    monkeypatch.delenv(session.COOKIE_SECURE_ENV, raising=False)
    settings = session.cookie_settings()
    assert settings["samesite"] == "none"
    assert settings["secure"] is True
    assert settings["httponly"] is True
    assert settings["path"] == "/"
    assert settings["max_age"] == session.TOKEN_TTL_SECONDS

    # Plain http (the test server, a local run) needs the lever.
    monkeypatch.setenv(session.COOKIE_SECURE_ENV, "0")
    assert session.cookie_settings()["secure"] is False

    # Env parsing: blank is not a secret, and the origin is trimmed.
    monkeypatch.setenv(session.SECRET_ENV, "   ")
    assert session.configured_secret() is None
    monkeypatch.setenv(session.SECRET_ENV, "spaced ")
    assert session.configured_secret() == "spaced"
    monkeypatch.setenv(session.WEB_ORIGIN_ENV, "https://a.example/")
    assert session.web_origin() == "https://a.example"


def test_secrets_compare_in_constant_time_and_blank_never_matches() -> None:
    assert session.secret_matches(SECRET, SECRET)
    assert not session.secret_matches(SECRET, WRONG_SECRET)
    assert not session.secret_matches(SECRET, "")
    assert not session.secret_matches("", "")


def test_open_paths_are_health_session_and_the_fetch_counter() -> None:
    """D43 added the third: a page polls the counter every two seconds, and the
    numbers are a process's, not the owner's data. R10 adds the cover image route:
    a phone notification's large image is fetched outside the app's session."""
    assert session.OPEN_PATHS == frozenset(
        {"/health", "/session", "/fetches/status", "/covers"}
    )
    assert session.is_open_path("/health")
    assert session.is_open_path("/health/")
    assert session.is_open_path("/session")
    assert session.is_open_path("/fetches/status")
    assert session.is_open_path("/covers")
    assert session.is_open_path("/covers/")
    for guarded in [
        "/library",
        "/lists",
        "/issues/8/read",
        "/discovery/volumes",
        "/volumes/1/deep-fetch",
        "/reads/deep-fetch",
    ]:
        assert not session.is_open_path(guarded)


def test_the_module_holds_no_http_at_all() -> None:
    """The claim says "one pure module"; this pins that it stays pure."""
    tree = ast.parse(Path(session.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported == {"__future__", "hashlib", "hmac", "os", "time"}, imported


# --- 2. The gate, over HTTP --------------------------------------------------


def test_health_is_open_and_says_the_gate_is_on(server: Server) -> None:
    response = httpx.get(f"{server.base}/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "gate": "on"}


def test_a_read_without_the_token_is_a_401(server: Server) -> None:
    for path in ["/library", "/discovery/volumes", "/lists", "/characters"]:
        response = httpx.get(f"{server.base}{path}")
        assert response.status_code == 401, path
        assert response.json() == {"detail": "session token required"}


def test_a_write_without_the_token_is_a_401_and_writes_nothing(
    server: Server, db: psycopg.Connection
) -> None:
    issue_id = unread_shelf_issue(db)
    response = httpx.put(f"{server.base}/issues/{issue_id}/read")
    assert response.status_code == 401
    with db.cursor() as cur:
        cur.execute(
            "select 1 from user_issue_read where canonical_issue_id = %s",
            (issue_id,),
        )
        assert cur.fetchone() is None, "a refused write still wrote"


def test_the_cookie_opens_a_read_and_a_write(
    server: Server, db: psycopg.Connection
) -> None:
    issue_id = unread_shelf_issue(db)
    TOUCHED.append(issue_id)

    # A client with a cookie jar, which is what a browser is.
    with httpx.Client(base_url=server.base, timeout=30.0) as client:
        opened = client.post("/session", json={"secret": SECRET})
        assert opened.status_code == 200
        state = opened.json()
        assert state["in_session"] is True
        assert session.verify_token(SECRET, state["token"])

        cookie = opened.headers["set-cookie"].lower()
        assert f"{session.COOKIE_NAME}=" in cookie
        assert "httponly" in cookie
        assert "samesite=none" in cookie
        assert f"max-age={session.TOKEN_TTL_SECONDS}" in cookie
        assert client.cookies.get(session.COOKIE_NAME) is not None

        read = client.get("/library")
        assert read.status_code == 200
        assert read.json()["issues"], "the library came back empty"

        wrote = client.put(f"/issues/{issue_id}/read")
        assert wrote.status_code == 200
        assert wrote.json()["read"] is True

        cleared = client.delete(f"/issues/{issue_id}/read")
        assert cleared.status_code == 200
        assert cleared.json()["read"] is False

    with db.cursor() as cur:
        cur.execute(
            "select 1 from user_issue_read where canonical_issue_id = %s",
            (issue_id,),
        )
        assert cur.fetchone() is None

    # Closing the session drops the cookie and is open to an expired caller.
    with httpx.Client(base_url=server.base, timeout=30.0) as client:
        client.post("/session", json={"secret": SECRET})
        assert client.delete("/session").status_code == 200
        assert client.cookies.get(session.COOKIE_NAME) is None
        assert client.get("/library").status_code == 401


def test_the_header_carries_the_same_credential(server: Server) -> None:
    token = session.issue_token(SECRET)
    response = httpx.get(
        f"{server.base}/library", headers={session.HEADER_NAME: token}, timeout=30.0
    )
    assert response.status_code == 200
    bad = httpx.get(
        f"{server.base}/library",
        headers={session.HEADER_NAME: "v1.1." + "0" * 64},
        timeout=30.0,
    )
    assert bad.status_code == 401


def test_a_wrong_secret_is_refused_and_nothing_leaks(server: Server) -> None:
    response = httpx.post(f"{server.base}/session", json={"secret": WRONG_SECRET})
    assert response.status_code == 401
    assert response.json() == {"detail": "wrong secret"}
    assert SECRET not in response.text
    assert WRONG_SECRET not in response.text
    assert not any(header.lower() == "set-cookie" for header in response.headers)

    # A tampered and an expired token are refused the same way.
    good = session.issue_token(SECRET)
    tampered = good[:-1] + ("0" if good[-1] != "0" else "1")
    assert (
        httpx.get(
            f"{server.base}/library",
            headers={session.HEADER_NAME: tampered},
            timeout=30.0,
        ).status_code
        == 401
    )
    expired = session.issue_token(SECRET, now=time.time() - session.TOKEN_TTL_SECONDS - 60)
    stale = httpx.get(
        f"{server.base}/library", headers={session.HEADER_NAME: expired}, timeout=30.0
    )
    assert stale.status_code == 401

    # Not in any body, and not in a single line the server wrote about any of it.
    log = server.log()
    assert "POST /session" in log and "/library" in log
    assert SECRET not in log
    assert WRONG_SECRET not in log
    assert good not in log


def test_cors_lets_the_pages_origin_send_the_cookie(server: Server) -> None:
    preflight = httpx.request(
        "OPTIONS",
        f"{server.base}/library",
        headers={
            "Origin": WEB_ORIGIN,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "content-type,x-longbox-token",
        },
    )
    assert preflight.status_code in {200, 204}
    assert preflight.headers["access-control-allow-origin"] == WEB_ORIGIN
    assert preflight.headers["access-control-allow-credentials"] == "true"

    # The refusal is readable by the page rather than a CORS error, so the panel
    # can tell "you are not signed in" from "the API is down".
    refused = httpx.get(f"{server.base}/library", headers={"Origin": WEB_ORIGIN})
    assert refused.status_code == 401
    assert refused.headers["access-control-allow-origin"] == WEB_ORIGIN

    allowed = httpx.get(
        f"{server.base}/library",
        headers={"Origin": WEB_ORIGIN, session.HEADER_NAME: session.issue_token(SECRET)},
        timeout=30.0,
    )
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == WEB_ORIGIN


def test_serving_the_gate_touches_no_comicvine_budget(server: Server, db: psycopg.Connection) -> None:
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        before = cur.fetchone()[0]
    httpx.get(f"{server.base}/library")
    httpx.get(f"{server.base}/health")
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == before


# --- 3. The gate, in the page ------------------------------------------------


def test_the_page_asks_for_the_secret_and_then_opens(server: Server) -> None:
    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": server.base,
            "LONGBOX_TEST_SECRET": SECRET,
        }
    )
    result = jsdom("src/session.test.tsx", env=env, timeout=600)
    calls: list[dict] = []
    for line in result.stdout.splitlines():
        if "REQUESTS" in line:
            print(line.strip())
            calls = json.loads(line.split("REQUESTS", 1)[1].strip())
    assert result.returncode == 0, result.stdout + result.stderr

    # P1: the exact /library path stays off the wire on this visit — the full
    # shelf is read neither before the gate nor after it. The gallery is the
    # Library's own read: refused once, answered once the unlock remounts the
    # app. (The log is in finish order, so the spec asserts the gallery by path
    # and waits for it; this wrapper reads the same finished log.)
    library = [call for call in calls if call["url"].endswith("/library")]
    assert library == []
    gallery = [call for call in calls if call["url"].endswith("/library/gallery")]
    assert [call["status"] for call in gallery] == [401, 200]
    sessions = [call for call in calls if call["url"].endswith("/session")]
    assert [call["status"] for call in sessions] == [401, 200]
    # Nothing the page logged carries the secret.
    assert SECRET not in result.stdout
    assert SECRET not in server.log()


# --- 4. P1: the startup shelf, in the regular suite ---------------------------


def test_the_startup_shelf_spec_runs_without_a_server() -> None:
    """P1's mocked spec: the seven routes render with zero exact /library reads.

    The spec replaces `fetch` and names no server, so this runner starts none and
    passes no LONGBOX_API_BASE — the same shape as the browse-search runner. It
    lives here so the regular suite exercises the spec, not only a manual
    `npx vitest run`.
    """
    env = os.environ.copy()
    env["NODE_ENV"] = "test"
    result = jsdom("src/startup_shelf.test.tsx", env=env, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "passed" in result.stdout, result.stdout
