import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl } from "./api";
import { LibraryPage } from "./LibraryPage";
import { requireEnv } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const volumeId = Number(process.env.LONGBOX_TEST_VOLUME ?? "0");
const volumeName = process.env.LONGBOX_TEST_VOLUME_NAME ?? "";
const volumeIssues = Number(process.env.LONGBOX_TEST_VOLUME_ISSUES ?? "0");
const volumeReads = Number(process.env.LONGBOX_TEST_VOLUME_READS ?? "0");
const unfetchedId = Number(process.env.LONGBOX_TEST_UNFETCHED ?? "0");
const unfetchedName = process.env.LONGBOX_TEST_UNFETCHED_NAME ?? "";

type Recorded = { url: string };

const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

function cards(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>("[data-cv-volume]"));
}

/**
 * The card's own link. D18 put the cover editor beside the link as a sibling —
 * a button inside a button is not valid HTML — so `[data-cv-volume]` is the wrapper
 * around both: clicking the wrapper does nothing, and the card's state flags
 * (`data-enriched`, `data-ongoing`) live on the element it wraps. D70 made that
 * element the anchor with the volume's own address.
 */
function cardLink(card: HTMLElement): HTMLElement {
  const link = card.querySelector<HTMLElement>("a[href], button:not([data-cover-edit])");
  if (!link) throw new Error(`the card for ${card.dataset.cvVolume} has no link`);
  return link;
}

function panel(container: HTMLElement): HTMLElement | null {
  return container.querySelector<HTMLElement>('[data-view-panel="volume"]');
}

function grid(container: HTMLElement): HTMLElement | null {
  return container.querySelector<HTMLElement>('[data-view-panel="discover"]');
}

function pageLabel(container: HTMLElement): string {
  // D9 replaced the grid's hand-rolled pager with the shared Pagination, whose
  // label is the same sentence every list page prints: "page 2 of 195".
  return (
    container.querySelector<HTMLElement>('[data-component="Pagination"]')
      ?.textContent ?? ""
  );
}

function filterValue(container: HTMLElement): string {
  return container.querySelector<HTMLInputElement>("#volume-filter")?.value ?? "";
}

// Pass-through recorder: every request still reaches the real uvicorn process,
// and the assertions only read the URL the component built.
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

