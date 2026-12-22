import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { PAGE_SIZE } from "./lib/library";
import { type RecordedCall as Recorded, at, recordFetch, recorded, requireEnv, stopRecording, wait } from "./testUtils";

/**
 * D4b done-check, the UI half: hiding a volume takes its card out of the Library
 * and restoring brings it back with every mark intact, and the amended status
 * precedence holds on screen — flagging a volume Reading moves it out of To read
 * at once, and unflagging puts it back.
 *
 * Real server, real gate, real page: nothing is stubbed. The token travels as the
 * header because jsdom has no cookie jar (M27 accepts both).
 */

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const volumes = Number(process.env.LONGBOX_TEST_VOLUMES ?? "0");
const toRead = Number(process.env.LONGBOX_TEST_TO_READ ?? "0");
const reading = Number(process.env.LONGBOX_TEST_READING ?? "0");

const smallId = Number(process.env.LONGBOX_TEST_VOLUME ?? "0");
const smallName = process.env.LONGBOX_TEST_VOLUME_NAME ?? "";
const smallSeries = Number(process.env.LONGBOX_TEST_SERIES ?? "0");
const smallReads = Number(process.env.LONGBOX_TEST_VOLUME_READS ?? "0");
const smallIssues = Number(process.env.LONGBOX_TEST_VOLUME_ISSUES ?? "0");

/** A shelf volume with nothing read yet: the To read pile's natural resident. */
const coldId = Number(process.env.LONGBOX_TEST_COLD_VOLUME ?? "0");
const coldSeries = Number(process.env.LONGBOX_TEST_COLD_SERIES ?? "0");
const coldName = process.env.LONGBOX_TEST_COLD_VOLUME_NAME ?? "";

function calls(method: string, path: string): Recorded[] {
  return recorded.filter(
    (call) => call.method === method && call.url === `${apiBase}${path}`,
  );
}

function panel(root: HTMLElement, name: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(`[data-view-panel="${name}"]`);
  if (!found) throw new Error(`the ${name} view did not open`);
  return found;
}

/** A tab shows one page of cards, not the whole shelf. */
function shown(count: number): number {
  return Math.min(PAGE_SIZE, count);
}

function cards(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>("[data-volume-card]"));
}

/** The card for one series, or null: absence is the assertion that matters here. */
function cardFor(root: HTMLElement, seriesId: number): HTMLElement | null {
  return root.querySelector<HTMLElement>(`[data-volume-card="${seriesId}"]`);
}

function statusFilter(root: HTMLElement): HTMLSelectElement {
  return within(root).getByRole("combobox", { name: "Shelf status" }) as HTMLSelectElement;
}

function statusOption(root: HTMLElement, value: string): HTMLOptionElement {
  const found = Array.from(statusFilter(root).options).find((item) => item.value === value);
  if (!found) throw new Error(`the shelf status has no ${value} option`);
  return found;
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  recordFetch();
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  stopRecording();
  setSessionToken("");
  vi.restoreAllMocks();
});

describe("hiding a volume from the Library", () => {
  it("removes the card and restores it, with every mark untouched", async () => {
    const user = userEvent.setup();

    // --- the card is on the shelf before anything happens -------------------
    at("#/library");
    const shelf = render(<LibraryPage data={await fetchLibrary()} />);
    const gallery = await wait(() => panel(shelf.container, "library"));
    await wait(() => expect(cards(gallery)).toHaveLength(shown(volumes)));
    const before = cardFor(gallery, smallSeries);
    expect(before, `${smallName} is not in the Library`).not.toBeNull();
    const marksBefore = before!.textContent ?? "";
    expect(marksBefore).toContain("read");

    // --- hide it from the volume page's overflow menu -----------------------
    shelf.unmount();
    at(`#/volumes/${smallId}`);
    const page = render(<LibraryPage data={await fetchLibrary()} />);
    const opened = await wait(() => {
      const found = panel(page.container, "volume");
      if (!found.textContent?.includes(smallName)) {
        throw new Error("the volume page is still loading");
      }
      return found;
    });

    await user.click(opened.querySelector<HTMLElement>('[aria-haspopup="menu"]')!);
    const hideItem = await wait(() => {
      const found = Array.from(
        document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      ).find((item) => item.textContent === "Remove from library");
      if (!found) throw new Error("the menu never offered Remove from library");
      return found;
    });
    await user.click(hideItem);
    await wait(() =>
      expect(calls("PUT", `/series/${smallSeries}/hidden`)).toHaveLength(1),
    );
    // The page says what it did, and offers the way back.
    await wait(() =>
      expect(opened.querySelector("[data-on-shelf]")?.textContent).toContain(
        "Hidden from Library",
      ),
    );
    await user.click(opened.querySelector<HTMLElement>('[aria-haspopup="menu"]')!);
    await wait(() =>
      expect(
        Array.from(document.querySelectorAll<HTMLElement>('[role="menuitem"]')).map(
          (item) => item.textContent,
        ),
      ).toContain("Restore to library"),
    );

    // --- the card is gone from the Library ----------------------------------
    page.unmount();
    at("#/library");
    const hidden = render(<LibraryPage data={await fetchLibrary()} />);
    const hiddenGallery = await wait(() => panel(hidden.container, "library"));
    await wait(() => expect(cards(hiddenGallery)).toHaveLength(shown(volumes - 1)));
    expect(cardFor(hiddenGallery, smallSeries)).toBeNull();

    // --- restore -----------------------------------------------------------
    hidden.unmount();
    at(`#/volumes/${smallId}`);
    const back = render(<LibraryPage data={await fetchLibrary()} />);
    const reopened = await wait(() => {
      const found = panel(back.container, "volume");
      if (!found.textContent?.includes(smallName)) {
        throw new Error("the volume page is still loading");
      }
      return found;
    });
    await user.click(reopened.querySelector<HTMLElement>('[aria-haspopup="menu"]')!);
    const restoreItem = await wait(() => {
      const found = Array.from(
        document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      ).find((item) => item.textContent === "Restore to library");
      if (!found) throw new Error("the menu never offered Restore to library");
      return found;
    });
    await user.click(restoreItem);
    await wait(() =>
      expect(calls("DELETE", `/series/${smallSeries}/hidden`)).toHaveLength(1),
    );
    await wait(() =>
      expect(reopened.querySelector("[data-on-shelf]")?.textContent).toContain(
        "On shelf",
      ),
    );

    // --- and it is back, with the marks it had ------------------------------
    back.unmount();
    at("#/library");
    const restored = render(<LibraryPage data={await fetchLibrary()} />);
    const restoredGallery = await wait(() => panel(restored.container, "library"));
    await wait(() => expect(cards(restoredGallery)).toHaveLength(shown(volumes)));
    const after = cardFor(restoredGallery, smallSeries);
    expect(after, `${smallName} did not come back`).not.toBeNull();
    expect(after!.textContent).toContain(
      `${smallReads} of ${smallIssues} read`,
    );
    expect(after!.textContent).toContain("read");
  }, 240_000);
});

