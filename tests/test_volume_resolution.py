from __future__ import annotations

from longbox.matching.baseline import (
    IndexedSeries,
    SeriesCandidate,
    SeriesEvidence,
    SeriesRecord,
    find_extended_candidates,
    group_by_publisher,
    pick_series_by_evidence,
)
from longbox.matching.normalise import normalise_publisher, series_words


def indexed(
    series_id: int, name: str, year: int, fmt: str = "ongoing series"
) -> IndexedSeries:
    record = SeriesRecord(series_id, name, year, "DC", fmt)
    return IndexedSeries(
        record=record,
        publisher_key=normalise_publisher(record.publisher),
        words=series_words(record.name),
    )


def evidence(
    series_id: int,
    cover_hits: int,
    overlap_rows: int,
    volume_rows: int,
    store_hits: int = 0,
    year_gap: int = 0,
) -> SeriesEvidence:
    return SeriesEvidence(
        candidate=SeriesCandidate(series_id, "Detective Comics", 2000 + year_gap, 1.0),
        volume_rows=volume_rows,
        overlap_rows=overlap_rows,
        cover_hits=cover_hits,
        store_hits=store_hits,
        year_gap=year_gap,
    )


def test_continuation_and_one_year_gap_are_candidates() -> None:
    grouped = group_by_publisher(
        [
            indexed(1, "Detective Comics", 2011),
            indexed(2, "Detective Comics", 2016, fmt="collected edition"),
            indexed(3, "Detective Comics", 1937),
            indexed(4, "Detective Comics", 2017),
        ]
    )
    ids = [
        candidate.series_id
        for candidate in find_extended_candidates(
            grouped, "DC Comics", "Detective Comics", 2016
        )
    ]
    assert ids == [1, 4]


def test_more_date_evidence_wins() -> None:
    picked = pick_series_by_evidence(
        [
            evidence(1, cover_hits=5, overlap_rows=6, volume_rows=6),
            evidence(2, cover_hits=0, overlap_rows=6, volume_rows=6),
        ]
    )
    assert picked is not None
    assert picked.candidate.series_id == 1


def test_weak_overlap_is_rejected() -> None:
    assert pick_series_by_evidence([evidence(1, 4, 1, 10)]) is None


def test_weak_date_support_is_rejected() -> None:
    assert pick_series_by_evidence([evidence(1, 1, 6, 6)]) is None


def test_equal_support_stays_undecided() -> None:
    assert (
        pick_series_by_evidence(
            [
                evidence(1, cover_hits=5, overlap_rows=6, volume_rows=6),
                evidence(2, cover_hits=5, overlap_rows=6, volume_rows=6),
            ]
        )
        is None
    )
