"""D5 done-check: the Characters pages run on `v_character_issue`."""

from __future__ import annotations

import datetime
import json
import os
from collections.abc import Iterator

import httpx
import psycopg
import pytest

from support import jsdom, token as _token

SECRET = "d5-characters-secret"

# Addressed by the id that survives a rebuild: tests/test_characters.py rebuilds
# `canonical_character`, so our own ids are not stable across a suite run.
# 7414 is Batman's GCD row (which C1 folds into Bruce Wayne); 6849 is Jason Todd's
# ComicVine row.
BATMAN_GCD = 7414
JASON_CV = 6849
#: D109: the Kathy Kane persona's own GCD row, and ComicVine's Batwoman — the modern
#: reading the owner chose for this persona's "Open on ComicVine" link (the row held
#: Kathy Kane's own entry, 81174, before the correction). D158 moved the Batwoman id to
#: gcd 5873; D169 then made that row a persona of its own (`stand_alone`), so this
#: persona keeps 81174 and no longer absorbs Batwoman's row at all.
KATHY_KANE_GCD = 5875
BATWOMAN_CV = 9052
KATHY_OWN_CV = 81174

UNKNOWN = 999_999_999


SERVER_SECRET = SECRET


@pytest.fixture(scope="module")
def client(server: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=server, timeout=180.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        # The gate is live, so this proves the cookie works before anything else.
        assert http.get("/characters/most-read").status_code == 200
        yield http


@pytest.fixture(scope="module")
def db() -> Iterator[psycopg.Connection]:
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    with psycopg.connect(url) as conn:
        try:
            yield conn
        finally:
            # A failed statement must not leave the module's connection aborted for
            # the tests that come after it.
            conn.rollback()


@pytest.fixture(scope="module", autouse=True)
def reads_only(db: psycopg.Connection) -> Iterator[None]:
    """These pages read; the ComicVine budget must not move."""
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        before = cur.fetchone()[0]
    yield
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        assert cur.fetchone()[0] == before, "browsing characters spent budget"


def _entry(db: psycopg.Connection, *, gcd: int | None = None, cv: int | None = None) -> int:
    """The merged entry a source row now points at: the survivor C1 chose."""
    with db.cursor() as cur:
        if gcd is not None:
            cur.execute(
                "select coalesce(m.canonical_id, cc.id) "
                "from canonical_character cc "
                "left join character_member m "
                "  on m.gcd_character_id = cc.gcd_character_id "
                "where cc.gcd_character_id = %s",
                (gcd,),
            )
        else:
            cur.execute(
                "select coalesce(m.canonical_id, cc.id) "
                "from canonical_character cc "
                "left join character_member m "
                "  on m.gcd_character_id = cc.gcd_character_id "
                "where cc.cv_character_id = %s",
                (cv,),
            )
        row = cur.fetchone()
    assert row is not None, f"character gcd={gcd} cv={cv} is not in the index"
    return row[0]


#: D40: the portrait the mounted character should draw. The column is what a
#: ComicVine run fills; here it is written for one character and taken back.
PORTRAIT = "https://example.invalid/portrait/d40-batman.jpg"


def give_portrait(
    db: psycopg.Connection, cv_character_id: int, url: str | None
) -> None:
    """Set or clear one ComicVine row's portrait. Committed: the server reads per request."""
    with db.cursor() as cur:
        cur.execute(
            "update cv.character set image_url = %s where cv_character_id = %s",
            (url, cv_character_id),
        )
    db.commit()


def read_portrait(db: psycopg.Connection, cv_character_id: int) -> str | None:
    """What the column holds now, so the test can put exactly that back."""
    with db.cursor() as cur:
        cur.execute(
            "select image_url from cv.character where cv_character_id = %s",
            (cv_character_id,),
        )
        row = cur.fetchone()
    return None if row is None else row[0]


def portrait_character(db: psycopg.Connection, exclude: int) -> tuple[int, int]:
    """A character whose own row has a ComicVine id, so a portrait can be written."""
    with db.cursor() as cur:
        cur.execute(
            "select cc.id, cc.cv_character_id"
            " from canonical_character cc"
            " where cc.cv_character_id is not null"
            "   and cc.id <> %s"
            "   and not exists ("
            "       select 1 from character_member m"
            "       where m.gcd_character_id = cc.gcd_character_id"
            "         and m.canonical_id <> cc.id)"
            " order by cc.id limit 1",
            (exclude,),
        )
        row = cur.fetchone()
    assert row is not None, "no character has a ComicVine row to draw a portrait from"
    return row[0], row[1]


def _direct_counts(
    db: psycopg.Connection, character: int, scope: str
) -> tuple[int, int]:
    """(issues, volumes) counted here, without the module's help."""
    clause = "and on_shelf" if scope == "shelf" else ""
    with db.cursor() as cur:
        cur.execute(
            f"""
            select count(*), count(distinct gi.series_id)
            from v_character_issue vi
            join gcd.gcd_issue gi on gi.id = vi.issue_id
            where vi.canonical_id = %s {clause}
            """,
            (character,),
        )
        return cur.fetchone()


def test_the_typeahead_ranks_the_character_you_own(client: httpx.Client, db: psycopg.Connection) -> None:
    """Searching "Batman" opens on the person, and the personas stay behind it."""
    entry = _entry(db, gcd=BATMAN_GCD)
    body = client.get(
        "/characters", params={"q": "Batman", "page_size": 8, "scope": "shelf"}
    ).json()

    assert body["items"], "no shelf character matched Batman"
    assert body["total"] == body["shelf_total"]
    assert body["catalog_total"] > 0, "no catalogue-only Batman to overflow"
    first = body["items"][0]
    assert first["canonical_character_id"] == entry, "the typeahead did not open on Batman"
    assert first["matched_alias"] == "Batman"
    assert first["on_shelf"] is True
    # One entry per person: no row in the shelf scope is a bare "Batman" persona,
    # and no id appears twice.
    assert all(item["name"] != "Batman" for item in body["items"])
    assert len({item["canonical_character_id"] for item in body["items"]}) == len(
        body["items"]
    )
    # Read most first inside a match tier: the Batman you have read leads.
    reads = [item["read_issues"] for item in body["items"]]
    assert first["read_issues"] == max(reads)

    # The catalogue scope is the complement, and never overlaps.
    catalog = client.get(
        "/characters", params={"q": "Batman", "page_size": 8, "scope": "catalog"}
    ).json()
    assert catalog["total"] == catalog["catalog_total"] == body["catalog_total"]
    assert all(item["on_shelf"] is False for item in catalog["items"])


def test_the_landing_grid_is_the_most_read(client: httpx.Client, db: psycopg.Connection) -> None:
    entry = _entry(db, gcd=BATMAN_GCD)
    body = client.get("/characters/most-read", params={"limit": 24}).json()

    # D158: the top card is whoever the shelf reads most, and that is no longer a name
    # this file may write down — the four bundled characters' ComicVine credits moved
    # (Jim Gordon gained 86), and the grid is ordered by those reads. So the pin is the
    # order and the arithmetic: the first card carries the largest read count in the
    # view, and Batman is on the first page of it.
    with db.cursor() as cur:
        # The same table the endpoint cards from (`character_stats`), so the pin is the
        # ordering rule itself and not one character's name.
        cur.execute(
            "select max(st.read_issues) from character_stats st"
            " join canonical_character cc on cc.id = st.canonical_id"
            " where st.catalog_issues > 0"
        )
        most = cur.fetchone()[0]
    assert body["items"][0]["read_issues"] == most, (
        f"the first card reads {body['items'][0]['read_issues']}, and the most-read"
        f" character in the view reads {most}"
    )
    assert body["items"][0]["read_issues"] > 0
    reads = [item["read_issues"] for item in body["items"]]
    assert reads == sorted(reads, reverse=True), "the grid is not ordered by read"
    assert entry in [item["canonical_character_id"] for item in body["items"]], (
        "Batman is not on the grid's first page"
    )
    assert body["total"] >= len(body["items"])
    # "2,938 read · 4,864 on shelf" is two real counts, and the grid's total is the
    # first of them: every character with a read is a card eventually.
    assert body["total"] == body["characters_read"]
    assert 0 < body["characters_read"] <= body["characters_on_shelf"]

    # The card's own numbers are the view's, and never a second list.
    with db.cursor() as cur:
        cur.execute(
            "select count(*) filter (where read), count(*) filter (where on_shelf) "
            "from v_character_issue where canonical_id = %s",
            (entry,),
        )
        read_issues, shelf_issues = cur.fetchone()
    assert body["items"][0]["read_issues"] == read_issues
    assert body["items"][0]["owned_issues"] == shelf_issues

    # Paging past the end is still a well-formed answer.
    tail = client.get("/characters/most-read", params={"limit": 24, "offset": 100_000}).json()
    assert tail["items"] == []


def test_the_grouped_list_matches_the_view(client: httpx.Client, db: psycopg.Connection) -> None:
    """One row per volume, and every number on it counted again here."""
    entry = _entry(db, gcd=BATMAN_GCD)
    shelf = client.get(f"/characters/{entry}/volumes", params={"scope": "shelf"}).json()
    everything = client.get(f"/characters/{entry}/volumes", params={"scope": "all"}).json()

    shelf_issues, shelf_volumes = _direct_counts(db, entry, "shelf")
    all_issues, all_volumes = _direct_counts(db, entry, "all")

    assert shelf["total_issues"] == shelf["shelf"]["issues"] == shelf_issues
    assert shelf["total_volumes"] == shelf["shelf"]["volumes"] == shelf_volumes
    assert everything["total_issues"] == everything["appearances"]["issues"] == all_issues
    assert everything["total_volumes"] == everything["appearances"]["volumes"] == all_volumes
    # Both scopes ride on one read, so the tabs cannot disagree with the rows.
    assert shelf["appearances"] == everything["appearances"]
    assert everything["shelf"] == shelf["shelf"]

    assert len(shelf["groups"]) == shelf_volumes
    assert len(everything["groups"]) == all_volumes
    assert sum(group["issue_count"] for group in shelf["groups"]) == shelf_issues
    assert sum(group["issue_count"] for group in everything["groups"]) == all_issues
    assert sum(group["read_count"] for group in everything["groups"]) > 0

    # Every group's own list is complete and consistent, and rows are name-ordered.
    for group in everything["groups"]:
        assert len(group["issues"]) == group["issue_count"], group["name"]
        assert sum(1 for issue in group["issues"] if issue["read"]) == group["read_count"]
        assert all(issue["number"] for issue in group["issues"])
        assert group["name"]
    # The row order is `lower(name)` in the database's collation, which is not
    # Python's — so the database is asked what the order is, and the API must agree.
    with db.cursor() as cur:
        cur.execute(
            """
            select coalesce(nullif(o.name, ''), nullif(gs.name, ''), 'Unknown series')
                       as name,
                   gi.series_id
            from v_character_issue vi
            join gcd.gcd_issue gi on gi.id = vi.issue_id
            join gcd.gcd_series gs on gs.id = gi.series_id
            left join (
                select distinct on (gcd_series_id) gcd_series_id, id, name
                from canonical_series
                where gcd_series_id is not null
                order by gcd_series_id, id
            ) o on o.gcd_series_id = gi.series_id
            where vi.canonical_id = %s
            group by 1, 2
            order by lower(coalesce(nullif(o.name, ''), nullif(gs.name, ''),
                                   'Unknown series')),
                     gi.series_id
            """,
            (entry,),
        )
        expected_order = cur.fetchall()
    assert [
        (group["name"], group["series_id"]) for group in everything["groups"]
    ] == expected_order, "the rows are not in the order the query asks for"

    # The shelf scope holds nothing the shelf does not own, and vice versa.
    assert all(group["on_shelf"] for group in shelf["groups"])
    assert all(issue["on_shelf"] for group in shelf["groups"] for issue in group["issues"])
    assert any(not issue["on_shelf"] for group in everything["groups"] for issue in group["issues"])


def test_the_pair_is_the_intersection(client: httpx.Client, db: psycopg.Connection) -> None:
    a = _entry(db, gcd=BATMAN_GCD)
    b = _entry(db, cv=JASON_CV)
    body = client.get(
        "/characters/co-occur/volumes", params={"a": a, "b": b, "scope": "shelf"}
    ).json()

    assert body["a"]["id"] == a
    assert body["b"]["id"] == b
    with db.cursor() as cur:
        cur.execute(
            """
            select count(*), count(distinct gi.series_id)
            from v_character_issue va
            join v_character_issue vb
              on vb.issue_id = va.issue_id and vb.canonical_id = %s
            join gcd.gcd_issue gi on gi.id = va.issue_id
            where va.canonical_id = %s and va.on_shelf
            """,
            (b, a),
        )
        shared, volumes = cur.fetchone()
    assert body["total_issues"] == shared
    assert body["total_volumes"] == volumes
    # The page asks for the pair, not for both characters' whole lists.
    lone = client.get(f"/characters/{a}/volumes", params={"scope": "shelf"}).json()
    assert shared < lone["total_issues"]

    # Two of the same, an unknown id, and a bad scope are all refused.
    assert (
        client.get("/characters/co-occur/volumes", params={"a": a, "b": a}).status_code
        == 422
    )
    assert (
        client.get("/characters/co-occur/volumes", params={"a": a, "b": UNKNOWN}).status_code
        == 422
    )
    assert client.get(f"/characters/{UNKNOWN}/volumes").status_code == 404
    assert (
        client.get(f"/characters/{a}/volumes", params={"scope": "shelfish"}).status_code
        == 422
    )


def test_the_pages_in_the_ui(client: httpx.Client, db: psycopg.Connection) -> None:
    """The real pages in jsdom: picker on top, portraits below, grouped chips after."""
    entry = _entry(db, gcd=BATMAN_GCD)
    other = _entry(db, cv=JASON_CV)
    landing = client.get("/characters/most-read", params={"limit": 24}).json()
    shelf = client.get(f"/characters/{entry}/volumes", params={"scope": "shelf"}).json()
    pair = client.get(
        "/characters/co-occur/volumes",
        params={"a": entry, "b": other, "scope": "shelf"},
    ).json()
    pair_all = client.get(
        "/characters/co-occur/volumes",
        params={"a": entry, "b": other, "scope": "all"},
    ).json()
    # D40: a character with a ComicVine row gets a portrait for this run, and it is
    # written and taken back by name (D42's rule) — the column is what
    # `longbox.comicvine.character_images` fills in the field.
    portrait_id, portrait_cv = portrait_character(db, exclude=entry)
    # The row the test writes is named, and what it held is kept: the live pull has
    # already filled every linked character, so the empty column is made here.
    original_portrait = read_portrait(db, portrait_cv)
    give_portrait(db, portrait_cv, None)
    assert client.get(f"/characters/{portrait_id}").json()["cover_url"] is None, (
        "clearing the portrait did not clear the page"
    )
    give_portrait(db, portrait_cv, PORTRAIT)
    assert client.get(f"/characters/{portrait_id}").json()["cover_url"] == PORTRAIT
    detail = client.get(f"/characters/{entry}").json()
    search = client.get(
        "/characters", params={"q": "Batman", "page_size": 8, "scope": "shelf"}
    ).json()
    # D109: the Kathy Kane persona resolves to one entry (the merge folds GCD 5873,
    # 39422 and 39433 into it), and the owner pointed its ComicVine link at Batwoman.
    # The page is mounted below to prove the anchor, not the payload — this is the id
    # the mount is for.
    kathy = _entry(db, gcd=KATHY_KANE_GCD)
    kathy_detail = client.get(f"/characters/{kathy}").json()
    # D158 moved the Batwoman id to gcd 5873, so the persona a reader reaches through
    # Kathy Kane opens her own ComicVine character (81174) — the derivation re-picks it,
    # and it is the identity that page prints. D169 split 5873 out as Batwoman's own
    # page, so this persona holds its own row and id and nothing of Batwoman's: what
    # this pins is that neither a move nor a split left it holding two identities.
    assert kathy_detail["cv_character_id"] == KATHY_OWN_CV, (
        f"the Kathy Kane persona's cv id is {kathy_detail['cv_character_id']}, not her"
        f" own {KATHY_OWN_CV}"
    )
    assert kathy_detail["cv_character_id"] != BATWOMAN_CV, (
        "two rows claim cv 9052: the persona still holds the id D158 moved to gcd 5873"
    )
    assert kathy_detail["gcd_character_id"] == KATHY_KANE_GCD, (
        "the correction touched the GCD side, which the owner said to leave alone"
    )

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_CHARACTER": str(entry),
            "LONGBOX_TEST_CHARACTER_NAME": detail["name"],
            "LONGBOX_TEST_READ": str(detail["read_issues"]),
            "LONGBOX_TEST_OWNED": str(detail["owned_issues"]),
            "LONGBOX_TEST_COVERAGE_INDEXED": str(
                detail["shelf_coverage"]["indexed_shelf_issues"]
            ),
            "LONGBOX_TEST_COVERAGE_TOTAL": str(detail["shelf_coverage"]["total_shelf_issues"]),
            "LONGBOX_TEST_ALIASES": str(len(detail["aliases"])),
            "LONGBOX_TEST_SHELF_ISSUES": str(shelf["shelf"]["issues"]),
            "LONGBOX_TEST_SHELF_VOLUMES": str(shelf["shelf"]["volumes"]),
            "LONGBOX_TEST_ALL_ISSUES": str(shelf["appearances"]["issues"]),
            "LONGBOX_TEST_ALL_VOLUMES": str(shelf["appearances"]["volumes"]),
            "LONGBOX_TEST_PAIR": str(other),
            "LONGBOX_TEST_PAIR_NAME": pair["b"]["name"],
            "LONGBOX_TEST_PAIR_ISSUES": str(pair["total_issues"]),
            "LONGBOX_TEST_PAIR_VOLUMES": str(pair["total_volumes"]),
            "LONGBOX_TEST_PAIR_ALL_ISSUES": str(pair_all["appearances"]["issues"]),
            "LONGBOX_TEST_PAIR_ALL_VOLUMES": str(pair_all["appearances"]["volumes"]),
            "LONGBOX_TEST_MOST_READ": str(landing["total"]),
            "LONGBOX_TEST_READ_CHARACTERS": str(landing["characters_read"]),
            "LONGBOX_TEST_SHELF_CHARACTERS": str(landing["characters_on_shelf"]),
            "LONGBOX_TEST_TOP_NAME": landing["items"][0]["name"],
            # D46: the grid's first card may now carry a family portrait, so the
            # page's assertion follows the payload instead of assuming a monogram.
            "LONGBOX_TEST_TOP_PORTRAIT": landing["items"][0]["cover_url"] or "",
            # D46: same for the mounted person — a merged person borrows the best
            # portrait in their family, so this is a URL or empty, never assumed.
            "LONGBOX_TEST_CHARACTER_PORTRAIT": detail["cover_url"] or "",
            "LONGBOX_TEST_CATALOG_ONLY": str(search["catalog_total"]),
            "LONGBOX_TEST_SEARCH": "Batman",
            # D40: the portrait a header draws, and the character holding it.
            "LONGBOX_TEST_PORTRAIT": PORTRAIT,
            "LONGBOX_TEST_PORTRAIT_CHARACTER": str(portrait_id),
            # D109/D158/D169: the Kathy Kane persona, mounted for its ComicVine link.
            # D169 made gcd 5873 Batwoman's own page, so this one keeps gcd 5875 and its
            # own id 81174 — see reports/D169.md.
            "LONGBOX_TEST_KATHY": str(kathy),
            "LONGBOX_TEST_KATHY_CV": str(KATHY_OWN_CV),
        }
    )
    result = jsdom("src/character_pages.test.tsx", env=env, timeout=900)
    # The portrait was this test's to write, so it is this test's to take back —
    # and only that one row, and only to the value it had.
    give_portrait(db, portrait_cv, original_portrait)
    assert (
        client.get(f"/characters/{portrait_id}").json()["cover_url"]
        == original_portrait
    )
    calls: list[str] = []
    for line in result.stdout.splitlines():
        if "REQUESTS" in line:
            print(line.strip())
            calls = json.loads(line.split("REQUESTS", 1)[1].strip())
    assert result.returncode == 0, result.stdout + result.stderr

    assert any("/characters/most-read" in url for url in calls)
    assert any("/characters?" in url and "scope=shelf" in url for url in calls)
    assert any(url.endswith(f"/characters/{entry}/volumes?scope=shelf") for url in calls)
    assert any("/characters/co-occur/volumes?" in url for url in calls)
    assert any(url.endswith(f"/characters/{entry}") for url in calls)


