"""The access gate: one signed token, one secret, no accounts.

Pure — no FastAPI, no request, no socket — so the token maths is tested without HTTP."""

from __future__ import annotations

import hashlib
import hmac
import os
import time

#: Where the owner's secret lives. Unset (or empty) means the gate is off, which
#: is the local-development mode and is announced at startup.
SECRET_ENV = "LONGBOX_SESSION_SECRET"

#: ``SameSite=None; Secure`` is what a cross-site cookie needs, and it is why
#: ``LONGBOX_COOKIE_SECURE=0`` exists: a plain-http test server cannot store a
#: Secure cookie, so the flag is a testing lever, not a deployment one.
COOKIE_SECURE_ENV = "LONGBOX_COOKIE_SECURE"

#: The frontend origin, when it is not the API's own.
WEB_ORIGIN_ENV = "LONGBOX_WEB_ORIGIN"

COOKIE_NAME = "longbox_session"

#: A browser carries the cookie; a client without a cookie jar (curl, the jsdom
#: test) carries the same credential in this header.
HEADER_NAME = "X-Longbox-Token"

#: One month. Re-pasting the secret once a month is the whole cost of no accounts.
TOKEN_TTL_SECONDS = 30 * 24 * 60 * 60

#: A minute of slack for a machine whose clock is a little ahead of ours.
CLOCK_SKEW_SECONDS = 60

#: The only paths that answer without a token. ``/session`` must be open or
#: nothing could ever obtain a cookie; ``/health`` is the liveness probe the host
#: uses before it knows anything; ``/fetches/status`` is D43's progress counter, a
#: read-only record of this process that the page polls while a fetch runs;
#: ``/covers`` (R10) is the allowlisted cover-image proxy, so a push notification's
#: large image can load without a browser session. It still fetches only
#: ``cover_proxy.ALLOWED_HOSTS``.
OPEN_PATHS = frozenset({"/health", "/session", "/fetches/status", "/covers"})

_VERSION = "v1"
_CONTEXT = "longbox-session"


def configured_secret() -> str | None:
    """The secret from the environment, or ``None`` when the gate is off."""
    value = (os.environ.get(SECRET_ENV) or "").strip()
    return value or None


def is_open_path(path: str) -> bool:
    """``/health``, ``/session``, the fetch counter and ``/covers`` answer without a token."""
    return path.rstrip("/") in OPEN_PATHS or path in OPEN_PATHS


def _digest(secret: str, issued: int) -> str:
    message = f"{_CONTEXT}:{_VERSION}:{issued}".encode()
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def issue_token(secret: str, now: float | None = None) -> str:
    """Sign the current time with the secret. One string, no state."""
    if not secret:
        raise ValueError("a secret is required to issue a token")
    issued = int(time.time() if now is None else now)
    return f"{_VERSION}.{issued}.{_digest(secret, issued)}"


def token_timestamp(token: str) -> int | None:
    """The issue time inside a well-formed token, or ``None``."""
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != _VERSION:
        return None
    try:
        return int(parts[1])
    except ValueError:
        return None


def verify_token(
    secret: str,
    token: str | None,
    now: float | None = None,
    ttl: int = TOKEN_TTL_SECONDS,
) -> bool:
    """True when ``token`` was signed by ``secret`` and is still inside its life.

    Never raises: a missing, truncated, non-numeric or unsigned token is simply
    not a session.
    """
    if not secret or not token:
        return False
    issued = token_timestamp(token)
    if issued is None:
        return False
    expected = _digest(secret, issued)
    provided = token.rsplit(".", 1)[-1]
    if not hmac.compare_digest(provided, expected):
        return False
    moment = time.time() if now is None else now
    if issued > moment + CLOCK_SKEW_SECONDS:
        return False
    return moment - issued <= ttl


def secret_matches(secret: str, candidate: str) -> bool:
    """Compare two secrets without leaking their length or content by timing."""
    if not secret or not candidate:
        return False
    return hmac.compare_digest(
        secret.encode("utf-8"), candidate.encode("utf-8")
    )


def cookie_is_secure() -> bool:
    """``Secure`` by default; ``LONGBOX_COOKIE_SECURE=0`` for a plain-http run."""
    value = (os.environ.get(COOKIE_SECURE_ENV) or "").strip().lower()
    return value not in {"0", "false", "no"}


def cookie_settings() -> dict[str, object]:
    """The attributes ``response.set_cookie`` needs for a cross-site cookie.

    ``SameSite=None`` is the point: the frontend and the API are different
    origins (0003), so a ``Lax`` cookie would be withheld on every fetch. ``None`` requires ``Secure``, so the two travel together.
    """
    return {
        "httponly": True,
        "samesite": "none",
        "secure": cookie_is_secure(),
        "path": "/",
        "max_age": TOKEN_TTL_SECONDS,
    }


def web_origin() -> str | None:
    """The frontend origin allowed to send the cookie, when it is not ours."""
    value = (os.environ.get(WEB_ORIGIN_ENV) or "").strip().rstrip("/")
    return value or None
