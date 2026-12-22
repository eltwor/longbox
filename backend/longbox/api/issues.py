"""One shelf issue in full: cover, dates, characters, creators, collections.

Every section is a local table read, so nothing here can call ComicVine."""

from __future__ import annotations

import html
import re
from datetime import date

import psycopg
from pydantic import BaseModel

from longbox.api.covers import FIRST_ISSUE_ORDER
from longbox.api.editions import EDITION_SIZES
from longbox.api.volume_page import GROUP_ORDER, role_group
from longbox.matching import volumes
from longbox.story_characters import (
    STORY_CONTENT_TYPES,
    Entry,
    normalise,
    split_roster,
)

#: How much of a long description the short line keeps before it is cut at a word.
SUMMARY_LIMIT = 300

_HTML_TAG = re.compile(r"<[^>]+>")
_WHITESPACE = re.compile(r"\s+")


def issue_summary(
    deck: str | None, description: str | None, limit: int = SUMMARY_LIMIT
) -> str | None:
    """The one short line an issue page prints under its title (D14).

    ComicVine's `deck` is the sentence it wrote for this exact job, so it wins.
    Its `description` is a HTML blob meant for a different page: the tags are
    dropped, the entities unescaped and the whitespace collapsed, and what is left
    is cut at a word rather than mid-syllable. No copy at all is `None`, never "".
    """
    text = (deck or "").strip()
    if not text and description:
        text = html.unescape(_HTML_TAG.sub(" ", description))
    text = _WHITESPACE.sub(" ", text).strip()
    if not text:
        return None
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return f"{cut.rstrip(' ,;:.-')}…"


ISSUE_SQL = """
select ci.id,
       ci.canonical_series_id,
       coalesce(
           nullif(cs.name, ''),
           nullif(cv.name, ''),
           'CV volume ' || coalesce(cs.cv_volume_id, cvi.cv_volume_id),
           'Unknown series'
       ) as series_name,
       coalesce(gi.number, cvi.issue_number, '') as issue_number,
       coalesce(nullif(cvi.issue_name, ''), nullif(gi.title, ''), '') as title,
       coalesce(gi.key_date, cvi.cover_date) as cover_date,
       coalesce(gi.on_sale_date, cvi.store_date) as store_date,
       cvi.cover_url,
       r.read_at,
       -- D71: the volume page this issue opens. A CV-only issue — one ComicVine
       -- knows and the catalogue has no series row for, because the crosswalk is
       -- built from shelf reads — still names the volume it was published in, and
       -- `#/volumes/<id>` is addressed by that ComicVine id either way.
       coalesce(cs.cv_volume_id, cvi.cv_volume_id) as cv_volume_id,
       ci.gcd_issue_id,
       ci.cv_issue_id,
       -- D13: this route serves a canonical issue, and a canonical issue is a
       -- shelf issue. The test used to be "a live crosswalk row exists", which is
       -- false for the five ComicVine-only issues — their own page said they were
       -- not on the shelf while their read mark sat in the database.
       true as on_shelf,
       -- D14: the copy the deep fetch stored, for `summary` below.
       cvi.deck,
       cvi.description,
       -- D87: whether this issue's ComicVine page has been stored, which is what the
       -- fetch button asks before it offers "Fetch" rather than "Refetch anyway".
       exists (
           select 1 from cv.credit_fetch f
           where f.kind = 'issue' and f.target_id = ci.cv_issue_id
       ) as page_stored,
       -- D103: the page's colour is its volume's, read from the column D98 fills.
       -- Never computed here: a tint is a fact about an image this page is not
       -- printing, and an issue page must not decode a volume's cover to lit itself.
       cat.tint as tint,
       -- D135: the owner owns a book that reprints this issue. The header says
       -- so beside "On shelf", because that is the question a shelf issue answers and
       -- this is the next one: you already have it, in a book — a printed collection
       -- or a custom one the owner made (owner decision 2026-11-28: both count).
       exists (
           select 1
           from edition_issue ai
           join user_edition_owned ao
             on ao.canonical_edition_id = ai.canonical_edition_id
           where ai.canonical_issue_id = ci.id
       )
       or exists (
           select 1
           from user_edition_issue ui
           join user_edition u on u.id = ui.user_edition_id
           where u.owned and ui.canonical_issue_id = ci.id
       ) as owned
from canonical_issue ci
left join canonical_series cs on cs.id = ci.canonical_series_id
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
-- D71: the series' volume, or — when there is no series — the issue's own. The
-- issue's row comes first because a join's `on` clause only sees the tables to its
-- left, and this one reads both.
left join cv.volume cv
    on cv.cv_volume_id = coalesce(cs.cv_volume_id, cvi.cv_volume_id)
left join user_issue_read r on r.canonical_issue_id = ci.id
left join cv.catalog_volume cat
    on cat.cv_volume_id = coalesce(cs.cv_volume_id, cvi.cv_volume_id)
where ci.id = %s
"""

# D94: a per-issue read is folded from `character_issue` rather than from
# `v_character_issue`. The view is a `union all` of two grouped branches, so the
# planner cannot push `issue_id` into either of them: it groups the whole table
# first — 921,538 groups, spilling to disk — to answer a question about one issue,
# which measured at 150 s and made the page unopenable. Folded here, the same
# definition costs a quarter of a second. The fold is the view's own: a persona's
# credit belongs to its person, and a ComicVine-only row is already its own person.
CAST_FOLD_SQL = """
select coalesce(m.canonical_id, cc.id) as person_id,
       bool_or(ci.source = 'comicvine') as any_comicvine
from character_issue ci
join canonical_character cc on cc.id = ci.canonical_character_id
left join character_member m on m.gcd_character_id = cc.gcd_character_id
where ci.gcd_issue_id = %s
group by 1
"""

