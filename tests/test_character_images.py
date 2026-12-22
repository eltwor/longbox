"""D40 done-check: the characters get portraits, a hundred to the call."""

from __future__ import annotations

import json
import math
from collections.abc import Iterator
from pathlib import Path

import httpx
import psycopg
import pytest
from longbox.comicvine.character_images import (
    BATCH_SIZE,
    CharacterSource,
    calls_for,
    chunks,
    detail_key,
    list_key,
    main,
    pending,
    plan_targets,
    run_images,
)
from longbox.comicvine.client import ComicVineClient, RecordedListTransport

from tests.user_state import restoring


SECRET = "d40-character-images-secret"

#: The hundred this file empties, so that one batch is one call and the plan is a
#: hundred characters long. Chosen by id rather than by shelf appearances on purpose:
#: the appearance ordering costs a pass over the whole appearance view (minutes on this
#: database) and it is not what this file pins — `plan_targets` is asked for its order
#: below, and the plan is cheap to compute once only these hundred are pending.
FIXTURE_SIZE = BATCH_SIZE

SHELF_SQL = """
select distinct cc.cv_character_id
from canonical_character cc
where cc.cv_character_id is not null
order by cc.cv_character_id
limit %s
"""


def portrait(cv_character_id: int, url: str | None = None) -> dict:
    """One list row, in the fields the call asks for."""
    image = {"super_url": url or f"https://example.invalid/portrait/{cv_character_id}.jpg"}
    return {"id": cv_character_id, "name": f"Character {cv_character_id}", "image": image}


def page(rows: list[dict]) -> dict:
    return {
        "status_code": 1,
        "error": "OK",
        "results": rows,
        "number_of_total_results": len(rows),
    }


def recorded(pages: dict[str, dict]) -> CharacterSource:
    return CharacterSource(ComicVineClient("recorded", transport=RecordedListTransport(pages)))


SERVER_SECRET = SECRET


@pytest.fixture(scope="module")
def shelf(db: psycopg.Connection) -> list[int]:
    """The hundred characters this file empties, so the plan has one batch in it."""
    with db.cursor() as cur:
        cur.execute(SHELF_SQL, (FIXTURE_SIZE,))
        ids = [int(row[0]) for row in cur.fetchall()]
    assert len(ids) == FIXTURE_SIZE, (
        f"the catalogue has only {len(ids)} linked characters, and the batch pin needs"
        f" {FIXTURE_SIZE}"
    )
    return ids


@pytest.fixture(scope="module", autouse=True)
def snapshot(db: psycopg.Connection) -> Iterator[None]:
    """`cv.character` snapshot for reference; teardown puts back the rows named below."""
    with restoring(db, ["cv.character"]) as registry:
        yield registry


@pytest.fixture(autouse=True)
def empty_portraits(
    db: psycopg.Connection, shelf: list[int], snapshot
) -> None:
    """Before each test: these hundred have no portrait, the state D40 found them in."""
    for cv_character_id in shelf:
        snapshot.add("cv.character", cv_character_id)
    with db.cursor() as cur:
        cur.execute(
            "update cv.character set image_url = null"
            " where cv_character_id = any(%s)",
            (shelf,),
        )
    db.commit()


def portraits(db: psycopg.Connection, ids: list[int]) -> dict[int, str | None]:
    with db.cursor() as cur:
        cur.execute(
            "select cv_character_id, image_url from cv.character"
            " where cv_character_id = any(%s)",
            (ids,),
        )
        return {row[0]: row[1] for row in cur.fetchall()}


def linked_characters(db: psycopg.Connection) -> int:
    """How many characters the pull is about: the linked ones with a ComicVine id."""
    with db.cursor() as cur:
        cur.execute(
            "select count(distinct cc.cv_character_id) from canonical_character cc"
            " where cc.cv_character_id is not null"
        )
        return cur.fetchone()[0]


def request_log(db: psycopg.Connection) -> int:
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        return cur.fetchone()[0]


def canonical_of(db: psycopg.Connection, cv_character_id: int) -> int:
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_character where cv_character_id = %s"
            " order by id limit 1",
            (cv_character_id,),
        )
        return cur.fetchone()[0]


