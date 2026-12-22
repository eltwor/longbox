"""D21 done-check: a book's kind can be changed in place, and the badge follows."""

from __future__ import annotations

import os
from collections.abc import Iterator

import httpx
import psycopg
import pytest
from user_state import Snapshot, Touched, load, problems, restore

from support import jsdom, token as _token

SECRET = "d21-edition-kind-secret"

#: The owner's own case: "Batman: The Court of Owls Saga: DC Compact Comics Edition",
#: a 6-issue collection whose title says nothing and whose size says trade.
COMPACT_ID = 7469
COMPACT_TITLE = "Batman: The Court of Owls Saga: DC Compact Comics Edition"
COMPACT_SEARCH = "Court of Owls Saga"

#: D38: the word the owner wanted and the eight never had.
OWN_WORD = "Compact"

#: The eight words, in the order the picker offers them (migration 0024's derivation,
#: kept by D38 as the suggestion base rather than as the table's limit).
KIND_WORDS = (
    "single",
    "trade",
    "omnibus",
    "compendium",
    "hardcover",
    "paperback",
    "squarebound",
    "stapled",
)

TABLES = ("edition_kind_override", "user_edition_owned")


SERVER_SECRET = SECRET


@pytest.fixture(scope="module")
def client(server: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=server, timeout=120.0) as http:
        response = http.post("/session", json={"secret": SECRET})
        assert response.status_code == 200, response.text
        assert _token(http), "the session response set no token"
        assert http.get("/editions/kinds").status_code == 200
        yield http


@pytest.fixture(scope="module", autouse=True)
def restore_user_state(db: psycopg.Connection) -> Iterator[Touched]:
    """Put back the rows these tests wrote, and nothing else (D42)."""
    snapshots: dict[str, Snapshot] = {table: load(db, table) for table in TABLES}
    touched = Touched(TABLES)
    with db.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        log_mark = cur.fetchone()[0]
        cur.execute("select count(*) from canonical_edition")
        editions_before = cur.fetchone()[0]
        # What this book is, in ComicVine's ids: an enrich of it would name them.
        cur.execute(
            "select distinct ci.cv_issue_id, cs.cv_volume_id"
            " from edition_issue ei"
            " join canonical_issue ci on ci.id = ei.canonical_issue_id"
            " left join canonical_series cs on cs.id = ci.canonical_series_id"
            " where ei.canonical_edition_id = %s",
            (COMPACT_ID,),
        )
        watched = {str(value) for row in cur.fetchall() for value in row if value}
    yield touched
    restore(db, snapshots, touched)
    with db.cursor() as cur:
        # The log is marked, not counted: the owner's own --live runs move the count,
        # so the question is whether anything new names this book, not whether the
        # table grew.
        cur.execute("select endpoint from cv.request_log where id > %s", (log_mark,))
        added = [row[0] for row in cur.fetchall()]
        cur.execute("select count(*) from canonical_edition")
        assert cur.fetchone()[0] == editions_before, "a relabel created or lost a book"
    scoped = [endpoint for endpoint in added if "issue/" in endpoint or "volume/" in endpoint]
    offenders = [e for e in scoped if any(value in e for value in watched)]
    assert not offenders, f"the kind write asked ComicVine about this book: {offenders}"
    assert problems(db, snapshots, touched) == [], "the rows these tests wrote are not back"


def touch_book(touched: Touched) -> None:
    """The two rows a relabel can write: the override, and the Own flag beside it."""
    touched.add("edition_kind_override", COMPACT_ID)
    touched.add("user_edition_owned", COMPACT_ID)


def _kind(client: httpx.Client, edition_id: int) -> dict:
    response = client.get(f"/editions/{edition_id}/kind")
    assert response.status_code == 200, response.text
    return response.json()


def _browse_label(client: httpx.Client, edition_id: int) -> str | None:
    response = client.get(
        "/editions",
        params={"q": COMPACT_SEARCH, "collection": "only", "page_size": 100},
    )
    assert response.status_code == 200, response.text
    for item in response.json()["items"]:
        if item["canonical_edition_id"] == edition_id:
            return item["kind_label"]
    return None


def _override_rows(db: psycopg.Connection) -> list[tuple]:
    with db.cursor() as cur:
        cur.execute(
            "select canonical_edition_id, kind from edition_kind_override"
            " where canonical_edition_id = %s",
            (COMPACT_ID,),
        )
        return cur.fetchall()


