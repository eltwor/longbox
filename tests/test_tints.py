"""D98 done-check: a cover's colour, computed once, on the server."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from longbox import tints
from longbox.api import cover_proxy
from longbox.api.characters import DETAIL_SQL, load_character
from longbox.api.issues import load_issue_detail
from longbox.api.volumes import load_volume
from PIL import Image

from support import BACKEND, ROOT, database_url


@pytest.fixture()
def db() -> Iterator[psycopg.Connection]:
    with psycopg.connect(database_url()) as conn:
        yield conn


@pytest.fixture()
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A cover cache of this test's own, so nothing here can touch the real one."""
    monkeypatch.setenv("LONGBOX_COVER_CACHE", str(tmp_path))
    cover_proxy._sizes.forget()
    yield tmp_path
    cover_proxy._sizes.forget()


def png(colour: tuple[int, int, int], size: tuple[int, int] = (60, 90)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, "PNG")
    return buffer.getvalue()


def parts(tint: str) -> tuple[int, int, int]:
    """`"49 70% 44%"` → (49, 70, 44). The format is part of the claim."""
    head, saturation, lightness = tint.split(" ")
    return int(head), int(saturation.rstrip("%")), int(lightness.rstrip("%"))


# --- 1. the colour is the cover's ------------------------------------------------


def test_a_pure_red_cover_is_red() -> None:
    hue, _saturation, lightness = parts(tints.compute_tint(png((220, 20, 30))))
    assert hue <= 12 or hue >= 348, f"a red cover came back at {hue}°"
    assert 35 <= lightness <= 65


def test_a_near_black_cover_is_lifted_out_of_the_dark() -> None:
    """A black cover would make the wash invisible and its text unreadable."""
    _hue, _saturation, lightness = parts(tints.compute_tint(png((6, 4, 8))))
    assert lightness >= 35, f"a near-black cover stayed at L {lightness}"


def test_a_near_white_cover_is_pulled_down() -> None:
    _hue, _saturation, lightness = parts(tints.compute_tint(png((250, 250, 252))))
    assert lightness <= 65, f"a near-white cover stayed at L {lightness}"


def test_a_grey_cover_stays_unsaturated_and_a_colour_does_not() -> None:
    _hue, saturation, _lightness = parts(tints.compute_tint(png((128, 128, 128))))
    assert saturation <= 70
    _hue, saturated, _lightness = parts(tints.compute_tint(png((20, 40, 200))))
    assert saturated == 70, "a saturated cover is capped at 70%, not left at 100"


def test_the_same_bytes_give_the_same_tint() -> None:
    data = png((31, 120, 190))
    first = tints.compute_tint(data)
    again = [tints.compute_tint(data) for _ in range(3)]
    assert again == [first, first, first]


def test_a_white_margin_does_not_wash_a_colour_out() -> None:
    """The real case: covers are art with a border, not a rectangle of one colour."""
    image = Image.new("RGB", (100, 100), (250, 250, 250))
    for x in range(20, 80):
        for y in range(20, 80):
            image.putpixel((x, y), (210, 25, 40))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    hue, _saturation, lightness = parts(tints.compute_tint(buffer.getvalue()))
    assert hue <= 12 or hue >= 348, f"the cover's red was lost: {hue}°"
    assert lightness <= 65


def test_bytes_that_are_not_an_image_are_refused() -> None:
    with pytest.raises(tints.TintError):
        tints.compute_tint(b"this is not a picture")


# --- 2. the column is the answer -------------------------------------------------


