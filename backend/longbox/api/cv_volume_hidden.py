"""D218: ignoring a wrong ComicVine volume, at the volume and not at the series.

The owner's report (2026-12-09) was four "52" paperbacks — canonical_issue
3343442-3343445, cv_issue 235426/235696/235932/236001, all from cv_volume 35601 —
sitting on Pending under "Issues without a GCD match" with no way to dismiss them.
"Remove from shelf" is a stored flag keyed on `canonical_series_id` (D4b), and those
four rows have none: a hide keyed on a column they leave empty can never name them.
The wrong thing was the pull, which took a collected volume as if it held singular
issues, so the flag is keyed on the ComicVine volume.

One row drops every issue of that volume out of the surfaces that **offer** or
**pull** it — Pending's two CV lists, the Library's gallery and its reading-list
candidates, and Discover's catalogue. It does not erase anything: read marks, tags,
reading lists and History are untouched, because hiding a series never erased what
had been read (D4b, D205) and this is the same rule one level down. The volume page
still answers for a hidden volume, which is how the reader puts it back.

The two predicates live here, beside the table, so a query that must respect the
flag imports one string instead of writing its own copy of the same `not exists`.
"""

from __future__ import annotations

import psycopg
from pydantic import BaseModel

TABLE = "user_cv_volume_hidden"


class CvVolumeHiddenState(BaseModel):
    """D218: whether a ComicVine volume is ignored, and the id the flag is keyed on."""

    cv_volume_id: int
    hidden: bool


#: The exclusion, for any query: name the alias the query's outer table carries and the
#: column that holds the ComicVine volume id — `flags`/`cv_volume_id` from the gallery's
#: card CTE, `cvi`/`cv_volume_id` from an issue, `cs`/`cv_volume_id` from a series,
#: `cv`/`cv_volume_id` from a catalogue row.
#:
#: The alias is not optional, and that is the point: D220 shipped this predicate with a
#: bare column, the right-hand `cv_volume_id` bound to the flag table itself, and the
#: `not exists` went false the moment the table held one row — the live gallery answered
#: zero cards from 2026-12-09 19:34 UTC until this was fixed. Correlating on an alias the
#: caller has to name cannot silently compare `h` to `h`.
#:
#: A NULL column matches nothing, which is the right answer: an issue with no volume has
#: no volume to hide. Both arguments are always literals in the query they are spliced
#: into, never anything a request supplies.
def not_hidden(alias: str, column: str) -> str:
    return (
        "not exists (select 1 from user_cv_volume_hidden h"
        f" where h.cv_volume_id = {alias}.{column})"
    )


def volume_exists(conn: psycopg.Connection, cv_volume_id: int) -> bool:
    """Is this a volume anything knows about?

    Either table will do: `cv.volume` is the shelf's own copy, `cv.catalog_volume` is
    the catalogue's, and a wrong pull can be in the second and not the first. A flag
    is only ever written for a volume that exists somewhere, which is what makes a
    stale id a 404 rather than a row nobody can see.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select 1 from cv.volume where cv_volume_id = %s"
            " union all"
            " select 1 from cv.catalog_volume where cv_volume_id = %s"
            " limit 1",
            (cv_volume_id, cv_volume_id),
        )
        return cur.fetchone() is not None


def is_hidden(conn: psycopg.Connection, cv_volume_id: int) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            f"select 1 from {TABLE} where cv_volume_id = %s", (cv_volume_id,)
        )
        return cur.fetchone() is not None


def hide_volume(conn: psycopg.Connection, cv_volume_id: int) -> None:
    """Ignore the volume. Nothing is deleted, so hiding twice is not an error."""
    with conn.cursor() as cur:
        cur.execute(
            f"insert into {TABLE} (cv_volume_id) values (%s)"
            " on conflict (cv_volume_id) do nothing",
            (cv_volume_id,),
        )


def unhide_volume(conn: psycopg.Connection, cv_volume_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute(f"delete from {TABLE} where cv_volume_id = %s", (cv_volume_id,))


def hidden_volume_ids(conn: psycopg.Connection) -> set[int]:
    """Every ignored volume — the exclusion set for a reply that is not a query.

    D157's catalogue group arrives from ComicVine and is filtered in Python, so it
    needs the set rather than a predicate.
    """
    with conn.cursor() as cur:
        cur.execute(f"select cv_volume_id from {TABLE}")
        return {int(row[0]) for row in cur.fetchall()}
