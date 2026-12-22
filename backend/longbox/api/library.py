"""Read-only projection of the shelf for the library view."""

from __future__ import annotations

from datetime import date

import psycopg
from pydantic import BaseModel

# D168: step 1's third group is a book, not a volume, so it is drawn by the module
# that owns editions. The candidates group's models still live here, next to the
# volumes they sit under.
from longbox.api.cv_volume_hidden import not_hidden
from longbox.api.editions import ListEditionCandidate
from longbox.api.next_release import NextRelease, resolve_many

SERIES_SQL = """
select cs.id,
       cs.cv_volume_id,
       coalesce(
           nullif(cs.name, ''),
           nullif(cv.name, ''),
           'CV volume ' || cs.cv_volume_id
       ) as name,
       cs.gcd_series_id is not null as linked,
       (
           select count(*)
           from canonical_issue ci
           where ci.canonical_series_id = cs.id
       ) as issue_count,
       (
           select count(*)
           from canonical_issue ci
           join user_issue_read r on r.canonical_issue_id = ci.id
           where ci.canonical_series_id = cs.id
       ) as read_count,
       exists(
           select 1 from user_series_reading sr
           where sr.canonical_series_id = cs.id
       ) as reading,
       exists(
           select 1 from user_series_favourite sf
           where sf.canonical_series_id = cs.id
       ) as favourite,
       coalesce(
           (
               select array_agg(t.tag order by t.tag)
               from user_series_tag t
               where t.canonical_series_id = cs.id
           ),
           '{{}}'
       ) as tags,
       -- D115: when this volume was last read, which is what the wall is sorted by.
       -- A volume nobody has read has no mark, so it sinks below every read one.
       (
           select max(r.read_at)
           from canonical_issue ci
           join user_issue_read r on r.canonical_issue_id = ci.id
           where ci.canonical_series_id = cs.id
       ) as last_read
from canonical_series cs
left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id
order by last_read desc nulls last, name, cs.id
"""

SERIES_ISSUE_ORDER = "coalesce(gi.sort_code, 0), gi.id, ci.id"

# D13: the shelf is `canonical_issue`, not the crosswalk. A ComicVine-only issue
# (no GCD twin yet) has no crosswalk row — the column is NOT NULL — so joining the
# crosswalk here hid it from the shelf and from its read mark. The GCD fields are
# coalesced with ComicVine's so a row without a GCD side still prints a number, a
# date and a cover.
ISSUES_SQL = f"""
select ci.id,
       cs.id as canonical_series_id,
       coalesce(
           nullif(cs.name, ''),
           nullif(cv.name, ''),
           'CV volume ' || cs.cv_volume_id,
           'Unknown series'
       ) as series_name,
       coalesce(gi.number, cvi.issue_number, '') as issue_number,
       coalesce(nullif(cvi.issue_name, ''), nullif(gi.title, ''), '') as title,
       coalesce(gi.key_date, cvi.cover_date) as cover_date,
       coalesce(gi.on_sale_date, cvi.store_date) as store_date,
       cvi.cover_url,
       r.read_at
from canonical_issue ci
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
left join canonical_series cs on cs.id = ci.canonical_series_id
left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id
left join user_issue_read r on r.canonical_issue_id = ci.id
order by series_name, {SERIES_ISSUE_ORDER}
"""


LISTS_SQL = """
select l.id,
       l.name,
       (select count(*) from user_reading_list_issue li where li.list_id = l.id),
       (select count(*)
          from user_reading_list_issue li
          join user_issue_read r on r.canonical_issue_id = li.canonical_issue_id
         where li.list_id = l.id)
from user_reading_list l
order by l.name, l.id
"""

