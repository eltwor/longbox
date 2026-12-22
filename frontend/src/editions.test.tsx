import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";

import { fetchLibrary, fetchOwnedEditions, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { requireEnv } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const editionId = Number(process.env.LONGBOX_TEST_EDITION_ID ?? "0");
const editionName = process.env.LONGBOX_TEST_EDITION_NAME ?? "";
const month = process.env.LONGBOX_TEST_MONTH ?? "";
const volumeLabel = process.env.LONGBOX_TEST_VOLUME_LABEL ?? "";
const editionIssues = Number(process.env.LONGBOX_TEST_EDITION_ISSUES ?? "0");
/** Books the owner already owns: the page counts the table, not the test's wish. */
const ownedBefore = Number(process.env.LONGBOX_TEST_OWNED_BEFORE ?? "0");

type Recorded = { method: string; url: string; status: number };

const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

/**
 * D132: hold a response until the test lets it go.
 *
 * The claim is about the pane *while* a book's contents are in flight, and a local API
 * answers inside a millisecond. The request stays real — real uvicorn, real payload —
 * and only its release belongs to the test.
 */
let holdPattern: RegExp | null = null;
const heldReleases: Array<() => void> = [];

function holdNext(pattern: RegExp): void {
  holdPattern = pattern;
  heldReleases.length = 0;
}

function held(): number {
  return heldReleases.length;
}

function releaseHeld(): void {
  holdPattern = null;
  for (const release of heldReleases.splice(0)) release();
}

/** D132: the slide lives one animation frame; the test plays that frame by hand. */
let realRaf: typeof window.requestAnimationFrame | null = null;
let heldFrames: FrameRequestCallback[] = [];
let frameSeq = 0;

function holdFrames(): void {
  // `vi.spyOn`, not an assignment: jsdom's `requestAnimationFrame` is not a writable
  // property, so writing over it does nothing and the one-frame pose is gone before a
  // 50ms poll can see it. Both objects, because Vitest's jsdom environment copies the
  // window's names onto the Node global.
  realRaf = window.requestAnimationFrame;
  const hold = ((callback: FrameRequestCallback) => {
    frameSeq += 1;
    heldFrames.push(callback);
    return frameSeq;
  }) as typeof window.requestAnimationFrame;
  vi.spyOn(window, "requestAnimationFrame").mockImplementation(hold);
  vi.spyOn(globalThis, "requestAnimationFrame").mockImplementation(hold);
}

async function flushFrames(): Promise<void> {
  const pending = heldFrames.splice(0);
  await act(async () => {
    for (const callback of pending) callback(performance.now());
  });
}

function restoreFrames(): void {
  heldFrames = [];
  realRaf = null;
  vi.restoreAllMocks();
}

function calls(method: string, url: string): Recorded[] {
  return recorded.filter((call) => call.method === method && call.url === url);
}

function element(container: HTMLElement, selector: string): HTMLElement {
  const found = container.querySelector(selector);
  if (!(found instanceof HTMLElement)) throw new Error(`${selector} is missing`);
  return found;
}

function groupByLabel(container: HTMLElement, label: string): HTMLElement | null {
  const groups = Array.from(
    container.querySelectorAll<HTMLElement>("[data-history-group]"),
  );
  return (
    groups.find((group) => group.getAttribute("data-history-label") === label) ??
    null
  );
}

/** A History row is folded: open it, and open any run of pills it collapses. */
async function expandRow(user: UserEvent, row: HTMLElement): Promise<HTMLElement[]> {
  const chevron = row.querySelector<HTMLElement>('button[aria-label^="Expand"]');
  if (!chevron) throw new Error("the row has no chevron");
  await user.click(chevron);
  for (;;) {
    const run = row.querySelector<HTMLElement>("[data-run]");
    if (!run) break;
    await user.click(run);
  }
  return Array.from(row.querySelectorAll<HTMLElement>("[data-history-issue]"));
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  if (token) setSessionToken(token);
  recorded.length = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (holdPattern?.test(String(input))) {
      await new Promise<void>((resolve) => {
        heldReleases.push(resolve);
      });
    }
    const response = await realFetch(input as RequestInfo, init);
    recorded.push({
      method: (init?.method ?? "GET").toUpperCase(),
      url: String(input),
      status: response.status,
    });
    return response;
  }) as typeof fetch;
});

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
  holdPattern = null;
  heldReleases.length = 0;
  restoreFrames();
});

async function openEditions(
  user: UserEvent,
  container: HTMLElement,
): Promise<HTMLElement> {
  await user.click(screen.getByRole("link", { name: "Editions" }));
  return waitFor(() => element(container, '[data-view-panel="editions"]'), {
    timeout: 20_000,
  });
}

