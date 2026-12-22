"""Reading lists, their entries and the reorder."""

from __future__ import annotations

import os
from datetime import datetime

import psycopg
from fastapi import (
    APIRouter,
    HTTPException,
    Response,
)
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)

from longbox.api.cv_volume_hidden import hidden_volume_ids
from longbox.api.deps import (
    Connection,
    TransportDep,
    _require_issue,
)
from longbox.api.editions import (
    load_edition_candidates,
    load_edition_contents,
)
from longbox.api.library import (
    CATALOGUE_LIMIT,
    SERIES_ISSUE_ORDER,
    ListCandidates,
    catalogue_candidates,
    load_candidates,
    shelf_volume_ids,
)
from longbox.comicvine.client import (
    BudgetExceeded,
    ComicVineClient,
    ComicVineError,
    RecordingBudget,
    RequestBudget,
)
from longbox.comicvine.volume_search import search_volumes

router = APIRouter()


# --- Reading lists ---------------------------------------------------------
#
# A list is a name and an ordered set of canonical issues. `position` is the
# display order inside the list; adding appends. Everything keys on our own ids,
# and nothing here writes a read mark: a list is a queue, not a claim about
# what has been read.


class ReadingListSummary(BaseModel):
    id: int
    name: str
    issue_count: int
    created_at: datetime
    #: D150: the count the Lists tab's left row prints beside the name — "3 / 12 read".
    read_count: int = 0


class ListPreviewIssue(BaseModel):
    """P4: the one issue an Up Next row prints — bounded fields, no body.

    The same expressions the detail read uses for the same entry, so the
    row's series name, number and cover are byte-identical to what
    GET /lists/{id} would have shown for its first unread issue.
    """

    canonical_issue_id: int
    series_name: str
    issue_number: str
    cover_url: str | None = None


class ListPreview(BaseModel):
    """P4: one Up Next reading-list row.

    The summary's own counts plus the first unread issue in stored position
    order — null when the list is caught up or empty. Nothing else: no
    created_at, no groups, no issue bodies, so the payload stays bounded
    whatever the lists hold.
    """

    id: int
    name: str
    issue_count: int
    read_count: int
    first_unread: ListPreviewIssue | None = None


class ReadingListWrite(BaseModel):
    name: str


class ReadingListIssue(BaseModel):
    canonical_issue_id: int
    series_name: str
    issue_number: str
    read: bool
    position: int
    #: D150: ComicVine's volume id, so the pane can group consecutive entries into a
    #: run and link the run to `#/volumes/<id>` — the id the route addresses, not the
    #: canonical one.
    series_id: int | None = None
    #: D150: the issue's cover, falling back to the volume's. A run row draws the first
    #: entry's cover as its thumbnail.
    cover_url: str | None = None
    #: D210: the entry's group, when the reader put it in one. Two consecutive entries
    #: of the same group fold into one row whatever volumes they come from, which is
    #: what makes a book spanning several volumes one line instead of one per series.
    group_id: int | None = None
    group_name: str | None = None
    #: D214: the book that group was made from, or null for a hand-named block and for
    #: an entry outside any group. It rides on the entry because the pane folds entries
    #: into rows without a second lookup — the same reason `group_name` is here.
    group_edition_id: int | None = None


class ReadingListGroup(BaseModel):
    """D210: a named block of entries inside one list.

    A group is the reader's own label over a stretch of the order — "Green Lantern
    Omnibus", "Batman: Murderer?" — and it may span volumes. It holds no order of its
    own: its place is the place of its entries, so `position` stays the only order.
    `issue_count` is what the row's mono count prints.

    D214: `edition_id` is the book the block was made from, when it was made from one.
    The route that adds a whole book fills it, so the pane can draw the block's title as
    a link to `#/editions?ed=<id>`; a block the reader named by hand over a selection has
    none, because a group is not always a book.
    """

    id: int
    name: str
    issue_count: int
    edition_id: int | None = None


class ReadingListDetail(BaseModel):
    id: int
    name: str
    created_at: datetime
    #: D210: the list's groups, so a pane can print a group's name even for a group
    #: whose entries a reorder has separated into more than one run.
    groups: list[ReadingListGroup] = []
    issues: list[ReadingListIssue]


class ReadingListEntryWrite(BaseModel):
    canonical_issue_id: int


class ReadingListEntry(BaseModel):
    list_id: int
    canonical_issue_id: int
    position: int


class ReadingListOrderWrite(BaseModel):
    """D139: the strict order, as every id the list holds, in the order to print them.

    The array is the list *entirely* — each id once — because a reorder is a claim about
    every row: a set that does not match what the list holds is refused by naming the
    difference, so a stale page cannot half-apply an order over rows it never saw.
    """

    canonical_issue_ids: list[int]


class ReadingListBulkResult(BaseModel):
    """D128: what a bulk add did, in the two numbers the modal prints.

    `added` counts the entries that were written and `skipped` the ones the list already
    held — the same rule the single add states with a 200, said once for a whole run.
    `positions` is what the page does not print but a test can hold: the slots the run
    took, in the order it took them, which is the only way to see that a range landed
    consecutively rather than scattered.
    """

    list_id: int
    added: int
    skipped: int
    positions: list[int] = []


class ReadingListRangeWrite(BaseModel):
    """D128: the range the picker's two number fields send.

    `from` is a Python keyword, so the field is `from_` and the alias is the name on the
    wire. `to` empty, absent or null means the one issue: the owner's rule, stated in the
    milestone — "if the second range field is empty it just takes the first number".
    """

    model_config = ConfigDict(populate_by_name=True)

    from_: str = Field(alias="from")
    to: str | None = None


class ReadingListBatchWrite(BaseModel):
    """P6: a hand-picked selection, as explicit ids in the order to apply them.

    One array per mutation request, whatever its size: the batch add appends the
    selection in this order, the batch remove deletes exactly these entries. An
    empty array is a 422 — a mutation that names nothing has nothing to do.
    """

    canonical_issue_ids: list[int] = Field(min_length=1)


LISTS_SQL = """
select l.id,
       l.name,
       (select count(*) from user_reading_list_issue li where li.list_id = l.id),
       l.created_at,
       (select count(*)
          from user_reading_list_issue li
          join user_issue_read r on r.canonical_issue_id = li.canonical_issue_id
         where li.list_id = l.id)
from user_reading_list l
order by l.name, l.id
"""

#: P4: how many lists an Up Next preview carries — the page's own cap, enforced
#: in SQL so lists past the sixth are never read at all.
PREVIEW_LIMIT = 6

