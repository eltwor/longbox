/**
 * P1: a fresh visit renders without GET /library, and the full shelf loads
 * only on demand for its two consumers — the Issues gallery and the edition
 * issue picker.
 *
 * Only `fetch` is replaced. The real `App`, the real `LibraryPage` and the real
 * hash router are mounted, so the requests counted here are the ones a browser
 * puts on the wire. `/library` and `/library/gallery` are different paths: the
 * claim is about the exact `/library` read, which P0 measured at 2,475,758
 * decoded bytes on every fresh visit.
 *
 * What is pinned:
 *
 * 1. Each of the seven routes — Library, Discover, History, Characters, an
 *    issue, a volume, Up Next — renders its own content while no request lands
 *    on the exact `/library` path.
 * 2. The gate needs no blocking read: a direct route's own refused request
 *    raises the unlock panel, and the unlock remounts the app so the route
 *    retries its own reads with the new token.
 * 3. The Issues gallery asks for the shelf exactly once, on demand, keeps
 *    hidden-series filtering, and a read toggle updates the card without
 *    refetching the shelf.
 * 4. The Editions tab and a book's pane open without the shelf; the picker's
 *    first keystroke asks for it, a failed read is said (not drawn as an empty
 *    shelf) and retried on the next keystroke, and the picker finds shelf
 *    issues.
 * 5. A refusal that arrives after a successful unlock — from a read that
 *    started under the old credential — does not relock the new session, while
 *    a refusal answering the current credential still raises the gate.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import App from "./App";
import { fetchMostRead, setApiBaseUrl, setSessionToken } from "./api";

const SECRET = "p1-test-secret";
const TOKEN = "p1-test-token";
const ISSUE_ID = 4200878;
const VOLUME_ID = 160511;
const EDITION_ID = 2205;

type Recorded = { method: string; url: string; token: string | null };

const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

/** The shelf the stub serves: one visible series, one hidden, one unlinked. */
const SHELF_ISSUES = [
  {
    canonical_issue_id: 101,
    canonical_series_id: 1,
    series_name: "52",
    issue_number: "1",
    title: "The Origin",
    cover_date: null,
    store_date: null,
    cover_url: null,
    read: false,
    read_at: null,
  },
  {
    canonical_issue_id: 102,
    canonical_series_id: 2,
    series_name: "Hidden Run",
    issue_number: "1",
    title: "",
    cover_date: null,
    store_date: null,
    cover_url: null,
    read: false,
    read_at: null,
  },
  {
    canonical_issue_id: 103,
    canonical_series_id: null,
    series_name: "Loose",
    issue_number: "7",
    title: "",
    cover_date: null,
    store_date: null,
    cover_url: null,
    read: false,
    read_at: null,
  },
];

const LIBRARY = { series: [], issues: SHELF_ISSUES, lists: [] };

/** The gallery answers which series are visible; the route tests use none. */
const GALLERY_EMPTY = {
  volumes: [],
  tags: [],
  lists: [],
  total_issues: 0,
  total_read: 0,
};
const GALLERY_VISIBLE = {
  volumes: [{ canonical_series_id: 1 }],
  tags: [],
  lists: [],
  total_issues: 3,
  total_read: 0,
};

const ISSUE_DETAIL = {
  canonical_issue_id: ISSUE_ID,
  canonical_series_id: 1,
  series_name: "52",
  issue_number: "1",
  title: "The Origin",
  cover_date: null,
  store_date: null,
  cover_url: null,
  read: false,
  read_at: null,
  on_shelf: true,
  characters: [],
  creators: [],
  editions: [],
};

const OWNED_EDITIONS = {
  owned_total: 1,
  shelf_total: 1,
  custom_total: 0,
  items: [
    {
      kind: "edition",
      edition_id: EDITION_ID,
      display_title: "52 Vol. 1",
      subtitle: null,
      kind_label: "Trade",
      issue_count: 12,
      read_issues: 3,
      cover: null,
      owned: true,
    },
  ],
};

const EDITION_CONTENTS = {
  kind: "edition",
  edition_id: EDITION_ID,
  display_title: "52 Vol. 1",
  subtitle: null,
  kind_label: "Trade",
  kind_word: "trade",
  kind_override: null,
  owned: true,
  issue_count: 0,
  read_issues: 0,
  cover_url: null,
  missing_cv: 0,
  groups: [],
};

function json(body: unknown, status = 200) {
  const text = JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => JSON.parse(text),
    text: async () => text,
  };
}

