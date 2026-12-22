"""Everything one volume page states, in one read.

Nothing here can call ComicVine, and the two writes only add and remove read marks."""

from __future__ import annotations

from datetime import date

import psycopg
from pydantic import BaseModel

from longbox import tints
from longbox.api.cv_volume_hidden import is_hidden
from longbox.api.descriptions import effective_prose
from longbox.api.editions import kind_label
from longbox.api.next_release import NextRelease
from longbox.api.next_release import resolve as resolve_next_release
from longbox.api.volumes import issue_list_state, load_volume, refresh_hint
from longbox.character_stats import refresh_reads
from longbox.matching import pairing

# The same live crosswalk `library.py` uses: a read or an appearance counts for the
# shelf only while the issue's link is not orphaned.
LIVE_ISSUES = (
    "(select distinct gcd_issue_id from issue_crosswalk where orphaned_at is null)"
)

SERIES_SQL = """
select cs.id,
       cs.name,
       exists (select 1 from user_series_reading sr where sr.canonical_series_id = cs.id),
       exists (select 1 from user_series_favourite sf where sf.canonical_series_id = cs.id),
       -- D4b: hidden is a Library-scoped flag. The page still answers for a hidden
       -- volume; that is how the reader restores it.
       exists (select 1 from user_series_hidden h where h.canonical_series_id = cs.id),
       coalesce((select array_agg(t.tag order by t.tag)
                 from user_series_tag t where t.canonical_series_id = cs.id), '{}'),
       -- D11: GCD's editorial flag through the series link, or null when the
       -- volume has no link and nothing states whether it is still running.
       case
           when cs.gcd_series_id is null then null
           else coalesce(gs.is_current, 0) = 1
       end,
       -- D113: the owner's own on/off, which wins over the computed flag. A
       -- renumbered run, a one-shot typed as current, a link pointing at the wrong
       -- row: none of those is fixable by reading the catalogue again, so the
       -- correction is stored and its absence is what makes GCD's flag effective.
       (select o.ongoing from user_series_ongoing o where o.canonical_series_id = cs.id)
from canonical_series cs
left join gcd.gcd_series gs on gs.id = cs.gcd_series_id
where cs.cv_volume_id = %s
order by cs.id
limit 1
"""

READS_SQL = """
select count(*), min(r.read_at), max(r.read_at)
from canonical_issue ci
join canonical_series cs on cs.id = ci.canonical_series_id
join user_issue_read r on r.canonical_issue_id = ci.id
where cs.cv_volume_id = %s
"""

# The run the page lists, and so the denominator of its "N of M read".
#
# D13: counted over `canonical_issue`, not through the crosswalk — a ComicVine-only
# issue has no crosswalk row, and counting that way made the header disagree with the
# list below it.
#
# D118: and it is exactly `volumes.ISSUES_SQL`'s two populations, so the header can
# never disagree with the list again: every canonical issue of the volume's series,
# plus any fetched issue with no canonical row yet. The owner's case was a volume with
# four fetched pages, a card saying "3 of 227 read", and a header that counted the
# four; the same union in both places is what makes the three agree.
# D196: the rows "Mark all unread" removes. It is `read_all`'s own selection — the
# same `canonical_series` reach the reads count uses — run backwards, so a mark-all
# followed by an unmark-all lands exactly where the volume started: the marks this
# page counts are the marks this deletes, no more and no fewer. Measured 2026-11-29:
# no volume in the catalogue has a canonical issue whose cv issue sits in a different
# volume, so the block's `cv.issue.cv_volume_id` route and this one name the same rows.
UNMARK_SQL = """
delete from user_issue_read
where canonical_issue_id in (
    select ci.id
    from canonical_issue ci
    join canonical_series cs on cs.id = ci.canonical_series_id
    where cs.cv_volume_id = %s
)
returning canonical_issue_id
"""

SHELF_SQL = """
select (
    select count(*)
    from canonical_issue ci
    join canonical_series cs on cs.id = ci.canonical_series_id
    where cs.cv_volume_id = %s
) + (
    select count(*)
    from cv.issue i
    where i.cv_volume_id = %s
      -- The same "not in the first branch" test `volumes.ISSUES_SQL` makes: a fetched
      -- issue whose canonical row has no series yet is listed once, and once only.
      and not exists (
          select 1
          from canonical_issue inrun
          join canonical_series cs on cs.id = inrun.canonical_series_id
          where inrun.cv_issue_id = i.cv_issue_id
            and cs.cv_volume_id = %s
      )
) as run
"""

