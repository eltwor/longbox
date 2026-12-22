"""Normalisation and comparison primitives, following spec/DOMAIN.md.

Series names are compared as word sets (Jaccard), never by containment.
Issue numbers are compared as normalised strings and never parsed as numbers.
Cover dates compare at month precision, store dates at day precision, and the
two signals are never compared against each other.
"""

from __future__ import annotations

import re
from datetime import date

SERIES_MATCH_THRESHOLD = 0.8
EXTENDED_NAME_THRESHOLD = 0.5

_APOSTROPHES = re.compile(r"['\u2019]")
_BRACKETS = re.compile(r"\[[^\]]*\]")
_NON_WORD = re.compile(r"[^a-z0-9]+")
_TRAILING_VOLUME = re.compile(r"\s+(?:vol\.?|volume)\s+\d+$")
_LEGACY_SUFFIX = re.compile(r"\s*\(\d+\)\s*$")
_THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+")
_PUBLISHER_SUFFIXES = frozenset(
    {
        "comics",
        "publishing",
        "entertainment",
        "incorporated",
        "inc",
        "llc",
        "ltd",
        "limited",
    }
)


def normalise_series_name(name: str) -> str:
    """Lowercase, expand &, strip brackets and punctuation, drop 'the' and a
    trailing volume."""
    text = name.casefold().replace("&", " and ")
    text = _BRACKETS.sub(" ", text)
    text = _APOSTROPHES.sub("", text)
    text = _NON_WORD.sub(" ", text)
    text = " ".join(text.split())
    text = text.removeprefix("the ")
    text = _TRAILING_VOLUME.sub("", text)
    return text.strip()


def series_words(name: str) -> frozenset[str]:
    return frozenset(normalise_series_name(name).split())


def leading_word(name: str) -> str:
    """The first word a name says: the noun a title's drift usually keeps.

    "Robin II: The Joker's Wild!" leads with `robin`, which is what lets a series
    named "Robin II" be found when the rest of the title has been rewritten.
    """
    words = normalise_series_name(name).split()
    return words[0] if words else ""


def jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def simple_issue_number(number: str) -> str:
    """Whitespace and case only; no formatting rules applied."""
    return " ".join(number.split()).casefold()


def normalise_issue_number(number: str) -> str:
    """Compare as a string, never as a number.

    Drops a trailing all-digit legacy suffix ("163 (928)" -> "163") and the
    thousands separators of a self-contained number ("1,000,000" -> "1000000").
    Other parentheticals, such as "(I)" or "(#14)", are kept.
    """
    text = simple_issue_number(number)
    text = _LEGACY_SUFFIX.sub("", text).strip()
    if _THOUSANDS.fullmatch(text):
        text = text.replace(",", "")
    return text


def normalise_person(name: str) -> str:
    return " ".join(name.casefold().replace(".", " ").split())


#: D212: GCD writes an issue it has no printed number for in square brackets, and `[nn]`
#: is only the most common spelling. The dump also files one-shots and premiums as `[1]`,
#: `[2]`, `[Chromium Edition]` — 6,306 bracketed rows, 5,970 of them `[nn]`. A number GCD
#: could actually compare is never bracketed: `23.1` and `616a` are real numbers.
_BRACKETED_NUMBER = re.compile(r"^\s*\[")


def number_is_unnumbered(number: str | None) -> bool:
    """Does this GCD number say "printed no number"? `[nn]`, `[2]`, `[Chromium Edition]`."""
    return bool(_BRACKETED_NUMBER.match(number or ""))


def normalise_publisher(name: str) -> str:
    """Publisher names agree after dropping trailing corporate designators.

    ComicVine says "DC Comics", GCD says "DC"; the suffix carries no identity.
    """
    original = normalise_series_name(name)
    tokens = original.split()
    while tokens and tokens[-1] in _PUBLISHER_SUFFIXES:
        tokens.pop()
    return " ".join(tokens) or original


def month_of(value: str | None) -> tuple[int, int] | None:
    """Return (year, month) for a YYYY-MM-DD or YYYY-MM-00 value, else None."""
    if not value:
        return None
    parts = value.split("-")
    if len(parts) < 2:
        return None
    try:
        year, month = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if year < 1 or not 1 <= month <= 12:
        return None
    return year, month


def months_apart(left: tuple[int, int], right: tuple[int, int]) -> int:
    return abs((left[0] * 12 + left[1]) - (right[0] * 12 + right[1]))


def cover_corroborates(
    cv_cover_date: str | None, gcd_key_date: str | None
) -> bool | None:
    """Compare cover signals at month precision, ±1 month. Missing abstains."""
    left = month_of(cv_cover_date)
    right = month_of(gcd_key_date)
    if left is None or right is None:
        return None
    return months_apart(left, right) <= 1


def day_of(value: str | None) -> date | None:
    """Return a real date only for a full YYYY-MM-DD value."""
    if not value or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def store_corroborates(
    cv_store_date: str | None, gcd_on_sale_date: str | None
) -> bool | None:
    """Compare store signals at day precision, ±3 days. Missing or partial abstains."""
    left = day_of(cv_store_date)
    right = day_of(gcd_on_sale_date)
    if left is None or right is None:
        return None
    return abs((left - right).days) <= 3