def _resolved_series(db: psycopg.Connection) -> dict[int, int]:
    """C5/C5a: the canonical series a GCD series resolves to, as {gcd_series_id: id}.

    The rule, exactly as the API states it: the direct row when there is one;
    otherwise only ASSIGNED canonical issues vote (canonical_series_id not
    null) — a NULL assignment abstains and a GCD issue with no canonical_issue
    row abstains too. One assigned series resolves the GCD series to it; two or
    more conflict and it stays unresolved, as does no assigned vote at all.
    C5a: the fallback row exists only when the resolved series' cv_volume_id is
    live in cv.catalog_volume or cv.volume, so a dead target is absent from the
    map too. A series absent from the map stays unresolved, so no group gains
    an invented or dead link. This mirrors the API's `resolved` CTE so the
    oracles below and the page cannot disagree about a split group; the C5a
    synthetic cases below assert explicit expected links and NULLs instead of
    leaning on this mirror.
    """
    with db.cursor() as cur:
        cur.execute(
            """
            with owned as (
                select distinct on (gcd_series_id) gcd_series_id, id
                from canonical_series
                where gcd_series_id is not null
                order by gcd_series_id, id
            ),
            split as (
                select gi.series_id, min(can.canonical_series_id) as canonical_series_id
                from gcd.gcd_issue gi
                join canonical_issue can on can.gcd_issue_id = gi.id
                left join owned o on o.gcd_series_id = gi.series_id
                where o.gcd_series_id is null
                  and can.canonical_series_id is not null
                group by gi.series_id
                having count(distinct can.canonical_series_id) = 1
            )
            select gcd_series_id, id from owned
            union all
            select s.series_id, cs.id
            from split s
            join canonical_series cs on cs.id = s.canonical_series_id
            where exists (
                select 1 from cv.catalog_volume cat
                 where cat.cv_volume_id = cs.cv_volume_id
            ) or exists (
                select 1 from cv.volume vol
                 where vol.cv_volume_id = cs.cv_volume_id
            )
            """
        )
        return {row[0]: row[1] for row in cur.fetchall()}


