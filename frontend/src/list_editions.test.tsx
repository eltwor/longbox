/**
 * D168, on the page: a whole book added from step 1's Editions group, in one click.
 *
 * The owner's complaint is the shape of the story arc: "Superman: Up, Up and Away" runs
 * through Action Comics *and* Superman, so no volume row can be the answer and adding it
 * is one click per issue. D168 answers it with a third group in the add flow — the shelf's
 * books, with the volumes a book spans printed on its row — and one route that appends
 * every issue the book reprints.
 *
 * This walks it the way a reader does: open the list, open the flow, type the book's name,
 * press Add on the row, watch the notice count what landed, then press Add again and watch
 * it say nothing was new. The pane behind is D150's, so the book's volumes arrive as the
 * runs the row shape already draws.
 *
 * Nothing is stubbed: the real `LibraryPage`, the real uvicorn, M27's cookie. The counts
 * the notices quote are the server's; the Python half (`tests/test_list_editions_ui.py`)
 * pins the rows they produced.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, fetchList, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { at, requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const listId = Number(process.env.LONGBOX_TEST_LIST_ID ?? "0");
const listsExpected = Number(process.env.LONGBOX_TEST_LISTS ?? "0");
const editionId = Number(process.env.LONGBOX_TEST_EDITION ?? "0");
const editionName = process.env.LONGBOX_TEST_EDITION_NAME ?? "";
const editionIssues = Number(process.env.LONGBOX_TEST_EDITION_ISSUES ?? "0");
const editionVolumes = Number(process.env.LONGBOX_TEST_EDITION_VOLUMES ?? "0");
const editionSearch = process.env.LONGBOX_TEST_EDITION_SEARCH ?? "";

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("D168: a book that spans volumes, added in one click", () => {
  it("adds the whole book, then says it was already there", async () => {
    expect(listId).toBeGreaterThan(0);
    expect(editionId).toBeGreaterThan(0);
    expect(editionIssues).toBeGreaterThan(1);
    expect(editionVolumes).toBeGreaterThan(1);
    expect(editionSearch.length).toBeGreaterThan(0);

    const user = userEvent.setup();
    at("#/library?tab=lists");
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const listsLink = await wait(() => {
      const link = screen.getByRole("link", { name: /^Lists/ });
      if (link.textContent?.includes(String(listsExpected))) return link;
      throw new Error(`the Lists section counts ${link.textContent}, not ${listsExpected}`);
    });
    expect(listsLink.textContent).toContain(String(listsExpected));

    // D150: the list is a row in the master pane; its contents are the pane beside it.
    const masterRow = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        `[data-list-row="${listId}"]`,
      );
      if (!found) throw new Error(`no master row for list ${listId}`);
      return found;
    });
    await user.click(within(masterRow).getByRole("button"));
    const pane = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-list-detail]");
      if (!found) throw new Error("the list's pane did not open");
      return found;
    });
    // The list starts empty: no run for the book to be a second copy of.
    expect(pane.querySelectorAll("[data-list-run]")).toHaveLength(0);

    // --- D168 step 1: the book, found by name ---------------------------------
    await user.click(pane.querySelector<HTMLElement>("[data-list-add-toggle]")!);
    const dialog = await wait(() => screen.getByRole("dialog"));
    await user.type(
      await wait(() =>
        within(dialog).getByRole("searchbox", { name: "Search volumes to add" }),
      ),
      editionSearch,
    );

    const bookRow = await wait(() => {
      const found = dialog.querySelector<HTMLElement>(
        `[data-add-edition-row="${editionId}"]`,
      );
      if (!found) throw new Error(`the editions group has no row for ${editionId}`);
      return found;
    });
    const name = bookRow.querySelector("[data-add-edition-name]");
    expect(name?.textContent).toBe(editionName);
    // The row states the two facts no volume row can: how many volumes the book spans,
    // and how many issues it would append. Nothing of it is held yet — no badge.
    const label = bookRow.querySelector("[data-add-edition-label]")?.textContent ?? "";
    expect(label).toContain(`${editionVolumes} volumes`);
    expect(label).toContain(`${editionIssues} issues`);
    expect(bookRow.querySelector("[data-add-edition-badge]")).toBeNull();

    // --- one click: the whole book --------------------------------------------
    await user.click(
      bookRow.querySelector<HTMLButtonElement>(`[data-add-edition="${editionId}"]`)!,
    );
    await wait(() => screen.getByText(`added ${editionIssues}, skipped 0`));

    // The flow stays at step 1 — the reader may want a second book — and the row's badge
    // is now the server's count of what the list holds.
    const badge = await wait(() => {
      const found = dialog.querySelector<HTMLElement>(
        `[data-add-edition-row="${editionId}"] [data-add-edition-badge]`,
      );
      if (!found) throw new Error("the book's row carries no in-list badge");
      if (found.getAttribute("data-add-edition-badge") !== String(editionIssues)) {
        throw new Error(`the badge reads ${found.getAttribute("data-add-edition-badge")}`);
      }
      return found;
    });
    expect(badge.textContent).toContain(`${editionIssues} in list`);

    // --- the same button again: nothing new, and it says so -------------------
    const addAgain = await wait(() => {
      const found = dialog.querySelector<HTMLButtonElement>(
        `[data-add-edition="${editionId}"]`,
      );
      if (!found || found.disabled) throw new Error("the book's Add button is still busy");
      return found;
    });
    await user.click(addAgain);
    await wait(() => screen.getByText(`added 0, skipped ${editionIssues}`));

    // --- the pane behind: the book as one named group -------------------------
    //
    // D210 changed what "added" draws. Before it the book's issues were five flat
    // entries and the pane grouped them by volume; now the book is a group named after
    // itself, so the whole block is *one* row whatever volumes it spans — which is the
    // owner's complaint answered: a compendium must not arrive as five titles.
    await user.click(dialog.querySelector<HTMLElement>("[data-list-add-close]")!);
    await wait(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await wait(() => {
      const runs = pane.querySelectorAll<HTMLElement>("[data-list-run]");
      if (runs.length !== 1) {
        throw new Error(`the pane draws ${runs.length} runs, not the one book`);
      }
      const title = runs[0]!.querySelector("[data-list-run-title]")?.textContent ?? "";
      if (!title.includes(editionName)) {
        throw new Error(`the group row reads ${title}, not ${editionName}`);
      }
      return Array.from(runs);
    });
    // The row says it spans the volumes, and its count is the book's issues.
    const groupRow = pane.querySelector<HTMLElement>("[data-list-run]")!;
    if (editionVolumes > 1) {
      expect(groupRow.querySelector("[data-list-run-spans]")?.textContent).toBe(
        `${editionVolumes} volumes`,
      );
    }
    expect(groupRow.querySelector("[data-list-run-label]")?.textContent).toBe(
      `${editionIssues} issues`,
    );

    // The server holds the book once: no duplicate rows, positions 1..N.
    const detail = await fetchList(listId);
    expect(detail.issues).toHaveLength(editionIssues);
    expect(new Set(detail.issues.map((issue) => issue.canonical_issue_id)).size).toBe(
      editionIssues,
    );
    expect(detail.issues.map((issue) => issue.position)).toEqual(
      Array.from({ length: editionIssues }, (_, index) => index + 1),
    );
    expect(new Set(detail.issues.map((issue) => issue.series_id)).size).toBe(
      editionVolumes,
    );
  }, 180_000);
});
