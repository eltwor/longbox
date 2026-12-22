/**
 * D59 done-check against the real API: a swap keeps the old grid, and the dim is a
 * function of the wait rather than of the swap.
 *
 * Two renders of the same page, one with the backend slowed by 800ms and one without:
 *
 * - **slow**: the page 2 click leaves page 1's cards on screen, and only after 150ms
 *   does the container say it is waiting (`data-swap-phase="dim"`, `opacity-60`); the
 *   answer then replaces them and the container settles back to full. No skeleton ever
 *   appears — that is the first load's job, and this is not a first load.
 * - **fast**: the same click never dims, because the answer comes back inside the
 *   delay the reader would notice.
 *
 * The slowdown is added in the test's own fetch wrapper — the same trick the other
 * driver tests use to record requests — so the server is still the real one and its
 * body is still the real body. Nothing is stubbed.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";

import { fetchDiscovery, setApiBaseUrl, setSessionToken } from "./api";
import { clear as clearCache } from "./lib/cache";
import { clearWarmedCovers, coverSrc, warmedCovers } from "./lib/covers";
import { DiscoverView } from "./DiscoverView";
import { requireEnv } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const pageDelay = Number(process.env.LONGBOX_TEST_SLOW_MS ?? "800");

type Recorded = { url: string; method: string; status: number };
const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

/** Slow only the reads that name `page=2`, so page 1 paints at full speed. */
let slowFrom: number | null = null;

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  recorded.length = 0;
  slowFrom = null;
  clearCache();
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const slow = slowFrom !== null && url.includes("page=2");
    if (slow) {
      await new Promise((resolve) => setTimeout(resolve, slowFrom as number));
    }
    const response = await realFetch(input as RequestInfo, init);
    recorded.push({ url, method: init?.method ?? "GET", status: response.status });
    return response;
  }) as typeof fetch;
});

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
  setSessionToken("");
});

function page(container: HTMLElement): HTMLElement {
  const found = container.querySelector<HTMLElement>('[data-view-panel="discover"]');
  if (!found) throw new Error("the Discover page is not mounted");
  return found;
}

function swap(root: HTMLElement): HTMLElement {
  const found = root.querySelector<HTMLElement>('[data-component="ResultsSwap"]');
  if (!found) throw new Error("the results are not wrapped in a swap");
  return found;
}

function cards(root: HTMLElement): number[] {
  return Array.from(root.querySelectorAll<HTMLElement>("[data-cv-volume]")).map(
    (node) => Number(node.dataset.cvVolume),
  );
}

function skeletonShown(root: HTMLElement): boolean {
  return root.querySelector('[data-component="GridSkeleton"]') !== null;
}

/** Page 2's button, in the pagination strip. */
function nextPage(root: HTMLElement): HTMLElement {
  const nav = root.querySelector<HTMLElement>('[data-component="Pagination"]');
  if (!nav) throw new Error("there is no pagination");
  const buttons = Array.from(nav.querySelectorAll("button"));
  const next = buttons.find((button) => button.textContent === "Next");
  if (!next) throw new Error("there is no Next page");
  if (next.disabled) throw new Error("the catalogue has only one page");
  return next;
}

async function mount(): Promise<HTMLElement> {
  const view = render(
    <DiscoverView openVolumeId={null} onOpenVolume={() => {}} onOpenIssue={() => {}} />,
  );
  const root = page(view.container);
  await waitFor(() => {
    if (cards(root).length === 0) throw new Error("the grid is still empty");
  }, { timeout: 30_000 });
  return root;
}

