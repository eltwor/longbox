"""Baseline matcher: shelf rows to GCD issues, written into the crosswalk.

Applies the matching policy in `spec/DOMAIN.md`."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from longbox import character_stats
from longbox.ingest.comiclib import ShelfIssue, read_shelf_jsonl
from longbox.matching.manual import ManualSeeds, load_manual_seeds
from longbox.matching.normalise import (
    EXTENDED_NAME_THRESHOLD,
    SERIES_MATCH_THRESHOLD,
    cover_corroborates,
    jaccard,
    normalise_issue_number,
    normalise_person,
    normalise_publisher,
    series_words,
    simple_issue_number,
    store_corroborates,
)

ROOT = Path(__file__).resolve().parents[3]

OUTCOME_MATCHED = "matched"
OUTCOME_AMBIGUOUS = "ambiguous"
OUTCOME_NO_SERIES = "no_series"
OUTCOME_NO_ISSUE = "no_issue"

REASON_NOT_IN_GCD = "not_in_gcd"
REASON_NOT_YET = "not_yet"
REASON_AMBIGUOUS = "ambiguous"

YEAR_WINDOW_BACK = 10
MIN_OVERLAP_FRACTION = 0.5
MIN_DATE_HIT_FRACTION = 0.5


@dataclass(frozen=True, slots=True)
class SeriesRecord:
    series_id: int
    name: str
    year_began: int
    publisher: str
    publishing_format: str

    @property
    def is_collection(self) -> bool:
        return "collect" in self.publishing_format.casefold()


@dataclass(frozen=True, slots=True)
class IndexedSeries:
    record: SeriesRecord
    publisher_key: str
    words: frozenset[str]


@dataclass(frozen=True, slots=True)
class IssueRecord:
    issue_id: int
    series_id: int
    number: str
    key_date: str
    on_sale_date: str


@dataclass(frozen=True, slots=True)
class SeriesCandidate:
    series_id: int
    name: str
    year_began: int
    name_score: float


@dataclass(slots=True)
class Decision:
    cv_issue_id: int
    cv_volume_id: int
    outcome: str
    gcd_issue_id: int | None = None
    gcd_series_id: int | None = None
    method: str | None = None
    confidence: float | None = None
    name_score: float = 0.0
    cover: bool | None = None
    store: bool | None = None
    writer_overlap: bool = False
    manual: bool = False
    manual_series: bool = False
    volume_extended: bool = False
    number_rule: str | None = None
    reason: str | None = None
    resolved_by: str = "number"
    notes: str = ""


@dataclass(frozen=True, slots=True)
class VolumeDecision:
    cv_volume_id: int
    gcd_series_id: int
    method: str
    confidence: float
    notes: str


@dataclass(frozen=True, slots=True)
class SeriesEvidence:
    candidate: SeriesCandidate
    volume_rows: int
    overlap_rows: int
    cover_hits: int
    store_hits: int
    year_gap: int


@dataclass(frozen=True, slots=True)
class ResolvedVolume:
    candidates: tuple[SeriesCandidate, ...]
    resolution: str
    notes: str = ""


@dataclass
class MatchRun:
    decisions: list[Decision]
    volumes: list[VolumeDecision]
    resolution_counts: dict[str, int]


def load_series(conn: psycopg.Connection) -> list[IndexedSeries]:
    with conn.cursor() as cur:
        cur.execute(
            "select s.id, s.name, s.year_began, p.name, s.publishing_format "
            "from gcd.gcd_series s join gcd.gcd_publisher p on p.id = s.publisher_id"
        )
        rows = cur.fetchall()
    return [
        IndexedSeries(
            record=SeriesRecord(
                series_id=row[0],
                name=row[1],
                year_began=row[2],
                publisher=row[3],
                publishing_format=row[4],
            ),
            publisher_key=normalise_publisher(row[3]),
            words=series_words(row[1]),
        )
        for row in rows
    ]


def group_by_publisher(series: list[IndexedSeries]) -> dict[str, list[IndexedSeries]]:
    grouped: dict[str, list[IndexedSeries]] = {}
    for item in series:
        grouped.setdefault(item.publisher_key, []).append(item)
    return grouped


def find_series_candidates(
    grouped: dict[str, list[IndexedSeries]],
    publisher: str,
    name: str,
    start_year: int,
) -> tuple[SeriesCandidate, ...]:
    wanted = series_words(name)
    publisher_key = normalise_publisher(publisher)
    candidates = []
    for item in grouped.get(publisher_key, ()):
        record = item.record
        if record.is_collection or record.year_began != start_year:
            continue
        score = jaccard(wanted, item.words)
        if score >= SERIES_MATCH_THRESHOLD:
            candidates.append(
                SeriesCandidate(
                    record.series_id, record.name, record.year_began, round(score, 3)
                )
            )
    candidates.sort(key=lambda candidate: candidate.series_id)
    return tuple(candidates)


def series_by_id(series: list[IndexedSeries]) -> dict[int, SeriesRecord]:
    return {item.record.series_id: item.record for item in series}


def find_extended_candidates(
    grouped: dict[str, list[IndexedSeries]],
    publisher: str,
    name: str,
    start_year: int,
) -> tuple[SeriesCandidate, ...]:
    """Candidates beyond the exact start year: one year either way, or a
    continuation whose numbering the volume picked up."""
    wanted = series_words(name)
    publisher_key = normalise_publisher(publisher)
    candidates = []
    for item in grouped.get(publisher_key, ()):
        record = item.record
        if record.is_collection:
            continue
        if not start_year - YEAR_WINDOW_BACK <= record.year_began <= start_year + 1:
            continue
        score = jaccard(wanted, item.words)
        if score >= EXTENDED_NAME_THRESHOLD:
            candidates.append(
                SeriesCandidate(
                    record.series_id, record.name, record.year_began, round(score, 3)
                )
            )
    candidates.sort(key=lambda candidate: candidate.series_id)
    return tuple(candidates)


def find_collection_candidates(
    grouped: dict[str, list[IndexedSeries]],
    publisher: str,
    name: str,
    start_year: int,
) -> tuple[SeriesCandidate, ...]:
    """Collection series that share the volume's name and year.

    They are never match candidates for single issues; they explain why a row
    has no counterpart.
    """
    wanted = series_words(name)
    publisher_key = normalise_publisher(publisher)
    candidates = []
    for item in grouped.get(publisher_key, ()):
        record = item.record
        if not record.is_collection or record.year_began != start_year:
            continue
        score = jaccard(wanted, item.words)
        if score >= SERIES_MATCH_THRESHOLD:
            candidates.append(
                SeriesCandidate(
                    record.series_id, record.name, record.year_began, round(score, 3)
                )
            )
    candidates.sort(key=lambda candidate: candidate.series_id)
    return tuple(candidates)


def edition_siblings(
    by_number: dict[str, tuple[IssueRecord, ...]], wanted: str
) -> tuple[str, ...]:
    """GCD numbers that are the wanted number plus an edition tag, e.g.
    "42 [44-Pages]" for "42"."""
    prefix = f"{wanted} ["
    return tuple(sorted({number for number in by_number if number.startswith(prefix)}))


def corroborating_elsewhere(
    conn: psycopg.Connection,
    wanted: str,
    series_name: str,
    cover_date: str | None,
    store_date: str | None,
    exclude_series: set[int],
) -> list[tuple[int, int, str, str]]:
    """Same-numbered issues outside the volume's series whose dates corroborate
    and whose series name is still plausibly the same work."""
    with conn.cursor() as cur:
        cur.execute(
            "select i.id, i.series_id, i.number, i.key_date, i.on_sale_date, s.name "
            "from gcd.gcd_issue i join gcd.gcd_series s on s.id = i.series_id "
            "where i.variant_of_id is null and i.deleted = 0 "
            "and lower(btrim(i.number)) = %s",
            (wanted,),
        )
        rows = cur.fetchall()
    wanted_words = series_words(series_name)
    found = []
    for issue_id, series_id, number, key_date, on_sale_date, other_name in rows:
        if series_id in exclude_series:
            continue
        if jaccard(wanted_words, series_words(other_name)) < EXTENDED_NAME_THRESHOLD:
            continue
        cover = cover_corroborates(cover_date, key_date)
        store = store_corroborates(store_date, on_sale_date)
        if cover is True or store is True:
            found.append((issue_id, series_id, other_name, number))
    return found


def series_issue_index(
    conn: psycopg.Connection, series_ids: tuple[int, ...]
) -> dict[int, list[IssueRecord]]:
    if not series_ids:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            "select id, series_id, number, key_date, on_sale_date "
            "from gcd.gcd_issue "
            "where series_id = any(%s) and variant_of_id is null and deleted = 0",
            (list(series_ids),),
        )
        rows = cur.fetchall()
    index: dict[int, list[IssueRecord]] = {}
    for row in rows:
        index.setdefault(row[1], []).append(IssueRecord(*row))
    return index


def build_volume_evidence(
    rows: list[ShelfIssue],
    candidates: tuple[SeriesCandidate, ...],
    index: dict[int, list[IssueRecord]],
) -> list[SeriesEvidence]:
    evidence = []
    for candidate in candidates:
        by_number: dict[str, list[IssueRecord]] = {}
        for record in index.get(candidate.series_id, ()):
            by_number.setdefault(normalise_issue_number(record.number), []).append(
                record
            )
        overlap_rows = cover_hits = store_hits = 0
        for row in rows:
            issues = by_number.get(normalise_issue_number(row.issue_number))
            if not issues:
                continue
            overlap_rows += 1
            if any(
                cover_corroborates(_iso(row.cover_date), issue.key_date)
                for issue in issues
            ):
                cover_hits += 1
            if any(
                store_corroborates(_iso(row.store_date), issue.on_sale_date)
                for issue in issues
            ):
                store_hits += 1
        evidence.append(
            SeriesEvidence(
                candidate=candidate,
                volume_rows=len(rows),
                overlap_rows=overlap_rows,
                cover_hits=cover_hits,
                store_hits=store_hits,
                year_gap=candidate.year_began - rows[0].volume_start_year,
            )
        )
    return evidence


def pick_series_by_evidence(evidence: list[SeriesEvidence]) -> SeriesEvidence | None:
    """Choose one series only when the volume's own issues agree with it and no
    other candidate is equally supported. Otherwise stay undecided."""
    eligible = [
        item
        for item in evidence
        if item.overlap_rows >= 1
        and item.overlap_rows / item.volume_rows >= MIN_OVERLAP_FRACTION
        and item.cover_hits >= 1
        and item.cover_hits / item.overlap_rows >= MIN_DATE_HIT_FRACTION
    ]
    if not eligible:
        return None
    eligible.sort(
        key=lambda item: (
            item.cover_hits,
            item.store_hits,
            item.overlap_rows,
            -abs(item.year_gap),
            -item.candidate.series_id,
        ),
        reverse=True,
    )
    best = eligible[0]
    if len(eligible) > 1:
        runner = eligible[1]
        if (best.cover_hits, best.store_hits, best.overlap_rows) == (
            runner.cover_hits,
            runner.store_hits,
            runner.overlap_rows,
        ):
            return None
    return best


def resolve_volume(
    conn: psycopg.Connection,
    grouped: dict[str, list[IndexedSeries]],
    by_id: dict[int, SeriesRecord],
    rows: list[ShelfIssue],
    seeds: ManualSeeds,
) -> ResolvedVolume:
    row = rows[0]
    manual = seeds.volumes.get(row.volume_id)
    if manual is not None:
        record = by_id.get(manual.gcd_series_id)
        if record is None:
            raise RuntimeError(
                f"manual seed maps CV volume {row.volume_id} to missing GCD series "
                f"{manual.gcd_series_id}"
            )
        candidate = SeriesCandidate(
            record.series_id,
            record.name,
            record.year_began,
            round(jaccard(series_words(row.volume_name), series_words(record.name)), 3),
        )
        return ResolvedVolume((candidate,), "manual", manual.note)

    exact = find_series_candidates(
        grouped, row.publisher, row.volume_name, row.volume_start_year
    )
    if exact:
        return ResolvedVolume(exact, "year")

    extended = find_extended_candidates(
        grouped, row.publisher, row.volume_name, row.volume_start_year
    )
    if not extended:
        return ResolvedVolume((), "none")
    index = series_issue_index(
        conn, tuple(candidate.series_id for candidate in extended)
    )
    picked = pick_series_by_evidence(build_volume_evidence(rows, extended, index))
    if picked is None:
        return ResolvedVolume((), "none")
    notes = (
        f"year_gap={picked.year_gap:+d} overlap={picked.overlap_rows}/{picked.volume_rows} "
        f"cover={picked.cover_hits}/{picked.overlap_rows}"
    )
    return ResolvedVolume((picked.candidate,), "extended", notes)


@dataclass(frozen=True, slots=True)
class SeriesNumbers:
    by_number: dict[str, tuple[IssueRecord, ...]]
    records: tuple[IssueRecord, ...]


@dataclass(frozen=True, slots=True)
class NumberLookup:
    issues: tuple[IssueRecord, ...]
    ambiguous: bool
    rule: str | None


def load_series_numbers(
    conn: psycopg.Connection, series_id: int, cache: dict[int, SeriesNumbers]
) -> SeriesNumbers:
    cached = cache.get(series_id)
    if cached is not None:
        return cached
    with conn.cursor() as cur:
        cur.execute(
            "select id, series_id, number, key_date, on_sale_date "
            "from gcd.gcd_issue "
            "where series_id = %s and variant_of_id is null and deleted = 0",
            (series_id,),
        )
        records = tuple(IssueRecord(*row) for row in cur.fetchall())
    grouped: dict[str, list[IssueRecord]] = {}
    for record in records:
        grouped.setdefault(normalise_issue_number(record.number), []).append(record)
    series = SeriesNumbers(
        by_number={key: tuple(value) for key, value in grouped.items()},
        records=records,
    )
    cache[series_id] = series
    return series


def _number_rule(raw: str, wanted: str, unnumbered: bool = False) -> str | None:
    if unnumbered:
        return "unnumbered"
    if simple_issue_number(raw) == wanted:
        return None
    return "thousands" if "," in raw else "legacy"


def find_number_matches(indexes: dict[int, SeriesNumbers], number: str) -> NumberLookup:
    """Match a normalised number, refusing any series where it is ambiguous.

    Two non-variant issues in one series normalising to the same number make
    that number unusable in that series. An unnumbered single-issue series
    stands in for CV issue 1 only through the explicit "unnumbered" rule.
    """
    wanted = normalise_issue_number(number)
    matches: list[IssueRecord] = []
    for series_id in sorted(indexes):
        found = indexes[series_id].by_number.get(wanted, ())
        if len(found) > 1:
            return NumberLookup((), True, None)
        matches.extend(found)
    if matches:
        return NumberLookup(
            tuple(matches), False, _number_rule(matches[0].number, wanted)
        )
    if wanted == "1":
        unnumbered = [
            series.records[0]
            for series in indexes.values()
            if len(series.records) == 1
            and normalise_issue_number(series.records[0].number) == "[nn]"
        ]
        if len(unnumbered) == 1:
            return NumberLookup((unnumbered[0],), False, "unnumbered")
    return NumberLookup((), False, None)


def fetch_issue(conn: psycopg.Connection, issue_id: int) -> IssueRecord | None:
    with conn.cursor() as cur:
        cur.execute(
            "select id, series_id, number, key_date, on_sale_date "
            "from gcd.gcd_issue where id = %s",
            (issue_id,),
        )
        row = cur.fetchone()
    return IssueRecord(*row) if row else None


def writer_names(conn: psycopg.Connection, issue_ids: list[int]) -> dict[int, set[str]]:
    """GCD files writers under the 'script' credit type."""
    result: dict[int, set[str]] = {}
    if not issue_ids:
        return result
    with conn.cursor() as cur:
        cur.execute(
            "select ic.issue_id, cnd.name "
            "from gcd.gcd_issue_credit ic "
            "join gcd.gcd_credit_type ct on ct.id = ic.credit_type_id "
            "join gcd.gcd_creator_name_detail cnd on cnd.id = ic.creator_id "
            "where ic.issue_id = any(%s) and ct.name = 'script'",
            (issue_ids,),
        )
        for issue_id, name in cur.fetchall():
            result.setdefault(issue_id, set()).add(normalise_person(name))
    return result


def _choose_issue(
    row: ShelfIssue, issues: list[IssueRecord]
) -> tuple[IssueRecord | None, str]:
    if len(issues) == 1:
        return issues[0], "number"
    cover_ok = [
        issue
        for issue in issues
        if cover_corroborates(_iso(row.cover_date), issue.key_date)
    ]
    if len(cover_ok) == 1:
        return cover_ok[0], "cover"
    store_ok = [
        issue
        for issue in issues
        if store_corroborates(_iso(row.store_date), issue.on_sale_date)
    ]
    if len(store_ok) == 1:
        return store_ok[0], "store"
    return None, "ambiguous"


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def match(
    conn: psycopg.Connection, shelf: list[ShelfIssue], seeds: ManualSeeds
) -> MatchRun:
    series = load_series(conn)
    grouped = group_by_publisher(series)
    by_id = series_by_id(series)
    rows_by_volume: dict[int, list[ShelfIssue]] = {}
    for row in shelf:
        rows_by_volume.setdefault(row.volume_id, []).append(row)
    resolved_volumes = {
        volume_id: resolve_volume(conn, grouped, by_id, volume_rows, seeds)
        for volume_id, volume_rows in rows_by_volume.items()
    }
    number_cache: dict[int, SeriesNumbers] = {}
    decisions: list[Decision] = []

    for row in shelf:
        if row.issue_id in seeds.issues:
            seed = seeds.issues[row.issue_id]
            issue = fetch_issue(conn, seed.gcd_issue_id)
            if issue is None:
                raise RuntimeError(
                    f"manual seed maps CV issue {row.issue_id} to missing GCD issue {seed.gcd_issue_id}"
                )
            if seed.gcd_series_id is not None and seed.gcd_series_id != issue.series_id:
                raise RuntimeError(
                    f"manual seed for CV issue {row.issue_id} says series {seed.gcd_series_id} "
                    f"but GCD issue {issue.issue_id} is in series {issue.series_id}"
                )
            decisions.append(
                Decision(
                    cv_issue_id=row.issue_id,
                    cv_volume_id=row.volume_id,
                    outcome=OUTCOME_MATCHED,
                    gcd_issue_id=issue.issue_id,
                    gcd_series_id=issue.series_id,
                    manual=True,
                    resolved_by="manual",
                    notes=seed.note,
                )
            )
            continue

        resolved = resolved_volumes[row.volume_id]
        candidates = resolved.candidates
        manual_series = resolved.resolution == "manual"

        if not candidates:
            collections = find_collection_candidates(
                grouped, row.publisher, row.volume_name, row.volume_start_year
            )
            if collections:
                note = "GCD has only a collected edition: series " + ", ".join(
                    str(candidate.series_id) for candidate in collections
                )
            else:
                note = (
                    f"no GCD series for {row.volume_name!r} ({row.volume_start_year})"
                )
            decisions.append(
                Decision(
                    cv_issue_id=row.issue_id,
                    cv_volume_id=row.volume_id,
                    outcome=OUTCOME_NO_SERIES,
                    reason=REASON_NOT_IN_GCD,
                    notes=note,
                )
            )
            continue

        indexes = {
            candidate.series_id: load_series_numbers(
                conn, candidate.series_id, number_cache
            )
            for candidate in candidates
        }
        issues = find_number_matches(indexes, row.issue_number)
        chosen, resolved_by = _choose_issue(row, list(issues.issues))
        if chosen is None:
            if issues.ambiguous:
                outcome, reason = OUTCOME_AMBIGUOUS, REASON_AMBIGUOUS
                note = (
                    f"number {row.issue_number!r} is ambiguous in a candidate series "
                    "after normalisation"
                )
            elif issues.issues:
                outcome, reason = OUTCOME_AMBIGUOUS, REASON_AMBIGUOUS
                note = f"{len(issues.issues)} GCD issues match; dates did not separate them"
            else:
                wanted = normalise_issue_number(row.issue_number)
                siblings = [
                    (series_id, number)
                    for series_id, series in indexes.items()
                    for number in edition_siblings(series.by_number, wanted)
                ]
                elsewhere = (
                    []
                    if siblings
                    else corroborating_elsewhere(
                        conn,
                        wanted,
                        row.volume_name,
                        _iso(row.cover_date),
                        _iso(row.store_date),
                        {candidate.series_id for candidate in candidates},
                    )
                )
                if siblings:
                    outcome, reason = OUTCOME_AMBIGUOUS, REASON_AMBIGUOUS
                    note = "edition-tagged siblings: " + ", ".join(
                        f"{series_id}:{number}" for series_id, number in siblings
                    )
                elif elsewhere:
                    outcome, reason = OUTCOME_AMBIGUOUS, REASON_AMBIGUOUS
                    note = "present elsewhere: " + "; ".join(
                        f"GCD issue {issue_id} in series {series_id} {name!r}"
                        for issue_id, series_id, name, _ in elsewhere
                    )
                else:
                    outcome, reason = OUTCOME_NO_ISSUE, REASON_NOT_IN_GCD
                    note = (
                        f"no GCD issue numbered {row.issue_number!r} in series "
                        f"{[c.series_id for c in candidates]}"
                    )
            decisions.append(
                Decision(
                    cv_issue_id=row.issue_id,
                    cv_volume_id=row.volume_id,
                    outcome=outcome,
                    reason=reason,
                    resolved_by=resolved_by,
                    notes=note,
                )
            )
            continue

        cover = cover_corroborates(_iso(row.cover_date), chosen.key_date)
        store = store_corroborates(_iso(row.store_date), chosen.on_sale_date)
        needs_evidence = issues.rule is not None or resolved.resolution == "extended"
        if needs_evidence and not (cover is True or store is True):
            decisions.append(
                Decision(
                    cv_issue_id=row.issue_id,
                    cv_volume_id=row.volume_id,
                    outcome=OUTCOME_AMBIGUOUS,
                    resolved_by="evidence",
                    number_rule=issues.rule,
                    reason=REASON_AMBIGUOUS,
                    notes=(
                        f"number_rule={issues.rule or 'exact'} "
                        f"volume={resolved.resolution}; no corroborating date"
                    ),
                )
            )
            continue

        candidate = next(c for c in candidates if c.series_id == chosen.series_id)
        decisions.append(
            Decision(
                cv_issue_id=row.issue_id,
                cv_volume_id=row.volume_id,
                outcome=OUTCOME_MATCHED,
                gcd_issue_id=chosen.issue_id,
                gcd_series_id=chosen.series_id,
                name_score=candidate.name_score,
                cover=cover,
                store=store,
                manual_series=manual_series,
                volume_extended=resolved.resolution == "extended",
                number_rule=issues.rule,
                resolved_by=resolved_by,
                notes=resolved.notes if manual_series else "",
            )
        )

    for decision in decisions:
        if decision.outcome != OUTCOME_MATCHED and decision.reason is None:
            raise RuntimeError(
                f"unmatched decision for CV issue {decision.cv_issue_id} has no reason"
            )

    gcd_writers = writer_names(
        conn,
        [
            d.gcd_issue_id
            for d in decisions
            if d.outcome == OUTCOME_MATCHED and d.gcd_issue_id
        ],
    )
    shelf_writers = {
        row.issue_id: {normalise_person(writer) for writer in row.writers}
        for row in shelf
    }
    for decision in decisions:
        if decision.outcome != OUTCOME_MATCHED or decision.gcd_issue_id is None:
            continue
        gcd = gcd_writers.get(decision.gcd_issue_id, set())
        local = shelf_writers.get(decision.cv_issue_id, set())
        decision.writer_overlap = bool(gcd and local and gcd & local)
        decision.notes = _notes(decision, gcd, local)

    volumes = _volume_decisions(resolved_volumes)
    for decision in decisions:
        if decision.gcd_issue_id is not None:
            decision.method = _method(decision)
            decision.confidence = _confidence(decision)
    counts = Counter(volume.resolution for volume in resolved_volumes.values())
    return MatchRun(decisions, volumes, dict(sorted(counts.items())))


def _method(decision: Decision) -> str:
    if decision.manual or decision.manual_series:
        return "manual"
    return "exact" if decision.name_score >= 1.0 else "fuzzy"


def _confidence(decision: Decision) -> float:
    if decision.manual:
        return 1.0
    value = 0.90
    value += 0.05 if decision.name_score >= 1.0 else 0.02
    if decision.cover is True:
        value += 0.02
    if decision.store is True:
        value += 0.02
    if decision.cover is False or decision.store is False:
        value -= 0.05
    if decision.writer_overlap:
        value += 0.01
    if decision.resolved_by in {"cover", "store"}:
        value -= 0.03
    if decision.volume_extended:
        value -= 0.02
    if decision.manual_series:
        value = max(value, 0.99)
    return round(max(0.5, min(value, 0.99)), 3)


def _notes(decision: Decision, gcd_writers: set[str], local_writers: set[str]) -> str:
    parts = [
        f"series={decision.gcd_series_id}",
        f"name={decision.name_score:.3f}",
        f"cover={_signal(decision.cover)}",
        f"store={_signal(decision.store)}",
        f"writers={len(gcd_writers & local_writers)}/{len(local_writers)}",
        f"resolved_by={decision.resolved_by}",
    ]
    if decision.volume_extended:
        parts.append("volume=extended")
    if decision.number_rule:
        parts.append(f"number={decision.number_rule}")
    if decision.notes:
        parts.append(decision.notes)
    return " ".join(parts)


def _signal(value: bool | None) -> str:
    return "na" if value is None else ("ok" if value else "no")


def _volume_decisions(resolved: dict[int, ResolvedVolume]) -> list[VolumeDecision]:
    decisions: list[VolumeDecision] = []
    for volume_id, volume in sorted(resolved.items()):
        if len(volume.candidates) != 1:
            continue
        candidate = volume.candidates[0]
        if volume.resolution == "manual":
            decisions.append(
                VolumeDecision(
                    volume_id, candidate.series_id, "manual", 1.0, volume.notes
                )
            )
        elif volume.resolution == "extended":
            decisions.append(
                VolumeDecision(
                    volume_id,
                    candidate.series_id,
                    "fuzzy",
                    0.90,
                    f"name={candidate.name_score:.3f} {volume.notes}",
                )
            )
        else:
            decisions.append(
                VolumeDecision(
                    volume_id,
                    candidate.series_id,
                    "exact" if candidate.name_score >= 1.0 else "fuzzy",
                    0.95 if candidate.name_score >= 1.0 else 0.92,
                    f"name={candidate.name_score:.3f} year={candidate.year_began}",
                )
            )
    return decisions


def write_crosswalk(
    conn: psycopg.Connection, run: MatchRun, seeds: ManualSeeds
) -> None:
    with conn.transaction(), conn.cursor() as cur:
        # (the shelf counts are rebuilt at the end of this transaction: D53's
        # `character_stats` reads `issue_crosswalk`, and every `owned_issues` moved)
        cur.execute("delete from issue_crosswalk where method <> 'manual'")
        cur.execute("delete from volume_crosswalk where method <> 'manual'")
        cur.execute("delete from issue_unmatched")
        for seed in seeds.issues.values():
            cur.execute(
                "insert into issue_crosswalk "
                "(cv_issue_id, gcd_issue_id, method, confidence, notes) "
                "values (%s, %s, 'manual', 1.0, %s) "
                "on conflict (cv_issue_id) do update set "
                "gcd_issue_id = excluded.gcd_issue_id, method = 'manual', "
                "confidence = 1.0, notes = excluded.notes, orphaned_at = null",
                (seed.cv_issue_id, seed.gcd_issue_id, seed.note),
            )
        for seed in seeds.volumes.values():
            cur.execute(
                "insert into volume_crosswalk "
                "(cv_volume_id, gcd_series_id, method, confidence, notes) "
                "values (%s, %s, 'manual', 1.0, %s) "
                "on conflict (cv_volume_id, gcd_series_id) do update set "
                "method = 'manual', confidence = 1.0, notes = excluded.notes, "
                "orphaned_at = null",
                (seed.cv_volume_id, seed.gcd_series_id, seed.note),
            )
        for decision in run.decisions:
            if decision.outcome != OUTCOME_MATCHED or decision.manual:
                continue
            cur.execute(
                "insert into issue_crosswalk "
                "(cv_issue_id, gcd_issue_id, method, confidence, notes) "
                "values (%s, %s, %s, %s, %s) "
                "on conflict (cv_issue_id) do nothing",
                (
                    decision.cv_issue_id,
                    decision.gcd_issue_id,
                    decision.method,
                    decision.confidence,
                    decision.notes,
                ),
            )
        for decision in run.decisions:
            if decision.outcome == OUTCOME_MATCHED:
                continue
            cur.execute(
                "insert into issue_unmatched (cv_issue_id, reason, notes) "
                "values (%s, %s, %s) "
                "on conflict (cv_issue_id) do update set "
                "reason = excluded.reason, notes = excluded.notes",
                (decision.cv_issue_id, decision.reason, decision.notes),
            )
        for volume in run.volumes:
            cur.execute(
                "insert into volume_crosswalk "
                "(cv_volume_id, gcd_series_id, method, confidence, notes) "
                "values (%s, %s, %s, %s, %s) "
                "on conflict (cv_volume_id, gcd_series_id) do nothing",
                (
                    volume.cv_volume_id,
                    volume.gcd_series_id,
                    volume.method,
                    volume.confidence,
                    volume.notes,
                ),
            )
        # D53: the crosswalk *is* the shelf, and `character_stats.owned_issues` is
        # derived from it. Rebuilt here, in the same transaction, so a matching run
        # cannot leave a character claiming an issue the shelf no longer holds.
        character_stats.recompute(conn, dry_run=False, measure=False)


def summarise(run: MatchRun) -> dict[str, object]:
    outcomes = Counter(d.outcome for d in run.decisions)
    methods = Counter(d.method for d in run.decisions if d.method)
    reasons = Counter(d.reason for d in run.decisions if d.reason)
    return {
        "shelf_rows": len(run.decisions),
        "matched": outcomes[OUTCOME_MATCHED],
        "ambiguous": outcomes[OUTCOME_AMBIGUOUS],
        "no_series": outcomes[OUTCOME_NO_SERIES],
        "no_issue": outcomes[OUTCOME_NO_ISSUE],
        "methods": dict(sorted(methods.items())),
        "unmatched_reasons": dict(sorted(reasons.items())),
        "volume_rows": len(run.volumes),
        "volume_resolutions": run.resolution_counts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the baseline matcher.")
    parser.add_argument(
        "--shelf",
        type=Path,
        default=ROOT / "data" / "derived" / "shelf.jsonl",
        help="normalised shelf JSON Lines from the M1 adapter",
    )
    parser.add_argument(
        "--seeds",
        type=Path,
        default=ROOT / "seeds" / "manual_crosswalk.csv",
        help="manual crosswalk seeds",
    )
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    shelf = list(read_shelf_jsonl(args.shelf))
    seeds = load_manual_seeds(args.seeds)
    with psycopg.connect(url) as conn:
        run = match(conn, shelf, seeds)
        write_crosswalk(conn, run, seeds)
    print(json.dumps(summarise(run)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
