"""D47 done-check: a person's portrait has the owner's word in front of the chain."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from typing import Any

import httpx
import psycopg
import pytest

from tests.user_state import restoring

from support import jsdom

SECRET = "d47-character-cover-secret"

#: A GCD row C1 folded into Bruce Wayne — Batman is the person D46's finding is about,
#: so the family half is mounted on him.
BATMAN_GCD = 7414
UNKNOWN = 999_999_999

CUSTOM = "https://example.invalid/d47-portrait.jpg"
OTHER = "https://example.invalid/d47-other-portrait.jpg"

#: The one table this module writes. `user_state.restoring` puts back exactly the rows
#: the tests name, so a concurrent write by anyone else is never addressed.
TOUCHED = ("character_cover",)


# --- the chain, stated independently of the module -----------------------------

#: How many shelf issues one persona appears in; the view has already folded each
#: persona into its person, which is why this counts the persona's own rows.
SHELF_OF_PERSONA = """
    (select count(*) from character_issue ci
      where ci.canonical_character_id = p.id
        and exists (select 1 from issue_crosswalk ic
                     where ic.gcd_issue_id = ci.gcd_issue_id
                       and ic.orphaned_at is null))
"""

FAMILY_SQL = f"""
select p.id, p.name, c2.image_url, {SHELF_OF_PERSONA} as shelf_issues
from character_member m
join canonical_character p on p.gcd_character_id = m.gcd_character_id
join cv.character c2 on c2.cv_character_id = p.cv_character_id
where m.canonical_id = %s
  and c2.image_url is not null
order by shelf_issues desc, p.id
"""


def family(db: psycopg.Connection, person: int) -> list[tuple[int, str, str, int]]:
    """Every imaged persona of this person, best first by D46's rule."""
    with db.cursor() as cur:
        cur.execute(FAMILY_SQL, (person,))
        return [(row[0], row[1], row[2], int(row[3])) for row in cur.fetchall()]


def own_image(db: psycopg.Connection, person: int) -> str | None:
    with db.cursor() as cur:
        cur.execute(
            "select c.image_url from canonical_character cc"
            " left join cv.character c on c.cv_character_id = cc.cv_character_id"
            " where cc.id = %s",
            (person,),
        )
        row = cur.fetchone()
    return None if row is None else row[0]


def override(db: psycopg.Connection, person: int) -> str | None:
    """The owner's row, if there is one. Read here, not asked of the endpoint."""
    with db.cursor() as cur:
        cur.execute(
            "select cover_url from character_cover where canonical_character_id = %s",
            (person,),
        )
        row = cur.fetchone()
    return None if row is None else str(row[0])


def chain(db: psycopg.Connection, person: int) -> str | None:
    """What the payload must say while no override exists: own, then family, then none."""
    own = own_image(db, person)
    if own:
        return own
    imaged = family(db, person)
    return imaged[0][2] if imaged else None


def person_of_gcd(db: psycopg.Connection, gcd_character_id: int) -> int:
    """The survivor whose family holds this GCD row (the row itself, if nobody merged)."""
    with db.cursor() as cur:
        cur.execute(
            "select cc.id from canonical_character cc where cc.gcd_character_id = %s",
            (gcd_character_id,),
        )
        row = cur.fetchone()
        assert row is not None, f"no canonical character holds GCD {gcd_character_id}"
        own = int(row[0])
        cur.execute(
            "select canonical_id from character_member where gcd_character_id = %s",
            (gcd_character_id,),
        )
        member = cur.fetchone()
    return int(member[0]) if member is not None else own


def pick_own_person(db: psycopg.Connection) -> int:
    """A person whose own image exists — the middle term the override has to beat."""
    with db.cursor() as cur:
        cur.execute(
            "select cc.id from canonical_character cc"
            " join cv.character own on own.cv_character_id = cc.cv_character_id"
            " where own.image_url is not null"
        )
        candidates = [int(row[0]) for row in cur.fetchall()]
    for person in candidates:
        own = own_image(db, person)
        imaged = family(db, person)
        if own and imaged and imaged[0][2] != own:
            # The family would answer differently, so this person can tell the two
            # terms of the chain apart.
            return person
    raise AssertionError("no person has an own image the family would outrank")


def pick_monogram_person(db: psycopg.Connection) -> int:
    """A person with no own image and no imaged persona: the monogram case."""
    with db.cursor() as cur:
        cur.execute(
            "select cc.id"
            " from canonical_character cc"
            " left join cv.character own on own.cv_character_id = cc.cv_character_id"
            " where own.image_url is null"
            "   and exists (select 1 from v_character_issue vi"
            "                where vi.canonical_id = cc.id and vi.read)"
            "   and not exists ("
            "       select 1 from character_member m"
            "       join canonical_character p on p.gcd_character_id = m.gcd_character_id"
            "       join cv.character c2 on c2.cv_character_id = p.cv_character_id"
            "       where m.canonical_id = cc.id and c2.image_url is not null)"
            " order by (select count(*) from v_character_issue vi"
            "            where vi.canonical_id = cc.id and vi.read) desc"
            " limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "no read person is without a portrait"
    return int(row[0])


def top_read_person(db: psycopg.Connection) -> int:
    """The most-read character: the first card of the grid, so the list half is one row."""
    with db.cursor() as cur:
        cur.execute(
            "select vi.canonical_id from v_character_issue vi"
            " where vi.read group by vi.canonical_id"
            " order by count(*) desc, vi.canonical_id limit 1"
        )
        return int(cur.fetchone()[0])


def request_log_mark(db: psycopg.Connection) -> tuple[int, int]:
    with db.cursor() as cur:
        cur.execute("select count(*), coalesce(max(id), 0) from cv.request_log")
        count, newest = cur.fetchone()
    return int(count), int(newest)


# --- the server ---------------------------------------------------------------


SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": None}


@pytest.fixture(scope="module")
def people(db: psycopg.Connection) -> dict[str, int]:
    """The four people this module is about, chosen from the live tables."""
    return {
        "family": person_of_gcd(db, BATMAN_GCD),
        "own": pick_own_person(db),
        "monogram": pick_monogram_person(db),
        "top": top_read_person(db),
    }


@pytest.fixture(scope="module", autouse=True)
def restored(db: psycopg.Connection, people: dict[str, int]) -> Iterator[None]:
    """Put back only the `character_cover` rows these tests write (D42's rule)."""
    with restoring(db, TOUCHED) as touched:
        for person in people.values():
            touched.add("character_cover", person)
        yield


def detail(client: httpx.Client, person: int) -> dict[str, Any]:
    response = client.get(f"/characters/{person}")
    assert response.status_code == 200, response.text
    return response.json()


def most_read_entry(client: httpx.Client, person: int) -> dict[str, Any] | None:
    response = client.get("/characters/most-read", params={"limit": 100})
    assert response.status_code == 200, response.text
    return next(
        (
            item
            for item in response.json()["items"]
            if item["canonical_character_id"] == person
        ),
        None,
    )


# --- the read half ------------------------------------------------------------


def test_the_premise_is_a_character_with_no_override(
    client: httpx.Client, db: psycopg.Connection, people: dict[str, int]
) -> None:
    """While no `character_cover` row exists, the endpoint says so for every one."""
    for person in people.values():
        assert override(db, person) is None, "a fixture person already has an override"
        state = client.get(f"/characters/{person}/cover").json()
        assert state == {
            "canonical_character_id": person,
            "cover_url": None,
            "source": "none",
        }


def test_the_chain_under_the_override_is_d46s(
    client: httpx.Client, db: psycopg.Connection, people: dict[str, int]
) -> None:
    """Own image, then the family's best, then nothing — the terms the override precedes."""
    own_person = people["own"]
    assert own_image(db, own_person) is not None
    assert family(db, own_person)[0][2] != own_image(db, own_person)
    assert detail(client, own_person)["cover_url"] == own_image(db, own_person), (
        "an own image still outranks the family"
    )

    family_person = people["family"]
    assert own_image(db, family_person) is None, "Bruce Wayne has a row of his own now"
    assert detail(client, family_person)["cover_url"] == family(db, family_person)[0][2]

    monogram_person = people["monogram"]
    assert family(db, monogram_person) == []
    assert detail(client, monogram_person)["cover_url"] is None


def test_the_most_read_list_carries_the_same_chain(
    client: httpx.Client, db: psycopg.Connection, people: dict[str, int]
) -> None:
    """The card and the page answer with one query, so they cannot disagree."""
    top = people["top"]
    item = most_read_entry(client, top)
    assert item is not None, "the most-read character is not on the first page of its grid"
    assert item["cover_url"] == chain(db, top)
    assert item["cover_url"] == detail(client, top)["cover_url"]


# --- the write half -----------------------------------------------------------


def test_the_write_sets_clears_and_refuses(
    client: httpx.Client, db: psycopg.Connection, server: str, people: dict[str, int]
) -> None:
    """D18's rules on the third table: 401, 404, 422, set, read back, clear."""
    spent = request_log_mark(db)
    own_person = people["own"]
    path = f"/characters/{own_person}/cover"

    # The gate is live on both routes: no cookie, no read and no write.
    assert httpx.get(f"{server}{path}", timeout=30.0).status_code == 401
    assert (
        httpx.put(f"{server}{path}", json={"cover_url": CUSTOM}, timeout=30.0).status_code
        == 401
    )

    # A person who does not exist is a 404, and a page address is a 422 with a sentence.
    assert client.get(f"/characters/{UNKNOWN}/cover").status_code == 404
    assert (
        client.put(f"/characters/{UNKNOWN}/cover", json={"cover_url": CUSTOM}).status_code
        == 404
    )
    bad = client.put(path, json={"cover_url": "example.invalid/nope.jpg"})
    assert bad.status_code == 422
    assert "http:// or https://" in bad.json()["detail"]
    assert client.put(path, json={"cover_url": "https://" + "a" * 2100}).status_code == 422

    # The owner's word is the chain's first term, on the page and in the grid.
    stored = client.put(path, json={"cover_url": CUSTOM})
    assert stored.status_code == 200, stored.text
    assert stored.json() == {
        "canonical_character_id": own_person,
        "cover_url": CUSTOM,
        "source": "custom",
    }
    assert override(db, own_person) == CUSTOM
    assert detail(client, own_person)["cover_url"] == CUSTOM
    item = most_read_entry(client, own_person)
    if item is not None:
        assert item["cover_url"] == CUSTOM

    # Re-setting keeps the one row and moves it.
    again = client.put(path, json={"cover_url": OTHER})
    assert again.status_code == 200
    with db.cursor() as cur:
        cur.execute(
            "select count(*), min(cover_url) from character_cover"
            " where canonical_character_id = %s",
            (own_person,),
        )
        assert cur.fetchone() == (1, OTHER)

    # Clear deletes the row and hands the person back to their own image, not to the
    # family's — the middle term is still there behind it.
    cleared = client.put(path, json={"cover_url": None})
    assert cleared.status_code == 200
    assert cleared.json() == {
        "canonical_character_id": own_person,
        "cover_url": None,
        "source": "none",
    }
    assert override(db, own_person) is None, "clearing deletes the row, not nulls it"
    assert detail(client, own_person)["cover_url"] == own_image(db, own_person)
    # A blank is the same instruction as a null.
    assert client.put(path, json={"cover_url": CUSTOM}).status_code == 200
    assert client.put(path, json={"cover_url": "  "}).status_code == 200
    assert override(db, own_person) is None
    assert request_log_mark(db) == spent, "setting a portrait costs no source call"


def test_a_person_with_no_portrait_can_be_given_one_by_hand(
    client: httpx.Client, db: psycopg.Connection, people: dict[str, int]
) -> None:
    """The monogram case: the override is the only way this page can have a picture."""
    person = people["monogram"]
    assert detail(client, person)["cover_url"] is None
    assert client.put(f"/characters/{person}/cover", json={"cover_url": CUSTOM}).status_code == 200
    assert detail(client, person)["cover_url"] == CUSTOM
    item = most_read_entry(client, person)
    if item is not None:
        assert item["cover_url"] == CUSTOM
    assert client.put(f"/characters/{person}/cover", json={"cover_url": None}).status_code == 200
    assert detail(client, person)["cover_url"] is None
    assert override(db, person) is None


def test_the_override_beats_the_familys_best_portrait(
    client: httpx.Client, db: psycopg.Connection, people: dict[str, int]
) -> None:
    """Bruce Wayne: imaged by his personas, and still the owner's picture on his page."""
    person = people["family"]
    fallback = family(db, person)[0][2]
    assert client.put(f"/characters/{person}/cover", json={"cover_url": CUSTOM}).status_code == 200
    assert detail(client, person)["cover_url"] == CUSTOM
    assert CUSTOM != fallback
    # The grid's card for the same person, which is the list half of the chain. This is
    # the most-read character, so its presence is pinned rather than hoped for.
    card = most_read_entry(client, person)
    assert card is not None, "the most-read character left its own grid"
    assert card["cover_url"] == CUSTOM
    assert client.put(f"/characters/{person}/cover", json={"cover_url": None}).status_code == 200
    assert detail(client, person)["cover_url"] == fallback, "the family is still behind it"
    card = most_read_entry(client, person)
    assert card is not None
    assert card["cover_url"] == fallback, "the card hands the portrait back too"


# --- the page half ------------------------------------------------------------


def test_the_page_carries_the_editors_write(
    client: httpx.Client, db: psycopg.Connection, people: dict[str, int]
) -> None:
    """The real CharacterPage in jsdom against this server: portrait, Save, Clear."""
    before = request_log_mark(db)

    token = ""
    for cookie in client.cookies.jar:
        if cookie.name == "longbox_session":
            token = str(cookie.value)
    assert token, "the session response set no token"

    family_person = people["family"]
    monogram_person = people["monogram"]

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": token,
            "LONGBOX_TEST_CHARACTER": str(family_person),
            "LONGBOX_TEST_CHARACTER_NAME": detail(client, family_person)["name"],
            "LONGBOX_TEST_FALLBACK": family(db, family_person)[0][2],
            "LONGBOX_TEST_MONOGRAM_CHARACTER": str(monogram_person),
            "LONGBOX_TEST_MONOGRAM_NAME": detail(client, monogram_person)["name"],
            "LONGBOX_TEST_CUSTOM": CUSTOM,
        }
    )
    result = jsdom("src/character_covers.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr

    # What the page asked for while it ran: not one ComicVine route.
    asked: list[str] = []
    for line in result.stdout.splitlines():
        if "REQUESTS" in line:
            print(line.strip())
            asked = json.loads(line.split("REQUESTS", 1)[1].strip())
    assert asked, "the page recorded no requests at all"
    forbidden = ("/enrich", "/fetch", "/deep-fetch", "/refresh", "/deep-fetch")
    assert not [
        url for url in asked if any(url.endswith(path) or path in url for path in forbidden)
    ], asked

    # The page's last act was Clear: no row, and the family's portrait is back.
    assert override(db, family_person) is None
    assert detail(client, family_person)["cover_url"] == family(db, family_person)[0][2]
    assert override(db, monogram_person) is None
    assert detail(client, monogram_person)["cover_url"] is None
    # Reading the payloads behind those pages spent nothing; the run above proves the
    # rest of the file left every other table exactly as it was.
    assert request_log_mark(db) == before
