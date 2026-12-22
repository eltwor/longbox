"""One volume, its issues, and the explicit budgeted fetch that fills them.

The issue list is the volume's full run (D118), not only the pages already fetched."""

from __future__ import annotations

import math
import os
from collections.abc import Sequence
from datetime import date, datetime
from typing import Any, Literal

import psycopg
from pydantic import BaseModel

from longbox import editions, tints
from longbox.api.cvdates import as_date
from longbox.comicvine.client import PAGE_SIZE, ComicVineClient, fetch_volume_issues
from longbox.comicvine.queue import queued_from_stored_metadata
from longbox.comicvine.store import store_issues
from longbox.matching import pairing, stragglers, volumes
from longbox.obsidian import render_frontmatter

# A volume is known when either side of the ComicVine data holds it: the
# catalogue (M16) or the owned-volume metadata (M8). A volume in neither is a
# 404, because nothing here can describe it.
VOLUME_SQL = """
select coalesce(c.vcv, v.cv_volume_id) as cv_volume_id,
       coalesce(c.name, v.name) as name,
       (v.cv_volume_id is not null) as owned,
       coalesce(c.enriched, false) as enriched,
       coalesce(c.count_of_issues, v.count_of_issues) as count_of_issues,
       c.start_year,
       -- D18: the owner's cover, then the catalogue's, then the first fetched
       -- issue's. 166619 "Batman" was never enriched, so its catalogue cover is
       -- null and fifteen issue covers are the only pictures it has.
       coalesce(
           (
               select uc.cover_url
               from user_series_cover uc
               join canonical_series ucs on ucs.id = uc.canonical_series_id
               where ucs.cv_volume_id = coalesce(c.vcv, v.cv_volume_id)
               order by ucs.id
               limit 1
           ),
           c.cover_url,
           (
               select i.cover_url
               from cv.issue i
               where i.cv_volume_id = coalesce(c.vcv, v.cv_volume_id)
                 and i.cover_url is not null
               order by
                   case when i.issue_number ~ '^[0-9]' then 0 else 1 end,
                   coalesce(
                       nullif(substring(i.issue_number from '^[0-9]+'), '')::numeric,
                       999999999999
                   ),
                   lower(i.issue_number),
                   i.cv_issue_id
               limit 1
           )
       ) as cover_url,
       exists (
           select 1 from cv.issue i
           where i.cv_volume_id = coalesce(c.vcv, v.cv_volume_id)
       ) as fetched,
       -- D11: GCD's editorial flag through the series link, or null when the
       -- volume is not on the shelf and nothing states whether it is still
       -- running. A catalogue volume is unknown, never "finished".
       (
           select case
                      when cs.gcd_series_id is null then null
                      else coalesce(gs.is_current, 0) = 1
                  end
           from canonical_series cs
           left join gcd.gcd_series gs on gs.id = cs.gcd_series_id
           where cs.cv_volume_id = coalesce(c.vcv, v.cv_volume_id)
           order by cs.id
           limit 1
       ) as ongoing,
       -- D121: is this volume paired to a GCD series? The same `volume_crosswalk`
       -- the matcher writes and `gcd_series_for` reads, so the page's "CV only" chip
       -- and the matcher cannot disagree. `orphaned_at` matters: a rebuild of the
       -- derived index marks a row rather than deleting it, and a marked row is not
       -- a pairing.
       exists (
           select 1 from volume_crosswalk w
           where w.cv_volume_id = coalesce(c.vcv, v.cv_volume_id)
             and w.orphaned_at is null
       ) as paired
from (select cv_volume_id as vcv, name, enriched, count_of_issues, start_year,
             cover_url
      from cv.catalog_volume where cv_volume_id = %s) c
full join cv.volume v on v.cv_volume_id = c.vcv
where coalesce(c.vcv, v.cv_volume_id) = %s
"""

