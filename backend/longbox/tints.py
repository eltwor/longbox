"""D98: the colour a cover is, computed once, on the server.

ComicVine's image host taints a canvas, so the browser cannot do it itself."""

from __future__ import annotations

import argparse
import colorsys
import io
import json
import math
import os
import sys
import time
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from PIL import Image, UnidentifiedImageError

from longbox.api import cover_proxy

#: The repository root, not `backend/`: this module reads the root `.env`, like every
#: other `python -m longbox.*` entry point.
ROOT = Path(__file__).resolve().parents[2]

#: Long side of the sample. A cover is 450x691; averaging 806 of its pixels is the same
#: colour as averaging all of them, at a thousandth of the cost.
SAMPLE = 32

#: What a page can carry. A fully saturated cover colour makes text unreadable over the
#: wash, and a near-black or near-white one has no hue worth showing; the clamps are the
#: prototype's, and the owner's contrast check is what decides whether they are right.
MAX_SATURATION = 70
MIN_LIGHTNESS = 35
MAX_LIGHTNESS = 65

#: How far a pixel must be from grey before its hue counts. Below this a cover is a
#: photograph of a white page and its "hue" is noise.
MIN_CHROMA = 0.08

#: Pause between fetches in the bulk pass. One cover host, and this pass is not urgent.
PACE_SECONDS = 0.30


class TintError(RuntimeError):
    """The bytes are not an image, or the image has no colour to average."""


def _sample(image_bytes: bytes) -> Image.Image:
    """The image, downscaled to `SAMPLE` on its long side, in RGB."""
    try:
        image = Image.open(io.BytesIO(image_bytes))
        image.load()
    except (UnidentifiedImageError, OSError) as exc:
        raise TintError(f"these bytes are not an image: {exc}") from None
    image = image.convert("RGB")
    width, height = image.size
    if width <= 0 or height <= 0:
        raise TintError("the image has no pixels")
    if max(width, height) > SAMPLE:
        scale = SAMPLE / max(width, height)
        image = image.resize(
            (max(1, round(width * scale)), max(1, round(height * scale))),
            Image.Resampling.BOX,
        )
    return image


def compute_tint(image_bytes: bytes) -> str:
    """The cover's dominant colour as `"H S% L%"`, ready for a CSS `hsl()`.

    Two averages, in the order the eye does it. The first is a *chroma-weighted* mean
    of the hue vector: every pixel contributes `cos`/`sin` of its hue times its
    saturation, so a red cover with a white logo stays red instead of drifting pink,
    and a grey cover contributes nothing rather than a random direction. The second is
    the plain mean of the pixels that carried colour, for saturation and lightness —
    averaging *all* pixels there would let a white margin wash a deep red to 90% L.

    A cover with no coloured pixel at all (a black-and-white scan) falls back to its
    own mean lightness at zero saturation, which is a grey page rather than an error.
    """
    image = _sample(image_bytes)
    chroma_x = chroma_y = 0.0
    colour_count = 0
    saturation_sum = 0.0
    lightness_sum = 0.0
    grey_lightness = 0.0
    pixels = 0
    # `tobytes` rather than `getdata`: Pillow 13 deprecates the latter for removal in
    # 14, and the sample is already downscaled, so a flat byte walk is both stable and
    # fast.
    raw = image.tobytes()
    for index in range(0, len(raw), 3):
        red, green, blue = raw[index], raw[index + 1], raw[index + 2]
        hue, lightness, saturation = colorsys.rgb_to_hls(red / 255, green / 255, blue / 255)
        pixels += 1
        grey_lightness += lightness
        if saturation < MIN_CHROMA or lightness <= 0.05 or lightness >= 0.95:
            continue
        angle = hue * 2.0 * math.pi
        chroma_x += saturation * math.cos(angle)
        chroma_y += saturation * math.sin(angle)
        saturation_sum += saturation
        lightness_sum += lightness
        colour_count += 1

    if colour_count:
        hue = math.atan2(chroma_y, chroma_x) / (2.0 * math.pi)
        saturation = saturation_sum / colour_count
        lightness = lightness_sum / colour_count
    else:
        hue, saturation = 0.0, 0.0
        lightness = grey_lightness / max(1, pixels)

    degrees = round((hue % 1.0) * 360) % 360
    percent_s = min(MAX_SATURATION, max(0, round(saturation * 100)))
    percent_l = min(MAX_LIGHTNESS, max(MIN_LIGHTNESS, round(lightness * 100)))
    return f"{degrees} {percent_s}% {percent_l}%"


def cover_bytes(url: str, *, allow_fetch: bool = True) -> bytes | None:
    """The cover's bytes: from the D92 cache when it is there, else one plain GET.

    `None` when the cache has nothing and fetching is refused or fails — a tint is a
    nicety, and a page must not 500 because a CDN was slow.
    """
    found = cover_proxy.lookup(url)
    if found is not None:
        path, _media = found
        return path.read_bytes()
    if not allow_fetch:
        return None
    try:
        data = cover_proxy.fetch_cover_bytes(url)
    except cover_proxy.CoverError:
        return None
    cover_proxy.store(url, data)
    return data


def tint_for_url(url: str, *, allow_fetch: bool = True) -> str | None:
    """The tint of one cover address, or `None` when there are no bytes to colour."""
    cleaned = (url or "").strip()
    if not cleaned:
        return None
    data = cover_bytes(cleaned, allow_fetch=allow_fetch)
    if not data:
        return None
    try:
        return compute_tint(data)
    except TintError:
        return None