def test_the_book_starts_on_its_derived_word(client: httpx.Client, db: psycopg.Connection) -> None:
    """The owner's case, before anybody argues with it: a compact edition is a trade."""
    assert _override_rows(db) == []
    state = _kind(client, COMPACT_ID)
    assert state["kind"] == "trade"
    assert state["kind_label"] == "Trade"
    assert state["kind_override"] is None
    assert _browse_label(client, COMPACT_ID) == "Trade"
    contents = client.get(f"/editions/{COMPACT_ID}/contents").json()
    assert contents["kind_word"] == "trade"
    assert contents["kind_override"] is None


def test_relabelling_writes_one_row_and_every_surface_follows(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """The claim: same book, new word, and the view answers it without a rebuild."""
    touch_book(restore_user_state)
    written = client.put(f"/editions/{COMPACT_ID}/kind", json={"kind": "omnibus"})
    assert written.status_code == 200, written.text
    assert written.json() == {
        "canonical_edition_id": COMPACT_ID,
        "kind": "omnibus",
        "kind_label": "Omnibus",
        "kind_override": "omnibus",
    }
    # The write is one row, in the table D12 already made, and nothing else.
    assert _override_rows(db) == [(COMPACT_ID, "omnibus")]

    # Every reader of v_edition says the new word: the kind route, the pane, Browse.
    assert _kind(client, COMPACT_ID)["kind_label"] == "Omnibus"
    contents = client.get(f"/editions/{COMPACT_ID}/contents").json()
    assert contents["kind_label"] == "Omnibus"
    assert contents["kind_override"] == "omnibus"
    # ... and it is still the same book: same title, same issues, same row.
    assert contents["display_title"].startswith("Batman: The Court of Owls Saga")
    assert contents["issue_count"] > 0
    assert _browse_label(client, COMPACT_ID) == "Omnibus"

    # A second word replaces the first rather than adding a row.
    again = client.put(f"/editions/{COMPACT_ID}/kind", json={"kind": "Compendium"})
    assert again.status_code == 200, again.text
    assert again.json()["kind_label"] == "Compendium"
    assert _override_rows(db) == [(COMPACT_ID, "compendium")]

    # Clearing hands the book back to its own data, and the row is gone.
    cleared = client.put(f"/editions/{COMPACT_ID}/kind", json={"kind": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["kind"] == "trade"
    assert cleared.json()["kind_label"] == "Trade"
    assert cleared.json()["kind_override"] is None
    assert _override_rows(db) == []
    assert _browse_label(client, COMPACT_ID) == "Trade"
    assert client.get(f"/editions/{COMPACT_ID}/contents").json()["kind_label"] == "Trade"

    # A blank string is the same request as null, not a third state.
    blank = client.put(f"/editions/{COMPACT_ID}/kind", json={"kind": "  "})
    assert blank.status_code == 200, blank.text
    assert blank.json()["kind_override"] is None
    assert _override_rows(db) == []


def test_a_word_none_of_the_eight_names_is_a_kind(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """D38: the owner's word is the kind. "Compact" is one, and every reader says so."""
    touch_book(restore_user_state)
    written = client.put(f"/editions/{COMPACT_ID}/kind", json={"kind": OWN_WORD})
    assert written.status_code == 200, written.text
    payload = written.json()
    # Stored the way the column holds it — trimmed, lowercased — and printed as a name.
    assert payload["kind"] == "compact"
    assert payload["kind_label"] == "Compact"
    assert payload["kind_override"] == "compact"
    assert _override_rows(db) == [(COMPACT_ID, "compact")]

    # The badge on the row, in the pane and in Browse is the same word.
    assert _kind(client, COMPACT_ID)["kind_label"] == "Compact"
    contents = client.get(f"/editions/{COMPACT_ID}/contents").json()
    assert contents["kind_label"] == "Compact"
    assert contents["kind_word"] == "compact"
    assert contents["kind_override"] == "compact"
    assert _browse_label(client, COMPACT_ID) == "Compact"

    # It joins the suggestions, so the next form offers it instead of a typo.
    assert "compact" in client.get("/editions/kinds").json()["kinds"]

    # Whitespace and case are spelling, not a different word: one row, one spelling.
    again = client.put(f"/editions/{COMPACT_ID}/kind", json={"kind": "  CoMPaCt  "})
    assert again.status_code == 200, again.text
    assert again.json()["kind"] == "compact"
    assert _override_rows(db) == [(COMPACT_ID, "compact")]

    cleared = client.put(f"/editions/{COMPACT_ID}/kind", json={"kind": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["kind_label"] == "Trade"
    assert _override_rows(db) == []
    # The word outlives the override that introduced it only while it is in use.
    assert "compact" not in client.get("/editions/kinds").json()["kinds"]


def test_a_word_longer_than_the_column_is_answered_with_a_sentence(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """The one 422 left: a sentence, not a word. 40 characters is the column's limit."""
    touch_book(restore_user_state)
    too_long = "c" * 41
    refused = client.put(f"/editions/{COMPACT_ID}/kind", json={"kind": too_long})
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert "40" in detail, detail
    assert _override_rows(db) == [], "a refused word still wrote a row"
    assert _kind(client, COMPACT_ID)["kind_label"] == "Trade"

    # Exactly at the limit is a word, so the boundary is the column's, not a guess.
    longest = "c" * 40
    accepted = client.put(f"/editions/{COMPACT_ID}/kind", json={"kind": longest})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["kind"] == longest
    assert _override_rows(db) == [(COMPACT_ID, longest)]
    assert client.put(f"/editions/{COMPACT_ID}/kind", json={"kind": None}).status_code == 200


def test_an_unknown_book_is_a_404(client: httpx.Client) -> None:
    missing = 999_999_999
    assert client.get(f"/editions/{missing}/kind").status_code == 404
    assert client.put(f"/editions/{missing}/kind", json={"kind": "trade"}).status_code == 404


def test_a_write_without_the_token_is_a_401_and_writes_nothing(
    server: str, db: psycopg.Connection
) -> None:
    """M27: the gate covers the new write like every other one."""
    assert (
        httpx.put(f"{server}/editions/{COMPACT_ID}/kind", json={"kind": "omnibus"}, timeout=30.0)
        .status_code
        == 401
    )
    assert httpx.get(f"{server}/editions/{COMPACT_ID}/kind", timeout=30.0).status_code == 401
    assert httpx.get(f"{server}/editions/kinds", timeout=30.0).status_code == 401
    assert _override_rows(db) == [], "a refused request wrote a row"


def test_the_suggestions_are_the_words_this_library_uses(
    client: httpx.Client, db: psycopg.Connection, restore_user_state: Touched
) -> None:
    """The select's answer: the words in the table, the eight first, then the rest."""
    touch_book(restore_user_state)
    written = client.put(f"/editions/{COMPACT_ID}/kind", json={"kind": OWN_WORD})
    assert written.status_code == 200, written.text
    try:
        kinds = client.get("/editions/kinds").json()["kinds"]
        with db.cursor() as cur:
            cur.execute("select distinct kind from v_edition")
            derived = {row[0] for row in cur.fetchall()}
            cur.execute("select distinct kind from edition_kind_override")
            overridden = {row[0] for row in cur.fetchall()}
            cur.execute(
                "select distinct btrim(lower(format)) from user_edition"
                " where btrim(coalesce(format, '')) <> ''"
            )
            typed = {row[0] for row in cur.fetchall()}
        present = {word for word in derived | overridden | typed if word}
        assert set(kinds) == present, "a kind in use is not offered"
        # The eight first, in the vocabulary's own order...
        eight = [word for word in KIND_WORDS if word in present]
        assert kinds[: len(eight)] == eight
        # ... then the owner's words, alphabetically, and "compact" is one of them now.
        assert kinds[len(eight) :] == sorted(present - set(KIND_WORDS))
        assert "compact" in kinds[len(eight) :], kinds
        assert len(kinds) == len(set(kinds)), "a word is offered twice"
    finally:
        client.put(f"/editions/{COMPACT_ID}/kind", json={"kind": None})


def test_the_page_relabels_a_book_in_place(
    client: httpx.Client, restore_user_state: Touched
) -> None:
    """jsdom against the same server: picker, badge, Browse row, and the form's list."""
    touch_book(restore_user_state)
    # The Owned panel is where the picker lives, so the book is owned for this run.
    assert client.put(f"/editions/{COMPACT_ID}/owned").status_code == 200
    kinds = client.get("/editions/kinds").json()["kinds"]

    env = os.environ.copy()
    env.update(
        {
            "NODE_ENV": "test",
            "LONGBOX_API_BASE": str(client.base_url).rstrip("/"),
            "LONGBOX_TEST_TOKEN": _token(client),
            "LONGBOX_TEST_EDITION": str(COMPACT_ID),
            "LONGBOX_TEST_EDITION_TITLE": COMPACT_TITLE,
            "LONGBOX_TEST_SEARCH": COMPACT_SEARCH,
            "LONGBOX_TEST_KINDS": ",".join(kinds),
        }
    )
    result = jsdom("src/edition_kind_edit.test.tsx", env=env, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr
