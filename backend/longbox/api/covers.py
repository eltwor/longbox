"""The picture a volume, a book or a character shows, in the owner's settled order.

The pasted URL wins, then the catalogue's, then the first issue's; writes live here."""

from __future__ import annotations

from urllib.parse import urlparse

import psycopg
from pydantic import BaseModel

#: Longest URL a row will hold. A data URL pasted by mistake is megabytes; this
#: refuses it with a sentence rather than storing it and timing out a card.
MAX_URL = 2048

#: What "the first issue" means, in SQL, wherever a cover is taken from one. Reads
#: the numeric-aware key the issue lists use, so `#2` precedes `#10` and a cover
#: taken from "the first issue" is the issue the page prints first.
FIRST_ISSUE_ORDER = """
    case when i.issue_number ~ '^[0-9]' then 0 else 1 end,
    nullif(substring(i.issue_number from '^[0-9]+'), '')::numeric,
    lower(i.issue_number),
    i.cv_issue_id
"""

ALLOWED_SCHEMES = ("http", "https")


class CoverState(BaseModel):
    """What the owner has set, which is the only part of a cover that is stored."""

    canonical_series_id: int
    cover_url: str | None
    #: `custom` when a row holds a URL, `none` when the sources decide.
    source: str


class CoverWrite(BaseModel):
    """The whole field: a URL sets the cover, `null` (or a blank) clears it."""

    cover_url: str | None = None


def clean_cover_url(value: str) -> str:
    """The URL as it will be stored, or `ValueError` saying what is wrong.

    Plain English, because the message is shown beside the field: a reader who
    pastes a page address should be told it is not an image address, not handed a
    regular expression.
    """
    url = value.strip()
    if not url:
        raise ValueError("paste an image address, not an empty field")
    if len(url) > MAX_URL:
        raise ValueError("that address is too long to be a cover")
    parsed = urlparse(url)
    if parsed.scheme not in ALLOWED_SCHEMES:
        raise ValueError("a cover address starts with http:// or https://")
    if not parsed.netloc:
        raise ValueError("that address has no site in it")
    return url


def cover_state(conn: psycopg.Connection, series_id: int) -> CoverState:
    with conn.cursor() as cur:
        cur.execute(
            "select cover_url from user_series_cover where canonical_series_id = %s",
            (series_id,),
        )
        row = cur.fetchone()
    return CoverState(
        canonical_series_id=series_id,
        cover_url=row[0] if row is not None else None,
        source="custom" if row is not None else "none",
    )


def store_cover(conn: psycopg.Connection, series_id: int, url: str) -> CoverState:
    """Set the owner's cover. Re-setting it keeps the row and moves the timestamp."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into user_series_cover (canonical_series_id, cover_url) "
            "values (%s, %s) "
            "on conflict (canonical_series_id) do update "
            "set cover_url = excluded.cover_url, updated_at = now()",
            (series_id, url),
        )
    return CoverState(
        canonical_series_id=series_id, cover_url=url, source="custom"
    )


def clear_cover(conn: psycopg.Connection, series_id: int) -> CoverState:
    """Hand the volume back to the sources: the row goes, nothing is nulled."""
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_series_cover where canonical_series_id = %s",
            (series_id,),
        )
    return CoverState(canonical_series_id=series_id, cover_url=None, source="none")


class EditionCoverState(BaseModel):
    """What the owner has set on a book (D37). Same three fields, one book."""

    canonical_edition_id: int
    cover_url: str | None
    source: str


def edition_cover_state(conn: psycopg.Connection, edition_id: int) -> EditionCoverState:
    with conn.cursor() as cur:
        cur.execute(
            "select cover_url from edition_cover where canonical_edition_id = %s",
            (edition_id,),
        )
        row = cur.fetchone()
    return EditionCoverState(
        canonical_edition_id=edition_id,
        cover_url=row[0] if row is not None else None,
        source="custom" if row is not None else "none",
    )


def store_edition_cover(
    conn: psycopg.Connection, edition_id: int, url: str
) -> EditionCoverState:
    """Set the book's cover. Re-setting keeps the row and moves the timestamp."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into edition_cover (canonical_edition_id, cover_url) "
            "values (%s, %s) "
            "on conflict (canonical_edition_id) do update "
            "set cover_url = excluded.cover_url, updated_at = now()",
            (edition_id, url),
        )
    return EditionCoverState(
        canonical_edition_id=edition_id, cover_url=url, source="custom"
    )


def clear_edition_cover(
    conn: psycopg.Connection, edition_id: int
) -> EditionCoverState:
    """Hand the book back to its first issue: the row goes, nothing is nulled."""
    with conn.cursor() as cur:
        cur.execute(
            "delete from edition_cover where canonical_edition_id = %s",
            (edition_id,),
        )
    return EditionCoverState(
        canonical_edition_id=edition_id, cover_url=None, source="none"
    )


class CharacterCoverState(BaseModel):
    """What the owner has set on a person (D47). Same three fields, one character."""

    canonical_character_id: int
    cover_url: str | None
    source: str


def character_cover_state(
    conn: psycopg.Connection, character_id: int
) -> CharacterCoverState:
    with conn.cursor() as cur:
        cur.execute(
            "select cover_url from character_cover where canonical_character_id = %s",
            (character_id,),
        )
        row = cur.fetchone()
    return CharacterCoverState(
        canonical_character_id=character_id,
        cover_url=row[0] if row is not None else None,
        source="custom" if row is not None else "none",
    )


def store_character_cover(
    conn: psycopg.Connection, character_id: int, url: str
) -> CharacterCoverState:
    """Set a person's portrait. Re-setting keeps the row and moves the timestamp."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into character_cover (canonical_character_id, cover_url) "
            "values (%s, %s) "
            "on conflict (canonical_character_id) do update "
            "set cover_url = excluded.cover_url, updated_at = now()",
            (character_id, url),
        )
    return CharacterCoverState(
        canonical_character_id=character_id, cover_url=url, source="custom"
    )


def clear_character_cover(
    conn: psycopg.Connection, character_id: int
) -> CharacterCoverState:
    """Hand the person back to the sources: the row goes, nothing is nulled."""
    with conn.cursor() as cur:
        cur.execute(
            "delete from character_cover where canonical_character_id = %s",
            (character_id,),
        )
    return CharacterCoverState(
        canonical_character_id=character_id, cover_url=None, source="none"
    )