describe("owning a book and the history it regroups", () => {
  it("owns from Browse, un-owns from the Owned pane", async () => {
    const user = userEvent.setup();
    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);
    const ownedUrl = `${apiBase}/editions/${editionId}/owned`;

    // --- The Owned tab, before anything is owned --------------------------
    let panel = await openEditions(user, view.container);
    // The page states its two numbers in mono, and the first one is the truth
    // about the shelf, not a guess.
    const meta = await waitFor(
      () => element(panel, "[data-component='PageHeader'] p.font-mono"),
      { timeout: 20_000 },
    );
    expect(meta.textContent).toMatch(/\d+ owned · [\d,]+ touching your shelf/);
    if (ownedBefore === 0) {
      await waitFor(
        () => {
          expect(panel.textContent).toContain("No owned editions yet");
        },
        { timeout: 20_000 },
      );
    } else {
      // A book the owner owns stays listed: the pane reads the table, and this
      // test owns nothing of its own yet.
      await waitFor(
        () => {
          expect(
            panel.querySelector('[data-component="MasterRow"]'),
          ).not.toBeNull();
        },
        { timeout: 20_000 },
      );
    }

    // --- Browse, and own the omnibus there -------------------------------
    await user.click(within(panel).getByRole("tab", { name: /Browse/ }));
    const browse = await waitFor(() => element(panel, "[data-browse-editions]"), {
      timeout: 20_000,
    });
    // Search-first: nothing is listed until there is a question.
    expect(browse.textContent).toContain("Search editions by name");
    expect(browse.querySelector("[data-edition-row]")).toBeNull();

    await user.type(within(browse).getByLabelText("Search editions"), editionName);
    const row = await waitFor(
      () => element(panel, `[data-edition-row="${editionId}"]`),
      { timeout: 25_000 },
    );
    // The row prints C2's unique title, not a name plus a number that two books
    // can share.
    expect(row.textContent).toContain(editionName);
    // D78: two lines — the cover, kind word and counts on the first, the whole
    // title wrapping on the second — and no table left to squeeze it into.
    const title = row.querySelector("[data-edition-title]");
    expect(title?.textContent).toContain(editionName);
    expect(row.firstElementChild?.contains(title!)).toBe(false);
    expect(title!.className).not.toMatch(/truncate|line-clamp|whitespace-nowrap/);
    expect(browse.querySelector("table")).toBeNull();
    // No id, no source name, anywhere in the list.
    expect(browse.textContent ?? "").not.toMatch(/\bgcd\b/i);
    expect(browse.textContent ?? "").not.toMatch(/\bcv\b/);

    await user.click(within(row).getByRole("button", { name: /^(Own|Owned)$/ }));
    await waitFor(() => {
      const puts = calls("PUT", ownedUrl);
      expect(puts.length).toBe(1);
      expect(puts[0]?.status).toBe(200);
    });
    await waitFor(() =>
      expect(within(row).getByRole("button", { name: /^(Own|Owned)$/ })).toHaveTextContent("Owned"),
    );

    // --- The Owned tab now lists it, and its pane shows the contents ------
    await user.click(within(panel).getByRole("tab", { name: /Owned/ }));
    const masterRow = await waitFor(
      () => {
        const rows = Array.from(
          panel.querySelectorAll<HTMLElement>('[data-component="MasterRow"]'),
        );
        const found = rows.find((item) => item.textContent?.includes(editionName));
        if (!found) throw new Error("the owned row is missing");
        return found;
      },
      { timeout: 25_000 },
    );
    await user.click(masterRow);
    const pane = await waitFor(
      () => element(panel, `[data-edition-pane="edition:${editionId}"]`),
      { timeout: 25_000 },
    );
    expect(element(pane, "[data-edition-title]").textContent).toContain(editionName);
    expect(
      element(pane, "[data-edition-stats]").textContent,
    ).toMatch(/owned · \d+ read · \d+ total/);
    await waitFor(
      () => {
        expect(pane.querySelectorAll("[data-contents-issue]").length).toBe(
          editionIssues,
        );
      },
      { timeout: 25_000 },
    );
    // Grouped by the volume its issues came from, in reading order.
    expect(element(pane, `[data-volume-group="${volumeLabel}"]`).textContent).toContain(
      "#1",
    );

    // --- History: the omnibus groups its issues --------------------------
    await user.click(screen.getByRole("link", { name: "History" }));
    const historyPanel = await waitFor(
      () => element(view.container, '[data-view-panel="history"]'),
      { timeout: 25_000 },
    );
    const editionGroup = await waitFor(
      () => {
        const found = groupByLabel(historyPanel, editionName);
        if (!found) throw new Error("edition group missing");
        return found;
      },
      { timeout: 25_000 },
    );
    // D23: the row says the book, and that it is one the owner has — the word is
    // `Owned` now that a read-via can put a read under a book that is not.
    expect(editionGroup.textContent).toContain("Owned");
    expect(await expandRow(user, editionGroup)).toHaveLength(editionIssues);

    // --- Un-own from the pane, and History falls back to the volume ------
    // The top nav is a fresh entry, so the book has to be chosen again: the URL
    // keeps the choice (Back returns to it), the nav does not.
    const editionsAgain = await openEditions(user, view.container);
    const masterAgain = await waitFor(
      () => {
        const rows = Array.from(
          editionsAgain.querySelectorAll<HTMLElement>(
            '[data-component="MasterRow"]',
          ),
        );
        const found = rows.find((item) => item.textContent?.includes(editionName));
        if (!found) throw new Error("the owned row is missing");
        return found;
      },
      { timeout: 25_000 },
    );
    await user.click(masterAgain);
    const paneAgain = await waitFor(
      () => element(editionsAgain, `[data-edition-pane="edition:${editionId}"]`),
      { timeout: 25_000 },
    );
    await user.click(element(paneAgain, `[data-owned-toggle="${editionId}"]`));
    await waitFor(() => {
      const deletes = calls("DELETE", ownedUrl);
      expect(deletes.length).toBe(1);
      expect(deletes[0]?.status).toBe(200);
    });
    await waitFor(
      () => {
        // The count in the header is the server's, not a hand-patched number —
        // and it goes back to what the table held before this test, which is not
        // necessarily zero.
        expect(editionsAgain.textContent).toMatch(
          new RegExp(`${ownedBefore} owned · [\\d,]+ touching`),
        );
      },
      { timeout: 25_000 },
    );

    await user.click(screen.getByRole("link", { name: "History" }));
    const historyAgain = await waitFor(
      () => element(view.container, '[data-view-panel="history"]'),
      { timeout: 25_000 },
    );
    const volumeGroup = await waitFor(
      () => {
        expect(groupByLabel(historyAgain, editionName)).toBeNull();
        const found = groupByLabel(historyAgain, volumeLabel);
        if (!found) throw new Error("the volume group is missing");
        return found;
      },
      { timeout: 25_000 },
    );
    expect(await expandRow(user, volumeGroup)).toHaveLength(editionIssues);

    // The month the driver chose is the month this ran in, whichever it is.
    expect(month).toMatch(/^\d{4}-\d{2}$/);

    console.log(`REQUESTS ${JSON.stringify(recorded)}`);
  }, 300_000);

  it("opens a ?ed= link on the book it names", async () => {
    // A shared link: the address is set before the app is mounted, which is what a
    // bookmark does. Nothing here writes.
    window.history.replaceState(
      null,
      "",
      `/index.html#/editions?tab=browse&ed=edition%3A${editionId}`,
    );
    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);
    const panel = await waitFor(
      () => element(view.container, '[data-view-panel="editions"]'),
      { timeout: 20_000 },
    );

    // Browse holds exactly the book the address names, and says it is the one.
    const rows = await waitFor(
      () => {
        const found = Array.from(
          panel.querySelectorAll<HTMLElement>("[data-edition-row]"),
        );
        if (found.length !== 1) throw new Error(`the link drew ${found.length} rows`);
        return found;
      },
      { timeout: 25_000 },
    );
    expect(rows[0].getAttribute("data-edition-row")).toBe(String(editionId));
    expect(rows[0].getAttribute("data-selected")).toBe("true");
    // The address survives the render: a link someone shared stays that link.
    // While a book is open the URL is just `?ed=<id>` — the tab the link named
    // still opened (it was read on mount), but it is not written back.
    expect(window.location.hash).toContain(`ed=${editionId}`);
    expect(window.location.hash).not.toContain("tab=browse");
  }, 120_000);
});

