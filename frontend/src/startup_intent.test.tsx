/**
 * P6a: signed-in Library startup spends requests on the visible gallery and the
 * unread bell only. Every other screen warms on navigation intent — a hover or a
 * focus — instead of competing at startup (D52 revised: the unconditional boot
 * prefetch of History, Discover and Editions is gone).
 *
 * The claim is about what the browser puts on the wire, so the recorder is a
 * pass-through: every request still goes to the uvicorn process the runner
 * started, and the assertions read the URLs it saw. The real `App` is mounted,
 * so the requests counted here are the ones a browser puts on the wire. Nothing
 * is stubbed.
 *
 * What is pinned:
 *
 * 1. Default startup (a bare address, no hash) and a direct `#/library` link
 *    each ask for exactly the gallery read and the bell's unread count — no
 *    unsolicited History, Discover or Editions read, no `page_size=48` request,
 *    and never the full shelf (P1).
 * 2. A direct route still makes its own read: `#/history` asks for its months,
 *    `#/discover` asks for its first page at the real page size 50 and warms
 *    page 2 behind it.
 * 3. The first navigation without intent (a click with no hover or focus
 *    first) costs the view's own cold read and nothing before the click.
 * 4. The first navigation with intent (a hover that warms, then the click)
 *    finds the body already cached at click time; the click itself costs only
 *    the one background revalidate, and the next-page warming still fires.
 *
 * Each test prints one P6A-MEASURE line; the python wrapper gate-checks them.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import App from "./App";
import { apiUrl, setApiBaseUrl, setSessionToken } from "./api";
import { clear, isCached } from "./lib/cache";
import { at, requireEnv } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;

type Recorded = { method: string; url: string };

const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

/** Every request the wrapper started and has not seen finish, and how many it has started in total. */
const inflight = new Set<Promise<unknown>>();
let calls = 0;

function count(match: string): number {
  return recorded.filter((call) => call.url.includes(match)).length;
}

/** Calls that land on exactly this path: `/library` is a prefix of `/library/gallery`. */
function countPath(path: string): number {
  return recorded.filter((call) => call.url.endsWith(path)).length;
}

/**
 * Calls on the Discover catalogue path carrying this query substring. Scoped to
 * the path because the Editions list asks the same `page=1&page_size=50` shape
 * on its own URL, and the claim here is about Discover's reads only.
 */
function countDiscover(match: string): number {
  return recorded.filter(
    (call) => call.url.includes("/discovery/volumes?") && call.url.includes(match),
  ).length;
}

/** The Discover first page at the size the view itself asks with. */
const DISCOVER_PAGE_1 = "/discovery/volumes?page=1&page_size=50&on_shelf=false&ongoing=false";

function measure(caseName: string, numbers: Record<string, number | boolean>): void {
  process.stdout.write(`P6A-MEASURE ${JSON.stringify({ case: caseName, ...numbers })}\n`);
}

beforeEach(() => {
  // `setApiBaseUrl` also clears the store, so every test starts cold.
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  if (token) setSessionToken(token);
  recorded.length = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls += 1;
    recorded.push({ method: (init?.method ?? "GET").toUpperCase(), url });
    const work = realFetch(input as RequestInfo, init);
    inflight.add(work);
    void work.then(
      () => inflight.delete(work),
      () => inflight.delete(work),
    );
    return work;
  }) as typeof fetch;
});

/**
 * Wait until no request the wrapper started is still moving and none starts anew,
 * so the counted set is the whole startup, not the part that happened to land first.
 */
async function drain(timeout = 15_000): Promise<void> {
  const started = Date.now();
  for (;;) {
    while (inflight.size > 0) {
      await Promise.allSettled([...inflight]);
      if (Date.now() - started > timeout) {
        throw new Error("drain: requests never settled");
      }
    }
    const mark = calls;
    await new Promise((resolve) => setTimeout(resolve, 100));
    if (inflight.size === 0 && calls === mark) return;
    if (Date.now() - started > timeout) {
      throw new Error("drain: requests keep starting");
    }
  }
}

afterEach(async () => {
  cleanup();
  await drain();
  clear();
  globalThis.fetch = realFetch;
  setSessionToken("");
  window.history.replaceState(null, "", "/index.html#/library");
});

/** Mount the real app at an address and wait for the named view to paint. */
async function mountAt(hash: string, panel: string) {
  at(hash);
  const view = render(<App />);
  await waitFor(
    () => {
      const found = document.querySelector(`[data-view-panel="${panel}"]`);
      if (!found) throw new Error(`the ${panel} panel never rendered`);
      return found;
    },
    { timeout: 30_000 },
  );
  return view;
}

