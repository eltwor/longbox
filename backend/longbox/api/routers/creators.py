"""Creators: the index, one creator, their volumes and their issues."""

from __future__ import annotations

from typing import Literal

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
)
from pydantic import BaseModel

from longbox.api.creators import (
    CreatorDetail,
    CreatorIssuesPage,
    CreatorPage,
    CreatorVolumes,
    creator_issues,
    creator_volumes,
    index_creators,
    load_creator,
    roles_of,
    search_creators,
)
from longbox.api.creators import (
    unknown as unknown_creator,
)
from longbox.api.deps import (
    Connection,
    _flag,
    _require_creator,
)

router = APIRouter()


class CreatorFavouriteState(BaseModel):
    canonical_creator_id: int
    favourite: bool


# --- Creators ---------------------------------------------------------------


@router.get("/creators", response_model=CreatorPage)
def get_creators(
    conn: Connection,
    q: str = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    group: Literal["all", "writer", "artist", "cover"] = "all",
    creative: bool = False,
    read_only: bool = False,
    favourites: bool = False,
    sort: Literal["name", "read"] = "name",
) -> CreatorPage:
    """Creators by name or GCD alias, from the local credit index only.

    D7's panel: `sort=read` ranks by read count, and the three toggles narrow the
    same projection the name search returns. The defaults are the M21 search, so
    nothing that already called this endpoint changes meaning.
    """
    if sort == "read" or creative or read_only or favourites or group != "all":
        return index_creators(
            conn,
            q,
            page,
            page_size,
            group=group,
            creative=creative,
            read_only=read_only,
            favourites=favourites,
            sort=sort,
        )
    return search_creators(conn, q, page, page_size)


@router.get("/creators/{creator_id}", response_model=CreatorDetail)
def get_creator(creator_id: int, conn: Connection) -> CreatorDetail:
    detail = load_creator(conn, creator_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="unknown creator")
    return detail


@router.get("/creators/{creator_id}/volumes", response_model=CreatorVolumes)
def get_creator_volumes(
    creator_id: int,
    conn: Connection,
    group: Literal["all", "writer", "artist", "cover"] = "all",
    read_only: bool = True,
) -> CreatorVolumes:
    """D7's detail pane: this creator's issues grouped by volume, in one read."""
    volumes = creator_volumes(conn, creator_id, group, read_only)
    if volumes is None:
        raise HTTPException(status_code=404, detail="unknown creator")
    return volumes


@router.get("/creators/{creator_id}/issues", response_model=CreatorIssuesPage)
def get_creator_issues(
    creator_id: int,
    conn: Connection,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    role: str | None = None,
    scope: Literal["all", "shelf"] = "all",
) -> CreatorIssuesPage:
    """The issues this creator worked on, optionally a single role."""
    if unknown_creator(conn, creator_id):
        raise HTTPException(status_code=404, detail="unknown creator")
    wanted = role.strip().lower() if role is not None else None
    if wanted is not None:
        # A role is a token from this creator's own vocabulary: the GCD credit
        # types and the ComicVine tokens already stored, nothing else.
        if not wanted or wanted not in roles_of(conn, creator_id):
            raise HTTPException(status_code=422, detail=f"unknown role {role!r}")
    return creator_issues(conn, creator_id, page, page_size, wanted, scope)


@router.get("/creators/{creator_id}/favourite", response_model=CreatorFavouriteState)
def get_creator_favourite(creator_id: int, conn: Connection) -> CreatorFavouriteState:
    _require_creator(conn, creator_id)
    return CreatorFavouriteState(
        canonical_creator_id=creator_id,
        favourite=_flag(
            conn, "user_creator_favourite", "canonical_creator_id", creator_id
        ),
    )


@router.put("/creators/{creator_id}/favourite", response_model=CreatorFavouriteState)
def set_creator_favourite(creator_id: int, conn: Connection) -> CreatorFavouriteState:
    _require_creator(conn, creator_id)
    with conn.cursor() as cur:
        cur.execute(
            "insert into user_creator_favourite (canonical_creator_id) values (%s) "
            "on conflict (canonical_creator_id) do nothing",
            (creator_id,),
        )
    return CreatorFavouriteState(canonical_creator_id=creator_id, favourite=True)


@router.delete("/creators/{creator_id}/favourite", response_model=CreatorFavouriteState)
def clear_creator_favourite(creator_id: int, conn: Connection) -> CreatorFavouriteState:
    _require_creator(conn, creator_id)
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_creator_favourite where canonical_creator_id = %s",
            (creator_id,),
        )
    return CreatorFavouriteState(canonical_creator_id=creator_id, favourite=False)