# The order is numeric-aware without ever reading an issue number as a number:
# the leading digits sort the run (so #2 precedes #10), and the raw string breaks
# the tie, which keeps 23.1 and 23.10 distinct and in their written order.
#
# D118: two populations, one run. The canonical side is the volume's series — the
# rows the header, the shelf card and "Mark all read" already counted — and the
# ComicVine side adds any fetched issue with no canonical row yet, so a page can
# never list fewer issues than the card that opened it. A canonical row without a
# ComicVine id prints GCD's number and is not fetchable: there is no id to ask for.
# The id itself comes from the crosswalk, not from `cv.issue`, so a run whose pages
# were never fetched is still fetchable issue by issue — that was the owner's case.
#
# D13 still decides `shelf` and `read`: both come from the canonical row, matched on
# `cv_issue_id`, not through the crosswalk.
ISSUES_SQL = """
with run as (
    select ci.id as canonical_issue_id,
           ci.cv_issue_id,
           coalesce(i.issue_number, gi.number) as issue_number,
           i.issue_name,
           i.cover_url,
           i.store_date,
           (ci.cv_issue_id is not null) as fetchable
    from canonical_issue ci
    join canonical_series cs on cs.id = ci.canonical_series_id
    left join cv.issue i on i.cv_issue_id = ci.cv_issue_id
    left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
    where cs.cv_volume_id = %s
    union
    select ci.id,
           i.cv_issue_id,
           i.issue_number,
           i.issue_name,
           i.cover_url,
           i.store_date,
           true
    from cv.issue i
    left join canonical_issue ci on ci.cv_issue_id = i.cv_issue_id
    where i.cv_volume_id = %s
      -- The first branch is "the canonical rows of this volume's series", so this one
      -- is "the fetched issues it did not already list". A canonical row with no series
      -- yet — the cv-only row a fetch writes before any pairing (D83) — is not in the
      -- first branch, and it must still be listed once, with its id: `shelf` is that id.
      and not exists (
          select 1
          from canonical_issue inrun
          join canonical_series cs on cs.id = inrun.canonical_series_id
          where inrun.cv_issue_id = i.cv_issue_id
            and cs.cv_volume_id = %s
      )
)
select r.canonical_issue_id,
       r.cv_issue_id,
       coalesce(r.issue_number, '') as issue_number,
       r.issue_name,
       r.cover_url,
       r.store_date,
       (r.canonical_issue_id is not null) as shelf,
       exists (
           select 1 from user_issue_read u
           where u.canonical_issue_id = r.canonical_issue_id
       ) as read,
       r.fetchable,
       -- D88: whether this issue's own page is stored, which is what the deep
       -- fetch's picker ticks by default and what the route subtracts from a
       -- chosen range.
       exists (
           select 1 from cv.credit_fetch f
           where f.kind = 'issue' and f.target_id = r.cv_issue_id
       ) as page_stored
from run r
order by
    case when coalesce(r.issue_number, '') ~ '^[0-9]' then 0 else 1 end,
    nullif(substring(coalesce(r.issue_number, '') from '^[0-9]+'), '')::numeric,
    lower(coalesce(r.issue_number, '')),
    r.canonical_issue_id,
    r.cv_issue_id
"""


#: D118: the issues of a volume's run, as ComicVine ids — the canonical rows of its
#: series, unioned with its fetched `cv.issue` rows. Every number the page prints is a
#: statement about this set, so the set is written once and interpolated: the pages on
#: file, the pages still missing, and the deep fetch's own plan. `%(volume)s` appears
#: twice, once per branch.
RUN_IDS_SQL = """
    select ci.cv_issue_id as cv_issue_id
    from canonical_issue ci
    join canonical_series cs on cs.id = ci.canonical_series_id
    where cs.cv_volume_id = %(volume)s and ci.cv_issue_id is not null
    union
    select i.cv_issue_id
    from cv.issue i
    where i.cv_volume_id = %(volume)s
"""


def refresh_hint(enriched: bool, on_file: int, declared: int) -> str:
    """D118: the volume's two populations, in one sentence for the menu.

    The owner read "already fetched" on a volume whose *volume record* was enriched
    and whose issue pages were four of two hundred and twenty-eight. Two fetches,
    two populations, one word — so the sentence names both: whether the catalogue
    record is here, and how much of the issue list is on file.

    D120: this is the page's hint only. The issue-list route no longer refuses with
    it — it re-pulls the list on every click — so the sentence describes the state
    rather than a refusal the route would repeat back.
    """
    record = "volume record fetched" if enriched else "volume record missing"
    return f"{record}; issue pages {on_file} of {declared} on file"


def issue_list_state(conn: psycopg.Connection, cv_volume_id: int) -> tuple[bool, int, int]:
    """The three numbers `refresh_hint` is built from: record, pages on file, run.

    `enriched` is the catalogue call's answer about the volume itself, `on_file` is
    how many of its issues have their own stored page, and `declared` is ComicVine's
    own count of the run — the denominator the owner's report used ("4 of 228").

    `on_file` counts pages over the run's issues, not over `cv.issue` rows: a page is
    stored for an id the deep fetch asked for by id, and a run whose pages arrive that
    way would otherwise stand at "4 of 228" for ever.
    """
    with conn.cursor() as cur:
        cur.execute(
            f"""
            select coalesce(cv.enriched, false),
                   (select count(*)
                      from ({RUN_IDS_SQL}) r
                      join cv.credit_fetch f
                        on f.kind = 'issue' and f.target_id = r.cv_issue_id),
                   coalesce(cv.count_of_issues, v.count_of_issues, 0)
            from cv.catalog_volume cv
            left join cv.volume v on v.cv_volume_id = cv.cv_volume_id
            where cv.cv_volume_id = %(volume)s
            """,
            {"volume": cv_volume_id},
        )
        row = cur.fetchone()
    if row is None:
        return (False, 0, 0)
    return (bool(row[0]), int(row[1]), int(row[2] or 0))


