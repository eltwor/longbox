from __future__ import annotations

from longbox.matching.baseline import (
    IndexedSeries,
    IssueRecord,
    SeriesRecord,
    edition_siblings,
    find_collection_candidates,
    group_by_publisher,
)
from longbox.matching.normalise import normalise_publisher, series_words


def series(series_id: int, name: str, year: int, fmt: str) -> IndexedSeries:
    record = SeriesRecord(series_id, name, year, "DC", fmt)
    return IndexedSeries(
        record=record,
        publisher_key=normalise_publisher(record.publisher),
        words=series_words(record.name),
    )


def issue(number: str) -> IssueRecord:
    return IssueRecord(1, 1, number, "", "")


def test_edition_siblings_find_the_tagged_numbers() -> None:
    by_number = {
        "42 [44-pages]": (issue("42 [44-Pages]"),),
        "42 [36-pages]": (issue("42 [36-Pages]"),),
        "41": (issue("41"),),
    }
    assert edition_siblings(by_number, "42") == (
        "42 [36-pages]",
        "42 [44-pages]",
    )
    assert edition_siblings(by_number, "41") == ()


def test_collection_candidates_explain_a_missing_single_issue() -> None:
    grouped = group_by_publisher(
        [
            series(225545, "Catwoman", 2025, "collected edition"),
            series(230000, "Catwoman", 2025, "ongoing series"),
            series(230001, "Catwoman", 2018, "collected edition"),
        ]
    )
    found = find_collection_candidates(grouped, "DC Comics", "Catwoman", 2025)
    assert [candidate.series_id for candidate in found] == [225545]