TAG_SUGGESTIONS_SQL = """
select tag from user_series_tag group by tag order by count(*) desc, tag limit 8
"""

# D14: the volume's own one-line copy, stored by the M16 catalogue enrichment. No
# ComicVine call and no deep fetch involved: 36 of the catalogue's 9,735 volumes
# carry one, and the header prints it only when it is there.
DECK_SQL = """
select nullif(btrim(deck), '') from cv.catalog_volume where cv_volume_id = %s
"""

# D44: the long copy, which the same catalogue call stores. The page prints its first
# paragraph, so this is HTML on the way out of the database and prose by the time the
# response is built.
DESCRIPTION_SQL = """
select description from cv.catalog_volume where cv_volume_id = %s
"""

# D44: the owner's own words over that copy. One row per series, so the page asks by
# the series it already resolved rather than by the volume.
OVERRIDE_SQL = """
select text from user_series_description where canonical_series_id = %s
"""

# D44: what the volume page's menu states up front — whether the catalogue record has
# been fetched, whether it carries any copy, and how much of the issue list is *on file
# with its own page*.
#
# That last count is deliberately the deep fetch's own queue inverted, not the number of
# `cv.issue` rows: "Deep fetch" asks for detail pages, so "all issues fetched" has to
# mean "no detail page left to ask for". A volume can have every issue row and no detail
# page at all (1683 holds 200 rows of 200 and 200 unfetched pages), and a menu that
# counted rows would disable a button whose route would happily plan 25 calls.
CV_STATE_SQL = """
select coalesce(cv.enriched, false),
       nullif(btrim(cv.deck), '') is not null,
       nullif(btrim(cv.description), '') is not null,
       (select count(*)
          from cv.issue i
          join cv.credit_fetch f
            on f.kind = 'issue' and f.target_id = i.cv_issue_id
         where i.cv_volume_id = cv.cv_volume_id),
       coalesce(cv.count_of_issues, v.count_of_issues)
from cv.catalog_volume cv
left join cv.volume v on v.cv_volume_id = cv.cv_volume_id
where cv.cv_volume_id = %s
"""

# The books that reprint the issues on this page. ComicVine is Batman's catalogue
# for 716 issues and GCD records 2,818 collections holding at least one of them, so
# the order is what makes the list useful: what I own first, then what holds most of
# this volume, then the alphabet. `count(*) over ()` carries the total, so the page
# learns "2,818 editions" without a second query.
EDITIONS_SQL = """
select e.id,
       e.name,
       e.number,
       e.year,
       e.is_collection,
       exists (select 1 from user_edition_owned o
               where o.canonical_edition_id = e.id) as owned,
       count(*) as issue_count,
       count(*) over () as total,
       -- D36: the card states what kind of book it is, in the server's own word,
       -- so the volume page and the Editions page cannot spell a kind twice.
       v.kind,
       v.format,
       -- D36: the run it reprints, as this volume numbers it. First and last by
       -- the same numeric-aware order the issue list uses, so #2 precedes #10 and
       -- an annual sorts after the numbered run.
       firsts.issue_number as first_number,
       lasts.issue_number as last_number,
       -- D37: the owner's jacket, else the book's first issue, else nothing. The
       -- "first" row is the one `first_number` names, so a reader who sets a cover
       -- on the first of the run sees the art of the first of the run.
       coalesce(uc.cover_url, firsts.cover_url)
from edition_issue ei
join canonical_issue ci on ci.id = ei.canonical_issue_id
join canonical_series cs on cs.id = ci.canonical_series_id
join canonical_edition e on e.id = ei.canonical_edition_id
join v_edition v on v.edition_id = e.id
-- The first and the last issue of the run, in the order the issue list below
-- prints. Two lookups rather than one aggregate, because "last" is the whole
-- ascending order read backwards, not the same order with one key reversed.
left join lateral (
    select i.issue_number, i.cover_url
    from edition_issue ei2
    join canonical_issue ci2 on ci2.id = ei2.canonical_issue_id
    join canonical_series cs2 on cs2.id = ci2.canonical_series_id
    join cv.issue i on i.cv_issue_id = ci2.cv_issue_id
    where ei2.canonical_edition_id = e.id
      and cs2.cv_volume_id = %s
    order by
        case when i.issue_number ~ '^[0-9]' then 0 else 1 end,
        nullif(substring(i.issue_number from '^[0-9]+'), '')::numeric,
        lower(i.issue_number),
        i.cv_issue_id
    limit 1
) firsts on true
left join lateral (
    select i.issue_number
    from edition_issue ei2
    join canonical_issue ci2 on ci2.id = ei2.canonical_issue_id
    join canonical_series cs2 on cs2.id = ci2.canonical_series_id
    join cv.issue i on i.cv_issue_id = ci2.cv_issue_id
    where ei2.canonical_edition_id = e.id
      and cs2.cv_volume_id = %s
    order by
        case when i.issue_number ~ '^[0-9]' then 0 else 1 end desc,
        nullif(substring(i.issue_number from '^[0-9]+'), '')::numeric desc,
        lower(i.issue_number) desc,
        i.cv_issue_id desc
    limit 1
) lasts on true
left join edition_cover uc on uc.canonical_edition_id = e.id
where cs.cv_volume_id = %s
group by e.id, e.name, e.number, e.year, e.is_collection, v.kind, v.format,
         firsts.issue_number, lasts.issue_number, uc.cover_url, firsts.cover_url
order by owned desc, issue_count desc, lower(e.name), e.id
limit %s
"""

