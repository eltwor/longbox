import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl } from "./api";
import { LibraryPage } from "./LibraryPage";
import { PAGE_SIZE } from "./lib/library";
import { requireEnv } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const ownedName = process.env.LONGBOX_TEST_OWNED_NAME ?? "";

type Recorded = { url: string };

const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

function cards(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>("[data-cv-volume]"));
}

/**
 * The card's own link. D33: the card is the shared `VolumeCard`, whose link is a
 * button because Discover opens the volume in place; that button is first in the
 * card, ahead of the star and the cover editor, both of which are siblings of it.
 * `[data-cv-volume]` stays the wrapper — that is where the catalogue id and the
 * enriched flag live.
 */
function cardLink(card: HTMLElement): HTMLElement {
  const link = card.querySelector<HTMLElement>("button:not([data-cover-edit])");
  if (!link) throw new Error(`the card for ${card.dataset.cvVolume} has no link`);
  return link;
}

function discoveryRequests(): string[] {
  return recorded
    .map((call) => call.url)
    .filter((url) => url.includes("/discovery/volumes"));
}

// Pass-through recorder: the request still goes to the real server, and the
// assertion only reads the URL the component built.
beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  recorded.length = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    recorded.push({ url: String(input) });
    return realFetch(input as RequestInfo, init);
  }) as typeof fetch;
});

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
});

describe("discovery against the real API", () => {
  it("switches to the catalogue, filters it, pages it, and comes back", async () => {
    const user = userEvent.setup();
    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);

    // The library view is what mounts, so nothing was fetched yet.
    expect(discoveryRequests()).toEqual([]);
    expect(view.container.querySelector('[data-view-panel="discover"]')).toBeNull();

    await user.click(screen.getByRole("link", { name: "Discover" }));

    const panel = await waitFor(() => {
      const found = view.container.querySelector('[data-view-panel="discover"]');
      if (!(found instanceof HTMLElement)) throw new Error("no discover panel");
      return found;
    });
    await waitFor(() => expect(cards(panel).length).toBe(50), { timeout: 15_000 });

    // One page of 50, asked for by name and size, from our own API.
    expect(discoveryRequests()[0]).toContain("page=1");
    expect(discoveryRequests()[0]).toContain("page_size=50");
    expect(panel.textContent).toContain("page 1 of");

    const firstPage = cards(panel);
    const first = firstPage[0];
    expect(first?.textContent?.toLowerCase()).toContain(
      "mazing man",
    );
    // Enriched page 1: an eager cover and the issue count in mono.
    // D197: Discover is a page of fifty, not an endless list, so its covers are all
    // asked for at once — the scroll no longer pays for them one at a time.
    expect(first!.getAttribute("data-enriched")).toBe("true");
    const cover = first?.querySelector("img[data-volume-cover]");
    expect(cover?.getAttribute("loading")).toBe("eager");
    expect(first?.textContent).toContain("issues");

    // Filter: every card that comes back matches, and the grid is shorter.
    const filter = within(panel).getByLabelText("Filter volumes by name");
    await user.type(filter, "batman");
    await waitFor(
      () => {
        const shown = cards(panel);
        expect(shown.length).toBeGreaterThan(0);
        expect(shown.length).toBeLessThanOrEqual(50);
        expect(
          shown.every((card) =>
            card.textContent?.toLowerCase().includes("batman"),
          ),
        ).toBe(true);
      },
      { timeout: 15_000 },
    );
    expect(discoveryRequests().some((url) => url.includes("q=batman"))).toBe(
      true,
    );
    // Batman has more volumes than one page holds and none of them is enriched.
    // "Unenriched" no longer means "no image": D18 gave the browse grid the same
    // cover fallback the shelf has — the first fetched issue stands in for a
    // missing catalogue cover — and covers.test.tsx pins that path. What this page
    // still owes is an eager cover wherever it draws one (D197: a page of fifty is
    // a bounded set, so the grid asks for all of them at once).
    const unenriched = cards(panel).find(
      (card) => card.getAttribute("data-enriched") === "false",
    );
    expect(unenriched).toBeDefined();
    const covers = cards(panel).flatMap((card) =>
      Array.from(card.querySelectorAll("img[data-volume-cover]")),
    );
    expect(covers.length).toBeGreaterThan(0);
    for (const cover of covers) {
      expect(cover.getAttribute("loading")).toBe("eager");
      expect(cover.getAttribute("decoding")).toBe("async");
    }

    await user.clear(filter);
    // Wait for the *debounced* unfiltered request to be issued before paging:
    // clearing the box schedules "back to page 1" 250ms later, and a Next pressed
    // inside that window would be undone by it.
    await waitFor(
      () => {
        const last = discoveryRequests().at(-1) ?? "";
        expect(last).not.toContain("q=");
      },
      { timeout: 15_000 },
    );
    await waitFor(() => expect(cards(panel).length).toBe(50), {
      timeout: 15_000,
    });

    // Paging: next swaps the page and keeps the size.
    // D9: the grid pages with the shared Pagination, whose buttons are Prev/Next.
    await user.click(within(panel).getByRole("button", { name: "Next" }));
    await waitFor(() => expect(panel.textContent).toContain("page 2 of"), {
      timeout: 15_000,
    });
    expect(discoveryRequests().some((url) => url.includes("page=2"))).toBe(true);
    await waitFor(() => expect(cards(panel).length).toBe(50));
    expect(cards(panel)[0]?.getAttribute("data-cv-volume")).not.toBe(
      first?.getAttribute("data-cv-volume"),
    );

    // An owned volume carries the badge, because cv.volume says so.
    await user.clear(filter);
    await user.type(filter, ownedName);
    await waitFor(
      () => {
        const badge = panel.querySelector("[data-owned='true']");
        expect(badge).not.toBeNull();
      },
      { timeout: 15_000 },
    );

    await user.click(screen.getByRole("link", { name: "Library" }));
    await waitFor(() =>
      expect(view.container.querySelector('[data-view-panel="discover"]')).toBeNull(),
    );
    // The Library it lands on is the volume gallery, and it lists no issues of
    // its own: issue rows live on the volume page, which Discover never opens.
    // One page of cards is the whole grid the Library shows at once.
    await waitFor(
      () =>
        expect(
          view.container.querySelectorAll("[data-volume-card]").length,
        ).toBe(Math.min(PAGE_SIZE, library.series.length)),
      { timeout: 15_000 },
    );
    expect(view.container.querySelectorAll("[data-issue-row]").length).toBe(0);
  }, 120_000);
});
