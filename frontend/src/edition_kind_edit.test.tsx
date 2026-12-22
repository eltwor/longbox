/**
 * D21's page half: a book's kind can be changed from its own page.
 *
 * jsdom against the real server with M27's gate live. The driver owns the Court of
 * Owls compact edition for this run, so the Owned panel holds it; the test opens it,
 * picks a word from the overflow menu's picker, and reads the badge back from the
 * panel row, the pane and a Browse row. Then "Follow the book again" and the derived
 * word is back. D69 made both controls a `<select>` of the server's words with a
 * `Custom…` that reveals the free-text field, so the form's list is read from its
 * options rather than from a datalist.
 *
 * Nothing is stubbed: only the server's own words are ever asserted.
 *
 * D38 adds the second writer's word: the picker's list is a suggestion, so the test
 * types "Compact" into its field, reads the badge back, and then clears the override.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  fetchEditionKinds,
  fetchLibrary,
  fetchOwnedEditions,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import { at, requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const editionId = Number(process.env.LONGBOX_TEST_EDITION ?? "0");
const editionTitle = process.env.LONGBOX_TEST_EDITION_TITLE ?? "";
const searchTerm = process.env.LONGBOX_TEST_SEARCH ?? "";
const kinds = (process.env.LONGBOX_TEST_KINDS ?? "").split(",").filter(Boolean);

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  at("#/editions");
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  setSessionToken("");
  vi.restoreAllMocks();
});

/** The row in the Owned panel, found by the title the server prints. */
function ownedRow(panel: HTMLElement): HTMLElement {
  const rows = Array.from(
    panel.querySelectorAll<HTMLElement>('[data-component="MasterRow"]'),
  );
  const found = rows.find((row) => (row.textContent ?? "").includes(editionTitle));
  if (!found) throw new Error(`${editionTitle} is not in the Owned list`);
  return found;
}

/** The pane's own badge word, from the mono line the pane prints. */
function paneWord(pane: HTMLElement): string {
  return pane.querySelector<HTMLElement>("[data-edition-stats]")?.textContent ?? "";
}

/** One choice from the kind picker: open the menu, reveal the picker, click. */
/**
 * Open the overflow menu and reveal the kind picker, leaving it on screen.
 *
 * The menu's item is `keepOpen`, so a write closes the picker but not the menu; the
 * helper therefore checks what is already showing instead of assuming it is shut,
 * or the next click on the trigger would close the menu it just opened.
 */
async function openPicker(
  user: ReturnType<typeof userEvent.setup>,
  pane: HTMLElement,
) {
  if (!pane.querySelector('[role="menuitem"]')) {
    await user.click(pane.querySelector<HTMLElement>('[aria-haspopup="menu"]')!);
  }
  const item = await wait(() => {
    const found = Array.from(
      document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
    ).find((node) => /kind/i.test(node.textContent ?? ""));
    if (!found) throw new Error("the menu has no kind item");
    return found;
  });
  if (!pane.querySelector('[data-kind-picker="true"]')) await user.click(item);
}

/** The picker's select — D69 replaced the chips and the free-text field with it. */
async function pickerSelect(pane: HTMLElement): Promise<HTMLSelectElement> {
  return wait(() => {
    const found = pane.querySelector<HTMLSelectElement>(
      '[data-kind-select="picker"]',
    );
    if (!found) throw new Error("the picker has no kind select");
    return found;
  });
}

/** Pick one of the server's words from the picker's select. */
async function chooseWord(
  user: ReturnType<typeof userEvent.setup>,
  pane: HTMLElement,
  word: string,
) {
  await openPicker(user, pane);
  await user.selectOptions(await pickerSelect(pane), word);
}

async function chooseKind(
  user: ReturnType<typeof userEvent.setup>,
  pane: HTMLElement,
  selector: string,
) {
  await openPicker(user, pane);
  const choice = await wait(() => {
    const found = pane.querySelector<HTMLElement>(selector);
    if (!found) throw new Error(`the picker has no ${selector}`);
    return found;
  });
  await user.click(choice);
}

/** The badge a row prints, which is the server's label for the word in force. */
function rowBadge(panel: HTMLElement): string {
  return ownedRow(panel).querySelector<HTMLElement>("[data-kind-badge]")!.dataset
    .kindBadge!;
}