class VolumeIssue(BaseModel):
    #: D118: null only for a run row that has no ComicVine issue and no canonical row
    #: to name it by — the key the page uses is `canonical_issue_id` first.
    cv_issue_id: int | None
    issue_number: str
    issue_name: str | None
    cover_url: str | None
    store_date: str | None
    shelf: bool
    read: bool
    canonical_issue_id: int | None
    #: D88: `cv.credit_fetch` has a row for this issue, so a fetch would be refused.
    page_stored: bool = False
    #: D118: ComicVine has an id for this issue, so the deep fetch can ask for its
    #: page — through `cv.issue` or through the crosswalk alone. A run row the dump
    #: knows and ComicVine does not is listed and not fetchable.
    fetchable: bool = False


class VolumeDetail(BaseModel):
    cv_volume_id: int
    name: str
    owned: bool
    enriched: bool
    count_of_issues: int | None
    start_year: int | None
    cover_url: str | None
    #: D98: the cover's dominant colour as `"H S% L%"`, computed on the first read that
    #: needs it and stored in `cv.catalog_volume.tint` from then on. Null means there
    #: was no cover to colour, or no bytes could be had for it without an API call.
    tint: str | None = None
    fetched: bool
    #: GCD's editorial flag through the series link, or null when unknown (D11).
    ongoing: bool | None
    #: D121: a live `volume_crosswalk` row exists, so this volume has a GCD series.
    #: `false` is the state the page labels "CV only" and offers "Match to GCD" for.
    paired: bool = False
    issues: list[VolumeIssue]


# The export describes the volume as a note: the run's first and last year, who
# wrote it, how far through it I am, and the cover to paste in.
#
# Reads are counted through `canonical_series`, not through `cv.issue`, because a
# read mark belongs to a canonical issue and exists whether or not ComicVine has
# been asked about this volume. The run length falls back in that order too: the
# issue rows we fetched, then ComicVine's own count, then the shelf's size.
#
# The cover is the volume's own ComicVine jpg when the catalogue was enriched
# (M16), and otherwise the cover of its lowest-numbered issue, which is the same
# picture ComicVine serves for the volume.
EXPORT_SQL = """
with vol as (
    select coalesce(c.vcv, v.cv_volume_id) as cv_volume_id,
           coalesce(c.name, v.name) as name,
           c.start_year,
           coalesce(c.publisher_name, v.publisher_name) as publisher_name,
           coalesce(c.count_of_issues, v.count_of_issues) as declared_issues,
           c.cover_url as catalog_cover,
           -- D18: the note's cover obeys the same order the pages do.
           (
               select uc.cover_url
               from user_series_cover uc
               join canonical_series ucs on ucs.id = uc.canonical_series_id
               where ucs.cv_volume_id = coalesce(c.vcv, v.cv_volume_id)
               order by ucs.id
               limit 1
           ) as custom_cover
    from (select cv_volume_id as vcv, name, start_year, publisher_name,
                 count_of_issues, cover_url
          from cv.catalog_volume where cv_volume_id = %s) c
    full join cv.volume v on v.cv_volume_id = c.vcv
    where coalesce(c.vcv, v.cv_volume_id) = %s
),
issues as (
    select substring(i.cover_date from '^[0-9]{4}')::int as cover_year,
           __RELEASED_ON__ as released_on
    from cv.issue i
    where i.cv_volume_id = %s
),
shelf as (
    select count(*) as shelf_issues,
           count(r.canonical_issue_id) as read_issues,
           min(r.read_at) as started,
           max(r.read_at) as finished
    from canonical_series cs
    join canonical_issue ci on ci.canonical_series_id = cs.id
    left join user_issue_read r on r.canonical_issue_id = ci.id
    where cs.cv_volume_id = %s
)
select vol.cv_volume_id,
       vol.name,
       coalesce(vol.start_year, (select min(cover_year) from issues)) as start_year,
       (select max(cover_year) from issues) as last_cover_year,
       vol.publisher_name,
       coalesce(vol.custom_cover, vol.catalog_cover, first_cover.cover_url) as cover_url,
       (select max(released_on) from issues) as latest_release,
       coalesce(nullif((select count(*) from issues), 0),
                nullif(vol.declared_issues, 0),
                nullif(shelf.shelf_issues, 0),
                0) as total,
       shelf.read_issues,
       shelf.started,
       shelf.finished
from vol
cross join shelf
left join lateral (
    select i.cover_url
    from cv.issue i
    where i.cv_volume_id = vol.cv_volume_id and i.cover_url is not null
    order by
        case when i.issue_number ~ '^[0-9]' then 0 else 1 end,
        coalesce(nullif(substring(i.issue_number from '^[0-9]+'), '')::numeric,
                 999999999999),
        lower(i.issue_number),
        i.cv_issue_id
    limit 1
) first_cover on true
""".replace(
    # D49: a cv.issue date that is not a date — a month-0 or day-0 value — is no date,
    # not a 500 on the note's last-release line. `cvdates.as_date` is the same rule the
    # next-release anchor reads.
    "__RELEASED_ON__",
    as_date("coalesce(nullif(i.store_date, ''), nullif(i.cover_date, ''))"),
)

