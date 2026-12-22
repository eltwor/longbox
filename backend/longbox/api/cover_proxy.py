"""D92: the cover an `<img>` asks for, fetched once and then served from disk.

Only `ALLOWED_HOSTS` are fetched, the directory is capped, and no ComicVine budget."""

from __future__ import annotations

import hashlib
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

#: Where a cover may come from. ComicVine serves every picture it records from this
#: host; anything else is the owner's own paste, which the page draws directly.
ALLOWED_HOSTS = frozenset({"comicvine.gamespot.com"})

#: One cover. A response larger than this is not a cover, and buffering it would be
#: this cache's whole cap in one request.
MAX_BYTES = 8 * 1024 * 1024

#: The default cap, and the default directory. `data/` is gitignored.
DEFAULT_CAP_BYTES = 2 * 1024 * 1024 * 1024
DEFAULT_DIR = "data/covers"

#: A year, immutable: the address names one picture and a picture does not change.
CACHE_CONTROL = "public, max-age=31536000, immutable"

TIMEOUT_SECONDS = 20.0

#: A browser's UA would be a lie about who is asking; this says what it is.
USER_AGENT = "longbox-cover-cache/1.0"

#: Magic numbers, because the extension is in the filename and the filename is the
#: key: `imghdr` left the standard library in 3.13 and a content-type guess is not
#: worth a dependency.
MAGIC: tuple[tuple[bytes, str, str], ...] = (
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"GIF87a", "gif", "image/gif"),
    (b"GIF89a", "gif", "image/gif"),
    (b"RIFF", "webp", "image/webp"),
)

#: What a file we cannot identify is served as: bytes, so the browser decides.
UNKNOWN_TYPE = ("bin", "application/octet-stream")


class CoverError(RuntimeError):
    """The cover could not be served: a bad address, or the source refused it."""


class _Sizes:
    """The directory's total, counted once and then kept.

    The first request after a restart walks the directory; after that every write adds
    to the number and an eviction subtracts. A walk per miss would be 9,735 `stat`
    calls for the first Discover page, which is the wait this milestone removes.
    """

    def __init__(self) -> None:
        self.total: int | None = None

    def of(self, directory: Path) -> int:
        if self.total is None:
            self.total = sum(path.stat().st_size for path in directory.glob("*.*"))
        return self.total

    def add(self, size: int) -> None:
        if self.total is not None:
            self.total += size

    def cut(self, size: int) -> None:
        if self.total is not None:
            self.total = max(0, self.total - size)

    def forget(self) -> None:
        """The next caller recounts: used when a test moves the directory."""
        self.total = None


_sizes = _Sizes()