# A person, not a persona: `character_person` carries the name a person prints as,
# and a row that is nobody's person keeps its own name (C1's shape).
#
# This is C1's fold, written against the base tables instead of `v_character_issue`.
# The view is the right vocabulary but 1.4 million rows, and a filtered query costs
# 4.2 s there against 23 ms here — the page's whole budget. The two agree exactly
# (same 468 characters, same counts, for volume 796): the view maps each credit row
# through `character_member` to the person that owns it, which is what the lateral
# `coalesce` below does.
#
# `vi.issue_id` is a **GCD issue id**, not a canonical one; joining it to
# `canonical_issue.id` silently matches unrelated issues, which is how the first
# draft produced "Albert R. Broccoli appears in 41 of them".
CHARACTERS_SQL = """
with vol as (
    select ci.gcd_issue_id,
           (r.canonical_issue_id is not null) as read
    from canonical_issue ci
    join canonical_series cs on cs.id = ci.canonical_series_id
    left join user_issue_read r on r.canonical_issue_id = ci.id
    where cs.cv_volume_id = %s and ci.gcd_issue_id is not null
),
pair as (
    select coalesce(m.canonical_id, cc.id) as cid,
           ch.gcd_issue_id,
           vol.read
    from character_issue ch
    join vol on vol.gcd_issue_id = ch.gcd_issue_id
    join canonical_character cc on cc.id = ch.canonical_character_id
    left join character_member m on m.gcd_character_id = cc.gcd_character_id
)
select pair.cid,
       coalesce(cp.display_name, cc.name) as name,
       case when cp.display_name is null then cc.disambiguation else null end as disamb,
       count(distinct pair.gcd_issue_id) as issue_count,
       count(distinct pair.gcd_issue_id) filter (where pair.read) as read_count,
       count(*) over () as total
from pair
join canonical_character cc on cc.id = pair.cid
left join character_person cp on cp.canonical_id = pair.cid
group by pair.cid, cp.display_name, cc.name, cc.disambiguation
having coalesce(cp.display_name, cc.name) <> ''
order by issue_count desc, lower(coalesce(cp.display_name, cc.name)), pair.cid
"""

# ComicVine's volume row holds no start year, and the catalogue's enrichment does
# only for volumes it reached. The earliest cover date is the year the run began,
# which is what the header's "716 issues · 1940" means.
YEAR_SQL = """
select coalesce(
    (select start_year from cv.catalog_volume where cv_volume_id = %s),
    (select min(substring(i.cover_date from '^[0-9]{4}')::int)
     from cv.issue i
     where i.cv_volume_id = %s and i.cover_date ~ '^[0-9]{4}')
)
"""

