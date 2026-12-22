"""Reading history, its months and its CSV export."""

from __future__ import annotations

from datetime import date

from fastapi import (
    APIRouter,
    HTTPException,
    Response,
)

from longbox.api.deps import Connection
from longbox.api.editions import (
    HistoryMonthsResponse,
    HistoryResponse,
    ReadViaOptions,
    ReadViaResult,
    history_csv,
    load_history,
    load_history_months,
    read_via_options,
    set_group_read_via,
)
from longbox.api.editions import (
    ReadViaWrite as HistoryReadViaWrite,
)

router = APIRouter()


@router.get("/history", response_model=HistoryResponse)
def get_history(
    conn: Connection,
    month: str | None = None,
) -> HistoryResponse:
    """Read issues of one month, grouped by the most specific edition owned.

    No `month` at all means the current month; an empty or malformed one is a
    422, because "" is not a month the caller can have meant.
    """
    if month is None:
        month = date.today().strftime("%Y-%m")
    try:
        return load_history(conn, month)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.get("/history/months", response_model=HistoryMonthsResponse)
def get_history_months(conn: Connection) -> HistoryMonthsResponse:
    """Every month the owner has read in, newest first, with the totals.

    D2's one new aggregate: the page is five month accordions and a header that
    counts them, and the single-month route above cannot answer either question
    without asking five times and adding up in the browser.
    """
    return load_history_months(conn)


@router.get("/history/read-via", response_model=ReadViaOptions)
def get_history_read_via(conn: Connection, month: str, group: str) -> ReadViaOptions:
    """The books one History group's reads could be credited to (D23).

    Read when the reader opens the group's picker, not with the page: the answer is
    only interesting for one group at a time, and 5 months of groups would be a lot
    of rows nobody asked for.
    """
    try:
        return read_via_options(conn, month, group)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.put("/history/read-via", response_model=ReadViaResult)
def put_history_read_via(conn: Connection, body: HistoryReadViaWrite) -> ReadViaResult:
    """Credit every read in one month's group to one book, or take it back (D23).

    The group is the unit because that is what the reader clicked: "these ten reads,
    I read them in the omnibus". The book may be one the owner does not own — an
    omnibus read from a library is still the book the reads went through, and
    `v_read_group` follows an override to any book that holds the issue. What the
    route will not do is claim a read for a book that does not hold it; those stay
    where they were and are counted in `kept`.
    """
    try:
        result = set_group_read_via(conn, body.month, body.group, body.book)
    except LookupError as exc:
        conn.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        conn.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    conn.commit()
    return result


@router.get("/history/export.csv")
def get_history_export(conn: Connection) -> Response:
    """The whole history as CSV — the header's Export CSV action."""
    return Response(
        content=history_csv(conn),
        media_type="text/csv; charset=utf-8",
        headers={"content-disposition": 'attachment; filename="longbox-history.csv"'},
    )
