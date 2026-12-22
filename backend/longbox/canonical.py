"""Project canonical series and issues from the crosswalk.

This is the only bridge between source ids and the ids user state keys on.
Nothing here deletes a canonical row. A source refresh, a GCD id change and an
orphaned crosswalk row all update the link in place, so a read mark or note can
never be lost to them.

Run: python -m longbox.canonical
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]


def link_series_from_cv(
    conn: psycopg.Connection, cv_issue_ids: Sequence[int] | None = None
) -> int:
    """Give an issue its series when ComicVine knows the volume it came from.

    `sync_canonical` sets `canonical_issue.canonical_series_id` from the issue
    crosswalk, which an issue GCD has never listed cannot have at all (D13). The
    other way to know a volume is `cv.issue.cv_volume_id`, and the volume crosswalk
    already says which series that is: `canonical_series.cv_volume_id`. So a read
    imported from a library file learns its series as soon as any fetch stores the
    issue's own row — that is what D24 is for.

    It only ever fills a null, so nothing that already has a series moves, and it
    writes nothing to `issue_crosswalk`: the link is between canonical rows.
    """
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            update canonical_issue ci
            set canonical_series_id = cs.id
            from cv.issue i
            join canonical_series cs on cs.cv_volume_id = i.cv_volume_id
            where i.cv_issue_id = ci.cv_issue_id
              and ci.canonical_series_id is null
              and (%s::bigint[] is null or ci.cv_issue_id = any(%s))
            """,
            (
                list(cv_issue_ids) if cv_issue_ids is not None else None,
                list(cv_issue_ids) if cv_issue_ids is not None else None,
            ),
        )
        return cur.rowcount


def ensure_cv_issue_rows(conn: psycopg.Connection, cv_volume_id: int) -> int:
    """Give every ComicVine issue of a volume the canonical row reads key on (D82).

    Every read and every read toggle is written against `canonical_issue.id`, so an
    issue with no canonical row cannot be opened or marked: the volume page draws it
    as plain text. A fetched volume's issues have no crosswalk row while the volume
    is unpaired, which is exactly the state a runtime fetch leaves behind — so the
    row is created here, cv-only as far as GCD is concerned, and pairing fills the
    crosswalk link in later if there is one.

    D200: the *series* is not left to the crosswalk. The library counts a volume's
    shelf by `canonical_issue.canonical_series_id`, and a CV-only issue of an
    ALREADY-PAIRED volume never gets a crosswalk row at all — so leaving the series
    null made a new release invisible to the shelf count (the owner's Batman #16:
    16 issues held, "15 of 15" on the page). The volume is known here, and
    `canonical_series.cv_volume_id` already says which series it is, so the row is
    born with its series. A volume with no canonical series (off the shelf, never
    paired) still gets null, which is correct: it has no series to join.

    The same row heals on repair paths — a fetch that runs before a sync, or a row
    written by an older build — so the volume's stragglers are linked here too, in
    the same transaction. That is `link_series_from_cv`'s rule applied to one volume.

    It only ever inserts, and only for issues that have none: nothing is deleted, and
    the update only fills a null.
    """
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            insert into canonical_issue (cv_issue_id, canonical_series_id)
            select i.cv_issue_id, cs.id
            from cv.issue i
            left join canonical_series cs on cs.cv_volume_id = i.cv_volume_id
            where i.cv_volume_id = %s
              and not exists (
                  select 1 from canonical_issue ci where ci.cv_issue_id = i.cv_issue_id
              )
            on conflict (cv_issue_id) do nothing
            """,
            (cv_volume_id,),
        )
        inserted = cur.rowcount
        # D200: rows this volume already had, written before the insert learned the
        # series. One volume's worth, and only nulls, so a re-run is a no-op.
        cur.execute(
            """
            update canonical_issue ci
            set canonical_series_id = cs.id
            from cv.issue i
            join canonical_series cs on cs.cv_volume_id = i.cv_volume_id
            where i.cv_issue_id = ci.cv_issue_id
              and i.cv_volume_id = %s
              and ci.canonical_series_id is null
            """,
            (cv_volume_id,),
        )
        return inserted


#: D117: the rows a projection may fold, taken before it runs. A row with no GCD
#: identity now and one later is the only row this pass may merge away; after the
#: projection the two are indistinguishable.
CV_ONLY_SNAPSHOT_SQL = """
create temporary table _canonical_cv_only on commit drop as
select id from canonical_issue where gcd_issue_id is null
"""

#: D117: the fold's work list — every cv-only row that just gained a GCD identity some
#: other row already carries, and the row that keeps it.
#:
#: The survivor is the row that carried the identity *before* this projection: that is
#: where the edition links (`edition_issue` is derived from `gcd_issue_id`) and the
#: read marks already point. When every row sharing the identity is new — two cv-only
#: rows projected in one pass — the lowest id wins, and the rule is stated so it cannot
#: pick two survivors for one identity.
FOLD_SQL = """
create temporary table _canonical_fold on commit drop as
with shared as (
    select gcd_issue_id
    from canonical_issue
    where gcd_issue_id is not null
    group by gcd_issue_id
    having count(*) > 1
),
winner as (
    select s.gcd_issue_id,
           coalesce(
               (
                   select min(k.id)
                   from canonical_issue k
                   where k.gcd_issue_id = s.gcd_issue_id
                     and not exists (
                         select 1 from _canonical_cv_only b where b.id = k.id
                     )
               ),
               (
                   select min(k.id)
                   from canonical_issue k
                   where k.gcd_issue_id = s.gcd_issue_id
               )
           ) as keep_id
    from shared s
)
select dup.id as duplicate_id, w.keep_id as keep_id
from winner w
join canonical_issue dup
  on dup.gcd_issue_id = w.gcd_issue_id
 and dup.id <> w.keep_id