def test_the_plan_is_the_hundred_characters_with_no_portrait(
    db: psycopg.Connection, shelf: list[int]
) -> None:
    targets = plan_targets(db)
    ids = [target.cv_character_id for target in targets]
    # The premise, with a sentence: the plan is exactly the set this file emptied, and
    # no other linked character is waiting for a portrait.
    assert sorted(ids) == sorted(shelf), (
        "the plan is not the made state: another linked character has no portrait, so"
        " widen `shelf` or re-check what wrote that row"
    )
    assert len(targets) == pending(db)
    assert len(ids) == len(set(ids)), "a character is planned twice"
    # The ones the owner can see first: shelf appearances descending, then id.
    keys = [(-target.shelf_appearances, target.cv_character_id) for target in targets]
    assert keys == sorted(keys)
    # A hundred characters is one call, and one chunk.
    assert calls_for(len(targets)) == 1 == math.ceil(len(targets) / BATCH_SIZE)
    pieces = chunks(ids)
    assert len(pieces) == 1 and len(pieces[0]) == FIXTURE_SIZE
    # The claim's cost at the size the pull is actually about: the whole catalogue in
    # ~30 calls, not 2,996. The count comes from the live tables, never from here.
    linked = linked_characters(db)
    assert linked > FIXTURE_SIZE
    assert calls_for(linked) == math.ceil(linked / BATCH_SIZE)
    assert calls_for(linked) < linked / 10, "a hundred a call, not one a character"
    catalogue = chunks(list(range(linked)))
    assert len(catalogue) == calls_for(linked)
    assert all(len(piece) == BATCH_SIZE for piece in catalogue[:-1])
    assert 0 < len(catalogue[-1]) <= BATCH_SIZE


def test_the_dry_run_plans_the_calls_and_writes_nothing(
    db: psycopg.Connection, shelf: list[int], capsys: pytest.CaptureFixture[str]
) -> None:
    """`--dry-run` prints the plan and the call count, and stores no portrait."""
    before = request_log(db)
    assert main(["--dry-run"]) == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["event"] == "plan"
    assert payload["batch_size"] == BATCH_SIZE
    assert payload["characters"] == payload["targets"] == pending(db) == FIXTURE_SIZE
    assert payload["calls"] == calls_for(payload["targets"]) == 1
    # The plan's own examples are the most-seen characters, not the lowest ids.
    assert payload["examples"][0]["shelf_appearances"] >= payload["examples"][-1][
        "shelf_appearances"
    ]
    # Nothing was written: the hundred are still the plan, still without portraits.
    assert sorted(target.cv_character_id for target in plan_targets(db)) == sorted(shelf)
    examples = [example["cv_character_id"] for example in payload["examples"]]
    assert all(value is None for value in portraits(db, examples).values()), (
        "a dry run wrote a portrait"
    )
    assert request_log(db) == before, "a dry run spent the real budget"


def test_one_batched_call_fills_a_hundred_characters(
    db: psycopg.Connection,
) -> None:
    """The whole claim in one assertion: 100 characters, 1 call, 0 budget spent."""
    targets = plan_targets(db)
    assert len(targets) == BATCH_SIZE, "the made state is thinner than one batch"
    ids = [target.cv_character_id for target in targets]
    source = recorded({list_key(ids): page([portrait(cv_id) for cv_id in ids])})
    before = request_log(db)
    totals = run_images(db, source, targets)
    assert totals.planned_characters == BATCH_SIZE
    assert totals.planned_calls == 1
    assert totals.calls == 1, "a hundred characters cost more than one call"
    assert totals.filled == BATCH_SIZE and totals.failed == 0
    stored = portraits(db, ids)
    assert all(stored[cv_id] for cv_id in ids), "a character came back empty"
    assert stored[ids[0]].endswith(f"/{ids[0]}.jpg")
    # The query the run actually sent, not the one we hoped it sent.
    assert source.client.transport.requested == [list_key(ids)]
    assert request_log(db) == before, "a replay spent the real budget"
    # And they are out of the next plan — the made state has drained.
    assert plan_targets(db) == []


def test_a_broken_image_is_stored_as_nothing(db: psycopg.Connection) -> None:
    """`img_broken.png` is ComicVine saying "no picture", so the monogram draws."""
    targets = plan_targets(db)[:2]
    ids = [target.cv_character_id for target in targets]
    assert len(ids) == 2, "the made state has no pair to fill"
    broken = "https://comicvine.gamespot.com/a/uploads/scale_small/img_broken.png"
    source = recorded(
        {
            list_key(ids): page(
                [
                    portrait(ids[0], broken),
                    portrait(ids[1]),
                ]
            )
        }
    )
    totals = run_images(db, source, targets)
    assert totals.broken == 1 and totals.filled == 1
    stored = portraits(db, ids)
    assert stored[ids[0]] is None, "a broken image was stored as a picture"
    assert stored[ids[1]].endswith(".jpg")
    # A character with no picture stays in the plan: it is the monogram's case, not a
    # finished one. (The other ninety-eight are still waiting; only these two were run.)
    still = [target.cv_character_id for target in plan_targets(db)]
    assert ids[0] in still and ids[1] not in still


def test_an_id_the_list_omits_is_asked_for_on_its_own_page(
    db: psycopg.Connection,
) -> None:
    """The one fallback: a chunk that came back short costs one detail call."""
    targets = plan_targets(db)[:2]
    ids = [target.cv_character_id for target in targets]
    assert len(ids) == 2, "the made state has no pair to fill"
    fallback = detail_key(ids[1])
    source = recorded(
        {
            list_key(ids): page([portrait(ids[0])]),
            fallback: {"status_code": 1, "error": "OK", "results": portrait(ids[1])},
        }
    )
    totals = run_images(db, source, targets)
    assert totals.calls == 2, "the fallback is one call, not a second plan"
    assert totals.filled == 2 and totals.missing == 0
    assert source.client.transport.requested == [list_key(ids), fallback]
    stored = portraits(db, ids)
    assert all(stored[cv_id] for cv_id in ids)