#: P4: the first six lists in exactly GET /lists' order, with the same two
#: count expressions, so a preview row's counts are the summary's counts.
LIST_PREVIEWS_SQL = """
select l.id,
       l.name,
       (select count(*) from user_reading_list_issue li where li.list_id = l.id),
       (select count(*)
          from user_reading_list_issue li
          join user_issue_read r on r.canonical_issue_id = li.canonical_issue_id
         where li.list_id = l.id)
from user_reading_list l
order by l.name, l.id
limit %s
"""

#: P4: each previewed list's first unread issue in stored position order, one
#: statement for all six lists. `distinct on` keeps the first row per list
#: under the detail read's own ordering (`position, canonical_issue_id`), and
#: `r.read_at is null` after the left join is exactly the detail's
#: `r.read_at is not null as read` negated — a list with no unread issue
#: simply contributes no row. The name, number and cover expressions are the
#: detail's own, so the preview agrees with GET /lists/{id} byte for byte.
LIST_PREVIEW_FIRST_UNREAD_SQL = """
select distinct on (li.list_id)
       li.list_id,
       li.canonical_issue_id,
       coalesce(
           nullif(cs.name, ''),
           nullif(cv.name, ''),
           'Unknown series'
       ) as series_name,
       coalesce(gi.number, cvi.issue_number, '') as issue_number,
       coalesce(uc.cover_url, nullif(cvi.cover_url, ''))
from user_reading_list_issue li
join canonical_issue ci on ci.id = li.canonical_issue_id
left join canonical_series cs on cs.id = ci.canonical_series_id
left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
left join user_issue_read r on r.canonical_issue_id = ci.id
left join user_reading_list_group g on g.id = li.group_id
left join edition_cover uc on uc.canonical_edition_id = g.edition_id
where li.list_id = any(%s::bigint[])
  and r.read_at is null
order by li.list_id, li.position, li.canonical_issue_id
"""


LIST_ISSUES_SQL = """
select li.canonical_issue_id,
       coalesce(
           nullif(cs.name, ''),
           nullif(cv.name, ''),
           'Unknown series'
       ) as series_name,
       -- D13: an issue with no GCD side prints the number ComicVine gave it
       -- instead of an empty cell.
       coalesce(gi.number, cvi.issue_number, '') as issue_number,
       r.read_at is not null as read,
       li.position,
       -- D150: the volume the entry came from, so consecutive entries of one volume
       -- collapse into a run row; and the issue's own cover, which is the thumbnail.
       -- `cv.volume` holds no cover (a volume's picture is its first issue's), so an
       -- issue with no image draws the card's monogram rather than a borrowed cover.
       --
       -- D214: a book's block wears the book's jacket. The expression is History's and
       -- the Editions page's — the owner's stored cover first, the issue's own under it —
       -- so a book the owner put a cover on looks the same in all three places. For an
       -- entry outside a group, and for a block the reader named by hand, `g.edition_id`
       -- is null, the join yields null, and this falls back to the plain issue cover: one
       -- expression answers both cases.
       cs.cv_volume_id,
       coalesce(uc.cover_url, nullif(cvi.cover_url, '')),
       -- D210: the entry's group, and the name it was given. Both are null for an
       -- entry the reader never grouped, which is the ordinary state.
       li.group_id,
       g.name,
       -- D214: the book, so the pane can open it from the row and so the cover above has
       -- a reason to be the book's.
       g.edition_id
from user_reading_list_issue li
join canonical_issue ci on ci.id = li.canonical_issue_id
left join canonical_series cs on cs.id = ci.canonical_series_id
left join cv.volume cv on cv.cv_volume_id = cs.cv_volume_id
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
left join user_issue_read r on r.canonical_issue_id = ci.id
left join user_reading_list_group g on g.id = li.group_id
left join edition_cover uc on uc.canonical_edition_id = g.edition_id
where li.list_id = %s
order by li.position, li.canonical_issue_id
"""


#: D210: one list's groups, with what each holds. A group exists exactly while it holds
#: at least one issue — the prune deletes the rest — so the join is inner and the count is
#: the server's answer rather than a locally counted guess. D214: the book, when the block
#: was made from one.
LIST_GROUPS_SQL = """
select g.id,
       g.name,
       count(li.canonical_issue_id),
       g.edition_id
from user_reading_list_group g
join user_reading_list_issue li on li.group_id = g.id
where g.list_id = %s
group by g.id, g.name, g.edition_id
order by g.id
"""


#: P6: every requested id, in request order, with two facts in one read —
#: whether it is a canonical issue at all, and whether this list holds it.
#: `unnest ... with ordinality` keeps the request's own order, so validating a
#: hundred ids costs the same one statement as validating one, and the answer
#: needs no second pass to restore the order.
BATCH_STATUS_SQL = """
select u.issue_id,
       ci.id is not null as known,
       li.canonical_issue_id is not null as held
from unnest(%s::bigint[]) with ordinality as u(issue_id, ord)
left join canonical_issue ci on ci.id = u.issue_id
left join user_reading_list_issue li
       on li.list_id = %s and li.canonical_issue_id = u.issue_id
order by u.ord
"""


#: P6: the set-based append — one statement whatever the selection's size.
#: Positions continue at the list's current max in the array's own order
#: (`with ordinality`), so the slots land contiguous with no gaps. The caller
#: holds the list lock and has already dropped the ids the list holds, so no
#: conflict can arise; the unique index stays the backstop. P7: `group_id` rides
#: along, so the book routes file their whole run under the block they named.
BATCH_APPEND_SQL = """
insert into user_reading_list_issue (list_id, canonical_issue_id, position, group_id)
select %s, u.issue_id, base.max_pos + u.ord, %s
from unnest(%s::bigint[]) with ordinality as u(issue_id, ord)
cross join (
    select coalesce(max(position), 0) as max_pos
    from user_reading_list_issue
    where list_id = %s
) base
returning canonical_issue_id, position
"""


def _require_list(conn: psycopg.Connection, list_id: int) -> tuple[str, datetime]:
    with conn.cursor() as cur:
        cur.execute(
            "select name, created_at from user_reading_list where id = %s",
            (list_id,),
        )
        row = cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="reading list not found")
    return row[0], row[1]


