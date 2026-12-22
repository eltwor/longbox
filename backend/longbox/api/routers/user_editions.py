"""Custom editions: the books typed in by hand."""

from __future__ import annotations

from fastapi import (
    APIRouter,
    HTTPException,
    Response,
)

from longbox.api.deps import (
    Connection,
    IssueTransportDep,
    OwnedWrite,
    _fetch_missing_cv_plan,
)
from longbox.api.editions import (
    EditionContents,
    load_edition_contents,
)
from longbox.api.user_editions import (
    UserEditionBatch,
    UserEditionBatchWrite,
    UserEditionDetail,
    UserEditionEntry,
    UserEditionEntryWrite,
    UserEditionOwnedState,
    UserEditionPatch,
    UserEditionSummary,
    UserEditionWrite,
    add_user_edition_issue,
    add_user_edition_issues,
    create_user_edition,
    delete_user_edition,
    list_user_editions,
    load_user_edition,
    remove_user_edition_issue,
    set_user_edition_owned,
    update_user_edition,
)
from longbox.api.volumes import ReadsFetchPlan

router = APIRouter()


# --- Custom editions -------------------------------------------------------
#
# A custom edition is a book I typed in: the reprint graph cannot describe a
# reading unit that spans volumes, and cannot describe a book nobody indexed.
# These routes key on `user_edition.id`, a different id space from
# `canonical_edition.id`, and they never write a derived table.


@router.get("/user-editions", response_model=list[UserEditionSummary])
def get_user_editions(conn: Connection) -> list[UserEditionSummary]:
    return list_user_editions(conn)


@router.post("/user-editions", response_model=UserEditionSummary, status_code=201)
def post_user_edition(
    conn: Connection, body: UserEditionWrite
) -> UserEditionSummary:
    edition = create_user_edition(conn, body.name, body.format)
    conn.commit()
    return edition


@router.get("/user-editions/{edition_id}", response_model=UserEditionDetail)
def get_user_edition(edition_id: int, conn: Connection) -> UserEditionDetail:
    return load_user_edition(conn, edition_id)


@router.put("/user-editions/{edition_id}", response_model=UserEditionSummary)
def put_user_edition(
    edition_id: int, conn: Connection, body: UserEditionPatch
) -> UserEditionSummary:
    edition = update_user_edition(conn, edition_id, body)
    conn.commit()
    return edition


@router.delete("/user-editions/{edition_id}", status_code=204)
def delete_custom_edition(edition_id: int, conn: Connection) -> Response:
    delete_user_edition(conn, edition_id)
    conn.commit()
    return Response(status_code=204)


@router.put("/user-editions/{edition_id}/owned", response_model=UserEditionOwnedState)
def put_user_edition_owned(
    edition_id: int, conn: Connection, body: OwnedWrite
) -> UserEditionOwnedState:
    state = set_user_edition_owned(conn, edition_id, body.owned)
    conn.commit()
    return state


@router.get("/user-editions/{edition_id}/contents", response_model=EditionContents)
def get_user_edition_contents(edition_id: int, conn: Connection) -> EditionContents:
    """One custom book's issues, in the same shape a derived book answers.

    Two id spaces, one pane: D8's detail list does not care which kind of book it
    is drawing, so neither does the row shape.
    """
    payload = load_edition_contents(conn, edition_id, custom=True)
    if payload is None:
        raise HTTPException(status_code=404, detail="user edition not found")
    return payload


@router.post(
    "/user-editions/{edition_id}/fetch-missing", response_model=ReadsFetchPlan, status_code=202
)
def fetch_missing_in_user_edition(
    edition_id: int, conn: Connection, transport: IssueTransportDep
) -> ReadsFetchPlan:
    """D206: the custom book's own variant of the same one-click fetch."""
    return _fetch_missing_cv_plan(conn, edition_id, custom=True, transport=transport)


@router.post(
    "/user-editions/{edition_id}/issues",
    response_model=UserEditionEntry,
    status_code=201,
)
def post_user_edition_issue(
    edition_id: int,
    conn: Connection,
    response: Response,
    body: UserEditionEntryWrite,
) -> UserEditionEntry:
    entry, created = add_user_edition_issue(
        conn, edition_id, body.canonical_issue_id, body.position
    )
    conn.commit()
    # The route declares 201; an injected Response starts at 200 and wins, so
    # the re-add path sets it back explicitly.
    response.status_code = 201 if created else 200
    return entry


@router.delete("/user-editions/{edition_id}/issues/{issue_id}", status_code=204)
def delete_user_edition_issue(
    edition_id: int, issue_id: int, conn: Connection
) -> Response:
    remove_user_edition_issue(conn, edition_id, issue_id)
    conn.commit()
    return Response(status_code=204)


@router.post("/user-editions/{edition_id}/issues/batch", response_model=UserEditionBatch)
def post_user_edition_issues(
    edition_id: int, conn: Connection, body: UserEditionBatchWrite
) -> UserEditionBatch:
    """D79: the picker's multi-select — one request for N issues, one transaction."""
    batch = add_user_edition_issues(conn, edition_id, body.canonical_issue_ids)
    conn.commit()
    return batch
