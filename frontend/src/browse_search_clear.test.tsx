/**
 * The Browse search takes the chosen book back down on the first keystroke.
 *
 * The owner's report, from the page: search editions, click a result's title, and the
 * URL becomes `#/editions?ed=<id>` with the list narrowed to that one book and its full
 * pane open underneath. After that the search box was dead — typing updated the query
 * while the selection was still handed to `fetchEditions` as `onlyId`, so the list stayed
 * pinned to the book and the reader had to press "Back to results" before the search
 * could move again.
 *
 * What this pins, in the order the reader walks it:
 *
 * 1. **a keystroke is the reader searching again** — the first `change`, not the 250ms
 *    debounce, drops `ed` from the address, closes the pane, and lets the typed query
 *    become the search, with the fetch that follows carrying no `edition_id`;
 * 2. a book opened from a shared `?ed=<id>` link steps aside the same way, because the
 *    reader arriving from a bookmark types for the same reason;
 * 3. nothing else moved: with no book chosen the search is the search it always was,
 *    and clicking a result's title still sets `ed=<id>` and opens the pane.
 *
 * **Where the stub sits.** Only `fetch` is replaced — the real `EditionsView`, the real
 * `BrowseEditions`, the real `api.ts` and the real hash router. The stub stands in for
 * the server's answers, so the requests themselves (and whether they carry
 * `edition_id`) are the thing under test.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { setApiBaseUrl } from "./api";
import type { EditionContents, EditionItem } from "./api";
import { EditionsView } from "./EditionsView";

const BOOK = 1782;
const OTHER = 1801;

function edition(id: number, title: string): EditionItem {
  return {
    canonical_edition_id: id,
    name: title,
    number: null,
    year: 2007,
    page_count: 304,
    is_collection: true,
    owned: false,
    shelf_issue_count: 13,
    display_title: title,
    subtitle: "2007 · 13 issues",
    issue_count: 13,
    kind_label: "Trade",
    cover_url: null,
  };
}

const EDITIONS = [edition(BOOK, "52 Vol. 1 · trade paperback"), edition(OTHER, "52 Vol. 2 · trade paperback")];

const CONTENTS: EditionContents = {
  kind: "edition",
  edition_id: BOOK,
  display_title: "52 Vol. 1 · trade paperback",
  subtitle: "2007 · 13 issues",
  kind_label: "Trade",
  kind_word: "trade",
  kind_override: null,
  owned: false,
  issue_count: 13,
  read_issues: 0,
  cover_url: null,
  missing_cv: 0,
  groups: [],
};

type Call = { method: string; url: string; at: number };

let calls: Call[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

/** The page's requests, as `fetch` saw them, with the order they went out in. */
function asked(): Call[] {
  return calls;
}

/** Every editions read, with its query parameters, in the order it was made. */
function reads(): { editionId: string | null; q: string; at: number }[] {
  return asked()
    .filter((call) => call.method === "GET" && call.url.split("?")[0] === "/editions")
    .map((call) => {
      const params = new URL(call.url, "http://localhost").searchParams;
      return {
        editionId: params.get("edition_id"),
        q: params.get("q") ?? "",
        at: call.at,
      };
    });
}

function json(body: unknown) {
  const text = JSON.stringify(body);
  return {
    ok: true,
    status: 200,
    json: async () => JSON.parse(text),
    text: async () => text,
  };
}

function page(items: EditionItem[], total = items.length) {
  return { total, page: 1, page_size: 50, items };
}

function stubServer(): void {
  calls = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    calls.push({ method, url, at: calls.length });

    if (url === "/editions/owned") {
      return json({ owned_total: 0, shelf_total: 2, custom_total: 0, items: [] });
    }
    if (url === "/editions/kinds") return json({ kinds: [] });
    if (/^\/editions\/\d+\/contents$/.test(url)) return json(CONTENTS);
    if (url.split("?")[0] === "/editions") {
      const params = new URL(url, "http://localhost").searchParams;
      const only = params.get("edition_id");
      const term = (params.get("q") ?? "").toLowerCase();
      // D36: a selection names one book and the search steps aside — which is exactly
      // what the row count showed the reader while the box did nothing.
      const items =
        only !== null
          ? EDITIONS.filter((row) => row.canonical_edition_id === Number(only))
          : EDITIONS.filter((row) => row.display_title.toLowerCase().includes(term));
      return json(page(items));
    }
    return json({});
  }) as typeof fetch;
}

/** Mount the page at an address, the way a bookmark or a reload does. */
function at(hash: string) {
  window.history.replaceState(null, "", `/index.html${hash}`);
  setApiBaseUrl("");
  return render(<EditionsView issues={[]} />);
}

function rows(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>("[data-edition-row]"));
}

function rowFor(container: HTMLElement, id: number): HTMLElement {
  const found = container.querySelector<HTMLElement>(`[data-edition-row="${id}"]`);
  if (!found) throw new Error(`no row for ${id}`);
  return found;
}

beforeEach(() => {
  stubServer();
});

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
  window.history.replaceState(null, "", "/index.html#/library");
});

describe("the Browse search clears the chosen book", () => {
  it("drops ed on the first keystroke, not after the debounce", async () => {
    const user = userEvent.setup();
    const view = at("#/editions?tab=browse&q=52");

    const first = await waitFor(
      () => {
        const found = rows(view.container);
        if (found.length !== 2) throw new Error(`the search drew ${found.length} rows`);
        return found;
      },
      { timeout: 10_000 },
    );
    expect(window.location.hash).toBe("#/editions?tab=browse&q=52");
    expect(first.some((row) => row.getAttribute("data-selected") === "true")).toBe(false);

    // --- Clicking a title is the state the owner reported -----------------
    await user.click(
      within(rowFor(view.container, BOOK)).getByRole("button", { name: /52 Vol\. 1/ }),
    );
    await waitFor(() => {
      expect(window.location.hash).toBe(`#/editions?ed=${BOOK}`);
    });
    const pane = await waitFor(() => {
      const found = view.container.querySelector<HTMLElement>(`[data-browse-pane="${BOOK}"]`);
      if (!found) throw new Error("the book's pane did not open");
      return found;
    });
    expect(within(pane).getByRole("button", { name: "Back to results" })).toBeTruthy();
    // The list is the one book, which is the narrowing that made the search dead.
    expect(rows(view.container)).toHaveLength(1);
    await waitFor(() => {
      const narrowed = reads().filter((read) => read.editionId !== null);
      expect(narrowed.length).toBeGreaterThan(0);
      expect(narrowed.at(-1)?.editionId).toBe(String(BOOK));
    });

    // --- One keystroke: the book steps aside before the debounce even runs --
    const before = reads().length;
    fireEvent.change(screen.getByLabelText("Search editions"), {
      target: { value: "52 V" },
    });

    // The address is the query's now, and the pane is gone, in the same breath as the
    // keystroke: no "Back to results", no waiting for 250ms of quiet.
    expect(window.location.hash).toBe("#/editions?tab=browse&q=52+V");
    expect(view.container.querySelector("[data-browse-pane]")).toBeNull();
    expect(screen.queryByRole("button", { name: "Back to results" })).toBeNull();
    // Nothing has been asked for the new term yet — that is the debounce's job — so the
    // clearing cannot have been waiting on it.
    expect(reads().slice(before).some((read) => read.q === "52 V")).toBe(false);

    // --- ...and the search itself takes over ------------------------------
    await waitFor(
      () => {
        const settled = reads().filter((read) => read.q === "52 V");
        expect(settled).toHaveLength(1);
        expect(settled[0]!.editionId).toBeNull();
      },
      { timeout: 10_000 },
    );
    await waitFor(() => {
      const found = rows(view.container);
      if (found.length !== 2) throw new Error(`the list is still narrowed: ${found.length} rows`);
      // Neither row claims the selection the reader just dropped.
      expect(found.every((row) => row.getAttribute("data-selected") === "false")).toBe(true);
    });
  }, 30_000);

  it("clears a book a shared ed link opened", async () => {
    const user = userEvent.setup();
    const view = at(`#/editions?tab=browse&ed=${BOOK}`);

    await waitFor(
      () => {
        expect(rows(view.container)).toHaveLength(1);
        if (!view.container.querySelector(`[data-browse-pane="${BOOK}"]`)) {
          throw new Error("the linked book's pane did not open");
        }
      },
      { timeout: 10_000 },
    );

    await user.type(screen.getByLabelText("Search editions"), "5");
    await waitFor(() => {
      expect(window.location.hash).toBe("#/editions?tab=browse&q=5");
    });
    expect(view.container.querySelector("[data-browse-pane]")).toBeNull();
    // The query is the search: one read for the term, with no book narrowing it.
    await waitFor(() => {
      const settled = reads().filter((read) => read.q === "5");
      expect(settled).toHaveLength(1);
      expect(settled[0]!.editionId).toBeNull();
    });
    await waitFor(() => {
      expect(rows(view.container)).toHaveLength(2);
    });
  }, 30_000);

  it("leaves the plain search alone, and a click still sets ed", async () => {
    const user = userEvent.setup();
    const view = at("#/editions?tab=browse");

    // The empty page still says what it needs.
    expect(screen.getByText(/Search editions by name/)).toBeTruthy();

    await user.type(screen.getByLabelText("Search editions"), "52");
    await waitFor(() => {
      expect(window.location.hash).toBe("#/editions?tab=browse&q=52");
    });
    await waitFor(() => {
      expect(rows(view.container)).toHaveLength(2);
    });
    expect(reads().filter((read) => read.q === "52").at(-1)?.editionId).toBeNull();

    // Selecting is still a selection: the address names the book and the pane opens.
    await user.click(
      within(rowFor(view.container, BOOK)).getByRole("button", { name: /52 Vol\. 1/ }),
    );
    await waitFor(() => {
      expect(window.location.hash).toBe(`#/editions?ed=${BOOK}`);
    });
    expect(
      await waitFor(() => {
        const found = view.container.querySelector<HTMLElement>(`[data-browse-pane="${BOOK}"]`);
        if (!found) throw new Error("the pane did not open");
        return found;
      }),
    ).toBeTruthy();
  }, 30_000);
});
