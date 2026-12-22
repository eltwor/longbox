"""One volume: its page, its read marks, its export, its pairing."""

from __future__ import annotations

import os
from datetime import date

from fastapi import (
    APIRouter,
    HTTPException,
)
from pydantic import BaseModel

from longbox.api.deps import (
    Connection,
    ReadWrite,
    TransportDep,
)
from longbox.api.volume_page import (
    ReadAllResult,
    UnmarkAllResult,
    VolumePage,
    load_volume_page,
    read_all,
    read_selected,
    unmark_all,
)
from longbox.api.volumes import (
    FetchPlan,
    VolumeDetail,
    VolumeExport,
    VolumePairing,
    VolumePairRequest,
    VolumePairResult,
    load_volume,
    load_volume_export,
    pair_with_gcd,
    volume_pairing,
    volume_row,
)
from longbox.comicvine.client import (
    BudgetExceeded,
    ComicVineClient,
    ComicVineError,
    RecordingBudget,
    RequestBudget,
)
from longbox.comicvine.discovery import enrich_one

router = APIRouter()


class ReadSelectedWrite(BaseModel):
    """D208: the bulk-read body — the selected canonical issue ids, and the one date."""

    issue_ids: list[int]
    read_at: date | None = None


@router.get("/volumes/{cv_volume_id}", response_model=VolumeDetail)
def get_volume(cv_volume_id: int, conn: Connection) -> VolumeDetail:
    """One volume and its stored issues: Postgres only, never ComicVine."""
    detail = load_volume(conn, cv_volume_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="unknown volume")
    return detail


@router.get("/volumes/{cv_volume_id}/page", response_model=VolumePage)
def get_volume_page(cv_volume_id: int, conn: Connection) -> VolumePage:
    """The volume page in one response (D4).

    Header, marks, tags, issues, the editions that collect them and the people who
    made them: five sections, one read, one loading state. Postgres only.
    """
    page = load_volume_page(conn, cv_volume_id)
    if page is None:
        raise HTTPException(status_code=404, detail="unknown volume")
    return page


@router.post("/volumes/{cv_volume_id}/read-all", response_model=ReadAllResult)
def mark_volume_read(
    cv_volume_id: int,
    conn: Connection,
    body: ReadWrite | None = None,
) -> ReadAllResult:
    """Mark every shelf issue of this volume read, on the date the reader picked.

    "Mark all read" is a claim about a run of issues, and the date is part of the
    claim: `read_at` defaults to today, and an existing mark keeps its own date, so
    clicking twice never moves 37 read dates to today.
    """
    row = volume_row(conn, cv_volume_id)
    if row is None:
        raise HTTPException(status_code=404, detail="unknown volume")
    return read_all(conn, cv_volume_id, body.read_at if body else None)


@router.post("/volumes/{cv_volume_id}/read", response_model=ReadAllResult)
def mark_volume_selected_read(
    cv_volume_id: int,
    conn: Connection,
    body: ReadSelectedWrite,
) -> ReadAllResult:
    """D208: mark the table's selected issues of this volume read, on one date.

    Same shape as `read-all`, smaller selection: only ids that are shelf issues of this
    volume are marked, ids from other volumes are ignored, and an existing mark keeps
    its own date — the reader picked a subset and a day, not a rewrite of history.
    """
    row = volume_row(conn, cv_volume_id)
    if row is None:
        raise HTTPException(status_code=404, detail="unknown volume")
    return read_selected(conn, cv_volume_id, body.issue_ids, body.read_at)


@router.delete("/volumes/{cv_volume_id}/read-all", response_model=UnmarkAllResult)
def unmark_volume_read(cv_volume_id: int, conn: Connection) -> UnmarkAllResult:
    """D196: take back "Mark all read" — the recovery for a bulk read pressed twice.

    The same path and the same volume scope as the POST, so the action row's one
    button can be either: the page offers this one only when there is nothing left to
    mark, which is the state the accidental clicks were made in.
    """
    row = volume_row(conn, cv_volume_id)
    if row is None:
        raise HTTPException(status_code=404, detail="unknown volume")
    return unmark_all(conn, cv_volume_id)