/** The startup request set the claim allows: the gallery and the bell, nothing else. */
function expectGalleryAndBellOnly(caseName: string): void {
  expect(count("/library/gallery"), "gallery reads").toBe(1);
  expect(count("/notifications/unread-count"), "bell count reads").toBe(1);
  expect(count("/history/months"), "unsolicited History reads").toBe(0);
  expect(count("/discovery/volumes"), "unsolicited Discover reads").toBe(0);
  expect(count("/editions?"), "unsolicited Editions reads").toBe(0);
  expect(count("page_size=48"), "unused size-48 requests").toBe(0);
  // P1: the exact /library path stays off the wire on a fresh visit.
  expect(countPath("/library"), "full shelf reads").toBe(0);
  measure(caseName, {
    gallery: count("/library/gallery"),
    bell: count("/notifications/unread-count"),
    history: count("/history/months"),
    discover: count("/discovery/volumes"),
    editions: count("/editions?"),
    pageSize48: count("page_size=48"),
    shelf: countPath("/library"),
  });
}

describe("P6a: Library startup spends requests on the gallery and the bell only", () => {
  it("the default startup (a bare address) asks for nothing else", async () => {
    // No hash at all: the router folds a bare address onto the Library (HOME).
    await mountAt("", "library");
    await drain();
    expectGalleryAndBellOnly("default-startup");
  }, 240_000);

  it("a direct #/library link asks for nothing else", async () => {
    await mountAt("#/library", "library");
    await drain();
    expectGalleryAndBellOnly("direct-library");
  }, 240_000);
});

describe("P6a: direct routes keep their own reads", () => {
  it("a direct #/history link asks for its own months", async () => {
    await mountAt("#/history", "history");
    await drain();
    expect(count("/history/months")).toBeGreaterThanOrEqual(1);
    measure("direct-history", { historyMonths: count("/history/months") });
  }, 240_000);

  it("a direct #/discover link asks page 1 at the real size 50, warms page 2, and never asks 48", async () => {
    await mountAt("#/discover", "discover");
    await drain();
    expect(count("page_size=48"), "unused size-48 requests").toBe(0);
    expect(countDiscover("page=1&page_size=50"), "page 1 at size 50").toBeGreaterThanOrEqual(1);
    // D52's next-page warming is the view's own and stays.
    expect(countDiscover("page=2&page_size=50"), "next-page warming").toBeGreaterThanOrEqual(1);
    measure("discover-direct", {
      pageSize48: count("page_size=48"),
      page1Size50: countDiscover("page=1&page_size=50"),
      page2Size50: countDiscover("page=2&page_size=50"),
    });
  }, 240_000);
});

describe("P6a: the first navigation, with and without intent", () => {
  function discoverLink(): HTMLAnchorElement {
    const found = document.querySelector<HTMLAnchorElement>('a[data-view="discover"]');
    if (!found) throw new Error("the Discover nav link never rendered");
    return found;
  }

  it("without intent the click costs the view's own cold read and nothing before it", async () => {
    await mountAt("#/library", "library");
    await drain();
    const before = count("/discovery/volumes");
    expect(before, "Discover reads before the click").toBe(0);

    // A click with no hover or focus first: no intent ran, so nothing warmed.
    fireEvent.click(discoverLink());
    await waitFor(
      () => {
        const found = document.querySelector('[data-view-panel="discover"]');
        if (!found) throw new Error("the Discover panel never rendered");
        return found;
      },
      { timeout: 30_000 },
    );
    await drain();

    // The view's own read is the one cold request; the next-page warming follows it.
    expect(countDiscover("page=1&page_size=50"), "page 1 reads after the click").toBe(1);
    expect(countDiscover("page=2&page_size=50"), "next-page warming").toBeGreaterThanOrEqual(1);
    measure("nav-without-intent", {
      beforeClick: before,
      page1AfterClick: countDiscover("page=1&page_size=50"),
      page2: countDiscover("page=2&page_size=50"),
    });
  }, 240_000);

  it("with intent the hover warms the page and the click finds the body already cached", async () => {
    await mountAt("#/library", "library");
    await drain();
    const user = userEvent.setup();

    // The hover is the intent: the nav warms the route before the click.
    await user.hover(discoverLink());
    await waitFor(() => expect(countDiscover("page=1&page_size=50")).toBe(1), { timeout: 30_000 });
    await drain();
    const cachedAtClick = isCached(apiUrl(DISCOVER_PAGE_1));
    expect(cachedAtClick, "the warmed body is cached at click time").toBe(true);

    fireEvent.click(discoverLink());
    await waitFor(
      () => {
        const found = document.querySelector('[data-view-panel="discover"]');
        if (!found) throw new Error("the Discover panel never rendered");
        return found;
      },
      { timeout: 30_000 },
    );
    await drain();

    // The click itself cost only the one background revalidate of the warmed
    // read (serve stale, refresh behind); the next-page warming still fires.
    expect(countDiscover("page=1&page_size=50"), "page 1 reads across hover and click").toBe(2);
    expect(countDiscover("page=2&page_size=50"), "next-page warming").toBeGreaterThanOrEqual(1);
    measure("nav-with-intent", {
      beforeClick: 1,
      cachedAtClick,
      page1Total: countDiscover("page=1&page_size=50"),
      page2: countDiscover("page=2&page_size=50"),
    });
  }, 240_000);
});
