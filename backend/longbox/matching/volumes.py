"""Volume-level matcher: pair ComicVine volumes the issue crosswalk never reached.

A volume pairs when a name, a year and its issues agree."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections.abc import Iterable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from longbox import character_stats, creators, editions
from longbox.canonical import sync_canonical
from longbox.comicvine.characters import merge_issue_credits
from longbox.matching.normalise import (
    EXTENDED_NAME_THRESHOLD,
    SERIES_MATCH_THRESHOLD,
    cover_corroborates,
    jaccard,
    leading_word,
    normalise_issue_number,
    normalise_publisher,
    number_is_unnumbered,
    series_words,
    store_corroborates,
)

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CSV = ROOT / "reports" / "volume-candidates.csv"

#: A pair a single candidate and a year gate support: `--apply` writes it.
DECISION_APPLY = "apply"
#: Two or more equally good namesakes; a human reads the row.
DECISION_AMBIGUOUS = "ambiguous"
#: Nothing in the dump is this volume, or nothing covers its years.
DECISION_NO_CANDIDATE = "no_candidate"
#: The one plausible series is already another ComicVine volume's.
DECISION_SERIES_TAKEN = "series_taken"

#: Which shape of the year gate let the candidate through.
YEAR_START = "start_year"
YEAR_WINDOW = "start_year_window"
YEAR_RUN = "series_run"

#: baseline.py's own number, so the two matchers cannot drift apart.
YEAR_WINDOW_BACK = 10

#: One year of slack at each end of a series' run: GCD's year_began is the cover
#: year of the first issue, and a volume's first issue can be a month or two older.
YEAR_SLACK = 1

NAME_TIER = "name"
EXTENDED_TIER = "extended"
#: D81: the volume's own issues, when its name is not the series' name at all.
ISSUE_TIER = "issues"


@dataclass(frozen=True, slots=True)
class VolumeIssue:
    """One ComicVine issue of the volume being planned. No GCD side yet."""

    cv_issue_id: int
    number: str
    cover_date: str | None
    store_date: str | None


@dataclass(frozen=True, slots=True)
class PlannedVolume:
    """A ComicVine volume the catalogue knows nothing about, as the matcher sees it."""

    cv_volume_id: int
    name: str
    publisher: str
    start_year: int | None
    issues: tuple[VolumeIssue, ...]

    @property
    def years(self) -> tuple[int, int] | None:
        """The span its issues' cover dates cover, when any of them say."""
        years = [
            int(issue.cover_date[:4])
            for issue in self.issues
            if issue.cover_date and len(issue.cover_date) >= 4
        ]
        return (min(years), max(years)) if years else None


@dataclass(frozen=True, slots=True)
class Series:
    """A GCD series, as a candidate axis. Its issues load only if it wins."""

    series_id: int
    name: str
    year_began: int | None
    year_ended: int | None
    is_collection: bool
    words: frozenset[str]


@dataclass(frozen=True, slots=True)
class SeriesIssue:
    gcd_issue_id: int
    number: str
    key_date: str | None
    on_sale_date: str | None
    #: D167: which series the row came from. `None` on the primary's rows, which are
    #: the only ones a non-split pairing ever reads; the sibling pass fills it in so a
    #: pair can say which series it landed in.
    series_id: int | None = None


@dataclass(frozen=True, slots=True)
class Sibling:
    """D167: a same-named GCD series the primary has no number for.

    "Superman" is three GCD series (116, 3386, 16530) and one ComicVine volume (773,
    which holds #1-#423 of the 1939 run and #650-#714 of the 2006 one). The volume
    crosswalk stays 1:1 — one primary per cv volume — and the split happens per issue:
    a number the primary does not hold is looked up in its same-named siblings.
    """

    series: Series
    issues: tuple[SeriesIssue, ...] = ()


@dataclass(frozen=True, slots=True)
class Candidate:
    series: Series
    name_score: float
    tier: str
    year_rule: str
    #: D212: the series holds exactly one live issue and that issue prints no number.
    #: Filled by `propose`, which is the one place the rows are already in hand, so the
    #: runtime gate can count an unnumbered one-shot as answered without loading them
    #: again. `plan_stragglers` asks the same question against a paired volume; this is
    #: the answer for a volume that is about to become one.
    single_unnumbered_issue: bool = False


@dataclass(frozen=True, slots=True)
class IssuePair:
    """One issue inside a paired volume, corroborated by number and a date."""

    cv_issue_id: int
    gcd_issue_id: int
    cover: bool | None
    store: bool | None
    #: D167: the same-named sibling series this pair landed in, or `None` for the
    #: volume's own primary series.
    split_series_id: int | None = None


@dataclass(frozen=True, slots=True)
class Proposal:
    volume: PlannedVolume
    decision: str
    candidate: Candidate | None = None
    others: tuple[Candidate, ...] = ()
    note: str = ""
    #: D127: the crosswalk's `method` when a person, not a rule, decided the pair.
    #: `None` means the tier decides it (`method_for`).
    method: str | None = None
    pairs: tuple[IssuePair, ...] = ()
    confidence: float | None = None

    @property
    def applies(self) -> bool:
        return self.decision == DECISION_APPLY and self.candidate is not None


# ---------------------------------------------------------------------------
# Reading the database. Everything below `propose` is a pure function of what
# these return, which is what makes the pairing testable without a fixture.
# ---------------------------------------------------------------------------


def series_catalog(conn: psycopg.Connection) -> dict[str, tuple[Series, ...]]:
    """Every GCD series with the publisher it sits under, keyed by that publisher."""
    with conn.cursor() as cur:
        cur.execute(
            "select s.id, s.name, s.year_began, s.year_ended, s.publishing_format, p.name "
            "from gcd.gcd_series s join gcd.gcd_publisher p on p.id = s.publisher_id "
            "where coalesce(s.deleted, 0) = 0"
        )
        rows = cur.fetchall()
    catalog: dict[str, list[Series]] = {}
    for series_id, name, year_began, year_ended, fmt, publisher in rows:
        record = Series(
            series_id=int(series_id),
            name=name,
            year_began=int(year_began) if year_began is not None else None,
            year_ended=int(year_ended) if year_ended is not None else None,
            is_collection="collect" in (fmt or "").casefold(),
            words=series_words(name),
        )
        catalog.setdefault(normalise_publisher(publisher or ""), []).append(record)
    return {
        key: tuple(sorted(items, key=lambda item: item.series_id))
        for key, items in catalog.items()
    }


