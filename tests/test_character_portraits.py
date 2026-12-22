"""D46 done-check: a person page borrows the best portrait in its family."""

from __future__ import annotations

import os
from typing import Any

import httpx
import psycopg
import pytest

from support import jsdom

SECRET = "d46-character-portraits-secret"

#: A GCD row that C1 folded into Bruce Wayne — Batman's own filing. Batman is the
#: person D40's finding is about, so the detail half is mounted on him.
BATMAN_GCD = 7414
UNKNOWN = 999_999_999


# --- the rule, stated independently of the module -----------------------------

#: How many shelf issues one persona appears in. The view cannot answer this: it has
#: already folded each persona into its person, which is what C1 is for.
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
    """Every imaged persona of this person, best first by the rule under test."""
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


def person_of_gcd(db: psycopg.Connection, gcd_character_id: int) -> int:
    """The survivor whose family holds this GCD row (the row itself, if nobody merged)."""
    with db.cursor() as cur:
        cur.execute(
            "select cc.id from canonical_character cc"
            " where cc.gcd_character_id = %s",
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


def pick_ordering_person(db: psycopg.Connection) -> int:
    """A person whose family portrait is decided by appearances, not by id."""
    with db.cursor() as cur:
        cur.execute(
            "select distinct m.canonical_id"
            " from character_member m"
            " join canonical_character p on p.gcd_character_id = m.gcd_character_id"
            " join cv.character c2 on c2.cv_character_id = p.cv_character_id"
            " where c2.image_url is not null"
        )
        candidates = [int(row[0]) for row in cur.fetchall()]
    for person in candidates:
        if own_image(db, person) is not None:
            continue
        imaged = family(db, person)
        if len(imaged) < 2:
            continue
        # The rule's winner (appearances, then id) must differ from the id-only winner,
        # or this person cannot tell the two orderings apart.
        if imaged[0][0] != min(member[0] for member in imaged):
            return person
    raise AssertionError(
        "no person has two imaged personas where appearances and id disagree; "
        "the ordering pin cannot be stated on this data"
    )


def pick_own_image_person(db: psycopg.Connection) -> int:
    """A person whose own image exists and differs from the family's best."""
    with db.cursor() as cur:
        cur.execute(
            "select cc.id from canonical_character cc"
            " join cv.character own on own.cv_character_id = cc.cv_character_id"
            " where own.image_url is not null"
            "   and exists (select 1 from character_member m"
            "                where m.canonical_id = cc.id)"
        )
        candidates = [int(row[0]) for row in cur.fetchall()]
    for person in candidates:
        own = own_image(db, person)
        imaged = family(db, person)
        if own and imaged and imaged[0][2] != own:
            return person
    raise AssertionError("no person has an own image that a persona would outrank")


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
    """The most-read character: the first card on the landing, so the list half is one row."""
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


SERVER_SECRET = SECRET
SERVER_ENV = {"COMICVINE_API_KEY": None}


@pytest.fixture(scope="module")
def people(db: psycopg.Connection) -> dict[str, int]:
    """The four people this module is about, chosen from the live tables."""
    batman = person_of_gcd(db, BATMAN_GCD)
    return {
        "batman": batman,
        "ordering": pick_ordering_person(db),
        "own": pick_own_image_person(db),
        "monogram": pick_monogram_person(db),
        "top": top_read_person(db),
    }


def detail(client: httpx.Client, person: int) -> dict[str, Any]:
    response = client.get(f"/characters/{person}")
    assert response.status_code == 200, response.text
    return response.json()


def test_the_ordering_rule_is_the_one_being_pinned(
    db: psycopg.Connection, people: dict[str, int]
) -> None:
    """The fixture can tell the rule apart from plain id order."""
    person = people["ordering"]
    imaged = family(db, person)
    assert len(imaged) >= 2, imaged
    assert own_image(db, person) is None
    winner, runner_up = imaged[0], imaged[1]
    # The winner is not the lowest id — appearances decided it.
    assert winner[0] != min(member[0] for member in imaged)
    assert winner[3] > runner_up[3], (winner, runner_up)


def test_the_person_page_borrows_the_familys_best_portrait(
    client: httpx.Client, db: psycopg.Connection, people: dict[str, int]
) -> None:
    person = people["batman"]
    assert own_image(db, person) is None, "Bruce Wayne has a ComicVine row of his own now"
    imaged = family(db, person)
    assert imaged, "no persona of this person is imaged"
    payload = detail(client, person)
    assert payload["cv_character_id"] is None
    assert payload["cover_url"] == imaged[0][2]
    # Not one of the others: the fallback picks, it does not list.
    assert payload["cover_url"] not in {member[2] for member in imaged[1:]}

    # And the rule, on the person chosen because id order would answer differently.
    chosen = people["ordering"]
    expected = family(db, chosen)[0][2]
    assert detail(client, chosen)["cover_url"] == expected


def test_an_own_image_is_never_replaced_by_a_personas(
    client: httpx.Client, db: psycopg.Connection, people: dict[str, int]
) -> None:
    person = people["own"]
    own = own_image(db, person)
    assert own is not None
    assert family(db, person)[0][2] != own, "the family has a different picture"
    assert detail(client, person)["cover_url"] == own


def test_a_person_with_no_imaged_persona_stays_on_the_monogram(
    client: httpx.Client, db: psycopg.Connection, people: dict[str, int]
) -> None:
    person = people["monogram"]
    assert family(db, person) == []
    assert detail(client, person)["cover_url"] is None


def test_the_most_read_list_carries_the_same_fallback(
    client: httpx.Client, db: psycopg.Connection, people: dict[str, int]
) -> None:
    """The card and the page agree, because both read the same chain."""
    response = client.get("/characters/most-read", params={"limit": 50})
    assert response.status_code == 200, response.text
    items = {item["canonical_character_id"]: item for item in response.json()["items"]}

    top = people["top"]
    assert top in items, "the most-read character is not on the first page of its own grid"
    expected_top = own_image(db, top) or (family(db, top)[0][2] if family(db, top) else None)
    assert items[top]["cover_url"] == expected_top

    # The person with a family portrait that his own row cannot supply.
    person = people["batman"]
    if person in items:
        assert items[person]["cover_url"] == family(db, person)[0][2]

    # A monogram stays a monogram in the list too.
    monogram = people["monogram"]
    if monogram in items:
        assert items[monogram]["cover_url"] is None


def test_reading_a_portrait_spends_nothing(
    client: httpx.Client, db: psycopg.Connection, people: dict[str, int]
) -> None:
    before = request_log_mark(db)
    for person in people.values():
        detail(client, person)
    client.get("/characters/most-read", params={"limit": 24})
    assert request_log_mark(db) == before


def test_the_pages_draw_the_familys_portrait(
    client: httpx.Client, db: psycopg.Connection, people: dict[str, int]
) -> None:
    """The real CharacterPage and the real grid in jsdom, against this server."""
    token = ""
    for cookie in client.cookies.jar:
        if cookie.name == "longbox_session":
            token = str(cookie.value)
    assert token, "the session response set no token"

    family_person = people["batman"]
    family_portrait = family(db, family_person)[0][2]
    monogram_person = people["monogram"]

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": token,
            "LONGBOX_TEST_FAMILY_CHARACTER": str(family_person),
            "LONGBOX_TEST_FAMILY_PORTRAIT": family_portrait,
            "LONGBOX_TEST_FAMILY_NAME": detail(client, family_person)["name"],
            "LONGBOX_TEST_MONOGRAM_CHARACTER": str(monogram_person),
            "LONGBOX_TEST_MONOGRAM_NAME": detail(client, monogram_person)["name"],
        }
    )
    result = jsdom("src/character_portraits.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr
