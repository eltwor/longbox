"""D6 done-check: the issue page fits one screen."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import fetches
import httpx
import psycopg
import pytest
from longbox import character_stats
from longbox.api.issues import IssueCreator, credit_lines, load_issue_detail
from longbox.canonical import ensure_cv_issue_rows
from longbox.story_characters import STORY_CONTENT_TYPES, normalise, parse_story
from gcd_pairing_fixture import (
    DerivedRestore,
    GCD_PAIRING_NAME,
    GCD_PAIRING_PUBLISHER_NAME,
    delete_gcd_pairing_fixture,
    seed_gcd_pairing_fixture,
)
from user_state import Touched, restoring, rows_for

from support import FRONTEND, ROOT, token as _token

SECRET = "d6-issue-secret"

# Issues are addressed by their ComicVine id and resolved to our own, so the test
# never depends on a sequential id.
#
# 52 #52 (cv 108928): read, 94 credited characters, 19 ComicVine credits and
# seven collected editions. The showcase page.
SHOWCASE_CV = 108928
# Absolute Power #2 (cv 1066098): *unread*, 77 characters, 16 people, 2 editors,
# two collections, and an issue on either side of it in its volume. The UI test
# marks it read and unmarks it, so the read table is left exactly as it was found.
PAGE_CV = 1066098
UNKNOWN_ID = 999_999_999

#: D71: the ComicVine issue the owner opened when the Volume door was missing —
#: Detective Comics #618 (cv volume 18058), an issue with no catalogue series row.
D71_CV = 113077

#: The cap DESIGN.md pattern 8 puts on an unprompted chip list.
CHIP_CAP = 12

#: D87: the two issues the per-issue fetch is proved on, and the recording behind it.
#: cv 89492 (Superman #0) has a `cv_issue_id` and **no `cv.issue` row at all** — the
#: case the button exists for: no cover, no cast, no copy, and a volume fetch can
#: never reach it because that queue walks `cv.issue` rows.
FETCH_CV = 89492
#: cv 183 (Batman #74) has a row and a cover but no copy: the refetch case, where the
#: stored deck, description and cast are seeded to differ from the fresh page.
REFETCH_CV = 183
RECORDED_PAGES = ROOT / "fixtures" / "comicvine" / "issue-page-sample.json"

#: The recorded page's facts, read back from the fixture so an assertion cannot drift
#: from the recording it describes.
FETCH_COVER = "https://example.invalid/d87/superman-0.jpg"
FETCH_DECK = "A first pass that never happened: no row, no cover, no copy."
FETCH_WRITER = "Fixture Writer"
REFETCH_DECK = "Fresh deck: the clown is a copycat."
REFETCH_PERSON = "Fixture Fresh Writer"
#: What a half-filled first pass left behind, seeded by the test and put back after:
#: the copy it stored, the writer it credited, and the cast the source has since
#: changed. The names are what the page prints, which is how the overwrite is visible
#: in the DOM and not only in the tables.
REFETCH_OLD_DECK = "Old deck from the first pass that half-filled the page."
REFETCH_OLD_DESCRIPTION = "<p>Old description.</p>"
REFETCH_OLD_WRITER = "Fixture Old Writer"

#: D94: the issue the owner reported, Absolute Batman #3 (cv 1083601). Its one content
#: story names AI and Doctor Benjamin; a promo from the publisher named Aquaman and an
#: in-house column named Superman, and both used to be printed as the issue's cast.
D94_CV = 1083601
D94_GCD = 2687623
D94_STORY_NAMES = ["AI", "Doctor Benjamin"]
D94_FURNITURE = ["Aquaman", "Superman"]
#: The recorded page's cast — four real ComicVine characters the issue credits, all
#: four already mapped to a canonical row, so the projection names them without
#: inventing anybody.
D94_CAST_IDS = (1699, 1698, 3718, 5555)
#: The four people the recording credits, by the persona name the source uses — the
#: name `character_issue` holds. Two of the four are not the names the source uses: D164
#: pinned ComicVine's Catwoman (1698) on gcd 5582, whose row prints "Selina Kyle", and
#: D175 moved the Riddler (3718) off the LEGO row onto gcd 9514, the 1948 "Edward
#: Nigma" — the persona name is that row's, and "Riddler" is its disambiguation.
D94_CAST_PERSONAS = ["Batman", "Selina Kyle", "Edward Nigma", "Two-Face"]
#: ... and the names the page prints for them. `#/issues/<id>` prints people, not
#: personas (C1): the view folds each persona through `character_member` to its
#: person row, so the source's "Batman" prints as "Bruce Wayne" and "Catwoman" as
#: "Selina Kyle"; the Riddler's legacy name is D175's: the page is gcd 9514,
#: "Edward Nigma". D164 is why the Catwoman and Two-Face personas are no longer
#: "Holly Robinson" and "Due Facce": its pins put cv 1698/5555 on gcd 5582 ("Selina
#: Kyle | Catwoman") and gcd 1191 ("Two-Face | Harvey Dent"), and the French pages
#: that used to host them are not the personas any more. D176/owner ruling
#: 2026-12-20: `v_character_issue` maps gcd 1191 to canonical 33045587 / "Harvey
#: Dent" and Harvey Dent is accepted as the displayed name; the raw `character_issue`
#: persona in `D94_CAST_PERSONAS` stays "Two-Face".
D94_CAST_NAMES = ["Bruce Wayne", "Edward Nigma", "Harvey Dent", "Selina Kyle"]

#: The ids the recording credits. Nothing in the catalogue holds them, so the rows the
#: store creates are named here and removed at teardown.
SENTINEL_CHARACTERS = (9_930_001, 9_930_002, 9_930_003)
SENTINEL_PEOPLE = (9_930_011, 9_930_012, 9_930_013)


#: D68: Batman #428's main story (gcd_story 250292), verbatim — the text that says two
#: people where the story's eleven structured rows said Batwoman, Wong and friends.
BATMAN_428_TEXT = (
    "Ayatollah Khomeini of Iran (cameo, unnamed); "
    "Bahrām (named Abdul by Joker) (villain)"
)

#: The user rows this page can write, snapshotted and restored.
MARK_TABLES = ("user_issue_read", "user_edition_owned")

def issue_id(conn: psycopg.Connection, cv_issue_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where cv_issue_id = %s", (cv_issue_id,)
        )
        row = cur.fetchone()
    assert row is not None, f"cv issue {cv_issue_id} is not on the shelf"
    return row[0]


SERVER_SECRET = SECRET
SERVER_ENV = {"LONGBOX_CV_RECORDED_ISSUES": str(RECORDED_PAGES)}


@pytest.fixture(scope="module")
def client(server: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=server, timeout=120.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        # The gate is live, so this proves the cookie works before anything else
        # depends on it.
        assert http.get("/library").status_code == 200
        yield http


def request_log_mark(conn: psycopg.Connection) -> int:
    """A mark on the log, not a count of it: the owner's own pulls move a count."""
    with conn.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        return cur.fetchone()[0]


def log_since(conn: psycopg.Connection, mark: int) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("select endpoint from cv.request_log where id > %s", (mark,))
        return [row[0] for row in cur.fetchall()]


def watched_ids(conn: psycopg.Connection, issues: Sequence[int]) -> set[str]:
    """The ComicVine ids of the issues this file shows: a fetch of one would name it."""
    with conn.cursor() as cur:
        cur.execute(
            "select ci.cv_issue_id, cs.cv_volume_id"
            " from canonical_issue ci"
            " left join canonical_series cs on cs.id = ci.canonical_series_id"
            " where ci.id = any(%s)",
            (list(issues),),
        )
        return {str(value) for row in cur.fetchall() for value in row if value}


def spent(added: Sequence[str], watched: set[str]) -> list[str]:
    """The new log rows that would mean this file fetched what it showed."""
    scoped = [row for row in added if "issue/" in row or "volume/" in row]
    return [row for row in scoped if any(value in row for value in watched)]


@pytest.fixture(scope="module", autouse=True)
def restore_user_state(db: psycopg.Connection) -> Iterator[Touched]:
    """Put back the marks the UI test writes, and only those (D42)."""
    page = issue_id(db, PAGE_CV)
    showcase = issue_id(db, SHOWCASE_CV)
    guard_rows = {
        "canonical_issue": rows_for(db, "canonical_issue", [(page,), (showcase,)]),
        "issue_crosswalk": rows_for(db, "issue_crosswalk", [(PAGE_CV,), (SHOWCASE_CV,)]),
    }
    with restoring(db, MARK_TABLES) as touched:
        yield touched
    now = {
        "canonical_issue": rows_for(db, "canonical_issue", [(page,), (showcase,)]),
        "issue_crosswalk": rows_for(db, "issue_crosswalk", [(PAGE_CV,), (SHOWCASE_CV,)]),
    }
    for table, rows in guard_rows.items():
        assert now[table] == rows, f"{table} moved for the issues this file shows"
    # D42 puts the owner's rows back; it does not put back the counts those rows feed.
    # D110: the UI half unmarks and re-marks the page through the API, which recounts
    # the characters on it, so restoring the read row by hand left 112 of them one read
    # behind the view and `test_d97_no_character_disagrees_with_the_view` failed after
    # this file even though nothing in it was wrong. Recount what the restore touched.
    recount_restored_reads(db, touched)


def recount_restored_reads(conn: psycopg.Connection, touched: Touched) -> None:
    """The counts a restored `user_issue_read` row changes, recounted (D110)."""
    issues = [key[0] for key in touched.keys.get("user_issue_read", ())]
    if not issues:
        return
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_issue_id from canonical_issue where id = any(%s)", (issues,)
        )
        gcd_ids = [row[0] for row in cur.fetchall() if row[0] is not None]
    character_stats.refresh_characters(conn, character_stats.characters_on(conn, gcd_ids))
    conn.commit()


#: The ComicVine-side rows a per-issue fetch writes: the issue row it may create, its
#: cast and people, the marker in the same transaction, the two reference tables it
#: adds names to, and the log a recorded run must leave alone.
CV_TABLES = (
    "cv.issue",
    "cv.credit_fetch",
    "cv.issue_character",
    "cv.issue_person",
    "cv.character",
    "cv.person",
)


@pytest.fixture
def cv_state(db: psycopg.Connection) -> Iterator[Touched]:
    """D42's touched-rows restore for the ComicVine tables this file writes."""
    with restoring(db, CV_TABLES) as touched:
        for cv_issue_id in (FETCH_CV, REFETCH_CV):
            touched.add("cv.issue", cv_issue_id)
            touched.add("cv.credit_fetch", "issue", cv_issue_id)
            touched.add_all(
                "cv.issue_character",
                [(cv_issue_id, character_id) for character_id in SENTINEL_CHARACTERS],
            )
            touched.add_all(
                "cv.issue_person",
                [(cv_issue_id, person_id) for person_id in SENTINEL_PEOPLE],
            )
        touched.add_all("cv.character", [(value,) for value in SENTINEL_CHARACTERS])
        touched.add_all("cv.person", [(value,) for value in SENTINEL_PEOPLE])
        # D129: `FETCH_CV` is the file's "nothing has ever written this page" case, and
        # since D120/D123 a volume refresh stores a `cv.issue` row for every issue it
        # pulls — the owner's own refresh of volume 3816 wrote this one, with a cover and
        # no cast. The premise is still the milestone's, so the row is taken out here and
        # put back by the restore above, which is exactly what `restoring` is for.
        cur = db.cursor()
        cur.execute(
            "delete from cv.issue_character where cv_issue_id = %s", (FETCH_CV,)
        )
        cur.execute("delete from cv.issue_person where cv_issue_id = %s", (FETCH_CV,))
        cur.execute("delete from cv.issue where cv_issue_id = %s", (FETCH_CV,))
        db.commit()
        yield touched


def page_copy(db: psycopg.Connection, cv_issue_id: int) -> tuple | None:
    """The issue's own row, when it has one: identity and the copy beside it."""
    with db.cursor() as cur:
        cur.execute(
            "select cv_volume_id, issue_number, issue_name, cover_url, deck,"
            " description from cv.issue where cv_issue_id = %s",
            (cv_issue_id,),
        )
        return cur.fetchone()


def page_marker(db: psycopg.Connection, cv_issue_id: int) -> bool:
    with db.cursor() as cur:
        cur.execute(
            "select 1 from cv.credit_fetch where kind = 'issue' and target_id = %s",
            (cv_issue_id,),
        )
        return cur.fetchone() is not None


def page_cast(db: psycopg.Connection, cv_issue_id: int) -> set[int]:
    with db.cursor() as cur:
        cur.execute(
            "select cv_character_id from cv.issue_character where cv_issue_id = %s",
            (cv_issue_id,),
        )
        return {row[0] for row in cur.fetchall()}


def page_people(db: psycopg.Connection, cv_issue_id: int) -> dict[int, str | None]:
    with db.cursor() as cur:
        cur.execute(
            "select cv_person_id, role from cv.issue_person where cv_issue_id = %s",
            (cv_issue_id,),
        )
        return {row[0]: row[1] for row in cur.fetchall()}


