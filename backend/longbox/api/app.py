"""FastAPI app for the user's state: read marks, reading, favourites, tags.

This is the only non-regenerable data in Longbox. Every write keys on our own
canonical ids; source ids never appear at the wire. A read mark is a row with a
real date; there is no separate boolean.

The routes live in `longbox.api.routers`, one module per domain. This file is the
composition root: the app, the access gate, the middleware, and the order the
routers are mounted in.
"""

from __future__ import annotations

import logging
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from longbox.api import session as gate
from longbox.api.routers import (
    characters,
    covers,
    creators,
    cv_volumes,
    descriptions,
    discovery,
    editions,
    history,
    issues,
    library,
    lists,
    notifications,
    pending,
    push,
    reads,
    search,
    series,
    session,
    user_editions,
    volume_fetch,
    volumes,
)

ROOT = Path(__file__).resolve().parents[3]
load_dotenv(ROOT / ".env")

app = FastAPI(title="Longbox", version="0.1.0")

log = logging.getLogger("longbox.gate")

# --- The access gate --------------------------------------------------------
#
# One secret, one signed cookie, no accounts. `session.py` holds the maths and
# knows nothing about HTTP; this file is the only place that reads a cookie or a
# header. With no secret in the environment the gate is off and says so: that is
# the local-development mode, and the deployment must set it.
#
# Order matters. CORS is added *after* the gate because Starlette keeps the most
# recently added middleware outermost, and a browser preflight carries no
# cookies, so it has to be answered before anything asks it for a token.


@app.middleware("http")
async def require_session(request: Request, call_next):
    secret = gate.configured_secret()
    if (
        secret is None
        or request.method == "OPTIONS"
        or gate.is_open_path(request.url.path)
    ):
        return await call_next(request)
    presented = request.cookies.get(gate.COOKIE_NAME) or request.headers.get(
        gate.HEADER_NAME
    )
    if gate.verify_token(secret, presented):
        return await call_next(request)
    # The refusal names nothing: no secret, no token, no reason beyond the fact.
    return JSONResponse({"detail": "session token required"}, status_code=401)


if gate.web_origin() is not None:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[gate.web_origin()],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

if gate.configured_secret() is None:
    log.warning(
        "%s is not set: this API answers without a session token. "
        "Set it before hosting. Local development only.",
        gate.SECRET_ENV,
    )

# --- The routes -------------------------------------------------------------
#
# Mounted in the order their handlers were declared when they all lived inline,
# so a literal path that shares a shape with a parameterised one still wins the
# way it did. `POST /volumes/queue/fetch` before `POST /volumes/{id}/fetch`, and
# `/characters/most-read` before `/characters/{id}`, are the two that need it.

app.include_router(session.router)
app.include_router(library.router)
app.include_router(pending.router)
app.include_router(notifications.router)
app.include_router(push.router)
app.include_router(discovery.router)
app.include_router(volumes.router)
app.include_router(volume_fetch.router)
app.include_router(reads.router)
app.include_router(issues.router)
app.include_router(characters.router)
app.include_router(search.router)
app.include_router(creators.router)
app.include_router(series.router)
app.include_router(cv_volumes.router)
app.include_router(covers.router)
app.include_router(descriptions.router)
app.include_router(lists.router)
app.include_router(editions.router)
app.include_router(history.router)
app.include_router(user_editions.router)