# One row per canonical character. The fold has already merged the GCD personas in
# and deduplicated the two sources per issue, so the issue page cannot show one
# person twice. D68 keeps this for the issues whose cast the index is the only
# source for: an issue with no story text, and the ComicVine-only issue.
CHARACTERS_SQL = """
select cc.id,
       coalesce(cp.display_name, cc.name) as name,
       case when cp.display_name is null then cc.disambiguation else null end
           as disambiguation,
       case when f.any_comicvine then 'comicvine' else 'gcd' end as source,
       null::text as role,
       false as unnamed
from (
""" + CAST_FOLD_SQL + """
) f
join canonical_character cc on cc.id = f.person_id
left join character_person cp on cp.canonical_id = cc.id
order by lower(coalesce(cp.display_name, cc.name)), cc.id
"""

# D68: the issue's own cast, as its stories' `characters` text names it — including
# the names the index cannot resolve, which is why this does not read the view. The
# name printed is GCD's wording ("Ayatollah Khomeini of Iran"), and the id is only
# for the link.
#
# D94: only a story-content type counts as the cast. The type is read from the story
# row rather than from this table's copy of it, so the page is right even for rows
# written before the allow-list existed — Absolute Batman #3 carries an Aquaman row
# from a promo and a Superman row from an in-house column, and both have to go.
STORY_CHARACTERS_SQL = """
select coalesce(pm.canonical_id, s.canonical_character_id) as character_id,
       s.name,
       'gcd' as source,
       s.role,
       s.qualifiers,
       s.story_id,
       nullif(st.title, '') as story_title
from issue_story_character s
join gcd.gcd_story st on st.id = s.story_id
join gcd.gcd_story_type t on t.id = st.type_id
left join canonical_character cc on cc.id = s.canonical_character_id
left join character_member pm on pm.gcd_character_id = cc.gcd_character_id
where s.gcd_issue_id = %s
  and t.name = any(%s)
order by s.story_id, s.position
"""

# D207: one batched lookup that resolves every roster member of an issue at once —
# `normalise()` over `gcd.gcd_character.name` to `character_member.canonical_id`.
ROSTER_GCD_SQL = """
select g.name, m.canonical_id, coalesce(m.confidence, 0)
from gcd.gcd_character g
left join character_member m on m.gcd_character_id = g.id
where g.name = any(%s) or lower(g.name) = any(%s)
"""

#: D207: the fallback for a member no GCD row carries — the canonical row's own name.
ROSTER_CANONICAL_SQL = """
select name, id
from canonical_character
where name = any(%s) or lower(name) = any(%s)
"""

#: D226: where a printed word actually landed. `issue_story_character` holds the story
#: text resolver's answer for every name the shelf prints, so the page a word prints on
#: most is the answer the text already gave it — the answer the `text:` pins in
#: `db/character_overrides.yaml` produced at the last rebuild. A roster member with no
#: bracket of its own has no other evidence: the word is all it prints.
ROSTER_WORD_SQL = """
select name, canonical_character_id, count(*)
from issue_story_character
where (name = any(%s) or lower(name) = any(%s))
  and canonical_character_id is not null
group by 1, 2
"""

#: D226: how many story rows a word needs before its most common page is an answer
#: rather than one issue's coincidence.
ROSTER_WORD_MIN = 2

#: D226c: how many catalog issues each of the page's own people has. `character_stats`
#: is the table every count on the site already reads, so the fold asks the same
#: question a character page answers — and one batched read covers the whole page.
PAGE_CATALOG_SQL = """
select canonical_id, catalog_issues
from character_stats
where canonical_id = any(%s)
"""

#: D225c: each linked character's own names — the words `canonical_character_name`
#: files under it, which is what makes "this character is already called that" a fact
#: rather than a spelling distance. One batched read over the page's own ids.
PAGE_NAME_SET_SQL = """
select canonical_character_id, name
from canonical_character_name
where canonical_character_id = any(%s)
"""


# D187: how many of the issue's stories are its own content (D94's allow-list). One
# content story needs no label — the cast is obviously that story — and the page and the
# API have to agree about that, so the count is asked once, here, and the answer rides on
# every row of the issue's cast. A cover, a promo and a letters page are furniture and do
# not count; that is the same list `STORY_CONTENT_TYPES` that the cast query already uses.
CONTENT_STORY_COUNT_SQL = """
select count(*)
from gcd.gcd_story st
join gcd.gcd_story_type t on t.id = st.type_id
where st.issue_id = %s
  and t.name = any(%s)
"""

# D68b: the ComicVine half, appended after the text. The owner's decision on D68's
# question was to union the sources back together — a GCD `characters` field is often
# two names long, and Batman #428's own text names nobody the issue is about — so the
# page shows both lists, GCD's first and ComicVine's labelled. The fold is the right
# reader here: `character_issue` holds one row per (person, issue), so a person GCD
# already credits is not in this list at all and the page cannot print him twice.
# The ids are *GCD* issue ids, not canonical ones.
COMICVINE_CHARACTERS_SQL = (
    """
select cc.id,
       coalesce(cp.display_name, cc.name) as name,
       case when cp.display_name is null then cc.disambiguation else null end
           as disambiguation
from (
"""
    + CAST_FOLD_SQL
    + """
) f
join canonical_character cc on cc.id = f.person_id
left join character_person cp on cp.canonical_id = cc.id
where f.any_comicvine
order by lower(coalesce(cp.display_name, cc.name)), cc.id
"""
)

# The neighbours in the volume's own reading order: the issue before and after this
# one, by the same sort key the library uses for a series, so "next" on the page and
# the order on the volume page cannot disagree.
NEIGHBOURS_SQL = """
with ordered as (
    select ci.id,
           coalesce(gi.number, '') as number,
           lag(ci.id) over w as prev_id,
           lag(coalesce(gi.number, '')) over w as prev_number,
           lead(ci.id) over w as next_id,
           lead(coalesce(gi.number, '')) over w as next_number
    from canonical_issue ci
    left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
    where ci.canonical_series_id = %s
    window w as (order by coalesce(gi.sort_code, 0), gi.id, ci.id)
)
select prev_id, prev_number, next_id, next_number
from ordered
where id = %s
"""

