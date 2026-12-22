/**
 * D52, end to end: the cache in front of the real API, with the real views on top.
 *
 * The claim is about what the browser puts on the wire, so the recorder is a
 * pass-through: every request still goes to the uvicorn process the driver started,
 * and the assertions read the URLs it saw and the bodies the app got back. Nothing
 * here is stubbed.
 *
 * What is pinned:
 *
 * 1. A repeat read is served from the store — it resolves with the body already in
 *    hand — and exactly one revalidate follows it.
 * 2. A prefetch of a cached URL sends nothing at all, which is what makes hovering a
 *    row of cards one call per target.
 * 3. A successful write clears the store: the next read goes to the server again.
 * 4. The fetch-status poller is never cached: D43 watches it, and a remembered answer
 *    would freeze the counter.
 * 5. A failed read is never remembered.
 * 6. Hovering a History issue pill warms that issue's page, and hovering it again
 *    sends nothing; the click then lands on a URL the app already holds.
 * 7. Mounting the app asks for the route's own reads — the gallery and the
 *    bell's unread count — and nothing else (P6a, D52 revised: no unsolicited
 *    History, Discover or Editions read at startup, no size-48 request), and
 *    never the full shelf (P1).
 * 8. Discover asks for page 2 once page 1 has painted.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  fetchLibrary,
  fetchLibraryGallery,
  fetchStatus,
  fetchVolumePage,
  markIssueRead,
  setApiBaseUrl,
  setSeriesFavourite,
  setSessionToken,
  unmarkIssueRead,
} from "./api";
import { cached, clear, intent } from "./lib/cache";
import { LibraryPage } from "./LibraryPage";
import { at, requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const seriesForWrite = Number(process.env.LONGBOX_TEST_SERIES ?? "0");
// D73: an issue with no read mark, which the read-race test marks and unmarks.
const readIssue = Number(process.env.LONGBOX_TEST_READ_ISSUE ?? "0");

type Recorded = { method: string; url: string };

const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

/**
 * D73: one response held back, so a write can land while a read is on its way.
 *
 * `match` is the tail of the URL to hold, `until` the promise the test resolves once
 * the write has settled. One gate at a time, and it clears itself, so a test cannot
 * leave a request hanging by accident. `release` lets the afterEach open a gate a
 * failed test left shut, so the drain below never waits on nobody.
 */
let gate: { match: string; until: Promise<void>; release?: () => void } | null = null;

/** The release of a gate a request is currently held on, if one is. */
let heldRelease: (() => void) | null = null;

/**
 * Every request the wrapper started and has not seen finish, and how many it has
 * started in total. `drain` reads both: a test must not end with a read still on
 * its way, because the next test's `clear()` would turn that read's answer into a
 * D73 retry landing in the next test's log — warm()'s 3-instead-of-2.
 */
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
 * Two reads of one address: the cold one goes to the server, the second is served
 * from the store with exactly one revalidate behind it.
 */
async function warm(): Promise<void> {
  await fetchLibraryGallery();
  await fetchLibraryGallery();
  await wait(() => expect(count("/library/gallery")).toBe(2));
}

/** The request an in-app address costs, per `lib/routes.ts`'s own mapping. */
function requestPath(href: string): string {
  const match = /^#\/(volumes|issues|characters|creators)\/(\d+)$/.exec(href);
  if (!match) throw new Error(`no prefetch route for ${href}`);
  const [, kind, id] = match;
  if (kind === "volumes") return `/volumes/${id}/page`;
  if (kind === "issues") return `/issues/${id}/detail`;
  return `/${kind}/${id}`;
}

