/**
 * D16, on the pages: an issue is appended to a reading list from the UI.
 *
 * Two surfaces, one sequence. First the issue page's `⋯` menu: "Add to list…"
 * reveals the owner's lists, a choice appends the open issue at the next
 * position, and choosing the same list twice says where the issue already sits
 * instead of adding a second row. Then the picking of a second issue from the
 * Lists tab's pane (D150: master–detail, its runs opened to the pills), which is how
 * a cross-volume order gets built — one issue at a time, in the order the reader
 * wants to read them.
 *
 * Nothing is stubbed: the real `LibraryPage`, the real uvicorn, M27's cookie. The
 * positions are read back from the server, not counted here, and the Python half
 * (`tests/test_list_append_ui.py`) pins that the rows end in the order this file
 * asked for.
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
const listName = process.env.LONGBOX_TEST_LIST_NAME ?? "";
const newListName = process.env.LONGBOX_TEST_NEW_LIST ?? "";
const issueA = Number(process.env.LONGBOX_TEST_ISSUE_A ?? "0");
const searchTerm = process.env.LONGBOX_TEST_SEARCH_TERM ?? "";
const choiceId = Number(process.env.LONGBOX_TEST_CHOICE ?? "0");
const choiceNumber = process.env.LONGBOX_TEST_CHOICE_NUMBER ?? "";
//: D151: the volume the chosen issue belongs to, which is what step 1 searches.
const volumeId = Number(process.env.LONGBOX_TEST_VOLUME ?? "0");
const volumeName = process.env.LONGBOX_TEST_VOLUME_NAME ?? "";
const listsExpected = Number(process.env.LONGBOX_TEST_LISTS ?? "0");

function row(container: HTMLElement, attribute: string, id: number): HTMLElement {
  const element = container.querySelector(`[${attribute}="${id}"]`);
  if (!(element instanceof HTMLElement)) {
    throw new Error(`${attribute}=${id} is missing`);
  }
  return element;
}

/** Open the pane's runs: a list's contents are run rows, closed until asked (D150). */
async function expandRuns(pane: HTMLElement): Promise<void> {
  const user = userEvent.setup();
  const toggles = Array.from(
    pane.querySelectorAll<HTMLElement>("[data-list-run-expand]"),
  );
  for (const toggle of toggles) {
    if (toggle.getAttribute("aria-expanded") !== "true") await user.click(toggle);
  }
}

