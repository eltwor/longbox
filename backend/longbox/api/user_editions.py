"""Custom editions: the books the reprint graph does not know.

User state only: nothing here is derivable from the sources, and no rebuild touches it."""

from __future__ import annotations

from datetime import datetime

import psycopg
from fastapi import HTTPException
from pydantic import BaseModel

from longbox.api.covers import FIRST_ISSUE_ORDER

SUMMARIES_SQL = """
select u.id,
       u.name,
       u.format,
       u.owned,
       (select count(*) from user_edition_issue ui where ui.user_edition_id = u.id),
       u.created_at
from user_edition u
order by lower(u.name), u.id
"""

SUMMARY_SQL = """
select u.id,
       u.name,
       u.format,
       u.owned,
       (select count(*) from user_edition_issue ui where ui.user_edition_id = u.id),
       u.created_at
from user_edition u
where u.id = %s
"""

ISSUES_SQL = """
select ui.canonical_issue_id,
       coalesce(
           nullif(cs.name, ''),
           nullif(cv.name, ''),
           'Unknown series'
       ) as series_name,
       coalesce(gi.number, '') as issue_number,
       ui.position
from user_edition_issue ui
join canonical_issue ci on ci.id = ui.canonical_issue_id
left join canonical_series cs on cs.id = ci.canonical_series_id
left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
where ui.user_edition_id = %s
order by ui.position, ui.canonical_issue_id
"""


class UserEditionSummary(BaseModel):
    id: int
    name: str
    format: str | None
    owned: bool
    issue_count: int
    created_at: datetime


class UserEditionWrite(BaseModel):
    name: str
    format: str | None = None


class UserEditionPatch(BaseModel):
    name: str | None = None
    format: str | None = None


class UserEditionIssue(BaseModel):
    canonical_issue_id: int
    series_name: str
    issue_number: str
    position: int


class UserEditionDetail(BaseModel):
    id: int
    name: str
    format: str | None
    owned: bool
    issues: list[UserEditionIssue]


class UserEditionEntryWrite(BaseModel):
    canonical_issue_id: int
    position: int | None = None


class UserEditionEntry(BaseModel):
    user_edition_id: int
    canonical_issue_id: int
    position: int


class UserEditionOwnedState(BaseModel):
    user_edition_id: int
    owned: bool


class EditionForkWrite(BaseModel):
    """D79: the edit that forks a derived book, in the same transaction as the copy.

    Empty lists are the whole "just copy it" case; `add` and `remove` are applied to
    the fork after the copy, so the first edit is one write and never half a book.
    """

    add: list[int] = []
    remove: list[int] = []


class UserEditionBatchWrite(BaseModel):
    canonical_issue_ids: list[int]


class UserEditionBatch(BaseModel):
    user_edition_id: int
    added: list[int]
    skipped: list[int]


def _summary(row) -> UserEditionSummary:
    return UserEditionSummary(
        id=row[0],
        name=row[1],
        format=row[2],
        owned=row[3],
        issue_count=row[4],
        created_at=row[5],
    )


def require_user_edition(conn: psycopg.Connection, edition_id: int) -> UserEditionSummary:
    with conn.cursor() as cur:
        cur.execute(SUMMARY_SQL, (edition_id,))
        row = cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="user edition not found")
    return _summary(row)


def list_user_editions(conn: psycopg.Connection) -> list[UserEditionSummary]:
    with conn.cursor() as cur:
        cur.execute(SUMMARIES_SQL)
        return [_summary(row) for row in cur.fetchall()]


def create_user_edition(
    conn: psycopg.Connection, name: str, fmt: str | None
) -> UserEditionSummary:
    trimmed = name.strip()
    if not trimmed:
        raise HTTPException(status_code=422, detail="name must not be empty")
    with conn.cursor() as cur:
        cur.execute(
            "insert into user_edition (name, format) values (%s, %s) returning id",
            (trimmed, fmt.strip() if isinstance(fmt, str) and fmt.strip() else None),
        )
        edition_id = cur.fetchone()[0]
    return require_user_edition(conn, edition_id)


def load_user_edition(conn: psycopg.Connection, edition_id: int) -> UserEditionDetail:
    summary = require_user_edition(conn, edition_id)
    with conn.cursor() as cur:
        cur.execute(ISSUES_SQL, (edition_id,))
        issues = [
            UserEditionIssue(
                canonical_issue_id=row[0],
                series_name=row[1],
                issue_number=row[2],
                position=row[3],
            )
            for row in cur.fetchall()
        ]
    return UserEditionDetail(
        id=summary.id,
        name=summary.name,
        format=summary.format,
        owned=summary.owned,
        issues=issues,
    )


