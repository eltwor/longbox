"""A volume's prose line: the catalogue's first paragraph, or the owner's own words.

`first_paragraph` is the only place HTML is read, and it reads it with a parser."""

from __future__ import annotations

from html.parser import HTMLParser

import psycopg
from pydantic import BaseModel

#: Longest override a row will hold. An owner pasting a chapter is refused with a
#: sentence rather than stored and clamped at print time.
MAX_TEXT = 2000

#: What the page's Prose line prints. ~300 characters is three lines of the Prose
#: line role at `text-lg` on a phone; longer copy is cut at a word boundary.
PROSE_CHARS = 300

class _FirstParagraph(HTMLParser):
    """Collect the text of the first `<p>` in a document, and nothing else."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        #: 0 before the first `<p>`, 1 inside it, 2 after it (the document is done).
        self.state = 0
        self.depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if self.state == 2:
            return
        if tag == "p":
            if self.state == 0:
                self.state = 1
            self.depth += 1
        elif self.state == 1 and tag in ("br", "li"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if self.state != 1 or tag != "p":
            return
        self.depth -= 1
        if self.depth <= 0:
            self.state = 2

    def handle_data(self, data: str) -> None:
        if self.state == 1:
            self.parts.append(data)


def first_paragraph(html: str | None) -> str | None:
    """The first `<p>` of an HTML description as prose, or None when it has none.

    Tags are dropped, entities are decoded by the parser, whitespace is collapsed to
    single spaces (HTML's own rule), and the result is capped at `PROSE_CHARS` on a
    word boundary with an ellipsis. A document with no `<p>` answers None: the caller
    falls back to the deck rather than printing one slab of unpunctuated text.
    """
    if not html or not html.strip():
        return None
    parser = _FirstParagraph()
    parser.feed(html)
    parser.close()
    text = " ".join("".join(parser.parts).split())
    if not text:
        return None
    if len(text) <= PROSE_CHARS:
        return text
    cut = text[:PROSE_CHARS]
    space = cut.rfind(" ")
    if space > 0:
        cut = cut[:space]
    return cut.rstrip(" ,;:.") + "…"


def effective_prose(
    override: str | None, description: str | None, deck: str | None
) -> str | None:
    """The line the page prints: the owner's words, else the first paragraph, else deck."""
    if override is not None and override.strip():
        return override.strip()
    paragraph = first_paragraph(description)
    if paragraph is not None:
        return paragraph
    if deck is not None and deck.strip():
        return deck.strip()
    return None


def clean_text(value: str) -> str:
    """The override as it will be stored, or `ValueError` saying what is wrong."""
    text = value.strip()
    if not text:
        raise ValueError("write a sentence, not an empty field")
    if len(text) > MAX_TEXT:
        raise ValueError(f"keep the description under {MAX_TEXT} characters")
    return text


class DescriptionState(BaseModel):
    """What the owner has written, which is the only part of the line that is stored."""

    canonical_series_id: int
    text: str | None
    #: `custom` when a row holds words, `none` when the sources decide.
    source: str


class DescriptionWrite(BaseModel):
    """The whole field: words set the line, `null` (or a blank) clears the override."""

    text: str | None = None


def description_state(conn: psycopg.Connection, series_id: int) -> DescriptionState:
    with conn.cursor() as cur:
        cur.execute(
            "select text from user_series_description where canonical_series_id = %s",
            (series_id,),
        )
        row = cur.fetchone()
    return DescriptionState(
        canonical_series_id=series_id,
        text=row[0] if row is not None else None,
        source="custom" if row is not None else "none",
    )


def store_description(
    conn: psycopg.Connection, series_id: int, text: str
) -> DescriptionState:
    """Set the owner's line. Re-setting it keeps the row and moves the timestamp."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into user_series_description (canonical_series_id, text) "
            "values (%s, %s) "
            "on conflict (canonical_series_id) do update "
            "set text = excluded.text, updated_at = now()",
            (series_id, text),
        )
    return DescriptionState(canonical_series_id=series_id, text=text, source="custom")


def clear_description(conn: psycopg.Connection, series_id: int) -> DescriptionState:
    """Hand the volume back to the catalogue: the row goes, nothing is nulled."""
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_series_description where canonical_series_id = %s",
            (series_id,),
        )
    return DescriptionState(canonical_series_id=series_id, text=None, source="none")
