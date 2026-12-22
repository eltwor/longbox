/**
 * D85, on the page: a character's volume rows draw the same covers the Library's cards
 * do.
 *
 * A group takes its picture from the series' catalogue row, and only 151 of the 9,735
 * catalogue rows carry one — so Bruce Wayne's page drew 5 covers and 91 monograms for
 * series the Library illustrates. The chain is now the Library's, in the Library's
 * order: the owner's pasted cover, the catalogue's, the first fetched issue's. This
 * file counts what the real page actually draws: one image per covered row, and a
 * monogram only where no source has a picture.
 *
 * Nothing is stubbed. The mount is the real `LibraryPage` on `#/characters/<id>`, every
 * request goes to the uvicorn the API half of the milestone started, and the token
 * stands in for the cookie a browser would send (M27).
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { coverSrc as proxiedCover } from "./lib/covers";
import { at, requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const characterId = Number(process.env.LONGBOX_TEST_CHARACTER ?? "0");
//: The shelf scope's rows, how many of them have a picture, and the one row whose
//: picture can only come from its first fetched issue.
const groups = Number(process.env.LONGBOX_TEST_GROUPS ?? "0");
const covered = Number(process.env.LONGBOX_TEST_COVERED ?? "0");
const series = process.env.LONGBOX_TEST_SERIES ?? "";
const cover = process.env.LONGBOX_TEST_COVER ?? "";

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("D85: a character page's volume rows use the Library's cover chain", () => {
  it("draws a picture wherever any source has one, and a monogram only otherwise", async () => {
    expect(characterId).toBeGreaterThan(0);
    expect(groups).toBeGreaterThan(0);
    expect(covered).toBeGreaterThan(0);
    expect(cover).not.toBe("");

    at(`#/characters/${characterId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="character"]',
      );
      if (!found) throw new Error("the character page is still loading");
      return found;
    });

    const rows = await wait(() => {
      const found = Array.from(
        panel.querySelectorAll<HTMLElement>("[data-volume-group]"),
      );
      if (found.length === 0) throw new Error("the volume rows never rendered");
      return found;
    });
    expect(rows).toHaveLength(groups);

    // One image per covered row — the count is what the fix moved from 5 to 92.
    const drawn = rows.filter((row) => row.querySelector("img[data-fade-image]"));
    expect(drawn).toHaveLength(covered);
    // And every row with no source keeps pattern 11's monogram, not a broken picture.
    for (const row of rows) {
      if (row.querySelector("img[data-fade-image]")) continue;
      const monogram = row.querySelector<HTMLElement>("[aria-hidden]");
      expect(monogram).not.toBeNull();
      expect((monogram?.textContent ?? "").trim().length).toBeGreaterThan(0);
    }

    // The row whose picture can only come from its first fetched issue: the exact URL
    // the Library card shows for that series.
    const named = panel.querySelector<HTMLElement>(`[data-volume-group="${series}"]`);
    expect(named).not.toBeNull();
    const image = named!.querySelector<HTMLImageElement>("img[data-fade-image]");
    expect(image).not.toBeNull();
    expect(image!.getAttribute("src")).toBe(proxiedCover(cover));
  });
});