/** GETs that land on the exact `/library` path — never `/library/gallery`. */
function shelfReads(): Recorded[] {
  return recorded.filter(
    (call) => call.method === "GET" && call.url.split("?")[0] === "/library",
  );
}

function firstIndex(path: string): number {
  return recorded.findIndex((call) => call.url.split("?")[0] === path);
}

let unlocked = false;
let gated = false;
/** The server-side session died under a credential the client still holds. */
let expired = false;
let gallery: unknown = GALLERY_EMPTY;

function stubServer(options: { gated?: boolean; gallery?: unknown } = {}): void {
  recorded.length = 0;
  unlocked = false;
  gated = options.gated ?? false;
  expired = false;
  gallery = options.gallery ?? GALLERY_EMPTY;
  setApiBaseUrl("");
  setSessionToken("");
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const headers = new Headers(init?.headers);
    recorded.push({
      method,
      url,
      token: headers.get("X-Longbox-Token"),
    });
    const path = url.split("?")[0];

    if (path === "/session") {
      const body = JSON.parse(String(init?.body ?? "{}")) as { secret?: string };
      if (method === "POST" && body.secret === SECRET) {
        unlocked = true;
        return json({ in_session: true, expires_at: "", token: TOKEN });
      }
      return json({ detail: "wrong secret" }, 401);
    }
    if ((gated && !unlocked) || expired) {
      return json({ detail: "no session" }, 401);
    }

    if (path === "/library") return json(LIBRARY);
    if (path === "/library/gallery") return json(gallery);
    if (path === "/notifications") return json({ events: [], unread_count: 0 });
    if (path === "/notifications/unread-count") return json({ unread_count: 0 });
    if (path === "/history/months") {
      return json({ total_issues: 0, month_count: 0, months: [] });
    }
    if (path === "/reads/missing-cv") return json({ issues: [], count: 0 });
    if (path === "/discovery/volumes") {
      return json({ total: 0, page: 1, page_size: 50, items: [], ongoing_total: 0 });
    }
    if (path === "/characters/most-read") {
      return json({ total: 0, characters_read: 0, characters_on_shelf: 0, items: [] });
    }
    if (path === `/issues/${ISSUE_ID}/detail`) return json(ISSUE_DETAIL);
    if (path === `/issues/101/read` && method === "PUT") {
      return json({ canonical_issue_id: 101, read: true, read_at: "2026-12-21" });
    }
    if (path === "/lists") return json([]);
    if (path === "/lists/previews") return json([]);
    if (path === "/editions/owned") return json(OWNED_EDITIONS);
    if (path === "/editions/kinds") return json({ kinds: [] });
    if (path === `/editions/${EDITION_ID}/contents`) return json(EDITION_CONTENTS);

    // Everything else — a prefetch, a page this spec does not read — stays in
    // flight, because no assertion here is about what it answers.
    return new Promise(() => {});
  }) as typeof fetch;
}

/** Mount the app at an address, the way a bookmark or a reload does. */
function at(hash: string) {
  window.history.replaceState(null, "", `/index.html${hash}`);
  return render(<App />);
}

beforeEach(() => {
  stubServer();
});

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
  setSessionToken("");
  window.history.replaceState(null, "", "/index.html#/library");
});

