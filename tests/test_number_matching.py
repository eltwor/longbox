from __future__ import annotations

from longbox.matching.baseline import (
    IssueRecord,
    SeriesNumbers,
    find_number_matches,
)
from longbox.matching.normalise import normalise_issue_number


def series_numbers(*numbers: str) -> SeriesNumbers:
    records = tuple(
        IssueRecord(
            issue_id=100 + index,
            series_id=1,
            number=number,
            key_date="",
            on_sale_date="",
        )
        for index, number in enumerate(numbers)
    )
    grouped: dict[str, list[IssueRecord]] = {}
    for record in records:
        grouped.setdefault(normalise_issue_number(record.number), []).append(record)
    return SeriesNumbers(
        by_number={key: tuple(value) for key, value in grouped.items()},
        records=records,
    )


def test_legacy_suffix_matches_plain_number() -> None:
    lookup = find_number_matches({1: series_numbers("163 (928)")}, "163")
    assert lookup.rule == "legacy"
    assert lookup.ambiguous is False
    assert [issue.number for issue in lookup.issues] == ["163 (928)"]


def test_thousands_separator_matches_plain_number() -> None:
    lookup = find_number_matches({1: series_numbers("1,000,000")}, "1000000")
    assert lookup.rule == "thousands"
    assert [issue.number for issue in lookup.issues] == ["1,000,000"]


def test_two_issues_collapsing_to_one_number_are_ambiguous() -> None:
    lookup = find_number_matches({1: series_numbers("163", "163 (928)")}, "163")
    assert lookup.ambiguous is True
    assert lookup.issues == ()


def test_plain_match_reports_no_rule() -> None:
    lookup = find_number_matches({1: series_numbers("616a")}, "616A")
    assert lookup.rule is None
    assert len(lookup.issues) == 1


def test_unnumbered_sole_issue_stands_in_for_number_one() -> None:
    lookup = find_number_matches({1: series_numbers("[nn]")}, "1")
    assert lookup.rule == "unnumbered"
    assert [issue.number for issue in lookup.issues] == ["[nn]"]


def test_unnumbered_rule_needs_a_sole_issue() -> None:
    lookup = find_number_matches({1: series_numbers("[nn]", "2")}, "1")
    assert lookup.issues == ()
    assert lookup.rule is None


def test_unnumbered_rule_does_not_apply_to_other_numbers() -> None:
    lookup = find_number_matches({1: series_numbers("[nn]")}, "2")
    assert lookup.issues == ()