# The Library gallery (D3): one row per volume, with the three stored marks and
# the three derived states already decided.
#
# Two rules are the whole point of doing this here rather than in the page:
#
# - Every count is over **base issues only** — a variant printing is not a second
#   issue on the shelf. Today that filter changes nothing (C0 §9: 0 of 4,592), so
#   it is a rule written down rather than a rule that bites, which is exactly when
#   it is cheap to write.
# - `finished`, `caught_up` and `partial` are computed, never stored. They are
#   functions of the read marks and of GCD's `is_current`; a column holding them
#   would be a third fact to keep true. A volume can satisfy several of these at
#   once, which is why they are flags and not one status.
#
# `is_current` is GCD's editorial flag and exists for 106 of the 110 series; the
# four unlinked ones coalesce to 0, so "no flag" reads as "not current" and a
# fully read unlinked series can be finished. Claiming an unlinked series is still
# running would be asserting something nothing in the database says.
#
# D11 draws that distinction properly: the derived states above use the flag as a
# boolean, but the card's `ongoing` column is **tri-state** — `null` for a series
# with no GCD link. The badge reads that column, so an unlinked series renders as
# unknown instead of silently claiming to be finished.
#
# The card's face is the catalogue's cover and start year when the volume was
# enriched (M16), and otherwise the cover and cover date of its first fetched
# issue — the same fallback `volumes.py` uses, so a card and its volume page
# cannot disagree about the picture.
# D218: this is an f-string so the ignored-volume predicate can be spliced in, which
# is why the two empty-array literals below are written `'{{}}'`.
GALLERY_SQL = f"""
with base as (
    -- D13: counted over `canonical_issue`, not over the live crosswalk. The five
    -- ComicVine-only issues (no GCD twin, so no crosswalk row) are on the shelf and
    -- one of them is read; the inner join hid both the card's issue and its read.
    -- The variant filter stays, but as "no GCD row at all" rather than "null", so a
    -- CV-only issue is a base issue instead of being filtered out.
    select ci.canonical_series_id as series_id,
           count(*) as issue_count,
           count(r.canonical_issue_id) as read_count
    from canonical_issue ci
    left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
    left join user_issue_read r on r.canonical_issue_id = ci.id
    where gi.id is null or gi.variant_of_id is null
    group by 1
),
face as (
    select i.cv_volume_id,
           min(substring(i.cover_date from '^[0-9]{4}')::int) as first_year,
           (array_agg(i.cover_url order by i.cover_date nulls last, i.cv_issue_id))[1]
               as cover_url
    from cv.issue i
    group by 1
),
flags as (
    select cs.id,
           cs.cv_volume_id,
           coalesce(nullif(cs.name, ''), nullif(cv.name, ''),
                    'CV volume ' || cs.cv_volume_id) as name,
           coalesce(cat.start_year, face.first_year) as start_year,
           -- D18: the owner's cover wins over the catalogue's and over the first
           -- issue's, in that order. The two source covers are facts; only the
           -- pasted one is stored, in `user_series_cover`.
           coalesce(custom.cover_url, cat.cover_url, face.cover_url) as cover_url,
           -- D98: the cover's dominant colour, as `"H S% L%"`. The column the lazy
           -- volume payload and `python -m longbox.tints --shelf` fill; the list only
           -- reads it, because a Library page that decoded 110 JPEGs would be a page
           -- that took a second to say what colour its cards are.
           cat.tint,
           coalesce(gs.is_current, 0) = 1 as current_flag,
           case
               when cs.gcd_series_id is null then null
               else coalesce(gs.is_current, 0) = 1
           end as is_current,
           coalesce(base.issue_count, 0) as issue_count,
           coalesce(base.read_count, 0) as read_count,
           -- D123: how many issues ComicVine says this volume has, and how many
           -- of those we hold. The refresh upserts the count into cv.volume and
           -- the stored list into cv.issue, so the difference is "new on
           -- ComicVine" — the one thing here that comes from CV metadata. The
           -- caught-up badge below stays canonical-derived and never reads this.
           cv.count_of_issues as cv_count_of_issues,
           greatest(
               coalesce(cv.count_of_issues, 0)
               - (select count(*) from cv.issue i where i.cv_volume_id = cs.cv_volume_id),
               0
           ) as new_issues,
           exists (select 1 from user_series_reading sr
                   where sr.canonical_series_id = cs.id) as reading,
           exists (select 1 from user_series_favourite sf
                   where sf.canonical_series_id = cs.id) as favourite,
           -- D4b: a hidden volume is not in the Library, so it is not on a card.
           exists (select 1 from user_series_hidden h
                   where h.canonical_series_id = cs.id) as hidden,
           coalesce((select array_agg(t.tag order by t.tag)
                     from user_series_tag t
                     where t.canonical_series_id = cs.id), '{{}}') as tags,
           -- D115: the wall is sorted by the last read, newest first, and every
           -- unread volume after the read ones. Computed here so the order the
           -- page draws is the order this query states.
           (select max(r.read_at)
            from canonical_issue ci2
            join user_issue_read r on r.canonical_issue_id = ci2.id
            where ci2.canonical_series_id = cs.id) as last_read
    from canonical_series cs
    left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id
    left join cv.catalog_volume cat on cat.cv_volume_id = cs.cv_volume_id
    left join gcd.gcd_series gs on gs.id = cs.gcd_series_id
    left join base on base.series_id = cs.id
    left join face on face.cv_volume_id = cs.cv_volume_id
    left join user_series_cover custom on custom.canonical_series_id = cs.id
)
select id, cv_volume_id, name, start_year, cover_url, tint, is_current,
       issue_count, read_count, cv_count_of_issues, new_issues, reading,
       -- D20: the Reading button is one stored flag; the tabs split that flag by how
       -- far the volume has got, and never store the split. Reading is the flag with
       -- something read and something left, To read is the flag with nothing read.
       -- Nothing read and no flag is "untouched": in no tab but All. A fully read
       -- volume is Finished (or Caught up while ongoing) and never Reading.
       reading and read_count > 0 and read_count < issue_count as in_reading,
       reading and read_count = 0 as to_read,
       favourite, tags,
       read_count > 0 and read_count = issue_count and issue_count > 0
           and not current_flag as finished,
       current_flag and issue_count > 0 and read_count = issue_count as caught_up,
       read_count > 0 and read_count < issue_count and not reading as partial,
       last_read
from flags
where not hidden
  -- D218: an ignored ComicVine volume has no card, and the reading lists' own
  -- candidate query is this CTE with a filter on top, so its step 1 loses the row
  -- too — a wrong pull is not offered again.
  -- D220: the outer table here is the `flags` CTE, so the correlation names it.
  and {not_hidden("flags", "cv_volume_id")}
order by last_read desc nulls last, name, id
"""