def plan_volumes(
    conn: psycopg.Connection, only: int | Sequence[int] | None = None
) -> list[PlannedVolume]:
    """The volumes no crosswalk row reaches — the only ones that need pairing.

    A volume is in the plan when neither it nor any of its issues has a crosswalk
    row: `volume_crosswalk` is the volume-level answer, and a single matched issue
    means `baseline.py` already worked the volume out from the shelf.

    D81: the spine is the union of the two tables a volume can live in. `cv.volume`
    is the fetch queue's own list; `cv.catalog_volume` is the DC catalogue, and a
    volume pulled through the catalogue without being discovered from a publisher's
    volume list has no `cv.volume` row at all — Robin II (4564) is one, and that is
    why D72's run never proposed it: it was not in the plan to be looked at. A volume
    with no issues still is not planned: there is nothing to pair against, and a name
    alone is not evidence enough to write a crosswalk row.

    `only` narrows the plan to the volumes named. D82's runtime pass knows which
    volume it just fetched, and the whole spine would be a plan of every unpaired
    volume on the shelf to look at one of them; D117's apply names the volumes a
    review approved, so the write pass and the candidate file can both be that list.
    """
    narrowed = (
        None
        if only is None
        else [only] if isinstance(only, int) else sorted({int(item) for item in only})
    )
    with conn.cursor() as cur:
        cur.execute(
            """
            with spine as (
                select cv_volume_id from cv.volume
                union
                select distinct cv_volume_id from cv.issue
            )
            select s.cv_volume_id,
                   coalesce(nullif(v.name, ''), d.name, ''),
                   coalesce(nullif(v.publisher_name, ''), nullif(d.publisher_name, ''), ''),
                   d.start_year
            from spine s
            left join cv.volume v on v.cv_volume_id = s.cv_volume_id
            left join cv.catalog_volume d on d.cv_volume_id = s.cv_volume_id
            where not exists (
                    select 1 from volume_crosswalk vc
                    where vc.cv_volume_id = s.cv_volume_id and vc.orphaned_at is null)
              and not exists (
                    select 1 from cv.issue i
                    join issue_crosswalk ic on ic.cv_issue_id = i.cv_issue_id
                    where i.cv_volume_id = s.cv_volume_id and ic.orphaned_at is null)
              and (%s::bigint[] is null or s.cv_volume_id = any(%s))
            order by s.cv_volume_id
            """,
            (narrowed, narrowed),
        )
        volumes = cur.fetchall()
        cur.execute(
            """
            select i.cv_volume_id, i.cv_issue_id, i.issue_number, i.cover_date, i.store_date
            from cv.issue i
            where i.cv_volume_id = any(%s)
            order by i.cv_volume_id, i.issue_number, i.cv_issue_id
            """,
            ([int(row[0]) for row in volumes],),
        )
        rows = cur.fetchall()
    by_volume: dict[int, list[VolumeIssue]] = {}
    for volume_id, cv_issue_id, number, cover_date, store_date in rows:
        by_volume.setdefault(int(volume_id), []).append(
            VolumeIssue(int(cv_issue_id), number or "", cover_date, store_date)
        )
    return [
        PlannedVolume(
            cv_volume_id=int(volume_id),
            name=name or "",
            publisher=publisher or "",
            start_year=int(start_year) if start_year is not None else None,
            issues=tuple(by_volume.get(int(volume_id), ())),
        )
        for volume_id, name, publisher, start_year in volumes
    ]


def series_issues(
    conn: psycopg.Connection, series_ids: Iterable[int]
) -> dict[int, tuple[SeriesIssue, ...]]:
    """The real issues of each series: variants and deleted rows are not issues."""
    ids = sorted({int(value) for value in series_ids})
    if not ids:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            "select series_id, id, number, key_date, on_sale_date "
            "from gcd.gcd_issue "
            "where series_id = any(%s) and variant_of_id is null "
            "and coalesce(deleted, 0) = 0",
            (ids,),
        )
        rows = cur.fetchall()
    index: dict[int, list[SeriesIssue]] = {}
    for series_id, issue_id, number, key_date, on_sale_date in rows:
        index.setdefault(int(series_id), []).append(
            SeriesIssue(int(issue_id), number or "", key_date, on_sale_date, int(series_id))
        )
    return {key: tuple(value) for key, value in index.items()}


def crosswalked_gcd_issues(
    conn: psycopg.Connection, series_ids: Iterable[int]
) -> set[int]:
    """D167: GCD issues of these series that are already some ComicVine issue's.

    `issue_crosswalk`'s primary key is the cv issue, so nothing in the schema stops a
    second cv issue pointing at the same GCD row — a split volume reaching into a
    sibling must not create that. A row another volume has claimed is not evidence for
    this one and is filtered out before the pass ever sees it.
    """
    ids = sorted({int(value) for value in series_ids})
    if not ids:
        return set()
    with conn.cursor() as cur:
        cur.execute(
            """
            select g.id
            from issue_crosswalk ic
            join gcd.gcd_issue g on g.id = ic.gcd_issue_id
            where g.series_id = any(%s)
            """,
            (ids,),
        )
        return {int(row[0]) for row in cur.fetchall()}