def update_user_edition(
    conn: psycopg.Connection,
    edition_id: int,
    body: UserEditionPatch,
) -> UserEditionSummary:
    require_user_edition(conn, edition_id)
    fields = body.model_fields_set
    assignments: list[str] = []
    values: list[object] = []
    if "name" in fields:
        name = (body.name or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail="name must not be empty")
        assignments.append("name = %s")
        values.append(name)
    if "format" in fields:
        fmt = (body.format or "").strip() or None
        assignments.append("format = %s")
        values.append(fmt)
    if not assignments:
        return require_user_edition(conn, edition_id)
    assignments.append("updated_at = now()")
    values.append(edition_id)
    with conn.cursor() as cur:
        cur.execute(
            f"update user_edition set {', '.join(assignments)} where id = %s",
            tuple(values),
        )
    return require_user_edition(conn, edition_id)


def delete_user_edition(conn: psycopg.Connection, edition_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute("delete from user_edition where id = %s", (edition_id,))
        deleted = cur.rowcount
    if not deleted:
        conn.rollback()
        raise HTTPException(status_code=404, detail="user edition not found")


def set_user_edition_owned(
    conn: psycopg.Connection, edition_id: int, owned: bool
) -> UserEditionOwnedState:
    require_user_edition(conn, edition_id)
    with conn.cursor() as cur:
        cur.execute(
            "update user_edition set owned = %s, updated_at = now() where id = %s",
            (owned, edition_id),
        )
    return UserEditionOwnedState(user_edition_id=edition_id, owned=owned)


def add_user_edition_issue(
    conn: psycopg.Connection,
    edition_id: int,
    canonical_issue_id: int,
    position: int | None,
) -> tuple[UserEditionEntry, bool]:
    """Insert one issue; return the entry and whether it was newly created."""
    # The edition row is locked for the rest of the transaction so two appends
    # cannot read the same max(position) and take one slot.
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "select 1 from user_edition where id = %s for update", (edition_id,)
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="user edition not found")
        cur.execute(
            "select 1 from canonical_issue where id = %s", (canonical_issue_id,)
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="canonical issue not found")
        cur.execute(
            "select position from user_edition_issue "
            "where user_edition_id = %s and canonical_issue_id = %s",
            (edition_id, canonical_issue_id),
        )
        existing = cur.fetchone()
        if existing is not None:
            # Re-adding is not an error and does not move the entry.
            return (
                UserEditionEntry(
                    user_edition_id=edition_id,
                    canonical_issue_id=canonical_issue_id,
                    position=existing[0],
                ),
                False,
            )
        if position is None:
            cur.execute(
                "insert into user_edition_issue "
                "(user_edition_id, canonical_issue_id, position) "
                "select %s, %s, coalesce(max(position), 0) + 1 "
                "from user_edition_issue where user_edition_id = %s "
                "returning position",
                (edition_id, canonical_issue_id, edition_id),
            )
        else:
            cur.execute(
                "insert into user_edition_issue "
                "(user_edition_id, canonical_issue_id, position) "
                "values (%s, %s, %s) returning position",
                (edition_id, canonical_issue_id, position),
            )
        stored = cur.fetchone()[0]
    return (
        UserEditionEntry(
            user_edition_id=edition_id,
            canonical_issue_id=canonical_issue_id,
            position=stored,
        ),
        True,
    )


def remove_user_edition_issue(
    conn: psycopg.Connection, edition_id: int, canonical_issue_id: int
) -> None:
    require_user_edition(conn, edition_id)
    with conn.cursor() as cur:
        cur.execute("select 1 from canonical_issue where id = %s", (canonical_issue_id,))
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="canonical issue not found")
        cur.execute(
            "delete from user_edition_issue "
            "where user_edition_id = %s and canonical_issue_id = %s",
            (edition_id, canonical_issue_id),
        )
        removed = cur.rowcount
    if not removed:
        conn.rollback()
        raise HTTPException(status_code=404, detail="issue is not in that edition")


# --- D79: the first edit of a derived book forks it ------------------------
#
# `edition_issue` is GCD's statement about a printed book and a rebuild rewrites
# it, so a derived book's issue list cannot be edited in place. The first edit
# copies the book into `user_edition` — name, kind, cover and every issue, in one
# transaction — and the edit lands on the copy. From then on the copy is the book
# the owner is editing: `user_edition` is user state, nothing regenerates it, and
# deleting it removes only user rows, leaving the GCD book exactly as it was.
#
# `forked_from_edition_id` is what makes one copy enough: a second edit, or a
# second tab, finds the existing fork instead of making another one, and the Owned
# panel can draw the fork instead of the book it came from (see `editions.py`).