# One row per (person, role, issue): enough to count the issues a person worked on
# and to know which of DESIGN.md's four groups they belong to, and nothing more.
# D114: the credit's person id, and the creator page when the index has one — the
# same identity join the issue page makes (`canonical_creator.cv_creator_id` is the
# ComicVine person id, and its `name` column is blank in every row we hold, so a name
# match would answer null for everyone).
CREDITS_SQL = """
select ip.cv_person_id,
       p.name,
       ip.role,
       i.cv_issue_id,
       cc.id as canonical_creator_id
from cv.issue_person ip
join cv.person p on p.cv_person_id = ip.cv_person_id
join cv.issue i on i.cv_issue_id = ip.cv_issue_id
left join canonical_creator cc on cc.cv_creator_id = ip.cv_person_id
where i.cv_volume_id = %s
"""

# A dozen cards in the "Collected in" scroller, and the total stated under it: the
# same twelve the page uses for an unprompted chip list (DESIGN.md pattern 8), and
# 2,818 edition cards is not a row, it is a dump.
EDITIONS_SHOWN = 12

# DESIGN.md pattern 7's four headings, in its order. Editor, assistant, production
# and designer are credits, not reasons to read a volume, so they are not grouped.
GROUP_ORDER = ("Writer", "Artist", "Cover", "Other")
WRITER_ROLES = {"writer", "plotter", "scripter"}
ARTIST_ROLES = {"artist", "penciler", "penciller", "inker", "colorist", "colourist"}
COVER_ROLES = {"cover"}
OTHER_ROLES = {"letterer", "designer"}
EDITORIAL_ROLES = {"editor", "editing", "assistant", "production", "other"}


def role_group(role: str) -> str | None:
    """The pattern 7 group one ComicVine role word belongs to, or None to drop it."""
    word = role.strip().lower()
    if word in WRITER_ROLES:
        return "Writer"
    if word in ARTIST_ROLES:
        return "Artist"
    if word in COVER_ROLES:
        return "Cover"
    if word in OTHER_ROLES:
        return "Other"
    if word in EDITORIAL_ROLES:
        return None
    # An unknown word is still a credit: it lands in Other rather than vanishing.
    return "Other"


class PageIssue(BaseModel):
    #: D118: the ComicVine issue, or null for a run row that only the dump knows. The
    #: page keys a row on `canonical_issue_id` first, so a null here is not a hole.
    cv_issue_id: int | None
    canonical_issue_id: int | None
    number: str
    title: str | None
    cover_url: str | None
    store_date: str | None
    read: bool
    #: D88: this issue's own page is stored, so the deep fetch's picker leaves it
    #: unticked — it is not part of the queue.
    page_stored: bool = False
    #: D118: `cv.issue` holds this issue, so the deep fetch can ask for its page. A run
    #: row without it is listed and not fetchable: the issue list was never pulled.
    fetchable: bool = False


class PageEdition(BaseModel):
    edition_id: int
    name: str
    number: str | None
    year: int | None
    is_collection: bool
    owned: bool
    issue_count: int
    #: D36: the kind word the card's badge prints (`kind_label`'s answer).
    kind_label: str
    #: D36: the run this book reprints, in this volume's numbering. Either end is
    #: `None` when no issue on the page carries a ComicVine number.
    first_number: str | None
    last_number: str | None
    #: D37: the owner's jacket, else the first issue's cover, else `null`.
    cover_url: str | None = None


class PageCharacter(BaseModel):
    character_id: int
    name: str
    disambiguation: str | None
    issue_count: int
    read_count: int


class PageCreator(BaseModel):
    """One person in one group, with the roles they held there.

    A person who wrote two issues and drew one is two rows, because pattern 7's
    headings are the groups and a person's roles follow their name inside a group.
    """

    name: str
    group: str
    roles: str
    issue_count: int
    #: D114: the person's creator page, or null when the index does not hold them —
    #: the page prints a link only for the people it can name.
    canonical_creator_id: int | None = None


class VolumeCvState(BaseModel):
    """D44: what has been fetched for this volume, so the menu can say so.

    `issues_on_file` counts the volume's issues whose detail page is stored — the queue
    "Deep fetch" plans from, inverted — and `count_of_issues` is the catalogue's own
    total. `has_deck` and `has_description` are the two sources of the page's prose line,
    and the menu treats "the record is fetched and carries copy" as the finished state.
    """

    enriched: bool
    has_deck: bool
    has_description: bool
    issues_on_file: int
    count_of_issues: int
    #: D118: the menu's own sentence — "volume record fetched; issue pages 4 of 228 on
    #: file". Composed by the same function the refresh route refuses with, so the item
    #: and the toast cannot say different things about two populations.
    refresh_hint: str = ""


