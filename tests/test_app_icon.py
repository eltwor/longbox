"""Static checks for the I1 app-icon wiring.

Standard library and pytest only: no database, network, browser, or
application imports, so this module also runs under `--noconftest`. It parses
`frontend/index.html` and `frontend/public/manifest.webmanifest` and proves the
approved open-comic artwork is wired as the browser-tab icon, the Apple touch
icon and the installable-app manifest; that every referenced local asset
exists; and that the PNG IHDR dimensions and the SVG root match the approved
artwork. Removing a required link or asset fails these tests.
"""

from __future__ import annotations

import json
import re
import struct
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "frontend" / "index.html"
PUBLIC = ROOT / "frontend" / "public"
MANIFEST = PUBLIC / "manifest.webmanifest"

THEME_COLOR = "#141416"
APPROVED_COLORS = {"#141416", "#f0ede7", "#b9a6e5"}

PNG_DIMENSIONS = {
    "favicon-32.png": (32, 32),
    "apple-touch-180.png": (180, 180),
    "pwa-192.png": (192, 192),
    "pwa-512.png": (512, 512),
    "pwa-maskable-512.png": (512, 512),
}

MANIFEST_ICONS = {
    "/pwa-192.png": {"src": "/pwa-192.png", "sizes": "192x192", "type": "image/png"},
    "/pwa-512.png": {"src": "/pwa-512.png", "sizes": "512x512", "type": "image/png"},
    "/pwa-maskable-512.png": {
        "src": "/pwa-maskable-512.png",
        "sizes": "512x512",
        "type": "image/png",
        "purpose": "maskable",
    },
}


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


def _head() -> _Head:
    parser = _Head()
    parser.feed(INDEX.read_text(encoding="utf-8"))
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


def test_the_head_declares_the_svg_icon_and_the_png_fallback() -> None:
    head = _head()
    _one(head.links, rel="icon", type="image/svg+xml", href="/open-comic.svg")
    _one(
        head.links,
        rel="icon",
        type="image/png",
        sizes="32x32",
        href="/favicon-32.png",
    )


def test_the_head_declares_the_apple_touch_icon() -> None:
    head = _head()
    _one(
        head.links,
        rel="apple-touch-icon",
        sizes="180x180",
        href="/apple-touch-180.png",
    )


def test_the_head_declares_the_manifest_and_the_theme_color() -> None:
    head = _head()
    _one(head.links, rel="manifest", href="/manifest.webmanifest")
    _one(head.metas, name="theme-color", content=THEME_COLOR)


def test_the_existing_shell_is_unchanged() -> None:
    head = _head()
    _one(head.metas, charset="UTF-8")
    _one(
        head.metas,
        name="viewport",
        content="width=device-width, initial-scale=1.0",
    )
    html = INDEX.read_text(encoding="utf-8")
    assert "<title>Longbox — Library</title>" in html
    assert '<div id="root"></div>' in html
    assert '<script type="module" src="/src/main.tsx"></script>' in html


def test_the_manifest_declares_the_app() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert manifest["name"] == "Longbox"
    assert manifest["short_name"] == "Longbox"
    assert manifest["start_url"] == "/"
    assert manifest["scope"] == "/"
    assert manifest["display"] == "standalone"
    assert manifest["background_color"] == THEME_COLOR
    assert manifest["theme_color"] == THEME_COLOR


def test_the_manifest_declares_the_three_icons() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    icons = manifest["icons"]
    assert len(icons) == len(MANIFEST_ICONS)
    by_src = {icon["src"]: icon for icon in icons}
    assert set(by_src) == set(MANIFEST_ICONS)
    for src, expected in MANIFEST_ICONS.items():
        assert by_src[src] == expected, f"manifest icon {src} changed: {by_src[src]}"


def test_every_referenced_local_asset_exists() -> None:
    head = _head()
    references = [
        link["href"]
        for link in head.links
        if link.get("rel") in {"icon", "apple-touch-icon", "manifest"}
    ]
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    references += [icon["src"] for icon in manifest["icons"]]
    assert references, "no local asset is referenced"
    for reference in references:
        assert reference.startswith("/"), f"{reference} is not a root-local path"
        assert ".." not in reference, f"{reference} escapes the site root"
        asset = PUBLIC / reference.lstrip("/")
        assert asset.is_file(), f"referenced asset {reference} is missing from frontend/public"


@pytest.mark.parametrize(
    ("name", "expected"),
    sorted(PNG_DIMENSIONS.items()),
)
def test_png_ihdr_dimensions(name: str, expected: tuple[int, int]) -> None:
    assert _png_ihdr_dimensions(PUBLIC / name) == expected


def test_the_svg_root_is_the_approved_artwork() -> None:
    svg = PUBLIC / "open-comic.svg"
    root = ET.parse(svg).getroot()
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    assert root.get("viewBox"), "the SVG root carries no viewBox"
    colors = {match.lower() for match in re.findall(r"#[0-9a-fA-F]{6}\b", svg.read_text(encoding="utf-8"))}
    assert colors == APPROVED_COLORS, f"the artwork uses unapproved colors: {colors}"