def stored(conn: psycopg.Connection, cv_volume_id: int) -> str | None:
    """The tint this volume already has, if any. One column, one row."""
    with conn.cursor() as cur:
        cur.execute(
            "select tint from cv.catalog_volume where cv_volume_id = %s",
            (cv_volume_id,),
        )
        row = cur.fetchone()
    return None if row is None else row[0]


def save(conn: psycopg.Connection, cv_volume_id: int, tint: str) -> None:
    """Keep the colour beside the cover. The caller commits, as every write does."""
    with conn.cursor() as cur:
        cur.execute(
            "update cv.catalog_volume set tint = %s where cv_volume_id = %s",
            (tint, cv_volume_id),
        )


def _first_colour(
    cover_url: str | None, write, *, allow_fetch: bool
) -> str | None:
    """The colour of one image address, stored by `write` when there is one.

    The half `ensure` and `ensure_character` share: no address is no colour, bytes that
    will not decode are no colour (a page must not 500 over a nicety), and anything that
    does decode is written once so the next read is a column read.
    """
    if not cover_url:
        return None
    tint = tint_for_url(cover_url, allow_fetch=allow_fetch)
    if tint is None:
        return None
    write(tint)
    return tint


def ensure(
    conn: psycopg.Connection,
    cv_volume_id: int,
    cover_url: str | None,
    *,
    allow_fetch: bool = True,
) -> str | None:
    """The volume's tint, computing and storing it on the first read that needs it.

    The second read serves the column: `stored` answers before any bytes are touched,
    which is the whole point of a column rather than a computation per request.
    """
    existing = stored(conn, cv_volume_id)
    if existing:
        return existing
    return _first_colour(
        cover_url,
        lambda tint: save(conn, cv_volume_id, tint),
        allow_fetch=allow_fetch,
    )


def stored_character(conn: psycopg.Connection, character_id: int) -> str | None:
    """D103: the tint this character already has, if any."""
    with conn.cursor() as cur:
        cur.execute("select tint from canonical_character where id = %s", (character_id,))
        row = cur.fetchone()
    return None if row is None else row[0]


def save_character(conn: psycopg.Connection, character_id: int, tint: str) -> None:
    """Keep the colour beside the portrait. The caller commits, as every write does."""
    with conn.cursor() as cur:
        cur.execute(
            "update canonical_character set tint = %s where id = %s",
            (tint, character_id),
        )


def ensure_character(
    conn: psycopg.Connection,
    character_id: int,
    portrait_url: str | None,
    *,
    allow_fetch: bool = True,
) -> str | None:
    """D103: the character's portrait tint, computed once and kept in the column.

    The same pipeline as the volume's — the D92 cache first, one plain `urllib` GET when
    the file is missing, the ComicVine client never, so `cv.request_log` does not move
    for a colour. A character with no portrait gets no tint and the page falls back to
    `var(--color-accent)`.
    """
    existing = stored_character(conn, character_id)
    if existing:
        return existing
    return _first_colour(
        portrait_url,
        lambda tint: save_character(conn, character_id, tint),
        allow_fetch=allow_fetch,
    )


#: The shelf, in the order the Library prints it, with the volume's cover URL and
#: whatever tint it already has. `limit` is the CLI's `--limit`.
SHELF_SQL = """
select cv_volume_id, cover_url, tint
  from (
        select distinct on (cs.id) cs.id as series_id,
               cv.cv_volume_id,
               cv.cover_url,
               cv.tint
          from canonical_series cs
          join cv.catalog_volume cv on cv.cv_volume_id = cs.cv_volume_id
         order by cs.id
       ) shelf
 order by series_id
 limit %(limit)s
"""


def shelf_rows(conn: psycopg.Connection, limit: int | None) -> list[tuple[int, str | None, str | None]]:
    """Shelf volumes with the cover address a tint would come from."""
    with conn.cursor() as cur:
        cur.execute(SHELF_SQL, {"limit": limit})
        return [(int(row[0]), row[1], row[2]) for row in cur.fetchall()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compute cover tints for shelf volumes (D98).",
        epilog="Reads covers from the D92 disk cache and fetches missing ones with "
        "urllib only: no ComicVine API call is made and cv.request_log does not move.",
    )
    parser.add_argument(
        "--shelf",
        action="store_true",
        help="every shelf volume's cover, in Library order",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="stop after this many volumes (a test's whole shelf is not needed)",
    )
    parser.add_argument(
        "--no-fetch",
        action="store_true",
        help="use only the bytes already cached; write nothing for a missing cover",
    )
    args = parser.parse_args(argv)
    if not args.shelf:
        parser.error("give --shelf: this command has one scope for now")

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    report = {"volumes": 0, "had": 0, "wrote": 0, "no_cover": 0, "unavailable": 0}
    with psycopg.connect(url) as conn:
        rows = shelf_rows(conn, args.limit)
        for index, (cv_volume_id, cover_url, tint) in enumerate(rows):
            report["volumes"] += 1
            if tint:
                report["had"] += 1
                continue
            if not cover_url:
                report["no_cover"] += 1
                continue
            computed = tint_for_url(cover_url, allow_fetch=not args.no_fetch)
            if computed is None:
                report["unavailable"] += 1
                continue
            save(conn, cv_volume_id, computed)
            conn.commit()
            report["wrote"] += 1
            if index + 1 < len(rows):
                time.sleep(PACE_SECONDS)
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