@router.get("/volumes/{cv_volume_id}/export", response_model=VolumeExport)
def get_volume_export(cv_volume_id: int, conn: Connection) -> VolumeExport:
    """One volume as Obsidian frontmatter: Postgres only, and a copy at a time.

    The export is one-directional. Nothing reads a note back, so nothing here
    validates a note: it renders the six facts this app holds about a volume and
    the first and last day I read one of its issues.
    """
    export = load_volume_export(conn, cv_volume_id)
    if export is None:
        raise HTTPException(status_code=404, detail="unknown volume")
    return export


@router.get("/volumes/{cv_volume_id}/pairing", response_model=VolumePairing)
def volume_pairing_route(cv_volume_id: int, conn: Connection) -> VolumePairing:
    """D127: the volume's recorded pairing verdict, with its candidates.

    The read half of the choice. A volume the matcher could not settle is recorded as
    `ambiguous` with the candidates it weighed, and until this route existed that record
    was write-only — the only way to act on it was to run the CLI by hand. Local data
    only: no CDN call, so `cv.request_log` cannot move.
    """
    result = volume_pairing(conn, cv_volume_id)
    if result is None:
        raise HTTPException(status_code=404, detail="unknown volume")
    return result


@router.post("/volumes/{cv_volume_id}/pair", response_model=VolumePairResult)
def pair_volume(
    cv_volume_id: int,
    conn: Connection,
    body: VolumePairRequest | None = None,
) -> VolumePairResult:
    """D121: run the matcher for one volume, now, without asking ComicVine.

    The owner's question was "when is the matcher even on?" — the answer was: only
      inside a deep-fetch job, and nothing on the page said so. This is the button.
    `pairing.pair_after_fetch` does what the fetch hook does (canonical rows, the
    D117 unpaired-volume tier, the gate), and `editions.sync_editions` re-projects
    the books that reprint the volume's issues. Local GCD data only, so
    `cv.request_log` cannot move; idempotent, so a second click answers
    `already_paired` and writes nothing.

    D127: `gcd_series_id` in the body is the owner answering the ambiguity the GET
    above lists — cv 25959's three candidates, chosen on the page instead of in a
    terminal. The pair is written by `volumes.apply_candidate`, the same code a
    reviewed CLI apply runs, and recorded as `manual`.
    """
    result = pair_with_gcd(
        conn, cv_volume_id, body.gcd_series_id if body is not None else None
    )
    if result is None:
        raise HTTPException(status_code=404, detail="unknown volume")
    conn.commit()  # P9: post-commit invalidation fires in-handler, before the response
    return result


@router.post("/volumes/{cv_volume_id}/enrich", response_model=FetchPlan, status_code=202)
def enrich_catalogue_volume(
    cv_volume_id: int,
    conn: Connection,
    transport: TransportDep,
) -> FetchPlan:
    """Fetch one volume's catalogue record — cover, deck, counts (D18).

    One call, the same one `python -m longbox.comicvine.discovery --enrich` makes
    fifty at a time, so the owner can illustrate a single volume without spending
    the whole catalogue's budget. A refusal is a 202 with `queued: false` and a
    reason, the shape every other fetch here answers with.
    """
    if volume_row(conn, cv_volume_id) is None:
        raise HTTPException(status_code=404, detail="unknown volume")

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

    budget = (
        RecordingBudget()
        if transport is not None
        else RequestBudget(conn, wait_on_limit=False, max_calls=1)
    )
    client = ComicVineClient(api_key or "recorded", transport=transport, budget=budget)
    try:
        stored = enrich_one(conn, client, cv_volume_id)
    except BudgetExceeded as exc:
        conn.rollback()
        return FetchPlan(planned_calls=1, queued=False, reason=str(exc))
    except ComicVineError as exc:
        conn.rollback()
        return FetchPlan(planned_calls=1, queued=False, reason=str(exc))
    # Same savepoint note as the fetch above: `enrich_one` opens one on this
    # connection, so the row is committed here or the caller reads the old cover.
    conn.commit()
    return FetchPlan(
        planned_calls=1,
        queued=stored,
        reason=None if stored else "the catalogue has no record of that volume",
    )