class VolumeHeader(BaseModel):
    cv_volume_id: int
    name: str
    start_year: int | None
    cover_url: str | None
    issue_total: int
    shelf_total: int
    read_total: int
    first_read: date | None
    last_read: date | None
    on_shelf: bool
    series_id: int | None
    #: The two stored marks, plus D4b's Library-only flag.
    reading: bool
    favourite: bool
    hidden: bool
    #: D218: the volume-level ignore, which is what takes its issues off Pending and
    #: the catalogue. Keyed on the ComicVine volume, not on a series, because the
    #: volumes this exists for are the ones whose issues have no series at all.
    cv_volume_hidden: bool = False
    tags: list[str]
    tag_suggestions: list[str]
    #: GCD's editorial flag through the series link, or null when unknown (D11),
    #: unless the owner has said otherwise (D113) — in which case this is his answer.
    ongoing: bool | None
    #: D121: the volume's pairing state, taken from the `VolumeDetail` the page already
    #: loads for its issue list — the same `volume_crosswalk` test, no extra query.
    paired: bool = False
    #: D113: the owner's own on/off, kept beside the effective flag so the page can
    #: offer "clear" and print an override as his rather than the catalogue's.
    ongoing_override: bool | None = None
    #: D14: the volume's own short copy from the catalogue, or null when it has none.
    deck: str | None = None
    #: D44: the line the page prints — the owner's override, else the first paragraph
    #: of the catalogue's description, else the deck. Resolved here so the page never
    #: reads HTML and every client prints the same sentence.
    prose: str | None = None
    #: D15: the effective next-release date and its source. Computed for every
    #: volume; the page prints it only when the run is still going.
    next_release: NextRelease
    #: D103: the page's `--tint` — this volume's own stored colour, computed once from
    #: the cover bytes (D92 cache first, one plain `urllib` GET otherwise, never the
    #: ComicVine client) and then read from `cv.catalog_volume.tint`. Null means no
    #: cover, and the page falls back to `var(--color-accent)`.
    tint: str | None = None


class PagePairingCandidate(BaseModel):
    """One GCD series the runtime matcher offered for this volume."""

    gcd_series_id: int
    name: str
    name_score: float


class PagePairing(BaseModel):
    """D82: what the runtime matcher made of this volume after its last fetch.

    `paired` is the crosswalk's answer and `decision` is the matcher's own word;
    `candidates` is the evidence behind an unpaired verdict, so the page can print
    "unpaired, N candidates" rather than leaving the reader to guess why the series
    block is empty.
    """

    decision: str
    paired: bool
    candidates: list[PagePairingCandidate]


class VolumePage(BaseModel):
    header: VolumeHeader
    #: D44: the fetch state the overflow menu prints.
    cv_state: VolumeCvState
    #: D82: the pairing verdict, or null when no fetch has decided one yet.
    pairing: PagePairing | None = None
    issues: list[PageIssue]
    editions: list[PageEdition]
    edition_total: int
    characters: list[PageCharacter]
    character_total: int
    creators: list[PageCreator]
    creator_total: int


class ReadAllResult(BaseModel):
    marked: int
    read_total: int
    issue_total: int


class UnmarkAllResult(BaseModel):
    """D196: the same three numbers, with the deletions in `marked`'s place."""

    unmarked: int
    read_total: int
    issue_total: int