#: The derived book a fork copies from, locked for the rest of the transaction so
#: two first edits cannot both decide there is no fork yet.
FORK_SOURCE_SQL = f"""
select v.display_title,
       v.kind,
       exists (select 1 from user_edition_owned o where o.canonical_edition_id = e.id),
       -- D37's chain, minus nothing: the owner's jacket, else the first issue's.
       coalesce(uc.cover_url, (
           select i.cover_url
           from edition_issue ei
           join canonical_issue ci on ci.id = ei.canonical_issue_id
           join cv.issue i on i.cv_issue_id = ci.cv_issue_id
           where ei.canonical_edition_id = e.id and i.cover_url is not null
           order by {FIRST_ISSUE_ORDER} limit 1
       ))
from canonical_edition e
join v_edition v on v.edition_id = e.id
left join edition_cover uc on uc.canonical_edition_id = e.id
where e.id = %s
for update of e
"""

#: Every issue of the derived book, numbered in the order the pane prints them:
#: the numeric-aware reading order, not GCD's row order.
FORK_ISSUES_SQL = """
insert into user_edition_issue (user_edition_id, canonical_issue_id, position)
select %s,
       ei.canonical_issue_id,
       row_number() over (
           order by case when coalesce(gi.number, '') ~ '^[0-9]' then 0 else 1 end,
                    nullif(substring(coalesce(gi.number, '')
                                     from '^[0-9]+'), '')::numeric,
                    lower(coalesce(gi.number, '')),
                    ei.canonical_issue_id
       )
from edition_issue ei
join canonical_issue ci on ci.id = ei.canonical_issue_id
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
where ei.canonical_edition_id = %s
"""

FORK_EXISTS_SQL = """
select id from user_edition
where forked_from_edition_id = %s
order by id
limit 1
"""

#: P7: one set-based removal for the whole remove list — the per-id loop this
#: replaces deleted one row per id and ignored ids the fork did not hold, which
#: a single `any(...)` delete does too.
FORK_REMOVE_SQL = """
delete from user_edition_issue
where user_edition_id = %s and canonical_issue_id = any(%s)
"""

#: P7: every requested addition, in request order, with whether it is a
#: canonical issue at all — one read, so the first invalid id is named without
#: per-id SQL. `unnest ... with ordinality` keeps the request's own order.
FORK_ADD_STATUS_SQL = """
select u.issue_id,
       ci.id is not null as known
from unnest(%s::bigint[]) with ordinality as u(issue_id, ord)
left join canonical_issue ci on ci.id = u.issue_id
order by u.ord
"""

#: P7: the set-based fork append — one statement whatever the addition count.
#: Ids the fork already holds are filtered inside the statement (the per-id
#: loop skipped them with `on conflict do nothing`, kept here as the backstop),
#: and the survivors land contiguous at max(position) + 1 in request order —
#: computed after the call's removals, so a removed id that is re-added rejoins
#: at the end and the gap the removal left stays.
FORK_ADD_SQL = """
insert into user_edition_issue (user_edition_id, canonical_issue_id, position)
select %s, u.issue_id, base.max_pos + u.rn
from (
    select u.issue_id, row_number() over (order by u.ord) as rn
    from unnest(%s::bigint[]) with ordinality as u(issue_id, ord)
    where not exists (
        select 1 from user_edition_issue ui
        where ui.user_edition_id = %s and ui.canonical_issue_id = u.issue_id
    )
) u
cross join (
    select coalesce(max(position), 0) as max_pos
    from user_edition_issue
    where user_edition_id = %s
) base
on conflict (user_edition_id, canonical_issue_id) do nothing
"""


def fork_derived_edition(
    conn: psycopg.Connection,
    edition_id: int,
    add: list[int] | None = None,
    remove: list[int] | None = None,
) -> UserEditionDetail:
    """Copy a derived book into a custom one, then apply the edit that asked for it.

    Idempotent on purpose: a book that already has a fork hands back that fork with
    the change applied, so a second click (or a second tab) edits the same copy
    rather than making another. `name` is C2's display title, `format` is the kind
    word the book already carries, and the cover is the same chain the pane drew —
    the copy reads as the book, which is what a fork is for.

    P7: the removals and the additions each run as one set-based statement — the
    per-id loops this replaces ran one delete, and a read plus an insert, per id.
    """
    additions = list(dict.fromkeys(add or []))
    removals = list(dict.fromkeys(remove or []))
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(FORK_SOURCE_SQL, (edition_id,))
        source = cur.fetchone()
        if source is None:
            raise HTTPException(status_code=404, detail="canonical edition not found")
        title, kind, owned, cover = source
        cur.execute(FORK_EXISTS_SQL, (edition_id,))
        existing = cur.fetchone()
        if existing is not None:
            fork_id = existing[0]
        else:
            cur.execute(
                "insert into user_edition"
                " (name, format, owned, cover_url, forked_from_edition_id)"
                " values (%s, %s, %s, %s, %s) returning id",
                (
                    title,
                    (kind or "").strip() or None,
                    bool(owned),
                    cover,
                    edition_id,
                ),
            )
            fork_id = cur.fetchone()[0]
            cur.execute(FORK_ISSUES_SQL, (fork_id, edition_id))

        # P7: the removals in ONE statement — remove-before-add, exactly as the
        # per-id loop applied them, and just as silent about ids the fork does
        # not hold.
        if removals:
            cur.execute(FORK_REMOVE_SQL, (fork_id, removals))
        if additions:
            # One bulk read names the first invalid id in request order, before
            # anything is written; the refusal rolls the whole call back —
            # removals and a fresh copy included — as the per-id loop did.
            cur.execute(FORK_ADD_STATUS_SQL, (additions,))
            for issue_id, known in cur.fetchall():
                if not known:
                    raise HTTPException(
                        status_code=404,
                        detail=f"canonical issue {int(issue_id)} not found",
                    )
            cur.execute(FORK_ADD_SQL, (fork_id, additions, fork_id, fork_id))
    return load_user_edition(conn, fork_id)


#: P7: every requested id, in request order, with two facts in one read —
#: whether it is a canonical issue at all, and whether this book already holds
#: it. `unnest ... with ordinality` keeps the request's own order, so validating
#: a hundred ids costs the same one statement as validating one.
EDITION_BATCH_STATUS_SQL = """
select u.issue_id,
       ci.id is not null as known,
       ui.canonical_issue_id is not null as held
from unnest(%s::bigint[]) with ordinality as u(issue_id, ord)
left join canonical_issue ci on ci.id = u.issue_id
left join user_edition_issue ui
       on ui.user_edition_id = %s and ui.canonical_issue_id = u.issue_id
order by u.ord
"""

#: P7: the set-based append — one statement whatever the selection's size.
#: Positions continue at the book's current max in the array's own order, so the
#: slots land contiguous with no gaps. The caller holds the edition lock and has
#: already dropped the ids the book holds, so no conflict can arise; the primary
#: key stays the backstop.
EDITION_BATCH_APPEND_SQL = """
insert into user_edition_issue (user_edition_id, canonical_issue_id, position)
select %s, u.issue_id, base.max_pos + u.ord
from unnest(%s::bigint[]) with ordinality as u(issue_id, ord)
cross join (
    select coalesce(max(position), 0) as max_pos
    from user_edition_issue
    where user_edition_id = %s
) base
"""


def add_user_edition_issues(
    conn: psycopg.Connection, edition_id: int, canonical_issue_ids: list[int]
) -> UserEditionBatch:
    """D79: the picker's "add selected" — N issues, one transaction, one answer.

    Appends in the order the picker sent them, skipping the ones the book already
    holds (re-adding is not an error, as it is not on the single-entry route), and
    names both halves so the page can say what landed.

    P7: one bulk status read plus one set-based insert — the per-id loop this
    replaces ran two reads and an insert per id.
    """
    ordered = list(dict.fromkeys(canonical_issue_ids))
    added: list[int] = []
    skipped: list[int] = []
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "select 1 from user_edition where id = %s for update", (edition_id,)
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="user edition not found")
        if ordered:
            # The first invalid id in request order refuses the whole batch
            # before anything is written, naming it exactly as the per-id loop
            # did; held ids are skipped, never moved.
            cur.execute(EDITION_BATCH_STATUS_SQL, (ordered, edition_id))
            for issue_id, known, held in cur.fetchall():
                issue_id = int(issue_id)
                if not known:
                    raise HTTPException(
                        status_code=404,
                        detail=f"canonical issue {issue_id} not found",
                    )
                if held:
                    skipped.append(issue_id)
                else:
                    added.append(issue_id)
            if added:
                cur.execute(EDITION_BATCH_APPEND_SQL, (edition_id, added, edition_id))
    return UserEditionBatch(
        user_edition_id=edition_id, added=added, skipped=skipped
    )
