/**
 * P3: the bell fetches only the unread count on ordinary navigation.
 *
 * The claim, pinned here against the real uvicorn the Python half spawns
 * (seeded events named through the environment) and, for the gate case,
 * against a stubbed fetch with the real App mounted:
 *
 * 1. On an ordinary route the header asks GET /notifications/unread-count —
 *   one fresh count, never the event stream — and every route change asks the
 *   server again: no cache, no duplicate, and an out-of-band event shows on
 *   the next change.
 * 2. The inbox and Up Next keep their one full stream read and report its
 *   count; the header asks nothing extra on those routes.
 * 3. A current-session refusal on the count read raises the gate, exactly
 *   like any other protected read.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render } from "@testing-library/react";

import App from "./App";
import {
  fetchLibrary,
  fetchNotifications,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import {
  at,
  recorded,
  recordFetch,
  requireEnv,
  stopRecording,
  wait,
} from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const expectedUnread = Number(process.env.LONGBOX_TEST_UNREAD_EXPECTED ?? "0");
const control = process.env.LONGBOX_TEST_UNREAD_CONTROL ?? "";

const realFetch = globalThis.fetch.bind(globalThis);

/** GETs to the count endpoint — the only notification read P3 allows here. */
function countGets() {
  return recorded.filter(
    (call) =>
      call.method === "GET" &&
      call.url === `${apiBase}/notifications/unread-count`,
  );
}

/** GETs to the event stream with its limit query. */
function streamGets() {
  return recorded.filter(
    (call) =>
      call.method === "GET" &&
      call.url.startsWith(`${apiBase}/notifications?`),
  );
}

/** GETs to Up Next's bounded reading-list preview. */
function previewGets() {
  return recorded.filter(
    (call) =>
      call.method === "GET" && call.url === `${apiBase}/lists/previews`,
  );
}

/** GETs to the bare stream path (no query) — never a read the app makes. */
function bareStreamGets() {
  return recorded.filter(
    (call) =>
      call.method === "GET" && call.url === `${apiBase}/notifications`,
  );
}

function badgeText(root: ParentNode = document): string | null {
  const badge = root.querySelector<HTMLElement>("[data-notification-badge]");
  return badge ? (badge.textContent ?? "").trim() : null;
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  window.history.replaceState(null, "", "/index.html#/library");
  recordFetch();
});

afterEach(() => {
  cleanup();
  stopRecording();
  setSessionToken("");
});

describe("P3: the bell on ordinary navigation", () => {
  it("asks only the fresh unread count on every route change, never the event stream", async () => {
    const stream = await fetchNotifications();
    expect(stream.unread_count).toBe(expectedUnread);
    // The read above is this test's own baseline, not the page's: restart the
    // recorder so only the mounted page's calls are counted.
    recordFetch();

    at("#/library");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await wait(() => {
      expect(badgeText(view.container)).toBe(String(expectedUnread));
    }, 60_000);

    // One count read and no event read: the bell never loads the stream here.
    expect(countGets()).toHaveLength(1);
    expect(countGets()[0].status).toBe(200);
    expect(streamGets()).toHaveLength(0);
    expect(bareStreamGets()).toHaveLength(0);

    // Every ordinary route change asks the server again — no cache, and never
    // a second request for the same change.
    window.location.hash = "#/discover";
    await wait(() => expect(countGets()).toHaveLength(2), 60_000);
    window.location.hash = "#/history";
    await wait(() => expect(countGets()).toHaveLength(3), 60_000);
    expect(streamGets()).toHaveLength(0);
    expect(bareStreamGets()).toHaveLength(0);
    for (const call of countGets()) {
      expect(call.status).toBe(200);
    }
    await wait(() => {
      expect(badgeText(view.container)).toBe(String(expectedUnread));
    });
  }, 120_000);

  it("shows an out-of-band event on the next route change", async () => {
    requireEnv(control, "LONGBOX_TEST_UNREAD_CONTROL");
    at("#/library");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await wait(() => {
      expect(badgeText(view.container)).toBe(String(expectedUnread));
    }, 60_000);
    expect(countGets()).toHaveLength(1);

    // The server changes out of band: one more unread event lands in the copy
    // after the bell has already read the old count.
    const inserted = await realFetch(`${control}/insert`, { method: "POST" });
    expect(inserted.ok).toBe(true);
    try {
      window.location.hash = "#/discover";
      await wait(() => {
        expect(badgeText(view.container)).toBe(String(expectedUnread + 1));
      }, 60_000);
      expect(countGets()).toHaveLength(2);
      expect(streamGets()).toHaveLength(0);
    } finally {
      await realFetch(`${control}/cleanup`, { method: "POST" });
    }
  }, 120_000);
});