# ComicVine's per-issue credits. `canonical_creator.cv_creator_id` is the person
# id, so this is an identity join, not a name guess.
CREATORS_SQL = """
select ip.cv_person_id,
       p.name,
       -- D202: cv.issue_person.role is NULL on a handful of rows (ComicVine lists
       -- the person without a role); coalesced to '' so the page renders the credit
       -- instead of 500ing in pydantic, and credit_lines files it under "editing".
       coalesce(ip.role, ''),
       cc.id as canonical_creator_id
from cv.issue_person ip
join cv.person p on p.cv_person_id = ip.cv_person_id
left join canonical_creator cc on cc.cv_creator_id = ip.cv_person_id
where ip.cv_issue_id = %s
order by lower(p.name), p.name, ip.role, ip.cv_person_id
"""

# The collections that reprint this issue, with how much of each edition the
# shelf actually holds — the same shelf measure the Editions list uses.
EDITIONS_SQL = f"""
with sizes as ({EDITION_SIZES})
select e.id,
       e.name,
       e.number,
       e.year,
       e.page_count,
       e.is_collection,
       (o.canonical_edition_id is not null) as owned,
       coalesce(s.shelf_issue_count, 0) as shelf_issue_count,
       v.display_title,
       v.subtitle,
       -- D37: the owner's jacket, else the book's first issue, else nothing.
       coalesce(uc.cover_url, firsts.cover_url)
from edition_issue ei
join canonical_edition e on e.id = ei.canonical_edition_id
left join sizes s on s.edition_id = e.id
left join user_edition_owned o on o.canonical_edition_id = e.id
left join v_edition v on v.edition_id = e.id
left join edition_cover uc on uc.canonical_edition_id = e.id
left join lateral (
    select i.cover_url
    from edition_issue ei2
    join canonical_issue ci2 on ci2.id = ei2.canonical_issue_id
    join cv.issue i on i.cv_issue_id = ci2.cv_issue_id
    where ei2.canonical_edition_id = e.id and i.cover_url is not null
    order by {FIRST_ISSUE_ORDER}
    limit 1
) firsts on true
where ei.canonical_issue_id = %s
-- D135: the owner's own book first — if a collection that contains this issue is on
-- the shelf, it is the answer to "where is this reprinted" — then the old order, which
-- is C2's name order and stays the tie-break rather than being replaced.
order by (o.canonical_edition_id is not null) desc, lower(e.name), e.number, e.id
"""


class IssueCharacter(BaseModel):
    #: D68: null when the story text names somebody the index cannot resolve —
    #: the name prints, and there is nothing to link it to.
    canonical_character_id: int | None
    name: str
    disambiguation: str | None = None
    source: str
    #: D68: the role the issue's own story text gave: cameo, villain, featured,
    #: guest, supporting, antagonist. Null when nobody said.
    role: str | None = None
    #: D68: GCD marked the character as not named in the story ("cameo, unnamed").
    unnamed: bool = False
    #: D187: the story this credit came from. Jason Todd is in 52 #8 because of
    #: "History of the DCU: Part 7", a backup a TPB cuts — the label is what stops the
    #: credit reading as "he is in this issue". Null on a ComicVine credit (it has no GCD
    #: story) and on an issue whose stories carry a single content story: with one story
    #: the cast is obviously that story, so a label would be noise.
    story_id: int | None = None
    story_title: str | None = None


class IssueCreator(BaseModel):
    cv_person_id: int
    name: str
    #: D202: belt-and-braces beside the SQL's coalesce — a NULL role from any other
    #: read of this table is '' here, and credit_lines files the person under
    #: "editing" rather than dropping them.
    role: str = ""
    canonical_creator_id: int | None


class IssueEdition(BaseModel):
    canonical_edition_id: int
    name: str
    number: str | None
    year: int | None
    page_count: float | None
    is_collection: bool
    owned: bool
    shelf_issue_count: int
    # C2: the edition's own name and mono subtitle, as every other edition row
    # prints them (display name, then year or format).
    display_title: str | None = None
    subtitle: str | None = None
    #: D37: the owner's jacket, else the book's first issue, else `null`.
    cover_url: str | None = None


class IssueCreditLine(BaseModel):
    """One person in one of pattern 7's groups, with the roles they held there.

    A person who wrote and inked one issue is two lines, because the headings are
    the groups and the roles follow the name inside one. The same fold runs on the
    volume page, so both pages print a person the same way.
    """

    name: str
    group: str
    roles: str


class IssueNeighbour(BaseModel):
    """The issue before or after this one in its volume."""

    canonical_issue_id: int
    number: str


