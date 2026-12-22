/**
 * D210b, on the page: grouping scattered runs from the selection bar.
 *
 * The owner's bug report was "I readded it and it still didn't group them". The cause was
 * the gesture, not the write: his Crisis Era list's Green Lantern block is ten
 * consecutive *runs* of ten different series, and the pane offered a per-run "Group"
 * button — one row could never be the omnibus. So this walks the gesture the pane now
 * offers: reorder mode, tick two runs of two volumes, type the name, press Group — and
 * then reads the pane back as one row named after the block, with both volumes' pills
 * folded inside it.
 *
 * Nothing is stubbed: the real `LibraryPage`, the real uvicorn, M27's cookie. The Python
 * half (`tests/test_list_group_select_ui.py`) pins the rows the write produced.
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
const groupName = process.env.LONGBOX_TEST_GROUP ?? "";

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("D210b: tick the runs, name the block", () => {
  it("groups entries from two volumes into one row, in the pane", async () => {
    expect(listId).toBeGreaterThan(0);
    expect(groupName.length).toBeGreaterThan(0);

    const user = userEvent.setup();
    at("#/library?tab=lists");
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    // Open the list, which the Python half seeded with two runs of two volumes.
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

    // Two runs before grouping, and no group row: this is the bug's shape.
    const runsBefore = await wait(() => {
      const found = pane.querySelectorAll<HTMLElement>("[data-list-run]");
      if (found.length !== 2) throw new Error(`the pane draws ${found.length} runs`);
      if (pane.querySelector("[data-list-run-group]")) {
        throw new Error("the seeded list is already grouped");
      }
      return Array.from(found);
    });
    expect(runsBefore).toHaveLength(2);

    // --- the gesture: Edit mode, tick, name, commit -------------------------
    await user.click(pane.querySelector<HTMLElement>("[data-list-reorder-toggle]")!);
    // D224: the bar is what a selection opens — Edit mode with nothing ticked states
    // the gesture in one line instead of a bar about an empty selection.
    expect(pane.querySelector("[data-list-selection-bar]")).toBeNull();
    expect(pane.querySelector("[data-list-edit-hint]")).not.toBeNull();

    // Tick both runs — two volumes, one block. This is the click the old pane lacked.
    const ticks = pane.querySelectorAll<HTMLInputElement>("[data-list-run-select]");
    expect(ticks).toHaveLength(2);
    for (const tick of Array.from(ticks)) await user.click(tick);
    const bar = await wait(() => {
      const found = pane.querySelector<HTMLElement>("[data-list-selection-bar]");
      if (!found) throw new Error("the ticks drew no selection bar");
      return found;
    });
    expect(
      bar.querySelector("[data-list-selected-count]")!.textContent,
    ).toBe("3 issues selected in 2 runs");

    await user.type(
      bar.querySelector<HTMLInputElement>("[data-list-group-name]")!,
      groupName,
    );
    await user.click(bar.querySelector<HTMLElement>("[data-list-group-selection]")!);

    // --- the pane behind: one row, both volumes folded into it --------------
    const grouped = await wait(() => {
      const runs = pane.querySelectorAll<HTMLElement>("[data-list-run]");
      if (runs.length !== 1) throw new Error(`the pane draws ${runs.length} runs`);
      const title = runs[0]!.querySelector("[data-list-run-title]")?.textContent ?? "";
      if (!title.includes(groupName)) {
        throw new Error(`the row reads ${title}, not ${groupName}`);
      }
      return runs[0]!;
    });
    // The row says it is a book: two volumes, three issues, and its own title is the
    // group's — not a volume's.
    expect(grouped.querySelector("[data-list-run-spans]")?.textContent).toBe("2 volumes");
    expect(grouped.querySelector("[data-list-run-label]")?.textContent).toBe("3 issues");

    // The pills inside name both volumes, so nothing was lost by the grouping. D224
    // keeps the fold in Edit mode too — folding a run is reading, not editing — so the
    // walk first leaves the edit surface and then reads the block as a pill flow.
    await user.click(pane.querySelector<HTMLElement>("[data-list-reorder-toggle]")!);
    const reopen = await wait(() => {
      const found = pane.querySelector<HTMLElement>("[data-list-run-expand]");
      if (!found) throw new Error("the fold is missing");
      return found;
    });
    if (reopen.getAttribute("aria-expanded") !== "true") await user.click(reopen);
    const pills = await wait(() => {
      const drawn = pane.querySelectorAll<HTMLElement>("[data-list-issue]");
      if (drawn.length !== 3) throw new Error(`the block holds ${drawn.length} pills`);
      return Array.from(drawn);
    });
    expect(pills).toHaveLength(3);

    // D210c: the block's body names each volume. The seed puts #1 in one series and
    // #2/#3 in another, so a grouped book draws two named blocks — the answer to "I
    // have no idea what belongs where".
    const blocks = await wait(() => {
      const drawn = pane.querySelectorAll<HTMLElement>("[data-list-block]");
      if (drawn.length !== 2) throw new Error(`the book draws ${drawn.length} blocks`);
      return Array.from(drawn);
    });
    expect(
      blocks.map(
        (block) =>
          block.querySelector("[data-list-block-name]")?.textContent ?? "",
      ),
    ).toEqual(["Synthetic D210b 1", "Synthetic D210b 2"]);
    expect(
      blocks.map(
        (block) =>
          block.querySelector("[data-list-block-meta]")?.textContent ?? "",
      ),
    ).toEqual(["1 issue · 0 read", "2 issues · 0 read"]);
    // Each block holds only its own volume's pills.
    expect(
      Array.from(blocks[0]!.querySelectorAll("[data-list-issue]")).map((element) =>
        element.getAttribute("data-list-issue"),
      ),
    ).toHaveLength(1);
    expect(
      Array.from(blocks[1]!.querySelectorAll("[data-list-issue]")).map((element) =>
        element.getAttribute("data-list-issue"),
      ),
    ).toHaveLength(2);

    // The server holds one group, and the pane reloaded it rather than patching counts.
    const detail = await fetchList(listId);
    expect(detail.groups).toHaveLength(1);
    expect(detail.groups[0]!.name).toBe(groupName);
    expect(detail.groups[0]!.issue_count).toBe(3);
    expect(new Set(detail.issues.map((issue) => issue.group_id))).toEqual(
      new Set([detail.groups[0]!.id]),
    );
    // Grouping is not a reorder.
    expect(detail.issues.map((issue) => issue.position)).toEqual([1, 2, 3]);

    // The dialog the tab opens is the add flow's, and this walk never opened it.
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  }, 180_000);
});