describe("the D20 status precedence", () => {
  it("keeps an unflagged unread volume in neither pile, and puts it in To read once flagged", async () => {
    const user = userEvent.setup();

    // --- a volume with nothing read is in neither tab ----------------------
    at(`#/volumes/${coldId}`);
    const page = render(<LibraryPage data={await fetchLibrary()} />);
    const opened = await wait(() => {
      const found = panel(page.container, "volume");
      if (!found.textContent?.includes(coldName)) {
        throw new Error("the volume page is still loading");
      }
      return found;
    });
    expect(opened.querySelector("[data-read-line]")?.textContent).toContain(
      "0 of",
    );
    // The button is the flag; off is an outline, never a fill.
    const offToggle = opened.querySelector<HTMLElement>("[data-reading-toggle]")!;
    expect(offToggle.getAttribute("aria-pressed")).toBe("false");
    expect(offToggle.className).not.toContain("bg-accent");

    at("#/library");
    page.unmount();
    const shelf = render(<LibraryPage data={await fetchLibrary()} />);
    const gallery = await wait(() => panel(shelf.container, "library"));
    await wait(() => expect(cards(gallery)).toHaveLength(shown(volumes)));

    // Nothing read and no flag: To read is the flag's pile, so it is not here.
    await user.selectOptions(statusFilter(gallery), "to_read");
    await wait(() => expect(cards(gallery)).toHaveLength(shown(toRead)));
    expect(cardFor(gallery, coldSeries)).toBeNull();

    // --- flag it Reading with nothing read: To read, never Reading ---------
    shelf.unmount();
    at(`#/volumes/${coldId}`);
    const flagged = render(<LibraryPage data={await fetchLibrary()} />);
    const coldPage = await wait(() => {
      const found = panel(flagged.container, "volume");
      if (!found.textContent?.includes(coldName)) {
        throw new Error("the volume page is still loading");
      }
      return found;
    });
    const toggle = coldPage.querySelector<HTMLElement>("[data-reading-toggle]")!;
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    await user.click(toggle);
    await wait(() => expect(toggle.getAttribute("aria-pressed")).toBe("true"));
    // Pressed has to read as pressed: a filled accent button, not a tinted outline.
    expect(toggle.className).toContain("bg-accent");

    // --- the tabs have already moved ---------------------------------------
    flagged.unmount();
    at("#/library");
    const afterFlag = render(<LibraryPage data={await fetchLibrary()} />);
    const flaggedGallery = await wait(() => panel(afterFlag.container, "library"));
    await wait(() =>
      expect(statusOption(flaggedGallery, "to_read").textContent).toBe(
        `To read (${toRead + 1})`,
      ),
    );
    // Reading did not take it: zero read is not progress.
    expect(statusOption(flaggedGallery, "reading").textContent).toBe(
      `Reading (${reading})`,
    );
    await user.selectOptions(statusFilter(flaggedGallery), "to_read");
    await wait(() => expect(cards(flaggedGallery)).toHaveLength(shown(toRead + 1)));
    expect(cardFor(flaggedGallery, coldSeries)).not.toBeNull();

    // --- unflag: back to neither pile --------------------------------------
    afterFlag.unmount();
    at(`#/volumes/${coldId}`);
    const cleared = render(<LibraryPage data={await fetchLibrary()} />);
    const clearedPage = await wait(() => {
      const found = panel(cleared.container, "volume");
      if (!found.textContent?.includes(coldName)) {
        throw new Error("the volume page is still loading");
      }
      return found;
    });
    const again = clearedPage.querySelector<HTMLElement>("[data-reading-toggle]")!;
    await user.click(again);
    await wait(() => expect(again.getAttribute("aria-pressed")).toBe("false"));
    expect(again.className).not.toContain("bg-accent");

    cleared.unmount();
    at("#/library");
    const back = render(<LibraryPage data={await fetchLibrary()} />);
    const backGallery = await wait(() => panel(back.container, "library"));
    await wait(() =>
      expect(statusOption(backGallery, "to_read").textContent).toBe(`To read (${toRead})`),
    );
    await user.selectOptions(statusFilter(backGallery), "to_read");
    await wait(() => expect(cards(backGallery)).toHaveLength(shown(toRead)));
    expect(cardFor(backGallery, coldSeries)).toBeNull();
  }, 240_000);
});