class IssueDetail(BaseModel):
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
    # Not in the milestone's field list, but the page has to know before it
    # prints "On shelf": a canonical issue is a shelf issue (D13), including the
    # ones GCD has no row for.
    on_shelf: bool
    #: D135: an owned book carries this issue, so the page can say "Owned" beside
    #: "On shelf" before the owner buys it again — printed collections and owned
    #: custom books both count (owner decision 2026-11-28). False when neither does.
    owned: bool = False
    #: D14: the issue's own short copy — ComicVine's deck, or its description with
    #: the HTML stripped. `None` when the deep fetch has not reached this issue.
    summary: str | None = None
    #: D87: the ComicVine issue this page could fetch, and whether that page is
    #: already stored. A page without the id has nothing to ask; one with the id and
    #: no page can fetch its cover, cast and copy in one call.
    cv_issue_id: int | None = None
    page_stored: bool = False
    # D6: the volume page's address, so the page can offer "Open the volume".
    cv_volume_id: int | None = None
    #: D121: this issue has a GCD identity (`gcd_issue_id`), so it is not "CV only".
    #: A cv-only canonical row — the shape a fetch writes before any pairing — reads
    #: `false` here, and the page says so beside the title.
    gcd_linked: bool = False
    # D6: the neighbours, so prev/next walk the volume rather than the shelf.
    prev: IssueNeighbour | None = None
    next: IssueNeighbour | None = None
    characters: list[IssueCharacter]
    creators: list[IssueCreator]
    editions: list[IssueEdition]
    # D6: the same credits folded for the page's two columns, plus the people whose
    # credits are all editorial — whoever is not above is behind "Editing (N)".
    credits: list[IssueCreditLine] = []
    editing: list[str] = []
    # The credit rows are per role; this is how many people wrote or drew the issue.
    creator_total: int = 0
    #: D103: the page's `--tint`, which is the volume's colour and never the issue's
    #: own — an issue has no separate cover colour to compute, and the volume it opens
    #: is what the page is about. Null (no volume row, or a volume never tinted) falls
    #: back to `var(--color-accent)` on the page.
    tint: str | None = None


def credit_lines(
    creators: list[IssueCreator],
) -> tuple[list[IssueCreditLine], list[str], int]:
    """Fold the credit rows into one line per person per group, and the editors.

    A credit arrives as one role string ("penciler, inker, cover") because that is
    how ComicVine lists a person; the page prints the words individually, so they
    are split here. Editorial words group nowhere, and a person whose every word is
    editorial would otherwise vanish: those names are returned separately, which is
    what the disclosure at the foot of the credits names and counts.
    """
    people: dict[int, tuple[str, dict[str, set[str]]]] = {}
    for creator in creators:
        words = [word for word in (part.strip().lower() for part in creator.role.split(",")) if word]
        groups: dict[str, set[str]] = {}
        for word in words:
            group = role_group(word)
            if group is not None:
                groups.setdefault(group, set()).add(word)
        if not groups:
            continue
        entry = people.setdefault(creator.cv_person_id, (creator.name, {}))
        for group, roles in groups.items():
            entry[1].setdefault(group, set()).update(roles)

    lines = [
        IssueCreditLine(name=name, group=group, roles=", ".join(sorted(groups[group])))
        for name, groups in people.values()
        for group in GROUP_ORDER
        if group in groups
    ]
    lines.sort(key=lambda line: (GROUP_ORDER.index(line.group), line.name.lower()))

    editing = sorted(
        {
            creator.name
            for creator in creators
            if not any(
                role_group(word) is not None
                for word in (part.strip().lower() for part in creator.role.split(","))
                if word
            )
        },
        key=str.lower,
    )
    return lines, editing, len({creator.cv_person_id for creator in creators})


def resolve_roster_canonicals(
    cur: psycopg.Cursor, names: set[str]
) -> dict[str, int]:
    """D207: `{normalised member name: canonical_character_id}` for a roster's members.

    One batched read for every member of the issue, keyed by `normalise()` over
    `gcd.gcd_character.name` to `character_member.canonical_id`. A name the dump files on
    several rows answers with the canonical id of the highest-confidence membership — most
    member rows when the confidence ties — and `canonical_character.name` is the fallback
    for a member no GCD row carries.

    D226: and where the shelf's own story text has already decided the word, that answer
    wins (see `roster_word_pages`). The tie-break above is not a judgement — `ROSTER_GCD_SQL`
    has no `ORDER BY`, so "Hawkgirl" (Shiera Sanders Hall's row *and* Kendra Saunders's)
    answered with whichever row the server returned first.
    """
    exact = sorted(names)
    lowered = sorted({name.lower() for name in exact})
    buckets: dict[str, list[tuple[int, float]]] = {}
    if exact:
        cur.execute(ROSTER_GCD_SQL, (exact, lowered))
        for name, canonical_id, confidence in cur.fetchall():
            if canonical_id is None:
                continue
            buckets.setdefault(normalise(name), []).append((canonical_id, confidence))
    resolved: dict[str, int] = {}
    pages: dict[str, set[int]] = {}
    for key, rows in buckets.items():
        scored: dict[int, tuple[float, int]] = {}
        for canonical_id, confidence in rows:
            best, count = scored.get(canonical_id, (0.0, 0))
            scored[canonical_id] = (max(best, confidence), count + 1)
        resolved[key] = max(scored, key=lambda cid: scored[cid])
        pages[key] = set(scored)
    if exact:
        fallback: dict[str, int] = {}
        cur.execute(ROSTER_CANONICAL_SQL, (exact, lowered))
        for name, canonical_id in cur.fetchall():
            key = normalise(name)
            if key not in fallback or canonical_id < fallback[key]:
                fallback[key] = canonical_id
        for key, canonical_id in fallback.items():
            resolved.setdefault(key, canonical_id)
    # D226: the shelf's own answer for the word, last so nothing above can revise it.
    resolved.update(roster_word_pages(cur, names, pages))
    return resolved