# Tags count over the cards the page shows, not over the whole catalogue: a chip
# reading "3" that filters to nothing is worse than no chip.
TAG_COUNTS_SQL = """
select t.tag, count(*) as series_count
from user_series_tag t
where not exists (
    select 1 from user_series_hidden h where h.canonical_series_id = t.canonical_series_id
)
group by t.tag
order by t.tag
"""


# D151: step 1 of the add flow, as one query.
#
# A reading list is built *by volume*, and the owner's confusion — "typed Batman, got 52
# and Absolute Batman" — was an issue-level search answering a volume-level question. So
# this searches volume **names only**, over the same rows the Library draws (the gallery's
# CTEs, reused rather than copied, so a candidate and its card cannot disagree about a
# name, a year, a cover or a count), and it says for each volume how many of its issues
# the list already holds.
#
# `in_list` is a count and not a flag: step 1's badge reads "3 in list", and step 2 needs
# to know which of the volume's issues are already there, which is the run query below.
# The gallery's own `--` commentary is dropped: one of those comments names the
# tint as `"H S% L%"`, and psycopg reads a bare `%` in a *parameterised* query as a
# broken placeholder. The SQL is the same either way; the rationale lives above.
_GALLERY_ROWS = chr(10).join(
    line
    for line in GALLERY_SQL[: GALLERY_SQL.rindex("order by")].splitlines()
    if not line.strip().startswith("--")
)

