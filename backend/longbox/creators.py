"""Index creator credits from GCD issue credits and ComicVine issue credits.

Two id spaces, one canonical table; the roles stay source-native."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]

CV_CREATORS_SQL = """
select p.cv_person_id, coalesce(p.name, '') as name
from cv.person p
"""

# Every creator the dump actually credits. gcd_creator holds 115,476 rows, of
# which only a fraction are credited anywhere; the rest are name records. The
# left join is deliberate: 6,840 credited creator ids have no row in
# gcd.gcd_creator at all, so the dump credits people it cannot name. They are
# stored with an empty name — the alternative is silently dropping 117,368
# credits.
GCD_CREATORS_SQL = """
select c.creator_id as gcd_creator_id,
       coalesce(nullif(trim(g.gcd_official_name), ''), '') as name,
       g.id is not null as known
from (
    select distinct creator_id
    from gcd.gcd_issue_credit
    where coalesce(deleted, 0) = 0 and creator_id is not null
) c
left join gcd.gcd_creator g
    on g.id = c.creator_id and coalesce(g.deleted, 0) = 0
"""

# Stage one: the GCD official name, required to be unique on both sides. 451 GCD
# names belong to more than one creator, and those are ambiguity, not a match.
EXACT_SQL = """
with cvn as (
    select cv_person_id as cv_id, lower(trim(name)) as k
    from cv.person
    where trim(coalesce(name, '')) <> ''
), gcdn as (
    select id as gcd_id, lower(trim(gcd_official_name)) as k
    from gcd.gcd_creator
    where trim(coalesce(gcd_official_name, '')) <> ''
      and coalesce(deleted, 0) = 0
), uniq_gcd as (
    select k, min(gcd_id) as gcd_id from gcdn group by k having count(*) = 1
), uniq_cv as (
    select k, min(cv_id) as cv_id from cvn group by k having count(*) = 1
)
select ucv.cv_id, ug.gcd_id
from uniq_cv ucv join uniq_gcd ug using (k)
"""

# Stage two: the same rule against gcd_creator_name_detail aliases, for the
# people whose ComicVine name is a spelling GCD files as an alias. The GCD id must
# not already be claimed, and the alias must resolve to exactly one creator.
ALIAS_SQL = """
insert into _crosswalk (cv_person_id, gcd_creator_id, method, confidence)
with alias_gcd as (
    select lower(trim(d.name)) as k, min(d.creator_id) as gcd_id
    from gcd.gcd_creator_name_detail d
    where d.creator_id is not null
      and trim(coalesce(d.name, '')) <> ''
      and coalesce(d.deleted, 0) = 0
    group by 1
    having count(distinct d.creator_id) = 1
), unresolved as (
    select cv_person_id as cv_id, lower(trim(name)) as k
    from cv.person
    where trim(coalesce(name, '')) <> ''
      and cv_person_id not in (select cv_person_id from _crosswalk)
), uniq_cv as (
    select k, min(cv_id) as cv_id from unresolved group by k having count(*) = 1
), candidates as (
    select ucv.cv_id, ag.gcd_id
    from uniq_cv ucv join alias_gcd ag using (k)
    where ag.gcd_id not in (select gcd_creator_id from _crosswalk)
)
select cv_id, gcd_id, 'fuzzy', 0.800
from candidates
where gcd_id in (select gcd_id from candidates group by gcd_id having count(*) = 1)
"""

# A ComicVine person whose name resolves to several GCD creators is exactly the
# case the milestone says not to merge. Counted, never joined.
AMBIGUOUS_SQL = """
with cvn as (
    select cv_person_id as cv_id, lower(trim(name)) as k
    from cv.person
    where trim(coalesce(name, '')) <> ''
), by_name as (
    select cvn.cv_id, g.id as gcd_id
    from cvn join gcd.gcd_creator g
      on lower(trim(g.gcd_official_name)) = cvn.k
    where coalesce(g.deleted, 0) = 0
), by_alias as (
    select cvn.cv_id, d.creator_id as gcd_id
    from cvn
    join gcd.gcd_creator_name_detail d on lower(trim(d.name)) = cvn.k
    where d.creator_id is not null and coalesce(d.deleted, 0) = 0
), candidates as (
    select * from by_name union select * from by_alias
)
select count(*) from (
    select cv_id from candidates
    where cv_id not in (select cv_person_id from _crosswalk)
    group by cv_id having count(distinct gcd_id) > 1
) ambiguous
"""

# GCD's side of the index. `distinct` because one issue can credit the same
# creator twice under the same type (two stories, two credits) and the index is
# keyed on (creator, issue, role).
CREDITS_GCD_SQL = """
select ic.creator_id,
       ic.issue_id as gcd_issue_id,
       lower(trim(ct.name)) as role
from gcd.gcd_issue_credit ic
join gcd.gcd_credit_type ct on ct.id = ic.credit_type_id
where coalesce(ic.deleted, 0) = 0
  and ic.creator_id is not null
  and ic.issue_id is not null
  and trim(coalesce(ct.name, '')) <> ''