/**
 * D132: the edition pane shows the book it already has, not "Loading the book…".
 *
 * The same claim as Creators', on the other master–detail: the previous book stays
 * mounted while the next one's contents are in flight, the panel dims at the house
 * rule's 150ms, and the arrival — new book, slide from the side the row came from — is
 * one commit with the payload. The two books are the owner's own owned editions, so the
 * test writes nothing and `cv.request_log` does not move.
 */
describe("D132: the edition pane keeps the last book while the next one is in flight", () => {
  it("shows the previous book, dims, then slides the new one in on arrival", async () => {
    const user = userEvent.setup();
    const owned = await fetchOwnedEditions();
    const books = owned.items.filter((item) => item.kind === "edition").slice(0, 2);
    if (books.length < 2)
      throw new Error("the shelf needs two owned editions for this check");
    const first = books[0]!;
    const second = books[1]!;

    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);
    const panel = await openEditions(user, view.container);

    const bookRow = (name: string) => {
      const found = Array.from(
        panel.querySelectorAll<HTMLElement>('[data-component="MasterRow"]'),
      ).find((row) => row.textContent?.includes(name));
      if (!found) throw new Error(`no owned row for ${name}`);
      return found;
    };
    await waitFor(() => bookRow(first.display_title), { timeout: 25_000 });
    await user.click(bookRow(first.display_title));
    const opened = await waitFor(
      () => element(panel, `[data-edition-pane="edition:${first.edition_id}"]`),
      { timeout: 25_000 },
    );
    expect(element(opened, "[data-edition-title]").textContent).toContain(
      first.display_title,
    );

    // Read fresh on every call: the pane is re-rendered as the book changes, and a node
    // captured before the swap is not the one the reader is looking at.
    const swap = () =>
      panel.querySelector<HTMLElement>(
        '[data-component="MasterDetail"] [data-component="TabPanel"]',
      );
    // At rest the pane is at full opacity, wearing the book it already has.
    await waitFor(
      () => expect(swap()?.dataset.tabPanel).toBe(`edition:${first.edition_id}`),
      { timeout: 20_000 },
    );
    await waitFor(() => expect(swap()?.dataset.swapPhase).toBe("idle"), {
      timeout: 20_000,
    });
    expect(swap()?.className ?? "").toContain("opacity-100");

    // --- the second book is on the wire, and the pane still shows the first ---
    holdNext(/\/editions\/\d+\/contents/);
    holdFrames();
    await user.click(bookRow(second.display_title));
    await waitFor(() => {
      if (held() === 0) throw new Error("nothing was asked for");
    }, { timeout: 20_000 });
    expect(
      panel.querySelector(`[data-edition-pane="edition:${first.edition_id}"]`),
    ).not.toBeNull();
    expect(panel.textContent ?? "").not.toMatch(/Loading the book/);
    // Still animating the book on screen, not the click.
    expect(swap()?.dataset.tabPanel).toBe(`edition:${first.edition_id}`);

    // --- dim at 150ms, not on the click --------------------------------------
    await waitFor(() => expect(swap()?.dataset.swapPhase).toBe("dim"), {
      timeout: 20_000,
    });
    expect(swap()?.className ?? "").toContain("opacity-60");

    releaseHeld();
    const arrived = await waitFor(
      () => element(panel, `[data-edition-pane="edition:${second.edition_id}"]`),
      { timeout: 25_000 },
    );
    expect(element(arrived, "[data-edition-title]").textContent).toContain(
      second.display_title,
    );
    expect(
      panel.querySelector(`[data-edition-pane="edition:${first.edition_id}"]`),
    ).toBeNull();

    // The slide is D116's, driven by D132's arrival key: it plays over the content that
    // just landed, and these frames are held so the one-frame pose can be read.
    const slide = panel.querySelector<HTMLElement>("[data-detail-slide]");
    await waitFor(() => expect(slide?.dataset.detailSlide).not.toBe("idle"), {
      timeout: 20_000,
    });
    const pose =
      slide?.dataset.detailSlide === "forward" ? "md:translate-x-6" : "md:-translate-x-6";
    expect(slide?.className ?? "").toContain(pose);
    await flushFrames();
    expect(slide?.dataset.detailSlide).toBe("idle");
    await waitFor(() => expect(swap()?.dataset.swapPhase).toBe("idle"), {
      timeout: 20_000,
    });
  }, 240_000);

  it("still shows Loading the book… on a first open", async () => {
    const user = userEvent.setup();
    const owned = await fetchOwnedEditions();
    const book = owned.items.find((item) => item.kind === "edition");
    if (!book) throw new Error("the shelf owns no edition");

    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);
    const panel = await openEditions(user, view.container);
    const row = await waitFor(
      () => {
        const found = Array.from(
          panel.querySelectorAll<HTMLElement>('[data-component="MasterRow"]'),
        ).find((item) => item.textContent?.includes(book.display_title));
        if (!found) throw new Error("the owned row is missing");
        return found;
      },
      { timeout: 25_000 },
    );

    holdNext(/\/editions\/\d+\/contents/);
    await user.click(row);
    await waitFor(() => {
      if (held() === 0) throw new Error("the contents were never asked for");
    }, { timeout: 20_000 });
    expect(panel.querySelector("[data-edition-pane]")).toBeNull();
    expect(panel.textContent ?? "").toContain("Loading the book…");

    releaseHeld();
    await waitFor(
      () => element(panel, `[data-edition-pane="edition:${book.edition_id}"]`),
      { timeout: 25_000 },
    );
    expect(panel.textContent ?? "").not.toMatch(/Loading the book/);
  }, 240_000);
});