describe("P3: the inbox and Up Next keep one stream read", () => {
  it("make one full stream read each and never an extra count read", async () => {
    at("#/notifications");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="notifications"]',
      );
      if (!found) throw new Error("the inbox never rendered");
      return found;
    }, 60_000);
    await wait(() => {
      expect(badgeText(view.container)).toBe(String(expectedUnread));
    }, 60_000);

    // The view's own single stream read reports the count; the header adds
    // nothing on this route.
    expect(streamGets()).toHaveLength(1);
    expect(streamGets()[0].url).toMatch(/\/notifications\?limit=50$/);
    expect(streamGets()[0].status).toBe(200);
    expect(countGets()).toHaveLength(0);
    expect(bareStreamGets()).toHaveLength(0);

    window.location.hash = "#/up-next";
    await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="up-next"]',
      );
      if (!found) throw new Error("Up Next never rendered");
      return found;
    }, 60_000);
    await wait(() => expect(streamGets()).toHaveLength(2), 60_000);
    // A recorded call appears only after its real response arrives. Drain the
    // preview before the next test changes the cache epoch and fetch stub.
    await wait(() => expect(previewGets()).toHaveLength(1), 60_000);
    expect(previewGets()[0].status).toBe(200);
    expect(countGets()).toHaveLength(0);
    expect(bareStreamGets()).toHaveLength(0);
    await wait(() => {
      expect(badgeText(view.container)).toBe(String(expectedUnread));
    }, 60_000);
  }, 120_000);
});

describe("P3: the gate and the count read", () => {
  it("a current-session refusal on the count read raises the gate", async () => {
    // A fully stubbed server with the real App mounted: the session expires
    // server-side under the token the client still holds, and the route
    // change's fresh count read is the refusal that must raise the gate.
    const TOKEN = "p3-test-token";
    const refused: string[] = [];
    let expired = false;

    function json(body: unknown, status = 200) {
      const text = JSON.stringify(body);
      return {
        ok: status >= 200 && status < 300,
        status,
        json: async () => JSON.parse(text),
        text: async () => text,
      };
    }

    setApiBaseUrl("");
    setSessionToken(TOKEN);
    globalThis.fetch = (async (
      input: RequestInfo | URL,
      init?: RequestInit,
    ) => {
      const url = String(input);
      const path = url.split("?")[0];
      if (path === "/session") {
        return json({ in_session: true, expires_at: "", token: TOKEN });
      }
      if (expired) {
        refused.push(url);
        return json({ detail: "no session" }, 401);
      }
      if (path === "/library/gallery") {
        return json({
          volumes: [],
          tags: [],
          lists: [],
          total_issues: 0,
          total_read: 0,
        });
      }
      if (path === "/notifications/unread-count") {
        return json({ unread_count: 0 });
      }
      if (path === "/notifications") {
        return json({ events: [], unread_count: 0 });
      }
      // Everything else — a prefetch, a page this spec does not read — stays
      // in flight, because no assertion here is about what it answers.
      return new Promise(() => {});
    }) as typeof fetch;

    at("#/library");
    render(<App />);
    await wait(() => {
      const found = document.querySelector('[data-view-panel="library"]');
      if (!found) throw new Error("the library never rendered");
      return found;
    });
    expect(document.querySelector("[data-session-panel]")).toBeNull();

    // The session dies server-side; the next count read answers 401 under the
    // credential the client still holds, so the refusal is current.
    expired = true;
    window.location.hash = "#/discover";
    await wait(() => {
      const found = document.querySelector("[data-session-panel]");
      if (!found) {
        throw new Error("the count read's refusal did not raise the gate");
      }
      return found;
    });
    expect(
      refused.some((url) => url.endsWith("/notifications/unread-count")),
    ).toBe(true);
  }, 60_000);
});
