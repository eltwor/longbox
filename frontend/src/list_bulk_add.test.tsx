/**
 * D128 + D151, on the page: "add all" of a volume and a numbered range, from the list's
 * two-step add flow.
 *
 * The defect D128 pinned is the owner's: a reading list could only be filled one issue at
 * a time, so building an order out of a twelve-issue volume was twelve clicks and a
 * search. D151 answered the other half — "typed Batman, got 52 and Absolute Batman" — by
 * making step 1 a search over **volume names**, with the row saying how much of that
 * volume the list already holds, and step 2 the three ways to take part of one.
 *
 * So this walks the flow the way a reader does: find the volume, take a range of three,
 * watch the step-1 badge become 3, then take the whole volume and watch the notice count
 * the nine new against the three it already had. The pane behind is D150's: one run row
 * per volume, opened to its pills.
 *
 * Nothing is stubbed: the real `LibraryPage`, the real uvicorn, M27's cookie. The two
 * counts the notice quotes are the server's; the Python half
 * (`tests/test_list_append_ui.py`) pins the rows they produced.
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
const searchTerm = process.env.LONGBOX_TEST_SEARCH_TERM ?? "";
const seriesId = Number(process.env.LONGBOX_TEST_SERIES ?? "0");
const numbers = Number(process.env.LONGBOX_TEST_NUMBERS ?? "0");
const rangeFrom = process.env.LONGBOX_TEST_RANGE_FROM ?? "";
const rangeTo = process.env.LONGBOX_TEST_RANGE_TO ?? "";
const listsExpected = Number(process.env.LONGBOX_TEST_LISTS ?? "0");

function row(container: HTMLElement, attribute: string, id: number): HTMLElement {
  const element = container.querySelector(`[${attribute}="${id}"]`);
  if (!(element instanceof HTMLElement)) {
    throw new Error(`${attribute}=${id} is missing`);
  }
  return element;
}

/**
 * Wait for the pane to hold `count` runs, then open every one of them.
 *
 * A run row is closed until asked, so the pills inside it are one click down; the click
 * also has to wait for the refetch that follows a write, because a run that has not
 * arrived yet has nothing to open.
 */