CANDIDATES_SQL = (
    "with gallery as ("
    + _GALLERY_ROWS
    + ") "
    + """
select g.id,
       g.cv_volume_id,
       g.name,
       g.start_year,
       g.cover_url,
       g.issue_count,
       g.read_count,
       (select count(*)
          from user_reading_list_issue li
          join canonical_issue ci on ci.id = li.canonical_issue_id
         where li.list_id = %s and ci.canonical_series_id = g.id) as in_list
from gallery g
where (%s = '' or g.name ilike '%%' || %s || '%%')
order by g.name, g.id
"""
)


class ListCandidate(BaseModel):
    """One row of the add flow's step 1: a shelf volume, and how much of it is held.

    `canonical_series_id` is what the bulk routes address (`/lists/{id}/series/{sid}/all`)
    and what step 2 asks for the volume's run; `cv_volume_id` is what `#/volumes/<id>`
    addresses, so a row can be opened elsewhere later without a second lookup.
    """

    canonical_series_id: int
    cv_volume_id: int
    name: str
    start_year: int | None
    cover_url: str | None
    issue_count: int
    read_count: int
    #: How many of this volume's issues the list already holds; 0 for none of them.
    in_list: int


#: D157: how many catalogue rows one search may carry. Twenty is what fits the sheet
#: without turning step 1 into a catalogue browser; the shelf group above it is the
#: owner's own volumes and is capped by nothing but their library.
CATALOGUE_LIMIT = 20


class CatalogueCandidate(BaseModel):
    """D157: a volume ComicVine knows and this shelf does not hold.

    It has no `canonical_series_id`, because nothing local addresses its run yet — the
    whole/range/pick step is keyed on canonical rows, and a catalogue volume has none
    until its issues are fetched. `on_shelf` is the D-L2 label's fact, and it is always
    false here: a volume that is on the shelf is answered by the `shelf` group instead.
    """

    cv_volume_id: int
    name: str
    start_year: int | None
    publisher: str | None
    issue_count: int | None
    cover_url: str | None
    on_shelf: bool = False


class ListCandidates(BaseModel):
    """D157: step 1's answer — the shelf's volumes, then the catalogue's.

    The shelf group is the local query it always was (instant, no ComicVine call). The
    catalogue group is present only when the term is non-empty and a search could be paid
    for; an empty query never calls ComicVine.
    """

    shelf: list[ListCandidate]
    catalogue: list[CatalogueCandidate]
    #: D168: the shelf's books — the answer to an arc that spans volumes. Local data,
    #: so it is present for an empty query too, and never costs a call.
    editions: list[ListEditionCandidate] = []


def shelf_volume_ids(conn: psycopg.Connection) -> set[int]:
    """Every ComicVine volume this shelf holds — the catalogue group's exclusion set."""
    with conn.cursor() as cur:
        cur.execute("select cv_volume_id from cv.volume")
        return {int(row[0]) for row in cur.fetchall()}


def _whole(value: object) -> int | None:
    """ComicVine types most numbers as strings; a shape change is not a page failure."""
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _linked_name(value: object) -> str | None:
    """`{"name": "DC Comics", ...}` or the bare string, or nothing."""
    if isinstance(value, dict):
        name = value.get("name")
        return str(name) if name else None
    return str(value) if isinstance(value, str) and value else None