def _list_detail(conn: psycopg.Connection, list_id: int) -> ReadingListDetail:
    name, created_at = _require_list(conn, list_id)
    with conn.cursor() as cur:
        cur.execute(LIST_ISSUES_SQL, (list_id,))
        issues = [
            ReadingListIssue(
                canonical_issue_id=row[0],
                series_name=row[1],
                issue_number=row[2],
                read=row[3],
                position=row[4],
                series_id=row[5],
                cover_url=row[6],
                group_id=row[7],
                group_name=row[8],
                group_edition_id=row[9],
            )
            for row in cur.fetchall()
        ]
        cur.execute(LIST_GROUPS_SQL, (list_id,))
        groups = [
            ReadingListGroup(
                id=row[0], name=row[1], issue_count=row[2], edition_id=row[3]
            )
            for row in cur.fetchall()
        ]
    return ReadingListDetail(
        id=list_id, name=name, created_at=created_at, groups=groups, issues=issues
    )


def _series_run(
    conn: psycopg.Connection, canonical_series_id: int
) -> list[tuple[int, str]]:
    """Every issue of one series, as `(canonical_issue_id, printed number)` in run order.

    The range controls resolve numbers against *this* list, so the numbers a person types
    and the order the appends land in come from one query. A series that does not exist is
    a 404 rather than an empty run, because "add all" of nothing and "no such series" are
    different answers.
    """
    with conn.cursor() as cur:
        cur.execute(
            "select 1 from canonical_series where id = %s", (canonical_series_id,)
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="canonical series not found")
        cur.execute(SERIES_RUN_SQL, (canonical_series_id,))
        return [(int(row[0]), str(row[1] or "")) for row in cur.fetchall()]


def _run_index(run: list[tuple[int, str]], wanted: str) -> int:
    """Where in the run that printed number sits, or a 404 that names the run.

    `#5` and `5` are the same question, exactly as the picker's search treats them. The
    refusal quotes the first and last number so a typo is answerable without opening the
    volume: "its issues run #1 to #11" tells a reader what to type instead.
    """
    number = wanted.strip().lstrip("#").strip()
    if not number:
        raise HTTPException(status_code=422, detail="an issue number is required")
    for index, (_, printed) in enumerate(run):
        if printed.strip() == number:
            return index
    first = run[0][1] or "?"
    last = run[-1][1] or "?"
    raise HTTPException(
        status_code=404,
        detail=f"issue #{number} is not in that series; its issues run #{first} to #{last}",
    )


#: D210: a list's group, by the name the reader would read. Display titles are unique
#: across the catalogue, so a name is a book — but the lookup is per list, because two
#: lists are two reading orders.
GROUP_NAMED_SQL = """
select id from user_reading_list_group
where list_id = %s and lower(name) = lower(%s)
order by id
limit 1
"""


#: D210: drop the groups that hold nothing.
#:
#: A group is created before its entries are appended, and pruned after an entry is
#: removed, so the invariant is one sentence: a group exists exactly while it holds at
#: least one issue. Called inside the caller's transaction, under the list's lock, so the
#: count it reads cannot be overtaken by a concurrent append.
PRUNE_GROUPS_SQL = """
delete from user_reading_list_group g
where g.list_id = %s
  and not exists (
      select 1 from user_reading_list_issue li where li.group_id = g.id
  )
"""


def _group_for(
    cur: psycopg.Cursor,
    list_id: int,
    name: str,
    group_edition_id: int | None = None,
) -> int:
    """The group with this name in this list, created when there is none.

    D210: reusing the name is what makes "come back to the omnibus" work. Adding the same
    book — or naming the same block twice — lands in one group, so the reader's second
    pass is the same book resumed rather than a second book with an identical title.

    D214: a block that was made from a book carries it. Reusing a block the reader already
    named with the book's own title *adopts* the link rather than making a second row
    beside theirs, and `coalesce` keeps a link the block already had — display titles are
    unique across the catalogue, so two different books cannot arrive under one name.
    """
    cur.execute(GROUP_NAMED_SQL, (list_id, name))
    row = cur.fetchone()
    if row is not None:
        group_id = int(row[0])
        if group_edition_id is not None:
            cur.execute(
                "update user_reading_list_group"
                " set edition_id = coalesce(edition_id, %s)"
                " where id = %s",
                (group_edition_id, group_id),
            )
        return group_id
    cur.execute(
        "insert into user_reading_list_group (list_id, name, edition_id) "
        "values (%s, %s, %s) returning id",
        (list_id, name, group_edition_id),
    )
    return int(cur.fetchone()[0])


def _append_run(
    conn: psycopg.Connection,
    list_id: int,
    issue_ids: list[int],
    group_name: str | None = None,
    group_edition_id: int | None = None,
) -> list[int]:
    """Append these issues at the end of the list, in this order; return the slots taken.

    The list row is locked for the transaction exactly as the single add locks it, so two
    bulk adds cannot read the same `max(position)` and take one slot between them. The
    unique key settles the rest: an issue the list already holds is skipped, never moved,
    which is the single add's rule stated once for a whole run.

    D210: when a `group_name` is given, the run is filed under a group of that name —
    reused when the list already has one, created when it does not — so a book added
    twice is one block and not two. An issue the list already holds **ungrouped** is
    adopted into the group rather than skipped, so adding a book groups the issues a
    reader had already put on the list one volume at a time. An entry the reader put in
    *another* group is left where they put it: adding a book never steals an issue from a
    group the reader chose. Group creation, adoption and the append are one transaction
    under one lock, so no empty group survives a failure between them.

    D214: `group_edition_id` is the book the block is. It rides on the group, which is
    what lets the pane open the book from the row and the row's cover be the book's.

    P7: the append itself is one bulk read of what the list holds plus one set-based
    insert — the per-issue loop this replaces ran one insert per id.
    """
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "select 1 from user_reading_list where id = %s for update", (list_id,)
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="reading list not found")
        group_id = None
        if group_name is not None:
            group_id = _group_for(cur, list_id, group_name, group_edition_id)
            cur.execute(
                "update user_reading_list_issue"
                " set group_id = %s"
                " where list_id = %s"
                "   and group_id is null"
                "   and canonical_issue_id = any(%s)",
                (group_id, list_id, issue_ids),
            )
        # One bulk read of what the list already holds, in request order, then
        # one set-based insert. Held ids are dropped here (skipped, never moved,
        # which is the single add's rule) and a repeat inside the run counts
        # once; the survivors land contiguous at max(position) + 1 in the run's
        # own order. The list lock makes the read and the write one atomic
        # claim, so the old loop's `on conflict do nothing` backstop cannot
        # fire; the unique index stays the backstop of last resort.
        cur.execute(BATCH_STATUS_SQL, (issue_ids, list_id))
        seen: set[int] = set()
        fresh: list[int] = []
        for issue_id, _known, held in cur.fetchall():
            issue_id = int(issue_id)
            if held or issue_id in seen:
                continue
            seen.add(issue_id)
            fresh.append(issue_id)
        positions = _append_selection(cur, list_id, fresh, group_id=group_id)
        if group_id is not None:
            # Every issue was already held in another group, so the group this call named
            # holds nothing: the prune takes it back inside this transaction.
            cur.execute(PRUNE_GROUPS_SQL, (list_id,))
    conn.commit()
    return positions