def cache_dir() -> Path:
    """Where the bytes live. `LONGBOX_COVER_CACHE` lets a test own a directory."""
    path = Path(os.environ.get("LONGBOX_COVER_CACHE") or DEFAULT_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def cache_cap() -> int:
    raw = os.environ.get("LONGBOX_COVER_CACHE_BYTES")
    try:
        value = int(raw) if raw else DEFAULT_CAP_BYTES
    except ValueError:
        return DEFAULT_CAP_BYTES
    return value if value > 0 else DEFAULT_CAP_BYTES


def digest(url: str) -> str:
    """The file's name: the URL's own hash, so one picture is one file."""
    return hashlib.sha1(url.encode("utf-8")).hexdigest()


def sniff(data: bytes) -> tuple[str, str]:
    """(extension, media type) from the first bytes, or the honest default."""
    for magic, extension, media in MAGIC:
        if data.startswith(magic):
            return extension, media
    return UNKNOWN_TYPE


def check_url(url: str) -> str:
    """The address this route will fetch, or `CoverError` saying why it will not."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise CoverError("no cover address was given")
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise CoverError("a cover address starts with http:// or https://")
    if (parsed.hostname or "") not in ALLOWED_HOSTS:
        raise CoverError(f"{parsed.hostname or 'that host'} is not a cover source")
    return cleaned


def lookup(url: str) -> tuple[Path, str] | None:
    """The stored file for this address, and its media type — if there is one."""
    name = digest(url)
    for path in cache_dir().glob(f"{name}.*"):
        extension = path.suffix.lstrip(".")
        if extension == "bin":
            return path, UNKNOWN_TYPE[1]
        for _magic, found, media in MAGIC:
            if found == extension:
                return path, media
        return path, UNKNOWN_TYPE[1]
    return None


def fetch_cover_bytes(url: str) -> bytes:
    """One plain HTTP GET. Not the ComicVine client: a JPEG is not an API call.

    Replaced wholesale by a test, which is why it is a function and not a class: the
    assertions about `cv.request_log` are only meaningful if the fetch path cannot
    reach the client at all.
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            data = response.read(MAX_BYTES + 1)
    except (urllib.error.URLError, OSError) as exc:
        raise CoverError(f"the cover could not be fetched: {exc}") from None
    if len(data) > MAX_BYTES:
        raise CoverError("the response is larger than a cover")
    if not data:
        raise CoverError("the response was empty")
    return data


def store(url: str, data: bytes) -> tuple[Path, str]:
    """Write the bytes under their hash, then hold the directory to its cap."""
    directory = cache_dir()
    extension, media = sniff(data)
    path = directory / f"{digest(url)}.{extension}"
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_bytes(data)
    temporary.replace(path)
    _sizes.add(len(data))
    _sizes.of(directory)
    enforce_cap(keep=path)
    return path, media


def enforce_cap(keep: Path | None = None) -> int:
    """Delete the least recently served files until the directory fits its cap.

    Least recently *served*, not least recently written: a cover that is read every day
    has an mtime touched on every hit, so the eviction takes the ones nobody is looking
    at rather than the ones that arrived first. Returns how many files went.
    """
    directory = cache_dir()
    cap = cache_cap()
    total = _sizes.of(directory)
    if total <= cap:
        return 0
    # Ten per cent of slack, so a full cache does not evict on every single miss.
    target = int(cap * 0.9)
    files = sorted(
        (path for path in directory.glob("*.*") if path != keep),
        key=lambda path: path.stat().st_mtime,
    )
    removed = 0
    for path in files:
        if total <= target:
            break
        size = path.stat().st_size
        path.unlink(missing_ok=True)
        total -= size
        _sizes.cut(size)
        removed += 1
    return removed


def touch(path: Path) -> None:
    """A hit is a use. The mtime is the LRU key, so it moves on every read."""
    now = time.time()
    try:
        os.utime(path, (now, now))
    except OSError:
        pass


def read_cover(url: str) -> tuple[bytes, str, str]:
    """(bytes, media type, source) — from disk when it is there, else one fetch.

    `source` is `disk` or `upstream`, and it is on the response as
    `X-Cover-Source` so a test can tell a hit from a miss without timing anything.
    """
    cleaned = check_url(url)
    found = lookup(cleaned)
    if found is not None:
        path, media = found
        touch(path)
        return path.read_bytes(), media, "disk"

    data = fetch_cover_bytes(cleaned)
    path, media = store(cleaned, data)
    return path.read_bytes(), media, "upstream"


def stats() -> dict[str, object]:
    """What the directory holds, for a report or a health line."""
    directory = cache_dir()
    files = list(directory.glob("*.*"))
    return {
        "files": len(files),
        "bytes": _sizes.of(directory),
        "cap": cache_cap(),
        "directory": str(directory),
    }


__all__ = [
    "ALLOWED_HOSTS",
    "CACHE_CONTROL",
    "CoverError",
    "cache_cap",
    "cache_dir",
    "check_url",
    "digest",
    "enforce_cap",
    "fetch_cover_bytes",
    "lookup",
    "read_cover",
    "sniff",
    "stats",
    "store",
]