describe("P1: a fresh visit renders without GET /library", () => {
  it("renders the Library from /library/gallery alone", async () => {
    at("#/library");
    // The gallery's own answer is the page's content: an empty shelf says so.
    await waitFor(() => {
      const found = document.querySelector('[data-view-panel="library"]');
      if (!found) throw new Error("the Library panel never rendered");
      if (!document.body.textContent?.includes("Your shelf is empty.")) {
        throw new Error("the gallery's answer never painted");
      }
      return found;
    });
    expect(firstIndex("/library/gallery")).toBeGreaterThanOrEqual(0);
    expect(shelfReads()).toHaveLength(0);
  });

  it("renders Discover from its own catalogue read", async () => {
    at("#/discover");
    await waitFor(() => {
      const found = document.querySelector('[data-view-panel="discover"]');
      if (!found) throw new Error("the Discover panel never rendered");
      return found;
    });
    expect(firstIndex("/discovery/volumes")).toBeGreaterThanOrEqual(0);
    expect(shelfReads()).toHaveLength(0);
  });

  it("renders History from its own months read", async () => {
    at("#/history");
    await waitFor(() => {
      const found = document.querySelector('[data-view-panel="history"]');
      if (!found) throw new Error("the History panel never rendered");
      return found;
    });
    expect(firstIndex("/history/months")).toBeGreaterThanOrEqual(0);
    expect(shelfReads()).toHaveLength(0);
  });

  it("renders Characters from its own most-read read", async () => {
    at("#/characters");
    await waitFor(() => {
      const found = document.querySelector('[data-view-panel="characters"]');
      if (!found) throw new Error("the Characters panel never rendered");
      return found;
    });
    expect(firstIndex("/characters/most-read")).toBeGreaterThanOrEqual(0);
    expect(shelfReads()).toHaveLength(0);
  });

  it("renders an issue from its own detail read", async () => {
    at(`#/issues/${ISSUE_ID}`);
    await waitFor(() => {
      const found = document.querySelector(`[data-issue-panel="${ISSUE_ID}"]`);
      if (!found) throw new Error("the issue panel never rendered");
      return found;
    });
    expect(firstIndex(`/issues/${ISSUE_ID}/detail`)).toBeGreaterThanOrEqual(0);
    expect(shelfReads()).toHaveLength(0);
  });

  it("renders a volume from its own page read", async () => {
    at(`#/volumes/${VOLUME_ID}`);
    await waitFor(() => {
      const found = document.querySelector(`[data-volume-panel="${VOLUME_ID}"]`);
      if (!found) throw new Error("the volume panel never rendered");
      return found;
    });
    expect(firstIndex(`/volumes/${VOLUME_ID}/page`)).toBeGreaterThanOrEqual(0);
    expect(shelfReads()).toHaveLength(0);
  });

  it("renders Up Next from its own section reads", async () => {
    at("#/up-next");
    await waitFor(() => {
      const found = document.querySelector('[data-view-panel="up-next"]');
      if (!found) throw new Error("the Up Next panel never rendered");
      return found;
    });
    expect(firstIndex("/library/gallery")).toBeGreaterThanOrEqual(0);
    expect(firstIndex("/lists/previews")).toBeGreaterThanOrEqual(0);
    expect(firstIndex("/notifications")).toBeGreaterThanOrEqual(0);
    expect(firstIndex("/lists")).toBe(-1);
    expect(shelfReads()).toHaveLength(0);
  });
});

describe("P1: the gate, without a blocking read", () => {
  it("a direct route's own refusal raises the gate, and the unlock retries it", async () => {
    stubServer({ gated: true });
    const user = userEvent.setup();
    at(`#/issues/${ISSUE_ID}`);

    // The route's own read is refused, and that refusal — not a startup probe —
    // is what raises the panel.
    const panel = await waitFor(() => {
      const found = document.querySelector<HTMLElement>("[data-session-panel]");
      if (!found) throw new Error("the gate did not ask for the secret");
      return found;
    });
    expect(shelfReads()).toHaveLength(0);
    expect(firstIndex(`/issues/${ISSUE_ID}/detail`)).toBeGreaterThanOrEqual(0);

    // A wrong secret keeps the panel up and says so.
    const input = document.querySelector<HTMLInputElement>("[data-session-secret]")!;
    await user.type(input, "not-the-secret");
    await user.click(document.querySelector("[data-session-unlock]")!);
    await waitFor(() => {
      const error = document.querySelector("[data-session-error]");
      if (!error) throw new Error("a wrong secret said nothing");
      return error;
    });
    expect(panel.isConnected).toBe(true);

    // The right one opens the door, and the direct route retries its own read
    // with the token the gate just issued — no shelf read anywhere in it.
    await user.clear(input);
    await user.type(input, SECRET);
    await user.click(document.querySelector("[data-session-unlock]")!);
    await waitFor(() => {
      const found = document.querySelector(`[data-issue-panel="${ISSUE_ID}"]`);
      if (!found) throw new Error("the direct route never retried its read");
      return found;
    });
    expect(document.querySelector("[data-session-panel]")).toBeNull();
    const detailReads = recorded.filter(
      (call) => call.url.split("?")[0] === `/issues/${ISSUE_ID}/detail`,
    );
    expect(detailReads.length).toBeGreaterThanOrEqual(2);
    expect(detailReads[detailReads.length - 1].token).toBe(TOKEN);
    expect(shelfReads()).toHaveLength(0);
  });
});

