"""D14's one pure rule: which short line an issue page prints."""

from __future__ import annotations

from longbox.api.issues import SUMMARY_LIMIT, issue_summary


def test_the_deck_wins_over_the_description() -> None:
    assert issue_summary("A deck.", "<p>A long description.</p>") == "A deck."


def test_a_description_keeps_its_words_and_loses_its_markup() -> None:
    summary = issue_summary(None, "<p>Rain &amp; <b>fog</b> over<br />Gotham.</p>")
    assert summary == "Rain & fog over Gotham."
    assert "<" not in summary and "&amp;" not in summary


def test_no_copy_is_none_not_empty() -> None:
    assert issue_summary(None, None) is None
    assert issue_summary("", "") is None
    assert issue_summary("   ", "  <p> </p> ") is None


def test_a_long_description_is_cut_at_a_word_and_marks_the_cut() -> None:
    text = "<p>" + ("word " * 200) + "</p>"
    summary = issue_summary(None, text)
    assert summary is not None
    assert len(summary) <= SUMMARY_LIMIT + 1  # the ellipsis is one character
    assert summary.endswith("…")
    assert not summary.rstrip("…").endswith(" ")


def test_a_description_at_the_limit_is_kept_whole() -> None:
    exact = "a" * SUMMARY_LIMIT
    assert issue_summary(None, exact) == exact
    assert issue_summary(None, exact + "b") is not None
    assert issue_summary(None, exact + "b") != exact + "b"
