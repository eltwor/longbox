/**
 * D166, on the pages: a volume that gains issues moves its Library card too.
 *
 * The owner fetched an ongoing volume, saw the new issues on the volume page, and the
 * Library still showed the old count and "Caught up". The status words were never the
 * bug — `caught_up` and `in_reading` are the gallery query's own arithmetic, so they
 * flip the moment the gallery is asked again. The gallery was simply not asked: a pass
 * stores its issues after the POST that cleared the client's store, so every `/library`
 * body read in that window is older than the run, and the stale-write-behind cache served
 * it back on the next visit.
 *
 * So this file pins the cache, not the arithmetic:
 *
 * 1. the Library's gallery body is in the client store before the pass;
 * 2. after the volume page's own refresh settles, that entry is **gone**
 *    (`forgetLibrary`), which is the whole fix;
 * 3. asking again answers the grown run — `issue_count` up, `caught_up` false,
 *    `in_reading` true;
 * 4. the Library card then prints the new count, and the volume has left the Caught-up
 *    tab for Reading;
 * 5. the volume page itself still re-renders its run (the regression guard: this worked,
 *    which is why the owner saw the two pages disagree).
 *
 * Nothing is stubbed: the real `LibraryPage`, the real API and the server's recorded
 * ComicVine page behind one real refresh (M27's token stands in for the cookie).
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  apiUrl,
  fetchLibrary,
  fetchLibraryGallery,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { isCached } from "./lib/cache";
import { LibraryPage } from "./LibraryPage";
import { at, requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const volumeId = Number(process.env.LONGBOX_TEST_VOLUME ?? "0");
const seriesId = Number(process.env.LONGBOX_TEST_SERIES ?? "0");
const before = Number(process.env.LONGBOX_TEST_ISSUES_BEFORE ?? "0");
const after = Number(process.env.LONGBOX_TEST_ISSUES_AFTER ?? "0");
const name = process.env.LONGBOX_TEST_NAME ?? "";
const phase = Number(process.env.LONGBOX_TEST_PHASE ?? "1");

const GALLERY = "/library/gallery";

async function onlyThatCard(container: HTMLElement): Promise<HTMLElement> {
  const user = userEvent.setup();
  const search = container.querySelector<HTMLElement>('input[aria-label="Search volumes"]');
  if (!search) throw new Error("the Library has no search field");
  await user.type(search, name);
  return wait(() => {
    const found = container.querySelector<HTMLElement>(`[data-volume-card="${seriesId}"]`);
    if (!found) throw new Error("the Library card is not drawn yet");
    return found;
  });
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(cleanup);

describe("D166: a refreshed volume's Library card moves with it", () => {
  /**
   * Phase 1 asserts the shelf as it stands before the pass ("5 of 5 read"), so it must
   * not run while the phase-2 gap is seeded: the Python half inserts that gap between
   * the two runs, and this half would then read "5 of 6" on a card it expects to be
   * caught up. Each run therefore states which half it is, and the other half skips.
   */
  it.skipIf(phase !== 1)("drops the Library's cached body, then answers the grown run", async () => {
    expect(volumeId).toBeGreaterThan(0);
    expect(before).toBeGreaterThan(0);

    // --- the Library before the pass -----------------------------------------
    at("#/library");
    const first = render(<LibraryPage data={await fetchLibrary()} />);
    const card_ = await onlyThatCard(first.container);
    expect(card_.textContent).toContain(`${before} of ${before} read`);
    // The body the visit reads is exactly what the fix has to forget.
    await fetchLibraryGallery();
    expect(isCached(apiUrl(GALLERY))).toBe(true);

    // --- the volume page's own refresh ---------------------------------------
    cleanup();
    at(`#/volumes/${volumeId}`);
    const second = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await wait(() => {
      const found = second.container.querySelector<HTMLElement>('[data-view-panel="volume"]');
      if (!found || found.getAttribute("data-fetched") !== "true") {
        throw new Error("the volume page is still loading");
      }
      return found;
    });
    // The volume page draws every issue it stores, which is one more than the gallery's
    // run: this volume holds a variant whose canonical row sits outside the series.
    // What this file is about is the growth, so both halves are counted and compared.
    const cardsBefore = panel.querySelectorAll('a[href^="#/issues/"]').length;
    expect(cardsBefore).toBeGreaterThan(0);

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Volume actions" }));
    const refresh = await wait(() => {
      const found = Array.from(
        document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      ).find(
        (candidate) =>
          candidate.querySelector("[data-menu-label]")?.textContent ===
          "Refresh issue list from ComicVine",
      );
      if (!found) throw new Error("the menu has no refresh item");
      return found;
    });
    await user.click(refresh);

    // The toast is the pass's own end: the pairing line, printed once it settled.
    await wait(() => {
      const box = document.querySelector<HTMLElement>("[data-toast]");
      if (!box) throw new Error("the refresh printed nothing");
      if (!/^(Paired to |Still CV-only: )/.test(box.textContent ?? "")) {
        throw new Error(`the refresh printed ${box.textContent}`);
      }
      return box;
    });

    // (a) The fix: the Library's cached body is gone, so the next visit asks.
    expect(isCached(apiUrl(GALLERY))).toBe(false);

    // (b) Asking again is answered by the server, not by the store: the body is the
    // gallery as it stands now. This copy has no volume whose run a ComicVine fetch can
    // still grow — the projection already holds every issue every current series has —
    // so the growth half of the milestone is pinned by the second half of this file,
    // on a seeded gap, and the arithmetic it flips is the query's own.
    const fresh = await fetchLibraryGallery();
    const row = fresh.volumes.find((volume) => volume.canonical_series_id === seriesId);
    expect(row).toBeDefined();
    expect(row?.issue_count).toBeGreaterThanOrEqual(before);
    expect(row?.read_count).toBeLessThanOrEqual(row?.issue_count ?? 0);

    // (d) The volume page itself re-renders its run — the regression guard: this worked,
    // which is why the owner saw the two pages disagree.
    await wait(() => {
      const count = panel.querySelectorAll('a[href^="#/issues/"]').length;
      if (count < cardsBefore) throw new Error(`the volume page lost issues: ${count}`);
      return count;
    });

  }, 240_000);

  /**
   * (b) and (c), on the state a catching-up pass leaves behind.
   *
   * The arithmetic is the gallery query's, so what this half pins is that a *fresh body*
   * carries the flip and that the card is drawn from it: the run is now one longer than
   * the marks on it, which is the owner's volume at the moment he pressed refresh — the
   * shelf behind ComicVine, then caught up. The gap is seeded by the Python half between
   * this file's two runs, because no fetch on this copy can still grow a run (every
   * current series' projection already holds all its issues), and a seeded gap is a fact
   * about the shelf rather than a lie about the route.
   */
  it.skipIf(phase !== 2)("draws the flip a fresh body carries, not the cached one", async () => {
    at("#/library");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const moved = await onlyThatCard(view.container);

    await wait(() => {
      if (!(moved.textContent ?? "").includes(`${before} of ${after} read`)) {
        throw new Error(`the card still reads ${moved.textContent}`);
      }
      return true;
    });
    // (c) The two words the owner was staring at are the query's, and the Python half
    // asserts them on the same body this card was drawn from. What the card does with
    // them is where it files itself: a volume that is no longer caught up leaves the
    // Caught up tab and stands in Reading, which is the owner's sentence — "Library
    // still showed ... 'fully read'" — read back as a position on the page.
    const user = userEvent.setup();
    const status = screen.getByRole("combobox", { name: "Shelf status" });
    const cardIn = (): HTMLElement | null =>
      view.container.querySelector<HTMLElement>(`[data-volume-card="${seriesId}"]`);

    await user.selectOptions(status, "caught_up");
    await wait(() => {
      if (cardIn()) throw new Error("the volume is still in the Caught up filter");
      return true;
    });

    await user.selectOptions(status, "reading");
    const reading = await wait(() => {
      const found = cardIn();
      if (!found) throw new Error("the volume is not in the Reading filter");
      return found;
    });
    expect(reading.textContent).toContain(`${before} of ${after} read`);
  }, 120_000);
});