def _bulk_result(
    conn: psycopg.Connection, list_id: int, run_size: int, positions: list[int]
) -> ReadingListBulkResult:
    return ReadingListBulkResult(
        list_id=list_id,
        added=len(positions),
        skipped=run_size - len(positions),
        positions=positions,
    )


def _append_selection(
    cur: psycopg.Cursor,
    list_id: int,
    issue_ids: list[int],
    group_id: int | None = None,
) -> list[int]:
    """P6: append these issues at the end of the list, in this order, in ONE statement.

    The set-based sibling of `_append_run`'s per-issue loop, which P7 moved the
    existing bulk routes onto. The caller holds the list's lock inside its own
    transaction and has already validated the ids and dropped the ones the list
    holds; this helper only writes. It answers the slots taken in the order the
    ids were given — `returning` rows are not guaranteed to arrive in insert
    order, so the map is rebuilt by id rather than trusted. P7: `group_id` files
    the whole run under one block, which is what the book routes need.
    """
    if not issue_ids:
        return []
    cur.execute(BATCH_APPEND_SQL, (list_id, group_id, issue_ids, list_id))
    by_id = {int(row[0]): int(row[1]) for row in cur.fetchall()}
    return [by_id[issue_id] for issue_id in issue_ids]


#: D128: one series' whole run, in the order the issue lists print it. The key is
#: `SERIES_ISSUE_ORDER` and not a text sort: `#10` has to follow `#9` and `#10.5` has to
#: sit between them, which is the same rule the volume page and the Library obey.
SERIES_RUN_SQL = f"""
select ci.id,
       coalesce(gi.number, cvi.issue_number, '') as issue_number
from canonical_issue ci
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
where ci.canonical_series_id = %s
order by {SERIES_ISSUE_ORDER}
"""


#: D151: one volume's run, as step 2's Pick draws it — the number, the year, whether
#: the reader has it, and whether the list already holds it. The list join is left, not
#: inner: a held issue must still be drawn, labelled and refused rather than disappear.
PICKS_SQL = f"""
select ci.id,
       coalesce(gi.number, cvi.issue_number, '') as issue_number,
       substring(
           coalesce(gi.key_date, cvi.cover_date)::text from '^[0-9]{{4}}'
       ) as year,
       r.canonical_issue_id is not null as read,
       li.canonical_issue_id is not null as in_list
from canonical_issue ci
left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
left join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
left join user_issue_read r on r.canonical_issue_id = ci.id
left join user_reading_list_issue li
       on li.canonical_issue_id = ci.id and li.list_id = %s
where ci.canonical_series_id = %s
order by {SERIES_ISSUE_ORDER}
"""


class ListPickIssue(BaseModel):
    """One pill in step 2's Pick tab."""

    canonical_issue_id: int
    issue_number: str
    year: str | None
    read: bool
    #: Already in this list: labelled, and not selectable (the server would skip it).
    in_list: bool


def load_list_previews(conn: psycopg.Connection) -> list[ListPreview]:
    """P4: the first six lists in server order, with counts and first unread.

    Two statements whatever the data holds — the bounded list read, then one
    first-unread read over those ids as a single array parameter. Never
    per-list SQL, and lists past the sixth are not read at all.
    """
    with conn.cursor() as cur:
        cur.execute(LIST_PREVIEWS_SQL, (PREVIEW_LIMIT,))
        rows = cur.fetchall()
        ids = [int(row[0]) for row in rows]
        cur.execute(LIST_PREVIEW_FIRST_UNREAD_SQL, (ids,))
        first_unread = {int(row[0]): row for row in cur.fetchall()}
    previews: list[ListPreview] = []
    for row in rows:
        list_id = int(row[0])
        unread = first_unread.get(list_id)
        previews.append(
            ListPreview(
                id=list_id,
                name=str(row[1]),
                issue_count=int(row[2]),
                read_count=int(row[3]),
                first_unread=(
                    ListPreviewIssue(
                        canonical_issue_id=int(unread[1]),
                        series_name=str(unread[2]),
                        issue_number=str(unread[3]),
                        cover_url=unread[4],
                    )
                    if unread is not None
                    else None
                ),
            )
        )
    return previews


@router.get("/lists", response_model=list[ReadingListSummary])
def get_lists(conn: Connection) -> list[ReadingListSummary]:
    with conn.cursor() as cur:
        cur.execute(LISTS_SQL)
        return [
            ReadingListSummary(
                id=row[0],
                name=row[1],
                issue_count=row[2],
                created_at=row[3],
                read_count=row[4],
            )
            for row in cur.fetchall()
        ]


@router.get("/lists/previews", response_model=list[ListPreview])
def get_list_previews(conn: Connection) -> list[ListPreview]:
    """P4: Up Next's whole reading-lists section in one bounded read.

    Declared before `/lists/{list_id}` so the literal path wins over the
    parameterised one. Behind the same session gate as every other route;
    the ordinary list API is unchanged. No ComicVine call.
    """
    return load_list_previews(conn)


@router.post("/lists", response_model=ReadingListSummary, status_code=201)
def create_list(
    conn: Connection,
    body: ReadingListWrite,
) -> ReadingListSummary:
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="name must not be empty")
    with conn.cursor() as cur:
        try:
            cur.execute(
                "insert into user_reading_list (name) values (%s) "
                "returning id, name, created_at",
                (name,),
            )
        except psycopg.errors.UniqueViolation:
            # Nothing was written: the transaction is rolled back here, and the
            # unique index stays the backstop for a racing insert.
            conn.rollback()
            raise HTTPException(
                status_code=409, detail="a reading list with that name already exists"
            ) from None
        list_id, stored_name, created_at = cur.fetchone()
    conn.commit()
    return ReadingListSummary(
        id=list_id, name=stored_name, issue_count=0, created_at=created_at
    )