class ExportFields(BaseModel):
    """The values behind the block, in the note's own key names.

    The key set is the owner's Obsidian template: Longbox fills `title`, `cover` and
    `app_url`; `status`, `rating` and `tags` are his own judgment, written in the note
    afterwards, so they are typed here and shipped as `null` — the block is a complete
    template rather than a partial one, and the frontend's flat summary can name every
    key the YAML prints.
    """

    title: str
    cover: str | None
    status: str | None = None
    rating: int | None = None
    tags: list[str] | None = None
    app_url: str


class VolumeExport(BaseModel):
    cv_volume_id: int
    name: str
    fields: ExportFields
    yaml: str


class PairingOutcome(BaseModel):
    """D144: what a fetch decided about the volume's catalogue match.

    The record's verdict (`pairing.Pairing`) made legible for the page that pressed the
    button: the same `decision` word, the sentence that explains it, the series when it
    paired, and the candidates when it did not. A fetch used to answer `queued` and
    nothing else, so an owner whose volume stayed CV-only had no reason to read — cv
    92966's pairing had landed at 08:21 and the toast still said "fetch completed".
    """

    cv_volume_id: int
    decision: str
    paired: bool
    #: One clause, from `pairing.describe`: never empty, even for a word this build
    #: has never seen.
    reason: str
    #: The GCD series the volume is paired with, and its name as the pages print it.
    gcd_series_id: int | None = None
    gcd_series_name: str | None = None
    candidates: list[PairingCandidate] = []


class PairingCandidate(BaseModel):
    """One candidate as the modal prints it (D127).

    The record keeps what the matcher decided on — name, score, tier, year rule. This
    adds what a reader needs to choose between three rows: the years the series ran and
    two counts, how many issues the series has in the dump at all and how many of the
    volume's own issues would pair with it. The second number is the one that settles a
    fix-up against a same-named ongoing, so it is computed, not guessed.
    """

    gcd_series_id: int
    name: str
    name_score: float
    tier: str
    year_rule: str
    year_began: int | None = None
    year_ended: int | None = None
    series_issues: int = 0
    pair_issues: int = 0


class FetchPlan(BaseModel):
    """What a fetch request decided, whether or not it was allowed to run."""

    planned_calls: int
    queued: bool
    reason: str | None = None
    #: D144: what the pass's own pairing step decided. `None` only when that step did
    #: not run at all (a refusal, or a volume nobody could name).
    pairing: PairingOutcome | None = None


class CatalogueReloadPlan(FetchPlan):
    """What a catalogue reload decided (D91), and — once it has finished — what it found.

    `FetchPlan`'s three fields plus the three numbers the block names: how many volumes
    the publisher page carried that the catalogue did not have, how many of those were
    enriched, and how many calls the pass made.

    The plan is answered the moment the job takes the slot, so all three are `None` or
    zero there: the publisher call is the only way to know the first number, and a
    request must not wait on ComicVine (D43). The same three arrive filled in on the
    job's own record from `GET /fetches/status`, which is where the page reads them —
    `new_volumes` on the finished job, `enriched` beside it, and `done` as the call
    count, since every step of this pass is exactly one call.
    """

    new_volumes: int | None = None
    enriched: int = 0
    calls: int = 0


class ReadsFetchPlan(FetchPlan):
    """What "Deep fetch reads" did: the whole job, and the slice it just took.

    `FetchPlan`'s three fields plus `fetched`, the number of issue pages this call
    actually stored. The count is needed because the denominator is the whole
    reading history, not one volume: without it a toast could say how big the job is
    and not how much of it just happened. D14 has no equivalent because its
    denominator is a single volume's issue count, which the caller already has.
    """

    fetched: int = 0