def catalogue_candidates(
    payload: dict[str, object],
    on_shelf: set[int],
    limit: int = CATALOGUE_LIMIT,
    hidden: set[int] | None = None,
) -> list[CatalogueCandidate]:
    """D157: the search reply as step 1 draws it — pure, so a test needs no network.

    Volumes the shelf already holds are dropped rather than labelled: they are in the
    `shelf` group, with their holdings and their step 2, and a second row of the same
    volume would be the same answer twice. A row with no name or no id is a shape drift,
    not a volume, and is skipped.

    D218: so is an ignored volume. This group is a ComicVine reply, so the exclusion
    arrives as a set rather than a predicate — but the rule is the query's own: a wrong
    pull the owner has dismissed is not offered back to him by the next search.
    """
    rows: list[CatalogueCandidate] = []
    results = payload.get("results")
    if not isinstance(results, list):
        return rows
    ignored = hidden or set()
    for item in results:
        if not isinstance(item, dict):
            continue
        cv_volume_id = _whole(item.get("id"))
        if cv_volume_id is None or cv_volume_id in on_shelf:
            continue
        if cv_volume_id in ignored:
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        image = item.get("image")
        cover_url = None
        if isinstance(image, dict):
            cover_url = (
                image.get("small_url")
                or image.get("screen_url")
                or image.get("thumb_url")
            )
        rows.append(
            CatalogueCandidate(
                cv_volume_id=cv_volume_id,
                name=name,
                start_year=_whole(item.get("start_year")),
                publisher=_linked_name(item.get("publisher")),
                issue_count=_whole(item.get("count_of_issues")),
                cover_url=str(cover_url) if cover_url else None,
            )
        )
        if len(rows) >= limit:
            break
    return rows


def load_candidates(
    conn: psycopg.Connection, list_id: int, query: str = ""
) -> list[ListCandidate]:
    """The shelf's volumes, filtered by name, with the list's holdings per volume."""
    term = query.strip()
    with conn.cursor() as cur:
        cur.execute(CANDIDATES_SQL, (list_id, term, term))
        return [
            ListCandidate(
                canonical_series_id=row[0],
                cv_volume_id=row[1],
                name=row[2],
                start_year=row[3],
                cover_url=row[4],
                issue_count=row[5],
                read_count=row[6],
                in_list=row[7],
            )
            for row in cur.fetchall()
        ]


class LibrarySeries(BaseModel):
    canonical_series_id: int
    cv_volume_id: int
    name: str
    linked: bool
    issue_count: int
    read_count: int
    reading: bool
    favourite: bool
    tags: list[str]
    #: D115: the last read mark this volume carries, or null when nobody read it.
    last_read: date | None = None


class LibraryIssue(BaseModel):
    canonical_issue_id: int
    canonical_series_id: int | None
    series_name: str
    issue_number: str
    title: str
    cover_date: str | None
    store_date: str | None
    cover_url: str | None
    read: bool
    read_at: date | None


class LibraryList(BaseModel):
    id: int
    name: str
    issue_count: int
    #: D150: what the Lists tab's master row prints as "3 / 12 read".
    read_count: int = 0


class LibraryResponse(BaseModel):
    series: list[LibrarySeries]
    issues: list[LibraryIssue]
    # Names and counts only. The entries live behind GET /lists/{id}: putting
    # them here would grow the 4,592-row payload for a control most rows ignore.
    lists: list[LibraryList]


class GalleryVolume(BaseModel):
    """One card: the volume, its counts, its marks and its derived states."""

    canonical_series_id: int
    cv_volume_id: int
    name: str
    start_year: int | None
    cover_url: str | None
    #: D98: the cover's colour as `"H S% L%"`, or null when it has not been computed.
    tint: str | None = None
    issue_count: int
    read_count: int
    #: D123: ComicVine's own issue count for the volume, or null when the
    #: metadata has never been pulled. Nothing derives a status from it.
    cv_count_of_issues: int | None = None
    #: D123: how many of those we do not hold — the "N new on ComicVine" marker.
    new_issues: int = 0
    # Stored marks.
    reading: bool
    favourite: bool
    # Derived in SQL, never stored: see GALLERY_SQL. `in_reading` and `to_read` are
    # the Reading flag split by progress (D20); a volume can be in at most one.
    in_reading: bool
    to_read: bool
    finished: bool
    caught_up: bool
    partial: bool
    #: GCD's editorial flag through the series link: `null` when there is no link,
    #: which is "unknown", never "not ongoing" (D11).
    ongoing: bool | None
    tags: list[str]
    #: D115: the wall's sort key — newest read first, unread volumes last.
    last_read: date | None = None
    #: D229: when the next issue of a still-running series should land — the volume
    #: page's own answer (`next_release.resolve`), read for the whole shelf in three
    #: statements rather than one per card. A statement, never a status: nothing here
    #: derives `caught_up` or any other flag (D123).
    next_release: NextRelease = NextRelease(date=None, source="none")


