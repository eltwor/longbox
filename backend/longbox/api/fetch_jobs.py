"""One deep fetch at a time, and counters the page can read while it runs (D43).

The registry is in process and each job runs on its own thread and connection."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

import psycopg
from pydantic import BaseModel

from longbox.api import gallery_cache
from longbox.api.volumes import (
    PairingOutcome,
    fetch_issues,
    pairing_outcome,
    planned_calls,
)
from longbox.canonical import ensure_cv_issue_rows
from longbox.comicvine.character_images import fetch_one
from longbox.comicvine.client import (
    BudgetExceeded,
    ComicVineClient,
    ComicVineError,
    RecordedKeyedTransport,
    RecordingBudget,
    RequestBudget,
    Transport,
)
from longbox.comicvine.credits import CreditSource, store_issue_credits
from longbox.comicvine.deep import clear_failure, record_failure
from longbox.comicvine.discovery import BATCH_SIZE as CATALOGUE_BATCH
from longbox.comicvine.discovery import enrich_volumes, load_catalog
from longbox.comicvine.identify import IssueSource, ReadTarget, run_identify
from longbox.matching import pairing

#: What a pass that could not pair its volume says. A pairing failure is a fact
#: about the matcher, not about the fetch: the job still finished, and the page
#: still has its issues.
_log = logging.getLogger("longbox.fetch")

#: What a job is doing, in the words the page prints.
SCOPES = ("volume", "reads", "character", "issue", "catalogue", "queue")


class JobState(BaseModel):
    """One job as the page reads it: what it is, how far it got, how it ended."""

    scope: str
    label: str
    state: Literal["running", "done", "failed"]
    #: The calls this pass plans. Not the whole queue: a pass is one slice, and the
    #: response's `planned_calls` already said how much of the queue is left.
    total: int
    done: int
    fetched: int
    failed: int
    reason: str | None = None
    #: D91: what a catalogue reload added. `None` for every other scope, because the
    #: question is only this job's; `done` is the call count, one call per step.
    new_volumes: int | None = None
    #: D91: volumes whose details this pass stored, which is `new_volumes` unless a
    #: chunk was refused mid-way.
    enriched: int = 0
    #: D144: what the pass's pairing step decided. A single-volume pass answers with the
    #: verdict itself, because the page that pressed the button has to print it and
    #: forget that volume's cached reads; a queue drain covered many volumes, so it
    #: answers with the counts below instead of one volume's sentence.
    pairing: PairingOutcome | None = None
    paired_volumes: int | None = None
    unpaired_volumes: int | None = None
    started_at: datetime
    finished_at: datetime | None = None


class FetchStatus(BaseModel):
    """The running job and the one before it — the shape `GET /fetches/status` has."""

    current: JobState | None = None
    last: JobState | None = None


class Busy(RuntimeError):
    """A pass is already running: the caller's answer is a refusal, not an error."""


@dataclass
class FetchJob:
    """One pass, and the counters its page polls."""

    scope: str
    label: str
    total: int
    state: Literal["running", "done", "failed"] = "running"
    done: int = 0
    fetched: int = 0
    failed: int = 0
    reason: str | None = None
    #: D91: how many catalogue volumes the publisher call found that were not there.
    new_volumes: int | None = None
    enriched: int = 0
    #: D144: the verdict, or the drain's two counts — see `JobState`.
    pairing: PairingOutcome | None = None
    paired_volumes: int | None = None
    unpaired_volumes: int | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None

    def plan(self, total: int) -> None:
        """Grow the plan once the work is known (D91: after the publisher page).

        A reload cannot know how many enrich calls it needs until the publisher page
        has answered, so the job starts at one call and is re-planned here. Under the
        same lock as the counters, so a poll sees one number or the other, never a
        half-written pair.
        """
        with _lock:
            self.total = total

    def found(self, new_volumes: int) -> None:
        """Record what the publisher call added, and what it cost to know."""
        with _lock:
            self.new_volumes = new_volumes

    def stored(self, volumes: int) -> None:
        """One enrich chunk is committed: count the volumes it actually stored."""
        with _lock:
            self.enriched += volumes

    def verdict(self, outcome: PairingOutcome | None) -> None:
        """D144: record a single-volume pass's verdict, for the page to read."""
        with _lock:
            self.pairing = outcome

    def count_verdict(self, outcome: PairingOutcome | None) -> None:
        """D144: one more volume in a many-volume pass, paired or not."""
        with _lock:
            if outcome is None:
                return
            paired = self.paired_volumes or 0
            unpaired = self.unpaired_volumes or 0
            if outcome.paired:
                self.paired_volumes = paired + 1
                self.unpaired_volumes = unpaired
            else:
                self.unpaired_volumes = unpaired + 1
                self.paired_volumes = paired

    def step(self, *, stored: bool) -> None:
        """One item is finished and committed: move the counters."""
        with _lock:
            self.done += 1
            if stored:
                self.fetched += 1
            else:
                self.failed += 1