def roster_word_pages(
    cur: psycopg.Cursor, names: set[str], pages: dict[str, set[int]]
) -> dict[str, int]:
    """D226: `{normalised printed name: canonical_character_id}` — where the word landed.

    A roster member that arrives without a bracket of its own ("Hawkgirl" in JLA 2007
    #4's cast) has nothing to be resolved by but the word it prints, and that word is not
    one row: GCD files Shiera Sanders Hall and Kendra Saunders both as "Hawkgirl", and
    `ROSTER_GCD_SQL` hands the bucket back in no particular order. The story text has
    already decided the word — the owner's `text:` pins name the row it means,
    `story_characters.sync` resolved every story's `characters` field through them, and
    `issue_story_character` stores that answer per printed name — so `pages` (the
    canonicals the word is filed on, which is what the bucket already read) is narrowed
    to the page that word's own rows print on most.

    Two guards, because this is evidence and not a second tie-break. The page has to be
    one the word is filed on, so a text resolution that has walked off to a husk cannot
    reinvent the bucket. And the answer has to be a strict majority of at least two
    rows, so one issue's coincidence, or a word that splits evenly between two pages,
    keeps the bucket's answer.
    """
    if not names:
        return {}
    cur.execute(ROSTER_WORD_SQL, (sorted(names), sorted({name.lower() for name in names})))
    counts: dict[str, dict[int, int]] = {}
    for name, canonical_id, count in cur.fetchall():
        key = normalise(name)
        if canonical_id not in pages.get(key, set()):
            continue
        seen = counts.setdefault(key, {})
        seen[canonical_id] = seen.get(canonical_id, 0) + count
    landed: dict[str, int] = {}
    for key, scored in counts.items():
        ranked = sorted(scored.items(), key=lambda item: (-item[1], item[0]))
        page, count = ranked[0]
        if count < ROSTER_WORD_MIN:
            continue
        if len(ranked) > 1 and ranked[1][1] == count:
            continue
        landed[key] = page
    return landed


def roster_identity(entry: Entry, resolved: dict[str, int]) -> int | None:
    """D207: the canonical id a roster member resolves to on its own.

    The member's candidates are tried most specific first — its own bracket
    ("Diana of Themyscira") before its printed name ("Wonder Woman") — because the
    alter ego is the identity the text is actually asserting.
    """
    for variant in entry.variants:
        found = resolved.get(normalise(variant))
        if found is not None:
            return found
    return None


def roster_pill_identity(
    entry: Entry,
    resolved: dict[str, int],
    bracketed: dict[str, int],
    cast: dict[str, int],
) -> int | None:
    """D225b: whose identity the member's pill carries.

    A printed name the issue already resolved by another route wins over the member's
    own pick, because the member's pick is a tie-break over `character_member` and the
    rest of the issue is not: another member's bracketed resolution first ("Bruce
    Wayne" beside "Batman [Bruce Wayne]"), then the ComicVine cast's ("Wonder Woman",
    "Hawkgirl"). Borrowing the id is what keeps the name to one pill — the `seen` fold
    drops whichever of the two would print second.

    A member the issue names only through its own bracket keeps what it picked, which
    is how JLU #2's `The Atom [Ray Palmer]` and `The Atom [Ryan Choi]` stay two people:
    they share a printed name and nobody else on the issue resolves it.
    """
    printed = normalise(entry.name)
    if len(entry.variants) == 1:
        borrowed = bracketed.get(printed) or cast.get(printed)
        return borrowed if borrowed is not None else roster_identity(entry, resolved)
    return cast.get(printed) or roster_identity(entry, resolved)


def folded_pills(
    cur: psycopg.Cursor, characters: list[IssueCharacter]
) -> list[IssueCharacter]:
    """D226c: one pill per person — the fold the `seen` set cannot make.

    `seen` folds on `canonical_character_id` alone, so two canonicals that print one
    name twice are two pills. Sometimes they are one person: the catch-up that swept
    the shelf left a ComicVine-only row beside a GCD-backed one for the same man
    (`Kathy Sutton` on `#/issues/3898610`), and no rule can name the difference —
    neither row has anything the reader can check against the comic. Other times they
    are two people, and the page can say so: JLU #2's `The Atom [Ray Palmer]` and
    `The Atom [Ryan Choi]` print one name with two disambiguations.

    So the test is the pair (printed name, disambiguation). Same name **and** same
    disambiguation is a page that cannot tell two rows apart, and it prints the
    stronger one: more `character_stats.catalog_issues`, the lower id on a tie. A
    different disambiguation — including one side having none — never folds. A row
    with no name at all never folds either: two nameless characters are two rows and
    not one "same name".

    D225c is the other half, and the same idea from the other side: an entry that
    resolved to **no** row borrows the identity of a character this issue already
    links whose own name list (`canonical_character_name`) carries the entry's
    printed wording — `Doctor Occult` is one of `Dr. Occult`'s names, so the member
    the index could not place is that page. Whole normalised names only, so `Doc
    Occult` is not `Doctor Occult` and stays its own unlinked pill; nothing here does
    edit distance or prefixes.
    """
    linked_ids = sorted(
        {
            entry.canonical_character_id
            for entry in characters
            if entry.canonical_character_id is not None
        }
    )
    if not linked_ids:
        return characters

    cur.execute(PAGE_CATALOG_SQL, (linked_ids,))
    catalog = {int(cid): int(count) for cid, count in cur.fetchall()}

    def rank(cid: int) -> tuple[int, int]:
        """The stronger row: more catalog appearances first, then the lower id."""
        return -catalog.get(cid, 0), cid

    def group_key(entry: IssueCharacter) -> tuple[str, str]:
        return normalise(entry.name), normalise(entry.disambiguation or "")

    printings: dict[tuple[str, str], set[int]] = {}
    for entry in characters:
        if entry.canonical_character_id is None:
            continue
        key = group_key(entry)
        if not key[0]:
            continue
        printings.setdefault(key, set()).add(entry.canonical_character_id)

    keeper = {
        key: min(ids, key=rank) for key, ids in printings.items() if len(ids) > 1
    }
    survives = {
        keeper.get(group_key(entry), entry.canonical_character_id)
        for entry in characters
        if entry.canonical_character_id is not None
    }

    cur.execute(PAGE_NAME_SET_SQL, (linked_ids,))
    owned_names: dict[str, set[int]] = {}
    for cid, name in cur.fetchall():
        key = normalise(name)
        if key:
            owned_names.setdefault(key, set()).add(int(cid))

    payload = {
        entry.canonical_character_id: entry
        for entry in characters
        if entry.canonical_character_id is not None
    }
    printed: list[IssueCharacter] = []
    taken: set[int] = set()
    for entry in characters:
        if entry.canonical_character_id is None:
            carried = owned_names.get(normalise(entry.name))
            if not carried:
                printed.append(entry)
                continue
            borrowed = min(carried, key=rank)
            if borrowed in survives or borrowed in taken:
                continue
            taken.add(borrowed)
            printed.append(
                entry.model_copy(update={"canonical_character_id": borrowed})
            )
            continue
        target = keeper.get(group_key(entry), entry.canonical_character_id)
        if target in taken:
            continue
        taken.add(target)
        printed.append(payload.get(target, entry))
    return printed


