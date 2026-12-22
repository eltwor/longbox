"""The gate's own routes: /health and /session."""

from __future__ import annotations

import time
from datetime import datetime

from fastapi import (
    APIRouter,
    HTTPException,
    Response,
)
from pydantic import BaseModel

from longbox.api import session as gate

router = APIRouter()


class SessionWrite(BaseModel):
    secret: str


class SessionState(BaseModel):
    in_session: bool
    expires_at: datetime
    #: The same credential the cookie carries, for a client with no cookie jar.
    token: str


@router.get("/health")
def health() -> dict[str, str]:
    """Open, and honest about which mode it is in."""
    gated = gate.configured_secret() is not None
    return {"status": "ok", "gate": "on" if gated else "off"}


@router.post("/session", response_model=SessionState)
def open_session(body: SessionWrite, response: Response) -> SessionState:
    """Exchange the secret for a month-long token, set as a cookie.

    A wrong secret is a 401 whose body says nothing about the right one. The
    secret is compared in constant time and never logged; the token is signed,
    not stored, so there is no session table and no session id to leak.
    """
    secret = gate.configured_secret()
    if secret is None:
        raise HTTPException(
            status_code=409, detail="this API is not gated: no secret is set"
        )
    if not gate.secret_matches(secret, body.secret):
        raise HTTPException(status_code=401, detail="wrong secret")
    token = gate.issue_token(secret)
    response.set_cookie(gate.COOKIE_NAME, token, **gate.cookie_settings())
    expires = datetime.fromtimestamp(time.time() + gate.TOKEN_TTL_SECONDS)
    return SessionState(in_session=True, expires_at=expires, token=token)


@router.delete("/session", response_model=dict[str, bool])
def close_session(response: Response) -> dict[str, bool]:
    """Forget the cookie. Open to a caller whose token has already expired."""
    response.delete_cookie(
        gate.COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="none",
        secure=gate.cookie_is_secure(),
    )
    return {"in_session": False}