describe("P1: a refusal is only as current as the credential that caused it", () => {
  it("a refusal arriving after the unlock does not relock the new session", async () => {
    stubServer({ gated: true });
    // One protected read is held back: it started under no credential and
    // answers 401 only after the unlock has completed — the late refusal the
    // generation guard exists for.
    let releaseHold: () => void = () => {};
    const until = new Promise<void>((resolve) => {
      releaseHold = resolve;
    });
    let lateRefusalDelivered = false;
    const stub = globalThis.fetch;
    let held = false;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (!held && url.split("?")[0] === `/issues/${ISSUE_ID}/detail`) {
        held = true;
        recorded.push({ method: "GET", url, token: null });
        await until;
        lateRefusalDelivered = true;
        return json({ detail: "no session" }, 401);
      }
      return stub(input, init);
    }) as typeof fetch;

    const user = userEvent.setup();
    at(`#/issues/${ISSUE_ID}`);

    // The gate rises on another read's refusal while the held one is still out.
    await waitFor(() => {
      const found = document.querySelector("[data-session-panel]");
      if (!found) throw new Error("the gate did not ask for the secret");
      return found;
    });

    // Unlock while the old read is still on its way. The remount retries the
    // route's own read with the new token, and it answers.
    const input = document.querySelector<HTMLInputElement>("[data-session-secret]")!;
    await user.type(input, SECRET);
    await user.click(document.querySelector("[data-session-unlock]")!);
    await waitFor(() => {
      const found = document.querySelector(`[data-issue-panel="${ISSUE_ID}"]`);
      if (!found) throw new Error("the direct route never retried its read");
      return found;
    });
    expect(document.querySelector("[data-session-panel]")).toBeNull();

    // The stale refusal lands now. It belongs to the credential its request
    // started under, not the one the session holds, so it must not relock.
    releaseHold();
    await waitFor(() => {
      if (!lateRefusalDelivered) throw new Error("the held refusal never arrived");
      return true;
    });
    // Give the refusal a full turn of the queue to raise the gate if it were
    // going to; the guard means nothing rises.
    await new Promise((resolve) => setTimeout(resolve, 150));
    expect(document.querySelector("[data-session-panel]")).toBeNull();
    expect(document.querySelector(`[data-issue-panel="${ISSUE_ID}"]`)).not.toBeNull();
  });

  it("a refusal answering the current credential still raises the gate", async () => {
    stubServer({ gated: true });
    const user = userEvent.setup();
    at("#/library");

    await waitFor(() => {
      const found = document.querySelector("[data-session-panel]");
      if (!found) throw new Error("the gate did not ask for the secret");
      return found;
    });
    const input = document.querySelector<HTMLInputElement>("[data-session-secret]")!;
    await user.type(input, SECRET);
    await user.click(document.querySelector("[data-session-unlock]")!);
    await waitFor(() => {
      const found = document.querySelector('[data-view-panel="library"]');
      if (!found) throw new Error("the library never arrived after the unlock");
      return found;
    });
    expect(document.querySelector("[data-session-panel]")).toBeNull();

    // The session expires server-side under the token the client still holds.
    // The next read that credential sends is refused — and that refusal is
    // current, so the gate must rise again.
    expired = true;
    await expect(fetchMostRead()).rejects.toThrow();
    await waitFor(() => {
      const found = document.querySelector("[data-session-panel]");
      if (!found) throw new Error("a current-session refusal did not relock");
      return found;
    });
  });
});