class GalleryTag(BaseModel):
    tag: str
    series_count: int


class LibraryGallery(BaseModel):
    """The Library page in one response: 110 volumes, their tags, and the lists."""

    volumes: list[GalleryVolume]
    tags: list[GalleryTag]
    lists: list[LibraryList]
    total_issues: int
    total_read: int


def load_library(conn: psycopg.Connection) -> LibraryResponse:
    with conn.cursor() as cur:
        cur.execute(SERIES_SQL)
        series = [
            LibrarySeries(
                canonical_series_id=row[0],
                cv_volume_id=row[1],
                name=row[2],
                linked=row[3],
                issue_count=row[4],
                read_count=row[5],
                reading=row[6],
                favourite=row[7],
                tags=list(row[8]),
                last_read=row[9],
            )
            for row in cur.fetchall()
        ]
        cur.execute(ISSUES_SQL)
        issues = [
            LibraryIssue(
                canonical_issue_id=row[0],
                canonical_series_id=row[1],
                series_name=row[2],
                issue_number=row[3],
                title=row[4],
                cover_date=row[5],
                store_date=row[6],
                cover_url=row[7],
                read=row[8] is not None,
                read_at=row[8],
            )
            for row in cur.fetchall()
        ]
        cur.execute(LISTS_SQL)
        lists = [
            LibraryList(
                id=row[0], name=row[1], issue_count=row[2], read_count=row[3]
            )
            for row in cur.fetchall()
        ]
    return LibraryResponse(series=series, issues=issues, lists=lists)


def load_gallery(conn: psycopg.Connection) -> LibraryGallery:
    """The Library page's one response: cards, tags, lists, and the two totals."""
    with conn.cursor() as cur:
        cur.execute(GALLERY_SQL)
        rows = cur.fetchall()
    # D229: the whole shelf's next-release dates in two set-based reads, after the
    # cursor is done — the card and the volume page must answer with the same date and
    # the same source, and looping `resolve` here would be 250 statements per page.
    next_release = resolve_many(
        conn, [(row[0], row[1]) for row in rows], date.today()
    )
    with conn.cursor() as cur:
        volumes = [
            GalleryVolume(
                canonical_series_id=row[0],
                cv_volume_id=row[1],
                name=row[2],
                start_year=row[3],
                cover_url=row[4],
                tint=row[5],
                ongoing=row[6],
                issue_count=row[7],
                read_count=row[8],
                cv_count_of_issues=row[9],
                new_issues=row[10],
                reading=row[11],
                in_reading=row[12],
                to_read=row[13],
                favourite=row[14],
                tags=list(row[15]),
                finished=row[16],
                caught_up=row[17],
                partial=row[18],
                last_read=row[19],
                next_release=next_release[row[0]],
            )
            for row in rows
        ]
        cur.execute(TAG_COUNTS_SQL)
        tags = [
            GalleryTag(tag=row[0], series_count=row[1]) for row in cur.fetchall()
        ]
        cur.execute(LISTS_SQL)
        lists = [
            LibraryList(
                id=row[0], name=row[1], issue_count=row[2], read_count=row[3]
            )
            for row in cur.fetchall()
        ]
    # The header's two totals are sums of the cards, so a filter can never make
    # the page claim more than it holds.
    return LibraryGallery(
        volumes=volumes,
        tags=tags,
        lists=lists,
        total_issues=sum(volume.issue_count for volume in volumes),
        total_read=sum(volume.read_count for volume in volumes),
    )
