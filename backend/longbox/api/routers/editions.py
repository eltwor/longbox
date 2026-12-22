"""Editions: owned, kinds, contents and the fork."""

from __future__ import annotations

from typing import Literal

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
)

from longbox.api.deps import (
    Connection,
    IssueTransportDep,
    _fetch_missing_cv_plan,
    _require_edition,
)
from longbox.api.editions import (
    EditionContents,
    EditionKindState,
    EditionKindWords,
    EditionKindWrite,
    EditionsPage,
    OwnedEditions,
    OwnedState,
    clean_kind,
    kind_words,
    load_edition_contents,
    load_edition_kind,
    load_editions,
    load_owned_editions,
    store_edition_kind,
)
from longbox.api.user_editions import (
    EditionForkWrite,
    UserEditionDetail,
    fork_derived_edition,
)
from longbox.api.volumes import ReadsFetchPlan

router = APIRouter()


# --- Owned editions ---------------------------------------------------------


@router.put("/editions/{edition_id}/owned", response_model=OwnedState)
def mark_edition_owned(edition_id: int, conn: Connection) -> OwnedState:
    _require_edition(conn, edition_id)
    with conn.cursor() as cur:
        cur.execute(
            "insert into user_edition_owned (canonical_edition_id) "
            "values (%s) on conflict (canonical_edition_id) do nothing",
            (edition_id,),
        )
    conn.commit()
    return OwnedState(canonical_edition_id=edition_id, owned=True)


@router.delete("/editions/{edition_id}/owned", response_model=OwnedState)
def unmark_edition_owned(edition_id: int, conn: Connection) -> OwnedState:
    _require_edition(conn, edition_id)
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_edition_owned where canonical_edition_id = %s",
            (edition_id,),
        )
    conn.commit()
    return OwnedState(canonical_edition_id=edition_id, owned=False)


@router.get("/editions", response_model=EditionsPage)
def get_editions(
    conn: Connection,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    q: str = "",
    collection: Literal["all", "only", "exclude"] = "all",
    edition_id: int | None = Query(None, ge=1),
) -> EditionsPage:
    """Editions that reprint at least one issue the shelf holds.

    D36: `edition_id` narrows the table to one book. A `?ed=` link from a volume
    page opens that book in either tab, and Browse's rows are how it opens there.
    """
    return load_editions(conn, page, page_size, q, collection, edition_id)


@router.get("/editions/kinds", response_model=EditionKindWords)
def get_edition_kinds(conn: Connection) -> EditionKindWords:
    """The kind words this library already uses (D21, D38).

    The custom-book form offers these instead of asking the owner to spell one, and
    since D38 the list is the whole vocabulary in use: the eight derived words first,
    then every word the owner has written, alphabetically. A new word enters the list
    by being used, which is how "compact" stops being a typo and becomes a kind.
    Words only: no counts, nothing to read.
    """
    return EditionKindWords(kinds=kind_words(conn))


@router.put("/editions/{edition_id}/kind", response_model=EditionKindState)
def put_edition_kind(
    edition_id: int, conn: Connection, body: EditionKindWrite
) -> EditionKindState:
    """Set or clear this book's kind (D21, D38).

    The UI is a second writer of the same row the yaml CLI loads: one upsert, or one
    delete for `null`, and `v_edition` — being a view — already answers the new word.
    No book is created, renamed or re-derived; the override is the whole change.

    D38: the word is the owner's, not the eight's. "Compact" is stored as `compact`
    and printed as `Compact`; the only 422 is a word longer than 40 characters.
    """
    _require_edition(conn, edition_id)
    try:
        word = clean_kind(body.kind)
    except ValueError as exc:
        conn.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    state = store_edition_kind(conn, edition_id, word)
    conn.commit()
    return state


@router.get("/editions/{edition_id}/kind", response_model=EditionKindState)
def get_edition_kind(edition_id: int, conn: Connection) -> EditionKindState:
    """One book's kind, with the owner's word beside the one in force."""
    _require_edition(conn, edition_id)
    state = load_edition_kind(conn, edition_id)
    assert state is not None, "the book was required to exist"
    return state


@router.get("/editions/owned", response_model=OwnedEditions)
def get_owned_editions(conn: Connection) -> OwnedEditions:
    """The Owned tab in one read: its rows, and the header's two numbers.

    D8's panel cannot be served by `GET /editions`: that route pages the derived
    catalogue by name and knows nothing about custom books, and the panel needs
    each row's read count and a thumbnail. It is the page's first new read.
    """
    return load_owned_editions(conn)


@router.get("/editions/{edition_id}/contents", response_model=EditionContents)
def get_edition_contents(edition_id: int, conn: Connection) -> EditionContents:
    """One derived book's issues, grouped by the volume each came from."""
    payload = load_edition_contents(conn, edition_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="canonical edition not found")
    return payload


@router.post("/editions/{edition_id}/fetch-missing", response_model=ReadsFetchPlan, status_code=202)
def fetch_missing_in_edition(
    edition_id: int, conn: Connection, transport: IssueTransportDep
) -> ReadsFetchPlan:
    """D206: fetch this book's issues whose CV page is not stored yet, one click."""
    return _fetch_missing_cv_plan(conn, edition_id, custom=False, transport=transport)


@router.post("/editions/{edition_id}/fork", response_model=UserEditionDetail)
def post_edition_fork(
    edition_id: int, conn: Connection, body: EditionForkWrite
) -> UserEditionDetail:
    """D79: edit a derived book by copying it first.

    `edition_issue` is derived — a rebuild rewrites it — so a derived book's list is
    not editable in place. The first add or remove copies the book into
    `user_edition` (name, kind, cover, every issue) in one transaction and applies
    the edit to the copy. A book that already has a fork returns that fork with the
    edit applied, so the route is safe to repeat.
    """
    fork = fork_derived_edition(conn, edition_id, body.add, body.remove)
    conn.commit()
    return fork
