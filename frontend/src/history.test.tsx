import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { requireEnv } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const total = process.env.LONGBOX_TEST_TOTAL ?? "0";
const months = process.env.LONGBOX_TEST_MONTHS ?? "0";
const newestIssues = process.env.LONGBOX_TEST_NEWEST_ISSUES ?? "0";
const newestGroups = process.env.LONGBOX_TEST_NEWEST_GROUPS ?? "0";
const bigGroup = process.env.LONGBOX_TEST_BIG_GROUP ?? "";
// T31R: the biggest group's collapsed runs, derived from the payload's own
// numbers by the Python half (which replicates lib/pills.ts) — not pinned to
// one month's data.
const runs: string[] = JSON.parse(process.env.LONGBOX_TEST_RUNS ?? "[]");
const runSize = Number(process.env.LONGBOX_TEST_RUN_SIZE ?? "0");
// The chips that render before any run is opened (numbers too short or too odd
// to fold), and the first and last chip once every run is open.
const openChips = Number(process.env.LONGBOX_TEST_OPEN_CHIPS ?? "0");
const firstChip = process.env.LONGBOX_TEST_FIRST_CHIP ?? "";
const lastChip = process.env.LONGBOX_TEST_LAST_CHIP ?? "";
const readTitle = process.env.LONGBOX_TEST_READ_TITLE ?? "";
// D22: the newest month, and the one after it — the two a reader compares.
const newestMonth = process.env.LONGBOX_TEST_NEWEST_MONTH ?? "";
const secondMonth = process.env.LONGBOX_TEST_SECOND_MONTH ?? "";
// D39: the three rows whose names are doors, and the pages they open.
const seriesGroup = process.env.LONGBOX_TEST_SERIES_GROUP ?? "";
const seriesVolume = process.env.LONGBOX_TEST_SERIES_VOLUME ?? "";
const negativeGroup = process.env.LONGBOX_TEST_NEGATIVE_GROUP ?? "";
// D71: the ComicVine volume that negative key holds, which is what the route takes.
const negativeVolume = process.env.LONGBOX_TEST_NEGATIVE_VOLUME ?? "";
// The month the unlisted row lives in, opened explicitly before it is read.
const negativeMonth = process.env.LONGBOX_TEST_NEGATIVE_MONTH ?? "";
const bookGroup = process.env.LONGBOX_TEST_BOOK_GROUP ?? "";
const bookId = process.env.LONGBOX_TEST_BOOK_ID ?? "";
const bookMonth = process.env.LONGBOX_TEST_BOOK_MONTH ?? "";

const realFetch = globalThis.fetch.bind(globalThis);

function wait<T>(callback: () => T) {
  return waitFor(callback, { timeout: 15_000 });
}

function element(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`no element for ${selector}`);
  return found;
}

/**
 * Presence keeps a closing nav panel mounted and inert until its exit transition
 * ends (lib/presence.ts); complete that exit explicitly rather than waiting out
 * the fallback timer. Resolves quietly when the fallback already won the race.
 */
