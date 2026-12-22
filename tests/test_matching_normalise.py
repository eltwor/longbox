from __future__ import annotations

import pytest
from longbox.matching.normalise import (
    cover_corroborates,
    jaccard,
    normalise_issue_number,
    normalise_publisher,
    normalise_series_name,
    series_words,
    store_corroborates,
)


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("Batman: Failsafe", "Batman Failsafe", 1.0),
        ("Batman and Robin", "Batman & Robin", 1.0),
        ("Batman", "Batman and Robin", 1 / 3),
        ("Batman", "Batman: Failsafe", 0.5),
        ("The Batman", "Batman", 1.0),
        ("Batman Vol. 2", "Batman", 1.0),
        ("Batman Volume 3", "Batman", 1.0),
        ("World's Finest", "Worlds Finest", 1.0),
        ("Batman/Superman", "Batman Superman", 1.0),
    ],
)
def test_series_word_scores_follow_the_spec_table(
    left: str, right: str, expected: float
) -> None:
    assert jaccard(series_words(left), series_words(right)) == pytest.approx(expected)


def test_bare_title_is_not_contained_in_a_longer_one() -> None:
    assert normalise_series_name("Batman") == "batman"
    score = jaccard(series_words("Batman"), series_words("Batman and Robin"))
    assert score < 0.8


def test_issue_numbers_are_normalised_strings_not_numbers() -> None:
    assert normalise_issue_number("23.10") != normalise_issue_number("23.1")
    assert normalise_issue_number("616A") == normalise_issue_number("616a")
    assert normalise_issue_number(" 1 ") == "1"


def test_numeric_legacy_suffix_and_thousands_are_dropped() -> None:
    assert normalise_issue_number("163 (928)") == "163"
    assert normalise_issue_number("19 (862)") == "19"
    assert normalise_issue_number("1,000,000") == "1000000"
    assert normalise_issue_number("1,000") == "1000"


def test_non_numeric_parentheticals_are_kept() -> None:
    assert normalise_issue_number("5 (I)") == "5 (i)"
    assert normalise_issue_number("5 (#14)") == "5 (#14)"
    assert normalise_issue_number("5 (B)") == "5 (b)"
    assert normalise_issue_number("5 (Archives)") == "5 (archives)"
    assert normalise_issue_number("[nn]") == "[nn]"


def test_bracketed_series_suffixes_do_not_count() -> None:
    assert normalise_series_name(
        "Divergence FCBD Special Edition [Free Comic Book Day]"
    ) == normalise_series_name("Divergence FCBD Special Edition")
    assert normalise_series_name("Action Comics [ashcan]") == normalise_series_name(
        "Action Comics"
    )


def test_publisher_names_agree_after_corporate_suffixes() -> None:
    assert normalise_publisher("DC Comics") == normalise_publisher("DC")
    assert normalise_publisher("Marvel Comics") == normalise_publisher("Marvel")
    assert normalise_publisher("DC France") != normalise_publisher("DC")
    assert normalise_publisher("DC; Wizard") != normalise_publisher("DC")


def test_cover_dates_compare_at_month_precision() -> None:
    assert cover_corroborates("2013-11-30", "2013-11-00") is True
    assert cover_corroborates("2013-12-31", "2013-11-00") is True
    assert cover_corroborates("2014-01-01", "2013-11-00") is False
    assert cover_corroborates("2013-11-30", None) is None
    assert cover_corroborates(None, "2013-11-00") is None
    assert cover_corroborates("2013-11-30", "2013-00-00") is None


def test_store_dates_compare_at_day_precision() -> None:
    assert store_corroborates("2013-09-04", "2013-09-07") is True
    assert store_corroborates("2013-09-04", "2013-09-08") is False
    assert store_corroborates("2013-09-04", "") is None
    assert store_corroborates("", "2013-09-04") is None
    assert store_corroborates("2013-09-04", "2013-09") is None
    assert store_corroborates("2013-09-04", "2013") is None