async function openRuns(pane: HTMLElement, count: number): Promise<void> {
  const user = userEvent.setup();
  const toggles = await wait(() => {
    const found = pane.querySelectorAll<HTMLElement>("[data-list-run-expand]");
    if (found.length !== count) throw new Error(`${found.length} runs, not ${count}`);
    return Array.from(found);
  });
  for (const toggle of toggles) {
    if (toggle.getAttribute("aria-expanded") !== "true") await user.click(toggle);
  }
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("D128: bulk add from the list's two-step flow", () => {
  it("finds the volume, adds a range, then the whole volume", async () => {
    expect(listId).toBeGreaterThan(0);
    expect(seriesId).toBeGreaterThan(0);
    expect(numbers).toBeGreaterThan(1);

    const user = userEvent.setup();
    at("#/library?tab=lists");
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const listsLink = await wait(() => {
      const link = screen.getByRole("link", { name: /^Lists/ });
      if (!link.textContent?.includes(String(listsExpected))) {
        throw new Error(`the Lists section counts ${link.textContent}, not ${listsExpected}`);
      }
      return link;
    });
    expect(listsLink.textContent).toContain(String(listsExpected));

    // D150: the list is a row in the master pane; its contents are the pane beside it.
    await user.click(
      within(await wait(() => row(view.container, "data-list-row", listId))).getByRole(
        "button",
      ),
    );
    const pane = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-list-detail]");
      if (!found) throw new Error("the list's pane did not open");
      return found;
    });
    expect(pane.querySelectorAll("[data-list-run]")).toHaveLength(0);

    // --- D151 step 1: the volume, found by name -----------------------------
    expect(pane.querySelectorAll("[data-list-add]")).toHaveLength(0);
    await user.click(
      pane.querySelector<HTMLElement>("[data-list-add-toggle]")!,
    );
    const dialog = await wait(() => screen.getByRole("dialog"));
    await user.type(
      await wait(() =>
        within(dialog).getByRole("searchbox", { name: "Search volumes to add" }),
      ),
      searchTerm,
    );
    const candidate = await wait(() => {
      const found = dialog.querySelector<HTMLElement>(
        `[data-add-candidate="${seriesId}"]`,
      );
      if (!found) throw new Error(`the results have no row for ${seriesId}`);
      return found;
    });
    // The row states the volume once, and it holds nothing yet — no badge.
    expect(candidate.textContent).toContain(searchTerm);
    expect(candidate.querySelector("[data-add-badge]")).toBeNull();

    // --- D151 step 2: a range, "#3 to #5" -----------------------------------
    await user.click(candidate.querySelector<HTMLElement>(`[data-add-choose="${seriesId}"]`)!);
    await wait(() => within(dialog).getByText(new RegExp(`0 in ${listName}`)));
    await user.click(await wait(() => dialog.querySelector<HTMLElement>('[data-add-mode="range"]')!));
    await user.type(
      await wait(() => dialog.querySelector<HTMLInputElement>("[data-add-range-from]")!),
      rangeFrom,
    );
    await user.type(
      dialog.querySelector<HTMLInputElement>("[data-add-range-to]")!,
      rangeTo,
    );
    await user.click(dialog.querySelector<HTMLButtonElement>("[data-add-submit]")!);

    await wait(() => screen.getByText("added 3, skipped 0"));
    // The flow is back at step 1, and the volume's badge now counts what it added.
    const badge = await wait(() => {
      const found = dialog.querySelector<HTMLElement>("[data-add-badge]");
      if (!found) throw new Error("the row carries no in-list badge");
      if (found.getAttribute("data-add-badge") !== "3") {
        throw new Error(`the badge reads ${found.getAttribute("data-add-badge")}`);
      }
      return found;
    });
    expect(badge.textContent).toContain("3 in list");

    // --- "Add all": the rest of the volume, and the skip count --------------
    await user.click(
      dialog.querySelector<HTMLElement>(`[data-add-choose="${seriesId}"]`)!,
    );
    await user.click(await wait(() => dialog.querySelector<HTMLElement>('[data-add-mode="whole"]')!));
    const submit = await wait(
      () => dialog.querySelector<HTMLButtonElement>("[data-add-submit]")!,
    );
    await wait(() => {
      expect(submit.textContent).toContain(`Add all ${numbers}`);
      if (submit.disabled) throw new Error("the list is still reloading");
    });
    await user.click(submit);
    await wait(() => screen.getByText(`added ${numbers - 3}, skipped 3`));

    // The one dialog the Lists tab opens closes on its footer button, and the pane has
    // both counts: one run of the whole volume.
    await user.click(dialog.querySelector<HTMLElement>("[data-list-add-close]")!);
    await wait(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await openRuns(pane, 1);
    const afterAll = await wait(() => {
      const drawn = pane.querySelectorAll<HTMLElement>("[data-list-issue]");
      if (drawn.length !== numbers) throw new Error(`the run holds ${drawn.length} rows`);
      return Array.from(drawn);
    });
    expect(afterAll).toHaveLength(numbers);

    // The server holds the same twelve, contiguous from 1.
    const detail = await fetchList(listId);
    expect(detail.issues.map((issue) => issue.position)).toEqual(
      Array.from({ length: numbers }, (_, index) => index + 1),
    );
    expect(detail.issues.map((issue) => issue.issue_number).slice(0, 3)).toEqual([
      rangeFrom,
      String(Number(rangeFrom) + 1),
      rangeTo,
    ]);

    // --- D224: the read circle, on the real route ----------------------------
    // The owner's adjustment to the redesign: an entry is never stepped by hand, so the
    // per-issue arrows are gone and this walk asserts their absence. What a list's detail
    // does own is the read circle — a press on it is one real `PUT /issues/{id}/read`, and
    // a second press is the real `DELETE`, so both directions the pane draws are judged by
    // the mark the server then holds.
    const editToggle = pane.querySelector<HTMLElement>("[data-list-reorder-toggle]");
    if (!editToggle) throw new Error("the pane has no edit control");
    await user.click(editToggle);
    expect(editToggle.getAttribute("aria-label")).toBe("Done");
    const editRows = await wait(() => {
      const found = pane.querySelectorAll<HTMLElement>("[data-list-issue]");
      if (found.length !== numbers) throw new Error(`the list holds ${found.length}`);
      return Array.from(found);
    });
    expect(editRows).toHaveLength(numbers);
    // Tick, pill and remove: nothing steps one issue, and the run still moves as a block.
    expect(pane.querySelector("[data-list-issue-up]")).toBeNull();
    expect(pane.querySelector("[data-list-issue-down]")).toBeNull();
    expect(pane.querySelector("[data-list-run-grip]")).not.toBeNull();
    const firstRowId = Number(editRows[0]!.getAttribute("data-list-issue"));
    expect(
      editRows[0]!.querySelector(`[data-list-issue-select="${firstRowId}"]`),
    ).not.toBeNull();
    expect(
      editRows[0]!.querySelector(`[data-remove-from-list="${firstRowId}"]`),
    ).not.toBeNull();

    // Leave the edit surface: at rest the run is a flow of pills, one circle each.
    await user.click(editToggle);
    expect(editToggle.getAttribute("aria-label")).toBe("Edit");
    const unread = detail.issues.find((issue) => !issue.read);
    if (!unread) throw new Error("the seeded list has no unread entry to mark");
    const markId = unread.canonical_issue_id;
    const circle = () =>
      pane.querySelector<HTMLButtonElement>(
        `[data-list-issue="${markId}"] [data-read-toggle]`,
      )!;
    const pressed = () => circle().getAttribute("aria-pressed");
    expect(circle().closest("a")).toBeNull();
    expect(pressed()).toBe("false");

    // One press: the circle says read, and so does the server.
    await user.click(circle());
    await waitFor(() => expect(pressed()).toBe("true"));
    await waitFor(async () => {
      const marked = await fetchList(listId);
      expect(marked.issues.find((issue) => issue.canonical_issue_id === markId)?.read).toBe(
        true,
      );
    });

    // The control is one write at a time (DESIGN.md's busy rule: aria-busy, never
    // disabled), so the walk waits for the first press to settle before the second.
    await wait(() => expect(circle().getAttribute("aria-busy")).toBeNull());

    // The other press is the undo, and it restores the seed the Python half snapshots.
    await user.click(circle());
    await waitFor(() => expect(pressed()).toBe("false"));
    await waitFor(async () => {
      const undone = await fetchList(listId);
      expect(undone.issues.find((issue) => issue.canonical_issue_id === markId)?.read).toBe(
        false,
      );
      // No reorder was written by any of this: the ranks are still 1..n.
      expect(undone.issues.map((issue) => issue.position)).toEqual(
        Array.from({ length: numbers }, (_, index) => index + 1),
      );
    });
  }, 180_000);
});
