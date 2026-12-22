import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  addIssueToList,
  fetchList,
  fetchLists,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import { fetchLibrary } from "./api";
import { type RecordedCall as Recorded, at, recordFetch, recorded, requireEnv, stopRecording } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
//: Present when the module under test runs a gated server; these two do not.
const token = process.env.LONGBOX_TEST_TOKEN;
const listName = process.env.LONGBOX_TEST_LIST_NAME ?? "";
const issueA = Number(process.env.LONGBOX_TEST_ISSUE_A);
const issueB = Number(process.env.LONGBOX_TEST_ISSUE_B);

function row(container: HTMLElement, attribute: string, id: number): HTMLElement {
  const element = container.querySelector(`[${attribute}="${id}"]`);
  if (!(element instanceof HTMLElement)) {
    throw new Error(`${attribute}=${id} is missing`);
  }
  return element;
}

function calls(method: string, url: string): Recorded[] {
  return recorded.filter((call) => call.method === method && call.url === url);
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

// The recorder wraps the real fetch and passes the response straight through:
// nothing is stubbed, and the status code the assertion reads is the one the
// real API returned.
beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  // These two modules run against an ungated test server, so the token is
  // optional here; the gate itself is D3's own module and M27's.
  setSessionToken(token ?? "");
  at("#/library");
  recordFetch();
});

afterEach(() => {
  cleanup();
  setSessionToken("");
  stopRecording();
});

/** The Library with its Lists tab open. */
async function openLists(container: HTMLElement): Promise<HTMLElement> {
  const panel = await waitFor(
    () => {
      const found = container.querySelector<HTMLElement>(
        '[data-view-panel="library"]',
      );
      if (!found) throw new Error("the library did not render");
      return found;
    },
    { timeout: 15_000 },
  );
  const sections = panel.querySelector<HTMLElement>('nav[aria-label="Library sections"]');
  if (!sections) throw new Error("the library sections did not render");
  const listsLink = within(sections).getByRole("link", { name: /^Lists/ });
  await userEvent.setup().click(listsLink);
  return waitFor(
    () => {
      const found = panel.querySelector<HTMLElement>("[data-lists-tab]");
      if (!found) throw new Error("the lists tab did not open");
      return found;
    },
    { timeout: 15_000 },
  );
}

