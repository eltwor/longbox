/**
 * D92: where a cover's bytes come from, and how big they are.
 *
 * Two things made discovery paging slow, and neither was this API. A page of fifty
 * cards is fifty `<img>` elements pointing at `comicvine.gamespot.com`; a browser opens
 * about six connections per host, so the fiftieth cover waited for the sixth-last to
 * finish, over the internet. And going back to page 2 re-downloaded page 1, because
 * nothing was kept.
 *
 * So every cover goes through `/covers`, which fetches once, keeps the bytes on this
 * machine's disk and serves them from there afterwards (see
 * `backend/longbox/api/cover_proxy.py`). The page still knows the real address: if the
 * proxy fails, `FadeImage` retries the direct URL, so a broken proxy costs a cover, not
 * a page.
 *
 * The second half is size. ComicVine serves each cover at several scales under
 * `/a/uploads/<scale>/`; a 160 px card was being handed `scale_large`. Grids ask for
 * `scale_small` and page headers keep what the record has, which is the one place the
 * larger file is the right file.
 */
import { apiUrl } from "../api";

/** What a grid cell needs — the largest scale the tile can actually show. */
export const GRID_SCALE = "scale_small";

/**
 * D199: how many covers of a page are asked for at high priority.
 *
 * D197 made every cover of a paginated page eager, which is right — the page has
 * committed to drawing them all — but it left the browser to decide which of a
 * hundred requests to answer first, and on a cold cache the first screen can lose that
 * race to row nine. So the first screen is marked: eight tiles is a desktop's first two
 * rows and most of a phone's first screen. Everything after it keeps the default
 * priority, so the eager wall still fills in the order the reader reads it.
 */
export const FIRST_SCREEN_COVERS = 8;

/** `"high"` for a page's first screen, `undefined` (the browser's default) after it. */
export function firstScreenPriority(index: number): "high" | undefined {
  return index < FIRST_SCREEN_COVERS ? "high" : undefined;
}

/** ComicVine's own scales, in a URL: `/a/uploads/<one of these>/`. */
const SCALES = [
  "original",
  "scale_small",
  "scale_medium",
  "scale_large",
  "screen_shot",
  "thumb",
];

const SCALE_IN_URL = new RegExp(`/a/uploads/(${SCALES.join("|")})/`);

/** Hosts this proxy may fetch. Anything else is drawn directly by the page. */
const PROXY_HOSTS = ["comicvine.gamespot.com"];

export type CoverSize = "grid" | "header";

/**
 * The same picture at the scale this context asks for. A URL that is not a ComicVine
 * upload — an owner's paste, a data URL, a site with no scales — comes back untouched:
 * guessing a smaller address for it would break the image.
 */
export function scaledCover(url: string, size: CoverSize = "grid"): string {
  if (size === "header") return url;
  if (!SCALE_IN_URL.test(url)) return url;
  return url.replace(SCALE_IN_URL, `/a/uploads/${GRID_SCALE}/`);
}

function hostOf(url: string): string | null {
  try {
    return new URL(url).host;
  } catch {
    return null;
  }
}

export function isComicVineCover(url: string): boolean {
  const host = hostOf(url);
  return host !== null && PROXY_HOSTS.includes(host);
}

/**
 * The address an `<img src>` should carry: the proxy for a ComicVine cover, the URL
 * itself for anything this machine will not fetch, and nothing at all for an empty
 * one. `undefined` is the caller's signal to draw its placeholder and no image.
 */
export function coverSrc(
  url: string | null | undefined,
  size: CoverSize = "grid",
): string | undefined {
  const raw = (url ?? "").trim();
  if (!raw) return undefined;
  if (raw.startsWith("data:") || raw.startsWith("blob:")) return raw;
  const scaled = scaledCover(raw, size);
  if (!isComicVineCover(scaled)) return scaled;
  return apiUrl(`/covers?src=${encodeURIComponent(scaled)}`);
}

/**
 * The next page's covers, asked for before the page is.
 *
 * D52 warms the next page's *data* after a rest on the pagination controls; this is
 * the other half, because a warmed page whose fifty covers start downloading on the
 * click is still a page that arrives in pieces. Each warm goes through the proxy, so
 * the click's own requests hit the disk.
 *
 * The elements are held for the life of the module: a discarded `Image` is an aborted
 * request, and the browser would fetch the cover again anyway.
 */
const warmers: HTMLImageElement[] = [];
const warmed = new Set<string>();

export function warmedCovers(): string[] {
  return [...warmed];
}

export function clearWarmedCovers(): void {
  warmers.length = 0;
  warmed.clear();
}

/**
 * Warm these covers now. Returns the addresses that were actually started, so a test
 * can assert on the warm directly rather than on a side effect.
 */
export function warmCovers(urls: Iterable<string | null | undefined>): string[] {
  const started: string[] = [];
  for (const url of urls) {
    const src = coverSrc(url, "grid");
    if (!src || warmed.has(src)) continue;
    warmed.add(src);
    const image = new Image();
    image.decoding = "async";
    image.src = src;
    warmers.push(image);
    started.push(src);
  }
  return started;
}