def test_the_detail_page_equals_direct_sql(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    log_mark = request_log_mark(db)
    showcase = issue_id(db, SHOWCASE_CV)

    response = client.get(f"/issues/{showcase}/detail")
    assert response.status_code == 200
    body = response.json()

    assert body["canonical_issue_id"] == showcase
    assert body["series_name"] == "52"
    assert body["issue_number"] == "52"
    assert body["on_shelf"] is True

    with db.cursor() as cur:
        cur.execute(
            """
            select gi.number, gi.key_date, gi.on_sale_date, r.read_at,
                   ci.gcd_issue_id, ci.cv_issue_id, cs.cv_volume_id
            from canonical_issue ci
            left join canonical_series cs on cs.id = ci.canonical_series_id
            left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
            left join user_issue_read r on r.canonical_issue_id = ci.id
            where ci.id = %s
            """,
            (showcase,),
        )
        (
            number,
            cover_date,
            store_date,
            read_at,
            gcd_issue_id,
            cv_issue_id,
            cv_volume_id,
        ) = cur.fetchone()
    assert body["issue_number"] == number
    assert body["cover_date"] == cover_date
    assert body["store_date"] == store_date
    assert body["read_at"] == (read_at.isoformat() if read_at else None)
    assert body["read"] is True and read_at is not None
    # D6: the page offers the volume it belongs to, so the payload names it.
    assert body["cv_volume_id"] == cv_volume_id

    # --- characters: the issue's own story text, then ComicVine's credits ---
    # D68b: the owner's decision on D68's question was to union the sources back
    # together. The text stays authoritative and first; ComicVine's rows follow,
    # labelled, and a person the text already names is not printed twice — which is
    # why the second query reads the view (one row per person and issue, its
    # `issue_id` the *GCD* id) and skips what `counted` holds.
    with db.cursor() as cur:
        cur.execute(
            """
            select coalesce(pm.canonical_id, s.canonical_character_id) as entry,
                   s.name, s.role
            from issue_story_character s
            left join canonical_character cc on cc.id = s.canonical_character_id
            left join character_member pm on pm.gcd_character_id = cc.gcd_character_id
            where s.gcd_issue_id = %s
            order by s.story_id, s.position
            """,
            (gcd_issue_id,),
        )
        expected_characters: list[tuple[int | None, str, str | None]] = []
        counted: set[int] = set()
        story_cast = cur.fetchall()
        cur.execute(
            """
            select cc.id,
                   coalesce(cp.display_name, cc.name) as name,
                   case when cp.display_name is null then cc.disambiguation else null end
                       as disambiguation
            from v_character_issue vi
            join canonical_character cc on cc.id = vi.canonical_id
            left join character_person cp on cp.canonical_id = cc.id
            where vi.issue_id = %s and vi.source = 'comicvine'
            order by lower(coalesce(cp.display_name, cc.name)), cc.id
            """,
            (gcd_issue_id,),
        )
        comicvine_cast = cur.fetchall()
        # D225b: an entry the index gives no row at all is at most a nameless copy of a
        # name some other entry on the issue does give a canonical to, so only the linked
        # pill prints. This issue names "Skeets" in its text and ComicVine names him too;
        # before the fold he printed twice, once unlinked.
        linked_names = {normalise(row[1]) for row in comicvine_cast} | {
            normalise(name) for entry, name, _ in story_cast if entry is not None
        }
        for entry, name, role in story_cast:
            if entry is not None:
                if entry in counted:
                    continue
                counted.add(entry)
            elif normalise(name) in linked_names:
                continue
            expected_characters.append((entry, name, role))
        expected_comicvine = [row for row in comicvine_cast if row[0] not in counted]
    assert body["characters"], "the showcase issue has no characters in the index"
    printed = body["characters"]
    assert [
        (item["canonical_character_id"], item["name"], item["role"])
        for item in printed[: len(expected_characters)]
    ] == expected_characters
    assert all(item["source"] == "gcd" for item in printed[: len(expected_characters)])
    # D68b: ComicVine's rows follow, labelled, and never repeat a person the text
    # already named — one row per person, GCD's wording winning.
    assert [
        (item["canonical_character_id"], item["name"], item["disambiguation"])
        for item in printed[len(expected_characters) :]
    ] == expected_comicvine
    assert all(
        item["source"] == "comicvine" for item in printed[len(expected_characters) :]
    )
    resolved = [
        item["canonical_character_id"]
        for item in printed
        if item["canonical_character_id"] is not None
    ]
    assert len(resolved) == len(set(resolved)), "a character was printed twice"

    # --- creators: exactly cv.issue_person for this issue ---
    with db.cursor() as cur:
        cur.execute(
            """
            select ip.cv_person_id, p.name, ip.role, cc.id
            from cv.issue_person ip
            join cv.person p on p.cv_person_id = ip.cv_person_id
            left join canonical_creator cc on cc.cv_creator_id = ip.cv_person_id
            where ip.cv_issue_id = %s
            order by lower(p.name), p.name, ip.role, ip.cv_person_id
            """,
            (cv_issue_id,),
        )
        expected_creators = [
            (row[0], row[1], row[2], row[3]) for row in cur.fetchall()
        ]
    assert body["creators"], "the showcase issue has no ComicVine credits"
    assert [
        (item["cv_person_id"], item["name"], item["role"], item["canonical_creator_id"])
        for item in body["creators"]
    ] == expected_creators
    # A role string is passed through as it arrives; "artist, cover" is two roles
    # to the page and one column here.
    assert all(item["role"] for item in body["creators"])

    # --- the fold the page prints: one line per person per group, no loss ---
    # Writers, artists, cover artists and the rest are groups; editorial words are
    # not, and a person whose every word is editorial is counted, not printed.
    artist_roles = {"artist", "penciler", "penciller", "inker", "colorist", "colourist"}
    writer_roles = {"writer", "plotter", "scripter"}
    other_roles = {"letterer", "designer"}
    expected: dict[str, set[str]] = {"Writer": set(), "Artist": set(), "Cover": set(), "Other": set()}
    editors: set[str] = set()
    for _person, name, role, _canonical in expected_creators:
        words = {word.strip().lower() for word in role.split(",") if word.strip()}
        if words & writer_roles:
            expected["Writer"].add(name)
        if words & artist_roles:
            expected["Artist"].add(name)
        if "cover" in words:
            expected["Cover"].add(name)
        if words & other_roles:
            expected["Other"].add(name)
        if not words & (writer_roles | artist_roles | other_roles | {"cover"}):
            editors.add(name)
    printed = {group: set() for group in expected}
    for line in body["credits"]:
        assert line["group"] in expected, f"unexpected group {line['group']}"
        assert line["roles"], "a credit line with no roles"
        printed[line["group"]].add(line["name"])
    assert printed == expected
    assert set(body["editing"]) == editors
    assert body["creator_total"] == len({creator[0] for creator in expected_creators})

    # --- collections: edition_issue for this issue, ownership from the user ---
    with db.cursor() as cur:
        cur.execute(
            """
            with shelf as (
                select ei.canonical_edition_id as edition_id, count(*) as n
                from edition_issue ei
                join canonical_issue ci on ci.id = ei.canonical_issue_id
                join issue_crosswalk ic
                    on ic.cv_issue_id = ci.cv_issue_id and ic.orphaned_at is null
                group by ei.canonical_edition_id
            )
            select e.id, coalesce(s.n, 0), (o.canonical_edition_id is not null)
            from edition_issue ei
            join canonical_edition e on e.id = ei.canonical_edition_id
            left join shelf s on s.edition_id = e.id
            left join user_edition_owned o on o.canonical_edition_id = e.id
            where ei.canonical_issue_id = %s
            """,
            (showcase,),
        )
        expected_editions = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
    assert body["editions"], "the showcase issue has no collected edition"
    assert {
        item["canonical_edition_id"]: (item["shelf_issue_count"], item["owned"])
        for item in body["editions"]
    } == expected_editions
    labels = {item["name"] for item in body["editions"]}
    assert "The 52 Omnibus" in labels
    # C2's display title travels with each row, because the page prints that.
    assert all(item["display_title"] for item in body["editions"])

    # --- an unknown issue is a 404, and none of this queued a ComicVine call ---
    assert client.get(f"/issues/{UNKNOWN_ID}/detail").status_code == 404
    assert spent(log_since(db, log_mark), watched_ids(db, [showcase])) == []


def test_the_neighbours_walk_the_volume(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """Prev/next are the series' own order, and the ends of it are dead arrows."""
    showcase = issue_id(db, SHOWCASE_CV)
    body = client.get(f"/issues/{showcase}/detail").json()

    with db.cursor() as cur:
        cur.execute(
            """
            with ordered as (
                select ci.id,
                       coalesce(gi.number, '') as number,
                       lag(ci.id) over w as prev_id,
                       lag(coalesce(gi.number, '')) over w as prev_number,
                       lead(ci.id) over w as next_id,
                       lead(coalesce(gi.number, '')) over w as next_number
                from canonical_issue ci
                left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
                where ci.canonical_series_id = (
                    select canonical_series_id from canonical_issue where id = %s
                )
                window w as (order by coalesce(gi.sort_code, 0), gi.id, ci.id)
            )
            select prev_id, prev_number, next_id, next_number, number
            from ordered where id = %s
            """,
            (showcase, showcase),
        )
        prev_id, prev_number, next_id, next_number, number = cur.fetchone()

    assert body["issue_number"] == number
    assert body["prev"] == (
        {"canonical_issue_id": prev_id, "number": prev_number}
        if prev_id is not None
        else None
    )
    assert body["next"] == (
        {"canonical_issue_id": next_id, "number": next_number}
        if next_id is not None
        else None
    )

    # The first issue of the volume has a dead arrow, not a missing one.
    with db.cursor() as cur:
        cur.execute(
            """
            select ci.id
            from canonical_issue ci
            left join gcd.gcd_issue gi on gi.id = ci.gcd_issue_id
            where ci.canonical_series_id = (
                select canonical_series_id from canonical_issue where id = %s
            )
            order by coalesce(gi.sort_code, 0), gi.id, ci.id
            limit 1
            """,
            (showcase,),
        )
        first = cur.fetchone()[0]
    first_body = client.get(f"/issues/{first}/detail").json()
    assert first_body["prev"] is None


def test_a_stored_credit_row_is_not_a_second_opinion(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D68b: a stored GCD credit row is still not a second opinion."""
    page = issue_id(db, PAGE_CV)
    with db.cursor() as cur:
        cur.execute("select gcd_issue_id from canonical_issue where id = %s", (page,))
        gcd_issue_id = cur.fetchone()[0]
        # A character the page does not list, with a credit row on this issue.
        cur.execute(
            """
            select cc.id from canonical_character cc
            where cc.id not in (
                select coalesce(pm.canonical_id, s.canonical_character_id)
                from issue_story_character s
                left join canonical_character c2 on c2.id = s.canonical_character_id
                left join character_member pm on pm.gcd_character_id = c2.gcd_character_id
                where s.gcd_issue_id = %s and s.canonical_character_id is not null
            )
            order by cc.id limit 1
            """,
            (gcd_issue_id,),
        )
        row = cur.fetchone()
        assert row is not None, "no character is free to credit"
        character_id = row[0]

    before = [item["name"] for item in client.get(f"/issues/{page}/detail").json()["characters"]]
    try:
        with db.cursor() as cur:
            cur.execute(
                "insert into character_issue "
                "(canonical_character_id, gcd_issue_id, story_count, source) "
                "values (%s, %s, %s, %s)",
                (character_id, gcd_issue_id, 1, "gcd"),
            )
        db.commit()
        after = client.get(f"/issues/{page}/detail").json()["characters"]
        assert [item["name"] for item in after] == before, (
            "a stored credit row changed the cast the story text gives"
        )
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from character_issue "
                "where canonical_character_id = %s and gcd_issue_id = %s",
                (character_id, gcd_issue_id),
            )
            assert cur.fetchone()[0] == 1, "the credit row was dropped by the read"
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from character_issue "
                "where canonical_character_id = %s and gcd_issue_id = %s",
                (character_id, gcd_issue_id),
            )
        db.commit()


def test_batman_428s_cast_is_its_story_text(db: psycopg.Connection) -> None:
    """The milestone's case, read straight out of the dump."""
    with db.cursor() as cur:
        cur.execute(
            """
            select s.characters
            from gcd.gcd_story s
            where s.issue_id = 45491
              and coalesce(s.deleted, 0) = 0
              and coalesce(s.characters, '') <> ''
              and coalesce(s.type_id, 0) = 19
            """
        )
        texts = [row[0] for row in cur.fetchall()]
    assert texts == [BATMAN_428_TEXT], "GCD's story text for #428 changed"

    entries = parse_story(texts[0])
    assert [entry.name for entry in entries] == [
        "Ayatollah Khomeini of Iran",
        "Bahrām",
    ]

    with db.cursor() as cur:
        cur.execute(
            """
            select s.name, s.role, s.qualifiers, s.canonical_character_id
            from issue_story_character s
            where s.gcd_issue_id = 45491
            order by s.story_id, s.position
            """
        )
        stored = cur.fetchall()
    assert [(name, role) for name, role, _, _ in stored] == [
        ("Ayatollah Khomeini of Iran", "cameo"),
        ("Bahrām", "villain"),
    ]
    assert "unnamed" in stored[0][2], "the cameo is marked unnamed"
    assert stored[0][3] is not None, "Khomeini resolves to a character"
    assert stored[1][3] is None, "Bahrām has no character row, and still prints"

    # The names the over-tagged rows claimed are gone from the issue's index.
    with db.cursor() as cur:
        cur.execute(
            """
            select cc.name from character_issue ci
            join canonical_character cc on cc.id = ci.canonical_character_id
            where ci.gcd_issue_id = 45491
            """
        )
        indexed = {row[0] for row in cur.fetchall()}
    for gone in ("Batwoman", "Wong", "Hokus", "Uncle Sam", "HellRazor", "Jon Kent"):
        assert gone not in indexed, f"{gone} is still credited on #428"


@contextmanager
def cv_only_issue(db: psycopg.Connection) -> Iterator[tuple[int, int, str]]:
    """An issue ComicVine knows and the catalogue has no series row for (D71)."""
    with db.cursor() as cur:
        cur.execute(
            """
            select ci.id, cvi.cv_volume_id, coalesce(cv.name, ''),
                   ci.canonical_series_id
            from canonical_issue ci
            join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id
            left join cv.volume cv on cv.cv_volume_id = cvi.cv_volume_id
            where ci.gcd_issue_id is null
              and cvi.cv_volume_id is not null
            order by (ci.cv_issue_id = %s) desc, ci.id
            limit 1
            """,
            (D71_CV,),
        )
        row = cur.fetchone()
    assert row is not None, "no ComicVine issue is on the shelf"
    issue, volume, name, series_id = row
    assert series_id is not None, "D72 left this issue with no series to lift"
    with db.cursor() as cur:
        cur.execute(
            "update canonical_issue set canonical_series_id = null where id = %s",
            (issue,),
        )
    db.commit()
    try:
        yield issue, volume, name
    finally:
        with db.cursor() as cur:
            cur.execute(
                "update canonical_issue set canonical_series_id = %s where id = %s",
                (series_id, issue),
            )
            cur.execute(
                "select canonical_series_id from canonical_issue where id = %s",
                (issue,),
            )
            assert cur.fetchone() == (series_id,), "the issue's series link did not come back"
        db.commit()


def test_a_cv_only_issue_names_the_volume_page_it_opens(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D71: the Volume door is the issue's, not the catalogue series' alone."""
    with cv_only_issue(db) as (issue, volume, name):
        log_mark = request_log_mark(db)
        response = client.get(f"/issues/{issue}/detail")
        assert response.status_code == 200, response.text
        body = response.json()

        assert body["cv_volume_id"] == volume, "the CV-only issue lost its volume page"
        assert body["series_name"] == name, (
            f"the CV-only issue prints {body['series_name']!r}, not the volume it is in"
        )
        assert client.get(f"/volumes/{volume}").status_code == 200
        assert client.get(f"/volumes/{volume}/page").status_code == 200
        assert spent(log_since(db, log_mark), watched_ids(db, [issue])) == []


def vitest(files: list[str], env_extra: dict[str, str]) -> subprocess.CompletedProcess:
    binary = shutil.which("node")
    assert binary, "node is not installed"
    runner = FRONTEND / "node_modules" / "vitest" / "vitest.mjs"
    assert runner.exists(), "frontend dependencies are not installed; run npm install"
    env = os.environ.copy()
    env["NODE_ENV"] = "test"
    env.update(env_extra)
    return subprocess.run(
        [binary, str(runner), "run", *files],
        cwd=FRONTEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )


def test_the_page_in_the_ui(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    page = issue_id(db, PAGE_CV)
    # The row the test lifts is registered before it is deleted, so the owner's own
    # mark comes back at teardown (D42).
    restore_user_state.add("user_issue_read", page)
    # The page must start unread; the shelf is imported into between sessions and
    # the 2026-11-25 re-import read this issue, so the mark is lifted for the run
    # and the module's guard puts the owner's row back afterwards.
    with db.cursor() as cur:
        cur.execute(
            "delete from user_issue_read where canonical_issue_id = %s", (page,)
        )
    db.commit()
    log_mark = request_log_mark(db)
    detail = client.get(f"/issues/{page}/detail").json()

    # The page starts unread and owns nothing, and this test must leave it so.
    with db.cursor() as cur:
        cur.execute(
            "select 1 from user_issue_read where canonical_issue_id = %s", (page,)
        )
        assert cur.fetchone() is None, "the UI test needs an unread issue"
    assert detail["read"] is False
    assert detail["on_shelf"] is True
    assert detail["prev"] and detail["next"], "the page needs an issue on each side"
    assert len(detail["characters"]) > CHIP_CAP, "the chip cap needs a longer list"
    assert detail["editing"], "the page needs editors behind the disclosure"
    assert detail["editions"], "the page needs a collected edition"

    # A collection, so the ownership toggle is exercised on the interesting case.
    edition = next(
        (item for item in detail["editions"] if item["is_collection"]),
        detail["editions"][0],
    )
    restore_user_state.add("user_edition_owned", edition["canonical_edition_id"])

    # D68b: Batman #428, the milestone's case — the text's cast first, then the
    # ComicVine credits the owner asked back, labelled and deduped by person.
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where gcd_issue_id = 45491"
        )
        row = cur.fetchone()
    assert row is not None, "Batman #428 is not on the shelf"
    batman = row[0]
    batman_detail = client.get(f"/issues/{batman}/detail").json()
    batman_characters = batman_detail["characters"]
    batman_names = [item["name"] for item in batman_characters]
    # The text's two, GCD's wording, in story order — the cameo and the villain.
    assert batman_names[:2] == [
        "Ayatollah Khomeini of Iran",
        "Bahrām",
    ], f"#428 lists {batman_names}"
    assert batman_characters[0]["role"] == "cameo"
    assert batman_characters[0]["unnamed"] is True
    assert batman_characters[0]["source"] == "gcd"
    assert batman_characters[1]["role"] == "villain"
    assert batman_characters[1]["canonical_character_id"] is None
    assert batman_characters[1]["source"] == "gcd"
    # And ComicVine's credits follow: the cast the issue is actually about.
    comicvine = batman_characters[2:]
    assert len(comicvine) > 5, f"#428 lists only {len(comicvine)} ComicVine rows"
    assert all(item["source"] == "comicvine" for item in comicvine)
    assert all(item["canonical_character_id"] is not None for item in comicvine)
    for reader in ("Joker", "Jason Todd", "Alfred Pennyworth"):
        assert any(reader in name for name in batman_names), f"#428 lost {reader}"
    assert any(
        name in ("Batman", "Bruce Wayne") for name in batman_names
    ), f"#428 lost Batman: {batman_names}"
    # Deduped by person: one row each, and nobody's name printed from both sources.
    ids = [
        item["canonical_character_id"]
        for item in batman_characters
        if item["canonical_character_id"] is not None
    ]
    assert len(ids) == len(set(ids)), "a person is on #428 twice"

    env = {
        "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
        "LONGBOX_TEST_TOKEN": _token(client),
        "LONGBOX_TEST_ISSUE": str(page),
        "LONGBOX_TEST_ISSUE_428": str(batman),
        "LONGBOX_TEST_ISSUE_428_NAMES": json.dumps(batman_names, ensure_ascii=False),
        "LONGBOX_TEST_ISSUE_428_GCD": str(len(batman_characters) - len(comicvine)),
        "LONGBOX_TEST_ISSUE_428_GONE": json.dumps(
            ["Batwoman", "Wong", "Hokus", "HellRazor", "Uncle Sam", "Jon Kent"]
        ),
        "LONGBOX_TEST_SERIES": detail["series_name"],
        "LONGBOX_TEST_NUMBER": detail["issue_number"],
        "LONGBOX_TEST_CHARACTERS": str(len(detail["characters"])),
        "LONGBOX_TEST_CREATORS": str(detail["creator_total"]),
        "LONGBOX_TEST_EDITING": str(len(detail["editing"])),
        "LONGBOX_TEST_EDITIONS": str(len(detail["editions"])),
        "LONGBOX_TEST_EDITION": str(edition["canonical_edition_id"]),
        "LONGBOX_TEST_VOLUME": str(detail["cv_volume_id"]),
        "LONGBOX_TEST_NEXT_ID": str(detail["next"]["canonical_issue_id"]),
        "LONGBOX_TEST_NEXT_NUMBER": detail["next"]["number"],
        "LONGBOX_TEST_PREV_NUMBER": detail["prev"]["number"],
        "LONGBOX_TEST_CHIP_CAP": str(CHIP_CAP),
    }
    # D71: the CV-only issue and the volume it names. The case is made for the run
    # (D68b: D72 gave those volumes series rows) and put back when it ends.
    with cv_only_issue(db) as (cv_only, cv_volume, cv_name):
        env["LONGBOX_TEST_CV_ONLY_ISSUE"] = str(cv_only)
        env["LONGBOX_TEST_CV_ONLY_VOLUME"] = str(cv_volume)
        env["LONGBOX_TEST_CV_ONLY_SERIES"] = cv_name
        result = vitest(["src/issue.test.tsx", "src/lib/issue.test.ts"], env)
    # Both renders log their requests; the page and #428 are one run, so the calls
    # are collected together and the assertions below are per-endpoint anyway.
    requests: list[dict] = []
    for line in result.stdout.splitlines():
        if "REQUESTS" in line:
            print(line.strip())
            requests.extend(json.loads(line.split("REQUESTS", 1)[1].strip()))
    assert result.returncode == 0, result.stdout + result.stderr

    def hit(method: str, suffix: str) -> list[int]:
        return [
            call["status"]
            for call in requests
            if call["method"] == method and call["url"].endswith(suffix)
        ]

    assert 200 in hit("GET", f"/issues/{page}/detail")
    # Marked read, then dated, then unmarked: PUT, DELETE, PUT, DELETE.
    assert hit("PUT", f"/issues/{page}/read")[0] == 200
    assert hit("DELETE", f"/issues/{page}/read")[0] == 200
    dated = [
        call
        for call in requests
        if call["method"] == "PUT" and call["url"].endswith(f"/issues/{page}/read")
        and '"2024-03-05"' in call["body"]
    ]
    assert dated, "the date input never sent the date it was given"
    assert hit("PUT", f"/editions/{edition['canonical_edition_id']}/owned") == [200]
    assert hit("DELETE", f"/editions/{edition['canonical_edition_id']}/owned") == [200]

    # The toggles netted out: no read row, nothing owned, nothing fetched.
    with db.cursor() as cur:
        cur.execute(
            "select 1 from user_issue_read where canonical_issue_id = %s", (page,)
        )
        assert cur.fetchone() is None, "the UI test left a read mark behind"
        cur.execute(
            "select 1 from user_edition_owned where canonical_edition_id = %s",
            (edition["canonical_edition_id"],),
        )
        assert cur.fetchone() is None, "the UI test left an owned edition behind"
    assert spent(log_since(db, log_mark), watched_ids(db, [page])) == []


def test_the_fetch_offers_only_what_it_can_ask(
    client: httpx.Client, db: psycopg.Connection, cv_state: Touched
) -> None:
    """D87's conditions are in the payload, not a guess the page makes."""
    log_mark = request_log_mark(db)
    fetch_issue = issue_id(db, FETCH_CV)
    detail = client.get(f"/issues/{fetch_issue}/detail").json()

    assert detail["cv_issue_id"] == FETCH_CV
    assert detail["page_stored"] is False, "the fixture issue must have no page stored"
    # The case the button exists for: nothing has ever written the issue's own row.
    # `cv_state` is what keeps that true — a volume refresh writes one per issue.
    assert page_copy(db, FETCH_CV) is None

    assert client.post(f"/issues/{UNKNOWN_ID}/fetch").status_code == 404
    assert spent(log_since(db, log_mark), watched_ids(db, [fetch_issue])) == []


def test_one_recorded_call_stores_the_page(
    client: httpx.Client, db: psycopg.Connection, cv_state: Touched
) -> None:
    """The fetch itself: one call, the row, the cast, the copy, the marker."""
    assert page_copy(db, FETCH_CV) is None, "the fixture issue already has a page"
    log_mark = request_log_mark(db)
    fetch_issue = issue_id(db, FETCH_CV)

    plan, job = fetches.post_and_wait(client, f"/issues/{fetch_issue}/fetch")
    # D144 gave every fetch answer a `pairing` key, so this is the three fields the
    # block named rather than the whole dict: what the pairing decided is D144's test.
    assert (plan["planned_calls"], plan["queued"], plan["reason"]) == (1, True, None)
    assert job is not None, "the fetch answered queued but started no job"
    assert (job["scope"], job["state"]) == ("issue", "done")
    assert (job["total"], job["done"], job["fetched"]) == (1, 1, 1)

    row = page_copy(db, FETCH_CV)
    assert row is not None, "the fetch stored no issue row"
    volume_id, number, name, cover, deck, description = row
    assert volume_id == 3816 and number == "0"
    assert name == "Fixture: The Man Who Was Never Written"
    assert cover == FETCH_COVER
    assert deck == FETCH_DECK
    assert description == "<p>Long blurb that loses to the deck.</p>"
    assert page_marker(db, FETCH_CV) is True
    assert page_cast(db, FETCH_CV) == set(SENTINEL_CHARACTERS[:2])
    assert page_people(db, FETCH_CV) == {SENTINEL_PEOPLE[0]: "write"}

    # What the page prints after its re-read: the cover it had none of, the deck, and
    # the people the same page carried.
    detail = client.get(f"/issues/{fetch_issue}/detail").json()
    assert detail["cover_url"] == FETCH_COVER
    assert detail["summary"] == FETCH_DECK
    assert detail["page_stored"] is True
    assert FETCH_WRITER in {item["name"] for item in detail["creators"]}
    # The cast is the rows' own (`cv.issue_character`, asserted above): the page draws
    # a ComicVine face only where the index can resolve the person, and these fixture
    # ids resolve to nobody. Its `characters` list is therefore still the issue's own
    # story text, which is what D68b decided.
    assert {item["name"] for item in detail["characters"]}.isdisjoint(
        {"Fixture Cape", "Fixture Bystander"}
    )

    # A page that already exists is only corrected when the caller says so.
    again = client.post(f"/issues/{fetch_issue}/fetch").json()
    assert again["queued"] is False and again["planned_calls"] == 0
    assert again["reason"] is not None and "already stored" in again["reason"]
    # A recorded run keeps its calls in memory: the live budget is untouched.
    assert spent(log_since(db, log_mark), {str(FETCH_CV)}) == []


def test_a_refetch_replaces_the_copy_and_the_cast(
    client: httpx.Client, db: psycopg.Connection, cv_state: Touched
) -> None:
    """The owner's refinement: "Refetch anyway" overwrites instead of merging."""
    refetch_issue = issue_id(db, REFETCH_CV)
    ghost = SENTINEL_CHARACTERS[2] + 100
    with db.cursor() as cur:
        cur.execute(
            "update cv.issue set deck = %s, description = %s where cv_issue_id = %s",
            (REFETCH_OLD_DECK, REFETCH_OLD_DESCRIPTION, REFETCH_CV),
        )
        cur.execute(
            "insert into cv.character (cv_character_id, name) values (%s, %s)"
            " on conflict (cv_character_id) do nothing",
            (ghost, "Fixture Ghost"),
        )
        cur.execute(
            "insert into cv.issue_character (cv_issue_id, cv_character_id)"
            " values (%s, %s) on conflict do nothing",
            (REFETCH_CV, ghost),
        )
        cur.execute(
            "insert into cv.person (cv_person_id, name) values (%s, %s)"
            " on conflict (cv_person_id) do nothing",
            (SENTINEL_PEOPLE[2], REFETCH_OLD_WRITER),
        )
        cur.execute(
            "insert into cv.issue_person (cv_issue_id, cv_person_id, role)"
            " values (%s, %s, 'write') on conflict do nothing",
            (REFETCH_CV, SENTINEL_PEOPLE[2]),
        )
        cur.execute(
            "insert into cv.credit_fetch (kind, target_id, credits)"
            " values ('issue', %s, 1) on conflict do nothing",
            (REFETCH_CV,),
        )
    db.commit()
    cv_state.add("cv.character", ghost)
    cv_state.add("cv.issue_character", REFETCH_CV, ghost)
    before = page_copy(db, REFETCH_CV)
    assert before is not None and before[4] == REFETCH_OLD_DECK
    stored_cover = before[3]

    # The page knows: a stored page offers the correction, not a plain fetch.
    detail = client.get(f"/issues/{refetch_issue}/detail").json()
    assert detail["page_stored"] is True
    assert detail["summary"] == REFETCH_OLD_DECK

    plan, job = fetches.post_and_wait(
        client, f"/issues/{refetch_issue}/fetch?overwrite=true"
    )
    # D144 gave every fetch answer a `pairing` key, so this is the three fields the
    # block named rather than the whole dict: what the pairing decided is D144's test.
    assert (plan["planned_calls"], plan["queued"], plan["reason"]) == (1, True, None)
    assert job is not None and job["state"] == "done" and job["fetched"] == 1

    after = page_copy(db, REFETCH_CV)
    assert after is not None
    assert after[4] == REFETCH_DECK, "the refetch kept the old deck"
    assert REFETCH_OLD_DECK not in str(after)
    assert after[5] == "<p>Fresh description, and it replaces the old one.</p>"
    assert after[3] == stored_cover, "the refetch changed a cover the row already had"
    # The cast is the fresh page's, and the character it no longer credits is gone.
    assert page_cast(db, REFETCH_CV) == {SENTINEL_CHARACTERS[2]}
    assert page_people(db, REFETCH_CV) == {SENTINEL_PEOPLE[1]: "write"}
    assert page_marker(db, REFETCH_CV) is True

    detail = client.get(f"/issues/{refetch_issue}/detail").json()
    assert detail["summary"] == REFETCH_DECK
    names = {item["name"] for item in detail["creators"]}
    assert REFETCH_PERSON in names and FETCH_WRITER not in names
    assert REFETCH_OLD_WRITER not in names, "the old writer survived the refetch"


def test_a_full_rolling_hour_refuses_the_fetch(
    client: httpx.Client, db: psycopg.Connection, cv_state: Touched
) -> None:
    """A refusal is a 202 with the reason, and it writes nothing."""
    issue = issue_id(db, FETCH_CV)
    filler = "d87-test-budget"
    with db.cursor() as cur:
        cur.execute(
            "insert into cv.request_log (endpoint, status)"
            " select %s, 200 from generate_series(1, 200)",
            (filler,),
        )
    db.commit()
    try:
        plan = client.post(f"/issues/{issue}/fetch").json()
        assert plan["queued"] is False and plan["planned_calls"] == 1
        assert plan["reason"] is not None and "rolling hour is full" in plan["reason"]
        # Refused before anything was written: no page, no marker, no job.
        assert page_copy(db, FETCH_CV) is None
        assert page_marker(db, FETCH_CV) is False
        assert fetches.fetch_status(client)["current"] is None
    finally:
        with db.cursor() as cur:
            cur.execute("delete from cv.request_log where endpoint = %s", (filler,))
        db.commit()


def test_the_page_fetches_in_the_ui(
    client: httpx.Client, db: psycopg.Connection, cv_state: Touched
) -> None:
    """D87's done-check, the browser half: jsdom, the real page, one recorded call."""
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from cv.request_log"
            " where requested_at > now() - interval '1 hour'"
        )
        used = cur.fetchone()[0]
    hourly_limit = 200
    if used + 3 > hourly_limit:
        pytest.skip(f"the rolling hour is full ({used}/{hourly_limit}): no call fits")

    fetch_issue = issue_id(db, FETCH_CV)
    refetch_issue = issue_id(db, REFETCH_CV)
    # The half-filled page, seeded here: the refetch test's own starting point, named
    # so the fixture puts the owner's row back when the run ends.
    ghost = SENTINEL_CHARACTERS[2] + 100
    with db.cursor() as cur:
        cur.execute(
            "update cv.issue set deck = %s, description = %s where cv_issue_id = %s",
            (REFETCH_OLD_DECK, REFETCH_OLD_DESCRIPTION, REFETCH_CV),
        )
        cur.execute(
            "insert into cv.character (cv_character_id, name) values (%s, %s)"
            " on conflict (cv_character_id) do nothing",
            (ghost, "Fixture Ghost"),
        )
        cur.execute(
            "insert into cv.issue_character (cv_issue_id, cv_character_id)"
            " values (%s, %s) on conflict do nothing",
            (REFETCH_CV, ghost),
        )
        cur.execute(
            "insert into cv.person (cv_person_id, name) values (%s, %s)"
            " on conflict (cv_person_id) do nothing",
            (SENTINEL_PEOPLE[2], REFETCH_OLD_WRITER),
        )
        cur.execute(
            "insert into cv.issue_person (cv_issue_id, cv_person_id, role)"
            " values (%s, %s, 'write') on conflict do nothing",
            (REFETCH_CV, SENTINEL_PEOPLE[2]),
        )
        cur.execute(
            "insert into cv.credit_fetch (kind, target_id, credits)"
            " values ('issue', %s, 1) on conflict do nothing",
            (REFETCH_CV,),
        )
    db.commit()
    cv_state.add("cv.character", ghost)
    cv_state.add("cv.issue_character", REFETCH_CV, ghost)
    log_mark = request_log_mark(db)

    env = {
        "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
        "LONGBOX_TEST_TOKEN": _token(client),
        "LONGBOX_TEST_FETCH_ISSUE": str(fetch_issue),
        "LONGBOX_TEST_REFETCH_ISSUE": str(refetch_issue),
        "LONGBOX_TEST_REFUSE_ISSUE": str(refetch_issue),
        "LONGBOX_TEST_FETCH_COVER": FETCH_COVER,
        "LONGBOX_TEST_FETCH_DECK": FETCH_DECK,
        "LONGBOX_TEST_FETCH_WRITER": FETCH_WRITER,
        "LONGBOX_TEST_REFETCH_DECK": REFETCH_DECK,
        "LONGBOX_TEST_REFETCH_OLD_DECK": REFETCH_OLD_DECK,
        "LONGBOX_TEST_REFETCH_PERSON": REFETCH_PERSON,
        "LONGBOX_TEST_REFETCH_OLD_WRITER": REFETCH_OLD_WRITER,
        "LONGBOX_TEST_REFUSAL": "rolling hour is full",
    }
    result = vitest(["src/issue_fetch.test.tsx"], {**env, "LONGBOX_TEST_FETCH_MODE": "fetch"})
    if result.returncode != 0:
        raise AssertionError(result.stdout + result.stderr)

    # The first press stored the page the issue never had; the second replaced what a
    # half-filled pass left. Both are the real route, so both are facts in the tables.
    assert page_marker(db, FETCH_CV) is True
    assert page_copy(db, FETCH_CV) is not None
    later = page_copy(db, REFETCH_CV)
    assert later is not None and later[4] == REFETCH_DECK
    assert page_cast(db, REFETCH_CV) == {SENTINEL_CHARACTERS[2]}
    # A recorded run keeps its calls in memory: the live budget did not move.
    assert spent(log_since(db, log_mark), {str(FETCH_CV), str(REFETCH_CV)}) == []

    # The other half of the claim: a full hour is refused, and the reason is the toast.
    filler = "d87-ui-budget"
    with db.cursor() as cur:
        cur.execute(
            "insert into cv.request_log (endpoint, status)"
            " select %s, 200 from generate_series(1, %s)",
            (filler, hourly_limit),
        )
    db.commit()
    try:
        refused = vitest(
            ["src/issue_fetch.test.tsx"], {**env, "LONGBOX_TEST_FETCH_MODE": "refuse"}
        )
        assert refused.returncode == 0, refused.stdout + refused.stderr
    finally:
        with db.cursor() as cur:
            cur.execute("delete from cv.request_log where endpoint = %s", (filler,))
        db.commit()

# --------------------------------------------------------------------------- #
# D94: the owner's issue — story content only, and the fetched cast projected
# --------------------------------------------------------------------------- #


def comicvine_cast(db: psycopg.Connection, gcd_issue_id: int) -> list[tuple[int, str]]:
    """The issue's ComicVine-labelled appearances, as the page's own reader sees them."""
    with db.cursor() as cur:
        cur.execute(
            "select cc.id, cc.name from character_issue chi"
            " join canonical_character cc on cc.id = chi.canonical_character_id"
            " where chi.gcd_issue_id = %s and chi.source = 'comicvine'"
            " order by cc.name",
            (gcd_issue_id,),
        )
        return list(cur.fetchall())


def test_the_reported_issue_prints_content_and_the_fetched_cast(
    server: str, client: httpx.Client, db: psycopg.Connection
) -> None:
    """D94, on the issue the owner reported: `#/issues/62` after a recorded refetch."""
    issue = issue_id(db, D94_CV)
    with db.cursor() as cur:
        cur.execute(
            "select gcd_issue_id from canonical_issue where id = %s", (issue,)
        )
        assert cur.fetchone()[0] == D94_GCD
        # The half the fix has to fill starts empty, and the story half is the prompt's
        # own case: two names, no promo, no column.
        cur.execute(
            "select s.name from issue_story_character s"
            " join gcd.gcd_story st on st.id = s.story_id"
            " join gcd.gcd_story_type t on t.id = st.type_id"
            " where s.gcd_issue_id = %s and t.name = any(%s)"
            " order by s.story_id, s.position",
            (D94_GCD, list(STORY_CONTENT_TYPES)),
        )
        assert [row[0] for row in cur.fetchall()] == D94_STORY_NAMES

    mark = request_log_mark(db)
    # Full-row snapshot before the delete below: DerivedRestore diffs every
    # pre-existing row of `character_issue` (all columns), `character_stats` (all
    # counts including `updated_at`) and the other derived tables, then restores
    # only what moved and verifies each table matches the snapshot exactly.
    restoration = DerivedRestore(db)
    before = comicvine_cast(db, D94_GCD)
    try:
        if before:
            # An interrupted run of this test can leave its own projection behind, and
            # the claim is about what a fetch *adds*. Start from the unprojected state;
            # the `finally` below puts back exactly what was found.
            with db.cursor() as cur:
                cur.execute(
                    "delete from character_issue"
                    " where gcd_issue_id = %s and source = 'comicvine'",
                    (D94_GCD,),
                )
            db.commit()
        assert comicvine_cast(db, D94_GCD) == [], "the case starts with the cast unprojected"
        with restoring(db, CV_TABLES) as touched:
            touched.add("cv.issue", D94_CV)
            touched.add("cv.credit_fetch", "issue", D94_CV)
            with db.cursor() as cur:
                cur.execute(
                    "select cv_character_id from cv.issue_character"
                    " where cv_issue_id = %s",
                    (D94_CV,),
                )
                credited = {row[0] for row in cur.fetchall()}
            # The refetch replaces every credit row, so every row it can touch is named
            # — the ones already there and the four the recording credits.
            touched.add_all(
                "cv.issue_character",
                [(D94_CV, character) for character in credited | set(D94_CAST_IDS)],
            )

            plan, job = fetches.post_and_wait(
                client, f"/issues/{issue}/fetch?overwrite=true"
            )
            # D144 gave every fetch answer a `pairing` key, so this is the three
            # fields the block named rather than the whole dict.
            assert (plan["planned_calls"], plan["queued"], plan["reason"]) == (
                1,
                True,
                None,
            )
            assert job is not None and job["state"] == "done", job

            # --- the tables: four appearances, labelled ComicVine --------------
            cast = comicvine_cast(db, D94_GCD)
            assert sorted(name for _, name in cast) == sorted(D94_CAST_PERSONAS)
            with db.cursor() as cur:
                cur.execute(
                    "select cc.name, vi.source, vi.on_shelf from v_character_issue vi"
                    " join canonical_character cc on cc.id = vi.canonical_id"
                    " where vi.issue_id = %s and vi.source = 'comicvine'"
                    " order by cc.name",
                    (D94_GCD,),
                )
                assert cur.fetchall() == [
                    (name, "comicvine", True) for name in sorted(D94_CAST_NAMES)
                ]

            # --- the payload the page renders ----------------------------------
            detail = client.get(f"/issues/{issue}/detail").json()
            printed = [(item["source"], item["name"]) for item in detail["characters"]]
            assert printed == [
                ("gcd", "AI"),
                ("gcd", "Doctor Benjamin"),
                *[("comicvine", name) for name in sorted(D94_CAST_NAMES)],
            ], printed
            for ghost in D94_FURNITURE:
                assert ghost not in [name for _, name in printed], (
                    f"{ghost} is still printed as the issue's cast"
                )
            # One row per person: a person both sources credit would appear once, and
            # `seen` in the loader is what guarantees it. Here it is asserted on the ids.
            ids = [
                item["canonical_character_id"]
                for item in detail["characters"]
                if item["canonical_character_id"] is not None
            ]
            assert len(ids) == len(set(ids))

            # --- the page, in jsdom, over this server --------------------------
            env = {
                "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_D94_ISSUE": str(issue),
                "LONGBOX_TEST_D94_STORY": json.dumps(D94_STORY_NAMES),
                "LONGBOX_TEST_D94_CAST": json.dumps(D94_CAST_NAMES),
                "LONGBOX_TEST_D94_FURNITURE": json.dumps(D94_FURNITURE),
            }
            result = vitest(["src/issue_characters.test.tsx"], env)
            assert result.returncode == 0, result.stdout + result.stderr

            # --- twice is once --------------------------------------------------
            again, second = fetches.post_and_wait(
                client, f"/issues/{issue}/fetch?overwrite=true"
            )
            # D144's `pairing` key rides on every fetch answer; these are the three
            # fields this test is about.
            assert (again["planned_calls"], again["queued"], again["reason"]) == (
                1,
                True,
                None,
            )
            assert second is not None and second["state"] == "done", second
            assert comicvine_cast(db, D94_GCD) == cast, "a refetch moved the cast"
            assert client.get(f"/issues/{issue}/detail").json()["characters"] == detail[
                "characters"
            ]
    finally:
        restoration.restore(db)

    assert comicvine_cast(db, D94_GCD) == before
    assert spent(log_since(db, mark), watched_ids(db, [issue])) == []


# --------------------------------------------------------------------------- #
# D95: a credit is a person's door
# --------------------------------------------------------------------------- #

#: Robin II: The Joker's Wild! #3 — eight real credit lines, all of whose people
#: the catalogue can now name, so the unresolved-credit case is a synthetic writer
#: seeded and removed by this wrapper alone.
D95_CV = 34929
D95_WRITER = ("Chuck Dixon", 986512)
D95_UNRESOLVED_ID = 993_950_001
D95_UNRESOLVED_NAME = "Longbox Synthetic Unresolved Creator"
D95_UNRESOLVED_ROLE = "writer"


def d95_unresolved_credit_absent(db: psycopg.Connection) -> None:
    """Fail closed unless the synthetic person, name, creator and credit are absent."""
    checks = (
        (
            "person id",
            "select count(*) from cv.person where cv_person_id = %s",
            (D95_UNRESOLVED_ID,),
        ),
        (
            "person name",
            "select count(*) from cv.person where lower(name) = lower(%s)",
            (D95_UNRESOLVED_NAME,),
        ),
        (
            "canonical creator id or person link",
            "select count(*) from canonical_creator"
            " where id = %s or cv_creator_id = %s",
            (D95_UNRESOLVED_ID, D95_UNRESOLVED_ID),
        ),
        (
            "canonical creator name",
            "select count(*) from canonical_creator where lower(name) = lower(%s)",
            (D95_UNRESOLVED_NAME,),
        ),
        (
            "issue-person pair",
            "select count(*) from cv.issue_person"
            " where cv_issue_id = %s and cv_person_id = %s",
            (D95_CV, D95_UNRESOLVED_ID),
        ),
    )
    with db.cursor() as cur:
        for label, sql, params in checks:
            cur.execute(sql, params)
            if cur.fetchone()[0]:
                raise AssertionError(
                    f"D95 unresolved-credit fixture collision: {label} already exists"
                )


def d95_seed_unresolved_credit(db: psycopg.Connection) -> None:
    """Add one synthetic raw writer credit and commit it for the server's connection."""
    db.rollback()
    try:
        d95_unresolved_credit_absent(db)
        with db.cursor() as cur:
            cur.execute(
                "insert into cv.person (cv_person_id, name) values (%s, %s)",
                (D95_UNRESOLVED_ID, D95_UNRESOLVED_NAME),
            )
            cur.execute(
                "insert into cv.issue_person (cv_issue_id, cv_person_id, role)"
                " values (%s, %s, %s)",
                (D95_CV, D95_UNRESOLVED_ID, D95_UNRESOLVED_ROLE),
            )
        db.commit()
    except Exception:
        db.rollback()
        raise


def d95_delete_unresolved_credit(db: psycopg.Connection) -> None:
    """Remove only the exact synthetic pair and person, then prove zero are left."""
    db.rollback()
    with db.cursor() as cur:
        cur.execute(
            "delete from cv.issue_person"
            " where cv_issue_id = %s and cv_person_id = %s",
            (D95_CV, D95_UNRESOLVED_ID),
        )
        cur.execute(
            "delete from cv.person where cv_person_id = %s and name = %s",
            (D95_UNRESOLVED_ID, D95_UNRESOLVED_NAME),
        )
    db.commit()
    with db.cursor() as cur:
        cur.execute(
            "select (select count(*) from cv.issue_person"
            "        where cv_issue_id = %s and cv_person_id = %s),"
            "       (select count(*) from cv.person"
            "        where cv_person_id = %s or lower(name) = lower(%s)),"
            "       (select count(*) from canonical_creator"
            "        where id = %s or cv_creator_id = %s"
            "        or lower(name) = lower(%s))",
            (
                D95_CV,
                D95_UNRESOLVED_ID,
                D95_UNRESOLVED_ID,
                D95_UNRESOLVED_NAME,
                D95_UNRESOLVED_ID,
                D95_UNRESOLVED_ID,
                D95_UNRESOLVED_NAME,
            ),
        )
        pair_left, person_left, creator_left = cur.fetchone()
    db.rollback()
    assert pair_left == 0 and person_left == 0 and creator_left == 0, (
        "D95 unresolved-credit fixture left rows behind:"
        f" pair={pair_left}, person={person_left}, creator={creator_left}"
    )


def creator_pages(db: psycopg.Connection, issue: int) -> dict[str, int]:
    """The names this issue can open, as `detail.creators` resolves them."""
    detail = load_issue_detail(db, issue)
    assert detail is not None
    ids: dict[str, set[int | None]] = {}
    for creator in detail.creators:
        ids.setdefault(creator.name, set()).add(creator.canonical_creator_id)
    return {
        name: only
        for name, seen in ids.items()
        if len(seen) == 1 and (only := next(iter(seen))) is not None
    }


def test_a_credit_line_is_a_link_and_an_unknown_person_is_not(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D95: `#/issues/62`'s cousin — the credits open their people, in jsdom."""
    d95_seed_unresolved_credit(db)
    try:
        issue = issue_id(db, D95_CV)
        detail = client.get(f"/issues/{issue}/detail").json()

        pages = creator_pages(db, issue)
        assert len(pages) >= 5, f"only {len(pages)} credits resolve: {sorted(pages)}"
        lines = [line["name"] for line in detail["credits"]]
        links = [(name, pages[name]) for name in lines if name in pages]
        plain = [name for name in lines if name not in pages]
        assert len(links) >= 5, f"the page can open only {links}"
        # The synthetic writer seeded above is the unresolved line; the floor is one,
        # not a fixed count, because a creator rebuild that names real people is good
        # news, and the rule this test holds is *every* name with no page stays text —
        # which the page half checks for whichever names arrive here.
        assert len(plain) >= 1, f"no unresolved credit to hold: {lines}"
        assert D95_UNRESOLVED_NAME in plain, (
            f"the synthetic unresolved credit is missing: {plain}"
        )
        # The live pin: the writer of this issue, by the id the catalogue gave them.
        assert D95_WRITER in links, f"the writer is not linkable: {links}"

        mark = request_log_mark(db)
        result = vitest(
            ["src/issue_creators.test.tsx"],
            {
                "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_CREATORS_ISSUE": str(issue),
                "LONGBOX_TEST_CREATORS_LINKS": json.dumps(links),
                "LONGBOX_TEST_CREATORS_PLAIN": json.dumps(plain),
            },
        )
        assert result.returncode == 0, result.stdout + result.stderr

        # A read page: opening it, and following a credit, asks ComicVine nothing.
        assert log_since(db, mark) == []
    finally:
        d95_delete_unresolved_credit(db)


# --------------------------------------------------------------------------- #
# D121: the "CV only" chip and the "Match to GCD" button
# --------------------------------------------------------------------------- #

#: D121's fixture: a catalogue volume whose name, publisher, year and issue numbers
#: answer the shared synthetic high-ID GCD series (the shared synthetic name and
#: publisher constants, 1936), and no crosswalk row of its own. That is what makes the
#: matcher able to pair it — the D117 tier is the thing D121's button runs — and what
#: makes the page able to say "CV only" before the click.
D121_VOLUME = 994821
D121_NAME = GCD_PAIRING_NAME
D121_PUBLISHER = GCD_PAIRING_PUBLISHER_NAME
D121_YEAR = 1936
D121_ISSUES = (
    (994821001, "3", "1936-07-00"),
    (994821002, "4", "1936-08-00"),
    (994821003, "5", "1936-09-00"),
)


def d121_cleanup(db: psycopg.Connection) -> None:
    """Remove exactly what the fixture wrote, crosswalk rows included (D42)."""
    db.rollback()
    with db.cursor() as cur:
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in "
            "(select id from canonical_issue where cv_issue_id in "
            " (select cv_issue_id from cv.issue where cv_volume_id = %s))",
            (D121_VOLUME,),
        )
        cur.execute(
            "delete from canonical_issue where cv_issue_id in "
            "(select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (D121_VOLUME,),
        )
        cur.execute(
            "delete from issue_crosswalk where cv_issue_id in "
            "(select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (D121_VOLUME,),
        )
        cur.execute(
            "delete from volume_crosswalk where cv_volume_id = %s", (D121_VOLUME,)
        )
        cur.execute(
            "delete from volume_pairing where cv_volume_id = %s", (D121_VOLUME,)
        )
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s", (D121_VOLUME,)
        )
        cur.execute("delete from cv.issue where cv_volume_id = %s", (D121_VOLUME,))
        cur.execute("delete from cv.issue_status where cv_volume_id = %s", (D121_VOLUME,))
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = %s", (D121_VOLUME,)
        )
    delete_gcd_pairing_fixture(db)
    db.commit()


def d121_seed(db: psycopg.Connection) -> int:
    """Make the unpaired volume and its cv-only issues; return the first issue's id."""
    d121_cleanup(db)
    seed_gcd_pairing_fixture(db)
    with db.cursor() as cur:
        cur.execute(
            "insert into cv.catalog_volume "
            "(cv_volume_id, name, publisher_name, start_year) values (%s, %s, %s, %s)",
            (D121_VOLUME, D121_NAME, D121_PUBLISHER, D121_YEAR),
        )
        for cv_issue_id, number, cover_date in D121_ISSUES:
            cur.execute(
                "insert into cv.issue "
                "(cv_issue_id, cv_volume_id, issue_number, cover_date) "
                "values (%s, %s, %s, %s)",
                (cv_issue_id, D121_VOLUME, number, cover_date),
            )
    db.commit()
    # The canonical rows a fetch writes (D83): cv-only, no GCD identity — exactly the
    # state the chip labels and the button fixes.
    ensure_cv_issue_rows(db, D121_VOLUME)
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where cv_issue_id = %s",
            (D121_ISSUES[0][0],),
        )
        return int(cur.fetchone()[0])


