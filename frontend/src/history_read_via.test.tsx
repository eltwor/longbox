import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { monthTitle } from "./lib/history";
import { requireEnv } from "./testUtils";

/**
 * D23, the page half: a History group can be credited to a book — and told so.
 *
 * The driver finds a month whose reads one unowned book holds completely (the
 * owner's own case: Green Lantern read in an omnibus that is not marked owned, so
 * the reads sit under the volume). It then hands this file the ids it found; the
 * test drives the row's own menu against the real server and checks what the page
 * says afterwards. Nothing here is stubbed: the grouping, the label and the
 * refetch all come from the API the reader uses.
 *
 * The two things that would fail if the page got it wrong: a group credited to an
 * unowned book must label itself `Read via` (not `Owned`), and clearing must hand
 * the reads back to the volume — the same rule `v_read_group` applies.
 */

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const month = process.env.LONGBOX_TEST_MONTH ?? "";
const group = process.env.LONGBOX_TEST_GROUP ?? "";
const groupReads = Number(process.env.LONGBOX_TEST_GROUP_READS ?? "0");
const bookKey = process.env.LONGBOX_TEST_BOOK ?? "";
const bookRef = process.env.LONGBOX_TEST_BOOK_REF ?? "";
const bookTitle = process.env.LONGBOX_TEST_BOOK_TITLE ?? "";

function wait<T>(callback: () => T) {
  return waitFor(callback, { timeout: 15_000 });
}

function element(root: ParentNode, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`no element for ${selector}`);
  return found;
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  // M27's gate is live: jsdom has no cookie jar, so the token travels the way a
  // browser's cookie would.
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("crediting a History group to a book (D23)", () => {
  it("moves the reads under the book, says Read via, and hands them back", async () => {
    const user = userEvent.setup();
    requireEnv(bookRef, "LONGBOX_TEST_BOOK_REF");

    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await user.click(screen.getByRole("link", { name: "History" }));
    const panel = await wait(() =>
      element(view.container, '[data-view-panel="history"]'),
    );

    // --- the month the driver named, opened -------------------------------
    const title = monthTitle(month);
    const accordion = await wait(() => {
      const found = Array.from(
        panel.querySelectorAll<HTMLElement>('[data-component="MonthAccordion"]'),
      ).find((section) => section.querySelector("h2")?.textContent === title);
      if (!found) throw new Error(`no ${title} accordion`);
      return found;
    });
    // November is the newest month, so it opens by itself (D22). Waiting for that
    // beats clicking the header: the click writes the URL and the router's
    // re-render can land after it and fold the month again.
    await wait(() => {
      const button = element(accordion, "button[aria-expanded]");
      if (button.getAttribute("aria-expanded") !== "true") {
        throw new Error("the month is still closed");
      }
      return button;
    });

    // --- the volume row: a series group, so it says Volume ----------------
    const row = await wait(() => {
      const found = accordion.querySelector<HTMLElement>(
        `[data-history-group="${group}"]`,
      );
      if (!found) throw new Error(`no ${group} row`);
      return found;
    });
    expect(row.textContent).toContain("Volume");
    expect(row.textContent).toContain(`${groupReads} issues`);

    // --- credit it to the book: the row's own menu, then Set --------------
    await user.click(element(row, 'button[aria-label="Read via"]'));
    // D212d: the panel is a body portal, because the row lives inside a month's
    // `overflow-hidden` Collapse body and an in-place panel was cut off at the month's
    // box — the owner could not click Set on the last group of a month. So the picker is
    // found from the document, not from the row, and the panel says it is portalled.
    const menuPanel = await wait(() => {
      const found = document.querySelector<HTMLElement>("[data-panel-portal]");
      if (!found) throw new Error("the read-via panel is not portalled");
      return found;
    });
    await user.click(
      await wait(() => screen.getByRole("menuitem", { name: "Read via…" })),
    );
    const picker = await wait(() => element(menuPanel, `[data-read-via-picker="${group}"]`));
    // The candidates are the books that hold these reads; the driver picked the one
    // holding all of them, which is not owned.
    const select = await wait(() => element(picker, "select"));
    const options = Array.from(select.querySelectorAll("option")).map((option) =>
      option.getAttribute("value"),
    );
    expect(options).toContain(bookRef);
    await user.selectOptions(select, bookRef);
    await user.click(element(picker, "[data-read-via-set]"));
    // The toast says what happened in words, and it replaces the previous one, so
    // the wait is for the sentence, not for any toast at all.
    await wait(() =>
      expect(screen.getByRole("status").textContent).toContain("now under"),
    );

    // --- the reads are now under the book, and the row says why ----------
    const bookRow = await wait(() => {
      const found = accordion.querySelector<HTMLElement>(
        `[data-history-group="${bookKey}"]`,
      );
      if (!found) throw new Error(`no ${bookKey} row`);
      return found;
    });
    expect(bookRow.textContent).toContain(bookTitle);
    // The owner's distinction, on screen: the book is not owned, it is how the
    // reads were read.
    expect(bookRow.textContent).toContain("Read via");
    expect(bookRow.textContent).not.toContain("Owned");
    expect(bookRow.textContent).toContain(`${groupReads} issues`);
    // The volume row is gone: every read moved, so the fallback has nothing left.
    expect(accordion.querySelector(`[data-history-group="${group}"]`)).toBeNull();

    // --- and back: Clear returns them to the volume ----------------------
    await user.click(element(bookRow, 'button[aria-label="Read via"]'));
    await user.click(
      await wait(() => screen.getByRole("menuitem", { name: "Read via…" })),
    );
    // Portalled again, so the picker is found from the document (D212d above).
    const back = await wait(() => {
      const found = document.querySelector<HTMLElement>(
        `[data-read-via-picker="${bookKey}"]`,
      );
      if (!found) throw new Error("the second menu's picker is not portalled");
      return found;
    });
    // The picker opens while its candidates load, so Clear appears a moment later.
    await user.click(await wait(() => element(back, "[data-read-via-clear]")));
    await wait(() =>
      expect(screen.getByRole("status").textContent).toContain(
        "back in their usual place",
      ),
    );

    const restored = await wait(() => {
      const found = accordion.querySelector<HTMLElement>(
        `[data-history-group="${group}"]`,
      );
      if (!found) throw new Error(`no ${group} row again`);
      return found;
    });
    expect(restored.textContent).toContain(`${groupReads} issues`);
    expect(accordion.querySelector(`[data-history-group="${bookKey}"]`)).toBeNull();
  }, 240_000);
});