def credits_for(rows: list[tuple]) -> tuple[list[PageCreator], int]:
    """Fold (person, role, issue) rows into one line per person per group.

    Every line comes back, not the first twelve: the page caps the list at pattern
    8's twelve chips and "Show all N" expands it in place, which needs the rest of
    the names to already be here. The second return value counts **people**, which
    is what that affordance names.
    """
    people: dict[int, dict[str, dict[str, object]]] = {}
    for person_id, name, role, issue_id, canonical_creator_id in rows:
        # A credit can carry no role word at all (the catalogue stores one for seven
        # volumes on this shelf). It has no group to belong to, and before D19 it
        # took the whole page down with it.
        if not role:
            continue
        words = [word for word in (part.strip().lower() for part in role.split(",")) if word]
        groups = {group for group in (role_group(word) for word in words) if group}
        if not groups:
            continue
        entry = people.setdefault(
            person_id,
            {"name": name, "groups": {}, "canonical_creator_id": canonical_creator_id},
        )
        for group in groups:
            slot = entry["groups"].setdefault(  # type: ignore[union-attr]
                group, {"roles": set(), "issues": set()}
            )
            slot["roles"].update(  # type: ignore[union-attr]
                word for word in words if role_group(word) == group
            )
            slot["issues"].add(issue_id)  # type: ignore[union-attr]

    lines: list[PageCreator] = []
    for entry in people.values():
        for group in GROUP_ORDER:
            slot = entry["groups"].get(group)  # type: ignore[union-attr]
            if slot is None:
                continue
            lines.append(
                PageCreator(
                    name=str(entry["name"]),
                    group=group,
                    roles=", ".join(sorted(slot["roles"])),  # type: ignore[arg-type]
                    issue_count=len(slot["issues"]),  # type: ignore[arg-type]
                    canonical_creator_id=entry["canonical_creator_id"],  # type: ignore[arg-type]
                )
            )
    lines.sort(key=lambda line: (GROUP_ORDER.index(line.group), -line.issue_count, line.name.lower()))
    return lines, len(people)


