"""The catalogue and its reload: /discovery/volumes and /discovery/reload."""

from __future__ import annotations

import os

from fastapi import (
    APIRouter,
    Query,
)

from longbox.api import fetch_jobs
from longbox.api.deps import (
    RUNNING_REASON,
    Connection,
    TransportDep,
)
from longbox.api.discovery import (
    DiscoveryPage,
    load_volumes,
)
from longbox.api.volumes import CatalogueReloadPlan
from longbox.comicvine.client import RequestBudget

router = APIRouter()


@router.get("/discovery/volumes", response_model=DiscoveryPage)
def get_discovery_volumes(
    conn: Connection,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    q: str = "",
    on_shelf: bool = False,
    ongoing: bool = False,
) -> DiscoveryPage:
    """The catalogue, from Postgres only. Filtering is local; no ComicVine call.

    `on_shelf` is D9's chip and `ongoing` is D11's: both are the same derived joins
    as filters, so the total the header states is the number of volumes the filter
    keeps. `ongoing_total` is the chip's own count, taken before the chip applies.
    """
    return load_volumes(conn, page, page_size, q, on_shelf, ongoing)


#: D91: how many enrich calls one reload may need before the hour has to hold them all.
#: The publisher call is one, and the volumes it adds go fifty to a call — the same
#: `BATCH_SIZE` the CLI's `--enrich` uses, so a reload and a CLI run plan the same way.
CATALOGUE_BATCH = 50


@router.post("/discovery/reload", response_model=CatalogueReloadPlan, status_code=202)
def reload_catalogue(conn: Connection, transport: TransportDep) -> CatalogueReloadPlan:
    """Re-read the DC catalogue's publisher page, then enrich what it added (D91).

    Discover reads `cv.catalog_volume`, and nothing in the UI could refresh it: a
    volume ComicVine released this week waited for somebody to run
    `python -m longbox.comicvine.discovery --load --enrich`. This is that run as one
    icon, and it is the same code — `load_catalog` for the publisher page,
    `enrich_volumes` for the fifty-id batches — so the button cannot drift from the CLI.

    The two halves are one pass because the second is only interesting for the first:
    the load answers with the ids it inserted, and those ids are enriched before the
    job closes, which is how a new volume lands in Discover with its cover and year
    instead of as a bare name.

    A refusal is the 202 `queued: false` every fetch route answers with: the rolling
    hour cannot hold the publisher call, no API key is configured, or another pass
    already holds the slot. Nothing is written when the answer is no.

    What the pass *found* is not in this response and cannot be: the publisher call is
    the only way to know it, and a request must not wait on ComicVine (D43). It arrives
    on the job, which the page polls — `new_volumes`, `enriched`, and `done` as the
    call count.
    """
    probe = RequestBudget(conn)
    used = probe.hourly_count()
    if used + 1 > probe.limit:
        return CatalogueReloadPlan(
            planned_calls=1,
            queued=False,
            reason=f"rolling hour is full ({used}/{probe.limit})",
        )

    api_key = os.environ.get("COMICVINE_API_KEY")
    if transport is None and not api_key:
        return CatalogueReloadPlan(
            planned_calls=1,
            queued=False,
            reason="COMICVINE_API_KEY is not set",
        )

    try:
        job = fetch_jobs.start("catalogue", "the DC catalogue", total=1)
    except fetch_jobs.Busy:
        return CatalogueReloadPlan(planned_calls=1, queued=False, reason=RUNNING_REASON)
    fetch_jobs.launch(
        job,
        fetch_jobs.run_catalogue_reload,
        transport=transport,
        api_key=api_key,
    )
    return CatalogueReloadPlan(planned_calls=1, queued=True)