def taken_series(conn: psycopg.Connection) -> set[int]:
    """GCD series that are already some ComicVine volume's.

    A series paired with one volume and proposed for another is a duplicate the
    dump's own ids cannot settle; the candidates file reports it and `--apply`
    leaves both alone.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_series_id from volume_crosswalk where orphaned_at is null"
        )
        return {int(row[0]) for row in cur.fetchall()}


# ---------------------------------------------------------------------------
# The matcher itself.
# ---------------------------------------------------------------------------


def year_gate(volume: PlannedVolume, series: Series) -> str | None:
    """Which year rule lets this series be this volume's, or None.

    The volume's own start year is the shelf rule and comes first. Without one, the
    issues are the evidence: their span has to fall inside the series' run.
    """
    if series.year_began is None:
        return None
    if volume.start_year is not None:
        if series.year_began == volume.start_year:
            return YEAR_START
        if volume.start_year - YEAR_WINDOW_BACK <= series.year_began <= volume.start_year + 1:
            return YEAR_WINDOW
        return None
    span = volume.years
    if span is None:
        return None
    first, last = span
    if series.year_began > first + YEAR_SLACK:
        return None
    if series.year_ended is not None and series.year_ended < last - YEAR_SLACK:
        return None
    return YEAR_RUN


def candidates(
    volume: PlannedVolume, catalog: dict[str, tuple[Series, ...]]
) -> tuple[tuple[Candidate, ...], tuple[Candidate, ...]]:
    """The name-tier and extended-tier candidates, each after the year gate.

    Two tiers, the way `baseline.py` has two: a name that is the same work
    (Jaccard >= 0.8) with an exact year is the first answer, and the wider look
    (>= 0.5, or a year that is only near) is consulted only when the first finds
    nothing.
    """
    wanted = series_words(volume.name)
    publisher_key = normalise_publisher(volume.publisher)
    primary: list[Candidate] = []
    extended: list[Candidate] = []
    for series in catalog.get(publisher_key, ()):
        if series.is_collection:
            continue
        rule = year_gate(volume, series)
        if rule is None:
            continue
        score = jaccard(wanted, series.words)
        if score >= SERIES_MATCH_THRESHOLD and rule != YEAR_WINDOW:
            primary.append(Candidate(series, round(score, 3), NAME_TIER, rule))
        elif score >= EXTENDED_NAME_THRESHOLD:
            extended.append(Candidate(series, round(score, 3), EXTENDED_TIER, rule))
    return tuple(primary), tuple(extended)


def issue_tier(
    volume: PlannedVolume,
    options: Sequence[tuple[Series, str]],
    held: dict[int, set[str]],
) -> tuple[Candidate, ...]:
    """The third tier's decision, once the numbers each series holds are known.

    ComicVine's volume names drift from GCD's series names: "Robin II: The Joker's
    Wild!" is GCD's "Robin II", 0.400 by word set — under both name floors, so the two
    name tiers have nothing to offer and the volume stays unpaired while its four
    issues sit one for one against the series' own. So the volume itself is the
    evidence: **every** number present, at least two of them (a lone #1 is every
    series' #1), the same publisher, a year rule that is not the loose window, and the
    volume's own leading word — so the tier cannot reach a series with none of the name
    in it: a shared "the" is not evidence, and every series has a #1.

    `options` is the pre-gated shortlist — `(series, year_rule)` pairs already inside
    the publisher and the year gate — and `held` is the numbers each series actually
    has, so this stays a pure function of what the reader passed in.
    """
    numbers = [
        normalised
        for normalised in (
            normalise_issue_number(issue.number) for issue in volume.issues
        )
        if normalised
    ]
    if len(set(numbers)) < 2:
        return ()
    wanted = series_words(volume.name)
    head = leading_word(volume.name)
    found = [
        Candidate(series, round(jaccard(wanted, series.words), 3), ISSUE_TIER, rule)
        for series, rule in options
        if head
        and head in series.words
        and rule != YEAR_WINDOW
        and set(numbers) <= held.get(series.series_id, set())
    ]
    found.sort(key=lambda candidate: (-candidate.name_score, candidate.series.series_id))
    return tuple(found)


#: Which of the volume's numbers each shortlisted series has. The numbers are the
#: filter, so this reads a handful of rows rather than each series' whole run.
ISSUE_NUMBERS_SQL = """
select gi.series_id, gi.number
from gcd.gcd_issue gi
where gi.series_id = any(%s)
  and gi.variant_of_id is null
  and coalesce(gi.deleted, 0) = 0
  and gi.number = any(%s)
"""


def issue_candidates(
    conn: psycopg.Connection,
    volume: PlannedVolume,
    catalog: dict[str, tuple[Series, ...]],
    taken: AbstractSet[int] = frozenset(),
) -> tuple[Candidate, ...]:
    """The whole-volume tier, as the database can answer it for one volume.

    Only called when both name tiers found nothing, which is what keeps it cheap: the
    shortlist is this volume's publisher under the year gate, and the query is filtered
    to the volume's own numbers.

    A series another ComicVine volume already owns is no competitor here: the tier
    exists to name *the* volume, so the one that is already some other volume's cannot
    be it. That leaves Robin II (4208) the single answer for 4564 while its parent
    series, Robin (4207), stays 4563's.
    """
    options: list[tuple[Series, str]] = []
    for series in catalog.get(normalise_publisher(volume.publisher), ()):
        if series.is_collection or series.series_id in taken:
            continue
        rule = year_gate(volume, series)
        if rule is None:
            continue
        options.append((series, rule))
    if not options:
        return ()
    numbers = sorted({issue.number for issue in volume.issues if issue.number.strip()})
    if not numbers:
        return ()
    with conn.cursor() as cur:
        cur.execute(
            ISSUE_NUMBERS_SQL, ([series.series_id for series, _ in options], numbers)
        )
        rows = cur.fetchall()
    held: dict[int, set[str]] = {}
    for series_id, number in rows:
        held.setdefault(int(series_id), set()).add(normalise_issue_number(number or ""))
    return issue_tier(volume, options, held)


def pair_issues(
    issues: Sequence[VolumeIssue], series_issue_rows: Sequence[SeriesIssue]
) -> tuple[IssuePair, ...]:
    """Pair a volume's issues with its series' by number, corroborated by a date.

    Numbers compare as normalised strings and never as numbers. Cover dates compare
    at month precision, store dates at day precision, and the two are never compared
    against each other — spec/DOMAIN.md, the same rule `baseline.py` follows.

    A date that agrees corroborates; a date that disagrees lowers confidence but
    does not reject, because this pairing is already gated by the volume it sits in
    and the number is the identity there — ComicVine's store dates run about a week
    ahead of GCD's on-sale dates across this whole library, and read as a rejection
    they would pair one Robin issue out of five. Two silent dates still pair on the
    number; one that disagrees with nothing to corroborate it does not. Each side
    pairs once.
    """
    by_number = numbers_index(series_issue_rows)
    claimed: set[int] = set()
    pairs: list[IssuePair] = []
    for issue, other, cover, store in claim(issues, by_number, claimed):
        pairs.append(IssuePair(issue.cv_issue_id, other.gcd_issue_id, cover, store))
    return tuple(pairs)


def numbers_index(rows: Sequence[SeriesIssue]) -> dict[str, list[SeriesIssue]]:
    """The rows under their normalised number — the one index both passes read."""
    index: dict[str, list[SeriesIssue]] = {}
    for issue in rows:
        index.setdefault(normalise_issue_number(issue.number), []).append(issue)
    return index


def claim(
    issues: Sequence[VolumeIssue],
    by_number: dict[str, list[SeriesIssue]],
    claimed: set[int],
    require_agreement: bool = False,
) -> list[tuple[VolumeIssue, SeriesIssue, bool | None, bool | None]]:
    """Pair by number, corroborated by a date, claiming each row at most once.

    One rule for both passes: the primary's rows and a sibling's are matched the same
    way, so a number in the second series is no more or less believable than the same
    number in the first. `claimed` is shared, so a row can serve one issue only.

    `require_agreement` is the sibling pass's one extra demand. The primary is gated by
    the volume itself — its name, its publisher, its years and every issue agreeing —
    and a silent date there is already a pair. A sibling has no such gate behind it, and
    the dump is full of same-named premiums: "Superman [Kellogg's]" (1955) holds a #1
    and cv 773's #1 carries no date at all, which silence would have paired. So the
    sibling has to *corroborate*: a date that agrees, not a date that says nothing.
    """
    found: list[tuple[VolumeIssue, SeriesIssue, bool | None, bool | None]] = []
    for issue in issues:
        wanted = normalise_issue_number(issue.number)
        for other in by_number.get(wanted, ()):
            if other.gcd_issue_id in claimed:
                continue
            cover = cover_corroborates(issue.cover_date, other.key_date)
            store = store_corroborates(issue.store_date, other.on_sale_date)
            agrees = cover is True or store is True
            silent = cover is None and store is None
            if not agrees and (silent and require_agreement):
                continue
            if not agrees and not silent:
                continue
            claimed.add(other.gcd_issue_id)
            found.append((issue, other, cover, store))
            break
    return found


def split_pairs(
    issues: Sequence[VolumeIssue],
    paired: Sequence[IssuePair],
    siblings: Sequence[Sibling],
) -> tuple[IssuePair, ...]:
    """D167: the issues the primary could not answer, paired into its namesakes.

    Only the leftovers are offered, and a row already claimed by the primary is never
    re-read; siblings are tried in `series_id` order so two of them holding the same
    number settle the same way on every run. A number no sibling holds stays unpaired,
    which is the honest answer — cv 773's #1 has no GCD row in either Superman series.
    """
    if not siblings:
        return ()
    claimed = {pair.gcd_issue_id for pair in paired}
    answered = {pair.cv_issue_id for pair in paired}
    leftover = [issue for issue in issues if issue.cv_issue_id not in answered]
    found: list[IssuePair] = []
    for sibling in siblings:
        if not leftover:
            break
        for issue, other, cover, store in claim(
            leftover, numbers_index(sibling.issues), claimed, require_agreement=True
        ):
            found.append(
                IssuePair(
                    issue.cv_issue_id,
                    other.gcd_issue_id,
                    cover,
                    store,
                    sibling.series.series_id,
                )
            )
            answered.add(issue.cv_issue_id)
        leftover = [issue for issue in leftover if issue.cv_issue_id not in answered]
    return tuple(found)


def confidence_for(candidate: Candidate, pairs: Sequence[IssuePair]) -> float:
    """`baseline.py`'s volume numbers, minus a little when nothing corroborates.

    A volume pair whose issues all pair on both dates is a book; one whose dates only
    half agree, or whose issues do not pair at all, is less than that and says so in
    the number.
    """
    if candidate.tier == EXTENDED_TIER:
        value = 0.90
    else:
        value = 0.95 if candidate.name_score >= 1.0 else 0.92
    if candidate.year_rule == YEAR_WINDOW:
        value -= 0.02
    if any(pair.cover is False or pair.store is False for pair in pairs):
        value -= 0.02
    if not pairs:
        value -= 0.05
    return round(max(0.5, min(value, 0.99)), 3)


def holds_number(rows: Sequence[SeriesIssue], wanted: str) -> bool:
    """Whether this series holds that number at all. `#1` is where a run begins."""
    target = normalise_issue_number(wanted)
    return any(normalise_issue_number(issue.number) == target for issue in rows)


def split_primary(
    volume: PlannedVolume,
    tier: Sequence[Candidate],
    rows: dict[int, tuple[SeriesIssue, ...]],
) -> Candidate | None:
    """D167: which same-named series a split volume starts from.

    The owner's rule, in his order: **majority of the volume's issues, else where #1
    lives**. Both namesakes are the same name, so the name cannot choose; the coverage
    can. A tie the second rule cannot break is not the matcher's to settle — the volume
    stays ambiguous and the page keeps asking, which is the state it was in.

    The volume has to *span* the series before any of this applies: at least two
    namesakes answering a number each. Same-named series where one holds the issue and
    the others hold nothing is the D127 modal, and it is left alone here.

    The primary is the volume's one GCD series as far as `volume_crosswalk` is
    concerned (the schema is 1:1); the other series is where the leftover numbers go.
    """
    counts = {
        candidate.series.series_id: len(
            pair_issues(volume.issues, rows.get(candidate.series.series_id, ()))
        )
        for candidate in tier
    }
    # The volume must actually span them: two namesakes that answer at least one
    # number each. One namesake answering everything and the rest nothing is D127's
    # modal case — three series of the same name, one of which holds the issue — and
    # that stays a person's decision, not the matcher's.
    if sum(1 for count in counts.values() if count > 0) < 2:
        return None
    best = max(counts.values(), default=0)
    if best == 0:
        return None
    leaders = [
        candidate
        for candidate in tier
        if counts[candidate.series.series_id] == best
    ]
    if len(leaders) > 1:
        firsts = [
            candidate
            for candidate in leaders
            if holds_number(rows.get(candidate.series.series_id, ()), "1")
        ]
        if len(firsts) != 1:
            return None
        leaders = firsts
    return min(leaders, key=lambda candidate: candidate.series.series_id)


def namesakes(
    catalog: dict[str, tuple[Series, ...]], volume: PlannedVolume, series: Series
) -> tuple[Series, ...]:
    """D167: the same-named GCD series a split volume may reach into.

    Same publisher bucket, the same normalised name word for word, not a collection,
    and not the primary itself. The year gate is deliberately not asked: the sibling is
    the *continuation* of the run, so its years are the ones the volume's later issues
    fall in — "Superman" 16530 (2006-2011) holds #650 of a volume that began in 1939,
    and asking the gate would refuse it exactly when the split needs it.

    A different name is never admitted: "Superman" does not reach into "Action Comics",
    however well the numbers line up.
    """
    bucket = catalog.get(normalise_publisher(volume.publisher), ())
    return tuple(
        item
        for item in bucket
        if item.series_id != series.series_id
        and not item.is_collection
        and item.words == series.words
    )


def siblings_for(
    volume: PlannedVolume,
    primary: Series,
    catalog: dict[str, tuple[Series, ...]],
    taken: AbstractSet[int],
    rows: dict[int, tuple[SeriesIssue, ...]],
    claimed: AbstractSet[int] = frozenset(),
) -> tuple[Sibling, ...]:
    """The sibling series worth offering, in `series_id` order, without dead rows.

    A series another ComicVine volume already owns is not a sibling this volume may
    spread into (its numbering belongs to that volume), and a row already crosswalked
    to another cv issue is not evidence for this one.
    """
    siblings: list[Sibling] = []
    for series in sorted(namesakes(catalog, volume, primary), key=lambda s: s.series_id):
        if series.series_id in taken:
            continue
        usable = tuple(
            issue for issue in rows.get(series.series_id, ()) if issue.gcd_issue_id not in claimed
        )
        if usable:
            siblings.append(Sibling(series, usable))
    return tuple(siblings)


def split_note(
    volume: PlannedVolume, paired: Sequence[IssuePair], split: Sequence[IssuePair]
) -> str:
    """The candidates file's own words: the count, then where the split went."""
    note = f"issues={len(paired) + len(split)}/{len(volume.issues)}"
    if not split:
        return note
    counts: dict[int, int] = {}
    for pair in split:
        series_id = pair.split_series_id
        assert series_id is not None  # only `split_pairs` writes one
        counts[series_id] = counts.get(series_id, 0) + 1
    spread = ", ".join(
        f"{count} in sibling series {series_id}"
        for series_id, count in sorted(counts.items())
    )
    return f"{note} split volume: {spread}"


def propose(
    volume: PlannedVolume,
    catalog: dict[str, tuple[Series, ...]],
    taken: AbstractSet[int] = frozenset(),
    series_issue_rows: Sequence[SeriesIssue] = (),
    issues: Sequence[Candidate] = (),
    siblings: Sequence[Sibling] = (),
    chosen: Candidate | None = None,
) -> Proposal:
    """Decide one volume: a pair, an ambiguity, or nothing, with what it leaned on.

    `series_issue_rows` is only read for the winner — the caller loads them after
    `candidates` has picked, so a plan of a thousand volumes does not load every
    issue the dump holds. `issues` is D81's third tier, already decided by
    `issue_candidates`, and it is consulted only when both name tiers are empty.

    D167: `siblings` are the winner's same-named GCD series, and they are read only for
    the numbers the primary had no row for. The volume row still names the primary; the
    split lives in the issue crosswalk, which is per-issue and has no series constraint.
    """
    primary, extended = candidates(volume, catalog)
    tier = primary or extended or tuple(issues)
    if chosen is None:
        if not tier:
            return Proposal(
                volume, DECISION_NO_CANDIDATE, note="no name+publisher+year candidate"
            )
        if len(tier) > 1:
            return Proposal(
                volume,
                DECISION_AMBIGUOUS,
                others=tier,
                note=f"{len(tier)} candidates at the {tier[0].tier} tier",
            )
        candidate = tier[0]
        beaten = extended if primary else ()
        coverage = ""
    else:
        # D167: `split_primary` read the numbers and said which namesake the volume
        # starts from. The other same-named candidates are the ones it beat.
        candidate = chosen
        beaten = tuple(
            item for item in tier if item.series.series_id != chosen.series.series_id
        )
        coverage = " primary by coverage"
    if candidate.series.series_id in taken:
        return Proposal(
            volume,
            DECISION_SERIES_TAKEN,
            candidate=candidate,
            note="that series already belongs to another ComicVine volume",
        )
    paired = pair_issues(volume.issues, series_issue_rows)
    split = split_pairs(volume.issues, paired, siblings)
    pairs = paired + split
    # D212: the series' own shape, for the runtime gate. D140 asks it against a paired
    # volume; a volume being paired now has the rows in hand, so it is answered here.
    single_unnumbered = len(series_issue_rows) == 1 and number_is_unnumbered(
        series_issue_rows[0].number
    )
    return Proposal(
        volume,
        DECISION_APPLY,
        candidate=replace(candidate, single_unnumbered_issue=single_unnumbered),
        # The namesakes it beat, so the file shows what the decision was against.
        others=beaten,
        pairs=pairs,
        confidence=confidence_for(candidate, pairs),
        note=split_note(volume, paired, split) + coverage,
    )


def build_plan(
    conn: psycopg.Connection, volumes: Sequence[PlannedVolume] | None = None
) -> list[Proposal]:
    """Every volume's decision, loading only the winning series' issues."""
    planned = list(volumes if volumes is not None else plan_volumes(conn))
    catalog = series_catalog(conn)
    taken = taken_series(conn)
    winners: dict[int, Candidate] = {}
    evidence: dict[int, tuple[Candidate, ...]] = {}
    #: D167: the volumes whose primary the coverage rule chose among same-named
    #: namesakes, with the rows it read — the other namesakes are their siblings.
    chosen: dict[int, tuple[Candidate, dict[int, tuple[SeriesIssue, ...]]]] = {}
    for volume in planned:
        primary, extended = candidates(volume, catalog)
        # D81: the whole-volume tier costs a query, so it is only asked when the name
        # could not answer at all — which is the case it exists for.
        evidence[volume.cv_volume_id] = (
            ()
            if (primary or extended)
            else issue_candidates(conn, volume, catalog, taken)
        )
        tier = primary or extended or evidence[volume.cv_volume_id]
        if len(tier) == 1 and tier[0].series.series_id not in taken:
            winners[volume.cv_volume_id] = tier[0]
            continue
        # D167: several candidates, all the same series name — a split volume, not an
        # ambiguity, *if* the numbers separate them. Same-named series under different
        # names stay refused here: the owner's two choices in the modal were the two
        # same-named GCD series and nothing else.
        usable = [item for item in tier if item.series.series_id not in taken]
        if len(tier) < 2 or len(usable) < 2:
            continue
        if len({item.series.words for item in usable}) != 1:
            continue
        rows = series_issues(conn, [item.series.series_id for item in usable])
        decision = split_primary(volume, usable, rows)
        if decision is not None:
            winners[volume.cv_volume_id] = decision
            chosen[volume.cv_volume_id] = (decision, rows)
    loaded = series_issues(conn, [candidate.series.series_id for candidate in winners.values()])
    # D167: only a volume holding a number its primary cannot answer needs its
    # namesakes, so the sibling rows are one extra query for the whole plan and none at
    # all for the ordinary run — every volume whose issues all paired is skipped here.
    shortlisted: dict[int, tuple[Sibling, ...]] = {}
    wanted: list[int] = []
    # A coverage-chosen volume already has its namesakes' rows in hand.
    for volume in planned:
        if volume.cv_volume_id in chosen:
            decision, rows = chosen[volume.cv_volume_id]
            shortlisted[volume.cv_volume_id] = siblings_for(
                volume, decision.series, catalog, taken, rows
            )
    for volume in planned:
        if volume.cv_volume_id in chosen:
            continue
        winner = winners.get(volume.cv_volume_id)
        if winner is None:
            continue
        paired = pair_issues(
            volume.issues, loaded.get(winner.series.series_id, ())
        )
        if len(paired) >= len(volume.issues):
            continue
        names = namesakes(catalog, volume, winner.series)
        shortlisted[volume.cv_volume_id] = ()
        wanted.extend(
            series.series_id for series in names if series.series_id not in taken
        )
    if wanted:
        sibling_rows = series_issues(conn, wanted)
        claimed = crosswalked_gcd_issues(conn, wanted)
        for volume in planned:
            if volume.cv_volume_id not in shortlisted:
                continue
            shortlisted[volume.cv_volume_id] = siblings_for(
                volume,
                winners[volume.cv_volume_id].series,
                catalog,
                taken,
                sibling_rows,
                claimed,
            )
    return [
        propose(
            volume,
            catalog,
            taken,
            loaded.get(winners[volume.cv_volume_id].series.series_id, ())
            if volume.cv_volume_id in winners
            else (),
            evidence[volume.cv_volume_id],
            shortlisted.get(volume.cv_volume_id, ()),
            chosen[volume.cv_volume_id][0] if volume.cv_volume_id in chosen else None,
        )
        for volume in planned
    ]


# ---------------------------------------------------------------------------
# The candidates file, the apply, and the CLI.
# ---------------------------------------------------------------------------

COLUMNS = (
    "decision",
    "cv_volume_id",
    "cv_name",
    "publisher",
    "volume_start_year",
    "issue_years",
    "cv_issues",
    "gcd_series_id",
    "gcd_name",
    "gcd_year_began",
    "gcd_year_ended",
    "gcd_issues",
    "name_score",
    "tier",
    "year_rule",
    "issue_hits",
    "confidence",
    "runners",
    "note",
)


def runners(proposal: Proposal) -> str:
    """The near misses, in one cell: `id:name:score:tier`, so a reader can veto one.

    A volume with a winner can still have namesakes at the weaker tier — Robin II is a
    Robin in 1991 — and the file is the place to see them without loading thirteen
    rows per volume.
    """
    return "; ".join(
        f"{item.series.series_id}:{item.series.name}:{item.name_score:.3f}:{item.tier}"
        for item in proposal.others
    )


def considered(proposal: Proposal) -> tuple[Candidate, ...]:
    """Every candidate a row is about: the winner, or each of the ones it declined."""
    if proposal.candidate is not None:
        return (proposal.candidate,)
    return proposal.others


def write_csv(
    path: Path,
    proposals: Sequence[Proposal],
    issue_counts: dict[int, int] | None = None,
) -> int:
    """One row per candidate considered, so a declined volume is visible too."""
    counts = issue_counts or {}
    rows: list[list[object]] = []
    for proposal in proposals:
        volume = proposal.volume
        span = volume.years
        for candidate in considered(proposal) or (None,):
            series = candidate.series if candidate else None
            rows.append(
                [
                    proposal.decision,
                    volume.cv_volume_id,
                    volume.name,
                    volume.publisher,
                    "" if volume.start_year is None else volume.start_year,
                    "" if span is None else f"{span[0]}-{span[1]}",
                    len(volume.issues),
                    "" if series is None else series.series_id,
                    "" if series is None else series.name,
                    "" if series is None else (series.year_began or ""),
                    "" if series is None else (series.year_ended or ""),
                    "" if series is None else counts.get(series.series_id, ""),
                    "" if candidate is None else f"{candidate.name_score:.3f}",
                    "" if candidate is None else candidate.tier,
                    "" if candidate is None else candidate.year_rule,
                    f"{len(proposal.pairs)}/{len(volume.issues)}",
                    "" if proposal.confidence is None else f"{proposal.confidence:.3f}",
                    runners(proposal),
                    proposal.note,
                ]
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    return len(rows)


def method_for(candidate: Candidate) -> str:
    """The crosswalk's own vocabulary for a pair: `exact`, `fuzzy` or `manual`.

    The table's check constraint is the schema's, not this file's: `exact` is a name
    that is the whole name, `fuzzy` is everything else this matcher may propose, and
    the tier it was found at stays in `notes` where a reader can see it.
    """
    whole = candidate.tier == NAME_TIER and candidate.name_score >= 1.0
    return "exact" if whole else "fuzzy"


def apply(conn: psycopg.Connection, proposals: Sequence[Proposal]) -> dict[str, int]:
    """Write the pairs, crosswalk their issues, then project and recount.

    One transaction for the writes: a half-applied volume would leave
    `canonical_series` naming a series whose issues point elsewhere. Manual rows are
    never touched — `on conflict do nothing`, the rule `baseline.py` keeps for its
    seeds. The projection and the recount run after the commit, exactly as the
    library import runs them.
    """
    applied = [proposal for proposal in proposals if proposal.applies]
    with conn.transaction(), conn.cursor() as cur:
        for proposal in applied:
            candidate = proposal.candidate
            assert candidate is not None  # `applies` says so
            cur.execute(
                "insert into volume_crosswalk "
                "(cv_volume_id, gcd_series_id, method, confidence, notes) "
                "values (%s, %s, %s, %s, %s) "
                "on conflict (cv_volume_id, gcd_series_id) do nothing",
                (
                    proposal.volume.cv_volume_id,
                    candidate.series.series_id,
                    proposal.method or method_for(candidate),
                    proposal.confidence,
                    (
                        f"volume-level: {candidate.year_rule} "
                        f"name={candidate.name_score:.3f} {proposal.note}"
                    ),
                ),
            )
            for pair in proposal.pairs:
                cur.execute(
                    "insert into issue_crosswalk "
                    "(cv_issue_id, gcd_issue_id, method, confidence, notes) "
                    "values (%s, %s, %s, %s, %s) "
                    "on conflict (cv_issue_id) do nothing",
                    (
                        pair.cv_issue_id,
                        pair.gcd_issue_id,
                        proposal.method or method_for(candidate),
                        proposal.confidence,
                        (
                            "number+date inside a paired volume, "
                            if pair.split_series_id is None
                            else (
                                "split volume: number in sibling series "
                                f"{pair.split_series_id}, "
                            )
                        )
                        + f"cover={_signal(pair.cover)} store={_signal(pair.store)}",
                    ),
                )
    write = after_pairing(
        conn, [proposal.volume.cv_volume_id for proposal in applied]
    )
    return {
        "volumes": len(applied),
        "issues": sum(len(proposal.pairs) for proposal in applied),
        **write,
    }


def after_pairing(
    conn: psycopg.Connection, cv_volume_ids: Sequence[int]
) -> dict[str, int]:
    """Everything a pairing write owes the rest of the database (D86, D129, D133, D212e).

    Five things follow from a fresh identity, and every writer owes all five, so they
    live here instead of in each of them: the canonical fold that gives the new issues
    their rows, the cast projection for pages fetched while there was nothing to key a
    cast on, the character recount, the creator index, and the edition rebuild for the
    books that reprint them. `apply` and the D133 straggler pass call this; a caller that
    writes a crosswalk row and skips it leaves the issue visible on one page and invisible
    on another.

    D212e: the creator index is the fourth of those, and it was the one missing. The
    owner reported an issue with four writers that appeared nowhere on the Creators page;
    `creator_issue` had no ComicVine rows for it at all, because `CREDITS_CV_SQL` keys on
    a `canonical_issue` that only exists after the crosswalk row this call is about.
    Measured on Neon: 99 of the 987 crosswalked issues with ComicVine credits were absent
    from the index, every one of them crosswalked after the index's newest row
    (2026-11-29), while the 888 present ones all predate it. So the index was simply
    never rebuilt after a pairing — the same shape as D129's cast bug above, and it is
    fixed the same way.
    """
    ids = [int(value) for value in cv_volume_ids]
    projection = sync_canonical(conn)
    # D129: the pages this volume already had fetched were projected against nothing,
    # because a cast can only key on a GCD issue and there was no crosswalk row yet.
    # The pairing is the moment that changes, so the projection runs again here — for
    # every stored page of the volume that just got an identity, before the recount
    # below, so the counts and the rows land in one pass.
    casts = reproject_issue_casts(conn, ids)
    stats = character_stats.recompute(conn, dry_run=False, measure=False)
    # D212e: the creator index is derived from the same crosswalk, and `creator_issue` is
    # what the Creators page and every issue page's credit block read. Guarded like the
    # edition rebuild below — a second run writes nothing — and ~2 s against 219k rows.
    credits = creators.sync_creators(conn)
    # D86: `edition_issue` is derived from the issue crosswalk rows the caller wrote, so
    # the books that reprint a freshly paired volume have to be rebuilt here. Without
    # it those issues stayed invisible in their own compendium until someone ran
    # `python -m longbox.editions` by hand: edition 1880 sat at 10 issues after D81's
    # apply gave Robin II #1-#4 their canonical rows. The rebuild is the CLI's own
    # function, guarded so a second run writes nothing, and it costs ~0.5 s.
    linked = editions.sync_editions(conn) if ids else None
    return {
        "canonical_series": projection["series"],
        "canonical_issues": projection["issues"],
        "linked_from_cv": projection["linked_from_cv"],
        "stats_rebuilt": 1 if stats.applied else 0,
        "edition_issues_inserted": linked["edition_issues_inserted"] if linked else 0,
        "edition_issues_cleared": linked["edition_issues_cleared"] if linked else 0,
        "issue_casts_projected": casts,
        "creator_credits_inserted": credits["credits_inserted"],
        "creator_credits_cleared": credits["credits_cleared"],
    }


def stored_cast_issues(conn: psycopg.Connection, cv_volume_id: int) -> list[int]:
    """The volume's stored pages that carry a ComicVine cast, in id order.

    "Stored page" is a `cv.issue` row with at least one `cv.issue_character` row: a page
    the deep fetch has stored something from. An issue whose page was never asked for has
    nothing to project, and asking `merge_issue_credits` about it would cost a query to
    learn that.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select i.cv_issue_id from cv.issue i"
            " where i.cv_volume_id = %s"
            "   and exists (select 1 from cv.issue_character x"
            "                where x.cv_issue_id = i.cv_issue_id)"
            " order by i.cv_issue_id",
            (cv_volume_id,),
        )
        return [int(row[0]) for row in cur.fetchall()]


def reproject_issue_casts(
    conn: psycopg.Connection, cv_volume_ids: Sequence[int]
) -> int:
    """D129: project the casts of these volumes' already-fetched pages.

    A deep fetch projects each page's cast as it stores it (D94), but
    `merge_issue_credits` can only key a cast on a GCD issue — so a page fetched while
    its volume was still unpaired left its rows in `cv.issue_character` and nothing in
    `character_issue`, and the pairing that came later never looked back. That is the
    owner's cv 25959: twenty-one and thirty-five raw cast rows for #2 and #3, twenty-seven
    projected rows for the one #1 they happened to refetch by hand afterwards.

    This is the look-back, and it is the same projection the fetch runs — one function,
    not a second definition of who an issue credits. `merge_issue_credits` recounts the
    characters it touches (D97), so a call here leaves the counts describing the rows.

    Local only: the cast is already stored and the projection is SQL, so no ComicVine call
    can happen and `cv.request_log` cannot move. Idempotent: the delete is scoped to the
    issue's own ComicVine rows and the insert conflicts with nothing on a second pass, so
    a paired volume that runs this again pays two queries and writes nothing.
    """
    projected = 0
    for cv_volume_id in cv_volume_ids:
        for cv_issue_id in stored_cast_issues(conn, cv_volume_id):
            projected += merge_issue_credits(conn, cv_issue_id)[
                "comicvine_rows_inserted"
            ]
    return projected


#: D127: the crosswalk row a person, not a rule, decided. `method_for` keeps the
#: tiers' own words (`exact`, `fuzzy`); a pick is neither, and saying so is what makes
#: the row reviewable later — the owner corrected it, so the matcher may not take it
#: back by proposing again.
MANUAL_METHOD = "manual"


def find_candidate(
    conn: psycopg.Connection,
    volume: PlannedVolume,
    catalog: dict[str, tuple[Series, ...]],
    gcd_series_id: int,
) -> Candidate | None:
    """The candidate a person named, among the ones the matcher would consider.

    The three tiers first, in the order `propose` reads them: a pick of one of the
    volume's own candidates keeps its name score and year rule, so the row records
    *why* it was a candidate at all. A series the tiers never reached is still a
    person's answer — it is looked up in the catalog and returned as a manual
    candidate, because refusing it would be the matcher overruling its owner.
    """
    primary, extended = candidates(volume, catalog)
    for candidate in (*primary, *extended, *issue_candidates(conn, volume, catalog)):
        if candidate.series.series_id == gcd_series_id:
            return candidate
    for bucket in catalog.values():
        for series in bucket:
            if series.series_id == gcd_series_id:
                return Candidate(series, 0.0, MANUAL_METHOD, MANUAL_METHOD)
    return None


def apply_candidate(
    conn: psycopg.Connection, cv_volume_id: int, gcd_series_id: int
) -> dict[str, int] | None:
    """Write one pair a person chose (D127), and nothing else.

    The matcher has three answers — a pair, an ambiguity, nothing — and only the first
    can be written by a rule. This is the fourth: the owner looked at the candidates and
    said which one it is. The work is `apply`'s, unchanged: build the single proposal
    this pick would have been if it were alone at its tier, and hand it over, so the
    crosswalk row, the issue rows, the projection, the recount and D86's edition rebuild
    all happen exactly as a reviewed CLI apply does them.

    `manual` is the row's method whatever tier the candidate came from: the decision is
    the owner's, and `apply`'s own vocabulary would have called a name-tier pick
    `exact` — true of the name, false of the history.

    `None` is "no such volume, or no such series", which the route turns into a 404.
    """
    planned = plan_volumes(conn, only=cv_volume_id)
    if not planned:
        return None
    volume = planned[0]
    catalog = series_catalog(conn)
    candidate = find_candidate(conn, volume, catalog, gcd_series_id)
    if candidate is None:
        return None
    pairs = pair_issues(
        volume.issues, series_issues(conn, [gcd_series_id]).get(gcd_series_id, ())
    )
    proposal = Proposal(
        volume,
        DECISION_APPLY,
        candidate=candidate,
        note=f"owner's pick; issues={len(pairs)}/{len(volume.issues)}",
        method=MANUAL_METHOD,
        pairs=pairs,
        # A person decided, so the number says so rather than pretending a rule scored
        # it. `apply`'s confidence column is what a reader weighs a row by.
        confidence=1.0,
    )
    return apply(conn, [proposal])


def _signal(value: bool | None) -> str:
    return "na" if value is None else ("ok" if value else "no")


def summarise(proposals: Sequence[Proposal]) -> dict[str, object]:
    decisions: dict[str, int] = {}
    for proposal in proposals:
        decisions[proposal.decision] = decisions.get(proposal.decision, 0) + 1
    return {
        "planned": len(proposals),
        "decisions": dict(sorted(decisions.items())),
        "pairs": [
            {
                "cv_volume_id": proposal.volume.cv_volume_id,
                "name": proposal.volume.name,
                "gcd_series_id": proposal.candidate.series.series_id
                if proposal.candidate
                else None,
                "gcd_name": proposal.candidate.series.name if proposal.candidate else None,
                "issues": len(proposal.pairs),
                "confidence": proposal.confidence,
            }
            for proposal in proposals
            if proposal.applies
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pair ComicVine-only volumes with GCD series, candidates first.",
        epilog="The default writes the candidates CSV and nothing else.",
    )
    parser.add_argument("--apply", action="store_true", help="write the pairs")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument(
        "--only",
        default=None,
        help=(
            "comma-separated ComicVine volume ids: plan and apply these and nothing"
            " else, so an approved pair lands without its neighbours"
        ),
    )
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    only = (
        None
        if args.only is None
        else [int(part) for part in str(args.only).split(",") if part.strip()]
    )
    with psycopg.connect(url) as conn:
        proposals = build_plan(conn, plan_volumes(conn, only=only))
        listed = {
            candidate.series.series_id
            for proposal in proposals
            for candidate in considered(proposal)
        }
        counts = {
            series_id: len(rows)
            for series_id, rows in series_issues(conn, listed).items()
        }
        write_csv(args.csv, proposals, counts)
        print(json.dumps(summarise(proposals), sort_keys=True))
        if args.apply:
            print(json.dumps(apply(conn, proposals), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