def load_volume_page(
    conn: psycopg.Connection, cv_volume_id: int
) -> VolumePage | None:
    """The whole page for one volume, or None when the volume is unknown."""
    volume = load_volume(conn, cv_volume_id)
    if volume is None:
        return None

    series_id: int | None = None
    reading = False
    favourite = False
    hidden = False
    ongoing: bool | None = None
    ongoing_override: bool | None = None
    tags: list[str] = []
    shelf_total = 0
    start_year = volume.start_year
    edition_total = 0
    character_total = 0
    deck: str | None = None
    with conn.cursor() as cur:
        cur.execute(SERIES_SQL, (cv_volume_id,))
        row = cur.fetchone()
        if row is not None:
            (
                series_id,
                _name,
                reading,
                favourite,
                hidden,
                tag_rows,
                computed_ongoing,
                ongoing_override,
            ) = row
            tags = list(tag_rows or [])
            # D113: the owner's word first, the catalogue's second.
            ongoing = ongoing_override if ongoing_override is not None else computed_ongoing

        cur.execute(DECK_SQL, (cv_volume_id,))
        deck_row = cur.fetchone()
        deck = deck_row[0] if deck_row is not None else None

        # D44: the two sources under the override, and the override itself.
        cur.execute(DESCRIPTION_SQL, (cv_volume_id,))
        description_row = cur.fetchone()
        description = description_row[0] if description_row is not None else None
        override: str | None = None
        if series_id is not None:
            cur.execute(OVERRIDE_SQL, (series_id,))
            override_row = cur.fetchone()
            override = override_row[0] if override_row is not None else None

        cur.execute(CV_STATE_SQL, (cv_volume_id,))
        state_row = cur.fetchone()
        enriched = bool(state_row[0]) if state_row else False
        # D118: the pages on file are counted over the run, the same set the list
        # prints, so the menu's "N of M on file" can never be a different population
        # from the rows beside it.
        _, on_file, run_declared = issue_list_state(conn, cv_volume_id)
        declared = int(state_row[4] or run_declared) if state_row else run_declared
        cv_state = VolumeCvState(
            enriched=enriched,
            has_deck=bool(state_row[1]) if state_row else False,
            has_description=bool(state_row[2]) if state_row else False,
            issues_on_file=on_file,
            # The catalogue's own total, or the stub's when it was never enriched.
            count_of_issues=declared,
            refresh_hint=refresh_hint(enriched, on_file, declared),
        )

        cur.execute(READS_SQL, (cv_volume_id,))
        read_total, first_read, last_read = cur.fetchone()

        cur.execute(SHELF_SQL, (cv_volume_id, cv_volume_id, cv_volume_id))
        shelf_total = cur.fetchone()[0]

        if start_year is None:
            cur.execute(YEAR_SQL, (cv_volume_id, cv_volume_id))
            start_year = cur.fetchone()[0]

        cur.execute(TAG_SUGGESTIONS_SQL)
        suggestions = [item[0] for item in cur.fetchall()]

        cur.execute(EDITIONS_SQL, (cv_volume_id, cv_volume_id, cv_volume_id, EDITIONS_SHOWN))
        edition_rows = cur.fetchall()
        editions = [
            PageEdition(
                edition_id=item[0],
                name=item[1],
                number=item[2],
                year=item[3],
                is_collection=item[4],
                owned=item[5],
                issue_count=item[6],
                kind_label=kind_label(item[8], item[9], item[4]),
                first_number=item[10],
                last_number=item[11],
                cover_url=item[12],
            )
            for item in edition_rows
        ]
        edition_total = edition_rows[0][7] if edition_rows else 0

        cur.execute(CHARACTERS_SQL, (cv_volume_id,))
        character_rows = cur.fetchall()
        characters = [
            PageCharacter(
                character_id=item[0],
                name=item[1],
                disambiguation=item[2],
                issue_count=item[3],
                read_count=item[4],
            )
            for item in character_rows
        ]
        character_total = character_rows[0][5] if character_rows else 0

        cur.execute(CREDITS_SQL, (cv_volume_id,))
        creators, creator_total = credits_for(cur.fetchall())

    header = VolumeHeader(
        cv_volume_id=volume.cv_volume_id,
        name=volume.name,
        start_year=start_year,
        cover_url=volume.cover_url,
        issue_total=len(volume.issues),
        shelf_total=shelf_total,
        read_total=read_total,
        first_read=first_read,
        last_read=last_read,
        on_shelf=shelf_total > 0,
        paired=volume.paired,
        series_id=series_id,
        reading=reading,
        favourite=favourite,
        hidden=hidden,
        cv_volume_hidden=is_hidden(conn, cv_volume_id),
        tags=tags,
        tag_suggestions=suggestions,
        ongoing=ongoing,
        ongoing_override=ongoing_override,
        deck=deck,
        prose=effective_prose(override, description, deck),
        # D15: the owner's override if there is one, else the estimate from the
        # book's own last date. Computed here rather than in the page so every
        # client reads the same date, and recomputed on every read so it cannot
        # go stale between two page loads.
        next_release=resolve_next_release(conn, series_id, cv_volume_id, date.today()),
        # D103: the volume page is lit by its own cover's colour. The first read that
        # needs it decodes the cover; every read after that is a column read.
        tint=tints.ensure(conn, volume.cv_volume_id, volume.cover_url),
    )
    # D82: the pairing verdict, read from the row the fetch wrote. Null is "no fetch
    # has decided one", which is not the same statement as "unpaired".
    pairing_row = pairing.read(conn, cv_volume_id)
    page_pairing = (
        None
        if pairing_row is None
        else PagePairing(
            decision=pairing_row.decision,
            paired=pairing_row.paired,
            candidates=[
                PagePairingCandidate(
                    gcd_series_id=int(candidate["gcd_series_id"]),
                    name=str(candidate["name"]),
                    name_score=float(candidate["name_score"]),
                )
                for candidate in pairing_row.candidates
            ],
        )
    )

    return VolumePage(
        header=header,
        cv_state=cv_state,
        pairing=page_pairing,
        # The order `ISSUES_SQL` already chose: numeric-aware, with 23.1 next to
        # 23.10 in the order they were written.
        issues=[
            PageIssue(
                cv_issue_id=issue.cv_issue_id,
                canonical_issue_id=issue.canonical_issue_id,
                number=issue.issue_number,
                title=issue.issue_name,
                cover_url=issue.cover_url,
                store_date=issue.store_date,
                read=issue.read,
                page_stored=issue.page_stored,
                fetchable=issue.fetchable,
            )
            for issue in volume.issues
        ],
        editions=editions,
        edition_total=edition_total,
        characters=characters,
        character_total=character_total,
        creators=creators,
        creator_total=creator_total,
    )