async function issuePanel(root: HTMLElement, id: number): Promise<HTMLElement> {
  return wait(() => {
    const panel = root.querySelector<HTMLElement>(`[data-issue-panel="${id}"]`);
    if (!panel) throw new Error(`issue ${id} is still loading`);
    return panel;
  });
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("adding an issue to a reading list", () => {
  it("appends from the issue page's menu, refuses to duplicate, and creates a list", async () => {
    const user = userEvent.setup();
    at(`#/issues/${issueA}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await issuePanel(view.container, issueA);

    // --- the picker: "Add to list…" reveals the owner's lists ---------------
    await user.click(screen.getByRole("button", { name: "Issue actions" }));
    const picker = await wait(() =>
      screen.getByRole("menuitem", { name: "Add to list…" }),
    );
    await user.click(picker);
    const choice = await wait(() =>
      screen.getByRole("menuitem", { name: `Add to ${listName}` }),
    );
    await user.click(choice);

    // The toast quotes the position the server answered with: the first entry.
    await wait(() => screen.getByText(`Added to ${listName} at 1`));
    const detail = await fetchList(listId);
    expect(detail.issues.map((issue) => issue.canonical_issue_id)).toEqual([issueA]);
    expect(detail.issues[0]?.position).toBe(1);

    // --- the same issue again: a sentence, not a second row ------------------
    await user.click(screen.getByRole("button", { name: "Issue actions" }));
    await user.click(
      await wait(() => screen.getByRole("menuitem", { name: "Add to list…" })),
    );
    await user.click(
      await wait(() => screen.getByRole("menuitem", { name: `Add to ${listName}` })),
    );
    await wait(() =>
      screen.getByText(`Already in ${listName} at position 1`),
    );
    expect((await fetchList(listId)).issues).toHaveLength(1);

    // --- a new list, created and filled in one go ---------------------------
    await user.click(screen.getByRole("button", { name: "Issue actions" }));
    await user.click(
      await wait(() => screen.getByRole("menuitem", { name: "Add to list…" })),
    );
    const nameField = await wait(() =>
      screen.getByRole("textbox", { name: "New list name" }),
    );
    await user.type(nameField, newListName);
    await user.click(screen.getByRole("button", { name: "Create and add" }));
    await wait(() => screen.getByText(`Added to ${newListName} at 1`));
  }, 120_000);

  it("picks a second issue from the Lists tab's two-step add", async () => {
    const user = userEvent.setup();
    at("#/library?tab=lists");
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    // The tab counts the lists: the one this file was given, plus the one the
    // menu created in the previous test. It fills in when the gallery answers.
    const listsLink = await wait(() => {
      const link = screen.getByRole("link", { name: /^Lists/ });
      if (!link.textContent?.includes(String(listsExpected))) {
        throw new Error(`the Lists section counts ${link.textContent}, not ${listsExpected}`);
      }
      return link;
    });
    expect(listsLink.textContent).toContain(String(listsExpected));

    // D150: the list is a row in the master pane, and opening it is choosing that row.
    const masterRow = await wait(() => row(view.container, "data-list-row", listId));
    await user.click(within(masterRow).getByRole("button"));
    const pane = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-list-detail]");
      if (!found) throw new Error("the list's pane did not open");
      return found;
    });

    // The list starts with the issue the menu appended: one run, one entry.
    await expandRuns(pane);
    await wait(() => {
      const found = pane.querySelectorAll("[data-list-issue]");
      if (found.length !== 1) throw new Error(`the pane holds ${found.length} entries`);
      return found;
    });
    // D139: the pane opened on the contents, so the add flow is one click away.
    expect(pane.querySelectorAll("[data-list-add]")).toHaveLength(0);
    const addToggle = pane.querySelector<HTMLElement>("[data-list-add-toggle]");
    if (!addToggle) throw new Error("the pane has no add control");
    await user.click(addToggle);
    const dialog = await wait(() => screen.getByRole("dialog"));

    // --- D151 step 1: volume names only, never issues -----------------------
    const search = await wait(() =>
      within(dialog).getByRole("searchbox", { name: "Search volumes to add" }),
    );
    await user.type(search, volumeName);
    const volumeRow = await wait(() => {
      const found = dialog.querySelector<HTMLElement>(
        `[data-add-candidate="${volumeId}"]`,
      );
      if (!found) throw new Error(`volume ${volumeId} is not in the results`);
      return found;
    });
    // The fixture volume is the one the menu's issue belongs to.
    expect(volumeRow.textContent).toContain(volumeName);

    // --- D151 step 2: pick one issue and add it -----------------------------
    await user.click(
      volumeRow.querySelector<HTMLElement>(`[data-add-choose="${volumeId}"]`)!,
    );
    await wait(() => within(dialog).getByText(new RegExp(`in ${listName}`)));
    await user.click(
      await wait(() => dialog.querySelector<HTMLElement>('[data-add-mode="pick"]')!),
    );
    // Unread-only is the default; the chosen issue may well be read, and a read issue is
    // selectable — that is what the toggle is for.
    const unreadOnly = await wait(
      () => dialog.querySelector<HTMLInputElement>("[data-add-unread-only]")!,
    );
    if (unreadOnly.checked) await user.click(unreadOnly);
    const pill = await wait(() => {
      const found = dialog.querySelector<HTMLElement>(`[data-add-pill="${choiceId}"]`);
      if (!found) throw new Error(`issue ${choiceId} is not among the pills`);
      return found;
    });
    await user.click(pill);
    expect(pill.getAttribute("aria-pressed")).toBe("true");
    const submit = dialog.querySelector<HTMLButtonElement>("[data-add-submit]")!;
    await wait(() => expect(submit.textContent).toContain("Add 1 issue"));
    await user.click(submit);

    // The counts are the server's: one new entry, nothing skipped.
    await wait(() => screen.getByText("added 1, skipped 0"));
    const detail = await fetchList(listId);
    expect(detail.issues.map((issue) => issue.canonical_issue_id)).toEqual([
      issueA,
      choiceId,
    ]);
    expect(detail.issues.map((issue) => issue.position)).toEqual([1, 2]);

    // The flow went back to step 1, and the row's badge now counts what it added.
    await wait(() => {
      const badge = dialog.querySelector<HTMLElement>("[data-add-badge]");
      if (!badge) throw new Error("the row carries no in-list badge");
      return badge;
    });
    expect(dialog.querySelector('[data-list-add-step="volumes"]')).not.toBeNull();

    // Read back in order, both entries and their numbers, not re-sorted. The pane
    // refetched, so its runs are opened again before they can be counted.
    await expandRuns(pane);
    const rows = await wait(() => {
      const found = pane.querySelectorAll<HTMLElement>("[data-list-issue]");
      if (found.length !== 2) throw new Error("the pane has not re-rendered");
      return Array.from(found);
    });
    expect(rows[1]?.textContent).toContain(choiceNumber);
  }, 120_000);
});
