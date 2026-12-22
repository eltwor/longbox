"""Static checks for the R5 installable-PWA done-check (Android install).

Standard library only: no database, network, browser, or application imports,
so this module also runs under `--noconftest`. Run `npm run build` in
`frontend/` first -- the dist assertions read that fresh production build and
fail with a reminder when it is missing or stale.

The claim: the owner can install Longbox from Chrome on an Android phone
(menu -> Install app / Add to Home screen) on the live site and launch it
standalone from the home screen. Chrome's install criteria are pinned at the
artifact level: `frontend/public/manifest.webmanifest` declares name or
short_name, start_url, scope, display "standalone", id, description, and icons
including a 192x192, a 512x512 and a maskable 512x512 entry; every icon the
manifest references exists in `frontend/dist/` with PNG IHDR dimensions
matching its declared sizes; and `frontend/dist/index.html` links the manifest
and declares the theme-color meta while `frontend/dist/manifest.webmanifest`
exists and matches the source manifest. Removing a required field or icon
fails these tests.
"""

from __future__ import annotations

import json
import struct
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
PUBLIC = FRONTEND / "public"
MANIFEST = PUBLIC / "manifest.webmanifest"
DIST = FRONTEND / "dist"
DIST_INDEX = DIST / "index.html"
DIST_MANIFEST = DIST / "manifest.webmanifest"

THEME_COLOR = "#141416"

BUILD_HINT = "run `npm run build` in frontend/ first"


class _Head(HTMLParser):
    """Collects the link and meta elements of the document."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[dict[str, str]] = []
        self.metas: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key: value or "" for key, value in attrs}
        if tag == "link":
            self.links.append(attributes)
        elif tag == "meta":
            self.metas.append(attributes)


def _head(path: Path) -> _Head:
    parser = _Head()
    parser.feed(path.read_text(encoding="utf-8"))
    parser.close()
    return parser


def _one(elements: list[dict[str, str]], **expected: str) -> dict[str, str]:
    matches = [
        element
        for element in elements
        if all(element.get(key) == value for key, value in expected.items())
    ]
    assert len(matches) == 1, f"expected exactly one element with {expected}, got {matches}"
    return matches[0]


def _png_ihdr_dimensions(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} is not a PNG"
    length, chunk_type = struct.unpack(">I4s", data[8:16])
    assert chunk_type == b"IHDR", f"{path.name} first chunk is {chunk_type}, not IHDR"
    assert length == 13, f"{path.name} IHDR length is {length}, not 13"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def _load_manifest(path: Path) -> dict:
    assert path.is_file(), f"{path} is missing - {BUILD_HINT}"
    return json.loads(path.read_text(encoding="utf-8"))


def _declared_sizes(icon: dict) -> set[tuple[int, int]]:
    sizes: set[tuple[int, int]] = set()
    for token in str(icon.get("sizes", "")).split():
        width, separator, height = token.partition("x")
        assert separator, f"icon sizes entry {token!r} is not WxH"
        sizes.add((int(width), int(height)))
    return sizes


def _assert_installable_manifest(manifest: dict, where: str) -> None:
    """Asserts the manifest fields Chrome's Android install criteria require."""
    name = manifest.get("name") or manifest.get("short_name")
    assert isinstance(name, str) and name.strip(), f"{where}: name or short_name is missing"
    assert manifest.get("start_url") == "/", f"{where}: start_url must be '/'"
    assert manifest.get("scope") == "/", f"{where}: scope must be '/'"
    assert manifest.get("display") == "standalone", f"{where}: display must be 'standalone'"
    assert manifest.get("id") == "/", f"{where}: id must be '/'"
    description = manifest.get("description")
    assert isinstance(description, str) and description.strip(), (
        f"{where}: description is missing"
    )
    icons = manifest.get("icons")
    assert isinstance(icons, list) and icons, f"{where}: icons is missing"
    sizes: set[tuple[int, int]] = set()
    maskable: set[tuple[int, int]] = set()
    for icon in icons:
        declared = _declared_sizes(icon)
        sizes |= declared
        if "maskable" in str(icon.get("purpose", "")).split():
            maskable |= declared
    assert (192, 192) in sizes, f"{where}: no 192x192 icon entry"
    assert (512, 512) in sizes, f"{where}: no 512x512 icon entry"
    assert (512, 512) in maskable, f"{where}: no maskable 512x512 icon entry"


def test_the_source_manifest_declares_the_installable_app() -> None:
    _assert_installable_manifest(
        _load_manifest(MANIFEST), "frontend/public/manifest.webmanifest"
    )


def test_every_manifest_icon_exists_in_dist_at_its_declared_size() -> None:
    icons = _load_manifest(MANIFEST)["icons"]
    assert icons, "the manifest references no icons"
    for icon in icons:
        src = icon.get("src", "")
        assert src, "an icon entry has no src"
        assert src.startswith("/"), f"{src} is not a root-local path"
        assert ".." not in src, f"{src} escapes the site root"
        asset = DIST / src.lstrip("/")
        assert asset.is_file(), (
            f"referenced icon {src} is missing from frontend/dist - {BUILD_HINT}"
        )
        declared = _declared_sizes(icon)
        assert declared, f"{src} declares no sizes"
        actual = _png_ihdr_dimensions(asset)
        assert declared == {actual}, (
            f"{src} declares sizes {sorted(declared)} but its PNG IHDR is {actual}"
        )


def test_the_dist_head_declares_the_manifest_and_the_theme_color() -> None:
    assert DIST_INDEX.is_file(), f"{DIST_INDEX} is missing - {BUILD_HINT}"
    head = _head(DIST_INDEX)
    _one(head.links, rel="manifest", href="/manifest.webmanifest")
    _one(head.metas, name="theme-color", content=THEME_COLOR)
    assert DIST_MANIFEST.is_file(), f"{DIST_MANIFEST} is missing - {BUILD_HINT}"


def test_the_dist_manifest_matches_the_source_manifest() -> None:
    source = _load_manifest(MANIFEST)
    built = _load_manifest(DIST_MANIFEST)
    _assert_installable_manifest(built, "frontend/dist/manifest.webmanifest")
    assert built == source, (
        "frontend/dist/manifest.webmanifest differs from"
        " frontend/public/manifest.webmanifest - " + BUILD_HINT
    )
