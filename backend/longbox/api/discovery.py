"""Read-only projection of the DC catalogue for the discovery view.

Every query here runs against Postgres. Nothing in this module can call
ComicVine: the catalogue is loaded by `longbox.comicvine.discovery` and this is
only how it is read back. Filtering is a word match on `name` in SQL, so the
keystroke cost is a local scan, not an API call.
"""

from __future__ import annotations

import re

import psycopg
from pydantic import BaseModel

from longbox.api.cv_volume_hidden import not_hidden

# D227: the owner types the year into the same box as the name ("Nightwing 2011"),
# so one word of the query can be a year rather than part of a title. A standalone
# four-digit word in this range is a year; everything else is the name pattern.
YEAR_FIRST = 1900
YEAR_LAST = 2099

# D230: the name as both search boxes see it — lowercase, apostrophes elided, every
# other run of non-alphanumeric characters one space. Written once, so the page, the
# total and the chip cannot normalize three different ways. The apostrophe is elided
# rather than separated, so "World's" is the word `worlds`: `batman superman worlds`
# finds "Batman/Superman: World's Finest", which is the example the block exists for.
# `[:alnum:]` is the database's own class — on this cluster it keeps accented letters
# in their word (`androïde` is one word, not `andro` and `de`), and
# `tests/test_discovery.py` pins that rather than assuming it.
NAME_WORDS = (
    "trim(regexp_replace(translate(lower(cv.name), chr(39) || chr(8217), ''),"
    " '[^[:alnum:]]+', ' ', 'g'))"
)

# Every word of the box must start a word of the name: the box is a question about
# words, not about the punctuation between them. `(^| )` is what makes the match a
# word prefix rather than "appears anywhere" — `wing` no longer finds "Nightwing",
# which is the cost of matching word by word. The words are alnum-only after
# normalization, so the token holds no regex metacharacter and needs no escaping.
TOKENS_MATCH = (
    "not exists (select 1 from unnest(%s::text[]) as qt(token)"
    " where " + NAME_WORDS + " !~ ('(^| )' || qt.token))"
)

# `owned` is derived: cv.volume holds the volumes the shelf actually has, and the
# catalogue row must never claim ownership on its own. D9's "On shelf" chip is the
# same join as a filter, in SQL, so the count and the page agree — a filter applied
# to one page of results in the browser would state a total it could not know.
#
# `ongoing` is GCD's editorial flag through the series link, and it exists only for
# shelf volumes: the catalogue's 9,629 unowned rows have no series and therefore no
# flag. The CTE is grouped per volume id rather than joined, because one volume can
# hold two series and a join would duplicate the row.
ONGOING_CTE = """
with ongoing as (
    select cs.cv_volume_id,
           bool_or(coalesce(gs.is_current, 0) = 1) as is_current
    from canonical_series cs
    join gcd.gcd_series gs on gs.id = cs.gcd_series_id
    group by cs.cv_volume_id
)
"""

VOLUMES_SQL = (
    ONGOING_CTE
    + f"""
select cv.cv_volume_id,
       cv.name,
       (v.cv_volume_id is not null) as owned,
       cv.enriched,
       cv.count_of_issues,
       cv.start_year,
       -- D18: the owner's cover, then the catalogue's, then the first fetched
       -- issue's — the same order the Library card and the volume page use, so a
       -- volume looks the same in both places.
       coalesce(
           custom.cover_url,
           cv.cover_url,
           (
               select i.cover_url
               from cv.issue i
               where i.cv_volume_id = cv.cv_volume_id and i.cover_url is not null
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
       cv.date_last_updated,
       o.is_current,
       shelf.id as canonical_series_id
from cv.catalog_volume cv
left join cv.volume v on v.cv_volume_id = cv.cv_volume_id
left join ongoing o on o.cv_volume_id = cv.cv_volume_id
left join (
    select cs.cv_volume_id, cs.id, c.cover_url
    from user_series_cover c
    join canonical_series cs on cs.id = c.canonical_series_id
) custom on custom.cv_volume_id = cv.cv_volume_id
-- D18's editor writes by series, and a catalogue volume without one has nothing
-- to write to: the row says whether this volume can be edited at all.
left join lateral (
    select cs.id from canonical_series cs
    where cs.cv_volume_id = cv.cv_volume_id
    order by cs.id
    limit 1
) shelf on true
where {TOKENS_MATCH}
  -- D227: the year word, when the box held one, over all three statements, so the
  -- page, the total and the chip's count cannot state three different searches.
  and (%s::int is null or cv.start_year = %s::int)
  and (not %s or v.cv_volume_id is not null)
  and (not %s or coalesce(o.is_current, false))
  -- D218: an ignored ComicVine volume is not browsable either. The owner dismissed
  -- the pull, so the catalogue stops offering it as something to open or take.
  and {not_hidden("cv", "cv_volume_id")}
-- D227: the exact title first, then the titles that start with it, then the rest —
-- "Batman/Nightwing" sorts ahead of "Nightwing" alphabetically, and the owner asked
-- for the row they typed to be the row they see first. D230: both tiers compare the
-- normalized name with the normalized words, so "Nightwing: Rough Justice" is a
-- prefix hit for "nightwing rough ju" and the punctuation never enters the rank.
order by case
             when {NAME_WORDS} = %s then 0
             when {NAME_WORDS} like %s || '%%' then 1
             else 2
         end,
         lower(cv.name),
         cv.cv_volume_id
limit %s offset %s
"""
)