beforeEach(() => {
  // `setApiBaseUrl` also clears the store, so every test starts cold.
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  if (token) setSessionToken(token);
  recorded.length = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls += 1;
    recorded.push({
      method: (init?.method ?? "GET").toUpperCase(),
      url,
    });
    // The server answers first, then the response is held: D73's race is a body that
    // was already true of the database arriving after a write changed it, so the delay
    // has to sit between the answer and the caller, not in front of the request.
    const work = (async () => {
      const response = await realFetch(input as RequestInfo, init);
      if (gate && url.endsWith(gate.match)) {
        const held = gate;
        gate = null;
        heldRelease = held.release ?? null;
        await held.until;
        heldRelease = null;
      }
      return response;
    })();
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
 * so a test never hands the next one a read in flight.
 *
 * Quiescence rather than a fixed sleep: after the last response arrives, a D73
 * retry can still be issued from the turns that read its body, so the all-clear
 * needs a full beat of the queue with no new call in it. Bounded, and loud when
 * it bounds out — a request that never answers is a broken test, not a slow one.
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
  // Open anything still held before draining, so a failed test cannot leave the
  // drain waiting on a gate nobody will open.
  heldRelease?.();
  heldRelease = null;
  gate = null;
  // Drain before `clear()`: the epoch bump arms a D73 retry on any read still
  // on its way, and that retry would land in the next test's log.
  await drain();
  clear();
  globalThis.fetch = realFetch;
  setSessionToken("");
});

describe("D52: reads, writes and intent", () => {
  it("serves a repeat read from the store and revalidates once behind it", async () => {
    const first = await fetchLibraryGallery();
    expect(count("/library/gallery")).toBe(1);

    // The second read answers from memory, and one revalidate follows it.
    const second = await fetchLibraryGallery();
    expect(second).toEqual(first);
    await wait(() => expect(count("/library/gallery")).toBe(2));

    // A third, asked while that revalidate is moving, joins it: still two.
    await fetchLibraryGallery();
    expect(count("/library/gallery")).toBe(2);
  }, 120_000);

  it("sends nothing for a prefetch of a URL it already holds", async () => {
    await warm();
    const before = count("/library/gallery");

    intent(() => fetchLibraryGallery());
    // Give a wrong answer the chance to arrive: this is the "no-op" half of the claim.
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(count("/library/gallery")).toBe(before);
    expect(cached(`${requireEnv(apiBase, "LONGBOX_API_BASE")}/library/gallery`)).toBeDefined();
  }, 120_000);

  it("clears the store when a write succeeds", async () => {
    await warm();

    // Un-favouriting is a DELETE: it succeeds and changes no row, which is what this
    // needs — a write, without a write's footprint.
    expect(seriesForWrite).toBeGreaterThan(0);
    await setSeriesFavourite(seriesForWrite, false);
    expect(recorded.some((call) => call.method === "DELETE")).toBe(true);

    await fetchLibraryGallery();
    // The read came from memory again (the body was served) — but the write emptied
    // the store first, so it went out a third time.
    await wait(() => expect(count("/library/gallery")).toBeGreaterThanOrEqual(3));
  }, 120_000);

  it("never caches the poller", async () => {
    await fetchStatus();
    await fetchStatus();
    expect(count("/fetches/status")).toBe(2);
  }, 120_000);

  it("never remembers a failure", async () => {
    await expect(fetchVolumePage(999_999_999)).rejects.toThrow();
    await expect(fetchVolumePage(999_999_999)).rejects.toThrow();
    expect(count("/volumes/999999999/page")).toBe(2);
  }, 120_000);

  it("warms a page on hover, and nothing more on a second hover", async () => {
    const user = userEvent.setup();
    at("#/history");
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    // The view belongs to the shell, not to the address: History is a tab. Its newest
    // month opens with it (D22), and each group row's name is already a link out
    // (D39) — so there is an address to hover without expanding anything.
    await user.click(await screen.findByRole("link", { name: "History" }));
    const door = await wait(() => {
      // D70: the nav is anchors too, so look inside the view for its own links —
      // the first `#/` on the page is now the Library nav item.
      const found = view.container.querySelector<HTMLAnchorElement>(
        '[data-view-panel="history"] a[href^="#/"]',
      );
      if (!found) throw new Error("no in-app link on the History view");
      return found;
    });
    const path = requestPath(door.getAttribute("href") ?? "");

    await user.hover(door);
    const stored = `${requireEnv(apiBase, "LONGBOX_API_BASE")}${path}`;
    // Exactly one call, and its body lands in the store: the click will be served.
    await wait(() => expect(count(path)).toBe(1));
    await wait(() => expect(cached(stored)).toBeDefined());

    // Hovering it again is free: the store already holds that address.
    await user.hover(door);
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(count(path)).toBe(1);
  }, 240_000);

  it("asks for the gallery and the bell only once the app has mounted, and never the full shelf", async () => {
    at("#/library");
    // App is the real shell. P6a (D52 revised): startup spends requests on the
    // visible gallery and the bell's unread count only — no unsolicited History,
    // Discover or Editions read competes at startup, and no size-48 request
    // exists; other screens warm on navigation intent instead. P1: the full
    // shelf is not one of the startup reads either.
    const { default: App } = await import("./App");
    render(<App />);

    await wait(() => expect(count("/library/gallery")).toBeGreaterThanOrEqual(1));
    // Let every startup request fire and settle before counting the zeros.
    await drain();
    expect(count("/notifications/unread-count")).toBeGreaterThanOrEqual(1);
    expect(count("/history/months")).toBe(0);
    expect(count("/discovery/volumes")).toBe(0);
    expect(count("/editions?")).toBe(0);
    expect(count("page_size=48")).toBe(0);
    // The exact /library path stays off the wire on a fresh visit (P1); the
    // gallery above is a different path that happens to share the prefix.
    expect(countPath("/library")).toBe(0);
  }, 240_000);

  it("prefetches Discover's second page behind the first", async () => {
    at("#/discover");
    render(<LibraryPage data={await fetchLibrary()} />);
    await wait(() => expect(count("/discovery/volumes")).toBeGreaterThanOrEqual(1));
    await wait(() => expect(count("page=2")).toBeGreaterThanOrEqual(1));
  }, 240_000);
});

