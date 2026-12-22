/**
 * P6, on the page: one mutation request per reading-list selection.
 *
 * The defect P6 pins is the owner's: hand-picking ten issues sent ten appends,
 * and removing a run sent one delete per entry. This walks the real Lists tab
 * against a real uvicorn and counts what the page sends:
 *
 * - the add flow's Pick submit sends exactly ONE `POST /lists/{id}/issues/batch`
 *   for the whole selection, and the notice quotes the server's added/skipped;
 * - a run's remove button sends exactly ONE `DELETE /lists/{id}/issues/batch`;
 * - a single entry's remove still uses the existing single route;
 * - the list detail read after each write is fresh (the P5 per-key invalidation
 *   covers the new paths), proven by warming the detail cache before the write.
 *
 * Nothing is stubbed: the real `LibraryPage`, the real server, M27's token. The
 * Python half (`tests/test_list_batch_ui.py`) seeds the list, names every row
 * for the restore, and gate-checks the P6-MEASURE numbers this spec prints.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

// The walk drives a real server through a whole add and two removals.
vi.setConfig({ testTimeout: 60_000 });

import { fetchLibrary, fetchList, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { at, recorded, recordFetch, requireEnv, stopRecording, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const listId = Number(process.env.LONGBOX_TEST_LIST_ID ?? "0");
const listName = process.env.LONGBOX_TEST_LIST_NAME ?? "";
const seriesId = Number(process.env.LONGBOX_TEST_SERIES ?? "0");
const seriesName = process.env.LONGBOX_TEST_SERIES_NAME ?? "";
const pickCount = Number(process.env.LONGBOX_TEST_PICK_COUNT ?? "0");
const batmanIds = (process.env.LONGBOX_TEST_BATMAN_IDS ?? "")
  .split(",")
  .filter(Boolean)
  .map(Number);
const singleId = Number(process.env.LONGBOX_TEST_SINGLE_ID ?? "0");
const seededAction = (process.env.LONGBOX_TEST_SEEDED_ACTION ?? "")
  .split(",")
  .filter(Boolean)
  .map(Number);

/** Writes the page sent since `mark`, as {method, url} pairs. */
function writesSince(mark: number): { method: string; url: string; body: string }[] {
  return recorded
    .slice(mark)
    .filter((call) => call.method !== "GET")
    .map((call) => ({ method: call.method, url: call.url, body: call.body ?? "" }));
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  recordFetch();
});

afterEach(() => {
  cleanup();
  stopRecording();
  setSessionToken("");
});