def test_d121_the_cv_only_chip_and_the_match_button(
    server: str, client: httpx.Client, db: psycopg.Connection
) -> None:
    """D121's done-check: the flags, the chip, the route, and the second click."""
    mark = request_log_mark(db)
    restoration = DerivedRestore(db)
    try:
        first_issue = d121_seed(db)
        volume = client.get(f"/volumes/{D121_VOLUME}", timeout=60.0).json()
        assert volume["paired"] is False, volume
        before = client.get(f"/issues/{first_issue}/detail", timeout=60.0).json()
        assert before["gcd_linked"] is False, before

        env = {
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_MATCH_ISSUE": str(first_issue),
        }
        result = vitest(["src/issue_match.test.tsx"], env)
        assert result.returncode == 0, result.stdout + result.stderr

        # The click was the route: one crosswalk row per issue, and the volume's own.
        after = client.get(f"/volumes/{D121_VOLUME}", timeout=60.0).json()
        assert after["paired"] is True, after
        linked = client.get(f"/issues/{first_issue}/detail", timeout=60.0).json()
        assert linked["gcd_linked"] is True, linked
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from issue_crosswalk where orphaned_at is null "
                "and cv_issue_id in (select cv_issue_id from cv.issue "
                "where cv_volume_id = %s)",
                (D121_VOLUME,),
            )
            assert cur.fetchone()[0] == len(D121_ISSUES)
            cur.execute(
                "select count(*) from volume_crosswalk "
                "where cv_volume_id = %s and orphaned_at is null",
                (D121_VOLUME,),
            )
            assert cur.fetchone()[0] == 1

        # A second click is the idempotence: same code, nothing written.
        again = client.post(f"/volumes/{D121_VOLUME}/pair", timeout=60.0).json()
        assert again["already_paired"] is True, again
        assert again["reason"] == "already paired"
        assert again["issues_crosswalked"] == 0
        assert again["volume_paired"] is True

        # M27: the route is mutating, so it is behind the cookie like every other write.
        bare = httpx.post(f"{server}/volumes/{D121_VOLUME}/pair", timeout=30.0)
        assert bare.status_code == 401, bare.status_code
    finally:
        d121_cleanup(db)
        restoration.restore(db)
    # No ComicVine call: the matcher reads the dump, and the button spends nothing.
    assert log_since(db, mark) == [], log_since(db, mark)


