/**
 * D88, on the page: the deep fetch's issue picker.
 *
 * The owner's case is a 400-issue volume where only a ten-issue stretch will ever be
 * read. So the menu's Deep fetch item opens a picker instead of spending the whole
 * queue: the volume's unfetched issues, ticked by default, narrowed by unticking or
 * by a "#6 to #7" band, and then one pass over exactly what is left ticked.
 *
 * Everything here is the real page against a real server: the mount, the routes and
 * the POST are the API's own, and only the ComicVine pages behind it are replayed.
 * The Python half (`tests/test_volume_pages.py`) starts the server, holds the session
 * cookie for the mutating call and asserts the markers the pass left in the database.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { rangePicked } from "./lib/volume";
import { at, requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const volumeId = Number(process.env.LONGBOX_TEST_PICKER_VOLUME ?? "0");
const unfetched = Number(process.env.LONGBOX_TEST_PICKER_UNFETCHED ?? "0");
//: D118: every row the page lists — the whole run — of which `unfetched` can be ticked.
const rows = Number(process.env.LONGBOX_TEST_PICKER_ROWS ?? "0");
const rangeFrom = process.env.LONGBOX_TEST_PICKER_FROM ?? "";
const rangeTo = process.env.LONGBOX_TEST_PICKER_TO ?? "";
const chosenIds: number[] = JSON.parse(
  process.env.LONGBOX_TEST_PICKER_IDS ?? "[]",
);

const realFetch = globalThis.fetch.bind(globalThis);

function element(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`no element matching ${selector}`);
  return found;
}

function listed(picker: HTMLElement): HTMLElement[] {
  return Array.from(picker.querySelectorAll<HTMLElement>("[data-deep-row]"));
}

function boxes(picker: HTMLElement): HTMLInputElement[] {
  return Array.from(picker.querySelectorAll<HTMLInputElement>("[data-deep-pick]"));
}

function ticked(picker: HTMLElement): number[] {
  return boxes(picker)
    .filter((box) => box.checked)
    .map((box) => Number(box.getAttribute("data-deep-pick")));
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  Element.prototype.scrollIntoView = () => undefined;
});

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
  setSessionToken("");
});

describe("D88: the picker's range", () => {
  const issues = [
    { cv_issue_id: 1, number: "1" },
    { cv_issue_id: 2, number: "2" },
    { cv_issue_id: 3, number: "23.1" },
    { cv_issue_id: 4, number: "100" },
    { cv_issue_id: 5, number: "616a" },
  ];

  it("reads a closed band the volume's own way", () => {
    // Closed at both ends, and decimals count: #2 to #23.1 is two issues.
    expect(rangePicked(issues, "2", "3")).toEqual([2]);
    expect(rangePicked(issues, "2", "23.1")).toEqual([2, 3]);
    // The ends may arrive in either order, and "#" is what a reader types.
    expect(rangePicked(issues, "#100", "23.1")).toEqual([3, 4]);
  });

  it("selects nothing rather than everything when an end is unreadable", () => {
    // A band from 616a has no meaning this file can invent, so it names the ends.
    expect(rangePicked(issues, "616a", "616a")).toEqual([5]);
    // A blank or half-typed end queues nothing: no accidental whole volume.
    expect(rangePicked(issues, "", "100")).toEqual([]);
    expect(rangePicked(issues, "2", "")).toEqual([]);
  });
});

describe("D88: the picker against the real API", () => {
  it("opens on everything unfetched, narrows by a range, and fetches only that", async () => {
    const user = userEvent.setup();
    at(`#/volumes/${volumeId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const panel = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="volume"]',
      );
      if (!found || found.getAttribute("data-fetched") !== "true") {
        throw new Error("the volume page is still loading");
      }
      return found;
    });

    // The item is still the menu's, and it now opens the picker.
    await user.click(screen.getByRole("button", { name: "Volume actions" }));
    const deepFetch = await wait(() => {
      const items = Array.from(
        document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      );
      const found = items.find(
        (item) => item.querySelector("[data-menu-label]")?.textContent === "Deep fetch",
      );
      if (!found) throw new Error("the menu has no Deep fetch item");
      return found;
    });
    await user.click(deepFetch);

    const picker = await wait(() => element(panel, "[data-deep-picker]"));
    // D118: the picker lists the whole run — the same rows the page draws — and only
    // the ones a pass can act on are tickable. The rest are shown as a fact: a page on
    // file, or an issue ComicVine holds no id for.
    expect(listed(picker)).toHaveLength(rows);
    expect(boxes(picker)).toHaveLength(unfetched);
    expect(ticked(picker)).toHaveLength(unfetched);
    expect(element(picker, "[data-pick-count]").textContent).toBe(
      `${unfetched} of ${unfetched} chosen`,
    );

    // Cleared, the pass has nothing to do and says so by refusing the click.
    await user.click(element(picker, "[data-deep-pick-none]"));
    expect(ticked(picker)).toHaveLength(0);
    expect(
      (element(picker, "[data-deep-fetch-picked]") as HTMLButtonElement).disabled,
    ).toBe(true);

    // The band is the narrowing: two issues out of ten.
    await user.type(element(picker, "[data-deep-range-from]"), rangeFrom);
    await user.type(element(picker, "[data-deep-range-to]"), rangeTo);
    await user.click(element(picker, "[data-deep-range-pick]"));
    expect(ticked(picker).sort()).toEqual([...chosenIds].sort());
    expect(element(picker, "[data-pick-count]").textContent).toBe(
      `2 of ${unfetched} chosen`,
    );

    const button = element(picker, "[data-deep-fetch-picked]");
    expect(button.textContent).toBe("Fetch 2 issues");
    await user.click(button);

    // One pass over exactly those two, reported, and the picker closes on the result.
    await wait(() => {
      const toast = element(view.container, '[data-toast="success"]');
      if (toast.textContent !== "Fetched details for 2 issues")
        throw new Error(`the toast says ${toast.textContent}`);
    });
    await wait(() => {
      if (panel.querySelector("[data-deep-picker]"))
        throw new Error("the picker is still open after its pass");
    });
  }, 180_000);
});