join _canonical_cv_only b on b.id = dup.id
"""

#: The links a fold carries across: the table, the column that owns the link, and the
#: columns beside the issue id that have to come with it. `position` has no default
#: where it exists, so a moved link keeps the place it held in its list or edition.
FOLD_LINKS = (
    ("edition_issue", "canonical_edition_id", ()),
    ("user_edition_issue", "user_edition_id", ("position",)),
    # D210: `group_id` travels with a list entry, or a fold silently takes an issue out
    # of the book the reader filed it under.
    ("user_reading_list_issue", "list_id", ("position", "group_id")),
)


def fold_cv_only_duplicates(cur: psycopg.Cursor) -> dict[str, int]:
    """Merge the cv-only rows a projection just duplicated into the rows that had them.

    D117: an issue can reach `canonical_issue` from two directions — the issue crosswalk
    (a GCD identity) and a fetch that stored its own page (cv-only, no identity). When
    the volume is finally paired, the projection fills the cv-only row's identity in
    place; when *another* row already carries that same GCD issue, filling it leaves two
    canonical rows for one printing. The edition list then names one of them and the read
    marks sit on the other, which is how an issue the owner read can be missing from the
    book that holds it (`#/issues/3809961`, D117).

    So the cv-only row is merged into the row that had the identity first: its read
    marks (D136: with the read-via override the reader set, not just the date), its list
    positions, its edition links and its `user_edition_issue` rows move across, and then
    the row itself is deleted. Only rows that had **no** GCD identity
    when the projection began are ever folded, which is what keeps this from rewriting a
    pair that has been stable for months.

    Called with the projection's own cursor, inside its transaction: a fold that landed
    without the projection would leave the duplicate behind, and one that landed before
    it would fight it.
    """
    cur.execute("drop table if exists _canonical_fold")
    cur.execute(FOLD_SQL)
    cur.execute("select count(*) from _canonical_fold")
    row = cur.fetchone()
    duplicates = int(row[0]) if row else 0
    if not duplicates:
        cur.execute("drop table if exists _canonical_fold")
        return {"duplicates": 0, "reads_moved": 0, "links_moved": 0}

    # D136: the mark moves whole. `read_via_edition_id` / `read_via_kind` are the
    # reader's own statement about *where* he read it — the History page's "Read via…"
    # pick — and this insert used to carry only the date, so every fold silently
    # reverted those picks to the derived rule. Live lost all of them that way. The two
    # columns travel with the row now; a keep row that already has a mark keeps its own
    # (the conflict clause is unchanged), which is the one case where the duplicate's
    # pick is not merged.
    cur.execute(
        """
        insert into user_issue_read
            (canonical_issue_id, read_at, read_via_edition_id, read_via_kind)
        select f.keep_id, u.read_at, u.read_via_edition_id, u.read_via_kind
        from user_issue_read u
        join _canonical_fold f on f.duplicate_id = u.canonical_issue_id
        on conflict (canonical_issue_id) do nothing
        """
    )
    reads = cur.rowcount
    cur.execute(
        """
        delete from user_issue_read u
        using _canonical_fold f
        where u.canonical_issue_id = f.duplicate_id
        """
    )

    links = 0
    for table, owner, carried in FOLD_LINKS:
        extra = "".join(f", {column}" for column in carried)
        moved = "".join(f", l.{column}" for column in carried)
        cur.execute(
            f"""
            insert into {table} ({owner}, canonical_issue_id{extra})
            select l.{owner}, f.keep_id{moved}
            from {table} l
            join _canonical_fold f on f.duplicate_id = l.canonical_issue_id
            on conflict do nothing
            """
        )
        links += cur.rowcount
        cur.execute(
            f"""
            delete from {table} l
            using _canonical_fold f
            where l.canonical_issue_id = f.duplicate_id
            """
        )

    cur.execute(
        """
        delete from canonical_issue ci
        using _canonical_fold f
        where ci.id = f.duplicate_id
        """
    )
    cur.execute("drop table if exists _canonical_fold")
    return {"duplicates": duplicates, "reads_moved": reads, "links_moved": links}


def backfill_cv_only_rows(
    conn: psycopg.Connection, only: Sequence[int] | None = None
) -> dict[int, int]:
    """Give every already-fetched, unpaired volume's issues their canonical row (D83).

    A volume fetched by the issue-list route has `cv.issue` rows and no
    `volume_crosswalk` row, so `sync_canonical` — which projects from the crosswalk —
    has nothing to make its canonical rows out of, and its cards stay plain text
    until a deep fetch runs the pairing. This is the one-off pass for the volumes
    that were fetched before the refresh route learned to do it itself.

    `only` narrows the scan to the volumes named, which is what a test wants: the
    unrestricted pass reads the whole catalogue. Returns `{cv_volume_id: rows}` for
    the volumes that gained rows, so a second run returns `{}` — the helper inserts
    only where the row is absent.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            select i.cv_volume_id
            from cv.issue i
            where not exists (
                      select 1 from canonical_issue ci
                      where ci.cv_issue_id = i.cv_issue_id
                  )
              and not exists (
                      select 1 from volume_crosswalk vc
                      where vc.cv_volume_id = i.cv_volume_id
                        and vc.orphaned_at is null
                  )
              and (%s::bigint[] is null or i.cv_volume_id = any(%s))
            group by i.cv_volume_id
            order by i.cv_volume_id
            """,
            (
                list(only) if only is not None else None,
                list(only) if only is not None else None,
            ),
        )
        volumes = [row[0] for row in cur.fetchall()]
    conn.commit()

    created: dict[int, int] = {}
    for cv_volume_id in volumes:
        rows = ensure_cv_issue_rows(conn, cv_volume_id)
        if rows:
            created[cv_volume_id] = rows
    return created


def sync_canonical(conn: psycopg.Connection) -> dict[str, int]:
    """Project the crosswalk into `canonical_series` and `canonical_issue`.

    A series' name comes from the volume's `cv.volume` row, then from the catalogue
    record `cv.catalog_volume`, then — only when neither exists — from the
    `CV volume <id>` placeholder. The catalogue step is D84: a volume pulled by a
    refresh or a deep fetch has a catalogue row and no `cv.volume` row, and the
    placeholder would otherwise be the name History prints for it.

    A row that already carries a real name keeps it, whatever the sources say. That is
    the second half of the rule: series 166392 is named `Catwoman` and has no
    `cv.volume` row, so a fallback applied without the guard would rename it the first
    time its catalogue row went missing.

    An issue can arrive here twice — once through the crosswalk and once as a cv-only
    row a fetch created — so the projection ends by folding those two into the row that
    had the identity first (D117, `fold_cv_only_duplicates`).
    """
    with conn.transaction(), conn.cursor() as cur:
        # D117: which rows are cv-only, taken before the projection gives any of them an
        # identity — the only rows it may then fold away (see the FOLD_SQL comment).
        cur.execute("drop table if exists _canonical_cv_only")
        cur.execute(CV_ONLY_SNAPSHOT_SQL)
        cur.execute(
            """
            insert into canonical_series (cv_volume_id, gcd_series_id, name)
            select vc.cv_volume_id,
                   min(vc.gcd_series_id),
                   coalesce(
                       nullif(max(v.name), ''),
                       nullif(max(c.name), ''),
                       'CV volume ' || vc.cv_volume_id
                   )
            from volume_crosswalk vc
            left join cv.volume v on v.cv_volume_id = vc.cv_volume_id
            left join cv.catalog_volume c on c.cv_volume_id = vc.cv_volume_id
            where vc.orphaned_at is null
            group by vc.cv_volume_id
            on conflict (cv_volume_id) do update set
                gcd_series_id = excluded.gcd_series_id,
                name = case
                    when canonical_series.name is null
                      or canonical_series.name = ''
                      or canonical_series.name
                         = 'CV volume ' || canonical_series.cv_volume_id
                    then excluded.name
                    else canonical_series.name
                end
            """
        )
        cur.execute(
            """
            insert into canonical_issue
                (cv_issue_id, gcd_issue_id, canonical_series_id)
            select ic.cv_issue_id,
                   case
                       when ic.orphaned_at is not null then null
                       else ic.gcd_issue_id
                   end,
                   cs.id
            from issue_crosswalk ic
            left join cv.issue ci on ci.cv_issue_id = ic.cv_issue_id
            left join canonical_series cs on cs.cv_volume_id = ci.cv_volume_id
            on conflict (cv_issue_id) do update set
                gcd_issue_id = excluded.gcd_issue_id,
                canonical_series_id = coalesce(
                    excluded.canonical_series_id,
                    canonical_issue.canonical_series_id
                )
            """
        )
        cur.execute("select count(*) from canonical_series")
        series = cur.fetchone()[0]
        cur.execute("select count(*) from canonical_issue")
        issues = cur.fetchone()[0]
        cur.execute("select count(*) from canonical_issue where gcd_issue_id is null")
        orphaned = cur.fetchone()[0]
        # D117: the identity may now sit on two rows; keep the one that had it first.
        folded = fold_cv_only_duplicates(cur)
        cur.execute("drop table if exists _canonical_cv_only")
    # D24: an issue with no crosswalk row still has a volume, once its own page is
    # stored. Done after the inserts so a re-run links the same rows once.
    linked = link_series_from_cv(conn)
    return {
        "series": series,
        "issues": issues,
        "without_gcd_target": orphaned,
        "linked_from_cv": linked,
        "cv_only_folded": folded["duplicates"],
        "reads_moved": folded["reads_moved"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Project canonical rows from the crosswalk."
    )
    parser.add_argument(
        "--backfill-cv-rows",
        action="store_true",
        help=(
            "D83: give every fetched, unpaired volume's issues the cv-only canonical"
            " row a read keys on, instead of projecting the crosswalk."
        ),
    )
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    with psycopg.connect(url) as conn:
        if args.backfill_cv_rows:
            created = backfill_cv_only_rows(conn)
            print(
                json.dumps(
                    {
                        "volumes": len(created),
                        "rows": sum(created.values()),
                        "by_volume": {str(key): rows for key, rows in created.items()},
                    },
                    sort_keys=True,
                )
            )
            return 0
        print(json.dumps(sync_canonical(conn), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