def _cover_chain(db: psycopg.Connection, character: int, scope: str) -> dict[str, int]:
    """The oracle: how many of this character's groups each source illustrates.

    C5/C5a: the chain reads the *resolved* canonical series — the direct row, or
    the one a split GCD series' assigned canonical issues agree on, and only
    while that series' cv_volume_id is live in cv.catalog_volume or cv.volume —
    so a split group's cover is counted exactly as the page computes it.
    """
    with db.cursor() as cur:
        cur.execute(
            """
            with subject as (
                select vi.issue_id, vi.on_shelf
                from v_character_issue vi
                where vi.canonical_id = %s
            ),
            owned as (
                select distinct on (gcd_series_id) gcd_series_id, id, cv_volume_id
                from canonical_series
                where gcd_series_id is not null
                order by gcd_series_id, id
            ),
            split as (
                select gi.series_id, min(can.canonical_series_id) as canonical_series_id
                from gcd.gcd_issue gi
                join canonical_issue can on can.gcd_issue_id = gi.id
                left join owned o on o.gcd_series_id = gi.series_id
                where o.gcd_series_id is null
                  and can.canonical_series_id is not null
                group by gi.series_id
                having count(distinct can.canonical_series_id) = 1
            ),
            resolved as (
                select o.gcd_series_id, o.id, o.cv_volume_id from owned o
                union all
                select s.series_id, cs.id, cs.cv_volume_id
                from split s
                join canonical_series cs on cs.id = s.canonical_series_id
                where exists (
                    select 1 from cv.catalog_volume cat
                     where cat.cv_volume_id = cs.cv_volume_id
                ) or exists (
                    select 1 from cv.volume vol
                     where vol.cv_volume_id = cs.cv_volume_id
                )
            )
            select gi.series_id,
                   count(*) filter (where cat.cover_url is not null),
                   coalesce(custom.cover_url, cat.cover_url, face.cover_url) as chain
            from subject s
            join gcd.gcd_issue gi on gi.id = s.issue_id
            left join resolved r on r.gcd_series_id = gi.series_id
            left join cv.catalog_volume cat on cat.cv_volume_id = r.cv_volume_id
            left join user_series_cover custom on custom.canonical_series_id = r.id
            left join lateral (
                select (array_agg(i.cover_url
                                  order by i.cover_date nulls last, i.cv_issue_id))[1]
                           as cover_url
                from cv.issue i
                where i.cv_volume_id = r.cv_volume_id
            ) face on true
            where %s = 'all' or s.on_shelf
            group by gi.series_id, r.id, r.cv_volume_id, cat.cover_url,
                     custom.cover_url, face.cover_url
            """,
            (character, scope),
        )
        rows = cur.fetchall()
    return {
        "groups": len(rows),
        "catalogue": sum(1 for row in rows if row[1]),
        "chain": sum(1 for row in rows if row[2] is not None),
        "covers": {row[0]: row[2] for row in rows},
    }


def _drop_the_catalogue_cover(
    db: psycopg.Connection, group: dict, canonical_id: int
) -> dict | None:
    """D97: take one volume's catalogue cover away, and say what is left."""
    if not group["cv_volume_id"]:
        return None
    with db.cursor() as cur:
        cur.execute(
            "select cover_url from cv.catalog_volume where cv_volume_id = %s",
            (group["cv_volume_id"],),
        )
        row = cur.fetchone()
        if row is None or row[0] is None:
            return None
        catalogue_cover = row[0]
        # The Library's own order for the fallback, copied here so the oracle is SQL
        # and not the page's answer.
        cur.execute(
            "select (array_agg(i.cover_url order by i.cover_date nulls last,"
            " i.cv_issue_id))[1] from cv.issue i where i.cv_volume_id = %s",
            (group["cv_volume_id"],),
        )
        issue_cover = cur.fetchone()[0]
        if issue_cover is None:
            return None
        cur.execute(
            "select 1 from user_series_cover where canonical_series_id = %s",
            (canonical_id,),
        )
        if cur.fetchone() is not None:
            return None
        cur.execute(
            "update cv.catalog_volume set cover_url = null where cv_volume_id = %s",
            (group["cv_volume_id"],),
        )
    db.commit()
    return {
        "series_id": group["series_id"],
        "cv_volume_id": group["cv_volume_id"],
        "canonical_series_id": canonical_id,
        "catalogue_cover": catalogue_cover,
        "issue_cover": issue_cover,
    }


def _give_the_cover_back(db: psycopg.Connection, fixture: dict) -> None:
    """Put the one catalogue column back, whatever the test found."""
    with db.cursor() as cur:
        cur.execute(
            "update cv.catalog_volume set cover_url = %s where cv_volume_id = %s",
            (fixture["catalogue_cover"], fixture["cv_volume_id"]),
        )
    db.commit()


def test_a_volume_group_takes_its_cover_from_the_librarys_chain(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D85's done-check: the page drew a monogram where the card drew a cover."""
    entry = _entry(db, gcd=BATMAN_GCD)  # Bruce Wayne 33054378
    # C5: the map resolves a split GCD series through its canonical issues, so a
    # split group's cover is compared against the canonical series it opens.
    series_by_gcd = _resolved_series(db)
    gallery = {
        card["canonical_series_id"]: card["cover_url"]
        for card in client.get("/library/gallery").json()["volumes"]
    }

    shelf = client.get(f"/characters/{entry}/volumes", params={"scope": "shelf"}).json()
    expected = _cover_chain(db, entry, "shelf")
    assert expected["groups"] == shelf["total_volumes"]
    assert len(shelf["groups"]) == expected["groups"]
    covered = [group for group in shelf["groups"] if group["cover_url"]]
    assert len(covered) == expected["chain"], (
        f"the page draws {len(covered)} covers; the chain finds {expected['chain']}"
    )
    # The chain can only ever add: every catalogued cover is drawn, and the issue's
    # fallback makes up the rest.
    assert expected["chain"] >= expected["catalogue"]

    # Every covered group agrees with the Library's card for the same series.
    for group in covered:
        canonical_id = series_by_gcd.get(group["series_id"])
        assert canonical_id is not None
        if gallery.get(canonical_id):
            assert group["cover_url"] == gallery[canonical_id], (
                f"{group['name']} shows a different picture on the two pages"
            )

    # C5: every group's cover is exactly what the chain computes for its
    # series — the covered ones and the nulls alike. (A group may now hold a
    # volume link and still no cover, when the resolved volume has no picture
    # anywhere in the chain; the cover is what the chain says, nothing else.)
    for group in shelf["groups"]:
        assert group["cover_url"] == expected["covers"].get(group["series_id"]), (
            f"{group['name']} shows a cover the chain does not compute"
        )

    # Both scopes read the same chain.
    every = client.get(f"/characters/{entry}/volumes", params={"scope": "all"}).json()
    all_expected = _cover_chain(db, entry, "all")
    assert len([g for g in every["groups"] if g["cover_url"]]) == all_expected["chain"]
    assert all_expected["chain"] == expected["chain"]
    for group in every["groups"]:
        assert group["cover_url"] == all_expected["covers"].get(group["series_id"]), (
            f"{group['name']} shows a cover the chain does not compute"
        )

    # The page half: the real CharacterPage, the rows, and the monograms that stay.
    #
    # D97: the row that only its issue illustrates is now a fixture, not a fact. This
    # test used to type the premise as a count of the live covers — "the catalogue alone
    # illustrates 5 of 96" — and D91's reload filled the catalogue, which broke a page
    # that had not changed. A typed fact about the catalogue rots with every reload; a
    # fixture does not. One covered group loses its catalogue cover for the length of
    # this test: the series, its volume and its fetched issue stay exactly as they are,
    # so the only picture left is the one the chain falls back to.
    fixture = None
    try:
        # C5a: the drop sits inside the guard, so any failure after it still
        # gives the cover back.
        for group in sorted(covered, key=lambda row: row["series_id"]):
            canonical_id = series_by_gcd.get(group["series_id"])
            if canonical_id is None:
                continue
            fixture = _drop_the_catalogue_cover(db, group, canonical_id)
            if fixture is not None:
                break
        assert fixture is not None, "no covered group had a catalogue cover to lose"
        shelf_after = client.get(
            f"/characters/{entry}/volumes", params={"scope": "shelf"}
        ).json()
        nameless = next(
            group
            for group in shelf_after["groups"]
            if group["series_id"] == fixture["series_id"]
        )
        assert nameless["cover_url"] == fixture["issue_cover"], (
            "with its catalogue cover gone the group must draw its first issue"
        )
        gallery_after = {
            card["canonical_series_id"]: card["cover_url"]
            for card in client.get("/library/gallery").json()["volumes"]
        }
        assert gallery_after.get(fixture["canonical_series_id"]) == fixture["issue_cover"], (
            "the Library's card and the character page must show one picture"
        )

        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_CHARACTER": str(entry),
                "LONGBOX_TEST_GROUPS": str(len(shelf["groups"])),
                "LONGBOX_TEST_COVERED": str(len(covered)),
                "LONGBOX_TEST_SERIES": str(nameless["series_id"]),
                "LONGBOX_TEST_COVER": nameless["cover_url"],
            }
        )
        result = jsdom("src/character_volume_covers.test.tsx", env=env, timeout=900)
        assert result.returncode == 0, result.stdout + result.stderr
    finally:
        # Clear any aborted state a partway failure left, then restore exactly
        # the one column the drop took.
        db.rollback()
        if fixture is not None:
            _give_the_cover_back(db, fixture)