def test_the_command_fills_two_characters_from_one_recorded_chunk(
    db: psycopg.Connection, tmp_path: Path
) -> None:
    """`--limit 2 --recorded` is one call: the flag caps characters, not calls."""
    targets = plan_targets(db)[:2]
    ids = [target.cv_character_id for target in targets]
    assert len(ids) == 2, "the made state has no pair to fill"
    fixture = tmp_path / "characters.json"
    fixture.write_text(
        json.dumps({"pages": {list_key(ids): page([portrait(cv_id) for cv_id in ids])}}),
        encoding="utf-8",
    )
    before = request_log(db)
    assert main(["--recorded", str(fixture), "--limit", "2"]) == 0
    stored = portraits(db, ids)
    assert all(stored[cv_id] for cv_id in ids), "the command stored nothing"
    assert request_log(db) == before, "a replay spent the real budget"
    # The two characters have left the plan; the rest of the made state has not.
    assert not ({target.cv_character_id for target in plan_targets(db)} & set(ids))


def test_the_api_serves_the_portrait_it_stored(
    db: psycopg.Connection, client: httpx.Client
) -> None:
    """The chain ends where the page starts: the detail payload carries the URL."""
    targets = plan_targets(db)[:1]
    assert targets, "the made state has nobody to picture"
    cv_id = targets[0].cv_character_id
    url = f"https://example.invalid/portrait/{cv_id}.jpg"
    source = recorded({list_key([cv_id]): page([portrait(cv_id, url)])})
    run_images(db, source, targets)
    character = canonical_of(db, cv_id)
    payload = client.get(f"/characters/{character}").json()
    assert payload["cover_url"] == url
    # The pages that read the same column agree with it.
    volumes = client.get(
        f"/characters/{character}/volumes", params={"scope": "shelf"}
    )
    assert volumes.status_code == 200
    # With the portrait gone the payload says so, and the page has its monogram. The
    # column is put back by the snapshot at teardown, not by a blanket delete.
    with db.cursor() as cur:
        cur.execute(
            "update cv.character set image_url = null where cv_character_id = %s",
            (cv_id,),
        )
    db.commit()
    assert client.get(f"/characters/{character}").json()["cover_url"] is None


# ---------------------------------------------------------------------------
# D158: the widened plan, over every cv.character row rather than the linked shelf.
# ---------------------------------------------------------------------------


def unlinked_character(db: psycopg.Connection) -> int:
    """A `cv.character` row no `canonical_character` points at, with no portrait."""
    with db.cursor() as cur:
        cur.execute(
            "select c.cv_character_id from cv.character c"
            " where c.image_url is null"
            "   and not exists ("
            "       select 1 from canonical_character cc"
            "        where cc.cv_character_id = c.cv_character_id)"
            " order by c.cv_character_id limit 1"
        )
        found = cur.fetchone()
    assert found is not None, "the catalogue has no unlinked character to plan"
    return int(found[0])


def test_d158_the_widened_plan_covers_a_row_no_canonical_character_points_at(
    db: psycopg.Connection, shelf: list[int], snapshot
) -> None:
    """`every=True` plans the whole catalogue; the default plans the linked shelf."""
    cv_id = unlinked_character(db)
    snapshot.add("cv.character", cv_id)
    with db.cursor() as cur:
        cur.execute(
            "update cv.character set image_url = null where cv_character_id = %s",
            (cv_id,),
        )
    db.commit()

    # The linked set, measured without the appearance view: `plan_targets` orders by
    # shelf appearances through `v_character_issue`, which is a correlated pass over the
    # whole credit table and minutes long on this database. The membership question does
    # not need it, and this file already pays that cost in the tests above.
    with db.cursor() as cur:
        cur.execute(
            "select distinct cc.cv_character_id from canonical_character cc"
            " join cv.character c on c.cv_character_id = cc.cv_character_id"
            " where c.image_url is null"
        )
        linked = [int(row[0]) for row in cur.fetchall()]
    assert cv_id not in linked, (
        "an unlinked row is in the linked plan — either the row gained a canonical"
        " character or the plan stopped being the linked shelf"
    )

    every = plan_targets(db, every=True)
    ids = [target.cv_character_id for target in every]
    assert cv_id in ids, "the widened plan skipped a row with no portrait"
    assert len(ids) == len(set(ids)), "a character is planned twice"
    assert set(linked) <= set(ids), "the widened plan does not contain the linked one"
    # One call per hundred, so covering the catalogue is a count and not a run.
    assert len(every) == pending(db, every=True) >= pending(db)
    assert calls_for(len(every)) == math.ceil(len(every) / BATCH_SIZE)
    # The order still puts the ones the owner can see first.
    keys = [(-target.shelf_appearances, target.cv_character_id) for target in every]
    assert keys == sorted(keys)