# --------------------------------------------------------------------------- #
# D129: the pair route re-projects the casts of the pages it already had
# --------------------------------------------------------------------------- #

#: D129's fixture: D121's shape — a catalogue volume whose name, publisher, year and
#: numbers answer the shared synthetic high-ID GCD series — carrying the two casts a
#: deep fetch would have stored while the volume was still unpaired. The characters are
#: synthetic and cascade away with their canonical rows, so the cleanup is two deletes.
D129_VOLUME = 994831
D129_NAME = GCD_PAIRING_NAME
D129_PUBLISHER = GCD_PAIRING_PUBLISHER_NAME
D129_YEAR = 1936
D129_ISSUES = (
    (994831001, "3", "1936-07-00", 994831101, "Synthetic D129 A"),
    (994831002, "4", "1936-08-00", 994831102, "Synthetic D129 B"),
)


def d129_cleanup(db: psycopg.Connection) -> None:
    """Remove the fixture, characters first: their rows cascade from `canonical_character`."""
    db.rollback()
    with db.cursor() as cur:
        cur.execute(
            "delete from canonical_character where cv_character_id = any(%s)",
            ([issue[3] for issue in D129_ISSUES],),
        )
        # By the character ids, not through the volume: a run killed between the inserts
        # leaves cast rows whose `cv.issue` row the delete below has already reached.
        cur.execute(
            "delete from cv.issue_character where cv_character_id = any(%s)",
            ([issue[3] for issue in D129_ISSUES],),
        )
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in "
            "(select id from canonical_issue where cv_issue_id in "
            " (select cv_issue_id from cv.issue where cv_volume_id = %s))",
            (D129_VOLUME,),
        )
        cur.execute(
            "delete from canonical_issue where cv_issue_id in "
            "(select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (D129_VOLUME,),
        )
        cur.execute(
            "delete from issue_crosswalk where cv_issue_id in "
            "(select cv_issue_id from cv.issue where cv_volume_id = %s)",
            (D129_VOLUME,),
        )
        cur.execute(
            "delete from volume_crosswalk where cv_volume_id = %s", (D129_VOLUME,)
        )
        cur.execute(
            "delete from volume_pairing where cv_volume_id = %s", (D129_VOLUME,)
        )
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s", (D129_VOLUME,)
        )
        cur.execute("delete from cv.issue where cv_volume_id = %s", (D129_VOLUME,))
        cur.execute(
            "delete from cv.issue_status where cv_volume_id = %s", (D129_VOLUME,)
        )
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = %s", (D129_VOLUME,)
        )
    delete_gcd_pairing_fixture(db)
    db.commit()