class QueuedVolume(BaseModel):
    """D123: one volume the refresh found short, named and counted.

    `reasons` is the queue's own wording (`count 4->228`), because the reason is the
    fact a reader needs to decide whether to drain it.
    """

    cv_volume_id: int
    name: str
    reasons: list[str] = []


class RefreshPlan(BaseModel):
    """What a mass refresh planned: how many volumes, calls, and issue diffs.

    Same shape as a single fetch's plan, with the two counts that make a mass
    action legible: the volumes it covered and the ones whose issue list still
    differs. A refusal is still a 202 with `queued: false` and a reason.

    D123: `queue` is the plan itself, kept rather than dropped. The refresh cannot
    fetch those lists (each is its own budget decision), so a plan that answers only
    a count leaves the reader with nothing to act on — and the wording below used to
    claim the lists *had* changed, which was never true.
    """

    scope: Literal["current", "all"]
    planned_calls: int
    volumes: int
    queued: bool
    queued_volumes: int = 0
    queue: list[QueuedVolume] = []
    reason: str | None = None


class QueueFetchPlan(BaseModel):
    """D123: the drain's answer — which lists it is pulling, and what they cost.

    A refusal is the same 202 shape every fetch uses: no key, a full rolling hour, or
    the one job slot already taken.
    """

    volumes: int = 0
    planned_calls: int = 0
    queued: bool = False
    reason: str | None = None


def volume_row(conn: psycopg.Connection, cv_volume_id: int) -> tuple | None:
    with conn.cursor() as cur:
        cur.execute(VOLUME_SQL, (cv_volume_id, cv_volume_id))
        row = cur.fetchone()
    return None if row is None or row[0] is None else row


def load_volume(conn: psycopg.Connection, cv_volume_id: int) -> VolumeDetail | None:
    row = volume_row(conn, cv_volume_id)
    if row is None:
        return None
    with conn.cursor() as cur:
        # Three placeholders: the canonical side of the volume's series, the ComicVine
        # side of the volume, and the series' own rows the second branch must not
        # repeat (D118).
        cur.execute(ISSUES_SQL, (cv_volume_id, cv_volume_id, cv_volume_id))
        issues = [
            VolumeIssue(
                canonical_issue_id=item[0],
                cv_issue_id=item[1],
                issue_number=item[2],
                issue_name=item[3],
                cover_url=item[4],
                store_date=item[5],
                shelf=item[6],
                read=item[7],
                fetchable=item[8],
                page_stored=item[9],
            )
            for item in cur.fetchall()
        ]
    return VolumeDetail(
        cv_volume_id=row[0],
        name=row[1],
        owned=row[2],
        enriched=row[3],
        count_of_issues=row[4],
        start_year=row[5],
        cover_url=row[6],
        # D98: computed here, on the payload that shows a cover and a colour together,
        # and written inside the request's transaction (the connection commits on a
        # clean exit). A tint that cannot be had is `null`, never an error: the colour
        # is the nicety, not the volume.
        tint=tints.ensure(conn, row[0], row[6]),
        fetched=row[7],
        ongoing=row[8],
        paired=bool(row[9]),
        issues=issues,
    )


def planned_calls(conn: psycopg.Connection, cv_volume_id: int) -> int:
    """Calls the issue list costs: one page per 100 issues, never zero."""
    row = volume_row(conn, cv_volume_id)
    if row is None or not row[4]:
        return 1
    return max(1, math.ceil(row[4] / PAGE_SIZE))


def queued_lists(
    conn: psycopg.Connection, only: Literal["current", "all"] = "current"
) -> list[QueuedVolume]:
    """D123: the volumes whose stored issue list is short, from local metadata only.

    The refresh just wrote ComicVine's counts into `cv.volume`; this reads them back
    against the issue rows we hold (`queued_from_stored_metadata`), which is the same
    question tier 2 of the queue asks and the same one that put those volumes on the
    page. Nothing is re-fetched: asking costs no call, so the button that drains the
    queue can be honest about what it will do before it does it.

    `only` is the refresh's scope, because the drain answers the chips the page drew:
    `current` is the ongoing shelf, `all` every owned volume.
    """
    return [
        QueuedVolume(
            cv_volume_id=item.cv_volume_id, name=item.name, reasons=list(item.reasons)
        )
        for item in queued_from_stored_metadata(conn, only)
    ]


def gcd_series_for(conn: psycopg.Connection, cv_volume_id: int) -> int:
    """The GCD series this volume maps to, or 0 when it is not on the shelf."""
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_series_id from volume_crosswalk "
            "where cv_volume_id = %s and orphaned_at is null "
            "order by gcd_series_id limit 1",
            (cv_volume_id,),
        )
        row = cur.fetchone()
    return row[0] if row else 0


def gcd_series_name(conn: psycopg.Connection, gcd_series_id: int | None) -> str | None:
    """The GCD series' name, for a page that has to print it (D144)."""
    if not gcd_series_id:
        return None
    with conn.cursor() as cur:
        cur.execute("select name from gcd.gcd_series where id = %s", (gcd_series_id,))
        row = cur.fetchone()
    return str(row[0]) if row is not None and row[0] else None


def _paired(conn: psycopg.Connection, cv_volume_id: int) -> bool:
    """D121: a live crosswalk row means the volume knows its GCD series."""
    with conn.cursor() as cur:
        cur.execute(
            "select exists (select 1 from volume_crosswalk "
            "where cv_volume_id = %s and orphaned_at is null)",
            (cv_volume_id,),
        )
        return bool(cur.fetchone()[0])


def _crosswalked(conn: psycopg.Connection, cv_volume_id: int) -> int:
    """How many of this volume's issues have a live GCD issue crosswalk row."""
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from issue_crosswalk w "
            "where w.orphaned_at is null and w.cv_issue_id in "
            "(select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (cv_volume_id,),
        )
        return int(cur.fetchone()[0])


class VolumePairResult(BaseModel):
    """What "Match to GCD" did — the matcher's verdict, and what moved (D121).

    `already_paired` is the idempotence: a second click runs the same code, finds a
    live crosswalk row already there and writes nothing, so the page can answer
    "already paired" instead of pretending it matched something.

    D127 names the boolean `paired`; `volume_paired` is D121's name for the same fact and
    stays because the page and its tests read it there. `gcd_series_id` is the series the
    volume is paired with after the call, which is how the picker knows its pick landed.
    """

    volume_paired: bool
    paired: bool = False
    issues_crosswalked: int
    editions: dict[str, int]
    already_paired: bool = False
    decision: str = ""
    #: D144: `pairing.describe`'s sentence for whichever decision came out, so a page
    #: can say why a volume is *still* CV-only instead of only that nothing matched.
    reason: str | None = None
    gcd_series_id: int | None = None
    #: D144: the series' name and the candidates that were weighed, for the toast.
    gcd_series_name: str | None = None
    candidates: list[PairingCandidate] = []


class VolumePairRequest(BaseModel):
    """D127: the body `POST /volumes/{id}/pair` accepts, and it is optional.

    No body at all is D121's button: run the matcher and take its verdict. A
    `gcd_series_id` is the owner pointing at one of the candidates the verdict listed —
    the decision the driver used to make by hand for cv 25959.
    """

    gcd_series_id: int | None = None


class VolumePairing(BaseModel):
    """D127: the volume's recorded verdict, with its candidates made legible.

    Read-only. `decision == "ambiguous"` with three candidates is cv 25959's shape: the
    fetch recorded it and until D127 nothing could read it, so the choice lived in a
    chat thread instead of on the page that needed it.
    """

    cv_volume_id: int
    decision: str
    paired: bool
    checked_at: datetime | None = None
    gcd_series_id: int | None = None
    candidates: list[PairingCandidate] = []


def pairing_candidates(
    conn: psycopg.Connection,
    rows: Sequence[dict[str, Any]],
    issues: Sequence[volumes.VolumeIssue] = (),
) -> list[PairingCandidate]:
    """The record's candidate JSON, with the years and the two counts added.

    Everything is read for the candidates named and nothing else: a volume page must not
    cost a pass over the dump's issues to print three rows. `pair_issues` is
    `volumes.pair_issues` — the same pure function `apply` uses — so the count the modal
    shows is the count the write produces, not an estimate of it.
    """
    if not rows:
        return []
    wanted = [int(row["gcd_series_id"]) for row in rows]
    series_rows = volumes.series_issues(conn, wanted)
    with conn.cursor() as cur:
        cur.execute(
            "select id, year_began, year_ended from gcd.gcd_series where id = any(%s)",
            (wanted,),
        )
        found = cur.fetchall()
    years = {int(row[0]): (row[1], row[2]) for row in found}
    enriched: list[PairingCandidate] = []
    for row in rows:
        series_id = int(row["gcd_series_id"])
        series_issue_rows = series_rows.get(series_id, ())
        began, ended = years.get(series_id, (None, None))
        enriched.append(
            PairingCandidate(
                gcd_series_id=series_id,
                name=str(row.get("name") or ""),
                name_score=float(row.get("name_score") or 0.0),
                tier=str(row.get("tier") or ""),
                year_rule=str(row.get("year_rule") or ""),
                year_began=int(began) if began is not None else None,
                year_ended=int(ended) if ended is not None else None,
                series_issues=len(series_issue_rows),
                pair_issues=(
                    len(volumes.pair_issues(issues, series_issue_rows))
                    if issues
                    else 0
                ),
            )
        )
    return enriched