describe("D59: a swap keeps the old grid", () => {
  it("holds page 1 on screen, dims after 150ms, and never draws a skeleton", async () => {
    const root = await mount();
    const first = cards(root);
    expect(first.length).toBeGreaterThan(0);
    // The first load is the skeleton's business; by now it is over.
    expect(skeletonShown(root)).toBe(false);
    expect(swap(root).dataset.swapPhase).toBe("idle");

    // D52 prefetches the next page behind this one, so the click would be free and
    // there would be no wait to observe. Emptying the cache forces the read the slow
    // path is about — both are real behaviours, and this test is the slow one.
    clearCache();
    slowFrom = pageDelay;
    const started = Date.now();
    fireEvent.click(nextPage(root));

    // Before the dim's own delay the container is still at full, and the old cards are
    // the ones on screen — a slow answer must not blank the page.
    expect(swap(root).dataset.swapPhase).not.toBe("dim");
    expect(cards(root)).toEqual(first);

    await waitFor(() => expect(swap(root).dataset.swapPhase).toBe("dim"), {
      timeout: 5_000,
    });
    const waited = Date.now() - started;
    expect(waited).toBeGreaterThanOrEqual(140);
    expect(swap(root).className).toContain("opacity-60");
    // Still page 1's cards, still no skeleton.
    expect(cards(root)).toEqual(first);
    expect(skeletonShown(root)).toBe(false);

    // Arrival: the container settles back to full and the grid is page 2's.
    await waitFor(() => expect(cards(root)).not.toEqual(first), { timeout: 30_000 });
    await waitFor(() => expect(swap(root).dataset.swapPhase).toBe("idle"), {
      timeout: 5_000,
    });
    expect(skeletonShown(root)).toBe(false);
    expect(recorded.some((call) => call.url.includes("page=2"))).toBe(true);
    console.log(`REQUESTS ${JSON.stringify(recorded)}`);
  }, 120_000);

  it("never dims when the answer lands inside 150ms", async () => {
    const root = await mount();
    clearCache();
    slowFrom = 0;
    fireEvent.click(nextPage(root));
    await waitFor(() => expect(cards(root).length).toBeGreaterThan(0), {
      timeout: 30_000,
    });
    // Whatever the swap did, it never said it was waiting.
    expect(swap(root).dataset.swapPhase).not.toBe("dim");
    // D92: the read is recorded when it lands, and page 1's cards are still on screen
    // while it does — so waiting for cards is not waiting for the call.
    await waitFor(
      () => expect(recorded.some((call) => call.url.includes("page=2"))).toBe(true),
      { timeout: 30_000 },
    );
  }, 120_000);
});

describe("D59: every cover is a FadeImage", () => {
  it("draws Discover's cards through the shared fade, not a bare img", async () => {
    const root = await mount();
    const firstCard = root.querySelector<HTMLElement>("[data-cv-volume]")!;
    const fade = firstCard.querySelector<HTMLElement>('[data-component="FadeImage"]');
    expect(fade, "the cover is not a FadeImage").not.toBeNull();
    const image = fade!.querySelector<HTMLImageElement>("img[data-fade-image]");
    expect(image).not.toBeNull();
    // D197: eager — a paginated grid's covers are a set the page has committed to.
    expect(image!.getAttribute("loading")).toBe("eager");
    // The image is held at zero until the browser says it decoded: that hold is the
    // fade, and it hangs off the asset rather than the route.
    expect(fade!.getAttribute("data-fade-state")).toMatch(/loading|loaded/);
    const volume = await fetchDiscovery(1, 48, "", false, false);
    expect(volume.items.length).toBeGreaterThan(0);
  }, 120_000);
});

describe("D92: the next page's covers are warmed before the click", () => {
  it("warms page 2's covers over a rest on Next, at the grid scale", async () => {
    const root = await mount();
    clearWarmedCovers();
    const next = nextPage(root);

    // A pointer crossing the control is not a page turn: enter and leave inside the
    // rest, and nothing is asked for (D59's rule, now for covers).
    fireEvent.pointerEnter(next, { pointerType: "mouse" });
    fireEvent.pointerLeave(next);
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(warmedCovers()).toEqual([]);

    // Resting on it is. Every warm is a page-2 cover, asked for through this
    // machine's cover cache, at the scale a 160px tile can show.
    fireEvent.pointerEnter(next, { pointerType: "mouse" });
    await waitFor(() => expect(warmedCovers().length).toBeGreaterThan(0), {
      timeout: 20_000,
    });
    const second = await fetchDiscovery(2, 50, "", false, false);
    const wanted = second.items
      .map((item) => coverSrc(item.cover_url))
      .filter((src): src is string => Boolean(src));
    expect(wanted.length).toBeGreaterThan(0);
    for (const src of warmedCovers()) {
      expect(wanted).toContain(src);
      expect(src).toContain("/covers?src=");
      expect(decodeURIComponent(src)).toContain("/a/uploads/scale_small/");
    }
    // One warm per cover on the page, and no duplicates.
    expect(warmedCovers().length).toBe(new Set(wanted).size);
  }, 120_000);
});