def d129_seed(db: psycopg.Connection) -> list[int]:
    """The unpaired volume with two stored pages and their raw casts."""
    d129_cleanup(db)
    seed_gcd_pairing_fixture(db)
    characters = [
        (cv_character_id, name)
        for _, _, _, cv_character_id, name in D129_ISSUES
    ]
    with db.cursor() as cur:
        cur.execute(
            "insert into cv.catalog_volume "
            "(cv_volume_id, name, publisher_name, start_year) values (%s, %s, %s, %s)",
            (D129_VOLUME, D129_NAME, D129_PUBLISHER, D129_YEAR),
        )
        for cv_issue_id, number, cover_date, cv_character_id, _ in D129_ISSUES:
            cur.execute(
                "insert into cv.issue "
                "(cv_issue_id, cv_volume_id, issue_number, cover_date) "
                "values (%s, %s, %s, %s)",
                (cv_issue_id, D129_VOLUME, number, cover_date),
            )
            cur.execute(
                "insert into cv.issue_character (cv_issue_id, cv_character_id) "
                "values (%s, %s)",
                (cv_issue_id, cv_character_id),
            )
        for cv_character_id, name in characters:
            cur.execute(
                "insert into canonical_character (cv_character_id, name) "
                "values (%s, %s)",
                (cv_character_id, name),
            )
    db.commit()
    ensure_cv_issue_rows(db, D129_VOLUME)
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where cv_issue_id = any(%s)"
            " order by cv_issue_id",
            ([issue[0] for issue in D129_ISSUES],),
        )
        return [int(row[0]) for row in cur.fetchall()]