async function finishPanelExit(
  container: HTMLElement,
  label: "Explore" | "Menu",
): Promise<void> {
  const panel = await wait(() => {
    const found = container.querySelector<HTMLElement>(`[data-nav-menu="${label}"]`);
    if (!found) return null;
    if (found.getAttribute("data-state") !== "closing") {
      throw new Error(`the ${label} panel is not closing`);
    }
    return found;
  });
  if (panel) {
    expect(panel.hasAttribute("inert")).toBe(true);
    fireEvent.transitionEnd(panel);
    await wait(() =>
      expect(container.querySelector(`[data-nav-menu="${label}"]`)).toBeNull(),
    );
  }
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  // M27's gate is live: every request below carries the token a browser would
  // hold as a cookie, and jsdom has no cookie jar.
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("History against the real API", () => {
  it("folds five months into accordions, groups into rows and runs into pills", async () => {
    const user = userEvent.setup();
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await user.click(screen.getByRole("link", { name: "History" }));
    const panel = await wait(() =>
      element(view.container, '[data-view-panel="history"]'),
    );

    // --- the header: no counts row (D57a), the strip is the counts --------
    // The mono line used to repeat the figure strip's two numbers one row below it.
    expect(panel.querySelector("[data-page-meta]")).toBeNull();
    await wait(() => expect(panel.querySelector('[data-component="FigureStrip"]')).not.toBeNull());
    const exportLink = await wait(() =>
      screen.getByRole("link", { name: "Export CSV" }),
    );
    expect(exportLink.getAttribute("href")).toContain("/history/export.csv");
    expect(exportLink.hasAttribute("download")).toBe(true);
    // D45: the app's own icon family, the accessible name on the link, and a label
    // that only appears from `md` up. 512px is io5's grid; Lucide's is 24.
    expect(exportLink.getAttribute("aria-label")).toBe("Export CSV");
    const glyph = exportLink.querySelector("svg");
    expect(glyph).not.toBeNull();
    expect(glyph?.getAttribute("viewBox")).toBe("0 0 512 512");
    expect(exportLink.querySelector("span")?.className).toBe("hidden md:inline");

    // --- pattern 15's History recipe: read, months, busiest month ---------
    const strip = element(panel, '[data-component="FigureStrip"]');
    const figures = Array.from(strip.querySelectorAll<HTMLElement>("[data-figure]"));
    // D57a: the first figure says *all time*, because Library's says *on the shelf*
    // and the two count different things (837 marks here, 827 inside the shelf).
    // D161: every label is one word and never repeats its own figure, so the read
    // figure reads "Read", the month count reads "Months" (616 months under a figure
    // that already says 616), and the busiest month is "Busiest".
    expect(figures.map((figure) => figure.getAttribute("data-figure"))).toEqual([
      "Read",
      "Months",
      "Busiest",
    ]);
    const [readFigure, monthFigure, busiestFigure] = figures;
    expect(readFigure?.querySelector("p")?.textContent).toBe(
      Number(total).toLocaleString("en-GB"),
    );
    expect(monthFigure?.querySelector("p")?.textContent).toBe(months);
    // The busiest month's number is a real count, and its label names the month.
    expect(Number(busiestFigure?.querySelector("p")?.textContent)).toBeGreaterThan(0);
    expect(busiestFigure?.textContent).toContain("Busiest");

    // --- one accordion per month, newest first, only the newest open -------
    const accordions = Array.from(
      panel.querySelectorAll<HTMLElement>('[data-component="MonthAccordion"]'),
    );
    expect(accordions).toHaveLength(Number(months));
    const headers = accordions.map((section) =>
      section.querySelector<HTMLElement>("button[aria-expanded]"),
    );
    expect(headers[0]?.getAttribute("aria-expanded")).toBe("true");
    expect(
      headers.slice(1).every((button) => button?.getAttribute("aria-expanded") === "false"),
    ).toBe(true);
    // The month is named, never numbered: November 2026, not 2026-11.
    expect(accordions[0]?.textContent).not.toMatch(/\d{4}-\d{2}/);

    // --- the newest month: its counts, and rows rather than one per issue --
    expect(accordions[0]?.textContent).toContain(
      `${newestIssues} issues · ${newestGroups} groups`,
    );
    const rows = accordions[0]!.querySelectorAll("[data-history-group]");
    expect(rows).toHaveLength(Number(newestGroups));
    // The done-check's number: 105 reads in under 25 rows instead of 105.
    expect(rows.length).toBeLessThan(25);
    // No table, and no per-issue rows while the groups are collapsed.
    expect(panel.querySelectorAll("table")).toHaveLength(0);
    expect(panel.querySelectorAll("tbody tr")).toHaveLength(0);
    expect(panel.querySelectorAll("[data-history-issue]")).toHaveLength(0);
    // Groups are ordered by issue count, so the biggest book is the first row.
    expect(rows[0]?.getAttribute("data-history-label")).toBe(bigGroup);

    // --- the biggest group: its numbers fold into the payload's own runs -----
    const big = rows[0] as HTMLElement;
    expect(big.textContent).toContain("Volume");
    expect(big.textContent).toContain(`${runSize} issues`);
    await user.click(
      await wait(() => {
        const chevron = big.querySelector<HTMLElement>(
          'button[aria-label^="Expand"]',
        );
        if (!chevron) throw new Error("the row has no chevron");
        return chevron;
      }),
    );
    // Every collapsed run the payload predicts is one pill — not one row per
    // issue — and the numbers too short or too odd to fold stay single chips.
    const pillLabels = await wait(() => {
      const pills = Array.from(big.querySelectorAll<HTMLElement>("[data-run]"));
      if (pills.length !== runs.length) {
        throw new Error(`${pills.length} run pills, expected ${runs.length}`);
      }
      return pills.map((pill) => pill.getAttribute("data-run"));
    });
    expect(pillLabels).toEqual(runs);
    expect(big.querySelectorAll("[data-history-issue]")).toHaveLength(openChips);

    // --- the date is on the chip, not in a column -------------------------
    // Open every collapsed run: all of the group's issues become chips, in the
    // payload's number order, each carrying its read day on hover.
    for (let opened = 0; opened <= runs.length; opened += 1) {
      const pill = big.querySelector<HTMLElement>("[data-run]");
      if (!pill) break;
      await user.click(pill);
    }
    expect(big.querySelectorAll("[data-run]")).toHaveLength(0);
    const chips = await wait(() => {
      const found = big.querySelectorAll<HTMLElement>("[data-history-issue]");
      if (found.length !== runSize) {
        throw new Error(`${found.length} chips, expected ${runSize}`);
      }
      return found;
    });
    expect(chips[0]?.getAttribute("title")).toBe(readTitle);
    expect(chips[0]?.textContent).toBe(`#${firstChip}`);
    expect(chips[chips.length - 1]?.textContent).toBe(`#${lastChip}`);
    // Still no table and still no date column, after expanding.
    expect(panel.querySelectorAll("table")).toHaveLength(0);

    // --- D22: months open independently -----------------------------------
    await user.click(headers[1] as HTMLElement);
    await wait(() => expect(headers[1]?.getAttribute("aria-expanded")).toBe("true"));
    // The newest one stayed open: two months at once is the point of the change.
    expect(headers[0]?.getAttribute("aria-expanded")).toBe("true");
    expect(secondMonth).not.toBe(newestMonth);
    // Both are named in the URL, newest first, so the screen is bookmarkable.
    // The router encodes the comma as %2C and decodes it again on the way back.
    const hrefBoth = decodeURIComponent(window.location.hash);
    expect(hrefBoth).toContain(`month=${newestMonth},${secondMonth}`);
    // ... and both really rendered their contents, not just their headers.
    expect(
      accordions[1]?.querySelectorAll("[data-history-group]").length ?? 0,
    ).toBeGreaterThan(0);

    // --- closing one leaves the other open --------------------------------
    await user.click(headers[0] as HTMLElement);
    await wait(() => expect(headers[0]?.getAttribute("aria-expanded")).toBe("false"));
    expect(headers[1]?.getAttribute("aria-expanded")).toBe("true");
    // The address now names only the month still open: it is read after the click.
    const hrefAfterClose = decodeURIComponent(window.location.hash);
    expect(hrefAfterClose).toContain(`month=${secondMonth}`);
    expect(hrefAfterClose).not.toContain(newestMonth);

    // --- a reload with ?month= opens exactly that month -------------------
    view.unmount();
    window.history.replaceState(null, "", `/index.html#/history?month=${secondMonth}`);
    const reloaded = render(<LibraryPage data={await fetchLibrary()} />);
    const reloadedPanel = await wait(() =>
      element(reloaded.container, '[data-view-panel="history"]'),
    );
    const reopened = await wait(() => {
      const found = Array.from(
        reloadedPanel.querySelectorAll<HTMLElement>(
          '[data-component="MonthAccordion"]',
        ),
      ).map((section) => section.querySelector<HTMLElement>("button[aria-expanded]"));
      if (found.length !== Number(months)) throw new Error("the months did not render");
      return found;
    });
    expect(reopened[1]?.getAttribute("aria-expanded")).toBe("true");
    // Exactly it: the newest month the URL does not name stays folded.
    expect(reopened[0]?.getAttribute("aria-expanded")).toBe("false");
    expect(
      reopened.filter(
        (button, index) =>
          index !== 1 && button?.getAttribute("aria-expanded") === "true",
      ),
    ).toHaveLength(0);

    // --- the CSV the button points at is a real file ----------------------
    const csv = await realFetch(exportLink.getAttribute("href")!, {
      // The link is what a browser clicks; the header is how jsdom authenticates
      // the same request, since a browser would send the cookie.
      headers: { "X-Longbox-Token": token! },
    });
    expect(csv.status).toBe(200);
    expect(csv.headers.get("content-type")).toContain("text/csv");
    const body = await csv.text();
    expect(body.split("\r\n")[0]).toBe("month,read_on,series,issue,read_in");
    // Every read issue is in it, and no ids: the first data row names a book.
    expect(body.trim().split(/\r?\n/).length).toBe(Number(total) + 1);
    expect(body).not.toMatch(/canonical|comicvine|gcd_/i);
  }, 120_000);
});

/**
 * D39: the row's name is the way to the page it names.
 *
 * Three rows are checked because the three cases are different pages: a series
 * opens its volume (`#/volumes/<cv volume id>`), a book opens the Editions page with
 * that book selected (`#/editions?ed=<id>`, D36's param), and D24's unlisted volume
 * opens the same kind of volume page — its key is the ComicVine volume, negated,
 * and that is the id the route takes (D71 corrected D39, which had read the
 * negative key as "no page"). The read-via menu is asserted beside each link,
 * because a row carries a door and an action at once.
 */
describe("D39: a group row opens what it names", () => {
  it("links a series and an unlisted volume to their volume pages, and a book to its edition", async () => {
    const user = userEvent.setup();
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    /** The History panel, opening it if the view is somewhere else. */
    async function openHistory(): Promise<HTMLElement> {
      const showing = view.container.querySelector<HTMLElement>(
        '[data-view-panel="history"]',
      );
      if (showing) return showing;
      // The Library sections row carries History on the library-shaped views.
      const sections = view.container.querySelector<HTMLElement>(
        'nav[aria-label="Library sections"]',
      );
      const sectionLink = sections
        ? Array.from(
            sections.querySelectorAll<HTMLAnchorElement>("a[href]"),
          ).find((anchor) => anchor.getAttribute("href") === "#/history")
        : undefined;
      if (sectionLink) {
        await user.click(sectionLink);
        return wait(() => element(view.container, '[data-view-panel="history"]'));
      }
      // Anywhere else — a volume page, say — no sections row renders, and History
      // lives in the labelled Menu panel (DESIGN.md, Navigation at 68rem); only
      // Menu carries data-nav-toggle.
      const toggle = view.container.querySelector<HTMLButtonElement>("[data-nav-toggle]");
      if (!toggle) throw new Error("no Menu toggle to reach History from here");
      await user.click(toggle);
      const menu = await wait(() => {
        const found = view.container.querySelector<HTMLElement>('[data-nav-menu="Menu"]');
        if (!found) throw new Error("the Menu panel did not open");
        return found;
      });
      const link = menu.querySelector<HTMLAnchorElement>('a[data-view="history"]');
      if (!link) throw new Error("the Menu panel has no History link");
      await user.click(link);
      // The panel closes through presence: complete its exit explicitly.
      await finishPanelExit(view.container, "Menu");
      return wait(() => element(view.container, '[data-view-panel="history"]'));
    }

    /** One month's accordion header, by the heading the page prints. */
    async function openMonth(panel: HTMLElement, title: string): Promise<void> {
      const section = await wait(() => {
        const found = Array.from(
          panel.querySelectorAll<HTMLElement>('[data-component="MonthAccordion"]'),
        ).find((node) => node.querySelector("h2")?.textContent === title);
        if (!found) throw new Error(`no ${title} accordion`);
        return found;
      });
      const header = section.querySelector<HTMLElement>("button[aria-expanded]")!;
      if (header.getAttribute("aria-expanded") !== "true") await user.click(header);
      await wait(() => expect(header.getAttribute("aria-expanded")).toBe("true"));
    }

    // --- a series group: its name is the door to the volume page -----------
    const history = await openHistory();
    const seriesRow = await wait(() =>
      element(history, `[data-history-group="${seriesGroup}"]`),
    );
    const seriesLink = element(seriesRow, "[data-volume-link]");
    expect(seriesLink.getAttribute("href")).toBe(`#/volumes/${seriesVolume}`);
    // The action is a sibling of the door, not inside it: a click on "Read via"
    // must never be a click on the link.
    const readVia = element(seriesRow, 'button[aria-label="Read via"]');
    expect(seriesLink.contains(readVia)).toBe(false);
    // D57a: the action is quiet until the row is the one being read — dimmed on a
    // mouse, full on row hover or focus-within, and always full without a hover.
    const action = readVia.closest<HTMLElement>("[data-row-action]")!;
    expect(action.className).toContain("md:opacity-40");
    expect(action.className).toContain("md:group-hover:opacity-100");
    expect(action.className).toContain("md:group-focus-within:opacity-100");
    expect(action.className).toContain("opacity-100");

    // D80: the read-via menu opens and stays open. Its own fade-in ends with a
    // `transitionend`, which used to close the panel before an item could be chosen;
    // this opens it and closes it with Escape, so nothing is written.
    await user.click(readVia);
    const readViaMenu = await wait(() => screen.getByRole("menu"));
    // D212d: this panel is PORTALLED, and that reverses what this line used to pin.
    // D162 reasoned that at wide the menu is the row's action, "so its panel is
    // pattern 9's in-place one". The premise was false: the row's action sits inside the
    // month's `overflow-hidden` Collapse body exactly as the narrow one does, so the
    // panel under the last group of a month was cut off at the month's box and Set could
    // not be clicked — the owner's report. A body portal is the placement no ancestor
    // clips, and it is now what both branches use.
    expect(readViaMenu.parentElement).toBe(document.body);
    expect(readViaMenu.getAttribute("data-panel-portal")).toBe("true");
    expect(readViaMenu.className).toContain("fixed");
    expect(readViaMenu.className).not.toContain("absolute");
    expect(readViaMenu.closest('[data-component="Collapse"]')).toBeNull();
    fireEvent.transitionEnd(readViaMenu);
    expect(screen.getByRole("menu")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    await wait(() => expect(screen.queryByRole("menu")).toBeNull());

    await user.click(seriesLink);
    await wait(() => expect(window.location.hash).toBe(`#/volumes/${seriesVolume}`));
    await wait(() => element(view.container, '[data-view-panel="volume"]'));

    // --- a book group: its name opens that book on the Editions page -------
    const back = await openHistory();
    await openMonth(back, bookMonth);
    const bookRow = await wait(() => element(back, `[data-history-group="${bookGroup}"]`));
    const bookLink = element(bookRow, "[data-volume-link]");
    expect(bookLink.getAttribute("href")).toBe(`#/editions?ed=${bookId}`);
    await user.click(bookLink);
    await wait(() => element(view.container, '[data-view-panel="editions"]'));
    await wait(() =>
      expect(
        view.container.querySelector(`[data-edition-pane="edition:${bookId}"]`),
      ).not.toBe(null),
    );

    // --- an unlisted volume: the key is the ComicVine id, so it has a page ---
    // D71: the row's group id is that volume's, negated, and `#/volumes/<id>` takes
    // exactly that id. D72 pairs those volumes with their GCD series, after which
    // there is no unlisted row left to check — the series case above is then the
    // same door, and the driver's env says so by leaving the group empty.
    if (negativeGroup !== "") {
      const again = await openHistory();
      // The unlisted row's month is not necessarily the open one: open it by name.
      await openMonth(again, negativeMonth);
      const unlistedRow = await wait(() =>
        element(again, `[data-history-group="${negativeGroup}"]`),
      );
      const unlistedLink = element(unlistedRow, "[data-volume-link]");
      expect(unlistedLink.getAttribute("href")).toBe(`#/volumes/${negativeVolume}`);
      expect(unlistedLink.textContent?.trim()).not.toBe("");
      // It is still a row with an action: a door does not replace the menu.
      expect(element(unlistedRow, 'button[aria-label="Read via"]')).toBeTruthy();
      expect(element(unlistedRow, "button[aria-expanded]")).toBeTruthy();
      await user.click(unlistedLink);
      await wait(() =>
        expect(window.location.hash).toBe(`#/volumes/${negativeVolume}`),
      );
      await wait(() => element(view.container, '[data-view-panel="volume"]'));
    } else {
      // Nothing is unlisted any more, which is D72's whole claim: every read's row
      // is a series row, and the series assertion above already proved it opens.
      expect(negativeVolume).toBe("");
    }
  }, 180_000);

  /**
   * D162: the owner's "the read via button gets cut off on mobile now, again".
   *
   * Below md D149e builds the read-via menu inside the group's expanded body, and
   * `Collapse`'s inner wrapper is `overflow-hidden` — so the panel the item reveals
   * was clipped to the row's box (measured at 390×844: 141.5px of a 171.3px panel
   * cut off). The panel now leaves the tree for a `document.body` portal, placed
   * `fixed` from the trigger's rect. This is the page half of the claim; the wide
   * half (still an in-place `absolute` panel) is pinned in the test above.
   */
  it("portals the read-via panel out of the group body below md", async () => {
    const real = window.matchMedia;
    // jsdom has no media queries; this is the 390px window the owner reported on.
    window.matchMedia = ((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      dispatchEvent: () => false,
    })) as unknown as typeof window.matchMedia;
    try {
      const user = userEvent.setup();
      const view = render(<LibraryPage data={await fetchLibrary()} />);
      // Below 68rem the header keeps Search, the bell and Menu, and History lives
      // in the labelled Menu panel (DESIGN.md, Navigation at 68rem) — the old
      // single hamburger drawer is gone.
      await user.click(element(view.container, "[data-nav-toggle]"));
      const navMenu = await wait(() => element(view.container, '[data-nav-menu="Menu"]'));
      const historyLink = element(navMenu, 'a[data-view="history"]');
      await user.click(historyLink);
      // Presence keeps the closing panel mounted and inert until its exit
      // transition ends; complete that exit explicitly.
      await finishPanelExit(view.container, "Menu");
      const panel = await wait(() => element(view.container, '[data-view-panel="history"]'));
      // The newest month opens itself, and only an open group has a body to build in.
      const row = await wait(() => element(panel, "[data-history-group]"));
      const chevron = element(row, "button[aria-controls]");
      if (chevron.getAttribute("aria-expanded") !== "true") await user.click(chevron);
      await wait(() => expect(chevron.getAttribute("aria-expanded")).toBe("true"));

      const trigger = await wait(() =>
        element(row, '[data-row-action-body] button[aria-label="Read via"]'),
      );
      // The trigger really is inside the clip — this is the shape that was cut off.
      expect(trigger.closest('[data-component="Collapse"]')).not.toBeNull();
      expect(trigger.closest("[data-row-action-body]")).not.toBeNull();

      await user.click(trigger);
      const menu = await wait(() => screen.getByRole("menu"));
      // ...and the panel the reader sees is outside it, in the body, placed fixed.
      expect(menu.parentElement).toBe(document.body);
      expect(menu.getAttribute("data-panel-portal")).toBe("true");
      expect(getComputedStyle(menu).position).toBe("fixed");
      expect(menu.closest("[data-history-group]")).toBeNull();
      expect(menu.closest("[data-row-action-body]")).toBeNull();
      expect(menu.closest('[data-component="Collapse"]')).toBeNull();
      // Placed from the trigger's rect, not left at the origin.
      expect(menu.style.left).not.toBe("");
      expect(menu.style.top).not.toBe("");

      // A click inside the portalled panel is a click on the menu: the item reveals
      // the picker and the panel stays up rather than closing as "outside".
      await user.click(screen.getByRole("menuitem", { name: "Read via…" }));
      await wait(() => expect(screen.getByRole("menu")).toBeTruthy());

      fireEvent.keyDown(document, { key: "Escape" });
      await wait(() => expect(document.activeElement).toBe(trigger));
    } finally {
      if (real) window.matchMedia = real;
      else delete (window as unknown as { matchMedia?: unknown }).matchMedia;
    }
  }, 180_000);

  /**
   * D212d: the WIDE branch clips too — the owner's report.
   *
   * On a desktop window the row's read-via menu is the one in the row's *head*
   * (`action`), not the one inside the expanded body. Both sit under the month's
   * `overflow-hidden` Collapse, so the panel under the last group of a month was cut off
   * at the month's own box and Set could not be clicked. D162 portalled the narrow
   * branch only; this pins that the wide one is portalled as well, and that its panel is
   * no longer a descendant of the clipping row.
   */
  it("portals the wide read-via panel out of the month it is folded into", async () => {
    // jsdom has no media queries and `lib/media` falls back to `innerWidth` (1024), so
    // this is the desktop branch without stubbing anything — say so out loud, because
    // the whole point is that it is NOT the narrow one.
    expect(window.innerWidth).toBeGreaterThanOrEqual(768);
    const user = userEvent.setup();
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await user.click(screen.getByRole("link", { name: "History" }));
    const panel = await wait(() => element(view.container, '[data-view-panel="history"]'));

    // The newest month opens itself; any open group is a row to read from.
    const row = await wait(() => element(panel, "[data-history-group]"));
    const chevron = element(row, "button[aria-controls]");
    if (chevron.getAttribute("aria-expanded") !== "true") await user.click(chevron);
    await wait(() => expect(chevron.getAttribute("aria-expanded")).toBe("true"));

    // The wide trigger is the row's head action, not the in-body one.
    const trigger = await wait(() =>
      element(row, '[data-row-action] button[aria-label="Read via"]'),
    );
    expect(row.querySelector("[data-row-action-body]")).toBeNull();
    // It really is inside the clip — this is the shape that was cut off.
    expect(trigger.closest('[data-component="Collapse"]')).not.toBeNull();

    await user.click(trigger);
    const menu = await wait(() => screen.getByRole("menu"));
    expect(menu.parentElement).toBe(document.body);
    expect(menu.getAttribute("data-panel-portal")).toBe("true");
    expect(getComputedStyle(menu).position).toBe("fixed");
    // No ancestor of the panel clips any more, which is what makes the picker reachable.
    expect(menu.closest("[data-history-group]")).toBeNull();
    expect(menu.closest('[data-component="Collapse"]')).toBeNull();
    expect(menu.closest('[data-component="MonthAccordion"]')).toBeNull();
    expect(menu.style.left).not.toBe("");
    expect(menu.style.top).not.toBe("");

    // And the picker opens inside that panel rather than inside the row.
    await user.click(screen.getByRole("menuitem", { name: "Read via…" }));
    const picker = await wait(() => {
      const found = menu.querySelector<HTMLElement>("[data-read-via-picker]");
      if (!found) throw new Error("the picker did not open in the portalled panel");
      return found;
    });
    expect(picker.closest("[data-history-group]")).toBeNull();
  }, 180_000);
});

/**
 * D188: a book whose reads span several series lists one block per series.
 *
 * The Green Lantern by Geoff Johns Omnibus interleaves its three series — GL Rebirth #1,
 * GL #1, GL Corps: Recharge #1, GL Rebirth #2 — so the old split on *consecutive*
 * same-series runs printed GL Rebirth as a dozen one-pill blocks, "all separated". A
 * block is a series, not a run: one block per series across the whole group, its pills in
 * number order in one row, and its label a link to that series' volume page.
 */
describe("D188: a book's series blocks group across the group and link to the volume", () => {
  it("prints one block per series, in number order, with a linked label", async () => {
    const blockGroup = requireEnv(process.env.LONGBOX_TEST_BLOCK_GROUP, "LONGBOX_TEST_BLOCK_GROUP");
    const blockMonth = requireEnv(process.env.LONGBOX_TEST_BLOCK_MONTH, "LONGBOX_TEST_BLOCK_MONTH");
    const blockSeries = requireEnv(process.env.LONGBOX_TEST_BLOCK_SERIES, "LONGBOX_TEST_BLOCK_SERIES");
    const blockVolume = requireEnv(process.env.LONGBOX_TEST_BLOCK_VOLUME, "LONGBOX_TEST_BLOCK_VOLUME");
    const blockCount = Number(
      requireEnv(process.env.LONGBOX_TEST_BLOCK_COUNT, "LONGBOX_TEST_BLOCK_COUNT"),
    );
    const blockFirst = requireEnv(process.env.LONGBOX_TEST_BLOCK_FIRST, "LONGBOX_TEST_BLOCK_FIRST");
    const blockLast = requireEnv(process.env.LONGBOX_TEST_BLOCK_LAST, "LONGBOX_TEST_BLOCK_LAST");
    // The month's own key, so the pin can open the month by its address.
    const blockKey = requireEnv(process.env.LONGBOX_TEST_BLOCK_KEY, "LONGBOX_TEST_BLOCK_KEY");

    const user = userEvent.setup();
    // The month opens by its own address, the way a bookmark opens it, so the pin starts
    // from the state it is about: the blocks inside a book whose reads span series.
    window.history.replaceState(null, "", `/index.html#/history?month=${blockKey}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await wait(() => element(view.container, '[data-view-panel="history"]'));

    // Every look-up starts from the container: an accordion or a row re-renders, so a
    // node captured before a click is one to look up again, not one to trust.
    const section = (): HTMLElement | undefined =>
      Array.from(
        view.container.querySelectorAll<HTMLElement>('[data-component="MonthAccordion"]'),
      ).find((node) => node.querySelector("h2")?.textContent === blockMonth);
    await wait(() => {
      const button = section()?.querySelector<HTMLElement>("button[aria-expanded]");
      if (!button) throw new Error(`no ${blockMonth} accordion`);
      expect(button.getAttribute("aria-expanded")).toBe("true");
      return button;
    });

    const row = (): HTMLElement | undefined =>
      section()?.querySelector<HTMLElement>(`[data-history-group="${blockGroup}"]`) ??
      undefined;
    // The chevron, not the row's "read via" menu: the menu button is `aria-expanded`
    // too, and clicking it opens a popover that never renders the body.
    const chevron = (): HTMLElement | undefined =>
      row()?.querySelector<HTMLElement>(
        'button[aria-label^="Expand"], button[aria-label^="Collapse"]',
      ) ?? undefined;
    const rowHead = await wait(() => {
      const button = chevron();
      if (!button) throw new Error(`no ${blockGroup} row in ${blockMonth}`);
      return button;
    });
    if ((rowHead.getAttribute("aria-label") ?? "").startsWith("Expand")) {
      await user.click(rowHead);
    }
    await wait(() =>
      expect(chevron()?.getAttribute("aria-label") ?? "").toMatch(/^Collapse/),
    );

    // One label per series, whatever the issues' order: the block is the series.
    await wait(() => {
      const found = row()?.querySelector<HTMLElement>(`[data-history-series="${blockSeries}"]`);
      if (!found) throw new Error(`no ${blockSeries} block in ${blockGroup}`);
      return found;
    });
    const labels = Array.from(
      row()!.querySelectorAll<HTMLElement>("[data-history-series]"),
    ).map((node) => node.textContent);
    expect(new Set(labels).size).toBe(labels.length);
    expect(labels.filter((name) => name === blockSeries)).toHaveLength(1);

    // The label is the door to the volume page, as a volume group's row is.
    const label = row()!.querySelector<HTMLAnchorElement>(
      `[data-history-series="${blockSeries}"]`,
    )!;
    expect(label.tagName).toBe("A");
    expect(label.getAttribute("href")).toBe(`#/volumes/${blockVolume}`);

    // One row of pills for that series, in number order: every one of its reads is in
    // this block, so the chips (once the collapsed runs are opened) are the series.
    const block = (): HTMLElement | undefined =>
      row()
        ?.querySelector<HTMLElement>(`[data-history-series="${blockSeries}"]`)
        ?.parentElement ?? undefined;
    for (;;) {
      const run = block()?.querySelector<HTMLElement>("[data-run]");
      if (!run) break;
      await user.click(run);
    }
    const chips = Array.from(
      block()!.querySelectorAll<HTMLElement>("[data-history-issue]"),
    );
    expect(chips).toHaveLength(blockCount);
    expect(chips[0].textContent).toBe(`#${blockFirst}`);
    expect(chips[chips.length - 1].textContent).toBe(`#${blockLast}`);
  }, 120_000);
});