def _checked_at(conn: psycopg.Connection, cv_volume_id: int) -> datetime | None:
    """When the recorded verdict was written, or None when none was."""
    with conn.cursor() as cur:
        cur.execute(
            "select checked_at from volume_pairing where cv_volume_id = %s",
            (cv_volume_id,),
        )
        row = cur.fetchone()
    return row[0] if row else None


def volume_pairing(
    conn: psycopg.Connection, cv_volume_id: int
) -> VolumePairing | None:
    """D127: the volume's latest verdict with its candidates made legible.

    `None` is "no such volume", which the route turns into a 404. A volume no fetch has
    paired yet answers a verdict with `decision=""` and no candidates rather than a 404:
    "nobody has looked" is an answer the page can print.
    """
    if volume_row(conn, cv_volume_id) is None:
        return None
    paired = _paired(conn, cv_volume_id)
    series_id = gcd_series_for(conn, cv_volume_id) or None
    verdict = pairing.read(conn, cv_volume_id)
    if verdict is None:
        return VolumePairing(
            cv_volume_id=cv_volume_id,
            decision="",
            paired=paired,
            gcd_series_id=series_id,
        )
    planned = volumes.plan_volumes(conn, only=cv_volume_id)
    issues = planned[0].issues if planned else ()
    return VolumePairing(
        cv_volume_id=cv_volume_id,
        decision=verdict.decision,
        paired=paired or verdict.paired,
        checked_at=_checked_at(conn, cv_volume_id),
        gcd_series_id=series_id,
        candidates=pairing_candidates(conn, list(verdict.candidates), issues),
    )


def pairing_outcome(
    conn: psycopg.Connection,
    cv_volume_id: int,
    result: pairing.Pairing | None,
) -> PairingOutcome | None:
    """D144: one pass's verdict as the fetch routes answer with it.

    `None` when the pass never ran a pairing step. Otherwise the record's own word and
    its reason, the series when it paired, and the candidates it weighed (with the
    counts `pairing_candidates` adds) when it did not — which is everything the page
    needs to say "paired to GCD series 105112" or "still CV-only: ambiguous — three
    candidates", the two sentences the owner was missing.

    Reads only: no ComicVine call, so a fetch's answer cannot move `cv.request_log`.
    """
    if result is None:
        return None
    paired = bool(result.paired)
    series_id = (gcd_series_for(conn, cv_volume_id) or None) if paired else None
    return PairingOutcome(
        cv_volume_id=cv_volume_id,
        decision=result.decision,
        paired=paired,
        reason=pairing.describe(result.decision),
        gcd_series_id=series_id,
        gcd_series_name=gcd_series_name(conn, series_id),
        candidates=pairing_candidates(conn, list(result.candidates)),
    )