describe("P1: the shelf loads on demand for its two consumers", () => {
  it("the Issues gallery asks once, filters hidden series, and keeps read updates", async () => {
    stubServer({ gallery: GALLERY_VISIBLE });
    const user = userEvent.setup();
    at("#/issues");

    // The gallery's own mount is the one ask for the shelf.
    await waitFor(() => {
      const found = document.querySelector('[data-gallery-issue="101"]');
      if (!found) throw new Error("the visible shelf issue never rendered");
      return found;
    });
    expect(shelfReads()).toHaveLength(1);

    // Hidden-series filtering is the gallery's, and it still holds: the hidden
    // run and the series-less issue stay off the wall.
    expect(document.querySelector('[data-gallery-issue="102"]')).toBeNull();
    expect(document.querySelector('[data-gallery-issue="103"]')).toBeNull();

    // A read toggle updates the card from the write's own answer, and the
    // shelf is not refetched to do it.
    const toggle = document.querySelector<HTMLButtonElement>(
      '[data-gallery-issue="101"] [data-read-toggle]',
    )!;
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    await user.click(toggle);
    await waitFor(() => {
      const pressed = document.querySelector<HTMLButtonElement>(
        '[data-gallery-issue="101"] [data-read-toggle]',
      );
      if (pressed?.getAttribute("aria-pressed") !== "true") {
        throw new Error("the read toggle never flipped");
      }
      return pressed;
    });
    expect(shelfReads()).toHaveLength(1);
  });

  it("the Editions tab and pane open without the shelf; the picker's first keystroke asks for it", async () => {
    const user = userEvent.setup();
    at("#/editions");

    // The tab's own reads go out; the shelf is not one of them.
    await waitFor(() => {
      if (firstIndex("/editions/owned") < 0) throw new Error("owned never asked");
      return true;
    });
    expect(shelfReads()).toHaveLength(0);

    // Opening a book's pane asks for its contents — still not the shelf.
    await user.click(await screen.findByRole("button", { name: /52 Vol\. 1/ }));
    await waitFor(() => {
      const pane = document.querySelector(`[data-edition-pane="edition:${EDITION_ID}"]`);
      if (!pane) throw new Error("the book's pane never opened");
      return pane;
    });
    expect(firstIndex(`/editions/${EDITION_ID}/contents`)).toBeGreaterThanOrEqual(0);
    expect(shelfReads()).toHaveLength(0);

    // The picker's first keystroke is the need: the shelf is asked exactly
    // once, after the view's own reads, and the picker finds shelf issues.
    const filter = document.querySelector<HTMLInputElement>("#add-issue-filter")!;
    await user.type(filter, "52");
    await waitFor(() => {
      const pick = document.querySelector('[data-pick-issue="101"]');
      if (!pick) throw new Error("the picker found no shelf issue");
      return pick;
    });
    expect(shelfReads()).toHaveLength(1);
    expect(firstIndex("/editions/owned")).toBeLessThan(firstIndex("/library"));
  });

  it("the picker says the shelf failed and recovers on the next keystroke", async () => {
    stubServer();
    // The shelf read fails once, then answers.
    const stub = globalThis.fetch;
    let failures = 1;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.split("?")[0] === "/library" && failures > 0) {
        failures -= 1;
        recorded.push({ method: "GET", url, token: null });
        return json({ detail: "shelf unavailable" }, 500);
      }
      return stub(input, init);
    }) as typeof fetch;

    const user = userEvent.setup();
    at("#/editions");
    await user.click(await screen.findByRole("button", { name: /52 Vol\. 1/ }));
    await waitFor(() => {
      const pane = document.querySelector(`[data-edition-pane="edition:${EDITION_ID}"]`);
      if (!pane) throw new Error("the book's pane never opened");
      return pane;
    });
    const filter = document.querySelector<HTMLInputElement>("#add-issue-filter")!;
    await user.type(filter, "5");

    // The failure is said — not drawn as an empty shelf, not left loading.
    await waitFor(() => {
      const said = Array.from(document.querySelectorAll("p")).find((p) =>
        p.textContent?.includes("The shelf did not load"),
      );
      if (!said) throw new Error("the picker never said the shelf failed");
      return said;
    });
    expect(document.body.textContent).not.toContain("No shelf issue matches.");
    expect(shelfReads()).toHaveLength(1);

    // The next keystroke asks again, and this time the shelf answers.
    await user.type(filter, "2");
    await waitFor(() => {
      const pick = document.querySelector('[data-pick-issue="101"]');
      if (!pick) throw new Error("the picker never recovered");
      return pick;
    });
    expect(shelfReads()).toHaveLength(2);
  });

  it("the picker says the shelf is loading while the on-demand read is out", async () => {
    // The shelf read never answers here: the picker must say it is loading,
    // not that nothing matches.
    stubServer();
    const stub = globalThis.fetch;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.split("?")[0] === "/library") {
        recorded.push({ method: "GET", url, token: null });
        return new Promise(() => {});
      }
      return stub(input, init);
    }) as typeof fetch;

    const user = userEvent.setup();
    at("#/editions");
    await user.click(await screen.findByRole("button", { name: /52 Vol\. 1/ }));
    await waitFor(() => {
      const pane = document.querySelector(`[data-edition-pane="edition:${EDITION_ID}"]`);
      if (!pane) throw new Error("the book's pane never opened");
      return pane;
    });
    // Tab and pane open cost no shelf read; the keystroke is what asks.
    expect(shelfReads()).toHaveLength(0);
    const filter = document.querySelector<HTMLInputElement>("#add-issue-filter")!;
    await user.type(filter, "52");
    await waitFor(() => {
      const said = Array.from(document.querySelectorAll("p")).find((p) =>
        p.textContent?.includes("Loading the shelf"),
      );
      if (!said) throw new Error("the picker never said the shelf was loading");
      return said;
    });
    expect(document.body.textContent).not.toContain("No shelf issue matches.");
    expect(shelfReads()).toHaveLength(1);
  });
});
