"""Characters: the index, one character, its volumes and its issues."""

from __future__ import annotations

import os
from typing import Literal

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
)

from longbox.api import fetch_jobs
from longbox.api.characters import (
    CharacterDetail,
    CharacterIssuesPage,
    CharacterPage,
    CharacterVolumes,
    CoOccurrencePage,
    MostReadPage,
    character_issues,
    character_volumes,
    co_occurrence,
    image_target,
    load_character,
    most_read,
    search_characters,
)
from longbox.api.characters import (
    unknown as unknown_character,
)
from longbox.api.deps import (
    RUNNING_REASON,
    CharacterTransportDep,
    Connection,
)
from longbox.api.volumes import FetchPlan
from longbox.comicvine.client import RequestBudget

router = APIRouter()


# --- Characters -------------------------------------------------------------


@router.get("/characters", response_model=CharacterPage)
def get_characters(
    conn: Connection,
    q: str = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    scope: Literal["all", "shelf", "catalog"] = "all",
) -> CharacterPage:
    """Characters by name or alias, from the local index only.

    D5 adds `scope`: `shelf` keeps the characters you own something of, `catalog`
    the ones you do not, and the response carries both counts so the typeahead can
    offer the overflow instead of silently hiding it.
    """
    return search_characters(conn, q, page, page_size, scope)


# Declared before `/characters/{character_id}`, for the same reason as co-occur
# below: a route with a word in the id position must be tried first, or FastAPI
# reads the word as an integer id and answers 422.
@router.get("/characters/most-read", response_model=MostReadPage)
def get_most_read(
    conn: Connection,
    limit: int = Query(24, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> MostReadPage:
    """The characters this shelf has read most of, for the landing's grid."""
    return most_read(conn, limit, offset)


@router.get("/characters/co-occur/volumes", response_model=CharacterVolumes)
def get_co_occurrence_volumes(
    conn: Connection,
    a: int,
    b: int,
    scope: Literal["all", "shelf"] = "shelf",
) -> CharacterVolumes:
    """The issues two characters share, grouped by volume (D5)."""
    for character_id in (a, b):
        if unknown_character(conn, character_id):
            raise HTTPException(
                status_code=422, detail=f"unknown character {character_id}"
            )
    if a == b:
        raise HTTPException(
            status_code=422, detail="a pair needs two different characters"
        )
    return character_volumes(conn, a, b, scope)


@router.get("/characters/{character_id}/volumes", response_model=CharacterVolumes)
def get_character_volumes(
    character_id: int,
    conn: Connection,
    scope: Literal["all", "shelf"] = "shelf",
) -> CharacterVolumes:
    """One character's issues, grouped by volume (D5's grouped result list)."""
    if unknown_character(conn, character_id):
        raise HTTPException(status_code=404, detail="unknown character")
    return character_volumes(conn, character_id, None, scope)


# Declared before `/characters/{character_id}`, or "co-occur" would be read as an
# integer id and answered with a 422 instead of the intersection.
@router.get("/characters/co-occur", response_model=CoOccurrencePage)
def get_co_occurrence(
    conn: Connection,
    a: int,
    b: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
) -> CoOccurrencePage:
    """Issues both characters appear in: a set intersection over local tables."""
    for character_id in (a, b):
        if unknown_character(conn, character_id):
            raise HTTPException(
                status_code=422, detail=f"unknown character {character_id}"
            )
    return co_occurrence(conn, a, b, page, page_size)


@router.get("/characters/{character_id}", response_model=CharacterDetail)
def get_character(character_id: int, conn: Connection) -> CharacterDetail:
    detail = load_character(conn, character_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="unknown character")
    return detail


@router.post(
    "/characters/{character_id}/fetch-image", response_model=FetchPlan, status_code=202
)
def fetch_character_image(
    character_id: int,
    conn: Connection,
    transport: CharacterTransportDep,
) -> FetchPlan:
    """One character's portrait, in one budgeted call (D41).

    The bulk pull batches a hundred ids per list call; this is the other case, a
    character whose page is open and whose portrait no run has reached yet. One
    `character/4005-<id>/` page through the same client, the same rolling-hour
    budget and the same store, so the sentinel and the "only a null column is
    written" rule are the bulk path's own and there is no second way to fetch a
    portrait.

    A refusal is a 202 with `queued: false` and a reason, the shape every fetch
    here answers with: already imaged, no ComicVine row, no key, a full rolling
    hour, or a client error. Nothing is written when the answer is no.
    """
    target = image_target(conn, character_id)
    if target is None:
        raise HTTPException(status_code=404, detail="unknown character")
    cv_character_id, portrait = target
    if cv_character_id is None:
        return FetchPlan(
            planned_calls=0,
            queued=False,
            reason="this character has no ComicVine row to ask",
        )
    if portrait is not None:
        return FetchPlan(planned_calls=0, queued=False, reason="already imaged")

    probe = RequestBudget(conn)
    used = probe.hourly_count()
    if used + 1 > probe.limit:
        return FetchPlan(
            planned_calls=1,
            queued=False,
            reason=f"rolling hour is full ({used}/{probe.limit})",
        )

    api_key = os.environ.get("COMICVINE_API_KEY")
    if transport is None and not api_key:
        return FetchPlan(
            planned_calls=1,
            queued=False,
            reason="COMICVINE_API_KEY is not set",
        )

    # D43: the character fetch is a deep fetch like the other two, so it takes the
    # same slot. One call, one job, the same counters the page polls.
    try:
        job = fetch_jobs.start("character", "this character", total=1)
    except fetch_jobs.Busy:
        return FetchPlan(planned_calls=1, queued=False, reason=RUNNING_REASON)
    fetch_jobs.launch(
        job,
        fetch_jobs.run_character,
        cv_character_id=cv_character_id,
        transport=transport,
        api_key=api_key,
    )
    return FetchPlan(planned_calls=1, queued=True)


@router.get("/characters/{character_id}/issues", response_model=CharacterIssuesPage)
def get_character_issues(
    character_id: int,
    conn: Connection,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    scope: Literal["all", "shelf"] = "all",
) -> CharacterIssuesPage:
    """Every issue the character appears in, owned or not."""
    if unknown_character(conn, character_id):
        raise HTTPException(status_code=404, detail="unknown character")
    return character_issues(conn, character_id, page, page_size, scope)