def test_d129_the_pair_route_projects_the_casts_of_the_pages_it_already_had(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D129's done-check, through the route the owner will press."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    mark = request_log_mark(db)
    restoration = DerivedRestore(db)
    try:
        issues = d129_seed(db)
        # Before the pair: the pages are open, and print no cast.
        for issue in issues:
            before = client.get(f"/issues/{issue}/detail", timeout=60.0).json()
            assert before["gcd_linked"] is False, before
            assert before["characters"] == [], before["characters"]

        paired = client.post(f"/volumes/{D129_VOLUME}/pair", timeout=120.0)
        assert paired.status_code == 200, paired.text
        assert paired.json()["volume_paired"] is True, paired.json()

        # After: the cast the fetch stored, on both pages, labelled ComicVine's.
        for issue, (_, _, _, _, name) in zip(issues, D129_ISSUES, strict=True):
            detail = client.get(f"/issues/{issue}/detail", timeout=60.0).json()
            assert detail["gcd_linked"] is True, detail
            cast = {member["name"]: member["source"] for member in detail["characters"]}
            assert name in cast, f"{name} is not on the page: {cast}"
            assert cast[name] == "comicvine", cast

        # And the count moved with the rows (D97's refresh, which the projection calls).
        with db.cursor() as cur:
            cur.execute(
                "select cs.owned_issues from character_stats cs"
                " join canonical_character cc on cc.id = cs.canonical_id"
                " where cc.cv_character_id = %s",
                (D129_ISSUES[0][3],),
            )
            assert cur.fetchone() == (1,), "the cast was projected and not counted"

        # A second click is the idempotence: nothing written, nothing re-projected.
        again = client.post(f"/volumes/{D129_VOLUME}/pair", timeout=120.0)
        assert again.status_code == 200, again.text
        assert again.json()["already_paired"] is True
        assert again.json()["issues_crosswalked"] == 0
    finally:
        d129_cleanup(db)
        restoration.restore(db)
    assert log_since(db, mark) == [], "the projection asked ComicVine something"


# ---------------------------------------------------------------------------
# D135: an owned collection leads "Collected in", and the header says "Owned"
# ---------------------------------------------------------------------------


def d135_issue_in_many_books(conn: psycopg.Connection, least: int = 5) -> int:
    """An issue collected in `least` books, none of them owned on this database."""
    with conn.cursor() as cur:
        cur.execute(
            "select ei.canonical_issue_id"
            " from edition_issue ei"
            " where not exists ("
            "   select 1 from user_edition_owned o"
            "   where o.canonical_edition_id = ei.canonical_edition_id)"
            " group by 1 having count(*) >= %s"
            " order by count(*) desc, 1 limit 1",
            (least,),
        )
        row = cur.fetchone()
    assert row is not None, f"no issue is collected in {least} unowned books"
    return row[0]


def d135_books(conn: psycopg.Connection, issue: int) -> list[int]:
    """The books that reprint `issue`, in the database's own C2 order."""
    with conn.cursor() as cur:
        cur.execute(
            "select e.id from edition_issue ei"
            " join canonical_edition e on e.id = ei.canonical_edition_id"
            " where ei.canonical_issue_id = %s"
            " order by lower(e.name), e.number, e.id",
            (issue,),
        )
        return [row[0] for row in cur.fetchall()]


def test_d135_an_owned_collection_leads_the_collected_in(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """The two halves of (a) and (b): where the rows sit, and what the page says."""
    issue = d135_issue_in_many_books(db)
    log_mark = request_log_mark(db)
    books = d135_books(db, issue)
    assert len(books) >= 5, "the fixture issue needs at least five books"

    env = {
        "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
        "LONGBOX_TEST_TOKEN": _token(client),
        "LONGBOX_TEST_ISSUE": str(issue),
    }

    # --- nothing owned: no badge, and the order C2 gives -------------------
    plain = client.get(f"/issues/{issue}/detail").json()
    assert plain["owned"] is False, "an issue nobody has a book for reads owned"
    assert [item["canonical_edition_id"] for item in plain["editions"]] == books
    assert not any(item["owned"] for item in plain["editions"])

    unowned = vitest(
        ["src/issue.test.tsx", "-t", "D135"],
        {**env, "LONGBOX_TEST_OWNED_COLLECTIONS": "0"},
    )
    assert unowned.returncode == 0, unowned.stdout + unowned.stderr

    # --- two of them owned: they lead, in their own name order -------------
    # The last two in the old order, so the change is not the old order by luck.
    owned = books[-2:]
    restore_user_state.add_all("user_edition_owned", [(edition,) for edition in owned])
    with db.cursor() as cur:
        cur.executemany(
            "insert into user_edition_owned (canonical_edition_id) values (%s)"
            " on conflict do nothing",
            [(edition,) for edition in owned],
        )
    db.commit()
    try:
        body = client.get(f"/issues/{issue}/detail").json()
        assert body["owned"] is True, "the page still says nothing is collected"
        ids = [item["canonical_edition_id"] for item in body["editions"]]
        head = [row for row in books if row in owned]
        assert ids[:2] == head, f"the owned books did not lead: {ids[:4]}"
        assert ids[2:] == [row for row in books if row not in owned]
        assert all(item["owned"] for item in body["editions"][:2])
        assert not any(item["owned"] for item in body["editions"][2:])

        got_owned = vitest(
            ["src/issue.test.tsx", "-t", "D135"],
            {**env, "LONGBOX_TEST_OWNED_COLLECTIONS": "1"},
        )
        assert got_owned.returncode == 0, got_owned.stdout + got_owned.stderr
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from user_edition_owned"
                " where canonical_edition_id = any(%s)",
                (owned,),
            )
        db.commit()

    assert spent(log_since(db, log_mark), watched_ids(db, [issue])) == [], (
        "serving the page called ComicVine"
    )


def test_d135_an_owned_custom_book_also_raises_the_chip(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """Owner decision 2026-11-28: the "Owned" chip counts custom books too."""
    issue = d135_issue_in_many_books(db)
    log_mark = request_log_mark(db)
    with db.cursor() as cur:
        cur.execute(
            "insert into user_edition (name, format, owned) values (%s, %s, false)"
            " returning id",
            ("D135 custom book", "custom"),
        )
        book = cur.fetchone()[0]
        cur.execute(
            "insert into user_edition_issue (user_edition_id, canonical_issue_id, position)"
            " values (%s, %s, 1)",
            (book, issue),
        )
    db.commit()
    try:
        plain = client.get(f"/issues/{issue}/detail").json()
        assert plain["owned"] is False
        with db.cursor() as cur:
            cur.execute("update user_edition set owned = true where id = %s", (book,))
        db.commit()
        body = client.get(f"/issues/{issue}/detail").json()
        assert body["owned"] is True, "an owned custom book did not raise the chip"
    finally:
        with db.cursor() as cur:
            cur.execute("delete from user_edition_issue where user_edition_id = %s", (book,))
            cur.execute("delete from user_edition where id = %s", (book,))
        db.commit()

    assert spent(log_since(db, log_mark), watched_ids(db, [issue])) == [], (
        "serving the page called ComicVine"
    )


#: D202: a person id no real credit uses, for the seeded NULL-role row.
D202_PERSON = 900_000_201


def test_d202_a_null_role_credit_does_not_500_the_detail(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D202: a `cv.issue_person` row with a NULL role renders, in the editing foot."""
    page = issue_id(db, PAGE_CV)
    with db.cursor() as cur:
        cur.execute(
            "insert into cv.person (cv_person_id, name) values (%s, %s)",
            (D202_PERSON, "D202 Null Role"),
        )
        cur.execute(
            "insert into cv.issue_person (cv_issue_id, cv_person_id, role) values (%s, %s, NULL)",
            (PAGE_CV, D202_PERSON),
        )
    db.commit()
    try:
        response = client.get(f"/issues/{page}/detail")
        assert response.status_code == 200, response.text
        payload = response.json()
        seeded = [c for c in payload["creators"] if c["cv_person_id"] == D202_PERSON]
        assert len(seeded) == 1, "the NULL-role credit is not in the creators list"
        assert seeded[0]["role"] == "", "the NULL role was not coalesced to ''"
        assert seeded[0]["name"] == "D202 Null Role"
        assert "D202 Null Role" in payload["editing"], (
            "a role-less credit vanished instead of landing in the editing disclosure"
        )
        assert all(
            line["name"] != "D202 Null Role" for line in payload["credits"]
        ), "a role-less credit was given a credit line"
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from cv.issue_person where cv_issue_id = %s and cv_person_id = %s",
                (PAGE_CV, D202_PERSON),
            )
            cur.execute("delete from cv.person where cv_person_id = %s", (D202_PERSON,))
        db.commit()


def test_d202_credit_lines_maps_an_empty_role_to_editing() -> None:
    """D202, the unit half: `role == ""` splits to no words, so the person is editing."""
    lines, editing, total = credit_lines(
        [IssueCreator(cv_person_id=1, name="Null Role", role="", canonical_creator_id=None)]
    )
    assert lines == [], "an empty role produced a credit line"
    assert editing == ["Null Role"], "an empty role did not land in the editing list"
    assert total == 1, "the person was not counted"


#: D207: a three-member roster seeded on Absolute Batman #3's one content story
#: (gcd_story 4128405), whose own cast is just AI and Doctor Benjamin. "Bruce Wayne"
#: is also a member on its own, so the roster pins the `seen` dedup: the second naming
#: of the same person must not print twice.
D207_ROSTER = "D207 League [Batman [Bruce Wayne]; Bruce Wayne; Nobody At All]"
D207_STORY = 4128405
D207_BRUCE_CANONICAL = 33054378


def test_d207_a_team_roster_expands_into_its_members(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D207: the blob row is not printed — one pill per member, deduped, is."""
    page = issue_id(db, D94_CV)
    with db.cursor() as cur:
        cur.execute("select gcd_issue_id from canonical_issue where id = %s", (page,))
        gcd_issue_id = cur.fetchone()[0]
        assert gcd_issue_id == D94_GCD

    before = client.get(f"/issues/{page}/detail").json()["characters"]
    assert [c["name"] for c in before[:2]] == D94_STORY_NAMES, "the fixture issue changed"

    try:
        with db.cursor() as cur:
            cur.execute(
                "insert into issue_story_character "
                "(story_id, position, gcd_issue_id, story_type, story_title, "
                " name, role, qualifiers, canonical_character_id) "
                "values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    D207_STORY,
                    9000,
                    gcd_issue_id,
                    19,
                    "The Zoo, Part Three of Five",
                    D207_ROSTER,
                    None,
                    "",
                    None,
                ),
            )
        db.commit()

        response = client.get(f"/issues/{page}/detail")
        assert response.status_code == 200, response.text
        after = response.json()["characters"]

        # No blob row: the team name itself is not a pill.
        assert not any("D207 League" in c["name"] for c in after), (
            "the roster blob still prints as one pill"
        )

        # The members print, with the alter ego as disambiguation and the canonical id
        # resolved through it.
        batman = [c for c in after if c["name"] == "Batman"]
        assert len(batman) == 1, f"Batman prints {len(batman)} times: {batman}"
        assert batman[0]["canonical_character_id"] == D207_BRUCE_CANONICAL
        assert batman[0]["disambiguation"] == "Bruce Wayne"
        assert batman[0]["source"] == "gcd"

        # "Bruce Wayne" as a plain member resolves to the same canonical id and is
        # folded into that one pill by the `seen` set — the same fold that keeps a
        # ComicVine row sharing the id to one pill.
        bruces = [c for c in after if c["canonical_character_id"] == D207_BRUCE_CANONICAL]
        assert len(bruces) == 1, f"the roster printed Bruce Wayne {len(bruces)} times"

        # A member no row carries still prints, unlinked — like "Parademons".
        nobody = [c for c in after if c["name"] == "Nobody At All"]
        assert len(nobody) == 1
        assert nobody[0]["canonical_character_id"] is None
        assert nobody[0]["source"] == "gcd"

        # The issue's own two names are untouched.
        assert [c["name"] for c in after[:2]] == D94_STORY_NAMES
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from issue_story_character "
                "where story_id = %s and position = 9000",
                (D207_STORY,),
            )
        db.commit()
        restored = client.get(f"/issues/{page}/detail").json()["characters"]
        assert [c["name"] for c in restored] == [c["name"] for c in before]


#: D225: the owner's shape on #/issues/3898610 — a roster whose members carry no
#: brackets of their own — printed beside an alter-ego list, which stays one pill at any
#: length. Both are all-bare; only the count and GCD's alias words tell them apart.
D225_ROSTER = "D225 League [Batman; Bruce Wayne; Nobody At All]"
D225_ALIASES = "D225 Man [also as D225 Alias One; D225 Alias Two]"


def test_d225_a_bare_roster_expands_and_an_alter_ego_list_does_not(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D225: no blob pill for a bracket-less roster; the alias list prints as it did."""
    page = issue_id(db, D94_CV)
    with db.cursor() as cur:
        cur.execute("select gcd_issue_id from canonical_issue where id = %s", (page,))
        gcd_issue_id = cur.fetchone()[0]

    before = client.get(f"/issues/{page}/detail").json()["characters"]
    assert [c["name"] for c in before[:2]] == D94_STORY_NAMES, "the fixture issue changed"

    try:
        with db.cursor() as cur:
            for position, name in ((9100, D225_ROSTER), (9101, D225_ALIASES)):
                cur.execute(
                    "insert into issue_story_character "
                    "(story_id, position, gcd_issue_id, story_type, story_title, "
                    " name, role, qualifiers, canonical_character_id) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        D207_STORY,
                        position,
                        gcd_issue_id,
                        19,
                        "The Zoo, Part Three of Five",
                        name,
                        None,
                        "",
                        None,
                    ),
                )
        db.commit()

        response = client.get(f"/issues/{page}/detail")
        assert response.status_code == 200, response.text
        after = response.json()["characters"]

        # The roster's own name is not a pill: the team is not a character.
        assert not any("D225 League" in c["name"] for c in after), (
            "the bracket-less roster still prints as one blob"
        )

        # Its members do print — and "Batman" and "Bruce Wayne" are one person, so the
        # `seen` fold leaves one pill for the pair.
        bruces = [c for c in after if c["canonical_character_id"] == D207_BRUCE_CANONICAL]
        assert [c["name"] for c in bruces] == ["Batman"], bruces
        assert bruces[0]["disambiguation"] is None
        assert bruces[0]["source"] == "gcd"

        # A member no row carries still prints, unlinked — the D207 rule, kept.
        nobody = [c for c in after if c["name"] == "Nobody At All"]
        assert len(nobody) == 1
        assert nobody[0]["canonical_character_id"] is None

        # The alter-ego list is one pill, whole, exactly as before: GCD's alias word says
        # these are one man's names, so nothing about it splits.
        aliases = [c for c in after if c["name"] == D225_ALIASES]
        assert len(aliases) == 1, [c["name"] for c in after]
        assert aliases[0]["canonical_character_id"] is None
        assert not any(c["name"] == "D225 Alias One" for c in after)

        # The issue's own two names are untouched.
        assert [c["name"] for c in after[:2]] == D94_STORY_NAMES
    finally:
        with db.cursor() as cur:
            cur.execute(
                "delete from issue_story_character "
                "where story_id = %s and position in (9100, 9101)",
                (D207_STORY,),
            )
        db.commit()
        restored = client.get(f"/issues/{page}/detail").json()["characters"]
        assert [c["name"] for c in restored] == [c["name"] for c in before]


#: D225b: one printed name, one pill. Six shapes on one seeded issue, each taken from a
#: live page — `D225b Bare` is a bracket-less member whose name ComicVine's cast also
#: prints from a different canonical row (`#/issues/3898610`'s ten bare members);
#: `D225b Ghost` is a bracket-less member no row carries at all, so at HEAD it printed
#: unlinked beside ComicVine's pill; `D225b Ring [D225b Ring Bearer]` is the same
#: collision carried by a member with a bracket of its own (`#/issues/3450`'s
#: `Wonder Woman [Diana of Themyscira]` beside ComicVine's `Wonder Woman`);
#: `D225b Atom [D225b Ray]` and `D225b Atom [D225b Ryan]` share a printed name but name
#: their own man each (JLU #2's two Atoms), so they stay two; and `D225b Nameless` is a
#: story row of its own — not inside any roster — that no row resolves, printed beside a
#: ComicVine pill of the same name (`#/issues/3898610`'s `Electrocutioner`).
D225B_ROSTER = (
    "D225b League [D225b Bare; D225b Ghost; D225b Ring [D225b Ring Bearer]; "
    "D225b Atom [D225b Ray]; D225b Atom [D225b Ryan]; Nobody At All]"
)
D225B_NAMELESS = "D225b Nameless"
D225B_STORY = 4128405


def d225b_seed(db: psycopg.Connection, gcd_issue_id: int) -> dict[str, int]:
    """The identities the roster collides on, ComicVine's rows, and the two story rows."""
    ids: dict[str, int] = {}
    with db.cursor() as cur:
        # Inserted in this order on purpose: `D225b Bare` comes twice, and the roster
        # resolver's fallback takes the lowest id, so the lowest one is the identity
        # the member picks for itself and the higher one is ComicVine's.
        for key, name in (
            ("bare_own", "D225b Bare"),
            ("bare_cast", "D225b Bare"),
            ("ghost_cast", "D225b Ghost"),
            ("ring_own", "D225b Ring Bearer"),
            ("ring_cast", "D225b Ring"),
            ("ray", "D225b Ray"),
            ("ryan", "D225b Ryan"),
            ("nameless_cast", D225B_NAMELESS),
        ):
            cur.execute(
                "insert into canonical_character (name) values (%s) returning id",
                (name,),
            )
            ids[key] = int(cur.fetchone()[0])
        for key in ("bare_cast", "ghost_cast", "ring_cast", "nameless_cast"):
            cur.execute(
                "insert into character_issue "
                "(canonical_character_id, gcd_issue_id, story_count, source) "
                "values (%s, %s, null, 'comicvine')",
                (ids[key], gcd_issue_id),
            )
        for position, name in ((9200, D225B_ROSTER), (9201, D225B_NAMELESS)):
            cur.execute(
                "insert into issue_story_character "
                "(story_id, position, gcd_issue_id, story_type, story_title, "
                " name, role, qualifiers, canonical_character_id) "
                "values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    D225B_STORY,
                    position,
                    gcd_issue_id,
                    19,
                    "The Zoo, Part Three of Five",
                    name,
                    None,
                    "",
                    None,
                ),
            )
    db.commit()
    return ids


def d225b_cleanup(
    db: psycopg.Connection, gcd_issue_id: int, ids: dict[str, int]
) -> None:
    """Remove exactly what `d225b_seed` wrote: the story rows and the seeded identities."""
    with db.cursor() as cur:
        cur.execute(
            "delete from issue_story_character where story_id = %s "
            "and position in (9200, 9201)",
            (D225B_STORY,),
        )
        cur.execute(
            "delete from character_issue where gcd_issue_id = %s "
            "and canonical_character_id = any(%s)",
            (gcd_issue_id, list(ids.values())),
        )
        cur.execute(
            "delete from canonical_character where id = any(%s)",
            (list(ids.values()),),
        )
    db.commit()


def test_d225b_the_same_printed_name_prints_one_pill(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D225b: a member the issue already resolved by another route adds no pill."""
    page = issue_id(db, D94_CV)
    with db.cursor() as cur:
        cur.execute("select gcd_issue_id from canonical_issue where id = %s", (page,))
        gcd_issue_id = cur.fetchone()[0]
        assert gcd_issue_id == D94_GCD

    before = client.get(f"/issues/{page}/detail").json()["characters"]
    assert [c["name"] for c in before[:2]] == D94_STORY_NAMES, "the fixture issue changed"

    ids: dict[str, int] = {}
    try:
        ids = d225b_seed(db, gcd_issue_id)

        response = client.get(f"/issues/{page}/detail")
        assert response.status_code == 200, response.text
        after = response.json()["characters"]

        # The roster's own name is not a pill (D207's rule, kept).
        assert not any("D225b League" in c["name"] for c in after)

        # A bare member folds into the identity ComicVine's cast prints for the same
        # name, so the name is one pill — and it is ComicVine's row that survives, not
        # the member's own pick.
        bare = [c for c in after if c["name"] == "D225b Bare"]
        assert len(bare) == 1, f"'D225b Bare' prints {len(bare)} times: {bare}"
        assert bare[0]["canonical_character_id"] == ids["bare_cast"]
        assert bare[0]["source"] == "gcd"

        # Same for a bare member no row carries: it folds into the ComicVine pill
        # instead of printing unlinked beside it.
        ghost = [c for c in after if c["name"] == "D225b Ghost"]
        assert len(ghost) == 1, f"'D225b Ghost' prints {len(ghost)} times: {ghost}"
        assert ghost[0]["canonical_character_id"] == ids["ghost_cast"]

        # And for a member that came with its own bracket: the identity the issue
        # already resolved wins over the one the member picked for itself.
        ring = [c for c in after if c["name"] == "D225b Ring"]
        assert len(ring) == 1, f"'D225b Ring' prints {len(ring)} times: {ring}"
        assert ring[0]["canonical_character_id"] == ids["ring_cast"]
        assert ring[0]["disambiguation"] == "D225b Ring Bearer"

        # Two members who share a printed name but name their own man each stay two:
        # nobody on the issue disagrees with either of them.
        atoms = [c for c in after if c["name"] == "D225b Atom"]
        assert len(atoms) == 2, [c["name"] for c in after]
        assert {c["canonical_character_id"] for c in atoms} == {ids["ray"], ids["ryan"]}
        assert {c["disambiguation"] for c in atoms} == {"D225b Ray", "D225b Ryan"}

        # A member nobody names and no cast row carries still prints, unlinked.
        nobody = [c for c in after if c["name"] == "Nobody At All"]
        assert len(nobody) == 1
        assert nobody[0]["canonical_character_id"] is None

        # An entry of the issue that resolved to no row at all is at most a nameless copy
        # of the name ComicVine's cast prints, so it adds no pill of its own — whichever
        # branch produced it. This one is a story row outside the roster.
        nameless = [c for c in after if c["name"] == D225B_NAMELESS]
        assert len(nameless) == 1, f"'{D225B_NAMELESS}' prints {len(nameless)} times"
        assert nameless[0]["canonical_character_id"] == ids["nameless_cast"]
        assert nameless[0]["source"] == "comicvine"

        # The issue's own two names are untouched.
        assert [c["name"] for c in after[:2]] == D94_STORY_NAMES
    finally:
        d225b_cleanup(db, gcd_issue_id, ids)
        restored = client.get(f"/issues/{page}/detail").json()["characters"]
        assert [c["name"] for c in restored] == [c["name"] for c in before]


#: D226c: one pill per person. The two rows ComicVine's catch-up left on the shelf
#: (`#/issues/3898610`'s `Kathy Sutton` twice) are two canonicals printing one printed
#: name with one disambiguation between them — the page cannot tell them apart, so it
#: prints the row with more catalog appearances (`32098374 Blue Devil` at 18 over
#: `13092379` at 2; `39249976 Brainstorm` at 4 over `39249987` at 1). Two rows that
#: *do* name their own man stay two: JLU #2's `The Atom [Ray Palmer]` and `The Atom
#: [Ryan Choi]`. The same issue carries D225c's shape too — an entry the index gives no
#: row to folds into the linked character whose own name list carries its wording.
D226C_ROSTER = (
    "D226c League [D226c Atom [D226c Ray]; D226c Atom [D226c Ryan]; "
    "D226c Doctor Occult [D226c Richard]; D226c Doc Occult]"
)
#: The printed name both `D226c Twin` cast rows carry, one of them 18 issues deep.
D226C_TWIN = "D226c Twin"
#: The name set of the linked row the unlinked member borrows — one whole alias, not a
#: near-spelling, and the reason `D226c Doc Occult` must not fold.
D226C_OCCULT = "D226c Doctor Occult"
D226C_STORY = D207_STORY


def d226c_seed(db: psycopg.Connection, gcd_issue_id: int) -> dict[str, int]:
    """The twin pair, the two Atoms, the occult page and the two unlinked members."""
    ids: dict[str, int] = {}
    with db.cursor() as cur:
        # `twin_low` comes first and so is the row ComicVine's cast answers the bare
        # name with — and it is the row with fewer appearances, so the fold has to move
        # the pill off it rather than keep whichever printed first.
        for key, name, disambiguation in (
            ("twin_low", D226C_TWIN, None),
            ("twin_high", D226C_TWIN, None),
            ("ray", "D226c Ray", None),
            ("ryan", "D226c Ryan", None),
            ("occult", "D226c Dr. Occult", "DC mystic"),
        ):
            cur.execute(
                "insert into canonical_character (name, disambiguation) values (%s, %s)"
                " returning id",
                (name, disambiguation),
            )
            ids[key] = int(cur.fetchone()[0])
        cur.execute(
            "insert into canonical_character_name (canonical_character_id, name,"
            " is_official_name) values (%s, %s, true), (%s, %s, false)",
            (ids["occult"], "D226c Dr. Occult", ids["occult"], D226C_OCCULT),
        )
        for key in ("twin_low", "twin_high", "occult"):
            cur.execute(
                "insert into character_issue"
                " (canonical_character_id, gcd_issue_id, story_count, source)"
                " values (%s, %s, null, 'comicvine')",
                (ids[key], gcd_issue_id),
            )
        # The counts the fold reads: one row 18 issues deep, its twin 2.
        cur.execute(
            "insert into character_stats (canonical_id, catalog_issues) values (%s, 2),"
            " (%s, 18)",
            (ids["twin_low"], ids["twin_high"]),
        )
        cur.execute(
            "insert into issue_story_character"
            " (story_id, position, gcd_issue_id, story_type, story_title, name, role,"
            " qualifiers, canonical_character_id)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                D226C_STORY,
                9300,
                gcd_issue_id,
                19,
                "The Zoo, Part Three of Five",
                D226C_ROSTER,
                None,
                "",
                None,
            ),
        )
    db.commit()
    return ids


def d226c_cleanup(
    db: psycopg.Connection, gcd_issue_id: int, ids: dict[str, int]
) -> None:
    """Remove exactly what `d226c_seed` wrote — the story row and the seeded rows."""
    with db.cursor() as cur:
        cur.execute(
            "delete from issue_story_character where story_id = %s and position = 9300",
            (D226C_STORY,),
        )
        cur.execute(
            "delete from character_issue where gcd_issue_id = %s"
            " and canonical_character_id = any(%s)",
            (gcd_issue_id, list(ids.values())),
        )
        cur.execute(
            "delete from canonical_character where id = any(%s)", (list(ids.values()),)
        )
    db.commit()


def test_d226c_two_rows_the_page_cannot_tell_apart_print_one_pill(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D226c: same printed name and same disambiguation is one person; the Atoms stay two."""
    page = issue_id(db, D94_CV)
    with db.cursor() as cur:
        cur.execute("select gcd_issue_id from canonical_issue where id = %s", (page,))
        gcd_issue_id = cur.fetchone()[0]
        assert gcd_issue_id == D94_GCD

    before = client.get(f"/issues/{page}/detail").json()["characters"]
    assert [c["name"] for c in before[:2]] == D94_STORY_NAMES, "the fixture issue changed"

    ids: dict[str, int] = {}
    try:
        ids = d226c_seed(db, gcd_issue_id)

        response = client.get(f"/issues/{page}/detail")
        assert response.status_code == 200, response.text
        after = response.json()["characters"]

        # One printed name, two rows, one disambiguation: the row with more catalog
        # appearances prints, and the other adds no pill.
        twins = [c for c in after if c["name"] == D226C_TWIN]
        assert len(twins) == 1, f"'{D226C_TWIN}' prints {len(twins)} times: {twins}"
        assert twins[0]["canonical_character_id"] == ids["twin_high"], (
            f"the pill carries {twins[0]['canonical_character_id']}, not the row with"
            " 18 catalog appearances"
        )
        assert twins[0]["disambiguation"] is None

        # The same printed name with a disambiguation of its own is two people: whoever
        # the member names in its bracket keeps its own pill.
        atoms = [c for c in after if c["name"] == "D226c Atom"]
        assert len(atoms) == 2, [c["name"] for c in after]
        assert {c["disambiguation"] for c in atoms} == {"D226c Ray", "D226c Ryan"}

        # The issue's own two names are untouched.
        assert [c["name"] for c in after[:2]] == D94_STORY_NAMES
    finally:
        d226c_cleanup(db, gcd_issue_id, ids)
        restored = client.get(f"/issues/{page}/detail").json()["characters"]
        assert [c["name"] for c in restored] == [c["name"] for c in before]


def test_d225c_an_unlinked_entry_folds_into_the_character_that_files_its_name(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D225c: an entry with no row borrows the identity whose own names carry it."""
    page = issue_id(db, D94_CV)
    with db.cursor() as cur:
        cur.execute("select gcd_issue_id from canonical_issue where id = %s", (page,))
        gcd_issue_id = cur.fetchone()[0]

    before = client.get(f"/issues/{page}/detail").json()["characters"]
    assert [c["name"] for c in before[:2]] == D94_STORY_NAMES, "the fixture issue changed"

    ids: dict[str, int] = {}
    try:
        ids = d226c_seed(db, gcd_issue_id)

        response = client.get(f"/issues/{page}/detail")
        assert response.status_code == 200, response.text
        after = response.json()["characters"]

        # "D226c Doctor Occult" is one of the linked page's own names, so the member
        # that resolved to nothing folds into it — and the linked pill still prints once.
        assert not any(c["name"] == D226C_OCCULT for c in after), [
            c["name"] for c in after
        ]
        occult = [c for c in after if c["canonical_character_id"] == ids["occult"]]
        assert len(occult) == 1, occult
        assert occult[0]["name"] == "D226c Dr. Occult"

        # A near-spelling is not a name in that set: `Doc Occult` is not `Doctor
        # Occult`, so it keeps its own pill — unlinked, exactly as it printed before.
        near = [c for c in after if c["name"] == "D226c Doc Occult"]
        assert len(near) == 1, f"'D226c Doc Occult' is missing: {after}"
        assert near[0]["canonical_character_id"] is None

        # The issue's own two names are untouched.
        assert [c["name"] for c in after[:2]] == D94_STORY_NAMES
    finally:
        d226c_cleanup(db, gcd_issue_id, ids)
        restored = client.get(f"/issues/{page}/detail").json()["characters"]
        assert [c["name"] for c in restored] == [c["name"] for c in before]


# --------------------------------------------------------------------------- #
# D217: pair ONE issue to a GCD issue by hand — the Superman #1 case
# --------------------------------------------------------------------------- #
#
# The owner's report: canonical_issue 3854765 (Superman #1, cv issue 110227, cv
# volume 773) is CV-only, and the page's "Match to GCD" answers "Already paired" —
# true of the VOLUME (cv 773 -> gcd series 116) and false of the ISSUE
# (`issue_crosswalk` has no row, `canonical_issue.gcd_issue_id` is NULL). The volume
# is paired and the issue is not, so no rule will ever close the gap: only a person
# can, and only with an id — one he pasted off comics.org.
#
# This fixture is that shape, buildable from nothing: a volume with a live
# `volume_crosswalk` row, cv issues whose numbers the GCD series does not have, and a
# second GCD issue for the re-pair. Nothing here pairs by itself, which is why the
# issue is still CV-only after the volume's own Match has run.

D217_VOLUME = 994841
D217_NAME = "Synthetic D217 Quarterly"
D217_PUBLISHER = "D217 Test House"
D217_PUBLISHER_ID = 994_841_900
D217_YEAR = 2026
D217_SERIES = 994_841_100
D217_SERIES_NAME = "Synthetic D217 Quarterly (GCD)"
D217_CV_ISSUES = ((994_841_001, "3", "2026-03-00"), (994_841_002, "4", "2026-04-00"))
D217_GCD_ISSUES = ((994_841_101, "9"), (994_841_102, "12"))
#: The one the route has never heard of: no such row in `gcd.gcd_issue`.
D217_UNKNOWN_GCD = 994_841_199


def d217_cleanup(db: psycopg.Connection) -> None:
    """Remove exactly the fixture's rows, crosswalk rows and canonical ones included."""
    db.rollback()
    volume_issues = [issue[0] for issue in D217_CV_ISSUES]
    with db.cursor() as cur:
        cur.execute(
            "delete from user_issue_read where canonical_issue_id in "
            "(select id from canonical_issue where cv_issue_id = any(%s))",
            (volume_issues,),
        )
        cur.execute(
            "delete from canonical_issue where cv_issue_id = any(%s)", (volume_issues,)
        )
        cur.execute(
            "delete from issue_crosswalk where cv_issue_id = any(%s)", (volume_issues,)
        )
        cur.execute(
            "delete from volume_crosswalk where cv_volume_id = %s", (D217_VOLUME,)
        )
        cur.execute(
            "delete from canonical_series where cv_volume_id = %s", (D217_VOLUME,)
        )
        cur.execute("delete from cv.issue where cv_volume_id = %s", (D217_VOLUME,))
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = %s", (D217_VOLUME,)
        )
        cur.execute(
            "delete from gcd.gcd_issue where id = any(%s)",
            ([issue[0] for issue in D217_GCD_ISSUES],),
        )
        cur.execute("delete from gcd.gcd_series where id = %s", (D217_SERIES,))
        cur.execute("delete from gcd.gcd_publisher where id = %s", (D217_PUBLISHER_ID,))
    db.commit()


def d217_seed(db: psycopg.Connection) -> list[int]:
    """The paired volume with two CV-only issues, and the GCD series that is not them."""
    d217_cleanup(db)
    with db.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_publisher (id, name) values (%s, %s)",
            (D217_PUBLISHER_ID, D217_PUBLISHER),
        )
        cur.execute(
            "insert into gcd.gcd_series (id, name, publisher_id, year_began)"
            " values (%s, %s, %s, %s)",
            (D217_SERIES, D217_SERIES_NAME, D217_PUBLISHER_ID, D217_YEAR),
        )
        for gcd_issue_id, number in D217_GCD_ISSUES:
            cur.execute(
                "insert into gcd.gcd_issue (id, series_id, number, key_date, page_count)"
                " values (%s, %s, %s, NULL, 32)",
                (gcd_issue_id, D217_SERIES, number),
            )
        cur.execute(
            "insert into cv.catalog_volume"
            " (cv_volume_id, name, publisher_name, start_year, count_of_issues)"
            " values (%s, %s, %s, %s, %s)",
            (D217_VOLUME, D217_NAME, D217_PUBLISHER, D217_YEAR, len(D217_CV_ISSUES)),
        )
        for cv_issue_id, number, cover_date in D217_CV_ISSUES:
            cur.execute(
                "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number,"
                " cover_date) values (%s, %s, %s, %s)",
                (cv_issue_id, D217_VOLUME, number, cover_date),
            )
        # The owner's shape, and the reason the toast lied: the VOLUME is paired.
        cur.execute(
            "insert into volume_crosswalk (cv_volume_id, gcd_series_id, method,"
            " confidence, notes) values (%s, %s, 'manual', 1.0, 'D217 fixture')",
            (D217_VOLUME, D217_SERIES),
        )
    db.commit()
    # The canonical rows a fetch writes (D83): cv-only, no GCD identity — exactly the
    # state the page labels and the route fixes. The series comes from the crosswalk
    # above, so both rows know the volume they belong to.
    ensure_cv_issue_rows(db, D217_VOLUME)
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where cv_issue_id = any(%s)"
            " order by cv_issue_id",
            ([issue[0] for issue in D217_CV_ISSUES],),
        )
        return [int(row[0]) for row in cur.fetchall()]