describe("volume pages against the real API", () => {
  it("opens a volume from the grid, shows its issues, and keeps the grid place", async () => {
    const user = userEvent.setup();
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    await user.click(screen.getByRole("link", { name: "Discover" }));
    await waitFor(() => expect(cards(view.container).length).toBe(50));
    expect(panel(view.container)).toBeNull();

    // --- page 2 survives an open-and-back ---
    expect(pageLabel(view.container)).toMatch(/page 1 of \d+/);
    await user.click(screen.getByRole("button", { name: "Next" }));
    const secondPage = await waitFor(() => {
      const label = pageLabel(view.container);
      if (!/page 2 of \d+/.test(label)) throw new Error(`still on ${label}`);
      return label;
    });
    await user.click(cardLink(cards(view.container)[0]!));
    await waitFor(() => expect(panel(view.container)).not.toBeNull());
    await user.click(
      panel(view.container)!.querySelector<HTMLElement>("[data-volume-back]")!,
    );
    await waitFor(() => expect(grid(view.container)).not.toBeNull());
    expect(pageLabel(view.container)).toBe(secondPage);
    expect(filterValue(view.container)).toBe("");
    expect(cards(view.container).length).toBe(50);

    // --- an owned volume with stored issues, found through the local filter ---
    const filter = view.container.querySelector<HTMLInputElement>("#volume-filter");
    expect(filter).not.toBeNull();
    await user.type(filter!, volumeName);
    // Waiting for *this* card is how the test knows the debounced filter landed:
    // until then the grid still shows the unfiltered page 2.
    const card = await waitFor(() => {
      const found = view.container.querySelector<HTMLElement>(
        `[data-cv-volume="${volumeId}"]`,
      );
      if (!found) throw new Error(`volume ${volumeId} is not on the filtered page`);
      return found;
    });
    const gridPage = pageLabel(view.container);
    expect(gridPage).toMatch(/page 1 of \d+/);
    await user.click(cardLink(card));

    // The panel's payload is a database read of the whole run; give it the same
    // ceiling the other spec files use for a payload wait, not the 1 s default.
    const opened = await waitFor(
      () => {
        const found = panel(view.container);
        // `data-fetched` is set only once the volume payload has arrived.
        if (!found || found.getAttribute("data-fetched") !== "true") {
          throw new Error("the volume view is still loading");
        }
        return found;
      },
      { timeout: 30_000 },
    );
    expect(opened.getAttribute("data-volume-panel")).toBe(String(volumeId));
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(volumeName);
    expect(opened.textContent).toContain(`${volumeIssues} issues`);

    const issueCards = await waitFor(() => {
      const found = Array.from(
        opened.querySelectorAll<HTMLElement>('[data-component="IssueCard"]'),
      );
      if (found.length === 0) throw new Error("the issue scroller is empty");
      return found;
    });
    // D4: the issues are a pattern-13 scroller. A volume under a hundred issues
    // mounts all of them, and over it one range — this volume is under.
    expect(issueCards).toHaveLength(Math.min(volumeIssues, 100));
    // Read state is carried by the card, and the unread ones say so.
    expect(opened.querySelectorAll('[data-read-toggle][aria-pressed="true"]')).toHaveLength(
      volumeReads,
    );
    expect(opened.querySelector("[data-on-shelf]")?.textContent).toContain("On shelf");
    // The numbers are the header's, not a per-row column.
    expect(opened.querySelector("[data-read-line]")?.textContent).toContain(
      `${volumeReads} of ${volumeIssues} issues read`,
    );
    // The action row: Reading, Mark all read, and the overflow menu — nothing else.
    const actions = opened.querySelector<HTMLElement>(
      '[data-component="EntityHeader"] [data-header-meta-row] .flex-wrap',
    )!;
    expect(actions.querySelectorAll("button")).toHaveLength(3);
    expect(actions.querySelector('[data-reading-toggle]')).not.toBeNull();
    expect(actions.querySelector('[data-mark-all-toggle]')).not.toBeNull();

    // Back returns to the same filter and the same page of the grid.
    await user.click(opened.querySelector<HTMLElement>("[data-volume-back]")!);
    await waitFor(() => expect(grid(view.container)).not.toBeNull());
    expect(filterValue(view.container)).toBe(volumeName);
    expect(pageLabel(view.container)).toBe(gridPage);

    // --- a catalogue volume with no stored issues offers the budgeted fetch ---
    const second = view.container.querySelector<HTMLInputElement>("#volume-filter");
    await user.clear(second!);
    await user.type(second!, unfetchedName);
    const emptyCard = await waitFor(() => {
      const found = view.container.querySelector<HTMLElement>(
        `[data-cv-volume="${unfetchedId}"]`,
      );
      if (!found) throw new Error(`volume ${unfetchedId} is not on the grid`);
      return found;
    });
    await user.click(cardLink(emptyCard));
    const emptyPanel = await waitFor(() => {
      const found = panel(view.container);
      if (!found || found.getAttribute("data-fetched") !== "false") {
        throw new Error("the unfetched volume did not open");
      }
      return found;
    });
    expect(emptyPanel.querySelectorAll("[data-issue-row]")).toHaveLength(0);
    expect(emptyPanel.querySelectorAll('[data-component="IssueCard"]')).toHaveLength(0);
    expect(emptyPanel.textContent).toContain("No issues stored");
    // D4 moved the budgeted fetch into the overflow menu; it is the only way in.
    await user.click(emptyPanel.querySelector<HTMLElement>('[aria-haspopup="menu"]')!);
    const items = await waitFor(() => {
      const found = Array.from(
        document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      );
      if (found.length === 0) throw new Error("the overflow menu never opened");
      return found;
    });
    // The claim is that the fetch is in this menu and beside the issue-list
    // refresh — not a fixed list of items. Pinning the whole list broke twice as
    // neighbours arrived (D14's Deep fetch, then D18's Fetch volume details), and
    // a menu's exact contents are not what this test is about.
    // D44: a label plus a mono hint, so the label is read from its own span.
    const labels = items.map(
      (item) => item.querySelector("[data-menu-label]")?.textContent,
    );
    expect(labels).toContain("Refresh issue list from ComicVine");
    expect(labels).toContain("Deep fetch");
    expect(labels.indexOf("Deep fetch")).toBeGreaterThan(
      labels.indexOf("Refresh issue list from ComicVine"),
    );
    // Opening the menu asks the server for nothing: the fetch is a click away,
    // and this test never spends it.
    expect(recorded.filter((call) => call.url.includes("/fetch"))).toHaveLength(0);

    await user.click(emptyPanel.querySelector<HTMLElement>("[data-volume-back]")!);
    await waitFor(() => expect(grid(view.container)).not.toBeNull());
    expect(filterValue(view.container)).toBe(unfetchedName);

    // Nothing in this test ever asked the server to fetch: no ComicVine call.
    expect(recorded.filter((call) => call.url.includes("/fetch"))).toHaveLength(0);

    console.log(`REQUESTS ${JSON.stringify(recorded)}`);
  }, 120_000);
});