#: D107: ComicVine's Wonder Woman (4005-2048) is Diana; GCD files Artemis of
#: Bana-Mighdall as a row of her own (6004, "Wonder Woman", 1995-96). Addressed by the
#: ids that survive a rebuild, like the rest of this file.
WONDER_WOMAN_CV = 2048
ARTEMIS_GCD = 6004
#: D134: ComicVine's own Artemis — comicvine.gamespot.com/artemis/4005-2359/, the page
#: the owner named.
ARTEMIS_CV = 2359
#: D134: the ComicVine row the Marvel Artemis keeps once 2359 stops being pinned to her.
MARVEL_CV = 72361


def test_d107_the_mantle_is_dianas_and_artemis_has_her_own_page(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D107's done-check on the pages: two people, two entries, two sets of issues."""
    diana = _entry(db, cv=WONDER_WOMAN_CV)
    artemis = _entry(db, gcd=ARTEMIS_GCD)
    assert diana != artemis, "the two Wonder Woman rows still share one entry"

    her = client.get(f"/characters/{diana}").json()
    hers = client.get(f"/characters/{artemis}").json()
    assert her["name"] == "Wonder Woman"
    assert "Diana" in (her["disambiguation"] or ""), her["disambiguation"]
    assert her["cv_character_id"] == WONDER_WOMAN_CV
    assert hers["name"] == "Artemis"
    assert "Bana-Mighdall" in (hers["disambiguation"] or ""), hers["disambiguation"]
    # D134 re-pinned this line: the persona is the same woman, and she now has her own
    # ComicVine row (4005-2359, the page the owner named) instead of none — which is what
    # gives her a portrait, a /artemis/ link and DC credits instead of the Marvel row's.
    assert hers["cv_character_id"] == ARTEMIS_CV, hers["cv_character_id"]
    assert hers["gcd_character_id"] == ARTEMIS_GCD

    with db.cursor() as cur:
        cur.execute(
            "select canonical_id, count(*) from v_character_issue "
            "where canonical_id in (%s, %s) group by 1",
            (diana, artemis),
        )
        counted = {row[0]: row[1] for row in cur.fetchall()}
        assert set(counted) == {diana, artemis}, "an entry has no appearances at all"
        # The page's own counter is the view's count, for both people.
        assert her["catalog_issues"] == counted[diana]
        assert hers["catalog_issues"] == counted[artemis]
        # D134 makes this a source question rather than a count of zero: Artemis's own
        # ComicVine credits are hers now, and Red Hood and the Outlaws #8 genuinely holds
        # both women — Wonder Woman by ComicVine's credit, Artemis by the story's text —
        # so the unqualified overlap is no longer empty. What must never be true is that
        # one woman's GCD rows are the other's, which is what the M14 fold did.
        cur.execute(
            "select count(*) from character_issue a "
            "join character_issue b using (gcd_issue_id) "
            "where a.canonical_character_id = %s and b.canonical_character_id = %s "
            "and a.source = 'gcd' and b.source = 'gcd'",
            (diana, artemis),
        )
        shared = cur.fetchone()[0]
        # D143 put the DC story text on this persona, so the two women now share an issue
        # whenever a story names them both — which is the text's claim, not a fold. The
        # equality is the pin: an overlap wider than the stories that name both women
        # would be one woman wearing the other's credits, and that is the only thing this
        # assertion has ever been about.
        cur.execute(
            "select count(distinct a.gcd_issue_id) from issue_story_character a "
            "join issue_story_character b using (gcd_issue_id) "
            "where a.canonical_character_id = %s and b.canonical_character_id = %s",
            (diana, artemis),
        )
        named_both = cur.fetchone()[0]
        assert shared == named_both, (
            "the two women share an issue whose story does not name them both: "
            f"{shared} shared issues, {named_both} stories naming both"
        )
        # The split is the projection's and not the app's: Diana's rows come from both
        # sources (ComicVine's credits for cv 2048 and the 1941 row's story text),
        # Artemis's from her own GCD credits alone.
        cur.execute(
            "select source, count(*) from character_issue "
            "where canonical_character_id = %s group by 1",
            (diana,),
        )
        diana_sources = dict(cur.fetchall())
        assert set(diana_sources) == {"comicvine", "gcd"}, diana_sources
        cur.execute(
            "select source, count(*) from character_issue "
            "where canonical_character_id = %s group by 1",
            (artemis,),
        )
        artemis_sources = dict(cur.fetchall())
        # D134: her own ComicVine credits (cv 2359's 46 stored issues) are hers now, so
        # the projection carries both sources; before the pin they were the Marvel row's
        # and she had `gcd` alone.
        assert set(artemis_sources) == {"gcd", "comicvine"}, artemis_sources
        # D134's sum was an equality because the two sources named different issues. D143
        # put her GCD story text on the same DC issues her ComicVine credits already name,
        # so the rows now overlap and the sum runs ahead of what the page counts — which
        # counts issues. The sum has to reduce to that count, not match it.
        cur.execute(
            "select count(distinct gcd_issue_id) from character_issue "
            "where canonical_character_id = %s",
            (artemis,),
        )
        distinct_issues = cur.fetchone()[0]
        assert counted[artemis] == distinct_issues, (
            f"the page counts {counted[artemis]} issues; her rows name {distinct_issues}"
        )


#: D134: the DC persona D107 split out, the Marvel row it was confused with, and the
#: ComicVine page the owner named. The canonical ids are resolved from the GCD keys the
#: two rows are filed under: `canonical_character.id` is assigned by the ingester, and
#: any run that rebuilds the character tables renumbers it (34292017 and 33056501 were
#: the ids on the day of the apply).
D134_PERSONA_GCD = 6004
D134_MARVEL_GCD = 5465


def character_row(db: psycopg.Connection, gcd_character_id: int) -> dict:
    """The canonical row filed under a GCD key, as the two ids the page needs."""
    with db.cursor() as cur:
        cur.execute(
            "select id, cv_character_id from canonical_character where gcd_character_id = %s",
            (gcd_character_id,),
        )
        row = cur.fetchone()
    assert row, f"no canonical row is filed under gcd {gcd_character_id}"
    return {"id": row[0], "cv_character_id": row[1]}


def test_d134_the_dc_artemis_page_has_her_own_credits_and_the_marvel_one_does_not(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D134's done-check on the pages, through the API the owner was looking at."""
    dc_row = character_row(db, D134_PERSONA_GCD)
    marvel_row = character_row(db, D134_MARVEL_GCD)
    dc = client.get(f"/characters/{dc_row['id']}").json()
    marvel = client.get(f"/characters/{marvel_row['id']}").json()
    assert dc["cv_character_id"] == ARTEMIS_CV, dc["cv_character_id"]
    # The Marvel row keeps a ComicVine id of its own — the pin gives it 4005-72361 — but
    # only once a `sync_comicvine_characters` run has written it; on a copy that has not
    # seen one it is still null. What must never happen is the two rows sharing 2359.
    assert marvel["cv_character_id"] in (None, MARVEL_CV), (
        "both ComicVine Artemis rows are pinned to the Marvel persona again: "
        + str(marvel["cv_character_id"])
    )

    with db.cursor() as cur:
        # The portrait is the row's image_url; one call filled it (cv.request_log 1615 ->
        # 1616 on the live apply) and the page draws it rather than a monogram.
        cur.execute(
            "select image_url is not null from cv.character where cv_character_id = %s",
            (ARTEMIS_CV,),
        )
        assert cur.fetchone()[0] is True, "the ComicVine row has no portrait"
        # The Marvel persona holds no ComicVine rows at all; its GCD rows are evidence and
        # stay. D143 settled which of those are its own: every one is Marvel-published, and
        # the DC-published story text that used to print here is on the DC persona.
        cur.execute(
            "select source, count(*) from character_issue "
            "where canonical_character_id = %s group by 1",
            (marvel_row["id"],),
        )
        assert set(dict(cur.fetchall())) == {"gcd"}, (
            "the Marvel persona took her credits"
        )
        cur.execute(
            "select count(*) filter (where gp.name = 'DC'), count(*) "
            "from character_issue ci "
            "join gcd.gcd_issue i on i.id = ci.gcd_issue_id "
            "join gcd.gcd_series gs on gs.id = i.series_id "
            "join gcd.gcd_publisher gp on gp.id = gs.publisher_id "
            "where ci.canonical_character_id = %s",
            (marvel_row["id"],),
        )
        dc_rows, own_rows = cur.fetchone()
        assert own_rows > 0, "the Marvel persona lost its own GCD rows"
        assert dc_rows == 0, (
            f"{dc_rows} DC-published issues are still printed on the Marvel persona"
        )

    volumes = client.get(f"/characters/{dc_row['id']}/volumes", params={"scope": "all"})
    groups = volumes.json()["groups"]
    # The Red Hood runs print here, and the display name is the shelf's own — the owner
    # renames one and this assertion should not fail for it. So the claim is checked on
    # the issues: her Red Hood volumes are here, and #8 (the issue both women are in) is
    # one of them.
    red_hood = [group for group in groups if "red hood" in group["name"].lower()]
    assert len(red_hood) >= 2, [group["name"] for group in red_hood]
    numbers = {issue["number"] for group in red_hood for issue in group["issues"]}
    assert "8" in numbers, sorted(numbers)


D173_WALLY_GCD = 6488
D173_WALLACE_GCD = 6485


def test_d173_the_wally_west_story_text_lands_on_the_original_and_not_on_wallace(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D173's done-check where the owner saw it: the two pages, through the API."""
    wally = character_row(db, D173_WALLY_GCD)
    wallace = character_row(db, D173_WALLACE_GCD)

    wallace_page = client.get(f"/characters/{wallace['id']}").json()
    wally_page = client.get(f"/characters/{wally['id']}").json()

    assert wallace_page["cv_character_id"] == 130018, wallace_page["cv_character_id"]
    assert wally_page["cv_character_id"] == 23879, wally_page["cv_character_id"]
    assert "Wally West" not in wallace_page["aliases"], wallace_page["aliases"]
    assert wallace_page["name"] == "Wallace West", wallace_page["name"]

    def series(character: dict) -> set[str]:
        body = client.get(
            f"/characters/{character['id']}/issues", params={"page_size": 100}
        ).json()
        return {str(item.get("series_name") or "") for item in body["items"]}

    wally_series = series(wally)
    wallace_series = series(wallace)
    # The classic Wally West era is the original's, and Wally's page has it.
    for name in ("JLA", "52", "Identity Crisis"):
        assert name in wally_series, sorted(wally_series)
        assert name not in wallace_series, sorted(wallace_series)
    # What the second Wally West keeps is his own run.
    assert "Justice League Unlimited" in wallace_series, sorted(wallace_series)

    found = client.get(
        "/characters", params={"q": "Wally West", "page_size": 10}
    ).json()
    ids = {item["canonical_character_id"] for item in found["items"]}
    assert wallace["id"] not in ids, "the second Wally West still answers to Wally West"
    assert wally["id"] in ids, sorted(ids)


#: D176: the five split personas the owner reported on 2026-11-28, as the GCD row that
#: should have been a member and the GCD row of the page it folds into. The Elongated
#: Man's page is ComicVine's — 465316, `gcd_character_id` NULL — so his pair is stated
#: with the ComicVine id the page opens, and keyed like the rest by the ids that survive
#: a rebuild.
D176_PAIRS = ((5941, 1191), (6688, 32683), (36265, 6857), (7824, 5981))
D176_ELONGATED_MEMBER_GCD = 11622
D176_ELONGATED_CV = 4437


def test_d176_the_five_split_personas_are_members_of_one_page_each(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """D176's done-check where the owner saw it: the split pages fold into one page each."""
    for member_gcd, page_gcd in D176_PAIRS:
        page = character_row(db, page_gcd)
        member = character_row(db, member_gcd)
        with db.cursor() as cur:
            cur.execute(
                "select canonical_id, method from character_member"
                " where gcd_character_id = %s",
                (member_gcd,),
            )
            row = cur.fetchone()
        assert row == (page["id"], "manual"), (member_gcd, row, page["id"])
        folded = client.get(f"/characters/{member['id']}").json()
        assert folded["canonical_character_id"] == page["id"], (
            member["id"],
            folded["canonical_character_id"],
            page["id"],
        )
        assert folded["gcd_character_id"] == page_gcd

    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_character where cv_character_id = %s",
            (D176_ELONGATED_CV,),
        )
        row = cur.fetchone()
    assert row, f"no canonical row opens ComicVine's {D176_ELONGATED_CV}"
    elongated = {"id": row[0]}
    member = character_row(db, D176_ELONGATED_MEMBER_GCD)
    with db.cursor() as cur:
        cur.execute(
            "select canonical_id, method from character_member where gcd_character_id = %s",
            (D176_ELONGATED_MEMBER_GCD,),
        )
        row = cur.fetchone()
    assert row == (elongated["id"], "manual"), (row, elongated["id"])
    folded = client.get(f"/characters/{member['id']}").json()
    assert folded["canonical_character_id"] == elongated["id"]
    assert folded["cv_character_id"] == D176_ELONGATED_CV



# --- C5: split-series volume links and the read-only issue filter -------------

#: C5: Lex Luthor's canonical row, and the split GCD series the done-check
#: names. GCD 16530 (Superman 2006) has no canonical_series row of its own: its
#: canonical issues are filed under canonical series 91363, whose own
#: gcd_series_id is the sibling 116 (Superman 1939, CV volume 773). The direct
#: join therefore left the 16530 group with no volume link and no cover.
C5_LEX = 33069984
C5_SPLIT_SERIES = 16530
C5_SIBLING_SERIES = 116
C5_CANONICAL_SERIES = 91363
C5_CV_VOLUME = 773
#: The read issues #650-#653: GCD issues 273487-273490, whose canonical rows are
#: 3854776/3854834/3854836/3854842 (canonical series 91363, CV volume 773). The
#: local template lacks their character_issue rows and read marks — the live
#: database has them — so the tests below create exactly these rows in the
#: disposable scratch and take them back afterwards.
C5_GCD_ISSUES = (273487, 273488, 273489, 273490)
C5_CANONICAL_ISSUES = (3854776, 3854834, 3854836, 3854842)
C5_NUMBERS = ("650", "651", "652", "653")
#: The template's seven non-read Lex/16530 rows (#666, 672, 676, 679, 698, 699,
#: 709); with the four fixture rows the group holds eleven issues, four read.
C5_SPLIT_ISSUE_COUNT = 11


def _c5_fixture_assert_absent(db: psycopg.Connection) -> None:
    """The restore deletes exactly what the fixture wrote, so it must start absent."""
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from character_issue"
            " where canonical_character_id = %s and gcd_issue_id = any(%s)",
            (C5_LEX, list(C5_GCD_ISSUES)),
        )
        assert cur.fetchone()[0] == 0, "the C5 character_issue fixture rows already exist"
        cur.execute(
            "select count(*) from user_issue_read where canonical_issue_id = any(%s)",
            (list(C5_CANONICAL_ISSUES),),
        )
        assert cur.fetchone()[0] == 0, "the C5 read-mark fixture rows already exist"


def _c5_fixture_create(db: psycopg.Connection) -> None:
    """Write the four appearances and their read marks. Committed: the server reads per request."""
    with db.cursor() as cur:
        for gcd_issue_id in C5_GCD_ISSUES:
            cur.execute(
                "insert into character_issue"
                " (canonical_character_id, gcd_issue_id, source, basis)"
                " values (%s, %s, 'gcd', 'rows')",
                (C5_LEX, gcd_issue_id),
            )
        for canonical_issue_id in C5_CANONICAL_ISSUES:
            cur.execute(
                "insert into user_issue_read (canonical_issue_id, read_at)"
                " values (%s, %s)",
                (canonical_issue_id, datetime.date(2026, 12, 1)),
            )
    db.commit()


def _c5_fixture_remove(db: psycopg.Connection) -> None:
    """Take back exactly the rows the fixture wrote, in foreign-key-safe order.

    Rolls back first: the create runs inside the cleanup guard, so a create that
    failed partway leaves an aborted connection this remove must clear before it
    can delete what did land.
    """
    db.rollback()
    with db.cursor() as cur:
        cur.execute(
            "delete from user_issue_read where canonical_issue_id = any(%s)",
            (list(C5_CANONICAL_ISSUES),),
        )
        cur.execute(
            "delete from character_issue"
            " where canonical_character_id = %s and gcd_issue_id = any(%s)",
            (C5_LEX, list(C5_GCD_ISSUES)),
        )
    db.commit()
    _c5_fixture_assert_absent(db)


def _pluralise(count: int, singular: str) -> str:
    """The UI kit's pluralise, mirrored: en-GB thousands, singular at one."""
    return f"{count:,} {singular if count == 1 else singular + 's'}"


def _pair_line(issues: int, volumes: int) -> str:
    """The result line, mirrored from lib/characters.ts's pairLine."""
    return f"{_pluralise(issues, 'issue')} · {_pluralise(volumes, 'volume')}"


def _group_meta(group: dict) -> str:
    """A volume row's mono line, mirrored from lib/characters.ts's groupMeta."""
    parts: list[str] = []
    if group["year"] is not None:
        parts.append(str(group["year"]))
    parts.append(_pluralise(group["issue_count"], "issue"))
    if group["read_count"] > 0:
        parts.append(f"{group['read_count']:,} read")
    return " · ".join(parts)


def _filter_read(groups: list[dict]) -> list[dict]:
    """The client-side read filter, mirrored from lib/characters.ts."""
    filtered = []
    for group in groups:
        issues = [issue for issue in group["issues"] if issue["read"]]
        if not issues:
            continue
        filtered.append(
            {
                **group,
                "issues": issues,
                "issue_count": len(issues),
                "read_count": len(issues),
            }
        )
    return filtered


def test_c5_a_split_gcd_series_resolves_to_its_canonical_volume(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """C5's done-check, the API half: GCD 16530 -> canonical 91363 / CV volume 773.

    The fixture rows make Lex's read #650-#653 appear in the split series; the
    group must keep its own row and year, gain the canonical volume's link and
    cover chain, and no group may gain a link its series does not resolve to.
    """
    _c5_fixture_assert_absent(db)
    try:
        # C5a: the create sits inside the guard, so a partway failure still
        # cleans up exactly what landed.
        _c5_fixture_create(db)
        shelf = client.get(f"/characters/{C5_LEX}/volumes", params={"scope": "shelf"}).json()
        everything = client.get(
            f"/characters/{C5_LEX}/volumes", params={"scope": "all"}
        ).json()

        groups = {group["series_id"]: group for group in shelf["groups"]}
        split = groups.get(C5_SPLIT_SERIES)
        sibling = groups.get(C5_SIBLING_SERIES)
        assert split is not None, "the split Superman (2006) group is missing"
        assert sibling is not None, "the sibling Superman (1939) group is missing"
        # Two rows, not one: the grouping key stays the GCD series.
        assert split["series_id"] != sibling["series_id"]
        # Both link to the same canonical volume...
        assert split["cv_volume_id"] == C5_CV_VOLUME
        assert sibling["cv_volume_id"] == C5_CV_VOLUME
        # C5a: the link target is a volume the route actually loads. 773 lives
        # in cv.catalog_volume alone (the template has no cv.volume 773 row),
        # so the either-side rule must accept the catalogue side.
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from cv.volume where cv_volume_id = %s",
                (C5_CV_VOLUME,),
            )
            assert cur.fetchone()[0] == 0, "773 unexpectedly has a cv.volume row"
        assert client.get(f"/volumes/{C5_CV_VOLUME}").status_code == 200
        # ...while the split row keeps its own identity.
        assert split["name"] == "Superman"
        assert split["year"] == 2006
        assert sibling["year"] == 1939

        # The read issues #650-#653 are in the split group, marked read, and
        # each chip names the shelf issue it opens.
        by_number = {issue["number"]: issue for issue in split["issues"]}
        for number, canonical_issue_id in zip(C5_NUMBERS, C5_CANONICAL_ISSUES):
            issue = by_number.get(number)
            assert issue is not None, f"#{number} is missing from the split group"
            assert issue["read"] is True, f"#{number} is not marked read"
            assert issue["canonical_issue_id"] == canonical_issue_id
        assert split["read_count"] == len(C5_NUMBERS)
        assert split["issue_count"] == len(split["issues"]) == C5_SPLIT_ISSUE_COUNT

        # The same cover chain as the canonical volume: the sibling row's
        # cover, and the chain computed here in SQL for canonical series 91363.
        assert split["cover_url"] is not None, "the split group gained a link but no cover"
        assert split["cover_url"] == sibling["cover_url"]
        with db.cursor() as cur:
            cur.execute(
                """
                select coalesce(custom.cover_url, cat.cover_url, face.cover_url)
                from canonical_series cs
                left join user_series_cover custom
                       on custom.canonical_series_id = cs.id
                left join cv.catalog_volume cat on cat.cv_volume_id = cs.cv_volume_id
                left join lateral (
                    select (array_agg(i.cover_url
                                      order by i.cover_date nulls last, i.cv_issue_id))[1]
                               as cover_url
                    from cv.issue i
                    where i.cv_volume_id = cs.cv_volume_id
                ) face on true
                where cs.id = %s
                """,
                (C5_CANONICAL_SERIES,),
            )
            chain = cur.fetchone()[0]
            # The link target exists and is the canonical series the done-check
            # names, whose own gcd_series_id is the sibling series.
            cur.execute(
                "select gcd_series_id from canonical_series"
                " where id = %s and cv_volume_id = %s",
                (C5_CANONICAL_SERIES, C5_CV_VOLUME),
            )
            assert cur.fetchone() == (C5_SIBLING_SERIES,)
        assert split["cover_url"] == chain

        # The all scope resolves the same way.
        all_groups = {group["series_id"]: group for group in everything["groups"]}
        assert all_groups[C5_SPLIT_SERIES]["cv_volume_id"] == C5_CV_VOLUME
        assert all_groups[C5_SPLIT_SERIES]["cover_url"] == split["cover_url"]

        # No invented or dead links: every group's link matches the resolution
        # rule computed here, and every target exists.
        resolved = _resolved_series(db)
        for payload in (shelf, everything):
            for group in payload["groups"]:
                canonical_id = resolved.get(group["series_id"])
                if canonical_id is None:
                    assert group["cv_volume_id"] is None, (
                        f"{group['name']} gained a link no resolution supports"
                    )
                    continue
                with db.cursor() as cur:
                    cur.execute(
                        "select cv_volume_id from canonical_series where id = %s",
                        (canonical_id,),
                    )
                    row = cur.fetchone()
                assert row is not None, f"{group['name']} links a dead volume"
                assert group["cv_volume_id"] == row[0], (
                    f"{group['name']} links a volume its series does not resolve to"
                )

        # A character with unresolvable groups keeps them null — no invented
        # link, no cover from nowhere. Picked dynamically, not by a hardcoded id.
        with db.cursor() as cur:
            cur.execute(
                """
                select gi.series_id
                from gcd.gcd_issue gi
                where exists (
                    select 1 from v_character_issue vi where vi.issue_id = gi.id
                )
                  and not exists (
                      select 1 from canonical_series cs
                      where cs.gcd_series_id = gi.series_id
                  )
                group by gi.series_id
                """
            )
            candidates = [row[0] for row in cur.fetchall() if row[0] not in resolved]
        assert candidates, "no unresolvable series carries an appearance"
        with db.cursor() as cur:
            cur.execute(
                """
                select vi.canonical_id
                from v_character_issue vi
                join gcd.gcd_issue gi on gi.id = vi.issue_id
                where gi.series_id = any(%s)
                group by vi.canonical_id
                order by count(*) desc, vi.canonical_id
                limit 1
                """,
                (candidates,),
            )
            row = cur.fetchone()
        assert row is not None
        other = client.get(
            f"/characters/{row[0]}/volumes", params={"scope": "all"}
        ).json()
        other_groups = {group["series_id"]: group for group in other["groups"]}
        unresolvable = [
            series_id for series_id in other_groups if series_id not in resolved
        ]
        assert unresolvable, "the picked character has no unresolvable group"
        for series_id in unresolvable:
            assert other_groups[series_id]["cv_volume_id"] is None, (
                f"series {series_id} gained an invented link"
            )
            assert other_groups[series_id]["cover_url"] is None, (
                f"series {series_id} gained a cover from nowhere"
            )
    finally:
        _c5_fixture_remove(db)


def test_c5_the_read_filter_in_the_ui(client: httpx.Client, db: psycopg.Connection) -> None:
    """C5's done-check, the browser half: the read-only filter on both views.

    Runs the C5 specs of frontend/src/character_pages.test.tsx against this
    module's real server (the -t filter selects only the C5 specs; the file's
    pre-existing stale specs are a separate, unchanged baseline identity).
    Every expectation is computed here from the payloads the server answered.
    """
    _c5_fixture_assert_absent(db)
    try:
        # C5a: the create sits inside the guard, so a partway failure still
        # cleans up exactly what landed.
        _c5_fixture_create(db)
        shelf = client.get(f"/characters/{C5_LEX}/volumes", params={"scope": "shelf"}).json()
        detail = client.get(f"/characters/{C5_LEX}").json()

        # --- the single view's expectations ---------------------------------
        groups = shelf["groups"]
        filtered = _filter_read(groups)
        assert groups and filtered and len(filtered) < len(groups), (
            "the fixture did not produce both kept and omitted groups"
        )
        filtered_ids = {group["series_id"] for group in filtered}
        omitted = [
            group["series_id"] for group in groups if group["series_id"] not in filtered_ids
        ]
        # The sibling Superman (1939) group has no read issues for Lex: it must
        # be the omitted row the spec names.
        assert C5_SIBLING_SERIES in omitted, "the zero-read sibling group was not omitted"
        split_filtered = next(
            group for group in filtered if group["series_id"] == C5_SPLIT_SERIES
        )
        split_numbers = sorted(issue["number"] for issue in split_filtered["issues"])
        assert split_numbers == sorted(C5_NUMBERS), split_numbers
        first = groups[0]["series_id"]
        first_shown = filtered[0]["series_id"]

        # --- the pair view's expectations ------------------------------------
        # A partner that shares shelf issues with Lex and whose pair payload
        # holds both kept and omitted groups under the read filter.
        with db.cursor() as cur:
            cur.execute(
                """
                select vb.canonical_id
                from v_character_issue va
                join v_character_issue vb on vb.issue_id = va.issue_id
                where va.canonical_id = %s and va.on_shelf
                  and vb.on_shelf and vb.canonical_id <> %s
                group by vb.canonical_id
                order by count(*) desc, vb.canonical_id
                limit 25
                """,
                (C5_LEX, C5_LEX),
            )
            candidates = [row[0] for row in cur.fetchall()]
        pair = None
        pair_id = 0
        for candidate in candidates:
            payload = client.get(
                "/characters/co-occur/volumes",
                params={"a": C5_LEX, "b": candidate, "scope": "shelf"},
            ).json()
            payload_filtered = _filter_read(payload["groups"])
            if (
                payload["groups"]
                and payload_filtered
                and len(payload_filtered) < len(payload["groups"])
            ):
                pair, pair_id = payload, candidate
                break
        assert pair is not None, "no pair partner with both kept and omitted groups"
        pair_filtered = _filter_read(pair["groups"])

        # --- the empty-state character: shelf appearances, nothing read -------
        with db.cursor() as cur:
            cur.execute(
                """
                select st.canonical_id from character_stats st
                where st.owned_issues > 0 and st.read_issues = 0 and st.catalog_issues > 0
                order by st.owned_issues desc, st.canonical_id
                limit 1
                """
            )
            row = cur.fetchone()
        assert row is not None, "no character with shelf appearances and no reads"
        empty_id = row[0]
        empty_payload = client.get(
            f"/characters/{empty_id}/volumes", params={"scope": "shelf"}
        ).json()
        assert empty_payload["groups"], "the empty-state character has no shelf groups"
        assert all(group["read_count"] == 0 for group in empty_payload["groups"])

        env = os.environ.copy()
        env.update(
            {
                "NODE_ENV": "test",
                "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
                "LONGBOX_TEST_TOKEN": _token(client),
                "LONGBOX_TEST_C5_CHARACTER": str(C5_LEX),
                "LONGBOX_TEST_C5_NAME": pair["a"]["name"],
                "LONGBOX_TEST_C5_GROUPS": str(len(groups)),
                "LONGBOX_TEST_C5_LINE": _pair_line(
                    shelf["total_issues"], shelf["total_volumes"]
                ),
                "LONGBOX_TEST_C5_READ_GROUPS": str(len(filtered)),
                "LONGBOX_TEST_C5_READ_LINE": _pair_line(
                    sum(group["issue_count"] for group in filtered), len(filtered)
                ),
                "LONGBOX_TEST_C5_META": json.dumps(
                    {str(group["series_id"]): _group_meta(group) for group in groups}
                ),
                "LONGBOX_TEST_C5_READ_META": json.dumps(
                    {str(group["series_id"]): _group_meta(group) for group in filtered}
                ),
                "LONGBOX_TEST_C5_OMITTED": str(C5_SIBLING_SERIES),
                "LONGBOX_TEST_C5_SPLIT": str(C5_SPLIT_SERIES),
                "LONGBOX_TEST_C5_SPLIT_VOLUME": str(C5_CV_VOLUME),
                "LONGBOX_TEST_C5_SPLIT_NUMBERS": json.dumps(split_numbers),
                "LONGBOX_TEST_C5_FIRST": str(first),
                "LONGBOX_TEST_C5_FIRST_SHOWN": str(first_shown),
                "LONGBOX_TEST_C5_FIRST_OMITTED": "1" if first not in filtered_ids else "0",
                "LONGBOX_TEST_C5_SHELF_ISSUES": str(shelf["shelf"]["issues"]),
                "LONGBOX_TEST_C5_ALL_ISSUES": str(shelf["appearances"]["issues"]),
                "LONGBOX_TEST_C5_PAIR": str(pair_id),
                "LONGBOX_TEST_C5_PAIR_NAME": pair["b"]["name"],
                "LONGBOX_TEST_C5_PAIR_GROUPS": str(len(pair["groups"])),
                "LONGBOX_TEST_C5_PAIR_LINE": _pair_line(
                    pair["total_issues"], pair["total_volumes"]
                ),
                "LONGBOX_TEST_C5_PAIR_READ_GROUPS": str(len(pair_filtered)),
                "LONGBOX_TEST_C5_PAIR_READ_LINE": _pair_line(
                    sum(group["issue_count"] for group in pair_filtered),
                    len(pair_filtered),
                ),
                "LONGBOX_TEST_C5_PAIR_SHELF_ISSUES": str(pair["shelf"]["issues"]),
                "LONGBOX_TEST_C5_PAIR_ALL_ISSUES": str(pair["appearances"]["issues"]),
                "LONGBOX_TEST_C5_EMPTY_CHARACTER": str(empty_id),
                "LONGBOX_TEST_C5_EMPTY_SHELF_ISSUES": str(
                    empty_payload["shelf"]["issues"]
                ),
                "LONGBOX_TEST_C5_EMPTY_ALL_ISSUES": str(
                    empty_payload["appearances"]["issues"]
                ),
            }
        )
        result = jsdom("src/character_pages.test.tsx", "-t", "C5", env=env, timeout=900)
        # C5a evidence: the vitest run in full, so the retained log names the
        # three passing C5 specs themselves, not just the suite totals.
        print(result.stdout)
        if result.stderr:
            print(result.stderr)
        assert result.returncode == 0, result.stdout + result.stderr
        # The detail read above is the name source; assert it agrees with the pair.
        assert detail["name"] == pair["a"]["name"]
    finally:
        _c5_fixture_remove(db)


# --- C5a: the assigned-vote rule, and fallback links that must be live ---------

#: C5a synthetic ids, all far above every real id in the template (max real ids:
#: gcd series 242447, gcd issue 2888741, canonical series 91363, canonical issue
#: 3854938, cv volume 178238) and asserted absent before any write. Four GCD
#: series, none with a direct canonical_series row:
#: - MIXED: one assigned vote, one NULL assignment, one issue with no
#:   canonical_issue row — the NULL and the missing abstain, so it resolves.
#: - VOLSIDE: resolves to a target live only in cv.volume (the side Lex's 773,
#:   which lives only in cv.catalog_volume, does not exercise).
#: - CONFLICT: two assigned votes naming two different canonical series, both
#:   with live targets — the conflict, not deadness, keeps it unlinked.
#: - DEAD: resolves to a canonical series whose cv_volume_id exists in neither
#:   cv.catalog_volume nor cv.volume — a canonical_series row alone is not a
#:   live route, so the fallback stays unlinked.
C5A_SERIES_MIXED = 9_000_000_001
C5A_SERIES_VOLSIDE = 9_000_000_002
C5A_SERIES_CONFLICT = 9_000_000_003
C5A_SERIES_DEAD = 9_000_000_004
C5A_SERIES_IDS = (
    C5A_SERIES_MIXED,
    C5A_SERIES_VOLSIDE,
    C5A_SERIES_CONFLICT,
    C5A_SERIES_DEAD,
)
C5A_ISSUE_ASSIGNED = 9_000_000_011
C5A_ISSUE_NULL = 9_000_000_012
C5A_ISSUE_MISSING = 9_000_000_013
C5A_ISSUE_VOLSIDE = 9_000_000_014
C5A_ISSUE_CONFLICT_A = 9_000_000_015
C5A_ISSUE_CONFLICT_B = 9_000_000_016
C5A_ISSUE_DEAD = 9_000_000_017
C5A_GCD_ISSUE_IDS = (
    C5A_ISSUE_ASSIGNED,
    C5A_ISSUE_NULL,
    C5A_ISSUE_MISSING,
    C5A_ISSUE_VOLSIDE,
    C5A_ISSUE_CONFLICT_A,
    C5A_ISSUE_CONFLICT_B,
    C5A_ISSUE_DEAD,
)
#: The canonical series the votes name. gcd_series_id stays NULL so none of
#: them becomes a direct row; cv_volume_id is NOT NULL and UNIQUE, so each
#: names its own target.
C5A_CS_MIXED = 9_000_000_021
C5A_CS_VOLSIDE = 9_000_000_022
C5A_CS_CONFLICT_A = 9_000_000_023
C5A_CS_CONFLICT_B = 9_000_000_024
C5A_CS_DEAD = 9_000_000_025
C5A_CS_IDS = (
    C5A_CS_MIXED,
    C5A_CS_VOLSIDE,
    C5A_CS_CONFLICT_A,
    C5A_CS_CONFLICT_B,
    C5A_CS_DEAD,
)
#: The canonical_issue rows. cv_issue_id is NOT NULL and UNIQUE, so each row
#: names its own high id; the NULL-assignment row files canonical_series_id NULL.
C5A_CI_ASSIGNED = 9_000_000_031
C5A_CI_NULL = 9_000_000_032
C5A_CI_VOLSIDE = 9_000_000_033
C5A_CI_CONFLICT_A = 9_000_000_034
C5A_CI_CONFLICT_B = 9_000_000_035
C5A_CI_DEAD = 9_000_000_036
C5A_CI_IDS = (
    C5A_CI_ASSIGNED,
    C5A_CI_NULL,
    C5A_CI_VOLSIDE,
    C5A_CI_CONFLICT_A,
    C5A_CI_CONFLICT_B,
    C5A_CI_DEAD,
)
C5A_CV_ISSUE_IDS = (
    9_900_000_001,
    9_900_000_002,
    9_900_000_003,
    9_900_000_004,
    9_900_000_005,
    9_900_000_006,
)
#: The volume targets. CATALOG lives only in cv.catalog_volume (Lex 773's
#: side), VOLSIDE only in cv.volume, CONFLICT_A/B in cv.catalog_volume, and
#: DEAD in neither table at all. All coverless: no cover_url, no cv.issue rows,
#: no user_series_cover — a live link with no cover anywhere in the chain.
C5A_VOLUME_CATALOG = 9_800_000_001
C5A_VOLUME_VOLSIDE = 9_800_000_002
C5A_VOLUME_CONFLICT_A = 9_800_000_003
C5A_VOLUME_CONFLICT_B = 9_800_000_004
C5A_VOLUME_DEAD = 9_800_000_099
C5A_CATALOG_VOLUME_IDS = (
    C5A_VOLUME_CATALOG,
    C5A_VOLUME_CONFLICT_A,
    C5A_VOLUME_CONFLICT_B,
)


def _c5a_fixture_assert_absent(db: psycopg.Connection) -> None:
    """Every synthetic row must start absent: the restore deletes exactly these keys."""
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from gcd.gcd_series where id = any(%s)",
            (list(C5A_SERIES_IDS),),
        )
        assert cur.fetchone()[0] == 0, "a C5a gcd_series fixture row already exists"
        cur.execute(
            "select count(*) from gcd.gcd_issue where id = any(%s)",
            (list(C5A_GCD_ISSUE_IDS),),
        )
        assert cur.fetchone()[0] == 0, "a C5a gcd_issue fixture row already exists"
        cur.execute(
            "select count(*) from canonical_series where id = any(%s)",
            (list(C5A_CS_IDS),),
        )
        assert cur.fetchone()[0] == 0, "a C5a canonical_series fixture row already exists"
        cur.execute(
            "select count(*) from canonical_issue where id = any(%s)",
            (list(C5A_CI_IDS),),
        )
        assert cur.fetchone()[0] == 0, "a C5a canonical_issue fixture row already exists"
        cur.execute(
            "select count(*) from canonical_issue where cv_issue_id = any(%s)",
            (list(C5A_CV_ISSUE_IDS),),
        )
        assert cur.fetchone()[0] == 0, "a C5a cv_issue_id is already taken"
        cur.execute(
            "select count(*) from character_issue"
            " where canonical_character_id = %s and gcd_issue_id = any(%s)",
            (C5_LEX, list(C5A_GCD_ISSUE_IDS)),
        )
        assert cur.fetchone()[0] == 0, "a C5a character_issue fixture row already exists"
        cur.execute(
            "select count(*) from cv.catalog_volume where cv_volume_id = any(%s)",
            (list(C5A_CATALOG_VOLUME_IDS) + [C5A_VOLUME_DEAD],),
        )
        assert cur.fetchone()[0] == 0, "a C5a catalog_volume id is already taken"
        cur.execute(
            "select count(*) from cv.volume where cv_volume_id = any(%s)",
            ([C5A_VOLUME_VOLSIDE, C5A_VOLUME_DEAD],),
        )
        assert cur.fetchone()[0] == 0, "a C5a cv.volume id is already taken"
        # Precondition of the whole fallback path: no synthetic series has a
        # direct canonical_series row.
        cur.execute(
            "select count(*) from canonical_series where gcd_series_id = any(%s)",
            (list(C5A_SERIES_IDS),),
        )
        assert cur.fetchone()[0] == 0, "a synthetic series has a direct row"


def _c5a_fixture_create(db: psycopg.Connection) -> None:
    """Write the synthetic series, votes and targets. Committed: the server reads per request."""
    with db.cursor() as cur:
        for series_id, name, year in (
            (C5A_SERIES_MIXED, "C5a Mixed Votes", 2091),
            (C5A_SERIES_VOLSIDE, "C5a Volume Side", 2092),
            (C5A_SERIES_CONFLICT, "C5a Conflict", 2093),
            (C5A_SERIES_DEAD, "C5a Dead Target", 2094),
        ):
            cur.execute(
                "insert into gcd.gcd_series (id, name, year_began) values (%s, %s, %s)",
                (series_id, name, year),
            )
        for issue_id, series_id, number in (
            (C5A_ISSUE_ASSIGNED, C5A_SERIES_MIXED, "1"),
            (C5A_ISSUE_NULL, C5A_SERIES_MIXED, "2"),
            (C5A_ISSUE_MISSING, C5A_SERIES_MIXED, "3"),
            (C5A_ISSUE_VOLSIDE, C5A_SERIES_VOLSIDE, "1"),
            (C5A_ISSUE_CONFLICT_A, C5A_SERIES_CONFLICT, "1"),
            (C5A_ISSUE_CONFLICT_B, C5A_SERIES_CONFLICT, "2"),
            (C5A_ISSUE_DEAD, C5A_SERIES_DEAD, "1"),
        ):
            cur.execute(
                "insert into gcd.gcd_issue (id, number, series_id) values (%s, %s, %s)",
                (issue_id, number, series_id),
            )
        for volume_id, name in (
            (C5A_VOLUME_CATALOG, "C5a Catalog Side"),
            (C5A_VOLUME_CONFLICT_A, "C5a Conflict A"),
            (C5A_VOLUME_CONFLICT_B, "C5a Conflict B"),
        ):
            cur.execute(
                "insert into cv.catalog_volume (cv_volume_id, name) values (%s, %s)",
                (volume_id, name),
            )
        cur.execute(
            "insert into cv.volume"
            " (cv_volume_id, name, cv_publisher_id, publisher_name, count_of_issues)"
            " values (%s, %s, %s, %s, %s)",
            (C5A_VOLUME_VOLSIDE, "C5a Volume Side", 0, "C5a", 0),
        )
        for cs_id, name, volume_id in (
            (C5A_CS_MIXED, "C5a Mixed Target", C5A_VOLUME_CATALOG),
            (C5A_CS_VOLSIDE, "C5a Volume Target", C5A_VOLUME_VOLSIDE),
            (C5A_CS_CONFLICT_A, "C5a Conflict Target A", C5A_VOLUME_CONFLICT_A),
            (C5A_CS_CONFLICT_B, "C5a Conflict Target B", C5A_VOLUME_CONFLICT_B),
            (C5A_CS_DEAD, "C5a Dead Target", C5A_VOLUME_DEAD),
        ):
            cur.execute(
                "insert into canonical_series (id, name, cv_volume_id)"
                " values (%s, %s, %s)",
                (cs_id, name, volume_id),
            )
        for ci_id, cv_issue_id, gcd_issue_id, cs_id in (
            (C5A_CI_ASSIGNED, C5A_CV_ISSUE_IDS[0], C5A_ISSUE_ASSIGNED, C5A_CS_MIXED),
            (C5A_CI_NULL, C5A_CV_ISSUE_IDS[1], C5A_ISSUE_NULL, None),
            (C5A_CI_VOLSIDE, C5A_CV_ISSUE_IDS[2], C5A_ISSUE_VOLSIDE, C5A_CS_VOLSIDE),
            (
                C5A_CI_CONFLICT_A,
                C5A_CV_ISSUE_IDS[3],
                C5A_ISSUE_CONFLICT_A,
                C5A_CS_CONFLICT_A,
            ),
            (
                C5A_CI_CONFLICT_B,
                C5A_CV_ISSUE_IDS[4],
                C5A_ISSUE_CONFLICT_B,
                C5A_CS_CONFLICT_B,
            ),
            (C5A_CI_DEAD, C5A_CV_ISSUE_IDS[5], C5A_ISSUE_DEAD, C5A_CS_DEAD),
        ):
            cur.execute(
                "insert into canonical_issue"
                " (id, cv_issue_id, gcd_issue_id, canonical_series_id)"
                " values (%s, %s, %s, %s)",
                (ci_id, cv_issue_id, gcd_issue_id, cs_id),
            )
        for gcd_issue_id in C5A_GCD_ISSUE_IDS:
            cur.execute(
                "insert into character_issue"
                " (canonical_character_id, gcd_issue_id, source, basis)"
                " values (%s, %s, 'gcd', 'rows')",
                (C5_LEX, gcd_issue_id),
            )
    db.commit()


def _c5a_fixture_remove(db: psycopg.Connection) -> None:
    """Take back exactly the rows the fixture wrote, in foreign-key-safe order.

    Rolls back first: the create runs inside the cleanup guard, so a create that
    failed partway leaves an aborted connection this remove must clear before it
    can delete what did land.
    """
    db.rollback()
    with db.cursor() as cur:
        cur.execute(
            "delete from character_issue"
            " where canonical_character_id = %s and gcd_issue_id = any(%s)",
            (C5_LEX, list(C5A_GCD_ISSUE_IDS)),
        )
        cur.execute(
            "delete from canonical_issue where id = any(%s)",
            (list(C5A_CI_IDS),),
        )
        cur.execute(
            "delete from canonical_series where id = any(%s)",
            (list(C5A_CS_IDS),),
        )
        cur.execute(
            "delete from gcd.gcd_issue where id = any(%s)",
            (list(C5A_GCD_ISSUE_IDS),),
        )
        cur.execute(
            "delete from gcd.gcd_series where id = any(%s)",
            (list(C5A_SERIES_IDS),),
        )
        cur.execute(
            "delete from cv.catalog_volume where cv_volume_id = any(%s)",
            (list(C5A_CATALOG_VOLUME_IDS),),
        )
        cur.execute(
            "delete from cv.volume where cv_volume_id = %s",
            (C5A_VOLUME_VOLSIDE,),
        )
    db.commit()
    _c5a_fixture_assert_absent(db)


def test_c5a_the_assigned_vote_rule_and_live_fallback_targets(
    client: httpx.Client, db: psycopg.Connection
) -> None:
    """C5a's done-check: the resolution rule proven with explicit expectations.

    Four synthetic GCD series, none with a direct canonical_series row, read
    through the real API on this scratch. Every expectation below is an
    explicit constant — a link or a NULL — never a copy of the app CTE:

    - MIXED votes (one assigned, one NULL assignment, one issue with no
      canonical_issue row) resolve to the one assigned series: NULL and missing
      abstain, they are not votes for "no series".
    - VOLSIDE resolves to a target live only in cv.volume — the either-side
      rule's other half, which Lex's catalogue-only 773 does not exercise.
    - CONFLICT (two assigned series, both targets live) stays unlinked: the
      conflict, not deadness, is what withholds the link.
    - DEAD (resolved target in neither cv.catalog_volume nor cv.volume) stays
      unlinked: a canonical_series row alone is not proof of a live route.

    The cover assertions are C5a's D85 additions: an unresolved group has
    cv_volume_id NULL and cover_url NULL; a resolved, linked group whose target
    has no cover anywhere in the chain has cv_volume_id set and cover_url NULL.
    """
    _c5a_fixture_assert_absent(db)
    try:
        # C5a: the create sits inside the guard, so a partway failure still
        # cleans up exactly what landed.
        _c5a_fixture_create(db)
        payload = client.get(
            f"/characters/{C5_LEX}/volumes", params={"scope": "all"}
        ).json()
        groups = {group["series_id"]: group for group in payload["groups"]}

        # The dead target is dead in both tables — the precondition of case 4.
        with db.cursor() as cur:
            cur.execute(
                "select count(*) from cv.catalog_volume where cv_volume_id = %s",
                (C5A_VOLUME_DEAD,),
            )
            assert cur.fetchone()[0] == 0
            cur.execute(
                "select count(*) from cv.volume where cv_volume_id = %s",
                (C5A_VOLUME_DEAD,),
            )
            assert cur.fetchone()[0] == 0

        # 1. Mixed votes: the one assigned vote wins; the NULL assignment and
        # the issue with no canonical_issue row abstain. All three issues still
        # appear as rows — abstention is about the vote, not the appearance.
        mixed = groups.get(C5A_SERIES_MIXED)
        assert mixed is not None, "the mixed-votes group is missing"
        assert mixed["name"] == "C5a Mixed Votes"
        assert mixed["year"] == 2091
        assert mixed["issue_count"] == 3
        assert mixed["cv_volume_id"] == C5A_VOLUME_CATALOG, (
            f"the assigned vote should resolve to {C5A_VOLUME_CATALOG},"
            f" not {mixed['cv_volume_id']}"
        )
        # Resolved and linked, but no cover anywhere in the chain (D85).
        assert mixed["cover_url"] is None
        assert client.get(f"/volumes/{C5A_VOLUME_CATALOG}").status_code == 200

        # 2. A target live only in cv.volume resolves and loads through the route.
        volside = groups.get(C5A_SERIES_VOLSIDE)
        assert volside is not None, "the volume-side group is missing"
        assert volside["cv_volume_id"] == C5A_VOLUME_VOLSIDE, (
            f"the cv.volume-side target should link, not {volside['cv_volume_id']}"
        )
        assert volside["cover_url"] is None
        assert client.get(f"/volumes/{C5A_VOLUME_VOLSIDE}").status_code == 200

        # 3. Conflicting assigned series stay unlinked — even though both
        # targets are live and load through the route.
        conflict = groups.get(C5A_SERIES_CONFLICT)
        assert conflict is not None, "the conflict group is missing"
        assert conflict["cv_volume_id"] is None, (
            f"a conflict gained the link {conflict['cv_volume_id']}"
        )
        assert conflict["cover_url"] is None
        assert client.get(f"/volumes/{C5A_VOLUME_CONFLICT_A}").status_code == 200
        assert client.get(f"/volumes/{C5A_VOLUME_CONFLICT_B}").status_code == 200

        # 4. A resolved target in neither table stays unlinked: the fallback
        # emits no link whose volume the route cannot load (and the route
        # indeed does not know it).
        dead = groups.get(C5A_SERIES_DEAD)
        assert dead is not None, "the dead-target group is missing"
        assert dead["cv_volume_id"] is None, (
            f"a dead target gained the link {dead['cv_volume_id']}"
        )
        assert dead["cover_url"] is None
        assert client.get(f"/volumes/{C5A_VOLUME_DEAD}").status_code == 404
    finally:
        _c5a_fixture_remove(db)