def d217_crosswalk_rows(db: psycopg.Connection, cv_issue_id: int) -> list[tuple]:
    """Every crosswalk row this cv issue has, live or orphaned — there is one at most."""
    with db.cursor() as cur:
        cur.execute(
            "select gcd_issue_id, method, confidence, orphaned_at from issue_crosswalk"
            " where cv_issue_id = %s",
            (cv_issue_id,),
        )
        return [tuple(row) for row in cur.fetchall()]


def d217_gcd_identity(db: psycopg.Connection, canonical_issue_id: int) -> int | None:
    """What the page reads: `canonical_issue.gcd_issue_id`."""
    with db.cursor() as cur:
        cur.execute(
            "select gcd_issue_id from canonical_issue where id = %s",
            (canonical_issue_id,),
        )
        row = cur.fetchone()
    assert row is not None, f"canonical issue {canonical_issue_id} does not exist"
    return None if row[0] is None else int(row[0])


def test_d217_the_route_pairs_one_issue_replaces_it_and_refuses_the_rest(
    server: str, client: httpx.Client, db: psycopg.Connection
) -> None:
    """D217's backend done-check: one id in, one issue's identity out."""
    issues = d217_seed(db)
    first, second = issues
    first_cv = D217_CV_ISSUES[0][0]
    live_gcd, other_gcd = (issue[0] for issue in D217_GCD_ISSUES)
    mark = request_log_mark(db)
    try:
        before = client.get(f"/issues/{first}/detail", timeout=60.0).json()
        # The bug's own state: the volume is paired, the issue is not.
        assert before["gcd_linked"] is False, before
        assert before["cv_issue_id"] == first_cv
        assert d217_crosswalk_rows(db, first_cv) == []

        paired = client.post(
            f"/issues/{first}/pair-gcd", json={"gcd_issue_id": live_gcd}, timeout=120.0
        )
        assert paired.status_code == 200, paired.text
        answer = paired.json()
        assert answer["paired"] is True, answer
        assert answer["gcd_issue_id"] == live_gcd, answer
        assert answer["changed"] is True, answer
        assert answer["replaced"] is False, answer

        # The row, and the projection `sync_canonical` runs off it — the same mechanism
        # a volume pairing uses, which is what makes the page's own flag true.
        rows = d217_crosswalk_rows(db, first_cv)
        assert [(row[0], row[1], row[3]) for row in rows] == [(live_gcd, "manual", None)]
        assert d217_gcd_identity(db, first) == live_gcd, "canonical_issue was not projected"
        after = client.get(f"/issues/{first}/detail", timeout=60.0).json()
        assert after["gcd_linked"] is True, after

        # The second call is the idempotence: same pair, nothing written.
        again = client.post(
            f"/issues/{first}/pair-gcd", json={"gcd_issue_id": live_gcd}, timeout=120.0
        )
        assert again.status_code == 200, again.text
        assert again.json()["changed"] is False, again.json()
        assert again.json()["paired"] is True
        assert len(d217_crosswalk_rows(db, first_cv)) == 1, "a second row was written"

        # A different id replaces the pair: the owner re-pairs his own wrong matches,
        # and the crosswalk's key is the cv issue, so there is still exactly one row.
        repointed = client.post(
            f"/issues/{first}/pair-gcd", json={"gcd_issue_id": other_gcd}, timeout=120.0
        )
        assert repointed.status_code == 200, repointed.text
        assert repointed.json()["gcd_issue_id"] == other_gcd, repointed.json()
        assert repointed.json()["replaced"] is True, repointed.json()
        assert repointed.json()["changed"] is True
        rows = d217_crosswalk_rows(db, first_cv)
        assert len(rows) == 1, f"the re-pair left {len(rows)} rows"
        assert rows[0][0] == other_gcd, rows
        assert d217_gcd_identity(db, first) == other_gcd

        # An id the dump does not hold is a 404 and writes nothing.
        unknown = client.post(
            f"/issues/{first}/pair-gcd",
            json={"gcd_issue_id": D217_UNKNOWN_GCD},
            timeout=60.0,
        )
        assert unknown.status_code == 404, unknown.text
        assert d217_crosswalk_rows(db, first_cv)[0][0] == other_gcd

        # So is a canonical issue that does not exist.
        missing = client.post(
            f"/issues/{UNKNOWN_ID}/pair-gcd",
            json={"gcd_issue_id": live_gcd},
            timeout=60.0,
        )
        assert missing.status_code == 404, missing.text

        # M27: a mutating route, behind the cookie like every other write.
        bare = httpx.post(
            f"{server}/issues/{first}/pair-gcd",
            json={"gcd_issue_id": live_gcd},
            timeout=30.0,
        )
        assert bare.status_code == 401, bare.text

        # The second issue was never touched by any of the above.
        assert d217_gcd_identity(db, second) is None
    finally:
        d217_cleanup(db)
    # Local dump and crosswalk reads only: the gate's pin cannot move.
    assert log_since(db, mark) == [], "pairing an issue asked ComicVine something"