@router.patch("/lists/{list_id}", response_model=ReadingListSummary)
def rename_list(
    list_id: int,
    conn: Connection,
    body: ReadingListWrite,
) -> ReadingListSummary:
    """D150: the detail pane's overflow menu renames a list in place.

    Same two refusals as `POST /lists`, for the same reasons: an empty name is 422 and a
    name another list already holds is 409 (the unique index is the backstop, not the
    check). The entries are not touched, so the counts come back with the new name.
    """
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="name must not be empty")
    with conn.cursor() as cur:
        cur.execute(
            "select 1 from user_reading_list where id = %s", (list_id,)
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="reading list not found")
        try:
            cur.execute(
                "update user_reading_list set name = %s where id = %s "
                "returning name, created_at",
                (name, list_id),
            )
        except psycopg.errors.UniqueViolation:
            conn.rollback()
            raise HTTPException(
                status_code=409, detail="a reading list with that name already exists"
            ) from None
        stored_name, created_at = cur.fetchone()
        cur.execute(
            "select count(*), count(r.canonical_issue_id) "
            "from user_reading_list_issue li "
            "left join user_issue_read r on r.canonical_issue_id = li.canonical_issue_id "
            "where li.list_id = %s",
            (list_id,),
        )
        issue_count, read_count = cur.fetchone()
    conn.commit()
    return ReadingListSummary(
        id=list_id,
        name=stored_name,
        issue_count=issue_count,
        read_count=read_count,
        created_at=created_at,
    )


@router.get("/lists/{list_id}", response_model=ReadingListDetail)
def get_list(list_id: int, conn: Connection) -> ReadingListDetail:
    return _list_detail(conn, list_id)


@router.delete("/lists/{list_id}", status_code=204)
def delete_list(list_id: int, conn: Connection) -> Response:
    with conn.cursor() as cur:
        cur.execute("delete from user_reading_list where id = %s", (list_id,))
        deleted = cur.rowcount
    if not deleted:
        conn.rollback()
        raise HTTPException(status_code=404, detail="reading list not found")
    conn.commit()
    return Response(status_code=204)


@router.post("/lists/{list_id}/issues", response_model=ReadingListEntry)
def add_list_issue(
    list_id: int,
    conn: Connection,
    response: Response,
    body: ReadingListEntryWrite,
) -> ReadingListEntry:
    # The list row is locked for the rest of the transaction so two appends
    # cannot read the same max(position) and take one slot.
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "select 1 from user_reading_list where id = %s for update", (list_id,)
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="reading list not found")
        cur.execute(
            "select 1 from canonical_issue where id = %s", (body.canonical_issue_id,)
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="canonical issue not found")
        cur.execute(
            "select position from user_reading_list_issue "
            "where list_id = %s and canonical_issue_id = %s",
            (list_id, body.canonical_issue_id),
        )
        existing = cur.fetchone()
        if existing is not None:
            # Re-adding is not an error and does not move the entry.
            response.status_code = 200
            return ReadingListEntry(
                list_id=list_id,
                canonical_issue_id=body.canonical_issue_id,
                position=existing[0],
            )
        cur.execute(
            "insert into user_reading_list_issue "
            "(list_id, canonical_issue_id, position) "
            "select %s, %s, coalesce(max(position), 0) + 1 "
            "from user_reading_list_issue where list_id = %s "
            "returning position",
            (list_id, body.canonical_issue_id, list_id),
        )
        position = cur.fetchone()[0]
    conn.commit()
    # The route declares 201, but an injected Response starts at 200 and wins
    # over the decorator, so the new-entry path sets it back explicitly.
    response.status_code = 201
    return ReadingListEntry(
        list_id=list_id,
        canonical_issue_id=body.canonical_issue_id,
        position=position,
    )


@router.post(
    "/lists/{list_id}/issues/batch",
    response_model=ReadingListBulkResult,
)
def add_list_issues_batch(
    list_id: int,
    conn: Connection,
    body: ReadingListBatchWrite,
) -> ReadingListBulkResult:
    """P6: append a hand-picked selection in ONE request, atomically.

    Every id is validated in bulk before anything is written: an id that is not
    a canonical issue refuses the whole selection — 404 naming them — and no
    partial selection is saved. Ids the list already holds are skipped, never
    moved, and a repeat inside the request counts once; `skipped` states both,
    the single add's 200 and the series routes' counts said once for the whole
    selection. The list row is locked once, the insert is one set-based
    statement, and the slots land contiguous in the selection's own order.
    """
    requested = [int(issue_id) for issue_id in body.canonical_issue_ids]
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "select 1 from user_reading_list where id = %s for update", (list_id,)
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="reading list not found")
        cur.execute(BATCH_STATUS_SQL, (requested, list_id))
        rows = cur.fetchall()
        unknown = sorted({int(row[0]) for row in rows if not row[1]})
        if unknown:
            raise HTTPException(
                status_code=404, detail=f"canonical issue not found: {unknown}"
            )
        seen: set[int] = set()
        fresh: list[int] = []
        for issue_id, _known, held in rows:
            issue_id = int(issue_id)
            if held or issue_id in seen:
                continue
            seen.add(issue_id)
            fresh.append(issue_id)
        positions = _append_selection(cur, list_id, fresh)
    conn.commit()
    return ReadingListBulkResult(
        list_id=list_id,
        added=len(positions),
        skipped=len(requested) - len(positions),
        positions=positions,
    )


@router.delete("/lists/{list_id}/issues/batch", status_code=204)
def remove_list_issues_batch(
    list_id: int,
    conn: Connection,
    body: ReadingListBatchWrite,
) -> Response:
    """P6: remove a multi-entry selection in ONE request, atomically.

    Declared before `/lists/{list_id}/issues/{issue_id}` so the literal path
    wins over the parameterised one. Every named entry must be on this list: an
    id that is not a canonical issue, or that the list does not hold, refuses
    the whole removal — 404 naming them — and nothing partial is deleted. A
    repeat inside the request counts once. The list row is locked once, the
    delete is one statement over the whole set, and the compaction and the
    group prune each run exactly once, under the same lock the single remove
    takes.
    """
    requested = [int(issue_id) for issue_id in body.canonical_issue_ids]
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "select 1 from user_reading_list where id = %s for update", (list_id,)
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="reading list not found")
        cur.execute(BATCH_STATUS_SQL, (requested, list_id))
        rows = cur.fetchall()
        unknown = sorted({int(row[0]) for row in rows if not row[1]})
        if unknown:
            raise HTTPException(
                status_code=404, detail=f"canonical issue not found: {unknown}"
            )
        missing = sorted({int(row[0]) for row in rows if row[1] and not row[2]})
        if missing:
            raise HTTPException(
                status_code=404, detail=f"issue is not in that list: {missing}"
            )
        targets = sorted({int(row[0]) for row in rows if row[2]})
        cur.execute(
            "delete from user_reading_list_issue"
            " where list_id = %s and canonical_issue_id = any(%s)",
            (list_id, targets),
        )
        _compact_positions(cur, list_id)
        # D210: the removed entries may have been a group's last, so the prune
        # runs under the same lock the delete took.
        cur.execute(PRUNE_GROUPS_SQL, (list_id,))
    conn.commit()
    return Response(status_code=204)