describe("reading lists against the real API", () => {
  it("creates a list, holds two issues, survives a reload and removes one", async () => {
    const user = userEvent.setup();
    const viewer = render(<LibraryPage data={await fetchLibrary()} />);

    // --- the Lists tab is where lists are made, from an inline input ------
    const lists = await openLists(viewer.container);
    await user.type(within(lists).getByLabelText("New list name"), listName);
    await user.click(within(lists).getByRole("button", { name: "New list" }));

    await waitFor(
      () => {
        const posts = calls("POST", `${apiBase}/lists`);
        expect(posts.length).toBe(1);
        expect(posts[0]?.status).toBe(201);
      },
      { timeout: 15_000 },
    );

    // The row comes from the POST response, so its presence proves the write
    // reached the API and came back rather than an optimistic guess.
    let createdRow: HTMLElement | undefined;
    await waitFor(
      () => {
        createdRow = Array.from(
          viewer.container.querySelectorAll<HTMLElement>("[data-list-row]"),
        ).find((element) => element.textContent?.includes(listName));
        expect(createdRow).toBeDefined();
      },
      { timeout: 15_000 },
    );
    if (!createdRow) throw new Error("the created list has no row");
    const listId = Number(createdRow.getAttribute("data-list-row"));
    expect((await fetchLists()).some((list) => list.id === listId)).toBe(true);

    // --- two issues, added the way the volume page will add them ----------
    // The Library's shelf rows are gone (D3), so the page has no per-issue add
    // control; the endpoint is what the row's pane then reads back.
    expect((await addIssueToList(listId, issueA)).position).toBe(1);
    expect((await addIssueToList(listId, issueB)).position).toBe(2);
    expect((await fetchList(listId)).issues.map((issue) => issue.canonical_issue_id)).toEqual(
      [issueA, issueB],
    );

    // --- the list, opened: its runs, each with a way out ------------------
    viewer.unmount();
    const reloaded = render(<LibraryPage data={await fetchLibrary()} />);
    const listsAgain = await openLists(reloaded.container);
    const listRow = await waitFor(
      () => row(listsAgain, "data-list-row", listId),
      { timeout: 15_000 },
    );
    // The master row's mono line is the read count over the held count (D150).
    expect(listRow.textContent).toContain("/ 2 read");

    // D150: opening a list is choosing a row, not opening a dialog. The detail is the
    // pane beside the lists, and the address names it so a reload lands here.
    await user.click(within(listRow).getByRole("button"));
    const pane = await waitFor(
      () => {
        const found = reloaded.container.querySelector<HTMLElement>(
          "[data-list-detail]",
        );
        if (!found) throw new Error("the list's pane did not open");
        return found;
      },
      { timeout: 15_000 },
    );
    expect(window.location.hash).toContain(`list=${listId}`);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    // The contents are runs — consecutive entries of one volume — so the pills are one
    // click down, and their order is the list's order.
    await expandRuns(pane);
    await waitFor(() =>
      expect(pane.querySelectorAll("[data-list-issue]").length).toBe(2),
    );
    expect(
      Array.from(pane.querySelectorAll<HTMLElement>("[data-list-issue]")).map(
        (element) => element.getAttribute("data-list-issue"),
      ),
    ).toEqual([String(issueA), String(issueB)]);

    // D139: the list opens on its contents. Adding is a button, and until it is
    // pressed there is no search anywhere — the one dialog the tab opens is that pane.
    expect(pane.querySelectorAll("[data-list-add]")).toHaveLength(0);
    const addToggle = pane.querySelector<HTMLElement>("[data-list-add-toggle]");
    if (!addToggle) throw new Error("the pane has no add control");
    await user.click(addToggle);
    const addDialog = await screen.findByRole("dialog");
    await waitFor(() => {
      expect(addDialog.querySelector("[data-list-add]")).not.toBeNull();
      // D151: the add flow searches volume names; the issue-level search is gone.
      expect(
        screen.getByRole("searchbox", { name: "Search volumes to add" }),
      ).toBeInTheDocument();
    });
    // Closing it leaves the contents where they were, still open.
    const closeAdd = addDialog.querySelector<HTMLElement>("[data-list-add-close]");
    if (!closeAdd) throw new Error("the add dialog has no close button");
    await user.click(closeAdd);
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(pane.querySelectorAll("[data-list-issue]").length).toBe(2);

    // D224: the X is an edit control, so the walk enters the one edit mode first.
    const editToggle = pane.querySelector<HTMLElement>("[data-list-reorder-toggle]");
    if (!editToggle) throw new Error("the pane has no edit control");
    await user.click(editToggle);
    const removeButton = row(pane, "data-remove-from-list", issueB);
    await user.click(removeButton);
    await waitFor(() => {
      const deletes = calls(
        "DELETE",
        `${apiBase}/lists/${listId}/issues/${issueB}`,
      );
      expect(deletes.length).toBe(1);
      expect(deletes[0]?.status).toBe(204);
    });
    // The entry is gone from the pane, and the server agrees: one left, no gap.
    await waitFor(() =>
      expect(pane.querySelector(`[data-remove-from-list="${issueB}"]`)).toBeNull(),
    );
    const afterRemoval = await fetchList(listId);
    expect(afterRemoval.issues.map((issue) => issue.canonical_issue_id)).toEqual([issueA]);

    // Back is the way out of the pane, and it takes the address with it.
    await user.click(screen.getByRole("link", { name: /Lists$/ }));
    await waitFor(() =>
      expect(reloaded.container.querySelector("[data-list-detail]")).toBeNull(),
    );
    expect(window.location.hash).not.toContain("list=");

    // --- deleting a list asks first, and Escape leaves it alone ----------
    await user.click(
      within(row(listsAgain, "data-list-row", listId)).getByRole("button"),
    );
    const reopened = await waitFor(
      () => {
        const found = reloaded.container.querySelector<HTMLElement>(
          "[data-list-detail]",
        );
        if (!found) throw new Error("the list's pane did not reopen");
        return found;
      },
      { timeout: 15_000 },
    );
    // D150: delete lives in the pane's overflow menu (pattern 9), not on the row.
    await user.click(
      within(reopened).getByRole("button", {
        name: `More actions for ${listName}`,
      }),
    );
    await user.click(
      await waitFor(() => screen.getByRole("menuitem", { name: "Delete list" })),
    );
    const confirm = await screen.findByRole("dialog");
    expect(within(confirm).getByText("Delete list")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(calls("DELETE", `${apiBase}/lists/${listId}`).length).toBe(0);
    expect((await fetchLists()).some((list) => list.id === listId)).toBe(true);

    console.log(`REQUESTS ${JSON.stringify(recorded)}`);
  }, 120_000);
});
