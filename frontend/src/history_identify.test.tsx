import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { monthTitle } from "./lib/history";
import { requireEnv } from "./testUtils";

/**
 * D24, the page half: a read that ComicVine can name shows its number and its day.
 *
 * The driver makes two of them — one the volume crosswalk can place (so the row is
 * named after its series) and one from a volume nobody collects (so the row is named
 * after the volume) — gives each its own ComicVine page through a recorded
 * transport, and hands this file the names, numbers and days. Nothing here is
 * stubbed: the rows, the chips and the hover text all come from the API the reader
 * uses.
 *
 * Every lookup starts again from the panel. The page re-renders as its state lands,
 * and a node held across an await is a node that may have been replaced.
 *
 * What would fail if the fix regressed: a chip would read `#` with no number, and the
 * row would be labelled "Unknown series" instead of the series or volume it came from.
 */

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const month = process.env.LONGBOX_TEST_MONTH ?? "";
const group = process.env.LONGBOX_TEST_GROUP ?? "";
const number = process.env.LONGBOX_TEST_NUMBER ?? "";
const readTitle = process.env.LONGBOX_TEST_READ_TITLE ?? "";
const issueId = process.env.LONGBOX_TEST_ISSUE ?? "";
const volumeGroup = process.env.LONGBOX_TEST_VOLUME_GROUP ?? "";
const volumeNumber = process.env.LONGBOX_TEST_VOLUME_NUMBER ?? "";
const volumeReadTitle = process.env.LONGBOX_TEST_VOLUME_READ_TITLE ?? "";
const volumeIssueId = process.env.LONGBOX_TEST_VOLUME_ISSUE ?? "";

function wait<T>(callback: () => T) {
  return waitFor(callback, { timeout: 20_000 });
}

function element(root: ParentNode, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`no element for ${selector}`);
  return found;
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  // M27's gate is live: jsdom has no cookie jar, so the token travels the way a
  // browser's cookie would.
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("reads in series nobody listed in GCD (D24)", () => {
  it("shows each number and the day it was read, in its own named row", async () => {
    const user = userEvent.setup();
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await user.click(screen.getByRole("link", { name: "History" }));
    const panel = await wait(() =>
      element(view.container, '[data-view-panel="history"]'),
    );

    const title = monthTitle(month);
    const accordion = () => {
      const found = Array.from(
        panel.querySelectorAll<HTMLElement>('[data-component="MonthAccordion"]'),
      ).find((section) => section.querySelector("h2")?.textContent === title);
      if (!found) throw new Error(`no ${title} accordion`);
      return found;
    };
    const findRow = (label: string) => {
      const found = Array.from(
        accordion().querySelectorAll<HTMLElement>("[data-history-group]"),
      ).find((item) => item.getAttribute("data-history-label") === label);
      if (!found) throw new Error(`no row labelled ${label}`);
      return found;
    };

    // Open the fixture's month explicitly. The default-newest-month pin lives in
    // history.test.tsx; this spec must not depend on the stale data's ordering.
    const monthButton = await wait(() => element(accordion(), "button[aria-expanded]"));
    if (monthButton.getAttribute("aria-expanded") !== "true") {
      await user.click(monthButton);
    }
    await wait(() => {
      const button = element(accordion(), "button[aria-expanded]");
      if (button.getAttribute("aria-expanded") !== "true") {
        throw new Error("the month is still closed");
      }
      return button;
    });
    // The chevron, by its own label: the row also carries the "read via" menu
    // trigger, which is a button with `aria-expanded` too and must not be clicked.
    const chevron = (label: string) => {
      const row = findRow(label);
      return (
        row.querySelector<HTMLElement>('button[aria-label^="Expand"]') ??
        row.querySelector<HTMLElement>('button[aria-label^="Collapse"]')
      );
    };
    const openRow = async (label: string) => {
      await waitFor(
        async () => {
          const button = chevron(label);
          if (!button) throw new Error(`${label} has no chevron`);
          if (button.getAttribute("aria-label")?.startsWith("Collapse")) return;
          await user.click(button);
          throw new Error(`${label} is still closed`);
        },
        { timeout: 20_000 },
      );
    };

    // --- the rows are named, never "Unknown series" ------------------------
    expect((await wait(() => findRow(group))).textContent).toContain(group);
    expect((await wait(() => findRow(volumeGroup))).textContent).toContain(volumeGroup);
    expect(accordion().textContent).not.toContain("Unknown series");

    // --- each chip: its number, and the day on hover -----------------------
    const chip = (label: string, issue: string) =>
      wait(() => element(findRow(label), `[data-history-issue="${issue}"]`));

    await openRow(group);
    const pill = await chip(group, issueId);
    expect(pill.textContent).toBe(`#${number}`);
    expect(pill.getAttribute("title")).toBe(readTitle);

    await openRow(volumeGroup);
    const volumePill = await chip(volumeGroup, volumeIssueId);
    expect(volumePill.textContent).toBe(`#${volumeNumber}`);
    expect(volumePill.getAttribute("title")).toBe(volumeReadTitle);
  }, 240_000);
});