@router.post(
    "/lists/{list_id}/series/{canonical_series_id}/all",
    response_model=ReadingListBulkResult,
)
def add_list_series_all(
    list_id: int, canonical_series_id: int, conn: Connection
) -> ReadingListBulkResult:
    """D128: append a whole series' run — the owner's "click add all next to it".

    The whole volume, in the order its issue list prints, skipping whatever the list
    already holds. Idempotent: a second call adds 0 and skips every issue, which is the
    single add's 200 stated as a count.
    """
    _require_list(conn, list_id)
    run = _series_run(conn, canonical_series_id)
    if not run:
        raise HTTPException(status_code=404, detail="that series has no issues")
    positions = _append_run(conn, list_id, [issue_id for issue_id, _ in run])
    return _bulk_result(conn, list_id, len(run), positions)


@router.post(
    "/lists/{list_id}/series/{canonical_series_id}/range",
    response_model=ReadingListBulkResult,
)
def add_list_series_range(
    list_id: int,
    canonical_series_id: int,
    conn: Connection,
    body: ReadingListRangeWrite,
) -> ReadingListBulkResult:
    """D128: append a numbered run of one series — "#a to #b", or just "#a".

    The numbers are the printed ones and they resolve against the series' own run, so the
    slice is whatever sits between those two issues *in the list's order*; reversed input
    is not an error, it is a range written the other way round, so `10` to `2` appends
    `2`-`10`. Unknown numbers 404 naming the range that would have worked.
    """
    _require_list(conn, list_id)
    run = _series_run(conn, canonical_series_id)
    if not run:
        raise HTTPException(status_code=404, detail="that series has no issues")
    start = _run_index(run, body.from_)
    end = _run_index(run, body.to) if (body.to or "").strip() else start
    low, high = min(start, end), max(start, end)
    chosen = [issue_id for issue_id, _ in run[low : high + 1]]
    positions = _append_run(conn, list_id, chosen)
    return _bulk_result(conn, list_id, len(chosen), positions)


@router.post(
    "/lists/{list_id}/editions/{edition_id}/all",
    response_model=ReadingListBulkResult,
)
def add_list_edition_all(
    list_id: int, edition_id: int, conn: Connection
) -> ReadingListBulkResult:
    """D168: append a whole book — every issue it reprints, across every volume.

    The owner's arc, in one click: "Superman: Up, Up and Away" is a book whose contents
    run through Action Comics and Superman, so no volume row could ever answer it and
    adding it issue by issue is what he was complaining about. The expansion is
    `load_edition_contents` — the same read the edition page draws from — flattened in
    reading order: the groups the pane prints, each in its own order. So the run lands as
    one contiguous block whose volumes appear as runs, which is D150's row shape.

    D210: the block is *named*. The book's own title becomes a group in the list, and
    every issue the run appends is filed under it, so the book draws as one row ("Batman:
    Murderer? · Trade · 5 issues") instead of five entries the reader has to re-recognise
    from the numbers. Adding the same book again reuses the group — the reader who comes
    back to an omnibus after unrelated issues adds to the one block, not a second one with
    the same name — and adopts the book's issues a reader had already added ungrouped.

    Idempotent like the series routes: a second call adds 0 and skips every issue. An
    unknown book is a 404, and a book with no issues is a different 404 — "add all of
    nothing" is not a successful add.

    D214: the block is not only named after the book, it *is* the book — the group records
    the edition it was made from, so the pane's row opens `#/editions?ed=<id>` and the
    row's thumbnail is the jacket the owner set for it (the list's own query resolves the
    cover with History's and the Editions page's expression).

    Custom books (`user_edition`) are not addressable here: their ids are a separate space
    from `canonical_edition`'s, and step 1's Editions group only offers the derived shelf.
    """
    _require_list(conn, list_id)
    payload = load_edition_contents(conn, edition_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="edition not found")
    run: list[int] = []
    seen: set[int] = set()
    for group in payload.groups:
        for issue in group.issues:
            if issue.canonical_issue_id in seen:
                continue
            seen.add(issue.canonical_issue_id)
            run.append(issue.canonical_issue_id)
    if not run:
        raise HTTPException(status_code=404, detail="that edition has no issues")
    positions = _append_run(
        conn,
        list_id,
        run,
        group_name=payload.display_title,
        group_edition_id=edition_id,
    )
    return _bulk_result(conn, list_id, len(run), positions)


@router.get("/lists/{list_id}/candidates", response_model=ListCandidates)
def list_candidates(
    list_id: int, conn: Connection, transport: TransportDep, q: str = ""
) -> ListCandidates:
    """D151/D157: step 1 — the shelf's volumes, then ComicVine's catalogue.

    Volume names only, never issues: the owner typed "Batman" and got #52 and "Absolute
    Batman", which is an issue search answering a question about volumes. `in_list` is
    what the row's badge reads, and filtering by it is the chip's job, not a third route.

    D157: the second group is the whole catalogue. It is a real ComicVine call, so it
    only happens for a non-empty term, only when one call can be paid for, and a budget
    refusal is an empty group rather than an error — the shelf's rows are still the
    useful half of the answer. Nothing local changes: the shelf group is the same query
    it always was, read before any call.
    """
    # D168: the editions group is local data, so it is read before any call and is
    # present in every answer — an arc that spans volumes is found by name, not by
    # paying ComicVine to look for it.
    _require_list(conn, list_id)
    shelf = load_candidates(conn, list_id, q)
    editions = load_edition_candidates(conn, list_id, q)
    term = q.strip()
    if not term:
        return ListCandidates(shelf=shelf, catalogue=[], editions=editions)
    api_key = os.environ.get("COMICVINE_API_KEY")
    if transport is None and not api_key:
        return ListCandidates(shelf=shelf, catalogue=[], editions=editions)
    budget = (
        RecordingBudget()
        if transport is not None
        else RequestBudget(conn, wait_on_limit=False, max_calls=1)
    )
    client = ComicVineClient(api_key or "recorded", transport=transport, budget=budget)
    try:
        payload = search_volumes(client, term, CATALOGUE_LIMIT)
    except (BudgetExceeded, ComicVineError):
        return ListCandidates(shelf=shelf, catalogue=[], editions=editions)
    return ListCandidates(
        shelf=shelf,
        # D218: the catalogue group is a ComicVine reply, so an ignored volume is
        # filtered out of it in Python — a wrong pull is not offered again.
        catalogue=catalogue_candidates(
            payload, shelf_volume_ids(conn), CATALOGUE_LIMIT, hidden_volume_ids(conn)
        ),
        editions=editions,
    )