group by 1, 2, 3
"""

# ComicVine's side: only issues the shelf holds, because those are the only ones
# M14b fetched, and the index is keyed on the GCD issue.
CREDITS_CV_SQL = """
select ip.cv_person_id,
       ci.gcd_issue_id,
       lower(trim(tok.role)) as role
from cv.issue_person ip
cross join lateral regexp_split_to_table(ip.role, ',') as tok(role)
join canonical_issue ci on ci.cv_issue_id = ip.cv_issue_id
join issue_crosswalk icw
    on icw.cv_issue_id = ip.cv_issue_id and icw.orphaned_at is null
where trim(coalesce(tok.role, '')) <> ''
  and ci.gcd_issue_id is not null
group by 1, 2, 3
"""


def sync_creators(conn: psycopg.Connection) -> dict[str, int]:
    """Rebuild canonical_creator, creator_crosswalk and creator_issue."""
    with conn.transaction(), conn.cursor() as cur:
        for name in (
            "_cv_creators",
            "_gcd_creators",
            "_crosswalk",
            "_creator_rows",
            "_creator_stale",
            "_crosswalk_rows",
            "_crosswalk_stale",
        ):
            cur.execute(f"drop table if exists {name}")

        cur.execute(f"create temporary table _cv_creators as {CV_CREATORS_SQL}")
        cur.execute(f"create temporary table _gcd_creators as {GCD_CREATORS_SQL}")
        cur.execute("analyze _cv_creators")
        cur.execute("analyze _gcd_creators")

        cur.execute("select count(*) from _cv_creators")
        cv_creators = cur.fetchone()[0]
        cur.execute("select count(*) from _gcd_creators")
        gcd_creators = cur.fetchone()[0]
        cur.execute("select count(*) from _gcd_creators where not known")
        without_name = cur.fetchone()[0]

        # --- the crosswalk -------------------------------------------------
        cur.execute(
            "create temporary table _crosswalk ("
            "cv_person_id bigint, gcd_creator_id bigint, method text, confidence numeric)"
        )
        cur.execute(
            "insert into _crosswalk (cv_person_id, gcd_creator_id, method, confidence) "
            f"select cv_id, gcd_id, 'exact', 1.000 from ({EXACT_SQL}) exact"
        )
        cur.execute(ALIAS_SQL)
        cur.execute("analyze _crosswalk")
        cur.execute("select method, count(*) from _crosswalk group by 1")
        crosswalk = dict(cur.fetchall())
        cur.execute(AMBIGUOUS_SQL)
        ambiguous = cur.fetchone()[0]

        # --- canonical_creator: ComicVine rows first, then the GCD side -----
        cur.execute(
            "select count(*) from _cv_creators c where not exists ("
            "  select 1 from canonical_creator cc where cc.cv_creator_id = c.cv_person_id)"
        )
        cv_inserted = cur.fetchone()[0]
        cur.execute(
            """
            insert into canonical_creator (cv_creator_id, name)
            select cv_person_id, name from _cv_creators
            on conflict (cv_creator_id) do update set name = excluded.name
            where canonical_creator.gcd_creator_id is null
              and canonical_creator.name is distinct from excluded.name
            """
        )
        cv_touched = cur.rowcount

        # The crosswalk is what joins the two id spaces: the ComicVine row takes
        # the GCD id, so one row carries both and no second row is created. A GCD
        # id that another row already holds is not taken — two rows cannot both
        # carry it — and the pair is counted instead. C3b's credits brought in
        # people whose GCD twin was already indexed on its own, which is what made
        # this a duplicate-key crash rather than a no-op.
        cur.execute(
            """
            update canonical_creator cc
            set gcd_creator_id = x.gcd_creator_id
            from _crosswalk x
            where cc.cv_creator_id = x.cv_person_id
              and cc.gcd_creator_id is distinct from x.gcd_creator_id
              and not exists (
                  select 1
                  from canonical_creator other
                  where other.gcd_creator_id = x.gcd_creator_id
                    and other.id <> cc.id
              )
            """
        )
        linked = cur.rowcount
        cur.execute(
            """
            select count(*)
            from _crosswalk x
            join canonical_creator cc on cc.cv_creator_id = x.cv_person_id
            where cc.gcd_creator_id is null
              and exists (
                  select 1 from canonical_creator other
                  where other.gcd_creator_id = x.gcd_creator_id
              )
            """
        )
        unlinked = cur.fetchone()[0]

        cur.execute(
            "select count(*) from _gcd_creators c where not exists ("
            "  select 1 from canonical_creator cc where cc.gcd_creator_id = c.gcd_creator_id)"
        )
        gcd_inserted = cur.fetchone()[0]
        cur.execute(
            """
            insert into canonical_creator (gcd_creator_id, name)
            select gcd_creator_id, name from _gcd_creators
            on conflict (gcd_creator_id) do update set name = excluded.name
            where canonical_creator.name is distinct from excluded.name
            """
        )
        gcd_touched = cur.rowcount

        # A derived row the dump no longer supports is not derived. A favourite
        # is user state, so a row it points at is never removed underneath it.
        cur.execute(
            """
            delete from canonical_creator cc
            where cc.gcd_creator_id is not null
              and not exists (
                  select 1 from _gcd_creators d
                  where d.gcd_creator_id = cc.gcd_creator_id
              )
              and cc.cv_creator_id is null
              and not exists (
                  select 1 from user_creator_favourite f
                  where f.canonical_creator_id = cc.id
              )
            """
        )
        removed = cur.rowcount

        # --- creator_crosswalk, replaced by diff ---------------------------
        cur.execute(
            "create temporary table _crosswalk_rows as "
            "select cv_person_id, gcd_creator_id, method, confidence from _crosswalk"
        )
        cur.execute(
            "create temporary table _crosswalk_stale as "
            "select cv_person_id, gcd_creator_id, method from creator_crosswalk "
            "where method in ('exact', 'fuzzy') "
            "except select cv_person_id, gcd_creator_id, method from _crosswalk_rows"
        )
        cur.execute(
            "delete from creator_crosswalk c using _crosswalk_stale s "
            "where c.cv_person_id = s.cv_person_id and c.method in ('exact', 'fuzzy')"
        )
        crosswalk_cleared = cur.rowcount
        cur.execute(
            """
            insert into creator_crosswalk
                (cv_person_id, gcd_creator_id, method, confidence)
            select cv_person_id, gcd_creator_id, method, confidence
            from _crosswalk_rows
            on conflict (cv_person_id) do update set
                gcd_creator_id = excluded.gcd_creator_id,
                method = excluded.method,
                confidence = excluded.confidence
            where (creator_crosswalk.gcd_creator_id, creator_crosswalk.method,
                   creator_crosswalk.confidence)
                is distinct from (excluded.gcd_creator_id, excluded.method,
                                  excluded.confidence)
            """
        )
        crosswalk_inserted = cur.rowcount

        # --- creator_issue: both sources, resolved to canonical ids --------
        cur.execute(
            """
            create temporary table _creator_rows as
            select distinct cc.id as canonical_creator_id,
                   c.gcd_issue_id,
                   c.role,
                   'gcd'::text as source
            from ("""
            + CREDITS_GCD_SQL
            + """) c
            join canonical_creator cc on cc.gcd_creator_id = c.creator_id
            union
            select distinct cc.id, v.gcd_issue_id, v.role, 'comicvine'::text
            from ("""
            + CREDITS_CV_SQL
            + """) v
            join canonical_creator cc on cc.cv_creator_id = v.cv_person_id
            """
        )
        cur.execute("analyze _creator_rows")
        cur.execute("select count(*) from _creator_rows")
        credits = cur.fetchone()[0]

        # Set difference, not a correlated anti-join: the same predicate, but
        # hash-planned, and a nested loop over 1.3M rows is minutes of waiting.
        cur.execute(
            "create temporary table _creator_stale as "
            "select canonical_creator_id, gcd_issue_id, role, source from creator_issue "
            "except select canonical_creator_id, gcd_issue_id, role, source "
            "from _creator_rows"
        )
        cur.execute("analyze _creator_stale")
        cur.execute(
            "delete from creator_issue ci using _creator_stale s "
            "where ci.canonical_creator_id = s.canonical_creator_id "
            "  and ci.gcd_issue_id = s.gcd_issue_id "
            "  and ci.role = s.role and ci.source = s.source"
        )
        credits_cleared = cur.rowcount
        cur.execute(
            "insert into creator_issue "
            "(canonical_creator_id, gcd_issue_id, role, source) "
            "select canonical_creator_id, gcd_issue_id, role, source "
            "from _creator_rows on conflict do nothing"
        )
        credits_inserted = cur.rowcount

        for table in ("canonical_creator", "creator_crosswalk", "creator_issue"):
            cur.execute(f"analyze {table}")

        cur.execute("select count(*) from canonical_creator")
        creators = cur.fetchone()[0]

        return {
            "creators": creators,
            "creators_inserted": cv_inserted + gcd_inserted,
            "creators_updated": cv_touched + gcd_touched,
            "creators_linked": linked,
            "creators_unlinked": unlinked,
            "creators_removed": removed,
            "cv_creators": cv_creators,
            "gcd_creators": gcd_creators,
            "creators_without_name": without_name,
            "crosswalk_exact": crosswalk.get("exact", 0),
            "crosswalk_fuzzy": crosswalk.get("fuzzy", 0),
            "crosswalk_ambiguous": ambiguous,
            "crosswalk_cleared": crosswalk_cleared,
            "crosswalk_inserted": crosswalk_inserted,
            "credits": credits,
            "credits_inserted": credits_inserted,
            "credits_cleared": credits_cleared,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Index creator credits from GCD and ComicVine."
    )
    parser.parse_args(argv)
    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    with psycopg.connect(url) as conn:
        print(json.dumps(sync_creators(conn), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