def read_all(
    conn: psycopg.Connection,
    cv_volume_id: int,
    read_at: date | None = None,
) -> ReadAllResult:
    """Mark every shelf issue of this volume read, on one date.

    The date is the reader's: "Mark all read" on a volume is a claim that these
    issues were read, and a read event without a date is a worse fact than one
    with the wrong day. Existing marks are left alone — a second click must not
    move 37 read dates to today.

    D97: the marks are one statement, and the counts are one recount of the
    characters those marks touched, in the same transaction. This pass was the write
    that made `character_stats` disagree with `v_character_issue`: it inserted a
    volume's worth of reads and no path recounted them, so every character in the
    volume fell one read behind — the drift D92 saw, and the reason
    `POST /volumes/{id}/read-all` now costs the recount as well as the insert.
    """
    with conn.cursor() as cur:
        cur.execute(SHELF_SQL, (cv_volume_id, cv_volume_id, cv_volume_id))
        shelf_total = cur.fetchone()[0]
        cur.execute(
            "insert into user_issue_read (canonical_issue_id, read_at) "
            "select ci.id, coalesce(%s::date, current_date) "
            "from canonical_issue ci "
            "join canonical_series cs on cs.id = ci.canonical_series_id "
            "where cs.cv_volume_id = %s "
            "on conflict (canonical_issue_id) do nothing "
            "returning canonical_issue_id",
            (read_at, cv_volume_id),
        )
        marked_ids = [int(row[0]) for row in cur.fetchall()]
        marked = len(marked_ids)
        # Only the marks this pass added: an issue that was already read contributed
        # nothing new, and recounting it would be work for a number that cannot move.
        refresh_reads(conn, marked_ids)
        cur.execute(READS_SQL, (cv_volume_id,))
        read_total = cur.fetchone()[0]
    conn.commit()
    return ReadAllResult(
        marked=marked, read_total=read_total, issue_total=shelf_total
    )


def read_selected(
    conn: psycopg.Connection,
    cv_volume_id: int,
    issue_ids: list[int],
    read_at: date | None = None,
) -> ReadAllResult:
    """D208: mark a selected subset of this volume's shelf issues read, on one date.

    The table's checkboxes, not the whole volume: the same claim as `read_all` with a
    smaller selection. Only ids that are shelf issues of THIS volume are inserted — an
    id from another volume is ignored, not errored, because the bar sends what it sees
    and the volume scoping is the server's to keep. Existing marks keep their own date
    (`on conflict do nothing`), and the recount of the characters those marks touched
    runs in the same transaction, exactly as `read_all` does (D97).
    """
    with conn.cursor() as cur:

        cur.execute(SHELF_SQL, (cv_volume_id, cv_volume_id, cv_volume_id))
        shelf_total = cur.fetchone()[0]
        cur.execute(
            "insert into user_issue_read (canonical_issue_id, read_at) "
            "select ci.id, coalesce(%s::date, current_date) "
            "from canonical_issue ci "
            "join canonical_series cs on cs.id = ci.canonical_series_id "
            "where cs.cv_volume_id = %s and ci.id = any(%s::bigint[]) "
            "on conflict (canonical_issue_id) do nothing "
            "returning canonical_issue_id",
            (read_at, cv_volume_id, issue_ids),
        )
        marked_ids = [int(row[0]) for row in cur.fetchall()]
        marked = len(marked_ids)
        refresh_reads(conn, marked_ids)

        cur.execute(READS_SQL, (cv_volume_id,))
        read_total = cur.fetchone()[0]
    conn.commit()
    return ReadAllResult(
        marked=marked, read_total=read_total, issue_total=shelf_total
    )


def unmark_all(
    conn: psycopg.Connection,
    cv_volume_id: int,
) -> UnmarkAllResult:
    """D196: take back "Mark all read" for one volume.

    The owner read a volume in one sitting, twice over: "Mark all read" sat in the
    action row of a volume whose every issue was already read, and the click that
    looked like it would tidy the row marked 716 issues instead. The recovery has to
    be the same size as the mistake, so this deletes the volume's marks in one
    statement — and only the volume's: the selection is `read_all`'s own, so nothing
    another book gained moves.

    `read_at` is not a parameter. A read is a date and a volume; taking the volume back
    takes its dates with it, and there is no date to hand a deletion to.

    D97's rule holds as it does for the insert: the counts of the characters those
    marks touched are recounted in the same transaction, so the page, the shelf and
    `character_stats` cannot disagree about what is read.
    """
    with conn.cursor() as cur:
        cur.execute(SHELF_SQL, (cv_volume_id, cv_volume_id, cv_volume_id))
        shelf_total = cur.fetchone()[0]
        cur.execute(UNMARK_SQL, (cv_volume_id,))
        unmarked_ids = [int(row[0]) for row in cur.fetchall()]
        unmarked = len(unmarked_ids)
        refresh_reads(conn, unmarked_ids)
        cur.execute(READS_SQL, (cv_volume_id,))
        read_total = cur.fetchone()[0]
    conn.commit()
    return UnmarkAllResult(
        unmarked=unmarked, read_total=read_total, issue_total=shelf_total
    )