/**
 * D73's read-layer half: the body a view is handed is never older than the last write.
 *
 * The race in one sentence: a read starts, a write lands, and the read's body — which
 * cannot know about the write — arrives afterwards and is put on screen, so the card
 * goes back to the value the press replaced. The store already refused to *remember*
 * such a body; this pins that the caller never receives it either: the read asks once
 * more, in the world the write made.
 *
 * The write is real (`PUT /issues/<id>/read`), the read is real (`GET /library`), and
 * the delay sits between the server's answer and the caller — nothing is stubbed.
 */
describe("D73: a read that crossed a write", () => {
  it("asks again instead of handing back a body that predates the write", async () => {
    requireEnv(apiBase, "LONGBOX_API_BASE");
    expect(readIssue).toBeGreaterThan(0);

    // Cold, and known-unread: the driver picked an issue with no mark.
    clear();
    recorded.length = 0;
    const before = await fetchLibrary();
    const target = before.issues.find((issue) => issue.canonical_issue_id === readIssue);
    expect(target?.read).toBe(false);

    // The read that will be held: it answers from the database as it is now.
    let releaseHold = () => {};
    const until = new Promise<void>((resolve) => {
      releaseHold = resolve;
    });
    clear();
    recorded.length = 0;
    gate = { match: "/library", until, release: releaseHold };
    const slow = fetchLibrary();
    await wait(() => expect(countPath("/library")).toBe(1));

    // The write lands while the read's body is in flight.
    await markIssueRead(readIssue);
    expect(countPath("/library")).toBe(1);
    // The held body arrives now, describing a library where the issue is unread.
    releaseHold();
    const body = await slow;

    // It is not the caller's answer: the read asked again, and what came back is the
    // library the write made.
    await wait(() => expect(countPath("/library")).toBe(2));
    const delivered = body.issues.find((issue) => issue.canonical_issue_id === readIssue);
    expect(delivered?.read).toBe(true);

    // Leave the row exactly as it was found; the driver's fixture also restores it.
    await unmarkIssueRead(readIssue);
  }, 240_000);
});