def load_issue_detail(
    conn: psycopg.Connection, canonical_issue_id: int
) -> IssueDetail | None:
    with conn.cursor() as cur:
        cur.execute(ISSUE_SQL, (canonical_issue_id,))
        row = cur.fetchone()
        if row is None:
            return None
        cv_volume_id = row[9]
        gcd_issue_id, cv_issue_id = row[10], row[11]

        prev_issue: IssueNeighbour | None = None
        next_issue: IssueNeighbour | None = None
        if row[1] is not None:
            cur.execute(NEIGHBOURS_SQL, (row[1], canonical_issue_id))
            found = cur.fetchone()
            if found is not None:
                prev_issue = (
                    IssueNeighbour(canonical_issue_id=found[0], number=found[1])
                    if found[0] is not None
                    else None
                )
                next_issue = (
                    IssueNeighbour(canonical_issue_id=found[2], number=found[3])
                    if found[2] is not None
                    else None
                )

        # An unmatched shelf issue carries no gcd_issue_id and no cv_issue_id;
        # both lists are legitimately empty rather than an error.
        #
        # D68: the issue's own story text first, because that is what comics.org
        # shows and what the structured rows got wrong. D68b put ComicVine's cast back
        # beside it, labelled and second, because a GCD `characters` field is often two
        # names long — Batman #428's text names neither Batman nor the Joker. The index
        # still answers second for an issue whose stories carry no text at all (and for
        # the ComicVine-only issue, whose credits have no GCD row to sit beside).
        characters: list[IssueCharacter] = []
        seen: set[int] = set()
        if gcd_issue_id is not None:
            # D187: an issue with one content story needs no label; one with several
            # says which story each name came from.
            cur.execute(
                CONTENT_STORY_COUNT_SQL, (gcd_issue_id, list(STORY_CONTENT_TYPES))
            )
            labelled = cur.fetchone()[0] > 1
            cur.execute(
                STORY_CHARACTERS_SQL, (gcd_issue_id, list(STORY_CONTENT_TYPES))
            )
            story_rows = cur.fetchall()
            # D207: a team roster row ("Justice League [Blue Beetle [Jaime Reyes];
            # ...; Red Tornado]") expands into one entry per member instead of printing
            # as the blob, and every member of the issue shares one batched canonical
            # lookup. Rows that are not rosters pass through unchanged.
            roster_members = [split_roster(story_row[1]) for story_row in story_rows]
            member_names = {
                variant
                for members in roster_members
                if members is not None
                for entry in members
                for variant in entry.variants
            }
            roster_canonicals = (
                resolve_roster_canonicals(cur, member_names) if member_names else {}
            )
            # D225b: ComicVine's cast is read before the members are printed rather than
            # after the text, because a member has to know which identity the cast gave
            # its printed name before it decides whether to print at all. The same one
            # query, moved up — no extra round trip.
            cur.execute(COMICVINE_CHARACTERS_SQL, (gcd_issue_id,))
            cast_rows = cur.fetchall()
            cast_by_name: dict[str, int] = {}
            for cast_id, cast_name, _disambiguation in cast_rows:
                cast_by_name.setdefault(normalise(cast_name), cast_id)
            # A member carrying its own bracket resolved its printed name itself, and
            # that resolution is the first thing a bare member of the same name borrows.
            bracketed_by_name: dict[str, int] = {}
            for members in roster_members:
                for entry in members or ():
                    if len(entry.variants) == 1:
                        continue
                    identity = roster_identity(entry, roster_canonicals)
                    if identity is not None:
                        bracketed_by_name.setdefault(normalise(entry.name), identity)
            # D225b: every printed name the issue gives a canonical to, from whichever
            # branch produces it — the cast, a member, or a story row of its own. An entry
            # that resolved to no row at all is at most a nameless copy of one of those
            # names, so it adds no pill and the linked one stands (owner's ruling
            # 2026-12-10). Two *linked* entries of one name are two people and both print.
            linked_by_name: dict[str, int] = dict(cast_by_name)
            for story_row, members in zip(story_rows, roster_members, strict=True):
                if members is None:
                    if story_row[0] is not None:
                        linked_by_name.setdefault(normalise(story_row[1]), story_row[0])
                    continue
                for entry in members:
                    identity = roster_pill_identity(
                        entry, roster_canonicals, bracketed_by_name, cast_by_name
                    )
                    if identity is not None:
                        linked_by_name.setdefault(normalise(entry.name), identity)
            for story_row, members in zip(story_rows, roster_members, strict=True):
                character_id, name, source, role, qualifiers, story_id, story_title = (
                    story_row
                )
                if members is not None:
                    for entry in members:
                        member_id = roster_pill_identity(
                            entry, roster_canonicals, bracketed_by_name, cast_by_name
                        )
                        # A member with no row of its own folds into the linked pill of the
                        # same printed name rather than printing beside it.
                        if member_id is None and normalise(entry.name) in linked_by_name:
                            continue
                        # The roster row's own credit carries to each member; the `seen`
                        # set folds a member the CV cast also names into one pill.
                        if member_id is not None:
                            if member_id in seen:
                                continue
                            seen.add(member_id)
                        characters.append(
                            IssueCharacter(
                                canonical_character_id=member_id,
                                name=entry.name,
                                disambiguation=(
                                    entry.variants[0]
                                    if entry.variants[0] != entry.name
                                    else None
                                ),
                                source=source,
                                role=role,
                                unnamed="unnamed" in (qualifiers or "").casefold(),
                                story_id=story_id if labelled else None,
                                story_title=story_title if labelled else None,
                            )
                        )
                    continue
                # Two namings can be one person — "Batman" and "Bruce Wayne" in the
                # same story are one entry on the page, the first one printed. A name
                # with no character row has no id, so it folds into the linked pill of
                # the same printed name instead (D225b) and otherwise prints unlinked.
                if character_id is not None:
                    if character_id in seen:
                        continue
                    seen.add(character_id)
                elif normalise(name) in linked_by_name:
                    continue
                characters.append(
                    IssueCharacter(
                        canonical_character_id=character_id,
                        name=name,
                        source=source,
                        role=role,
                        unnamed="unnamed" in (qualifiers or "").casefold(),
                        story_id=story_id if labelled else None,
                        story_title=story_title if labelled else None,
                    )
                )
            # D68b: and then ComicVine's, labelled, for the people the text does not
            # name. `seen` already holds the text's people, so a person both sources
            # credit stays on GCD's line with GCD's wording — the text is authoritative
            # and first, which is what the owner asked for.
            for character_id, name, disambiguation in cast_rows:
                if character_id in seen:
                    continue
                seen.add(character_id)
                characters.append(
                    IssueCharacter(
                        canonical_character_id=character_id,
                        name=name,
                        disambiguation=disambiguation,
                        source="comicvine",
                    )
                )
        if not characters and gcd_issue_id is not None:
            cur.execute(CHARACTERS_SQL, (gcd_issue_id,))
            characters = [
                IssueCharacter(
                    canonical_character_id=item[0],
                    name=item[1],
                    disambiguation=item[2],
                    source=item[3],
                )
                for item in cur.fetchall()
            ]
        # D226c: whatever branch produced the cast, the page prints one pill per
        # person — see `folded_pills` for what "one person" means here and why the
        # name and the disambiguation are both part of the question.
        characters = folded_pills(cur, characters)

        creators: list[IssueCreator] = []
        if cv_issue_id is not None:
            cur.execute(CREATORS_SQL, (cv_issue_id,))
            creators = [
                IssueCreator(
                    cv_person_id=item[0],
                    name=item[1],
                    role=item[2],
                    canonical_creator_id=item[3],
                )
                for item in cur.fetchall()
            ]

        cur.execute(EDITIONS_SQL, (canonical_issue_id,))
        editions = [
            IssueEdition(
                canonical_edition_id=item[0],
                name=item[1],
                number=item[2],
                year=item[3],
                page_count=float(item[4]) if item[4] is not None else None,
                is_collection=item[5],
                owned=item[6],
                shelf_issue_count=item[7],
                display_title=item[8],
                subtitle=item[9],
                cover_url=item[10],
            )
            for item in cur.fetchall()
        ]

    credits, editing, creator_total = credit_lines(creators)

    return IssueDetail(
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
        on_shelf=row[12],
        owned=row[17],
        summary=issue_summary(row[13], row[14]),
        cv_issue_id=cv_issue_id,
        page_stored=row[15],
        cv_volume_id=cv_volume_id,
        gcd_linked=gcd_issue_id is not None,
        prev=prev_issue,
        next=next_issue,
        characters=characters,
        creators=creators,
        editions=editions,
        credits=credits,
        editing=editing,
        creator_total=creator_total,
        tint=row[16],
    )