TOTAL_SQL = (
    ONGOING_CTE
    + f"""
select count(*)
from cv.catalog_volume cv
left join cv.volume v on v.cv_volume_id = cv.cv_volume_id
left join ongoing o on o.cv_volume_id = cv.cv_volume_id
where {TOKENS_MATCH}
  -- D227: the same year predicate as the page, or the header counts a search the
  -- grid below it is not showing.
  and (%s::int is null or cv.start_year = %s::int)
  and (not %s or v.cv_volume_id is not null)
  and (not %s or coalesce(o.is_current, false))
  -- D218: the total follows the rows, or the page states a count it cannot show.
  and {not_hidden("cv", "cv_volume_id")}
"""
)

# The chip's own count: the name filter applies, the chip does not, so the chip can
# offer a number while it is unpressed.
ONGOING_TOTAL_SQL = (
    ONGOING_CTE
    + f"""
select count(*)
from cv.catalog_volume cv
left join ongoing o on o.cv_volume_id = cv.cv_volume_id
where {TOKENS_MATCH}
  -- D227: the chip counts the same year the name was narrowed to.
  and (%s::int is null or cv.start_year = %s::int)
  and coalesce(o.is_current, false)
  -- D218: a hidden volume is not a row the chip can offer a number for.
  and {not_hidden("cv", "cv_volume_id")}
"""
)


class DiscoveryVolume(BaseModel):
    cv_volume_id: int
    name: str
    owned: bool
    enriched: bool
    count_of_issues: int | None
    start_year: int | None
    cover_url: str | None
    date_last_updated: str | None
    #: `true` while GCD says the series is current, `null` when nothing does (D11).
    ongoing: bool | None
    #: D18: the series this catalogue volume is on the shelf as, or `null` for a
    #: volume nothing owns — the cover editor writes by series, so this says whether
    #: there is anything to write to.
    series_id: int | None


class DiscoveryPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[DiscoveryVolume]
    #: How many catalogue volumes the "Ongoing" chip would show, for the same name.
    ongoing_total: int


def as_year(word: str) -> int | None:
    """That one word as a year, or `None` when it is a word of a title."""
    if len(word) == 4 and word.isdigit() and YEAR_FIRST <= int(word) <= YEAR_LAST:
        return int(word)
    return None


def split_query(q: str) -> tuple[str, int | None]:
    """D227: one box for the name and the year — `"Nightwing 2011"`.

    Returns the name pattern and the year, if the box held one. A word is a year
    only when it is nothing but four digits in range, so `"Batman 2099"` narrows
    and `"2099"` on its own is a year with an empty name — which matches every
    volume, filtered to that year. A title that is itself a year (a series called
    "2099") therefore cannot be searched by name through this box; it is the cost
    of the owner's "without changing the UI" and is recorded in reports/D227.md.

    The pattern is the remaining words, single-spaced. D227 passed it to a `LIKE`
    with `%` and `_` still wildcards; D230 replaced that match with the word rule
    below, so the pattern is only ever read through `name_words` and none of the
    reader's punctuation is syntax.
    """
    year: int | None = None
    kept: list[str] = []
    for word in q.split():
        found = as_year(word) if year is None else None
        if found is None:
            kept.append(word)
        else:
            year = found
    return " ".join(kept), year


#: The apostrophe is an elision, not a word boundary, in both boxes.
APOSTROPHES = str.maketrans("", "", "'\u2019")


def name_words(text: str) -> str:
    """D230: a name or a query as the boxes compare them, single-spaced.

    The Python statement of `NAME_WORDS`: lowercase, apostrophes elided, every other
    run of non-alphanumeric characters one space. `\\W` is Unicode-aware here, so an
    accented letter stays inside its word — the same thing `[:alnum:]` does to the SQL
    on this cluster, and the Library's `[^\\p{L}\\p{N}]` does in the browser. The
    three are the same rule written three times and are pinned against each other.
    """
    return " ".join(
        word for word in re.split(r"[\W_]+", text.lower().translate(APOSTROPHES)) if word
    )


def load_volumes(
    conn: psycopg.Connection,
    page: int,
    page_size: int,
    q: str = "",
    on_shelf: bool = False,
    ongoing: bool = False,
) -> DiscoveryPage:
    """One page of the catalogue, filtered by name, shelf and current status.

    D227: `q` is the box as the reader typed it — a name, optionally with a year —
    and the exact name ranks ahead of the names that merely contain it. D230: the
    name part is matched word by word, so the punctuation and the word order of the
    title do not have to be typed.
    """
    query, year = split_query(q)
    pattern = name_words(query)
    tokens = pattern.split()
    offset = (page - 1) * page_size
    with conn.cursor() as cur:
        cur.execute(TOTAL_SQL, (tokens, year, year, on_shelf, ongoing))
        total = cur.fetchone()[0]
        cur.execute(ONGOING_TOTAL_SQL, (tokens, year, year))
        ongoing_total = cur.fetchone()[0]
        cur.execute(
            VOLUMES_SQL,
            (
                tokens,
                year,
                year,
                on_shelf,
                ongoing,
                pattern,
                pattern,
                page_size,
                offset,
            ),
        )
        items = [
            DiscoveryVolume(
                cv_volume_id=row[0],
                name=row[1],
                owned=row[2],
                enriched=row[3],
                count_of_issues=row[4],
                start_year=row[5],
                cover_url=row[6],
                date_last_updated=row[7],
                ongoing=row[8],
                series_id=row[9],
            )
            for row in cur.fetchall()
        ]
    return DiscoveryPage(
        total=total,
        page=page,
        page_size=page_size,
        items=items,
        ongoing_total=ongoing_total,
    )