def test_d222_the_issue_page_pairs_from_the_menu_dialog(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D217's browser half in D222's shape: a menu item, a dialog, the badge it clears.

    The owner's words: the field "should be buried in the menu button in issue page as
    GCD Match Manual and open as a modal". So the spec pins the item's presence only
    where the issue really is CV-only, the dialog closed until it is chosen, a wrong id
    refused inside the dialog, and the paste that lands. `first` is paired through the
    route before the browser runs, so the other half of the same flag — a paired issue
    offers neither item — has a page to stand on.
    """
    issues = d217_seed(db)
    first, second = issues
    first_cv = D217_CV_ISSUES[0][0]
    second_cv = D217_CV_ISSUES[1][0]
    # The second GCD issue is the one the page will be given, in the URL form the owner
    # copies off comics.org.
    pasted = D217_GCD_ISSUES[1][0]
    mark = request_log_mark(db)
    try:
        already = client.post(
            f"/issues/{first}/pair-gcd",
            json={"gcd_issue_id": D217_GCD_ISSUES[0][0]},
            timeout=120.0,
        )
        assert already.status_code == 200, already.text
        assert already.json()["paired"] is True, already.json()
        env = {
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_PAIR_ISSUE": str(second),
            "LONGBOX_TEST_PAIR_GCD_ISSUE": str(pasted),
            "LONGBOX_TEST_PAIR_GCD_UNKNOWN": str(D217_UNKNOWN_GCD),
            "LONGBOX_TEST_PAIRED_ISSUE": str(first),
        }
        result = vitest(["src/issue_pair_gcd.test.tsx", "src/pairing_text.test.ts"], env)
        assert result.returncode == 0, result.stdout + result.stderr

        # The press was the route: one manual row, projected onto the canonical issue.
        rows = d217_crosswalk_rows(db, second_cv)
        assert [(row[0], row[1], row[3]) for row in rows] == [(pasted, "manual", None)]
        assert d217_gcd_identity(db, second) == pasted
        assert client.get(f"/issues/{second}/detail").json()["gcd_linked"] is True
        # ... and the unknown id the dialog refused wrote nothing at all.
        refused = d217_crosswalk_rows(db, first_cv)
        assert [(row[0], row[1], row[3]) for row in refused] == [
            (D217_GCD_ISSUES[0][0], "manual", None)
        ], "the refused id wrote a row"
    finally:
        d217_cleanup(db)
    assert log_since(db, mark) == [], "the issue page's pair dialog asked ComicVine"
