"""A cv or GCD date column read as a real date, or as nothing at all (D49).

`as_date` writes the one SQL expression, so the sweep cannot drift between callers."""

from __future__ import annotations

#: `YYYY-MM-DD`, captured, with no anchor on the tail: a trailing time or zone is
#: ignored rather than making the whole value unreadable.
DATE_SHAPE = r"'^([0-9]{4})-([0-9]{2})-([0-9]{2})'"


def as_date(value: str) -> str:
    """SQL for `value` as a calendar date, or null when it is not one.

    `value` is any SQL expression yielding text — a column, or a `coalesce` of two.
    The result is a scalar subquery, so it stands in a select list or inside `max()`
    without the caller wrapping it again: the shape is matched once per row and the
    calendar check reuses that match.

    Day 0 is month precision: GCD's ``1993-08-00`` means "August 1993" and reads as
    1993-08-01 (D54). The day is only ever an estimate anchor, and the month is what the
    source said — see the module docstring. Day 0 in a month that does not exist is
    still nothing, because there is no 1st to read. Month 0 is nothing: the source
    named no month at all.
    """
    parts = f"regexp_match({value}, {DATE_SHAPE})"
    year, month, day = "p[1]::int", "p[2]::int", "p[3]::int"
    return (
        "(select case"
        f" when {year} between 1 and 9999 and {month} between 1 and 12"
        f" and {day} = 0 then make_date({year}, {month}, 1)"
        f" when {year} between 1 and 9999 and {month} between 1 and 12"
        f" and {day} between 1 and 31"
        f" and extract(day from make_date({year}, {month}, 1) + ({day} - 1)) = {day}"
        f" then make_date({year}, {month}, {day}) end"
        f" from (select {parts} as p) shape)"
    )
