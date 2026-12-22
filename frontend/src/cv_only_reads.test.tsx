/**
 * D13, on the page: the History panel lists a read on a ComicVine-only issue.
 *
 * The issue the test names (canonical 64367, "Wizard Exclusive Preview" #0) has no
 * GCD twin, so it has no crosswalk row — and the History query used to be joined
 * through the crosswalk. The month was therefore missing a read the database held,
 * and the header counted 793 against 794 read marks.
 *
 * Everything below is the real page against the real API: no fetch stub, no
 * fixture payload. The token stands in for the cookie a browser would send (M27).
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { requireEnv } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const month = process.env.LONGBOX_TEST_CV_MONTH ?? "";
const label = process.env.LONGBOX_TEST_CV_LABEL ?? "";
const number = process.env.LONGBOX_TEST_CV_ISSUE ?? "";
const readOn = process.env.LONGBOX_TEST_CV_READ_ON ?? "";

const realFetch = globalThis.fetch.bind(globalThis);

function wait<T>(callback: () => T) {
  return waitFor(callback, { timeout: 15_000 });
}

/** "2026-09-27" as the pill prints it: "Read 27 September 2026". */
function expectedTitle(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!match) throw new Error(`not a date: ${iso}`);
  const date = new Date(
    Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])),
  );
  const day = new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  }).format(date);
  return `Read ${day}`;
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("History against the real API", () => {
  it("lists a read on a ComicVine-only issue", async () => {
    const user = userEvent.setup();
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await user.click(screen.getByRole("link", { name: "History" }));
    const panel = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="history"]',
      );
      if (!found) throw new Error("the History panel did not render");
      return found;
    });

    // The header counts every read mark, which is what the panel below lists.
    const total = (await (await realFetch(`${apiBase}/history/months`, {
      headers: { "X-Longbox-Token": token! },
    })).json()) as { total_issues: number };
    // D57a: the total lives in the figure strip now — the page's counts row is gone,
    // and the first figure is labelled *all time* because it includes this CV-only
    // mark that no shelf volume contains.
    const readFigure = await wait(() => {
      const found = panel.querySelector<HTMLElement>('[data-figure="Read"]');
      if (!found) throw new Error("the History strip has no Read figure");
      return found;
    });
    expect(readFigure.querySelector("p")?.textContent).toBe(
      total.total_issues.toLocaleString("en-GB"),
    );

    // Open the month the CV-only read sits in. The newest month is open already,
    // so open this one by its name rather than by index.
    const monthName = new Intl.DateTimeFormat("en-GB", {
      month: "long",
      year: "numeric",
      timeZone: "UTC",
    }).format(new Date(`${month}-01T00:00:00Z`));
    const accordion = await wait(() => {
      const found = Array.from(
        panel.querySelectorAll<HTMLElement>('[data-component="MonthAccordion"]'),
      ).find((section) => section.textContent?.includes(monthName));
      if (!found) throw new Error(`no ${monthName} accordion`);
      return found;
    });
    const header = accordion.querySelector<HTMLElement>("button[aria-expanded]")!;
    if (header.getAttribute("aria-expanded") !== "true") {
      await user.click(header);
      await wait(() =>
        expect(header.getAttribute("aria-expanded")).toBe("true"),
      );
    }

    // The group row for the book that holds it, then the issue's own pill.
    const row = await wait(() => {
      const found = Array.from(
        accordion.querySelectorAll<HTMLElement>("[data-history-group]"),
      ).find((element) => element.getAttribute("data-history-label") === label);
      if (!found) throw new Error(`no group row for ${label}`);
      return found;
    });
    const chevron = row.querySelector<HTMLElement>('button[aria-label^="Expand"]');
    if (chevron) await user.click(chevron);

    const chips = await wait(() => {
      const found = row.querySelectorAll<HTMLElement>("[data-history-issue]");
      if (found.length === 0) throw new Error("the group shows no issues");
      return Array.from(found);
    });
    const chip = chips.find((element) => element.textContent === `#${number}`);
    expect(chip, `no #${number} pill under ${label}`).toBeTruthy();
    // The read date is on the pill's hover, not in a column.
    expect(chip!.getAttribute("title")).toBe(expectedTitle(readOn));

    // Still the pill list, never a per-issue table.
    expect(panel.querySelectorAll("table")).toHaveLength(0);
  }, 120_000);
});