def a_shelf_volume(db: psycopg.Connection) -> tuple[int, str | None, str | None]:
    """A shelf volume, its cover URL and whatever tint it already has."""
    with db.cursor() as cur:
        cur.execute(
            "select cv.cv_volume_id, cv.cover_url, cv.tint"
            "  from canonical_series cs"
            "  join cv.catalog_volume cv on cv.cv_volume_id = cs.cv_volume_id"
            " where cv.cover_url is not null"
            " order by cs.id"
            " limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "no shelf volume has a catalogue cover"
    return int(row[0]), row[1], row[2]


def test_the_payload_computes_a_tint_once_and_then_reads_the_column(
    db: psycopg.Connection, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    volume, cover_url, before = a_shelf_volume(db)
    assert cover_url, "the chosen volume has no cover to colour"
    try:
        # The bytes the proxy would have here, written where the proxy looks for them.
        _path, _media = cover_proxy.store(cover_url, png((210, 30, 40)))
        with db.cursor() as cur:
            cur.execute(
                "update cv.catalog_volume set tint = null where cv_volume_id = %s",
                (volume,),
            )
        db.commit()

        detail = load_volume(db, volume)
        assert detail is not None
        db.commit()
        assert detail.tint is not None, "the payload computed no tint"
        assert tints.stored(db, volume) == detail.tint

        # The second read: no cache file, and a fetch that would fail the test. It
        # still answers, which means it answered from the column.
        for cached in cache.glob(f"{cover_proxy.digest(cover_url)}.*"):
            cached.unlink()

        def refuse(url: str) -> bytes:
            raise AssertionError("the second read went looking for bytes")

        monkeypatch.setattr(cover_proxy, "fetch_cover_bytes", refuse)
        again = load_volume(db, volume)
        assert again is not None
        assert again.tint == detail.tint
    finally:
        monkeypatch.undo()
        with db.cursor() as cur:
            cur.execute(
                "update cv.catalog_volume set tint = %s where cv_volume_id = %s",
                (before, volume),
            )
        db.commit()


def test_a_volume_with_no_cover_gets_no_tint(
    db: psycopg.Connection, cache: Path
) -> None:
    """No cover address is not an error: there is simply no colour to compute."""
    volume, _cover_url, before = a_shelf_volume(db)
    try:
        with db.cursor() as cur:
            cur.execute(
                "update cv.catalog_volume set tint = null where cv_volume_id = %s",
                (volume,),
            )
        db.commit()
        assert tints.ensure(db, volume, None) is None
        db.commit()
        assert tints.stored(db, volume) is None, "a tint was written with no cover"
    finally:
        with db.cursor() as cur:
            cur.execute(
                "update cv.catalog_volume set tint = %s where cv_volume_id = %s",
                (before, volume),
            )
        db.commit()


# --- 3. the CLI, and the column it fills -----------------------------------------


def test_the_shelf_list_reads_the_column_not_the_bytes(
    db: psycopg.Connection, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Library's payload must never decode a cover: 114 cards is 114 images."""
    from longbox.api.library import load_gallery

    def refuse_lookup(url: str) -> object:
        raise AssertionError("the gallery went looking for cover bytes")

    def refuse_fetch(url: str) -> bytes:
        raise AssertionError("the gallery fetched a cover")

    monkeypatch.setattr(cover_proxy, "lookup", refuse_lookup)
    monkeypatch.setattr(cover_proxy, "fetch_cover_bytes", refuse_fetch)
    gallery = load_gallery(db)
    assert gallery.volumes, "the gallery is empty"
    # Asked and answered from the column: `None` is a fine answer, a call is not.
    assert all(
        volume.tint is None or isinstance(volume.tint, str) for volume in gallery.volumes
    )


def test_the_cli_fills_the_shelf_from_the_cache_and_stays_offline(
    db: psycopg.Connection, cache: Path
) -> None:
    """`--shelf --limit --no-fetch`: one column written per cached cover, nothing else."""
    with db.cursor() as cur:
        cur.execute("select count(*) from cv.request_log")
        log_before = int(cur.fetchone()[0])
        cur.execute(
            "select cv.cv_volume_id, cv.cover_url, cv.tint"
            "  from canonical_series cs"
            "  join cv.catalog_volume cv on cv.cv_volume_id = cs.cv_volume_id"
            " where cv.cover_url is not null"
            " order by cs.id limit 3"
        )
        rows = cur.fetchall()
    assert rows, "no shelf volume has a cover"
    saved = [(int(row[0]), row[2]) for row in rows]
    try:
        # One of the three has its bytes in this test's cache; the other two do not, and
        # `--no-fetch` means they are counted, not fetched.
        first_volume, first_url = int(rows[0][0]), rows[0][1]
        cover_proxy.store(first_url, png((30, 140, 90)))
        with db.cursor() as cur:
            cur.execute(
                "update cv.catalog_volume set tint = null where cv_volume_id = any(%s)",
                ([volume for volume, _ in saved],),
            )
        db.commit()

        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
        env["LONGBOX_COVER_CACHE"] = str(cache)
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "longbox.tints",
                "--shelf",
                "--limit",
                "3",
                "--no-fetch",
            ],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        report = json.loads(result.stdout.strip().splitlines()[-1])
        assert report["volumes"] == 3, report
        assert report["wrote"] == 1, report
        assert report["unavailable"] + report["had"] + report["no_cover"] == 2, report

        with db.cursor() as cur:
            cur.execute(
                "select tint from cv.catalog_volume where cv_volume_id = %s",
                (first_volume,),
            )
            written = cur.fetchone()[0]
        assert written is not None and written == tints.stored(db, first_volume)
        assert parts(written)[2] >= tints.MIN_LIGHTNESS

        with db.cursor() as cur:
            cur.execute("select count(*) from cv.request_log")
            assert int(cur.fetchone()[0]) == log_before, "the CLI spent ComicVine budget"
    finally:
        with db.cursor() as cur:
            for volume, tint in saved:
                cur.execute(
                    "update cv.catalog_volume set tint = %s where cv_volume_id = %s",
                    (tint, volume),
                )
        db.commit()


# --- 3b. D103: the character page's colour, and the issue page's -------------------


def a_character_without_a_portrait(db: psycopg.Connection) -> int:
    """A character whose portrait chain is null, found through the page's own SQL."""
    with db.cursor() as cur:
        cur.execute(
            "select id from canonical_character where cv_character_id is null"
            " order by id limit 200"
        )
        for (character_id,) in cur.fetchall():
            cur.execute(DETAIL_SQL, (character_id,))
            row = cur.fetchone()
            if row is not None and row[9] is None:
                return int(character_id)
    raise AssertionError("no character without a portrait; the fixture cannot be built")


def test_a_character_tint_is_computed_once_and_then_reads_the_column(
    db: psycopg.Connection, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D103: the portrait's colour, computed from bytes and then read from the column."""
    with db.cursor() as cur:
        cur.execute(
            "select id, cv_character_id, tint from canonical_character"
            " where cv_character_id is not null order by id limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "no character has a ComicVine row"
    character_id, cv_character_id, before = int(row[0]), int(row[1]), row[2]
    with db.cursor() as cur:
        cur.execute(
            "select image_url from cv.character where cv_character_id = %s",
            (cv_character_id,),
        )
        portrait = cur.fetchone()[0]
    assert portrait, "the chosen character has no portrait address"
    try:
        _path, _media = cover_proxy.store(portrait, png((40, 90, 200)))
        with db.cursor() as cur:
            cur.execute(
                "update canonical_character set tint = null where id = %s",
                (character_id,),
            )
        db.commit()

        computed = tints.ensure_character(db, character_id, portrait)
        db.commit()
        assert computed is not None, "the portrait was not coloured"
        assert tints.stored_character(db, character_id) == computed

        for cached in cache.glob(f"{cover_proxy.digest(portrait)}.*"):
            cached.unlink()

        def refuse(url: str) -> bytes:
            raise AssertionError("the second read went looking for bytes")

        monkeypatch.setattr(cover_proxy, "fetch_cover_bytes", refuse)
        assert tints.ensure_character(db, character_id, portrait) == computed
    finally:
        monkeypatch.undo()
        with db.cursor() as cur:
            cur.execute(
                "update canonical_character set tint = %s where id = %s",
                (before, character_id),
            )
        db.commit()


def test_a_character_without_a_portrait_gets_no_tint(db: psycopg.Connection) -> None:
    """No portrait is no colour, and the page draws its monogram in the accent."""
    character_id = a_character_without_a_portrait(db)
    assert tints.ensure_character(db, character_id, None) is None
    assert tints.stored_character(db, character_id) is None


def test_the_character_payload_reads_the_column_and_never_the_bytes(
    db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D103: the character page's `--tint` is the column, and a column read is not a fetch."""

    def refuse_lookup(url: str) -> object:
        raise AssertionError("the character payload went looking for cover bytes")

    def refuse_fetch(url: str) -> bytes:
        raise AssertionError("the character payload fetched a cover")

    with db.cursor() as cur:
        cur.execute("select id, tint from canonical_character order by id limit 1")
        row = cur.fetchone()
    assert row is not None, "the character table is empty"
    character_id, before = int(row[0]), row[1]
    try:
        with db.cursor() as cur:
            cur.execute(
                "update canonical_character set tint = %s where id = %s",
                ("321 12% 34%", character_id),
            )
        db.commit()
        monkeypatch.setattr(cover_proxy, "lookup", refuse_lookup)
        monkeypatch.setattr(cover_proxy, "fetch_cover_bytes", refuse_fetch)
        detail = load_character(db, character_id)
        assert detail is not None
        assert detail.tint == "321 12% 34%"
    finally:
        with db.cursor() as cur:
            cur.execute(
                "update canonical_character set tint = %s where id = %s",
                (before, character_id),
            )
        db.commit()


def test_the_issue_payload_takes_its_volumes_tint(
    db: psycopg.Connection,
) -> None:
    """An issue has no colour of its own: the page wears the volume it was published in."""
    with db.cursor() as cur:
        cur.execute(
            "select ci.id, coalesce(cs.cv_volume_id, cvi.cv_volume_id) as volume"
            "  from canonical_issue ci"
            "  join cv.issue cvi on cvi.cv_issue_id = ci.cv_issue_id"
            "  left join canonical_series cs on cs.id = ci.canonical_series_id"
            " where coalesce(cs.cv_volume_id, cvi.cv_volume_id) is not null"
            " order by ci.id limit 1"
        )
        row = cur.fetchone()
    assert row is not None, "no canonical issue has a volume"
    issue_id, volume_id = int(row[0]), int(row[1])
    with db.cursor() as cur:
        cur.execute(
            "select tint from cv.catalog_volume where cv_volume_id = %s", (volume_id,)
        )
        before = cur.fetchone()[0]
    try:
        with db.cursor() as cur:
            cur.execute(
                "update cv.catalog_volume set tint = %s where cv_volume_id = %s",
                ("123 45% 55%", volume_id),
            )
        db.commit()
        detail = load_issue_detail(db, issue_id)
        assert detail is not None
        assert detail.tint == "123 45% 55%"
    finally:
        with db.cursor() as cur:
            cur.execute(
                "update cv.catalog_volume set tint = %s where cv_volume_id = %s",
                (before, volume_id),
            )
        db.commit()


def test_the_migration_added_a_nullable_tint_to_characters(db: psycopg.Connection) -> None:
    with db.cursor() as cur:
        cur.execute(
            "select data_type, is_nullable from information_schema.columns"
            " where table_schema = 'public' and table_name = 'canonical_character'"
            "   and column_name = 'tint'"
        )
        row = cur.fetchone()
    assert row is not None, "canonical_character has no tint column"
    assert row == ("text", "YES"), row


def test_the_migration_added_a_nullable_text_column(db: psycopg.Connection) -> None:
    with db.cursor() as cur:
        cur.execute(
            "select data_type, is_nullable"
            "  from information_schema.columns"
            " where table_schema = 'cv' and table_name = 'catalog_volume'"
            "   and column_name = 'tint'"
        )
        row = cur.fetchone()
    assert row is not None, "cv.catalog_volume has no tint column"
    assert row == ("text", "YES"), row