describe("P6: one mutation request per selection", () => {
  it("batches the pick submit and the run removal, and keeps the single routes", async () => {
    expect(listId).toBeGreaterThan(0);
    expect(seriesId).toBeGreaterThan(0);
    expect(pickCount).toBe(10);
    expect(batmanIds).toHaveLength(4);
    expect(seededAction).toHaveLength(6);

    const user = userEvent.setup();
    at("#/library?tab=lists");
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    // Open the seeded list's pane.
    const rowEl = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        `[data-list-row="${listId}"]`,
      );
      if (!found) throw new Error("the list row did not render");
      return found;
    });
    await user.click(within(rowEl).getByRole("button"));
    const pane = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-list-detail]");
      if (!found) throw new Error("the list's pane did not open");
      return found;
    });

    // Warm the detail cache: the read after the write must not serve this body.
    const warmed = await fetchList(listId);
    expect(warmed.issues).toHaveLength(seededAction.length + batmanIds.length);

    // --- the add flow: pick ten pills, submit once --------------------------
    const addToggle = await wait(() => {
      const button = pane.querySelector<HTMLButtonElement>("[data-list-add-toggle]");
      if (!button) throw new Error("the pane has no add control");
      if (button.disabled) throw new Error("the add control is still busy");
      return button;
    });
    await user.click(addToggle);
    const dialog = await wait(() => screen.getByRole("dialog"));
    await user.type(
      await wait(() =>
        within(dialog).getByRole("searchbox", { name: "Search volumes to add" }),
      ),
      seriesName,
    );
    const candidate = await wait(() => {
      const found = dialog.querySelector<HTMLElement>(
        `[data-add-candidate="${seriesId}"]`,
      );
      if (!found) throw new Error(`the results have no row for ${seriesId}`);
      return found;
    });
    await user.click(
      candidate.querySelector<HTMLElement>(`[data-add-choose="${seriesId}"]`)!,
    );
    await user.click(
      await wait(() => dialog.querySelector<HTMLElement>('[data-add-mode="pick"]')!),
    );
    // All pills, not only unread: the seeded six are in-list and disabled, and
    // the ten picks must come from the enabled rest.
    const unreadOnly = await wait(() =>
      dialog.querySelector<HTMLInputElement>("[data-add-unread-only]"),
    );
    if (unreadOnly!.checked) await user.click(unreadOnly!);
    const pills = await wait(() => {
      const found = Array.from(
        dialog.querySelectorAll<HTMLButtonElement>("[data-add-pill]"),
      ).filter((pill) => !pill.disabled);
      if (found.length < pickCount) {
        throw new Error(`only ${found.length} pickable pills`);
      }
      return found.slice(0, pickCount);
    });
    for (const pill of pills) await user.click(pill);

    const addMark = recorded.length;
    await user.click(dialog.querySelector<HTMLButtonElement>("[data-add-submit]")!);
    await wait(() => screen.getByText(`added ${pickCount}, skipped 0`));

    const addWrites = writesSince(addMark);
    const batchAdds = addWrites.filter(
      (call) =>
        call.method === "POST" &&
        call.url.endsWith(`/lists/${listId}/issues/batch`),
    );
    expect(batchAdds).toHaveLength(1);
    const sentIds = JSON.parse(batchAdds[0]!.body).canonical_issue_ids as number[];
    expect(sentIds).toHaveLength(pickCount);
    // No per-issue appends: the old loop's route was never touched.
    expect(
      addWrites.filter(
        (call) =>
          call.method === "POST" &&
          call.url.endsWith(`/lists/${listId}/issues`),
      ),
    ).toHaveLength(0);

    // The detail read after the write is fresh, not the warmed body.
    const afterAdd = await wait(async () => {
      const found = await fetchList(listId);
      if (found.issues.length !== seededAction.length + batmanIds.length + pickCount) {
        throw new Error(`the detail holds ${found.issues.length} entries`);
      }
      return found;
    });
    expect(afterAdd.issues.map((issue) => issue.position)).toEqual(
      Array.from({ length: afterAdd.issues.length }, (_, index) => index + 1),
    );

    // --- the run removal: one DELETE for the whole run -----------------------
    await user.click(dialog.querySelector<HTMLElement>("[data-list-add-close]")!);
    await wait(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    // Runs are folded until asked, in both modes: open every one, so the entries
    // are drawn and countable. Two runs by construction — the four seeded Batman
    // entries first, then the six seeded Action entries, and the picks extend
    // the Action run rather than making a new one.
    const runToggles = await wait(() => {
      const found = pane.querySelectorAll<HTMLElement>("[data-list-run-expand]");
      if (found.length !== 2) throw new Error(`${found.length} runs, not 2`);
      return Array.from(found);
    });
    for (const toggle of runToggles) {
      if (toggle.getAttribute("aria-expanded") !== "true") await user.click(toggle);
    }
    // Re-queried after the expansion clicks: they re-render and replace nodes.
    const editToggle = await wait(() => {
      const button = pane.querySelector<HTMLButtonElement>("[data-list-reorder-toggle]");
      if (!button) throw new Error("the pane has no edit control");
      if (button.disabled) throw new Error("the edit control is still busy");
      return button;
    });
    await user.click(editToggle);
    // Edit mode, and the pane holding the post-add detail: the add flow's own
    // refetch lands asynchronously, and a control pressed while it is in flight
    // is disabled — the click would be a no-op, not a removal.
    const totalAfterAdd = seededAction.length + batmanIds.length + pickCount;
    await wait(() => {
      // Re-query: the pane re-renders when the refetch lands, and a captured
      // node would be detached by then.
      const toggle = pane.querySelector<HTMLElement>("[data-list-reorder-toggle]");
      if (!toggle || toggle.getAttribute("aria-label") !== "Done") {
        throw new Error("edit mode did not open");
      }
      const rows = pane.querySelectorAll("[data-list-issue]");
      if (rows.length !== totalAfterAdd) {
        throw new Error(`the pane holds ${rows.length} rows, not ${totalAfterAdd}`);
      }
    });

    // --- the single remove still uses the existing single route --------------
    // Done first, deliberately: removing the Action run's first entry compacts
    // the positions above it, but the run's key — volume plus the position it
    // starts at — is unchanged, so the run stays open and countable. (Removing
    // the Batman run first would renumber the Action run's start and fold it.)
    const singleRemove = await wait(() => {
      const rows = pane.querySelectorAll("[data-list-issue]");
      if (rows.length !== totalAfterAdd) {
        throw new Error(`the pane holds ${rows.length} rows, not ${totalAfterAdd}`);
      }
      const button = pane.querySelector<HTMLButtonElement>(
        `[data-remove-from-list="${singleId}"]`,
      );
      if (!button) throw new Error("the entry has no remove control");
      if (button.disabled) throw new Error("the remove control is still busy");
      return button;
    });
    const singleMark = recorded.length;
    await user.click(singleRemove);
    await wait(() => screen.getByText("1 entry removed"));
    const singleWrites = writesSince(singleMark);
    expect(
      singleWrites.filter(
        (call) =>
          call.method === "DELETE" &&
          call.url.endsWith(`/lists/${listId}/issues/${singleId}`),
      ),
    ).toHaveLength(1);
    expect(
      singleWrites.filter((call) =>
        call.url.endsWith(`/lists/${listId}/issues/batch`),
      ),
    ).toHaveLength(0);

    // The refetch lands with one entry fewer; the runs keep their keys.
    await wait(() => {
      const rows = pane.querySelectorAll("[data-list-issue]");
      if (rows.length !== totalAfterAdd - 1) {
        throw new Error(`the pane holds ${rows.length} rows after the single remove`);
      }
    });

    // --- the run removal: one DELETE for the whole run -----------------------
    // Everything is re-queried from the pane inside the wait: the toasts clear
    // themselves two seconds in, and those re-renders replace captured nodes.
    const runRemove = await wait(() => {
      const titles = Array.from(
        pane.querySelectorAll<HTMLElement>("[data-list-run-title]"),
      );
      const title = titles.find((node) => node.textContent === "Batman");
      if (!title) throw new Error("no run row names Batman");
      const run = title.closest<HTMLElement>("[data-list-run]");
      if (!run) throw new Error("the Batman title has no run row");
      const button = run.querySelector<HTMLButtonElement>("[data-list-run-remove]");
      if (!button) throw new Error("the run has no remove control");
      if (button.disabled) throw new Error("the remove control is still busy");
      return button;
    });

    const removeMark = recorded.length;
    await user.click(runRemove);
    await wait(() => screen.getByText("4 entries removed"));

    const removeWrites = writesSince(removeMark);
    const batchRemoves = removeWrites.filter(
      (call) =>
        call.method === "DELETE" &&
        call.url.endsWith(`/lists/${listId}/issues/batch`),
    );
    expect(batchRemoves).toHaveLength(1);
    const removedIds = JSON.parse(batchRemoves[0]!.body)
      .canonical_issue_ids as number[];
    expect([...removedIds].sort((a, b) => a - b)).toEqual(
      [...batmanIds].sort((a, b) => a - b),
    );
    expect(
      removeWrites.filter(
        (call) =>
          call.method === "DELETE" &&
          /\/lists\/\d+\/issues\/\d+$/.test(call.url),
      ),
    ).toHaveLength(0);

    // Fresh again: the four are gone, the rest keep contiguous positions.
    const final = await wait(async () => {
      const found = await fetchList(listId);
      if (found.issues.length !== seededAction.length + pickCount - 1) {
        throw new Error(`the detail holds ${found.issues.length} entries`);
      }
      return found;
    });
    expect(final.issues.map((issue) => issue.position)).toEqual(
      Array.from({ length: final.issues.length }, (_, index) => index + 1),
    );
    expect(
      final.issues.some((issue) => issue.canonical_issue_id === singleId),
    ).toBe(false);
    expect(
      final.issues.some((issue) => batmanIds.includes(issue.canonical_issue_id)),
    ).toBe(false);

    // The numbers the Python half gate-checks.
    const measure = {
      addWrites: batchAdds.length,
      addSinglePathWrites: addWrites.filter(
        (call) =>
          call.method === "POST" && call.url.endsWith(`/lists/${listId}/issues`),
      ).length,
      removeWrites: batchRemoves.length,
      removeSinglePathWrites: removeWrites.filter(
        (call) =>
          call.method === "DELETE" && /\/lists\/\d+\/issues\/\d+$/.test(call.url),
      ).length,
      singleRemoveWrites: singleWrites.filter(
        (call) =>
          call.method === "DELETE" &&
          call.url.endsWith(`/lists/${listId}/issues/${singleId}`),
      ).length,
      refreshReadsAfterAdd: recorded
        .slice(addMark)
        .filter(
          (call) => call.method === "GET" && call.url.endsWith(`/lists/${listId}`),
        ).length,
    };
    console.log(`P6-MEASURE ${JSON.stringify(measure)}`);
    expect(measure.addWrites).toBe(1);
    expect(measure.removeWrites).toBe(1);
    expect(measure.singleRemoveWrites).toBe(1);
  });
});