#: One lock for the registry and for every counter it hands out.
_lock = threading.Lock()
_current: FetchJob | None = None
_last: FetchJob | None = None


def start(scope: str, label: str, total: int) -> FetchJob:
    """Claim the one slot, or raise `Busy` — the refusal the routes answer with."""
    global _current
    with _lock:
        if _current is not None and _current.state == "running":
            raise Busy(f"a fetch is already running ({_current.scope})")
        job = FetchJob(scope=scope, label=label, total=total)
        _current = job
        return job


def finish(job: FetchJob, *, state: Literal["done", "failed"], reason: str | None = None) -> None:
    """Close the slot: the job becomes the last one, and its counters stop moving."""
    global _current, _last
    with _lock:
        job.state = state
        job.reason = reason
        job.finished_at = datetime.now(UTC)
        _last = job
        if _current is job:
            _current = None
    # P9: every outcome — done, failed, or failed after partial commits — may have
    # changed gallery data on the job's own connection, which the request-path
    # invalidation never sees. Drop the snapshot so the next read reloads.
    gallery_cache.invalidate()


def _snapshot(job: FetchJob) -> JobState:
    """One job's numbers. The caller holds `_lock`: the lock is not re-entrant."""
    return JobState(
        scope=job.scope,
        label=job.label,
        state=job.state,
        total=job.total,
        done=job.done,
        fetched=job.fetched,
        failed=job.failed,
        reason=job.reason,
        new_volumes=job.new_volumes,
        enriched=job.enriched,
        pairing=job.pairing,
        paired_volumes=job.paired_volumes,
        unpaired_volumes=job.unpaired_volumes,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


def status() -> FetchStatus:
    """What is running, and what ran last — never a job in the middle of an item."""
    with _lock:
        return FetchStatus(
            current=_snapshot(_current) if _current is not None else None,
            last=_snapshot(_last) if _last is not None else None,
        )


def launch(job: FetchJob, target, **kwargs: object) -> None:
    """Run one pass on its own thread, whatever happens, and close the slot.

    A pass that raises is `failed` with the exception's sentence, because a fetch
    that died half-way is a fact the page must be able to print. A pass that returns
    a reason stopped early on purpose (the budget ran out mid-slice, or ComicVine had
    no picture): `failed` too, with that sentence.
    """

    def run() -> None:
        try:
            reason = target(job, **kwargs)
        except Exception as exc:  # noqa: BLE001 - a background pass must always end
            finish(job, state="failed", reason=str(exc) or exc.__class__.__name__)
            return
        finish(job, state="failed" if reason else "done", reason=reason)

    threading.Thread(target=run, name=f"longbox-fetch-{job.scope}", daemon=True).start()


def _connect() -> psycopg.Connection:
    """The job's own connection: the request's closes when the request does."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return psycopg.connect(url)


def run_volume_details(
    job: FetchJob,
    *,
    cv_volume_id: int,
    batch: Sequence[int],
    transport: Transport | None,
    api_key: str | None,
) -> str | None:
    """D14's pass, one issue page per call, committing as it goes."""
    with _connect() as conn:
        budget = (
            RecordingBudget()
            if transport is not None
            else RequestBudget(conn, wait_on_limit=False, max_calls=len(batch))
        )
        source = CreditSource(
            ComicVineClient(api_key or "recorded", transport=transport, budget=budget)
        )
        for issue_id in batch:
            try:
                page = source.issue_credits(issue_id)
            except BudgetExceeded as exc:
                conn.rollback()
                return str(exc)
            except ComicVineError as exc:
                # One bad page is a fact about that issue, not about the pass: it is
                # remembered with a cooldown and the rest of the slice continues.
                record_failure(conn, issue_id, str(exc))
                conn.commit()
                job.step(stored=False)
                continue
            store_issue_credits(conn, page)
            clear_failure(conn, issue_id)
            conn.commit()
            job.step(stored=True)
        # D82: the pass is over, so this volume is as real as it is going to get.
        # Pair it before the job closes — the page's next read should carry a verdict
        # either way. A failure here leaves the volume unpaired and says so in the
        # log; it does not un-finish a pass whose pages are stored.
        try:
            job.verdict(
                pairing_outcome(
                    conn, cv_volume_id, pairing.pair_after_fetch(conn, cv_volume_id)
                )
            )
        except Exception:  # noqa: BLE001 - a pairing failure is not a fetch failure
            conn.rollback()
            _log.exception("pairing volume %s failed after its fetch", cv_volume_id)
    return None


def _volume_of_issue(conn: psycopg.Connection, cv_issue_id: int) -> int | None:
    """The volume an issue belongs to, read from the row the page just stored.

    D117b: the per-issue page names its volume, so the store writes one; this is the
    fallback for a page that did not, and it is null only for an issue nobody knows.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select cv_volume_id from cv.issue where cv_issue_id = %s", (cv_issue_id,)
        )
        row = cur.fetchone()
    return int(row[0]) if row is not None and row[0] is not None else None


def run_issue_page(
    job: FetchJob,
    *,
    cv_issue_id: int,
    overwrite: bool,
    transport: Transport | None,
    api_key: str | None,
) -> str | None:
    """D87's pass: one issue page, one call, the same store the deep fetch uses.

    The claim is one call, so there is no loop to resume: a budget refusal or a client
    error is the whole job's answer and the page prints why. `overwrite` is the
    owner's "Refetch anyway" — the credit rows are replaced, not merged — and either
    way `cv.credit_fetch` is written in the same transaction as the page.
    """
    with _connect() as conn:
        budget = (
            RecordingBudget()
            if transport is not None
            else RequestBudget(conn, wait_on_limit=False, max_calls=1)
        )
        source = CreditSource(
            ComicVineClient(api_key or "recorded", transport=transport, budget=budget)
        )
        try:
            page = source.issue_page(cv_issue_id)
        except (BudgetExceeded, ComicVineError) as exc:
            conn.rollback()
            record_failure(conn, cv_issue_id, str(exc))
            conn.commit()
            job.step(stored=False)
            return str(exc)
        store_issue_credits(conn, page, overwrite=overwrite)
        clear_failure(conn, cv_issue_id)
        conn.commit()
        job.step(stored=True)
        # D117b: "refresh" runs the matcher. A page fetched by id is often the first
        # thing ComicVine has ever said about that issue, so the volume is as real as
        # it is going to get right now — and pairing here is what puts a cv-only issue
        # into the books that reprint it (D86's editions projection reads the result).
        # Idempotent: a volume with a live crosswalk returns immediately. The page is
        # already committed when this runs, so a matcher failure is a volume nobody
        # paired, not a fetch that failed.
        cv_volume_id = page.cv_volume_id
        if cv_volume_id is None:
            cv_volume_id = _volume_of_issue(conn, cv_issue_id)
        if cv_volume_id is not None:
            try:
                job.verdict(
                    pairing_outcome(
                        conn, cv_volume_id, pairing.pair_after_fetch(conn, cv_volume_id)
                    )
                )
            except Exception:  # noqa: BLE001 - a pairing failure is not a fetch failure
                conn.rollback()
                _log.exception(
                    "pairing volume %s failed after its issue page", cv_volume_id
                )
    return None

def run_queued_issue_lists(
    job: FetchJob,
    *,
    cv_volume_ids: Sequence[int],
    transport: Transport | None,
    api_key: str | None,
    notify: bool = False,
) -> str | None:
    """D123: pull the issue lists the refresh queued — the explicit drain.

    "Refresh ongoing" only reads ComicVine's counts; it cannot fetch the lists it
    finds short, because each is its own budget decision. This is that decision,
    made once for the whole queue: one volume per step, `fetch_issues` re-pulling
    the list (D120: `ceil(count/100)` calls, idempotent), then the two local
    follow-ups that make a stored list useful — `ensure_cv_issue_rows` for the
    canonical rows a card and a read key on (D83), and `pairing.pair_after_fetch`
    for the GCD identity and the editions rebuild (D117). One commit per volume,
    so a refusal halfway leaves everything before it stored: a queue is drained in
    order and resumed by pressing again.

    A budget refusal is the job's answer; a ComicVine error on one volume is that
    volume's, recorded, and the rest continue.
    """
    with _connect() as conn:
        planned = sum(planned_calls(conn, cv_volume_id) for cv_volume_id in cv_volume_ids)
        budget = (
            RecordingBudget()
            if transport is not None
            else RequestBudget(conn, wait_on_limit=False, max_calls=max(planned, 1))
        )
        client = ComicVineClient(api_key or "recorded", transport=transport, budget=budget)
        for cv_volume_id in cv_volume_ids:
            try:
                fetch_issues(conn, client, cv_volume_id, notify=notify)
            except BudgetExceeded as exc:
                conn.rollback()
                return str(exc)
            except ComicVineError as exc:
                conn.rollback()
                record_failure(conn, cv_volume_id, str(exc))
                conn.commit()
                job.step(stored=False)
                continue
            conn.commit()
            ensure_cv_issue_rows(conn, cv_volume_id)
            try:
                job.count_verdict(
                    pairing_outcome(
                        conn, cv_volume_id, pairing.pair_after_fetch(conn, cv_volume_id)
                    )
                )
            except Exception:  # noqa: BLE001 - an unpaired volume is not an unstored one
                conn.rollback()
                _log.exception("pairing volume %s failed after its issue list", cv_volume_id)
            conn.commit()
            job.step(stored=True)
    return None



def run_reads(
    job: FetchJob,
    *,
    batch: Sequence[ReadTarget],
    transport: RecordedKeyedTransport | None,
    api_key: str | None,
) -> str | None:
    """D25's pass: every read issue's own page, through `run_identify`'s loop."""
    with _connect() as conn:
        budget = (
            RecordingBudget()
            if transport is not None
            else RequestBudget(conn, wait_on_limit=False, max_calls=len(batch))
        )
        source = IssueSource(
            ComicVineClient(api_key or "recorded", transport=transport, budget=budget)
        )
        try:
            run_identify(
                conn,
                source,
                batch,
                spacing=0.0,
                on_step=lambda stored: job.step(stored=stored),
            )
        except BudgetExceeded as exc:
            conn.rollback()
            return str(exc)
        except ComicVineError as exc:
            conn.rollback()
            return str(exc)
    return None


def run_missing_cv(
    job: FetchJob,
    *,
    cv_issue_ids: Sequence[int],
    transport: RecordedKeyedTransport | None,
    api_key: str | None,
) -> str | None:
    """D201's pass: re-check the read issues whose credit rows never filled in.

    One issue page per call through the same `CreditSource` and `store_issue_credits`
    the single-issue fetch uses, but always with `overwrite` — the point of a
    re-check is that ComicVine may have filled its lists since the first pass, so the
    rows are replaced, not merged. One commit per issue, so a refusal halfway leaves
    the pages before it stored and the next click plans only what is still missing.

    The volumes are not re-paired here: these are read issues whose canonical rows
    already exist, so pairing already ran for them — the re-check is about the credit
    rows, and nothing else.
    """
    with _connect() as conn:
        budget = (
            RecordingBudget()
            if transport is not None
            else RequestBudget(conn, wait_on_limit=False, max_calls=max(len(cv_issue_ids), 1))
        )
        source = CreditSource(
            ComicVineClient(api_key or "recorded", transport=transport, budget=budget)
        )
        for cv_issue_id in cv_issue_ids:
            try:
                page = source.issue_page(cv_issue_id)
            except BudgetExceeded as exc:
                conn.rollback()
                return str(exc)
            except ComicVineError as exc:
                # One bad page is a fact about that issue, not about the pass.
                conn.rollback()
                record_failure(conn, cv_issue_id, str(exc))
                conn.commit()
                job.step(stored=False)
                continue
            store_issue_credits(conn, page, overwrite=True)
            clear_failure(conn, cv_issue_id)
            conn.commit()
            job.step(stored=True)
    return None


def run_character(
    job: FetchJob,
    *,
    cv_character_id: int,
    transport: RecordedKeyedTransport | None,
    api_key: str | None,
) -> str | None:
    """D41's pass: one character page, one call, one column."""
    with _connect() as conn:
        budget = (
            RecordingBudget()
            if transport is not None
            else RequestBudget(conn, wait_on_limit=False, max_calls=1)
        )
        client = ComicVineClient(
            api_key or "recorded", transport=transport, budget=budget
        )
        try:
            stored = fetch_one(conn, client, cv_character_id)
        except BudgetExceeded as exc:
            conn.rollback()
            return str(exc)
        except ComicVineError as exc:
            conn.rollback()
            return str(exc)
        conn.commit()
        job.step(stored=stored is not None)
    return None if stored else "ComicVine has no portrait for this character"


def run_catalogue_reload(
    job: FetchJob,
    *,
    transport: Transport | None,
    api_key: str | None,
) -> str | None:
    """D91's pass: one publisher call, then the volumes it added, in fifty-id chunks.

    Both halves are the catalogue's own code — `load_catalog` is what `--load` runs and
    `enrich_volumes` is what `--enrich` runs — so the button and the CLI cannot drift.
    The only new thing here is the join: the load answers with the ids it inserted, and
    those ids are enriched before the job closes, which is the difference between a
    volume appearing in Discover as a name and appearing with its cover and year.

    The publisher call is upsert-only, so the second click in a row inserts nothing and
    makes no second request: `new_ids` is empty and the pass ends after one call. That
    is the "No new volumes" answer, and it still costs the one probe.

    A refusal mid-pass is the rolling hour's: the first call may fit and the chunks may
    not, in which case what was enriched stays enriched, the reason names the budget,
    and the next click picks up the volumes still waiting (they are `enriched = false`,
    which is also the CLI's `--enrich` queue).
    """
    with _connect() as conn:
        budget = (
            RecordingBudget()
            if transport is not None
            else RequestBudget(conn, wait_on_limit=False)
        )
        client = ComicVineClient(api_key or "recorded", transport=transport, budget=budget)
        try:
            totals = load_catalog(conn, client)
        except (BudgetExceeded, ComicVineError) as exc:
            conn.rollback()
            return str(exc)
        conn.commit()
        job.step(stored=True)

        new_ids = list(totals.new_ids)
        chunks = [
            new_ids[start : start + CATALOGUE_BATCH]
            for start in range(0, len(new_ids), CATALOGUE_BATCH)
        ]
        job.found(len(new_ids))
        job.plan(1 + len(chunks))
        for chunk in chunks:
            try:
                _seen, updated = enrich_volumes(conn, client, chunk)
            except (BudgetExceeded, ComicVineError) as exc:
                conn.rollback()
                job.step(stored=False)
                return str(exc)
            conn.commit()
            job.stored(updated)
            job.step(stored=True)
    return None