def pair_with_gcd(
    conn: psycopg.Connection, cv_volume_id: int, gcd_series_id: int | None = None
) -> VolumePairResult | None:
    """Run the matcher for one volume, then re-project the editions (D121).

    This is D117's hook on demand: `pairing.pair_after_fetch` does the canonical rows,
    the unpaired-volume tier and the gate, and `editions.sync_editions` puts the new
    issue identities into the books that reprint them. Nothing here touches
    ComicVine — the matcher reads the local dump and the crosswalk — so
    `cv.request_log` cannot move, and a second call is a no-op.

    D127: with a `gcd_series_id` the decision is the owner's, not the gate's.
    `volumes.apply_candidate` writes that pair through the same code a reviewed CLI
    apply runs, and the verdict is recorded as `manual` so the page stops asking. A
    paired volume keeps the pair it has — D121's idempotence — so a second pick cannot
    write a second row beside the first.

    `None` is "no such volume, or no such series"; the route turns that into a 404.
    """
    if volume_row(conn, cv_volume_id) is None:
        return None
    already = _paired(conn, cv_volume_id)
    before = _crosswalked(conn, cv_volume_id)
    if gcd_series_id is None:
        decision = pairing.pair_after_fetch(conn, cv_volume_id).decision
    elif already:
        decision = pairing.DECISION_PAIRED
    else:
        if volumes.apply_candidate(conn, cv_volume_id, gcd_series_id) is None:
            return None
        pairing.record(
            conn, cv_volume_id, volumes.MANUAL_METHOD, paired=True, candidates=()
        )
        decision = volumes.MANUAL_METHOD
    # D212: a person's pick pairs the volume; the issue the dump files without a number
    # still has no row, because D140/D212's rule only reaches a *paired* volume and this
    # one has only just become one. Running the pass here is what makes the click that
    # pairs Batman: Vengeance of Bane II also give its `[2]` one-shot its identity —
    # without it the page paired the volume and left the issue saying "no identity",
    # which is the report that opened this. Silent when there is nothing to do.
    stragglers.reconcile(conn, cv_volume_id)
    after = _crosswalked(conn, cv_volume_id)
    linked = editions.sync_editions(conn)
    paired = _paired(conn, cv_volume_id)
    series_id = (gcd_series_for(conn, cv_volume_id) or None) if paired else None
    # D144: the verdict's record is the candidates' source, so a page that asks what
    # happened reads the same rows the fetch wrote rather than a second guess.
    verdict = pairing.read(conn, cv_volume_id)
    return VolumePairResult(
        volume_paired=paired,
        paired=paired,
        issues_crosswalked=max(0, after - before),
        editions=linked,
        already_paired=already,
        decision=decision,
        reason=pairing.describe(decision),
        gcd_series_id=series_id,
        gcd_series_name=gcd_series_name(conn, series_id),
        candidates=pairing_candidates(
            conn, list(verdict.candidates) if verdict is not None else []
        ),
    )


def fetch_issues(
    conn: psycopg.Connection,
    client: ComicVineClient,
    cv_volume_id: int,
    *,
    notify: bool = True,
) -> int:
    """Fetch and store one volume's issue list; return the rows touched.

    `store_issues` is the same path the CLI uses, so the issue rows, their
    cover URLs and their GCD gap status land in one place. A volume that is not
    on the shelf maps to no GCD series and is stored with series 0, which makes
    every one of its issues `missing` — true, since the catalogue has no GCD
    series to match against. `notify` is forwarded so manual callers can store
    new issues without recording a notification event.
    """
    issues = fetch_volume_issues(client, cv_volume_id)
    if not issues:
        return 0
    return store_issues(
        conn, issues, gcd_series_for(conn, cv_volume_id), notify=notify
    ).fetched


#: A volume counts as ongoing while its newest issue went on sale inside this
#: window. ComicVine publishes no "ongoing" flag, so this is the signal the data
#: actually holds: weekly and monthly runs land inside a quarter, a finished run
#: does not. It is a judgement, and it is the one thing in the block that changes
#: on its own as time passes.
ONGOING_WINDOW_DAYS = 90


def series_type(latest_release: date | None, today: date | None = None) -> str | None:
    """`ongoing`, `completed`, or `null` when the volume holds no dated issue."""
    if latest_release is None:
        return None
    reference = today or date.today()
    return (
        "ongoing"
        if (reference - latest_release).days <= ONGOING_WINDOW_DAYS
        else "completed"
    )


#: The frontend the notes link back to. `LONGBOX_WEB_ORIGIN` is the deployed
#: frontend origin when it is set; local runs fall back to a placeholder.
DEFAULT_WEB_ORIGIN = "https://longbox.example.com"


def volume_app_url(cv_volume_id: int) -> str:
    """The volume's page in the app, as the hash router addresses it."""
    origin = (
        (os.environ.get("LONGBOX_WEB_ORIGIN") or "").strip().rstrip("/")
        or DEFAULT_WEB_ORIGIN
    )
    return f"{origin}/#/volumes/{cv_volume_id}"


def load_volume_export(
    conn: psycopg.Connection, cv_volume_id: int
) -> VolumeExport | None:
    """One volume as Obsidian frontmatter, or None when the volume is unknown.

    The note's template holds six keys and Longbox fills three of them: the title,
    the cover, and the volume's own address in the app. The rest — `status`,
    `rating`, `tags` — are the owner's, written in Obsidian, and ship as `null`.
    """
    with conn.cursor() as cur:
        cur.execute(
            EXPORT_SQL,
            (cv_volume_id, cv_volume_id, cv_volume_id, cv_volume_id),
        )
        row = cur.fetchone()
        if row is None:
            return None

    _id, name, _start_year, _last_cover_year, _publisher, cover_url = row[:6]
    fields = ExportFields(
        title=name,
        cover=cover_url,
        app_url=volume_app_url(cv_volume_id),
    )
    return VolumeExport(
        cv_volume_id=cv_volume_id,
        name=name,
        fields=fields,
        yaml=render_frontmatter(fields.model_dump()),
    )