@router.get(
    "/lists/{list_id}/series/{canonical_series_id}/issues",
    response_model=list[ListPickIssue],
)
def list_series_issues(
    list_id: int, canonical_series_id: int, conn: Connection
) -> list[ListPickIssue]:
    """D151: step 2's Pick — one volume's run, with read state and the list's holdings."""
    _require_list(conn, list_id)
    with conn.cursor() as cur:
        cur.execute(
            "select 1 from canonical_series where id = %s", (canonical_series_id,)
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="canonical series not found")
        cur.execute(PICKS_SQL, (list_id, canonical_series_id))
        rows = cur.fetchall()
    return [
        ListPickIssue(
            canonical_issue_id=row[0],
            issue_number=row[1],
            year=row[2],
            read=row[3],
            in_list=row[4],
        )
        for row in rows
    ]


@router.delete("/lists/{list_id}/issues/{issue_id}", status_code=204)
def remove_list_issue(list_id: int, issue_id: int, conn: Connection) -> Response:
    """Remove one entry, and close the hole it leaves.

    D139's rule, pinned in `tests/test_list_order.py`: `position` is a rank, not a slot
    number, so removing the third of five leaves four rows numbered 1..4. Without that,
    a reader who removed an issue watched every later row keep a number that no longer
    said anything, and the up/down buttons would have had to swap two non-adjacent
    integers to move one row one step.
    """
    _require_list(conn, list_id)
    _require_issue(conn, issue_id)
    with conn.transaction(), conn.cursor() as cur:
        # The same lock the adds take: a compaction that runs beside an append could
        # renumber the row the append just placed.
        cur.execute(
            "select 1 from user_reading_list where id = %s for update", (list_id,)
        )
        cur.execute(
            "delete from user_reading_list_issue "
            "where list_id = %s and canonical_issue_id = %s",
            (list_id, issue_id),
        )
        if not cur.rowcount:
            raise HTTPException(status_code=404, detail="issue is not in that list")
        _compact_positions(cur, list_id)
        # D210: the entry may have been a group's last, so the prune runs under the same
        # lock the delete took — a group whose entries are gone is deleted, never left to
        # linger as a row that holds nothing.
        cur.execute(PRUNE_GROUPS_SQL, (list_id,))
    conn.commit()
    return Response(status_code=204)


def _compact_positions(cur: psycopg.Cursor, list_id: int) -> None:
    """Renumber one list's entries 1..n in their current order.

    `added_at` never decides anything: the order is `position`, and ties — old rows
    written before D139 compacted, or a transient state inside a rewrite — break by
    canonical id so the result is the same every time it runs.
    """
    cur.execute(
        "update user_reading_list_issue li"
        " set position = ordered.rank"
        " from (select canonical_issue_id,"
        "              row_number() over ("
        "                  order by position, canonical_issue_id"
        "              ) as rank"
        "       from user_reading_list_issue"
        "       where list_id = %s) ordered"
        " where li.list_id = %s"
        "   and li.canonical_issue_id = ordered.canonical_issue_id"
        "   and li.position <> ordered.rank",
        (list_id, list_id),
    )


@router.put("/lists/{list_id}/order", response_model=ReadingListDetail)
def reorder_list(
    list_id: int, conn: Connection, body: ReadingListOrderWrite
) -> ReadingListDetail:
    """D139: rewrite the whole order in one transaction, and answer the new one.

    The list row is locked for the transaction exactly as the adds lock it, because an
    order is a statement about every row the list holds: a concurrent append must not
    land between the read and the rewrite. The ids must be precisely the list's set —
    the same ids, each once — and a mismatch is a 400 that names what is missing and
    what does not belong, rather than a silent partial rewrite.

    Positions come out contiguous 1..n, which is what `remove` compacts to and what the
    bulk appends extend, so there is one rule for what a position means.
    """
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "select 1 from user_reading_list where id = %s for update", (list_id,)
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="reading list not found")
        cur.execute(
            "select canonical_issue_id from user_reading_list_issue where list_id = %s",
            (list_id,),
        )
        held = {int(row[0]) for row in cur.fetchall()}
        wanted = [int(issue_id) for issue_id in body.canonical_issue_ids]
        times: dict[int, int] = {}
        for issue_id in wanted:
            times[issue_id] = times.get(issue_id, 0) + 1
        duplicates = sorted(issue_id for issue_id, count in times.items() if count > 1)
        missing = sorted(held - set(times))
        extra = sorted(set(times) - held)
        if duplicates or missing or extra:
            reasons: list[str] = []
            if duplicates:
                reasons.append(f"it names {duplicates} more than once")
            if missing:
                reasons.append(f"it is missing {missing}")
            if extra:
                reasons.append(f"it names {extra}, which the list does not hold")
            raise HTTPException(
                status_code=400,
                detail="the order must be every issue in the list, once: "
                + "; ".join(reasons),
            )
        cur.execute(
            "update user_reading_list_issue li"
            " set position = ordered.rank"
            " from (select issue_id, ordinality as rank"
            "       from unnest(%s::bigint[]) with ordinality as t(issue_id, ordinality)"
            "      ) ordered"
            " where li.list_id = %s and li.canonical_issue_id = ordered.issue_id",
            (wanted, list_id),
        )
    conn.commit()
    return _list_detail(conn, list_id)


# --- D210: named groups ----------------------------------------------------
#
# A group is a label over a stretch of the order. It holds no order of its own, so the
# reorder route above is untouched: the reader's order is `position`, and a group that a
# reorder has split in two draws as two rows with one name. Nothing here moves an entry
# to keep a block together behind the reader's back — the order they set is the answer.


class ReadingListGroupWrite(BaseModel):
    """D210: what a group is called. The same two refusals a list name gets."""

    name: str


class ReadingListGroupIssuesWrite(BaseModel):
    """D210: the entries a *new* group is opened over, named by issue id."""

    name: str
    canonical_issue_ids: list[int]


class ReadingListGroupMoveWrite(BaseModel):
    """D210: put these entries in that group, or take them out with `group_id: null`.

    An explicit list rather than a range: the reader selected them, and a range would
    have the server guess which entries they meant.
    """

    group_id: int | None = None
    canonical_issue_ids: list[int]


