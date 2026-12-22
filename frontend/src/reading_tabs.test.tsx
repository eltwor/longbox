import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { PAGE_SIZE } from "./lib/library";
import { at, requireEnv, wait } from "./testUtils";

/**
 * D20 done-check, the UI half: the Reading flag is one button, and the Library's
 * two piles split that flag by progress. A flagged volume with nothing read sits
 * under To read (not Reading), a flagged volume read to the end sits in neither,
 * and a flagged mid-run volume sits under Reading. The button shows the flag as a
 * filled accent when on and as an outline when off.
 *
 * Real server, real gate, real page: nothing is stubbed. The token travels as the
 * header because jsdom has no cookie jar (M27 accepts both).
 */

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const volumes = Number(process.env.LONGBOX_TEST_VOLUMES ?? "0");
const reading = Number(process.env.LONGBOX_TEST_READING ?? "0");
const toRead = Number(process.env.LONGBOX_TEST_TO_READ ?? "0");

/** Flagged, mid-run: the Reading pile's exemplar (Detective Comics). */
const readingId = Number(process.env.LONGBOX_TEST_READING_VOLUME ?? "0");
const readingSeries = Number(process.env.LONGBOX_TEST_READING_SERIES ?? "0");
const readingName = process.env.LONGBOX_TEST_READING_NAME ?? "";

/** Flagged, nothing read: To read, never Reading (Absolute Batman). */
const coldId = Number(process.env.LONGBOX_TEST_COLD_VOLUME ?? "0");
const coldSeries = Number(process.env.LONGBOX_TEST_COLD_SERIES ?? "0");
const coldName = process.env.LONGBOX_TEST_COLD_NAME ?? "";

/** Flagged, read to the end: in neither pile (Absolute Power). */
const doneId = Number(process.env.LONGBOX_TEST_DONE_VOLUME ?? "0");
const doneSeries = Number(process.env.LONGBOX_TEST_DONE_SERIES ?? "0");
const doneName = process.env.LONGBOX_TEST_DONE_NAME ?? "";

/** Unflagged: the button's other state (any untouched volume). */
const idleId = Number(process.env.LONGBOX_TEST_IDLE_VOLUME ?? "0");
const idleName = process.env.LONGBOX_TEST_IDLE_NAME ?? "";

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

/** The volume page, once it has rendered the volume whose name we expect. */
function volumePage(root: HTMLElement, name: string): Promise<HTMLElement> {
  return wait(() => {
    const found = panel(root, "volume");
    if (!found.textContent?.includes(name)) {
      throw new Error(`the ${name} page is still loading`);
    }
    return found;
  });
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  setSessionToken("");
  vi.restoreAllMocks();
});

describe("the Library's two piles", () => {
  it("splits the Reading flag by progress and never puts a finished volume in Reading", async () => {
    const user = userEvent.setup();

    at("#/library");
    const viewer = render(<LibraryPage data={await fetchLibrary()} />);
    const gallery = await wait(() => panel(viewer.container, "library"));
    const status = within(gallery).getByRole("combobox", {
      name: "Shelf status",
    }) as HTMLSelectElement;
    const option = (value: string): HTMLOptionElement => {
      const found = Array.from(status.options).find((item) => item.value === value);
      if (!found) throw new Error(`the shelf status has no ${value} option`);
      return found;
    };
    await wait(() => expect(cards(gallery)).toHaveLength(shown(volumes)));

    expect(option("to_read").textContent).toBe(`To read (${toRead})`);
    expect(option("reading").textContent).toBe(`Reading (${reading})`);

    // --- To read: the flag's cold half, and only that ----------------------
    await user.selectOptions(status, "to_read");
    await wait(() => expect(cards(gallery)).toHaveLength(shown(toRead)));
    expect(cardFor(gallery, coldSeries), `${coldName} left To read`).not.toBeNull();
    expect(cardFor(gallery, readingSeries)).toBeNull();
    expect(cardFor(gallery, doneSeries)).toBeNull();

    // --- Reading: the flag with progress, and never a finished volume ------
    await user.selectOptions(status, "reading");
    await wait(() => expect(cards(gallery)).toHaveLength(shown(reading)));
    expect(cardFor(gallery, readingSeries), `${readingName} left Reading`).not.toBeNull();
    expect(cardFor(gallery, coldSeries)).toBeNull();
    expect(cardFor(gallery, doneSeries)).toBeNull();
  }, 240_000);
});

describe("the Reading button", () => {
  it("is a filled accent when the flag is on and an outline when it is off", async () => {
    const cases = [
      { id: readingId, name: readingName, pressed: true },
      { id: coldId, name: coldName, pressed: true },
      { id: doneId, name: doneName, pressed: true },
      { id: idleId, name: idleName, pressed: false },
    ];

    for (const { id, name, pressed } of cases) {
      at(`#/volumes/${id}`);
      const viewer = render(<LibraryPage data={await fetchLibrary()} />);
      const page = await volumePage(viewer.container, name);
      const toggle = page.querySelector<HTMLElement>("[data-reading-toggle]")!;
      expect(toggle.getAttribute("aria-pressed"), name).toBe(String(pressed));
      // D20: pressed is a fill, not a tinted outline — the one visible rule.
      expect(toggle.className.includes("bg-accent"), name).toBe(pressed);
      viewer.unmount();
    }
  }, 240_000);
});