def issue_fetch_target(
    conn: psycopg.Connection, canonical_issue_id: int
) -> tuple[int | None, bool] | None:
    """D87: which ComicVine issue this page can ask for, and whether it already has.

    `None` is "no such canonical issue" — a 404. The pair answers the two questions the
    fetch route asks in order: is there a row to ask about (`cv_issue_id`), and has
    its page been stored (`cv.credit_fetch`, the marker the deep fetch writes in the
    same transaction as the page). A page that wrote no marker did not finish, so the
    button offers the plain fetch again rather than a refetch.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select ci.cv_issue_id, exists ("
            "  select 1 from cv.credit_fetch f"
            "  where f.kind = 'issue' and f.target_id = ci.cv_issue_id"
            ") from canonical_issue ci where ci.id = %s",
            (canonical_issue_id,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return (row[0], bool(row[1]))


# --------------------------------------------------------------------------- #
# D217: pair ONE issue to a GCD issue by hand
# --------------------------------------------------------------------------- #
#
# The owner's Superman #1 (canonical 3854765, cv issue 110227, cv volume 773): the
# page said "CV only", the volume's "Match to GCD" said "Already paired", and both were
# true — the VOLUME has a live `volume_crosswalk` row (cv 773 -> gcd series 116), the
# ISSUE has none and `canonical_issue.gcd_issue_id` is NULL. The matcher is a volume
# operation; an issue the matcher cannot see is therefore nobody's job, and no later
# pass will ever pick it up. Only a person can, with an id — the one in the address bar
# of the comics.org page he is reading.

#: The canonical issue the route writes for: its ComicVine issue, and the volume that
#: row was published in (which is what the projection needs to know, not the series the
#: page prints).
ISSUE_TARGET_SQL = """
select ci.cv_issue_id,
       coalesce(cs.cv_volume_id, cvi.cv_volume_id) as cv_volume_id