GROUP_MAX_LENGTH = 120


def _clean_group_name(value: str) -> str:
    """The name, trimmed; empty or over-long is a 422 that says which.

    A group name is read on one row, so the column's ceiling is the row's: a name of a
    book title is at most a sentence, and anything longer is a paragraph pasted by
    accident rather than a name.
    """
    name = value.strip()
    if not name:
        raise HTTPException(status_code=422, detail="a group name must not be empty")
    if len(name) > GROUP_MAX_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=f"a group name is at most {GROUP_MAX_LENGTH} characters",
        )
    return name


@router.post(
    "/lists/{list_id}/groups",
    response_model=ReadingListDetail,
    status_code=201,
)
def create_list_group(
    list_id: int, conn: Connection, body: ReadingListGroupIssuesWrite
) -> ReadingListDetail:
    """D210: open a named block over these entries, and answer the list.

    The entries keep their positions — opening a block is not a reorder — and each is
    filed under the new group. A name this list already uses is refused the way a
    duplicate list name is, because two blocks called "Green Lantern Omnibus" in one list
    are one block the reader cannot tell apart.

    D210b: an entry already in another group is *moved here*, not refused. The difference
    from the edition route's refusal is what asked: adding a book is automatic and must
    never steal an issue the reader filed by hand, while this route is an explicit
    selection — the reader ticked that entry and pressed the button. Their click outranks
    the older grouping, and a group the move empties is pruned.

    A reader re-grouping by halves uses this too: tick the second half of an omnibus, name
    it the same thing, and the two halves become one group rather than two rows sharing a
    name — that is the `already exists` path, so a same-named group is *joined* rather
    than refused when the reader explicitly asked for it.
    """
    name = _clean_group_name(body.name)
    _require_list(conn, list_id)
    wanted = [int(issue_id) for issue_id in body.canonical_issue_ids]
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "select 1 from user_reading_list where id = %s for update", (list_id,)
        )
        cur.execute(
            "select canonical_issue_id from user_reading_list_issue"
            " where list_id = %s and canonical_issue_id = any(%s)",
            (list_id, wanted),
        )
        held = {int(row[0]) for row in cur.fetchall()}
        missing = sorted(set(wanted) - held)
        if missing:
            raise HTTPException(status_code=400, detail=f"not in this list: {missing}")
        cur.execute(GROUP_NAMED_SQL, (list_id, name))
        row = cur.fetchone()
        group_id = None if row is None else int(row[0])
        if group_id is None:
            cur.execute(
                "insert into user_reading_list_group (list_id, name) values (%s, %s) "
                "returning id",
                (list_id, name),
            )
            group_id = int(cur.fetchone()[0])
        cur.execute(
            "update user_reading_list_issue set group_id = %s"
            " where list_id = %s and canonical_issue_id = any(%s)",
            (group_id, list_id, wanted),
        )
        cur.execute(PRUNE_GROUPS_SQL, (list_id,))
    conn.commit()
    return _list_detail(conn, list_id)


@router.patch("/lists/{list_id}/groups/{group_id}", response_model=ReadingListDetail)
def rename_list_group(
    list_id: int, group_id: int, conn: Connection, body: ReadingListGroupWrite
) -> ReadingListDetail:
    """D210: rename one block. Same refusals as a create, and the entries never move."""
    name = _clean_group_name(body.name)
    _require_list(conn, list_id)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "select 1 from user_reading_list where id = %s for update", (list_id,)
        )
        cur.execute(
            "select 1 from user_reading_list_group where id = %s and list_id = %s",
            (group_id, list_id),
        )
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="group not found")
        cur.execute(GROUP_NAMED_SQL, (list_id, name))
        clash = cur.fetchone()
        if clash is not None and int(clash[0]) != group_id:
            raise HTTPException(
                status_code=409, detail="this list already has a group by that name"
            )
        cur.execute(
            "update user_reading_list_group set name = %s where id = %s",
            (name, group_id),
        )
    conn.commit()
    return _list_detail(conn, list_id)


@router.put("/lists/{list_id}/groups/members", response_model=ReadingListDetail)
def move_list_group_members(
    list_id: int, conn: Connection, body: ReadingListGroupMoveWrite
) -> ReadingListDetail:
    """D210: file these entries under that group, or take them out of theirs.

    `group_id: null` ungroups, which is how a reader takes one issue out of a book — the
    entry stays on the list at its position, and the group keeps whatever is left. Every
    named entry must be on this list; one that is not is a 400 naming it, because a
    silent partial move is a page that believed something the server did not write.
    """
    _require_list(conn, list_id)
    wanted = [int(issue_id) for issue_id in body.canonical_issue_ids]
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "select 1 from user_reading_list where id = %s for update", (list_id,)
        )
        cur.execute(
            "select canonical_issue_id from user_reading_list_issue"
            " where list_id = %s and canonical_issue_id = any(%s)",
            (list_id, wanted),
        )
        held = {int(row[0]) for row in cur.fetchall()}
        missing = sorted(set(wanted) - held)
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"not in this list: {missing}",
            )
        if body.group_id is not None:
            cur.execute(
                "select 1 from user_reading_list_group where id = %s and list_id = %s",
                (body.group_id, list_id),
            )
            if cur.fetchone() is None:
                raise HTTPException(status_code=404, detail="group not found")
        cur.execute(
            "update user_reading_list_issue set group_id = %s"
            " where list_id = %s and canonical_issue_id = any(%s)",
            (body.group_id, list_id, wanted),
        )
        cur.execute(PRUNE_GROUPS_SQL, (list_id,))
    conn.commit()
    return _list_detail(conn, list_id)


@router.delete("/lists/{list_id}/groups/{group_id}", response_model=ReadingListDetail)
def delete_list_group(
    list_id: int, group_id: int, conn: Connection
) -> ReadingListDetail:
    """D210: delete a block, and keep every entry it held.

    `on delete set null` is the schema's rule and this route's promise: deleting a group
    ungroups its entries, it does not remove them from the list. A reader who deletes a
    book they typed in did not ask to lose the issues they put inside it.
    """
    _require_list(conn, list_id)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "select 1 from user_reading_list where id = %s for update", (list_id,)
        )
        cur.execute(
            "delete from user_reading_list_group where id = %s and list_id = %s",
            (group_id, list_id),
        )
        if not cur.rowcount:
            raise HTTPException(status_code=404, detail="group not found")
    conn.commit()
    return _list_detail(conn, list_id)
