/**
 * D8's done-check, in the browser-shaped half: jsdom against a real server.
 *
 * The claim has two parts and each is asserted against the rendered DOM:
 *
 * 1. no two rows share a title — the panel and the table print C2's
 *    `display_title`, and the titles the page drew are compared pairwise;
 * 2. the Own toggle works from both tabs — the table's row owns a book and the
 *    pane un-owns it again, with the header's count following the server.
 *
 * It also proves the shapes DESIGN.md asks for: the Owned row is a pattern 5 row
 * with a kind word and a mono count and **no bar or percentage**, the pane's
 * issues are grouped by volume in reading order, the read check writes, and a
 * custom book can be renamed and deleted inline.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { detailSlideClass, detailSlideDirection } from "./lib/swapping";
import { type RecordedCall as Recorded, recordFetch, recorded, requireEnv, stopRecording } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const editionId = Number(process.env.LONGBOX_TEST_EDITION_ID ?? "0");
const editionName = process.env.LONGBOX_TEST_EDITION_NAME ?? "";
const editionIssues = Number(process.env.LONGBOX_TEST_EDITION_ISSUES ?? "0");
const unreadIssue = Number(process.env.LONGBOX_TEST_UNREAD_ISSUE ?? "0");
const customName = process.env.LONGBOX_TEST_CUSTOM_NAME ?? "";
const customRename = process.env.LONGBOX_TEST_CUSTOM_RENAME ?? "";
// D79: a volume holding at least two shelf issues the book does not, so the picker
// has a run to group and one batched request has something to carry.
const pickLabel = process.env.LONGBOX_TEST_PICK_LABEL ?? "";
// D135: how many of this book's issues another *owned* book also holds. Empty means
// the spec is not being run for this claim.
const ownedElsewhere = process.env.LONGBOX_TEST_OWNED_ELSEWHERE ?? "";

function hits(method: string, contains: string): Recorded[] {
  return recorded.filter(
    (call) => call.method === method && call.url.includes(contains),
  );
}

function element(container: HTMLElement, selector: string): HTMLElement {
  const found = container.querySelector(selector);
  if (!(found instanceof HTMLElement)) throw new Error(`${selector} is missing`);
  return found;
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  if (token) setSessionToken(token);
  recordFetch();
});

afterEach(() => {
  cleanup();
  stopRecording();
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

describe("the Editions page against the real API", () => {
  it("draws unique titles and owns from both tabs", async () => {
    const user = userEvent.setup();
    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);
    let panel = await openEditions(user, view.container);

    // --- The header states two numbers, and the tabs are Owned/Browse -----
    const meta = await waitFor(
      () => element(panel, "[data-component='PageHeader'] p[data-page-meta]"),
      { timeout: 20_000 },
    );
    expect(meta.className).toContain("tabular-nums");
    expect(meta.className).toContain("text-muted");
    expect(meta.textContent).toMatch(/^\d[\d,]* owned · \d[\d,]* touching your shelf$/);
    const tabs = Array.from(panel.querySelectorAll('[role="tab"]')).map((tab) =>
      tab.textContent?.trim().split(/\s+/)[0],
    );
    expect(tabs).toEqual(["Owned", "Browse"]);

    // --- Browse is search-first -------------------------------------------
    await user.click(within(panel).getByRole("tab", { name: /Browse/ }));
    const browse = await waitFor(() => element(panel, "[data-browse-editions]"), {
      timeout: 20_000,
    });
    expect(browse.querySelector("[data-edition-row]")).toBeNull();
    expect(browse.textContent).toContain("Search editions by name");
    // D31: an empty case is the skeleton's Empty state — a serif italic sentence —
    // not a grey paragraph that happens to sit where the table would be.
    const empty = browse.querySelector<HTMLElement>('[data-component="EmptyState"]');
    expect(empty).not.toBeNull();
    expect(empty!.querySelector("p")?.className).toContain("italic");

    await user.type(within(browse).getByLabelText("Search editions"), "52");
    const rows = await waitFor(
      () => {
        const found = Array.from(
          panel.querySelectorAll<HTMLElement>("[data-edition-row]"),
        );
        if (found.length < 2) throw new Error("the search returned too few rows");
        return found;
      },
      { timeout: 25_000 },
    );

    // Done-check 1: no two rows share a title. D78 puts the title on the row's
    // second line, in its own element.
    const titles = rows.map(
      (row) => row.querySelector("[data-edition-title]")?.textContent?.trim() ?? "",
    );
    expect(titles.length).toBeGreaterThan(1);
    expect(new Set(titles).size).toBe(titles.length);
    expect(titles.every((title) => title.length > 0)).toBe(true);

    // D78: two lines per row — the thumb, the kind word and the counts on the
    // first, the whole title wrapping on the second — so a long title ("Robin:
    // Tim Drake Compendium Vol. 1") is readable at the panel's width. jsdom
    // measures everything as zero, so the pin is structural: the title is its
    // own element below the first line, and nothing ellipsizes it.
    for (const row of rows) {
      const title = row.querySelector<HTMLElement>("[data-edition-title]");
      expect(title).not.toBeNull();
      expect(row.firstElementChild?.contains(title!)).toBe(false);
      expect(row.lastElementChild).toBe(title);
      expect(title!.className).not.toMatch(/truncate|line-clamp|whitespace-nowrap/);
      expect(title!.className).toContain("break-words");
    }
    // The table is gone: a five-column row could not give the title a line.
    expect(browse.querySelector("table")).toBeNull();
    // The counts kept their places, as one mono line on the first row line.
    expect(rows[0]!.textContent ?? "").toMatch(/\d+ issues · \d+ on\s*shelf/);
    // No id, no source, nothing from behind the curtain.
    expect(browse.textContent).not.toMatch(/gcd|comicvine/i);
    // D31: no pixel size survives anywhere on the page.
    expect(panel.innerHTML).not.toMatch(/text-\[1[01]px\]|text-\[10px\]|text-\[11px\]/);

    // --- Own from the list -------------------------------------------------
    const target = rows.find((row) => row.textContent?.includes(editionName));
    if (!target) throw new Error(`no row for ${editionName} in the 52 results`);
    const targetId = Number(target.getAttribute("data-edition-row"));
    expect(targetId).toBe(editionId);
    await user.click(within(target).getByRole("button", { name: /^(Own|Owned)$/ }));
    await waitFor(
      () => {
        const puts = hits("PUT", `/editions/${editionId}/owned`);
        expect(puts.length).toBe(1);
        expect(puts[0]?.status).toBe(200);
      },
      { timeout: 25_000 },
    );

    // --- The Owned pane ----------------------------------------------------
    await user.click(within(panel).getByRole("tab", { name: /Owned/ }));
    const masterRow = await waitFor(
      () => {
        const found = Array.from(
          panel.querySelectorAll<HTMLElement>('[data-component="MasterRow"]'),
        ).find((item) => item.textContent?.includes(editionName));
        if (!found) throw new Error("the owned row is missing");
        return found;
      },
      { timeout: 25_000 },
    );
    // The row is a pattern 5 row: a kind word and a mono count, never a bar or a
    // fraction of a bar behind it (DESIGN's Not inherited section).
    expect(element(masterRow, "[data-kind-badge]").textContent?.trim().length).toBeGreaterThan(0);
    expect(masterRow.querySelector("[data-progress]")).toBeNull();
    expect(masterRow.textContent ?? "").not.toMatch(/%/);
    // D78: the owned row stacks too — kind word and count on the first line, the
    // whole title in its own element below it.
    const rowTitle = masterRow.querySelector<HTMLElement>("[data-master-row-title]");
    expect(rowTitle?.textContent).toContain(editionName);
    expect(masterRow.firstElementChild?.contains(rowTitle!)).toBe(false);
    expect(rowTitle!.className).toContain("[overflow-wrap:anywhere]");
    expect(rowTitle!.className).not.toMatch(/truncate|line-clamp|whitespace-nowrap/);

    await user.click(masterRow);
    const pane = await waitFor(
      () => element(panel, `[data-edition-pane="edition:${editionId}"]`),
      { timeout: 25_000 },
    );
    expect(element(pane, "[data-edition-stats]").textContent).toMatch(
      /· owned · \d+ read · \d+ total$/,
    );

    // D116 (c): the book's own name is never clipped, and on a phone it sits under the
    // cover rather than beside it. It was `line-clamp-2` beside a 78px cover, so the
    // second line of a long title was cut — the one word the pane exists to say.
    const paneTitle = element(pane, "[data-edition-title]");
    expect(paneTitle.className).not.toMatch(/line-clamp|truncate|whitespace-nowrap/);
    expect(paneTitle.className).toContain("text-balance");
    expect(paneTitle.className).toContain("max-[48rem]:text-[1.9rem]");
    const titleBlock = paneTitle.parentElement!;
    const stack = titleBlock.parentElement!;
    expect(stack.className).toContain("flex-col");
    expect(stack.className).toContain("lg:flex-row");
    // The picture is the row's first child and the name's block the last, so stacked
    // the name is below the cover and never beside it.
    expect(
      stack.firstElementChild?.querySelector("[data-edition-cover], [data-cover-monogram]"),
    ).not.toBeNull();
    expect(stack.lastElementChild).toBe(titleBlock);

    // D116 (g): a changed selection slides the content on a desktop. The pose lives
    // one frame, so what is pinned here is the rule and the wrapper that runs it.
    expect(detailSlideDirection("edition:1", "edition:3", ["edition:1", "edition:2", "edition:3"]))
      .toBe("forward");
    expect(detailSlideDirection("edition:3", "edition:1", ["edition:1", "edition:2", "edition:3"]))
      .toBe("backward");
    // A key the list does not hold — the first open — travels forward, not at random.
    expect(detailSlideDirection("", "edition:1", ["edition:1"])).toBe("forward");
    // A selection that did not change moves nothing at all.
    expect(detailSlideDirection("edition:1", "edition:1", ["edition:1"])).toBe("idle");
    expect(detailSlideClass("forward")).toContain("md:translate-x-6");
    expect(detailSlideClass("backward")).toContain("md:-translate-x-6");
    expect(detailSlideClass("idle")).toContain("md:translate-x-0");
    const slider = panel.querySelector<HTMLElement>("[data-detail-slide]")!;
    expect(slider, "the detail pane has no slide wrapper").not.toBeNull();
    expect(slider.contains(pane)).toBe(true);
    expect(slider.hasAttribute("data-motion-move"), "the slide ignores reduced motion")
      .toBe(true);
    // One frame in the incoming pose, then home: jsdom's frame clock is a timer, so
    // the pose is read after it, not synchronously.
    await waitFor(() => expect(slider.getAttribute("data-detail-slide")).toBe("idle"), {
      timeout: 20_000,
    });
    await waitFor(
      () => {
        expect(pane.querySelectorAll("[data-contents-issue]").length).toBe(
          editionIssues,
        );
      },
      { timeout: 25_000 },
    );

    // --- The read check writes, and writes the same fact back -------------
    if (unreadIssue > 0) {
      const check = await waitFor(
        () => element(pane, `[data-read-check="${unreadIssue}"]`),
        { timeout: 25_000 },
      );
      expect(check.getAttribute("aria-pressed")).toBe("false");
      await user.click(check);
      await waitFor(
        () => {
          const puts = hits("PUT", `/issues/${unreadIssue}/read`);
          expect(puts.length).toBe(1);
          expect(puts[0]?.status).toBe(200);
        },
        { timeout: 25_000 },
      );
      await waitFor(
        () => {
          expect(
            element(pane, `[data-read-check="${unreadIssue}"]`).getAttribute(
              "aria-pressed",
            ),
          ).toBe("true");
        },
        { timeout: 25_000 },
      );
      // Put it back: a test that leaves a read mark has changed the owner's data.
      // DESIGN.md's Busy rule ignores a second press until this write finishes, so
      // wait for the control to stop being busy before pressing it again.
      await waitFor(
        () => {
          expect(
            element(pane, `[data-read-check="${unreadIssue}"]`).getAttribute(
              "aria-busy",
            ),
          ).toBeNull();
        },
        { timeout: 25_000 },
      );
      await user.click(element(pane, `[data-read-check="${unreadIssue}"]`));
      await waitFor(
        () => {
          expect(hits("DELETE", `/issues/${unreadIssue}/read`).length).toBe(1);
        },
        { timeout: 25_000 },
      );
      await waitFor(
        () => {
          expect(
            element(pane, `[data-read-check="${unreadIssue}"]`).getAttribute(
              "aria-busy",
            ),
          ).toBeNull();
        },
        { timeout: 25_000 },
      );
    }

    // --- Un-own from the pane: the second place the toggle works ----------
    await user.click(element(pane, `[data-owned-toggle="${editionId}"]`));
    await waitFor(
      () => {
        const deletes = hits("DELETE", `/editions/${editionId}/owned`);
        expect(deletes.length).toBe(1);
        expect(deletes[0]?.status).toBe(200);
      },
      { timeout: 25_000 },
    );
    await waitFor(
      () => {
        expect(panel.textContent).toMatch(/0 owned · [\d,]+ touching your shelf/);
      },
      { timeout: 25_000 },
    );

    // --- A custom book: inline create, rename, delete ---------------------
    await user.click(within(panel).getByRole("button", { name: "New edition" }));
    await user.type(
      within(panel).getByLabelText("New edition name"),
      customName,
    );
    await user.click(within(panel).getByRole("button", { name: "Create" }));
    const customPane = await waitFor(
      () => element(panel, '[data-edition-pane^="custom:"]'),
      { timeout: 25_000 },
    );
    const customId = Number(
      customPane.getAttribute("data-edition-pane")?.split(":")[1],
    );
    expect(element(customPane, "[data-edition-title]").textContent).toBe(customName);
    // A custom book's badge says Custom, which is the one word the row can say
    // about a book GCD never indexed.
    expect(
      Array.from(panel.querySelectorAll("[data-kind-badge]")).some(
        (badge) => badge.textContent?.trim() === "Custom",
      ),
    ).toBe(true);

    // Rename it from the pattern 9 menu, inline, without a modal.
    await user.click(within(customPane).getByRole("button", { name: "Actions" }));
    // D80: the enter's transitionend used to close this menu before an item could be
    // clicked; it is still open here, with its items reachable.
    fireEvent.transitionEnd(screen.getByRole("menu"));
    expect(screen.getByRole("menuitem", { name: "Rename this book" })).toBeTruthy();
    await user.click(screen.getByRole("menuitem", { name: "Rename this book" }));
    const nameField = within(customPane).getByLabelText("Book name");
    await user.clear(nameField);
    await user.type(nameField, customRename);
    await user.click(within(customPane).getByRole("button", { name: "Save" }));
    await waitFor(
      () => {
        const puts = hits("PUT", `/user-editions/${customId}`);
        expect(puts.length).toBe(1);
        expect(puts[0]?.status).toBe(200);
      },
      { timeout: 25_000 },
    );
    await waitFor(
      () => {
        expect(element(customPane, "[data-edition-title]").textContent).toBe(
          customRename,
        );
      },
      { timeout: 25_000 },
    );

    // Delete it: the one confirmation the page has, because this one is not
    // reversible.
    await user.click(within(customPane).getByRole("button", { name: "Actions" }));
    await user.click(screen.getByRole("menuitem", { name: "Delete this book" }));
    const dialog = await waitFor(
      () => element(document.body, '[role="dialog"]'),
      { timeout: 20_000 },
    );
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(
      () => {
        const deletes = hits("DELETE", `/user-editions/${customId}`);
        expect(deletes.length).toBe(1);
        expect(deletes[0]?.status).toBe(204);
      },
      { timeout: 25_000 },
    );

    process.stdout.write(`REQUESTS ${JSON.stringify(recorded)}\n`);
  }, 300_000);
  /**
   * D77: choosing a book is an address, and changing tabs puts the address down.
   *
   * The owner reported this from the page: pick a book on Owned, click Browse, and the
   * table is pinned to that one row — `?ed=` is still in the URL — so the search cannot
   * move it. The pins below are the three halves of the fix: the choice is in the
   * address, a tab swap takes it out, and a link that already carries one still opens
   * it.
   */
  it("clears the chosen book when the tab changes", async () => {
    const user = userEvent.setup();
    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);
    const panel = await openEditions(user, view.container);

    // Own the omnibus from Browse first: the Owned panel lists what is owned, so the
    // owner's own workflow (own, then read the pane) is what this test walks.
    await user.click(within(panel).getByRole("tab", { name: /Browse/ }));
    const browse = await waitFor(() => element(panel, "[data-browse-editions]"), {
      timeout: 20_000,
    });
    await user.type(within(browse).getByLabelText("Search editions"), "52");
    const target = await waitFor(
      () => {
        const found = Array.from(
          panel.querySelectorAll<HTMLElement>("[data-edition-row]"),
        ).find((item) => Number(item.getAttribute("data-edition-row")) === editionId);
        if (!found) throw new Error("the omnibus row is missing");
        return found;
      },
      { timeout: 25_000 },
    );
    await user.click(within(target).getByRole("button", { name: /^(Own|Owned)$/ }));
    await waitFor(
      () => {
        expect(hits("PUT", `/editions/${editionId}/owned`)[0]?.status).toBe(200);
      },
      { timeout: 25_000 },
    );

    // --- Choosing a book on Owned puts it in the address ------------------
    await user.click(within(panel).getByRole("tab", { name: /Owned/ }));
    const masterRow = await waitFor(
      () => {
        const found = Array.from(
          panel.querySelectorAll<HTMLElement>('[data-component="MasterRow"]'),
        ).find((item) => item.textContent?.includes(editionName));
        if (!found) throw new Error("the owned row is missing");
        return found;
      },
      { timeout: 25_000 },
    );
    await user.click(masterRow);
    await waitFor(
      () => {
        // The short, copyable form: `?ed=<id>`, and no default tab noise.
        expect(window.location.hash).toContain(`ed=${editionId}`);
        expect(window.location.hash).not.toContain("tab=");
      },
      { timeout: 20_000 },
    );

    // --- ...and swapping the tab takes it back out ------------------------
    await user.click(within(panel).getByRole("tab", { name: /Browse/ }));
    await waitFor(
      () => {
        expect(window.location.hash).toContain("tab=browse");
        expect(window.location.hash).not.toContain("ed=");
      },
      { timeout: 20_000 },
    );
    // The search keeps what it was filtering on — the tab is what changed — and the
    // table is the catalogue again rather than the one row a selection pins it to.
    expect(window.location.hash).toContain("q=52");
    const rows = await waitFor(
      () => {
        const found = Array.from(
          panel.querySelectorAll<HTMLElement>("[data-edition-row]"),
        );
        if (found.length < 2) throw new Error("the table is still pinned to one book");
        return found;
      },
      { timeout: 25_000 },
    );
    expect(rows.some((row) => row.getAttribute("data-selected") === "true")).toBe(
      false,
    );

    // Leave the shelf as it was: this test owned the omnibus, so it un-owns it.
    await user.click(within(panel).getByRole("tab", { name: /Owned/ }));
    const ownedRow = await waitFor(
      () => {
        const found = Array.from(
          panel.querySelectorAll<HTMLElement>('[data-component="MasterRow"]'),
        ).find((item) => item.textContent?.includes(editionName));
        if (!found) throw new Error("the owned row is missing");
        return found;
      },
      { timeout: 25_000 },
    );
    await user.click(ownedRow);
    const pane = await waitFor(
      () => element(panel, `[data-edition-pane="edition:${editionId}"]`),
      { timeout: 25_000 },
    );
    await user.click(element(pane, `[data-owned-toggle="${editionId}"]`));
    await waitFor(
      () => {
        expect(hits("DELETE", `/editions/${editionId}/owned`)[0]?.status).toBe(200);
      },
      { timeout: 25_000 },
    );
  }, 300_000);

  /**
   * D79: the first edit of a printed book makes it the owner's own book.
   *
   * `edition_issue` is derived and a rebuild rewrites it, so the pane cannot edit a
   * derived book in place. Removing an issue copies the book (name, kind, cover,
   * every issue) in one transaction and takes the issue out of the copy; the pane
   * moves to the copy, which is now the book being edited. The picker then adds
   * several issues in one batched request, because a run from one volume is the
   * thing an owner actually has in his hands.
   *
   * The printed book's own tables are asserted unchanged by `test_editions_page.py`
   * around this run (it digests `canonical_edition` and `edition_issue` before and
   * after), so this test is free to prove the DOM and the requests.
   */
  it("forks a printed book on its first edit and adds a run in one request", async () => {
    const user = userEvent.setup();
    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);
    const panel = await openEditions(user, view.container);

    // Own it first: the Owned panel lists what is owned, and the pane lives there.
    await user.click(within(panel).getByRole("tab", { name: /Browse/ }));
    const browse = await waitFor(() => element(panel, "[data-browse-editions]"), {
      timeout: 20_000,
    });
    await user.type(within(browse).getByLabelText("Search editions"), "52");
    const target = await waitFor(() => element(panel, `[data-edition-row="${editionId}"]`), {
      timeout: 25_000,
    });
    await user.click(within(target).getByRole("button", { name: /^(Own|Owned)$/ }));
    await waitFor(
      () => {
        expect(hits("PUT", `/editions/${editionId}/owned`)[0]?.status).toBe(200);
      },
      { timeout: 25_000 },
    );

    await user.click(within(panel).getByRole("tab", { name: /Owned/ }));
    const row = await waitFor(
      () => {
        const found = Array.from(
          panel.querySelectorAll<HTMLElement>('[data-component="MasterRow"]'),
        ).find((item) => item.textContent?.includes(editionName));
        if (!found) throw new Error("the owned row is missing");
        return found;
      },
      { timeout: 25_000 },
    );
    await user.click(row);
    const pane = await waitFor(
      () => element(panel, `[data-edition-pane="edition:${editionId}"]`),
      { timeout: 25_000 },
    );
    const printed = pane.querySelectorAll("[data-contents-issue]").length;
    expect(printed).toBe(editionIssues);

    // --- The first remove forks the book --------------------------------
    const victim = Number(
      element(pane, "[data-remove-contents-issue]").getAttribute(
        "data-remove-contents-issue",
      ),
    );
    expect(victim).toBeGreaterThan(0);
    await user.click(element(pane, `[data-remove-contents-issue="${victim}"]`));
    await waitFor(
      () => {
        const forks = hits("POST", `/editions/${editionId}/fork`);
        expect(forks.length).toBe(1);
        expect(forks[0]?.status).toBe(200);
        expect(JSON.parse(forks[0]?.body ?? "{}")).toMatchObject({
          remove: [victim],
          add: [],
        });
      },
      { timeout: 25_000 },
    );

    // The pane is the copy now: every issue but the one removed, the book's own
    // title, and the word that says it is the owner's own book.
    const copyPane = await waitFor(
      () => element(panel, '[data-edition-pane^="custom:"]'),
      { timeout: 25_000 },
    );
    const copyId = Number(
      copyPane.getAttribute("data-edition-pane")?.split(":")[1],
    );
    expect(copyId).toBeGreaterThan(0);
    expect(copyPane.querySelectorAll("[data-contents-issue]").length).toBe(
      printed - 1,
    );
    expect(copyPane.querySelector(`[data-contents-issue="${victim}"]`)).toBeNull();
    expect(element(copyPane, "[data-edition-title]").textContent).toContain(
      editionName,
    );
    expect(element(copyPane, "[data-edition-stats]").textContent).toContain(
      "custom",
    );
    // The fork carries the cover it copied.
    expect(copyPane.querySelector("[data-edition-cover]")).not.toBeNull();
    // The address names the copy, so a reload opens the book being edited.
    await waitFor(() => {
      expect(window.location.hash).toContain(`ed=custom%3A${copyId}`);
    });

    // --- One edit, one fork: a second edit lands on the same copy --------
    const another = Number(
      element(copyPane, "[data-remove-contents-issue]").getAttribute(
        "data-remove-contents-issue",
      ),
    );
    await user.click(element(copyPane, `[data-remove-contents-issue="${another}"]`));
    await waitFor(
      () => {
        // A custom book removes through the plain route — it is not a fork request.
        expect(
          hits("DELETE", `/user-editions/${copyId}/issues/${another}`)[0]?.status,
        ).toBe(204);
      },
      { timeout: 25_000 },
    );
    expect(hits("POST", `/editions/${editionId}/fork`).length).toBe(1);

    // --- The picker: a run from one volume, one batched POST -------------
    const filter = within(copyPane).getByLabelText("Add a shelf issue");
    await user.clear(filter);
    await user.type(filter, pickLabel);
    // The matches are grouped, the longest run first: the first group is the one
    // the "add all" button is worth clicking, so the pin ticks two of its rows.
    const { group, boxes } = await waitFor(
      () => {
        const found = copyPane.querySelector<HTMLElement>("[data-pick-volume]");
        if (!found) throw new Error("the picker has drawn no volume");
        const rows = Array.from(
          found.querySelectorAll<HTMLInputElement>("[data-pick-issue]"),
        );
        if (rows.length < 2) throw new Error("the first run holds fewer than two");
        return { group: found, boxes: rows.slice(0, 2) };
      },
      { timeout: 20_000 },
    );
    expect(group.getAttribute("data-pick-volume")?.toLowerCase()).toContain(
      pickLabel.toLowerCase(),
    );
    // Grouped by volume, with the whole run one click away.
    expect(
      within(group).getByRole("button", { name: /^Add all \d+ from this volume$/ })
        .textContent,
    ).toMatch(/^Add all \d+ from this volume$/);
    const chosen = boxes.map((box) => Number(box.getAttribute("data-pick-issue")));

    const before2 = copyPane.querySelectorAll("[data-contents-issue]").length;
    for (const box of boxes) await user.click(box);
    const addSelected = await waitFor(
      () => {
        const found = within(copyPane).getByRole("button", {
          name: /^Add 2 selected$/,
        }) as HTMLButtonElement;
        // The button is disabled while a write is in flight, so a click that lands
        // between the last DELETE and its reload would be swallowed.
        if (found.disabled) throw new Error("the book is still writing");
        return found;
      },
      { timeout: 20_000 },
    );
    await user.click(addSelected);
    await waitFor(
      () => {
        const batches = hits("POST", `/user-editions/${copyId}/issues/batch`);
        expect(batches.length).toBe(1);
        expect(batches[0]?.status).toBe(200);
        expect(JSON.parse(batches[0]?.body ?? "{}")).toEqual({
          canonical_issue_ids: chosen,
        });
      },
      { timeout: 25_000 },
    );
    await waitFor(
      () => {
        expect(copyPane.querySelectorAll("[data-contents-issue]").length).toBe(
          before2 + chosen.length,
        );
      },
      { timeout: 25_000 },
    );
    // Two issues, one request — the picker never posts one per tick. (The batch
    // route's path starts with the single-entry one, so this matches exactly.)
    expect(
      recorded.filter(
        (call) =>
          call.method === "POST" &&
          call.url.endsWith(`/user-editions/${copyId}/issues`),
      ),
    ).toHaveLength(0);

    process.stdout.write(`REQUESTS ${JSON.stringify(recorded)}\n`);
  }, 300_000);

  // D135: a contents row whose issue already sits in another book the owner owns says
  // so beside the read check, so the page never suggests buying something twice.
  it.skipIf(ownedElsewhere === "")(
    "D135: a contents row says Owned when another owned book has the issue",
    async () => {
      const user = userEvent.setup();
      const view = render(<LibraryPage data={await fetchLibrary()} />);
      const panel = await openEditions(user, view.container);

      await user.click(within(panel).getByRole("tab", { name: /Owned/ }));
      const masterRow = await waitFor(
        () => {
          const found = Array.from(
            panel.querySelectorAll<HTMLElement>('[data-component="MasterRow"]'),
          ).find((item) => item.textContent?.includes(editionName));
          if (!found) throw new Error(`no owned row for ${editionName}`);
          return found;
        },
        { timeout: 25_000 },
      );
      await user.click(masterRow);
      const pane = await waitFor(
        () => element(panel, `[data-edition-pane="edition:${editionId}"]`),
        { timeout: 25_000 },
      );
      await waitFor(
        () => {
          if (pane.querySelectorAll("[data-contents-issue]").length === 0) {
            throw new Error("the pane has no contents yet");
          }
        },
        { timeout: 25_000 },
      );

      const marks = Array.from(
        pane.querySelectorAll<HTMLElement>('[data-owned-elsewhere="true"]'),
      );
      expect(marks).toHaveLength(Number(ownedElsewhere));
      for (const mark of marks) {
        expect(mark.textContent?.trim()).toBe("Owned");
        // The mark belongs to a row, beside that row's read check.
        const row = mark.closest("[data-contents-issue]");
        expect(row).not.toBeNull();
        expect(row!.querySelector("[data-read-check]")).not.toBeNull();
        // D135: the row prints the approved State badge — an inline icon label
        // with no pill and no uppercase role.
        for (const token of [
          "inline-flex",
          "items-center",
          "gap-1.5",
          "text-[0.68rem]",
          "font-medium",
        ]) {
          expect(mark.classList.contains(token), `the badge is missing ${token}`).toBe(true);
        }
        expect(mark.className).not.toContain("uppercase");
      }
      // No other row claims it: a row is either marked or it is not.
      expect(
        pane.querySelectorAll(
          "[data-contents-issue]:not(:has([data-owned-elsewhere]))",
        ).length,
      ).toBe(pane.querySelectorAll("[data-contents-issue]").length - marks.length);

      process.stdout.write(`REQUESTS ${JSON.stringify(recorded)}\n`);
    },
    180_000,
  );

  it("D204: the row title navigates to ?ed= and opens the book's full pane; the Own toggle does not", async () => {
    const user = userEvent.setup();
    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);
    const panel = await openEditions(user, view.container);

    await user.click(within(panel).getByRole("tab", { name: /Browse/ }));
    const browse = await waitFor(() => element(panel, "[data-browse-editions]"), {
      timeout: 20_000,
    });
    await user.type(within(browse).getByLabelText("Search editions"), "52");
    const row = await waitFor(
      () => {
        const found = Array.from(
          panel.querySelectorAll<HTMLElement>("[data-edition-row]"),
        ).find((item) => Number(item.getAttribute("data-edition-row")) === editionId);
        if (!found) throw new Error("the omnibus row is missing");
        return found;
      },
      { timeout: 25_000 },
    );

    // No accordion anywhere: the row carries no expand state.
    expect(view.container.querySelector("[data-expanded]")).toBeNull();
    expect(row.querySelector("[data-browse-pane]")).toBeNull();

    // Clicking the TITLE (a button now) sets ed=<id> in the URL and opens
    // the book's full pane under the narrowed list — the same EditionPane a
    // shared ?ed= link or the Owned tab opens, writes included.
    const title = element(row, "[data-edition-title]");
    expect(title.tagName).toBe("BUTTON");
    await user.click(title);
    await waitFor(() => {
      // While a book is open, the URL is exactly the book — no tab, no query.
      expect(window.location.hash).toBe(`#/editions?ed=${editionId}`);
    });
    const pane = await waitFor(
      () => {
        const found = panel.querySelector<HTMLElement>(
          `[data-browse-pane="${editionId}"] [data-edition-pane="edition:${editionId}"]`,
        );
        if (!found) throw new Error("the book's pane did not open");
        const issues = found.querySelectorAll("[data-contents-issue]");
        if (issues.length !== editionIssues)
          throw new Error(`expected ${editionIssues} issues, got ${issues.length}`);
        return found;
      },
      { timeout: 25_000 },
    );
    // The list narrowed on selection, so re-query the row before reading it.
    expect(
      element(panel, `[data-edition-row="${editionId}"]`).getAttribute("aria-current"),
    ).toBe("true");
    // The full pane, not a read-only snippet: read checks and the Own toggle
    // are inside it.
    expect(pane.querySelector("[data-read-check]")).not.toBeNull();
    expect(pane.querySelector("[data-owned-toggle]")).not.toBeNull();

    // The close control drops ed and restores the full list.
    await user.click(element(panel, "[data-browse-pane-close]"));
    await waitFor(() => {
      expect(window.location.hash).not.toContain("ed=");
      if (panel.querySelector("[data-browse-pane]"))
        throw new Error("the pane did not close");
    });

    // The Own toggle writes but never navigates.
    const rowAgain = element(panel, `[data-edition-row="${editionId}"]`);
    await user.click(
      within(rowAgain).getByRole("button", { name: /^(Own|Owned)$/ }),
    );
    await waitFor(
      () => {
        const writes = hits("PUT", `/editions/${editionId}/owned`).concat(
          hits("DELETE", `/editions/${editionId}/owned`),
        );
        if (writes.length !== 1) throw new Error("the own write is missing");
        expect(writes[0]!.status).toBe(200);
      },
      { timeout: 25_000 },
    );
    expect(window.location.hash).not.toContain("ed=");
    expect(panel.querySelector("[data-browse-pane]")).toBeNull();
  }, 180_000);
});