from canonical_issue ci
left join canonical_series cs on cs.id = ci.canonical_series_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
where ci.id = %s
"""

#: The GCD row a person named, with the two human facts the toast prints. Existence is
#: the whole test: a row the dump marks deleted or a variant is still a row the owner
#: can have looked at on comics.org, and refusing it would be the matcher overruling its
#: owner — the rule D127 already settled for a series.
GCD_ISSUE_SQL = """
select coalesce(s.name, ''), coalesce(i.number, '')
from gcd.gcd_issue i
left join gcd.gcd_series s on s.id = i.series_id
where i.id = %s
"""

#: The pair this cv issue already has, live or orphaned. `issue_crosswalk`'s key is the
#: cv issue, so there is at most one row and re-pairing edits it rather than adding one.
EXISTING_PAIR_SQL = """
select gcd_issue_id, orphaned_at
from issue_crosswalk
where cv_issue_id = %s
"""

WRITE_PAIR_SQL = """
insert into issue_crosswalk
    (cv_issue_id, gcd_issue_id, method, confidence, notes)
values (%s, %s, 'manual', 1.0, %s)
on conflict (cv_issue_id) do update set
    gcd_issue_id = excluded.gcd_issue_id,
    method = excluded.method,
    confidence = excluded.confidence,
    notes = excluded.notes,
    orphaned_at = null
"""

#: What a person's own pair says in the row: who decided, and which page they read it
#: off. `created_at` is not moved by a re-pair — the row's first write is a fact, and
#: the note below is what says the target changed.
PAIR_NOTE = "owner's pick from the issue page (D217)"


class UnknownGcdIssue(LookupError):
    """The GCD issue named is not in the dump; the route answers 404."""

    def __init__(self, gcd_issue_id: int) -> None:
        super().__init__(f"no gcd issue {gcd_issue_id}")
        self.gcd_issue_id = gcd_issue_id


class NoComicVineIssue(ValueError):
    """This canonical issue has no ComicVine row, so there is no crosswalk row to write.

    A canonical issue is keyed on `cv_issue_id`, so this is the un-matched shelf row:
    there is nothing to pair it *to*, because the crosswalk's own column is the cv id.
    """


class IssuePairRequest(BaseModel):
    """D217: the body `POST /issues/{id}/pair-gcd` accepts — the GCD issue the owner named."""

    gcd_issue_id: int


class IssuePairResult(BaseModel):
    """D217: what one issue's pair answers, in the page's words.

    `paired` is the projection's answer, not a promise about the write: the page's own
    flag reads `canonical_issue.gcd_issue_id`, which is derived from the crosswalk by
    `sync_canonical`, so echoing the request would be claiming something this route has
    not read back. `changed` is False on the second identical call — the idempotence
    every other pairing route here has. `replaced` distinguishes that second call from
    a repoint, which the owner asked for explicitly: a wrong match is corrected by
    naming the right issue, not by deleting a row first.
    """

    canonical_issue_id: int
    gcd_issue_id: int
    paired: bool
    changed: bool
    replaced: bool
    #: What the toast names, so no id is ever printed: "Paired to Detective Comics #618".
    gcd_series_name: str = ""
    gcd_issue_number: str = ""


def pair_issue_with_gcd(
    conn: psycopg.Connection, canonical_issue_id: int, gcd_issue_id: int
) -> IssuePairResult | None:
    """D217: write one issue's pair, by the owner's own choice of GCD issue.

    The write is the same one a volume pairing makes for its issues — a `manual` row in
    `issue_crosswalk` — and the projection is the same call the volume route ends with,
    `volumes.after_pairing`, so `canonical_issue.gcd_issue_id` (and the cast, the count,
    the creator index and the books that reprint it) follow from it the ordinary way.
    There is no second mechanism for an issue to learn an identity.

    Three refusals, and none of them writes: `None` is "no such canonical issue", a 404;
    `UnknownGcdIssue` is an id the dump does not hold, a 404; `NoComicVineIssue` is a
    canonical row with no ComicVine issue, which has no crosswalk column to fill.

    An identical second call writes nothing and re-projects nothing — `changed` says so.
    """
    with conn.cursor() as cur:
        cur.execute(ISSUE_TARGET_SQL, (canonical_issue_id,))
        target = cur.fetchone()
    if target is None:
        return None
    cv_issue_id, cv_volume_id = target
    if cv_issue_id is None:
        raise NoComicVineIssue(canonical_issue_id)

    with conn.cursor() as cur:
        cur.execute(GCD_ISSUE_SQL, (gcd_issue_id,))
        named = cur.fetchone()
        if named is None:
            raise UnknownGcdIssue(gcd_issue_id)
        series_name, number = named
        cur.execute(EXISTING_PAIR_SQL, (cv_issue_id,))
        current = cur.fetchone()

    same_pair = current is not None and current[1] is None and int(current[0]) == gcd_issue_id
    replaced = (
        current is not None and current[1] is None and int(current[0]) != gcd_issue_id
    )
    if not same_pair:
        with conn.cursor() as cur:
            cur.execute(WRITE_PAIR_SQL, (cv_issue_id, gcd_issue_id, PAIR_NOTE))
        # D86/D129/D133/D212e's list of follow-ups, from the one place that owns it: the
        # fold that gives the issue its GCD identity, the cast of a page fetched while
        # there was nothing to key it on, the character count, the creator index, and the
        # editions that reprint it. Skipping it would leave the row visible on one page
        # and invisible on the next, which is the bug this route exists to end.
        volumes.after_pairing(
            conn, [int(cv_volume_id)] if cv_volume_id is not None else []
        )
        # A route's connection is not committed for it: `deps.get_conn` closes it, and an
        # uncommitted write is a rolled-back one. Every mutating route here says so
        # explicitly, and this one is no different.
        conn.commit()

    with conn.cursor() as cur:
        cur.execute(
            "select gcd_issue_id from canonical_issue where id = %s",
            (canonical_issue_id,),
        )
        projected = cur.fetchone()
    return IssuePairResult(
        canonical_issue_id=canonical_issue_id,
        gcd_issue_id=gcd_issue_id,
        paired=projected is not None and projected[0] is not None
        and int(projected[0]) == gcd_issue_id,
        changed=not same_pair,
        replaced=replaced,
        gcd_series_name=series_name or "",
        gcd_issue_number=number or "",
    )