describe("D21: relabelling a book from its page", () => {
  it("writes the owner's word, shows it everywhere, and hands the book back", async () => {
    const user = userEvent.setup();
    // The driver owned the book for this run; the panel is the only place the picker
    // lives, so the server is asked first.
    const owned = await fetchOwnedEditions();
    expect(owned.owned_total).toBeGreaterThanOrEqual(1);

    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await user.click(await screen.findByRole("link", { name: "Editions" }));
    const panel = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="editions"]',
      );
      if (!found) throw new Error("the editions page did not render");
      return found;
    });

    // --- the book starts on the word its own data gives it -----------------
    const row = await wait(() => ownedRow(panel));
    expect(row.querySelector<HTMLElement>("[data-kind-badge]")!.dataset.kindBadge).toBe(
      "Trade",
    );
    await user.click(row);
    const pane = await wait(() => {
      const found = panel.querySelector<HTMLElement>(`[data-edition-pane="edition:${editionId}"]`);
      if (!found) throw new Error("the book's pane did not open");
      return found;
    });
    expect(paneWord(pane)).toContain("trade");

    // --- pick a word: the override is written, and the badge follows -------
    await chooseWord(user, pane, "omnibus");
    await wait(() => expect(paneWord(pane)).toContain("omnibus"));
    await wait(() =>
      expect(
        ownedRow(panel).querySelector<HTMLElement>("[data-kind-badge]")!.dataset.kindBadge,
      ).toBe("Omnibus"),
    );
    // Still one book: the pane's title and issue count did not change.
    expect(pane.querySelector("[data-edition-title]")?.textContent).toBe(
      editionTitle.replace(/\s*\([^)]*\)$/, ""),
    );

    // --- the Browse row says the same word --------------------------------
    const browseTab = within(panel)
      .getAllByRole("tab")
      .find((tab) => /^Browse/.test(tab.textContent ?? ""))!;
    await user.click(browseTab);
    const search = await wait(() => {
      const found = panel.querySelector<HTMLInputElement>("#edition-search");
      if (!found) throw new Error("Browse has no search box");
      return found;
    });
    await user.type(search, searchTerm);
    const browseRow = await wait(() => {
      const found = panel.querySelector<HTMLElement>(`[data-edition-row="${editionId}"]`);
      if (!found) throw new Error("the relabelled book is not in Browse");
      return found;
    });
    expect(
      browseRow.querySelector<HTMLElement>("[data-kind-badge]")!.dataset.kindBadge,
    ).toBe("Omnibus");

    // --- and back: "Follow the book again" deletes the row -----------------
    const ownedTab = within(panel)
      .getAllByRole("tab")
      .find((tab) => /^Owned/.test(tab.textContent ?? ""))!;
    await user.click(ownedTab);
    const again = await wait(() => {
      const found = panel.querySelector<HTMLElement>(`[data-edition-pane="edition:${editionId}"]`);
      if (!found) throw new Error("the pane did not come back");
      return found;
    });

    // --- D38: a word the list does not have is typed, not refused ---------
    // "Compact" is the owner's word for this book and none of the eight name it, so
    // the picker's field is the only way to say it.
    await openPicker(user, again);
    // D69: the free-text field is behind "Custom…" and is focused when it appears.
    const custom = await pickerSelect(again);
    await wait(() =>
      expect(
        Array.from(custom.options).some((option) => option.textContent === "Custom…"),
      ).toBe(true),
    );
    const customValue = Array.from(custom.options).find(
      (option) => option.textContent === "Custom…",
    )!.value;
    await user.selectOptions(custom, customValue);
    const ownWord = await wait(() => {
      const found = again.querySelector<HTMLInputElement>('[data-kind-custom="true"]');
      if (!found) throw new Error("the picker has no field of its own");
      return found;
    });
    expect(document.activeElement).toBe(ownWord);
    await user.type(ownWord, "Compact");
    await user.click(again.querySelector<HTMLElement>('[data-kind-set="true"]')!);
    await wait(() => expect(paneWord(again)).toContain("compact"));
    await wait(() => expect(rowBadge(panel)).toBe("Compact"));
    // The word stays a word: the book is still this book, with the same issues.
    expect(again.querySelector("[data-edition-title]")?.textContent).toBe(
      editionTitle.replace(/\s*\([^)]*\)$/, ""),
    );

    // --- and back: "Follow the book again" deletes the row -----------------
    await chooseKind(user, again, "[data-kind-clear]");
    await wait(() => expect(paneWord(again)).toContain("trade"));
    await wait(() => expect(rowBadge(panel)).toBe("Trade"));
    // The word it introduced is gone from the list with it, because nothing uses it.
    expect((await fetchEditionKinds()).kinds).not.toContain("compact");

    // --- the custom-book form offers the library's own words -------------
    // D69: a select, not a datalist — the words are visible without a keystroke.
    const newEdition = panel.querySelector<HTMLElement>("[data-new-edition]")!;
    await user.click(newEdition);
    const field = await wait(() => {
      const found = panel.querySelector<HTMLSelectElement>(
        "[data-new-edition-form] [data-kind-options]",
      );
      if (!found) throw new Error("the form has no kind select");
      return found;
    });
    const values = Array.from(field.options).map((option) => option.value);
    // The words, then one value that is not a word: "Custom..."'s own sentinel.
    expect(values.slice(0, values.length - 1)).toEqual(["", ...kinds]);
    expect(kinds).not.toContain(values[values.length - 1]);
    // The empty option keeps the field optional; "Custom…" is the last word.
    expect(field.options[0]!.textContent).toBe("Kind (optional)");
    expect(field.options[field.options.length - 1]!.textContent).toBe("Custom…");
  }, 240_000);
});
