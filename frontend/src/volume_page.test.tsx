import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, fetchVolumePage, setApiBaseUrl, setSessionToken } from "./api";
import type { FetchJobState, VolumePageIssue } from "./api";
import { heroTitleFor } from "./components/ui/kit";
import { LibraryPage } from "./LibraryPage";
import { PREFETCH_REST_MS } from "./lib/prefetch";
import { VolumeJob } from "./components/ui/VolumeJob";
import { type RecordedCall as Recorded, at, recordFetch, recorded, requireEnv, stopRecording, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const batmanId = Number(process.env.LONGBOX_TEST_BATMAN ?? "0");
const batmanName = process.env.LONGBOX_TEST_BATMAN_NAME ?? "";
const batmanIssues = Number(process.env.LONGBOX_TEST_BATMAN_ISSUES ?? "0");
const batmanReads = Number(process.env.LONGBOX_TEST_BATMAN_READS ?? "0");
const batmanCharacters = Number(process.env.LONGBOX_TEST_BATMAN_CHARACTERS ?? "0");
const batmanEditions = Number(process.env.LONGBOX_TEST_BATMAN_EDITIONS ?? "0");
const firstUnreadRange = process.env.LONGBOX_TEST_FIRST_UNREAD_RANGE ?? "";

const smallId = Number(process.env.LONGBOX_TEST_VOLUME ?? "0");
const smallName = process.env.LONGBOX_TEST_VOLUME_NAME ?? "";
const smallSeries = Number(process.env.LONGBOX_TEST_SERIES ?? "0");
const smallIssues = Number(process.env.LONGBOX_TEST_VOLUME_ISSUES ?? "0");
const smallReads = Number(process.env.LONGBOX_TEST_VOLUME_READS ?? "0");
const editionId = Number(process.env.LONGBOX_TEST_EDITION ?? "0");
const editionName = process.env.LONGBOX_TEST_EDITION_NAME ?? "";
const editionKind = process.env.LONGBOX_TEST_EDITION_KIND ?? "";
const editionRange = process.env.LONGBOX_TEST_EDITION_RANGE ?? "";
//: D89: Batman (1940) #2 — 57 fetched issues, so no ranges and no jump group before.
const shortId = Number(process.env.LONGBOX_TEST_SHORT ?? "0");

//: D208: the synthetic run — seven rows, six of them with a canonical issue, and
//: one fetched issue with no canonical row at all (the null-checkbox pin's fixture).
const d208Volume = Number(process.env.LONGBOX_TEST_D208_VOLUME ?? "0");

const d208Name = process.env.LONGBOX_TEST_D208_NAME ?? "";

const d208Issues = Number(process.env.LONGBOX_TEST_D208_ISSUES ?? "0");

const d208Selectable = Number(process.env.LONGBOX_TEST_D208_SELECTABLE ?? "0");

const d208NullCvIssue = Number(process.env.LONGBOX_TEST_D208_NULL_CV_ISSUE ?? "0");

//: D209: the synthetic unpaired volumes whose matcher verdict is zero candidates —
//: the pairing modal's by-id row. One is paired by id, the other takes the 404 refusal.
const d209Volume = Number(process.env.LONGBOX_TEST_D209_VOLUME ?? "0");

const d209Name = process.env.LONGBOX_TEST_D209_NAME ?? "";

const d209RefusalVolume = Number(process.env.LONGBOX_TEST_D209_REFUSAL_VOLUME ?? "0");

const d209RefusalName = process.env.LONGBOX_TEST_D209_REFUSAL_NAME ?? "";

//: A catalog series id no live crosswalk owns — outside the computed candidates.
const d209GcdId = Number(process.env.LONGBOX_TEST_D209_GCD_ID ?? "0");

//: A GCD series id nothing is stored under, so the by-id POST is a real 404.
const d209MissingId = 999_999_999;

/** D153: the canonical id nothing is stored under, so a write to it is a real 404. */
const MISSING_ISSUE = 999_999_999;

/** D163b: a phone's answer to `(min-width: 48rem)`, and the way back to the real one. */
function narrowWindow(): () => void {
  const real = window.matchMedia;
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
  return () => {
    window.matchMedia = real;
  };
}

function panel(root: HTMLElement): HTMLElement {
  const found = root.querySelector<HTMLElement>('[data-view-panel="volume"]');
  if (!found) throw new Error("the volume view did not open");
  return found;
}

/** Every read of one issue's own page, which is what a pointer warm buys (D153). */
function detailReads(): Recorded[] {
  return recorded.filter(
    (call) => call.method === "GET" && /\/issues\/\d+\/detail$/.test(call.url),
  );
}

function calls(method: string, path: string): Recorded[] {
  return recorded.filter(
    (call) => call.method === method && call.url === `${apiBase}${path}`,
  );
}

/** The cards a scroller has mounted, which is one range of a hundred. */
function cards(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>('[data-component="IssueCard"]'));
}

/**
 * D89: the scroller's own order — plain integers ascending, then every other number
 * in the order the payload sent it — so "the next unread" is the card the button
 * must land on, computed from the payload rather than from a read count.
 */
function scrollerOrder(issues: VolumePageIssue[]): VolumePageIssue[] {
  const counted = (number: string) => /^[1-9]\d*$/.test(number);
  const whole = issues
    .filter((issue) => counted(issue.number))
    .sort((left, right) => Number(left.number) - Number(right.number));
  return [...whole, ...issues.filter((issue) => !counted(issue.number))];
}

function rangeTabs(root: HTMLElement): HTMLElement[] {
  const strip = root.querySelector<HTMLElement>('[aria-label="Issue ranges"]');
  if (!strip) return [];
  return Array.from(strip.querySelectorAll<HTMLElement>('[role="tab"]'));
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  // The gate is live: every call but /health carries the session token (M27).
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  recordFetch();
  // jsdom has no scrollIntoView and no paint clock. The scroller's "reveal" needs
  // both: a frame, so the chosen range has rendered, then the call itself, which
  // is exactly the behaviour the done-check names.
  Element.prototype.scrollIntoView = vi.fn();
  window.requestAnimationFrame = ((callback: FrameRequestCallback) =>
    window.setTimeout(() => callback(0), 0)) as typeof window.requestAnimationFrame;
});

afterEach(() => {
  cleanup();
  stopRecording();
  setSessionToken("");
  vi.restoreAllMocks();
});

describe("the volume page against the real API", () => {
  /**
   * D163/D163b: DESIGN.md's credits rule — the twelve-name cap is the **section's** at every
   * width, and below `md` a group shows four rows with one "Show all N" closing it.
   *
   * jsdom applies no stylesheet, so the narrow pass is a stubbed `matchMedia` answering
   * `(min-width: 48rem)` false — the same device `covers.test.tsx` uses for the badge.
   */
  it("caps the credits at twelve across the section, four a group below md", async () => {
    const restore = narrowWindow();
    try {
      at(`#/volumes/${batmanId}`);
      const view = render(<LibraryPage data={await fetchLibrary()} />);
      const opened = await wait(() => {
        const found = panel(view.container);
        if (found.getAttribute("data-fetched") !== "true") {
          throw new Error("the volume page is still loading");
        }
        return found;
      });

      const credits = opened.querySelector<HTMLElement>("[data-credits]")!;
      expect(credits, "the volume page has no credits section").not.toBeNull();
      const headings = Array.from(credits.querySelectorAll<HTMLElement>("h2")).slice(1);
      const rows = Array.from(credits.querySelectorAll<HTMLElement>("li"));
      // Twelve names in the section, not twelve in every group.
      expect(rows.length).toBeLessThanOrEqual(12);
      for (const heading of headings) {
        const group = heading.parentElement!;
        expect(group.querySelectorAll("li").length).toBeLessThanOrEqual(4);
        // A role equal to the heading is the noise pattern 7 names.
        for (const row of Array.from(group.querySelectorAll("li"))) {
          expect(row.textContent ?? "").not.toMatch(
            new RegExp(`^${heading.textContent?.trim()}\b`),
          );
        }
      }
      // One button closes the section, wherever the reader is standing in it.
      expect(credits.querySelectorAll("[data-show-credits]")).toHaveLength(1);
    } finally {
      restore();
    }
  });

  it("caps the credits at twelve across the section wide too, with no four-row limit", async () => {
    // The wide twin: no stub, so jsdom answers `(min-width: 48rem)` true at its default
    // 1024px. The section still holds twelve names -- the cap is not a phone's rule --
    // but a group is no longer held to four, which is the only difference the width makes.
    at(`#/volumes/${batmanId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const opened = await wait(() => {
      const found = panel(view.container);
      if (found.getAttribute("data-fetched") !== "true") {
        throw new Error("the volume page is still loading");
      }
      return found;
    });

    const credits = opened.querySelector<HTMLElement>("[data-credits]")!;
    expect(credits).not.toBeNull();
    expect(credits.querySelectorAll("li").length).toBeLessThanOrEqual(12);
    expect(credits.querySelectorAll("[data-show-credits]")).toHaveLength(1);
  });

  it("renders a 716-issue volume one range at a time, and Next unread jumps to it", async () => {
    const user = userEvent.setup();
    at(`#/volumes/${batmanId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const opened = await wait(() => {
      const found = panel(view.container);
      if (found.getAttribute("data-fetched") !== "true") {
        throw new Error("the volume page is still loading");
      }
      return found;
    });

    // --- the header: one entity header, the compact meta line, an On shelf badge ---
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(batmanName);
    // D160: the compact meta line folds the year and the progress into one line and
    // keeps the full read sentence in its title; the two dates sit beside it. The
    // segmented wording itself stays pinned in lib/volume.test.ts (readSegments).
    const readLineEl = opened.querySelector<HTMLElement>("[data-read-line]")!;
    expect(readLineEl).not.toBeNull();
    expect(readLineEl.textContent).toMatch(/^\d{4} · /);
    expect(readLineEl.textContent).toContain(
      `${batmanReads} of ${batmanIssues} issues read`,
    );
    const readTitle = readLineEl.getAttribute("title") ?? "";
    expect(readTitle).toContain(`${batmanReads} of ${batmanIssues} issues read`);
    expect(readTitle).toContain("first read");
    expect(readTitle).toContain("last read");
    // The compact read line beside it states the two dates without repeating "read".
    const compactRead = readLineEl.nextElementSibling;
    expect(compactRead).not.toBeNull();
    expect(compactRead!.textContent).toMatch(/^First \d/);
    expect(compactRead!.textContent).toContain(" · Last ");
    expect(opened.querySelector("[data-on-shelf]")?.textContent).toContain("On shelf");

    // --- cards: one range of a hundred, not seven hundred and sixteen ---
    const mounted = await wait(() => {
      const found = cards(opened);
      if (found.length === 0) throw new Error("no issue cards rendered");
      return found;
    });
    expect(mounted).toHaveLength(100);
    const ranges = rangeTabs(opened);
    // D149: the eight integer ranges, then the `Other` tab that holds the three
    // numbers which are not a band of the run ("0", "616a", "1000000"). The count is
    // the same as before plus that tab, and the volume's declared 716 issues and the
    // tabs no longer disagree.
    expect(ranges).toHaveLength(Math.ceil(batmanIssues / 100) + 1);
    expect(ranges[0].getAttribute("aria-selected")).toBe("true");
    expect(ranges[ranges.length - 1].textContent).toBe("Other");
    // D57a: the last integer tab ends at the volume's true last issue. This volume
    // holds #1-#713 plus a "#0", the oddity "616a" and a "#1000000" marker — so the
    // old tail read printed a range no reader pages through, and the tab now names
    // the band's own last issue.
    expect(ranges[ranges.length - 2].textContent).toBe("701–713");
    expect(ranges.filter((tab) => /^(?:\d+)–\d{4,}$/.test(tab.textContent ?? ""))).toEqual([]);

    // --- D31's 13a, structurally: the "Issues" heading sits in the volume's own
    // toolbar row beside the filter and layout controls, the Jump group lives in
    // the scroller's heading row, the ranges get a line of their own that scrolls
    // sideways, and the rows are siblings — the tabs never sit inside the heading ---
    const sectionHeading = Array.from(opened.querySelectorAll<HTMLElement>("h2")).find(
      (heading) => heading.textContent === "Issues",
    )!;
    expect(sectionHeading).toBeTruthy();
    const toolbarRow = sectionHeading.parentElement!;
    expect(toolbarRow.className).toContain("border-b");
    expect(toolbarRow.querySelector("select[data-issue-filters]")).not.toBeNull();
    expect(toolbarRow.querySelector('[aria-label="Issue layout"]')).not.toBeNull();
    const headingRow = opened.querySelector<HTMLElement>("[data-scroller-heading]")!;
    // The scroller's heading row no longer owns the h2; it holds the Jump group.
    expect(headingRow.querySelector("h2")).toBeNull();
    const jump = headingRow.querySelector<HTMLElement>("[data-scroller-jump]")!;
    expect(jump.querySelector('[aria-label="Jump to issue number"]')).not.toBeNull();
    // D149: the Mobile density toolbar — one wrapper holds the heading row and the
    // range line, the `#` field has a phone-sized icon that opens it, and the three
    // run controls are all buttons with accessible names rather than words.
    expect(opened.querySelector("[data-issue-toolbar]")).not.toBeNull();
    expect(jump.querySelector("[data-jump-open]")).not.toBeNull();
    for (const name of ["First", "Next unread", "Latest"]) {
      expect(screen.getByRole("button", { name })).not.toBeNull();
    }
    const rangesLine = opened.querySelector<HTMLElement>("[data-scroller-ranges]")!;
    expect(rangesLine.contains(headingRow)).toBe(false);
    expect(headingRow.contains(rangesLine)).toBe(false);
    expect(
      headingRow.compareDocumentPosition(rangesLine) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(rangesLine.className).toContain("overflow-x-auto");
    expect(rangesLine.querySelector('[aria-label="Issue ranges"]')).not.toBeNull();
    expect(jump.contains(rangesLine)).toBe(false);

    // --- Next unread picks the range holding it and scrolls the card in ---
    await user.click(screen.getByRole("button", { name: "Next unread" }));
    await wait(() => expect(Element.prototype.scrollIntoView).toHaveBeenCalled());
    // D62: the jump scrolls smoothly (the reduce block answers `auto` for a reader who
    // asked for no movement) and then marks the card it landed on, so the reader is not
    // left hunting for which of a hundred covers the button meant.
    expect(Element.prototype.scrollIntoView).toHaveBeenLastCalledWith({
      behavior: "smooth",
      block: "nearest",
      inline: "center",
    });
    const landed = await wait(() => {
      const found = Array.from(opened.querySelectorAll<HTMLElement>('[data-landing="held"]'));
      if (found.length !== 1) throw new Error("no landing card");
      return found[0];
    });
    // One element, on the card holding an issue, with the accent outline on it.
    expect(landed.className).toContain("outline-accent");
    expect(landed.textContent).toContain("#");
    // ... and the rings are gone a beat later: this is a landing, not a selection.
    await wait(() => expect(opened.querySelectorAll("[data-landing]").length).toBe(0));
    const selected = await wait(() => {
      const found = rangeTabs(opened).find(
        (tab) => tab.getAttribute("aria-selected") === "true",
      );
      if (!found) throw new Error("no range is selected");
      return found;
    });
    expect(selected.textContent).toBe(firstUnreadRange);

    // --- the three counts the filter options carry, over the whole volume ---
    const filterSelect = opened.querySelector<HTMLSelectElement>("select[data-issue-filters]")!;
    expect(filterSelect).not.toBeNull();
    expect(filterSelect.getAttribute("aria-label")).toBe("Filter issues");
    expect(opened.querySelector('[data-issue-filter="all"]')?.textContent).toContain(
      String(batmanIssues),
    );
    expect(opened.querySelector('[data-issue-filter="read"]')?.textContent).toContain(
      String(batmanReads),
    );
    expect(opened.querySelector('[data-issue-filter="unread"]')?.textContent).toContain(
      String(batmanIssues - batmanReads),
    );

    // --- a filter narrows what the scroller mounts ---
    // The expectation is computed from the payload under DESIGN 13a's range rule,
    // not hard-coded to the current data: bands are the integer issue numbers in
    // reading order, chunked by the range size, with non-integer numbers in an
    // `Other` tab when there is more than one chunk; only the selected band
    // mounts, and the scroller remounts on the filter key so the first band is
    // what mounts after the change.
    const payload = await fetchVolumePage(batmanId);
    const bandsFor = (issues: VolumePageIssue[]): VolumePageIssue[][] => {
      const ordered = scrollerOrder(issues);
      const counted = ordered.filter((issue) => /^[1-9]\d*$/.test(issue.number));
      const outliers = ordered.filter((issue) => !/^[1-9]\d*$/.test(issue.number));
      const chunks: VolumePageIssue[][] = [];
      for (let index = 0; index < counted.length; index += 100) {
        chunks.push(counted.slice(index, index + 100));
      }
      if (outliers.length > 0 && chunks.length > 1) chunks.push(outliers);
      return chunks.length > 0 ? chunks : [ordered];
    };
    const allBands = bandsFor(payload.issues);
    const readIssues = payload.issues.filter((issue) => issue.read);
    const readBands = bandsFor(readIssues);
    const allMounted = allBands.length > 1 ? allBands[0].length : payload.issues.length;
    const readMounted = readBands.length > 1 ? readBands[0].length : readIssues.length;
    // All-versus-read narrowing: the read set is a proper subset, so it bands no
    // wider and mounts no more cards than the unfiltered volume.
    expect(readIssues.length).toBeLessThan(payload.issues.length);
    expect(readBands.length).toBeLessThanOrEqual(allBands.length);
    expect(readMounted).toBeLessThanOrEqual(allMounted);
    await user.selectOptions(filterSelect, "read");
    await wait(() => expect(cards(opened).length).toBe(readMounted));
    // The filtered range tabs are exactly the filtered bands; a single band
    // renders no tab row at all (DESIGN 13a: ranges only above one chunk).
    await wait(() =>
      expect(rangeTabs(opened)).toHaveLength(readBands.length > 1 ? readBands.length : 0),
    );
    // D170: the range caption counts the mounted band's own read state; with one
    // band there is no caption.
    const captionBand = readBands.length > 1 ? readBands[0] : readIssues;
    const expectedCaption = `${captionBand.filter((issue) => issue.read).length}/${captionBand.length} ${captionBand.length === 1 ? "issue" : "issues"} read in this range`;
    await wait(() =>
      expect(opened.querySelector("[data-range-caption]")?.textContent ?? "").toBe(
        readBands.length > 1 ? expectedCaption : "",
      ),
    );
    // The counts live on the option labels now; the old separate count element is gone.
    expect(opened.querySelector("[data-issue-count]")).toBeNull();
    expect(opened.querySelector('[data-issue-filter="read"]')?.textContent).toBe(
      `Read (${batmanReads.toLocaleString("en-GB")})`,
    );

    // --- table mode: five columns, fifty rows, paginated ---
    // D208 amends pattern 10's five-column rule: the slim leading select column
    // adds a sixth, narrow header cell carrying the page checkbox.
    await user.selectOptions(filterSelect, "all");
    const layoutGroup = opened.querySelector<HTMLElement>('[aria-label="Issue layout"]')!;
    expect(layoutGroup.getAttribute("role")).toBe("group");
    const tableButton = layoutGroup.querySelector<HTMLElement>('button[aria-label="Table"]')!;
    expect(tableButton.getAttribute("aria-pressed")).toBe("false");
    await user.click(tableButton);
    const rows = await wait(() => {
      const found = Array.from(opened.querySelectorAll<HTMLElement>("[data-issue-row]"));
      if (found.length === 0) throw new Error("the table never filled");
      return found;
    });
    expect(rows).toHaveLength(50);
    expect(opened.querySelectorAll("thead th")).toHaveLength(6);
    expect(opened.querySelector("thead [data-select-page]")).not.toBeNull();
    expect(opened.textContent).toContain("page 1 of");
    await user.click(
      Array.from(opened.querySelectorAll<HTMLElement>("button")).find(
        (button) => button.textContent === "Next",
      )!,
    );
    await wait(() =>
      expect(opened.textContent).toContain("page 2 of"),
    );

    // --- the sections below, from the same payload ---
    expect(opened.textContent).toContain("Collected in");
    expect(opened.textContent).toContain(
      `${batmanEditions.toLocaleString("en-GB")} editions collect some of these issues`,
    );
    expect(screen.getByText(`Show all ${batmanCharacters.toLocaleString("en-GB")}`)).toBeTruthy();
    expect(opened.textContent).toContain("Creators");
    // Twelve chips, and no more, until the affordance is used (pattern 8).
    expect(
      opened.querySelectorAll("[data-character-chip]").length,
    ).toBe(12);
    await user.click(opened.querySelector<HTMLElement>("[data-show-characters]")!);
    expect(opened.querySelectorAll("[data-character-chip]").length).toBe(
      batmanCharacters,
    );

    // This half of the run only reads: no write reached the server.
    expect(recorded.filter((call) => call.method !== "GET")).toHaveLength(0);

    console.log(`REQUESTS ${JSON.stringify(recorded.map((call) => `${call.method} ${call.url.replace(apiBase ?? "", "")}`))}`);
  }, 240_000);

  it("still offers the jump controls on a fifty-seven issue volume (D89)", async () => {
    // D4's volume page, small enough to fit one row: the case where the Jump group
    // used to be tied to the range tabs and therefore vanished.
    const user = userEvent.setup();
    const payload = await fetchVolumePage(shortId);
    const ordered = scrollerOrder(payload.issues);
    const nextUnread = ordered.find((issue) => !issue.read);
    at(`#/volumes/${shortId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const opened = await wait(() => {
      const found = panel(view.container);
      if (found.getAttribute("data-fetched") !== "true") {
        throw new Error("the volume page is still loading");
      }
      return found;
    });

    // --- fifty-seven cards, all of them mounted: no ranges, so no tabs ---------
    const mounted = await wait(() => {
      const found = cards(opened);
      if (found.length === 0) throw new Error("no issue cards rendered");
      return found;
    });
    expect(mounted).toHaveLength(payload.issues.length);
    expect(mounted.length).toBeLessThanOrEqual(100);
    expect(rangeTabs(opened)).toHaveLength(0);

    // --- the Jump group is on the heading row anyway --------------------------
    const headingRow = opened.querySelector<HTMLElement>("[data-scroller-heading]");
    expect(headingRow).not.toBeNull();
    const jump = headingRow!.querySelector<HTMLElement>("[data-scroller-jump]");
    expect(jump).not.toBeNull();
    expect(jump!.querySelector('[aria-label="Jump to issue number"]')).not.toBeNull();
    // D113: First and Latest became icon buttons; their names are still the words,
    // and "Go" and "Next unread" are still text.
    for (const name of ["Go", "First", "Next unread", "Latest"]) {
      expect(
        jump!.querySelector(`[aria-label="${name}"]`) ??
          Array.from(jump!.querySelectorAll("button")).find(
            (found) => found.textContent === name,
          ),
        `${name} is missing from the jump group`,
      ).toBeTruthy();
    }
    for (const name of ["First", "Latest"]) {
      const icon = jump!.querySelector<HTMLElement>(`[aria-label="${name}"]`)!;
      // Icon-only: no text, the button's own square shape, and the word on hover.
      expect(icon.textContent?.trim()).toBe("");
      expect(icon.className).toContain("h-9");
      expect(icon.className).toContain("w-9");
      expect(icon.getAttribute("title")).toBeTruthy();
      expect(icon.querySelector("svg")).not.toBeNull();
    }
    // The one that is not an icon: "Next unread" still says what it does.
    expect(
      Array.from(jump!.querySelectorAll("button")).some(
        (found) => found.textContent === "Next unread",
      ),
    ).toBe(true);

    // --- Next unread lands the D62 ring, whether or not one is left -----------
    await user.click(screen.getByRole("button", { name: "Next unread" }));
    if (!nextUnread) {
      // A fully read volume disables the button rather than doing nothing.
      expect(screen.getByRole("button", { name: "Next unread" })).toHaveProperty(
        "disabled",
        true,
      );
      return;
    }
    await wait(() => expect(Element.prototype.scrollIntoView).toHaveBeenCalled());
    expect(Element.prototype.scrollIntoView).toHaveBeenLastCalledWith({
      behavior: "smooth",
      block: "nearest",
      inline: "center",
    });
    const landed = await wait(() => {
      const found = Array.from(opened.querySelectorAll<HTMLElement>('[data-landing="held"]'));
      if (found.length !== 1) throw new Error("no landing card");
      return found[0];
    });
    expect(landed.textContent).toContain(`#${nextUnread.number}`);
    expect(landed.className).toContain("outline-accent");

    console.log(`REQUESTS ${JSON.stringify(recorded.map((call) => `${call.method} ${call.url.replace(apiBase ?? "", "")}`))}`);
  }, 240_000);

  it("D113: icons in the action row, no issue search, a full title, a menu on screen", async () => {
    const user = userEvent.setup();
    at(`#/volumes/${smallId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const opened = await wait(() => {
      const found = panel(view.container);
      if (!found.textContent?.includes(smallName)) {
        throw new Error("the volume page is still loading");
      }
      return found;
    });

    // --- (d) the two long actions are icon buttons with their words kept ------
    const reading = opened.querySelector<HTMLElement>("[data-reading-toggle]")!;
    const markAll = opened.querySelector<HTMLElement>("[data-mark-all-toggle]")!;
    for (const [button, name] of [
      [reading, "Reading"],
      [markAll, "Mark all read"],
    ] as const) {
      expect(button.getAttribute("aria-label")).toBe(name);
      expect(button.getAttribute("title")).toBe(name);
      expect(button.textContent?.trim()).toBe("");
      expect(button.className).toContain("h-9");
      expect(button.className).toContain("w-9");
      expect(button.querySelector("svg")).not.toBeNull();
    }
    // --- D199: and the first screen of them is asked for first --------------
    const scrollerCovers = Array.from(
      opened.querySelectorAll<HTMLElement>('[data-component="IssueCard"] img[data-fade-image]'),
    );
    const firstScreen = scrollerCovers.filter(
      (cover) => cover.getAttribute("fetchpriority") === "high",
    );
    expect(scrollerCovers.length).toBeGreaterThan(10);
    expect(firstScreen.length).toBe(8);

    // --- D197: the page's covers are asked for at once, not on scroll -------
    // One range of a hundred is what the scroller mounts, so the set is bounded:
    // measured on /volumes/796, lazy fetched 20 of the 113 mounted covers and left
    // the rest to arrive under the reader's finger.
    const cover = cards(opened)[0].querySelector<HTMLElement>("[data-fade-image]");
    expect(cover, "the first card has no cover to pin").not.toBeNull();
    expect(cover!.getAttribute("loading")).toBe("eager");

    // The star on the cover is the same shape, so the row reads as one family.
    expect(
      opened.querySelector<HTMLElement>("[data-favourite-toggle]")?.className,
    ).toContain("h-9");

    // --- (e) the issue search is gone; Jump to # is the way in ---------------
    expect(opened.querySelector('[aria-label="Search issues"]')).toBeNull();
    expect(opened.querySelector('input[type="search"]')).toBeNull();
    if (smallIssues > 6) {
      expect(
        opened.querySelector('[aria-label="Jump to issue number"]'),
      ).not.toBeNull();
    }
    // The chips stay: they are a state filter, not a search.
    expect(opened.querySelector('[data-issue-filter="all"]')).not.toBeNull();

    // --- (g) the whole title, at the size the column can hold ----------------
    const heading = opened.querySelector<HTMLElement>(
      '[data-component="EntityHeader"] h1',
    )!;
    expect(heading.textContent).toBe(smallName);
    expect(heading.className).not.toContain("line-clamp");
    expect(heading.className).toBe(heroTitleFor(smallName, false));
    // ... and the role steps down below 48rem of the column instead of clipping.
    expect(heroTitleFor(smallName, false)).toContain("@min-[48rem]:text-");
    expect(screen.getByRole("heading", { level: 1 }).getAttribute("title")).toBe(smallName);

    // --- (c) the menu portals to document.body as a fixed popover ---------------
    // A phone-width window with the action row wrapped: the ⋯ is the first thing on
    // its line, which is the shape that pushed the old inline panel off the left
    // edge. The current contract is a fixed popover portalled to document.body and
    // placed from the trigger's rect; the placement arithmetic itself stays pinned
    // in overflow_placement.test.ts and actions_menu.test.tsx.
    const narrow = 360;
    const wide = window.innerWidth;
    Object.defineProperty(window, "innerWidth", { configurable: true, value: narrow });
    try {
      const trigger = screen.getByRole("button", { name: "Volume actions" });
      await user.click(trigger);
      const panel = await wait(() => {
        const found = document.querySelector<HTMLElement>('[role="menu"]');
        if (!found) throw new Error("the menu never opened");
        return found;
      });
      // Portalled: the panel is not inside the volume panel, and it is position:
      // fixed with the popover layout (jsdom has no matchMedia, so the desktop
      // form renders rather than the bottom sheet).
      expect(opened.contains(panel)).toBe(false);
      expect(panel.getAttribute("data-layout")).toBe("popover");
      expect(panel.style.position).toBe("fixed");
      expect(panel.getAttribute("aria-label")).toBe("Volume actions");
      // The menu is closed with the trigger, never by pressing an item: an item is an
      // action, and this test reads.
      await user.click(trigger);
      await wait(() => expect(document.querySelector('[role="menu"]')).toBeNull());
      await user.click(trigger);
      const again = await wait(() => {
        const found = document.querySelector<HTMLElement>('[role="menu"]');
        if (!found) throw new Error("the menu never reopened");
        return found;
      });
      expect(again.getAttribute("data-layout")).toBe("popover");
      expect(again.style.position).toBe("fixed");
      expect(opened.contains(again)).toBe(false);
    } finally {
      Object.defineProperty(window, "innerWidth", { configurable: true, value: wide });
      vi.restoreAllMocks();
    }

    console.log(`REQUESTS ${JSON.stringify(recorded.map((call) => `${call.method} ${call.url.replace(apiBase ?? "", "")}`))}`);
  }, 240_000);

  it("writes the five things the action row and the sections offer", async () => {
    const user = userEvent.setup();
    at(`#/volumes/${smallId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const opened = await wait(() => {
      const found = panel(view.container);
      if (!found.textContent?.includes(smallName)) {
        throw new Error("the volume page is still loading");
      }
      return found;
    });

    // --- the action row is two buttons and the overflow menu, nothing else ---
    const actions = opened.querySelector<HTMLElement>(
      '[data-component="EntityHeader"] [data-header-meta-row] .flex-wrap',
    )!;
    expect(actions.querySelectorAll("button")).toHaveLength(3);
    expect(actions.querySelector('[data-reading-toggle]')).not.toBeNull();
    expect(actions.querySelector('[data-mark-all-toggle]')).not.toBeNull();
    expect(actions.querySelector('[aria-haspopup="menu"]')).not.toBeNull();

    // --- Reading ----------------------------------------------------------
    const reading = actions.querySelector<HTMLElement>("[data-reading-toggle]")!;
    expect(reading.getAttribute("aria-pressed")).toBe("false");
    await user.click(reading);
    await wait(() => expect(reading.getAttribute("aria-pressed")).toBe("true"));
    expect(calls("PUT", `/series/${smallSeries}/reading`)).toHaveLength(1);
    await user.click(reading);
    await wait(() => expect(reading.getAttribute("aria-pressed")).toBe("false"));
    expect(calls("DELETE", `/series/${smallSeries}/reading`)).toHaveLength(1);

    // --- the star on the cover -------------------------------------------
    const star = opened.querySelector<HTMLElement>("[data-favourite-toggle]")!;
    expect(star.getAttribute("aria-pressed")).toBe("false");
    await user.click(star);
    await wait(() =>
      expect(
        opened.querySelector("[data-favourite-toggle]")?.getAttribute("aria-pressed"),
      ).toBe("true"),
    );
    expect(calls("PUT", `/series/${smallSeries}/favourite`)).toHaveLength(1);
    await user.click(opened.querySelector<HTMLElement>("[data-favourite-toggle]")!);
    await wait(() =>
      expect(
        opened.querySelector("[data-favourite-toggle]")?.getAttribute("aria-pressed"),
      ).toBe("false"),
    );

    // --- tags: the editor opens behind its toggle; the Add input's suggestions
    // are existing tags, first 8 ---
    const tagToggle = Array.from(
      opened.querySelectorAll<HTMLElement>("[data-tag-row] button"),
    ).find((button) => /^(Add tags|Edit tags)$/.test(button.textContent?.trim() ?? ""))!;
    expect(tagToggle, "the tag row has no editing toggle").toBeTruthy();
    await user.click(tagToggle);
    const tagInput = opened.querySelector<HTMLInputElement>('[aria-label="Add tag"]')!;
    expect(tagInput).not.toBeNull();
    expect(tagInput.getAttribute("list")).toBe("volume-tag-suggestions");
    expect(
      opened.querySelectorAll("#volume-tag-suggestions option").length,
    ).toBeLessThanOrEqual(8);
    await user.type(tagInput, "d4_check");
    await user.click(opened.querySelector<HTMLElement>("[data-add-tag]")!);
    const chip = await wait(() => {
      const found = opened.querySelector<HTMLElement>('[data-tag="d4_check"]');
      if (!found) throw new Error("the tag chip never appeared");
      return found;
    });
    expect(calls("PUT", `/series/${smallSeries}/tags`)).toHaveLength(1);
    expect(JSON.parse(calls("PUT", `/series/${smallSeries}/tags`)[0].body ?? "").tags).toContain(
      "d4_check",
    );
    await user.click(chip.querySelector<HTMLElement>('[aria-label="Remove d4_check"]')!);
    await wait(() => expect(opened.querySelector('[data-tag="d4_check"]')).toBeNull());
    expect(calls("PUT", `/series/${smallSeries}/tags`)).toHaveLength(2);

    // --- D113: "Set date" is absent on a finished run, and the menu can say
    // otherwise. Solo (2011) is a closed series, so this is the owner's exact
    // complaint: the control was there for a volume nothing would ever print it for.
    expect(opened.querySelector("[data-next-release-open]")).toBeNull();
    const menuTrigger = opened.querySelector<HTMLElement>('[aria-haspopup="menu"]')!;
    await user.click(menuTrigger);
    const markOngoing = await wait(() => {
      const found = Array.from(
        document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      ).find((item) => item.textContent?.includes("Mark as ongoing"));
      if (!found) throw new Error("the ongoing toggle is not in the menu");
      return found;
    });
    // The hint states where the current answer comes from.
    expect(markOngoing.textContent).toContain("as the catalogue says");
    await user.click(markOngoing);
    await wait(() =>
      expect(calls("PUT", `/series/${smallSeries}/ongoing`)).toHaveLength(1),
    );
    expect(JSON.parse(calls("PUT", `/series/${smallSeries}/ongoing`)[0].body ?? "").ongoing).toBe(
      true,
    );
    // The page re-reads its payload: the badge is the override now, and with the run
    // "still going" the date control appears where it belongs.
    await wait(() =>
      expect(
        opened.querySelector<HTMLElement>("[data-header-badges]")?.getAttribute(
          "data-ongoing",
        ),
      ).toBe("true"),
    );
    await wait(() =>
      expect(opened.querySelector("[data-next-release-open]")).not.toBeNull(),
    );
    // ... and the way back is offered while the override exists.
    await user.click(opened.querySelector<HTMLElement>('[aria-haspopup="menu"]')!);
    const clearOngoing = await wait(() => {
      const found = Array.from(
        document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      ).find((item) => item.textContent?.includes("Clear ongoing override"));
      if (!found) throw new Error("the clear item is not in the menu");
      return found;
    });
    await user.click(clearOngoing);
    await wait(() =>
      expect(calls("DELETE", `/series/${smallSeries}/ongoing`)).toHaveLength(1),
    );
    await wait(() =>
      expect(
        opened.querySelector<HTMLElement>("[data-header-badges]")?.getAttribute(
          "data-ongoing",
        ),
      ).toBe("false"),
    );
    await wait(() => expect(opened.querySelector("[data-next-release-open]")).toBeNull());

    // --- Mark all read, on the date the popover starts on -----------------
    const markAll = opened.querySelector<HTMLElement>("[data-mark-all-toggle]")!;
    await user.click(markAll);
    const dateInput = await wait(() => {
      const found = opened.querySelector<HTMLInputElement>("#mark-all-date");
      if (!found) throw new Error("the date popover never opened");
      return found;
    });
    expect(dateInput.value).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    await user.click(opened.querySelector<HTMLElement>("[data-mark-all-confirm]")!);
    await wait(() => expect(calls("POST", `/volumes/${smallId}/read-all`)).toHaveLength(1));
    expect(JSON.parse(calls("POST", `/volumes/${smallId}/read-all`)[0].body ?? "").read_at).toBe(
      dateInput.value,
    );
    await wait(() =>
      expect(opened.querySelector("[data-read-line]")?.textContent).toContain(
        `${smallIssues} of ${smallIssues} issues read`,
      ),
    );

    // --- D196: with nothing left to mark, that seat offers the way back ------
    // The owner's accident: a volume read to its last issue still offered "Mark all
    // read", and the second press marked 716 issues that were already read. The
    // control is decided by the header's own numbers, so it swaps the moment the read
    // line above says the volume is finished — not when the page remembers a click.
    const unreadAll = await wait(() => {
      const found = opened.querySelector<HTMLElement>("[data-volume-unread-all]");
      if (!found) throw new Error("a fully read volume still offers Mark all read");
      return found;
    });
    expect(opened.querySelector("[data-mark-all-toggle]")).toBeNull();
    // Same square, same icon-only shape as its neighbours (D113, D170): the words are
    // the label and the tooltip, and it opens no panel — an unread carries no date.
    expect(unreadAll.getAttribute("aria-label")).toBe("Mark all unread");
    expect(unreadAll.getAttribute("title")).toBe("Mark all unread");
    expect(unreadAll.textContent?.trim()).toBe("");
    expect(unreadAll.className).toContain("h-9");
    expect(unreadAll.className).toContain("w-9");
    expect(unreadAll.querySelector("svg")).not.toBeNull();
    expect(unreadAll.getAttribute("aria-haspopup")).toBeNull();

    const deleted = calls("DELETE", `/volumes/${smallId}/read-all`).length;
    await user.click(unreadAll);
    await wait(() =>
      expect(calls("DELETE", `/volumes/${smallId}/read-all`)).toHaveLength(
        deleted + 1,
      ),
    );
    // The route answered, not merely received: a 4xx here would show as an error
    // toast and read as "the button did nothing".
    expect(calls("DELETE", `/volumes/${smallId}/read-all`)[deleted].status).toBe(200);

    // The count is the server's, not a guess — and it is the whole volume, not the
    // marks the mark-all above happened to add. "Mark all unread" is the volume's
    // state, so it takes every mark the volume has, the ones that predated the
    // accidental click included. The suite keeps a toast for two seconds, so this
    // waits for *its* toast rather than the first success on the page.
    const unreadSaid = `Unmarked ${smallIssues} issues`;
    await wait(() => {
      const said = Array.from(
        document.querySelectorAll<HTMLElement>("[data-toast]"),
      ).map((toast) => `${toast.getAttribute("data-toast")}:${(toast.textContent ?? "").slice(0, 40)}`);
      if (!said.some((line) => line.includes(unreadSaid))) {
        throw new Error(`toasts ${said.join("|")}`);
      }
    });
    // And the seat goes back to "Mark all read" — the swap is decided by the payload,
    // so the refetched page is the thing that turns it around.
    await wait(() =>
      expect(opened.querySelector("[data-read-line]")?.textContent).toContain(
        `0 of ${smallIssues} issues read`,
      ),
    );
    await wait(() =>
      expect(opened.querySelector("[data-mark-all-toggle]")).not.toBeNull(),
    );
    expect(opened.querySelector("[data-volume-unread-all]")).toBeNull();

    // --- an edition in "Collected in", owned and then not ----------------
    const own = await wait(() => {
      const found = opened.querySelector<HTMLElement>(`[data-owned-toggle="${editionId}"]`);
      if (!found) throw new Error(`${editionName} is not in Collected in`);
      return found;
    });

    // D36: the card is a link to the book's own page, and it states the two
    // facts the owner asked for — what kind of book it is, and which run of
    // this volume it reprints.
    const card = own.closest<HTMLElement>(`[data-edition-card="${editionId}"]`);
    expect(card).not.toBeNull();
    const link = card!.querySelector<HTMLAnchorElement>("a[href]")!;
    expect(link).not.toBeNull();
    expect(link.getAttribute("href")).toBe(`#/editions?ed=${editionId}`);
    const badge = card!.querySelector<HTMLElement>("[data-kind-badge]")!;
    expect(badge).not.toBeNull();
    expect(badge.getAttribute("data-kind-badge")).toBe(editionKind);
    expect(badge.textContent?.trim()).toBe(editionKind);
    // The range, in the card's own wording, next to the badge.
    if (editionRange) {
      expect(badge.parentElement?.textContent).toContain(editionRange);
    }

    // The toggle is the card's own control, a sibling of the link: it writes and
    // the page stays put (D19's rule, held by structure rather than a stop).
    const hashBefore = window.location.hash;
    await user.click(own);
    await wait(() =>
      expect(
        opened.querySelector(`[data-owned-toggle="${editionId}"]`)?.getAttribute("data-owned"),
      ).toBe("true"),
    );
    expect(window.location.hash).toBe(hashBefore);
    expect(calls("PUT", `/editions/${editionId}/owned`)).toHaveLength(1);
    expect(calls("DELETE", `/editions/${editionId}/owned`)).toHaveLength(0);

    // --- the overflow menu holds the export among the current seven items ---
    await user.click(screen.getByRole("button", { name: "Volume actions" }));
    const items = await wait(() => {
      const found = Array.from(document.querySelectorAll<HTMLElement>('[role="menuitem"]'));
      if (found.length === 0) throw new Error("the overflow menu never opened");
      return found;
    });
    // D44: each item is its label plus a mono hint, so the pin reads the label span
    // rather than the whole button. The current Solo menu, in group order.
    const menu = (item: HTMLElement) => item.querySelector("[data-menu-label]")?.textContent;
    expect(items.map(menu)).toEqual([
      // Update group.
      "Refresh issue list from ComicVine",
      // D18: one catalogue call, for the volume whose cover and deck were never
      // fetched — the same call the discovery CLI makes fifty at a time.
      "Fetch volume details",
      // D14: one queue entry per issue of this volume, fetched through the same
      // client and budget as the CLI deep fetch.
      "Deep fetch",
      // Export group.
      "Export YAML",
      // Library group. D113: the owner's own on/off, beside the catalogue's own
      // answer. This volume is a closed run, so the item offers the opposite of
      // what the page shows.
      "Mark as ongoing",
      // D4b: hiding is a reversible stored flag, so the menu offers both ways.
      "Remove from library",
      // D218: the volume-level ignore, on every volume.
      "Ignore this volume",
    ]);
    // Click the export by its label, never by index: the items run in group order
    // and Export YAML is fourth, not first.
    const exportItem = items.find((item) => menu(item) === "Export YAML")!;
    expect(exportItem, "the menu has no Export YAML item").toBeTruthy();
    await user.click(exportItem);
    await wait(() =>
      expect(
        opened.querySelector(`[data-export-panel="${smallId}"]`),
      ).not.toBeNull(),
    );
    expect(calls("GET", `/volumes/${smallId}/export`)).toHaveLength(1);

    console.log(`REQUESTS ${JSON.stringify(recorded.map((call) => `${call.method} ${call.url.replace(apiBase ?? "", "")}`))}`);
  }, 240_000);

  /**
   * D208: the table view's checkbox column and bulk-read bar — two rows checked,
   * one POST naming exactly those ids and the bar's date, the refetch flips the
   * rows to Read, the toast names the server's count, and the selection clears.
   * The header checkbox toggles the whole page.
   */
  it("D208: the table's checkboxes mark exactly the rows they name, on one date", async () => {
    const user = userEvent.setup();
    at(`#/volumes/${smallId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const opened = await wait(() => {
      const found = panel(view.container);
      if (!found.textContent?.includes(smallName)) {
        throw new Error("the volume page is still loading");
      }
      return found;
    });

    // --- switch to the table view -----------------------------------------
    const layoutGroup = opened.querySelector<HTMLElement>('[aria-label="Issue layout"]')!;
    expect(layoutGroup.getAttribute("role")).toBe("group");
    const tableButton = layoutGroup.querySelector<HTMLElement>('button[aria-label="Table"]')!;
    expect(tableButton).not.toBeNull();
    await user.click(tableButton);
    await wait(() => {
      if (!opened.querySelector("[data-issue-table]")) {
        throw new Error("the table view never appeared");
      }
    });
    expect(opened.querySelectorAll("[data-issue-row]")).toHaveLength(smallIssues);
    expect(opened.querySelectorAll("[data-issue-select]")).toHaveLength(smallIssues);
    expect(opened.querySelector("[data-select-page]")).not.toBeNull();

    // --- pick two unread rows from the payload, not from the DOM ------------
    const payload = await fetchVolumePage(smallId);
    const unread = payload.issues.filter(
      (issue) => !issue.read && issue.canonical_issue_id !== null,
    );
    expect(unread.length).toBeGreaterThanOrEqual(2);
    const picked = unread.slice(0, 2);
    const pickedIds = picked
      .map((issue) => issue.canonical_issue_id as number)
      .sort((left, right) => left - right);

    for (const issue of picked) {
      await user.click(
        opened.querySelector<HTMLInputElement>(
          `[data-issue-select="${issue.canonical_issue_id}"]`,
        )!,
      );
    }

    // --- the bar appears with the count, the date, and the confirm ---------
    const bar = await wait(() => {
      const found = opened.querySelector<HTMLElement>("[data-bulk-read-bar]");
      if (!found) throw new Error("the bulk-read bar never appeared");
      return found;
    });
    expect(bar.textContent).toContain("2 issues selected");
    const dateInput = bar.querySelector<HTMLInputElement>("[data-bulk-read-date]")!;
    expect(dateInput.value).toMatch(/^\d{4}-\d{2}-\d{2}$/);

    await user.click(bar.querySelector<HTMLElement>("[data-bulk-read-confirm]")!);
    const posts = await wait(() => {
      const found = calls("POST", `/volumes/${smallId}/read`);
      if (found.length === 0) throw new Error("the confirm never POSTed");
      return found;
    });
    expect(posts).toHaveLength(1);
    expect(posts[0].status).toBe(200);
    const body = JSON.parse(posts[0].body ?? "");
    expect([...body.issue_ids].sort((left: number, right: number) => left - right)).toEqual(
      pickedIds,
    );
    expect(body.read_at).toBe(dateInput.value);

    // --- the refetch flips the two rows to Read ----------------------------
    for (const issue of picked) {
      const rowKey = issue.cv_issue_id ?? issue.canonical_issue_id;
      await wait(() => {
        const row = opened.querySelector<HTMLElement>(`[data-issue-row="${rowKey}"]`);
        if (row?.querySelector("[data-read-toggle]")?.getAttribute("data-read") !== "true") {
          throw new Error(`#${issue.number} did not flip to Read`);
        }
      });
    }

    // --- the toast names the server's count, and the selection clears ------
    await wait(() => {
      const said = Array.from(document.querySelectorAll<HTMLElement>("[data-toast]")).map(
        (toast) => toast.textContent ?? "",
      );
      if (!said.some((line) => line.includes("Marked 2 issues read"))) {
        throw new Error(`toasts ${said.join("|")}`);
      }
    });
    await wait(() => expect(opened.querySelector("[data-bulk-read-bar]")).toBeNull());
    const firstBox = opened.querySelector<HTMLInputElement>(
      `[data-issue-select="${picked[0].canonical_issue_id}"]`,
    )!;
    expect(firstBox.checked).toBe(false);

    // --- the header checkbox toggles the whole page -------------------------
    await user.click(opened.querySelector<HTMLInputElement>("[data-select-page]")!);
    const barAll = await wait(() => {
      const found = opened.querySelector<HTMLElement>("[data-bulk-read-bar]");
      if (!found) throw new Error("the header checkbox selected nothing");
      return found;
    });
    expect(barAll.textContent).toContain(`${smallIssues} issues selected`);
    await user.click(opened.querySelector<HTMLInputElement>("[data-select-page]")!);
    await wait(() => expect(opened.querySelector("[data-bulk-read-bar]")).toBeNull());

    console.log(`REQUESTS ${JSON.stringify(recorded.map((call) => `${call.method} ${call.url.replace(apiBase ?? "", "")}`))}`);
  }, 240_000);

  /**
   * D208: a row whose issue has no canonical row gets no checkbox — the same
   * rule as the Read cell. The synthetic run's seventh issue is fetched with no
   * canonical row, the one shape a real shelf volume no longer has.
   */
  it("D208: a row with no canonical issue has no checkbox", async () => {
    const user = userEvent.setup();
    at(`#/volumes/${d208Volume}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const opened = await wait(() => {
      const found = panel(view.container);
      if (!found.textContent?.includes(d208Name)) {
        throw new Error("the synthetic volume page is still loading");
      }
      return found;
    });

    const layoutGroup = opened.querySelector<HTMLElement>('[aria-label="Issue layout"]')!;
    expect(layoutGroup.getAttribute("role")).toBe("group");
    const tableButton = layoutGroup.querySelector<HTMLElement>('button[aria-label="Table"]')!;
    expect(tableButton).not.toBeNull();
    await user.click(tableButton);
    await wait(() => {
      if (!opened.querySelector("[data-issue-table]")) {
        throw new Error("the table view never appeared");
      }
    });
    expect(opened.querySelectorAll("[data-issue-row]")).toHaveLength(d208Issues);
    expect(opened.querySelectorAll("[data-issue-select]")).toHaveLength(d208Selectable);
    const nullRow = opened.querySelector<HTMLElement>(`[data-issue-row="${d208NullCvIssue}"]`)!;
    expect(nullRow).not.toBeNull();
    expect(nullRow.querySelector("[data-issue-select]")).toBeNull();
  }, 240_000);

  /**
   * D209: a zero-candidate verdict still opens the pairing modal, and the by-id row
   * pairs the named GCD series — POST /volumes/{id}/pair with body {"gcd_series_id": N}
   * exactly once, then the toast names the pick and the chip refreshes because the
   * reloaded payload says the volume is paired. An empty input keeps the submit
   * disabled.
   */
  it("D209: the by-id row pairs a series the candidates missed", async () => {
    expect(d209Volume).toBeGreaterThan(0);
    expect(d209GcdId).toBeGreaterThan(0);
    const user = userEvent.setup();
    at(`#/volumes/${d209Volume}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const opened = await wait(() => {
      const found = panel(view.container);
      if (!found.textContent?.includes(d209Name)) {
        throw new Error("the volume page is still loading");
      }
      return found;
    });
    // Unpaired: the chip says so before anything is clicked.
    expect(opened.querySelector('[data-cv-only="true"]')).not.toBeNull();

    // The matcher, from the page's menu; its verdict here is zero candidates.
    await user.click(screen.getByRole("button", { name: "Volume actions" }));
    const match = await wait(() => {
      const item = Array.from(
        document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      ).find(
        (entry) => entry.querySelector("[data-menu-label]")?.textContent === "Match to GCD",
      );
      if (!item) throw new Error("the menu has no Match to GCD item");
      return item;
    });
    await user.click(match);

    // D209: the modal opens even with an empty candidate list (portalled to body).
    const list = await wait(() => {
      const found = document.querySelector<HTMLElement>("[data-pair-candidates]");
      if (!found) throw new Error("the zero-candidate verdict opened no modal");
      return found;
    });
    expect(list.querySelectorAll("[data-pair-candidate]")).toHaveLength(0);
    const input = document.querySelector<HTMLInputElement>("[data-pair-by-id-input]")!;
    const submit = document.querySelector<HTMLButtonElement>("[data-pair-by-id-submit]")!;
    expect(input).not.toBeNull();
    expect(submit).not.toBeNull();
    // Empty input: the submit stays disabled.
    expect(submit.disabled).toBe(true);

    await user.type(input, String(d209GcdId));
    expect(submit.disabled).toBe(false);
    await user.click(submit);

    // The click is the route: exactly one by-id POST, naming the typed id.
    const posts = await wait(() => {
      const found = calls("POST", `/volumes/${d209Volume}/pair`).filter(
        (call) => call.body !== "",
      );
      if (found.length === 0) throw new Error("the by-id submit never POSTed");
      return found;
    });
    expect(posts).toHaveLength(1);
    expect(posts[0].status).toBe(200);
    expect(JSON.parse(posts[0].body ?? "")).toEqual({ gcd_series_id: d209GcdId });

    // The success path is a candidate click's: the toast names the pick, the modal
    // closes, and the refetch makes the chip go because the payload says paired.
    await wait(() => {
      const said = Array.from(document.querySelectorAll<HTMLElement>("[data-toast]")).map(
        (toast) => toast.textContent ?? "",
      );
      if (!said.some((line) => line.includes(`Paired with GCD series ${d209GcdId}`))) {
        throw new Error(`toasts ${said.join("|")}`);
      }
    });
    await wait(() => {
      if (document.querySelector("[data-pair-candidates]")) {
        throw new Error("the modal outlived the pick");
      }
      if (opened.querySelector('[data-cv-only="true"]')) {
        throw new Error("the page still calls a paired volume CV only");
      }
      return true;
    });
  }, 240_000);

  /**
   * D209: an unknown GCD series id is a real 404 — the server's detail lands in an
   * error toast and the modal stays open, so the owner can correct the id.
   */
  it("D209: a 404 on the by-id row toasts the detail and keeps the modal", async () => {
    expect(d209RefusalVolume).toBeGreaterThan(0);
    const user = userEvent.setup();
    at(`#/volumes/${d209RefusalVolume}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const opened = await wait(() => {
      const found = panel(view.container);
      if (!found.textContent?.includes(d209RefusalName)) {
        throw new Error("the refusal volume page is still loading");
      }
      return found;
    });

    await user.click(screen.getByRole("button", { name: "Volume actions" }));
    const match = await wait(() => {
      const item = Array.from(
        document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      ).find(
        (entry) => entry.querySelector("[data-menu-label]")?.textContent === "Match to GCD",
      );
      if (!item) throw new Error("the menu has no Match to GCD item");
      return item;
    });
    await user.click(match);
    const input = await wait(() => {
      const found = document.querySelector<HTMLInputElement>("[data-pair-by-id-input]");
      if (!found) throw new Error("the zero-candidate verdict opened no modal");
      return found;
    });
    const submit = document.querySelector<HTMLButtonElement>("[data-pair-by-id-submit]")!;

    await user.type(input, String(d209MissingId));
    await user.click(submit);

    const posts = await wait(() => {
      const found = calls("POST", `/volumes/${d209RefusalVolume}/pair`).filter(
        (call) => call.body !== "",
      );
      if (found.length === 0) throw new Error("the by-id submit never POSTed");
      return found;
    });
    expect(posts).toHaveLength(1);
    expect(posts[0].status).toBe(404);
    expect(JSON.parse(posts[0].body ?? "")).toEqual({ gcd_series_id: d209MissingId });

    // The server's detail is the error toast, and the modal is still there.
    await wait(() => {
      const said = Array.from(document.querySelectorAll<HTMLElement>("[data-toast]")).map(
        (toast) => toast.textContent ?? "",
      );
      if (!said.some((line) => line.includes("unknown volume"))) {
        throw new Error(`toasts ${said.join("|")}`);
      }
    });
    expect(document.querySelector("[data-pair-candidates]")).not.toBeNull();
    expect(document.querySelector("[data-pair-by-id-input]")).not.toBeNull();
  }, 240_000);
});

/**
 * D96: the volume page's two fetch jobs say how far along they are.
 *
 * The Library's buttons each carry a `JobTrack` (D62); this page's two are menu
 * items, so the row lives under the action bar. Rendered here on its own — the job
 * object is the whole input, so there is nothing to ask a server for — with the three
 * states the row has to draw: nothing running, a bar that grows by how much the pass
 * has done, and a failure that keeps the rose frame D58 gives a failed write.
 */
/** A job as the status endpoint states it; only its counters matter to the row. */
function job(state: "running" | "done" | "failed", done: number, total: number): FetchJobState {
  return {
    scope: "issues",
    label: "Issues",
    state,
    total,
    done,
    fetched: done,
    failed: 0,
    reason: state === "failed" ? "the pass stopped" : null,
    started_at: "2026-11-27T10:00:00+00:00",
    finished_at: state === "running" ? null : "2026-11-27T10:05:00+00:00",
  };
}

describe("D96: a volume fetch says how far along it is", () => {
  it("draws nothing while no job has counted its work", () => {
    const idle = render(<VolumeJob job={null} scope="deep-fetch" failed={false} />);
    expect(idle.container.innerHTML).toBe("");
    idle.unmount();
    const empty = render(
      <VolumeJob
        job={job("running", 0, 0)}
        scope="refresh"
        failed={false}
      />,
    );
    expect(empty.container.innerHTML).toBe("");
  });

  it("grows the bar with the job, and keeps the rose frame when it fails", () => {
    const running = render(
      <VolumeJob
        job={job("running", 3, 12)}
        scope="deep-fetch"
        failed={false}
      />,
    );
    const row = running.container.querySelector<HTMLElement>('[data-volume-job="deep-fetch"]');
    expect(row).not.toBeNull();
    expect(row!.getAttribute("data-volume-job-state")).toBe("running");
    const fill = row!.querySelector<HTMLElement>("[data-job-fill]");
    // The Progress recipe: `scaleX` of the fraction, from `origin-left`.
    expect(fill?.style.transform).toBe("scaleX(0.25)");
    expect(fill?.className).toContain("origin-left");
    // The bar moves by an inline `transform`, so `transition-transform` is the
    // whitelisted shape here (D96): the v4 properties cover the class-driven moves.
    expect(fill?.className).toContain("transition-transform");
    // A job with no failure does not wear the rose.
    expect(row!.className).not.toContain("border-rose-400/70");
    running.unmount();

    const failed = render(
      <VolumeJob
        job={job("failed", 7, 12)}
        scope="refresh"
        failed
      />,
    );
    const rose = failed.container.querySelector<HTMLElement>('[data-volume-job="refresh"]');
    expect(rose).not.toBeNull();
    expect(rose!.getAttribute("data-volume-job-state")).toBe("failed");
    // D62's rule: a job that stopped early keeps D58's rose border for one slow beat.
    expect(rose!.className).toContain("border-rose-400/70");
    // Seven of its twelve issues, as jsdom stores the number (six places).
    const stuck = failed.container.querySelector<HTMLElement>("[data-job-fill]");
    expect(Number(stuck?.style.transform.match(/scaleX\(([\d.]+)\)/)?.[1])).toBeCloseTo(7 / 12, 4);
  });
});

/**
 * D114: the volume page's credits and cast carry their own addresses.
 *
 * D95 made a name on the issue page a link; this is the same rule on the volume page's
 * two name lists. A person or character whose name answers for exactly one page gets a
 * real `href`, a plain click opens that page through the app's router, and a name the
 * index cannot settle — unknown, or shared by two people — stays text, because a link
 * that guesses opens the wrong page.
 *
 * The expectations are computed from the payload the page was handed rather than from a
 * hand-written list, so a recast credit list cannot rot this pin: what it holds is the
 * wiring, and `lib/volume.test.ts` holds the rule itself.
 */
describe("D114: the volume page's credits and cast are links", () => {
  /** The id each name answers for, by the page's own rule: exactly one, and never null. */
  function single(rows: { name: string; id: number | null }[]): Map<string, number> {
    const seen = new Map<string, Set<number | null>>();
    for (const row of rows) {
      const ids = seen.get(row.name) ?? new Set<number | null>();
      ids.add(row.id);
      seen.set(row.name, ids);
    }
    const resolved = new Map<string, number>();
    for (const [name, ids] of seen) {
      const only = [...ids];
      if (only.length === 1 && only[0] !== null) resolved.set(name, only[0]);
    }
    return resolved;
  }

  async function mountVolume(): Promise<HTMLElement> {
    at(`#/volumes/${smallId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    return wait(() => {
      const found = panel(view.container);
      if (found.getAttribute("data-fetched") !== "true") {
        throw new Error("the volume page is still loading");
      }
      return found;
    });
  }

  it("links the credits D95 can name and leaves the rest as text", async () => {
    const user = userEvent.setup();
    const payload = await fetchVolumePage(smallId);
    const people = single(
      payload.creators.map((person) => ({
        name: person.name,
        id: person.canonical_creator_id ?? null,
      })),
    );
    const opened = await mountVolume();

    const lines = Array.from(opened.querySelectorAll<HTMLElement>("[data-credits] li"));
    expect(lines.length).toBeGreaterThan(0);
    let linked = 0;
    for (const line of lines) {
      const anchor = line.querySelector<HTMLAnchorElement>("a");
      const name = ((anchor ?? line.firstElementChild)?.textContent ?? "").trim();
      const id = people.get(name);
      if (id === undefined) {
        // Unresolved, or a name two people answer for: the name prints, nothing opens.
        expect(anchor, `${name} has no page but is a link`).toBeNull();
        continue;
      }
      expect(anchor, `${name} is not a link`).not.toBeNull();
      expect(anchor!.getAttribute("href")).toBe(`#/creators/${id}`);
      expect((anchor!.textContent ?? "").trim()).toBe(name);
      linked += 1;
    }
    expect(linked).toBeGreaterThan(0);

    // --- a plain click opens that creator's page ----------------------------
    const first = lines
      .map((line) => line.querySelector<HTMLAnchorElement>("a"))
      .find((found): found is HTMLAnchorElement => found !== null)!;
    const href = first.getAttribute("href")!;
    await user.click(first);
    await wait(() => expect(window.location.hash).toBe(href));
    await wait(() =>
      expect(document.querySelector('[data-view-panel="creator"]')).not.toBeNull(),
    );
  }, 240_000);

  it("gives each clearly-named character a chip that opens their page", async () => {
    const user = userEvent.setup();
    const payload = await fetchVolumePage(smallId);
    const pages = single(
      payload.characters.map((character) => ({
        name: character.name,
        id: character.character_id,
      })),
    );
    const opened = await mountVolume();

    const chips = () =>
      Array.from(opened.querySelectorAll<HTMLElement>("[data-character-chip]"));
    await wait(() => {
      if (chips().length === 0) throw new Error("no character chips rendered");
    });
    // Pattern 8: the page shows a dozen until the affordance is used, and the names
    // that share a name are usually further down the list.
    const showAll = opened.querySelector<HTMLElement>("[data-show-characters]");
    if (showAll) {
      const before = chips().length;
      await user.click(showAll);
      await wait(() => {
        if (chips().length <= before) throw new Error("the cast did not expand");
      });
    }

    let linked = 0;
    for (const chip of chips()) {
      const anchor = chip.querySelector<HTMLAnchorElement>("a");
      const name = (chip.textContent ?? "").trim();
      const id = pages.get(name);
      if (id === undefined) {
        expect(anchor, `${name} has no page but is a link`).toBeNull();
        continue;
      }
      expect(anchor, `${name} is not a link`).not.toBeNull();
      expect(anchor!.getAttribute("href")).toBe(`#/characters/${id}`);
      linked += 1;
    }
    expect(linked).toBeGreaterThan(0);

    // --- a plain click opens that character's page --------------------------
    const first = chips()
      .map((chip) => chip.querySelector<HTMLAnchorElement>("a"))
      .find((found): found is HTMLAnchorElement => found !== null)!;
    const href = first.getAttribute("href")!;
    await user.click(first);
    await wait(() => expect(window.location.hash).toBe(href));
    await wait(() =>
      expect(document.querySelector('[data-view-panel="character"]')).not.toBeNull(),
    );
  }, 240_000);

  // D147: the owner's report — two unlinked Joker chips on Batman (1940). The duplicate
  // was two *name rows*, so the page's own payload is where it has to become one row,
  // and that row is the link the single id earns (D95's rule, one level up).
  it("names the Joker once, and that one row is a link", async () => {
    const user = userEvent.setup();
    const payload = await fetchVolumePage(batmanId);
    const jokers = payload.characters.filter((character) => character.name === "Joker");
    expect(
      jokers.map((character) => character.character_id),
      "the volume's cast names more than one Joker row",
    ).toHaveLength(1);

    at(`#/volumes/${batmanId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const opened = await wait(() => {
      const found = panel(view.container);
      if (found.getAttribute("data-fetched") !== "true") {
        throw new Error("the volume page is still loading");
      }
      return found;
    });

    // Pattern 8 caps the cast at a dozen until the affordance is used.
    const showAll = opened.querySelector<HTMLElement>("[data-show-characters]");
    if (showAll) await user.click(showAll);

    const chips = Array.from(
      opened.querySelectorAll<HTMLElement>("[data-character-chip]"),
    ).filter((chip) => (chip.textContent ?? "").trim() === "Joker");
    expect(chips, "the cast drew more than one Joker chip").toHaveLength(1);
    const anchor = chips[0].querySelector<HTMLAnchorElement>("a");
    expect(anchor, "the one Joker chip is not a link").not.toBeNull();
    expect(anchor!.getAttribute("href")).toBe(
      `#/characters/${jokers[0].character_id}`,
    );
  }, 240_000);

});

describe("D153: the two pins the Gallery removal orphaned", () => {
  // D153: D55's pointer-intent read, re-homed where the same card now lives. The wall
  // carried `IssueGridCard` and the pin "the pointer resting on a card reads that card,
  // once"; the volume page's scroller carries `IssueCard`, whose link spreads the same
  // `useRestPrefetch`. Phase one is the page on its own: the catalogue, and not one
  // issue page. Phase two is the rest: one GET, for that card's address.
  it("D153: warms exactly one read when the pointer rests on a card", async () => {
    const user = userEvent.setup();
    at(`#/volumes/${smallId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const opened = await wait(() => {
      const found = panel(view.container);
      if (found.getAttribute("data-fetched") !== "true") {
        throw new Error("the volume page is still loading");
      }
      return found;
    });
    const mounted = await wait(() => {
      const found = cards(opened);
      if (found.length === 0) throw new Error("no issue cards rendered");
      return found;
    });
    const anchor = mounted
      .map((node) => node.querySelector<HTMLElement>("[data-issue-link]"))
      .find((found): found is HTMLElement => found !== null);
    if (!anchor) throw new Error("no card carries a link to warm");
    const issue = Number((anchor.getAttribute("href") ?? "").split("/").pop());
    expect(issue).toBeGreaterThan(0);

    const renderPhase = [...recorded];
    expect(detailReads()).toHaveLength(0);
    expect(renderPhase.filter((call) => call.method !== "GET")).toEqual([]);
    process.stdout.write(`D153_RENDER_REQUESTS ${JSON.stringify(renderPhase)}\n`);
    process.stdout.write(`D153_INTENT_ISSUE ${issue}\n`);

    await user.hover(anchor);
    await wait(() => expect(detailReads()).toHaveLength(1));
    expect(detailReads()[0].url).toBe(`${apiBase}/issues/${issue}/detail`);

    // A second rest on the same card buys nothing: D52's rule is that a warm the store
    // already answered is not a request.
    await user.unhover(anchor);
    await user.hover(anchor);
    await new Promise((resolve) => setTimeout(resolve, PREFETCH_REST_MS * 3));
    expect(detailReads()).toHaveLength(1);
    process.stdout.write(`D153_INTENT_REQUESTS ${JSON.stringify(recorded)}\n`);
  }, 120_000);

  // D153: D58's page-level refusal, re-homed. The wall's version re-pointed one issue in
  // the payload it handed the page at an id nothing is stored under, so the press was a
  // real `PUT`, the server's own 404, and the component's rollback. The volume page
  // fetches its own payload, so the fixture moves to the wire and stays one field: that
  // issue's id.
  //
  // The card may be read or unread by the time this runs — an earlier test in this file
  // presses "Mark all read" on Solo — so the press is whatever that card's state says
  // (`PUT` for a mark, `DELETE` for an unmark) and the assertion is the rollback: back to
  // the state it started in, with the server's 404 said out loud. What the fixture
  // guarantees is that the write cannot be accepted.
  it("D153: takes the rose outline and says why when the server refuses a mark", async () => {
    const user = userEvent.setup();
    // The victim is chosen on the wire, from the payload the page itself asked for:
    // asking first would fill D52's store and the page would never fetch the rewritten
    // copy.
    let realId: number | null = null;
    let startsRead = false;

    const wire = globalThis.fetch;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const response = await wire(input as RequestInfo, init);
      if (!String(input).endsWith(`/volumes/${smallId}/page`)) return response;
      const body = (await response.clone().json()) as { issues: VolumePageIssue[] };
      const victim = body.issues.find((issue) => issue.canonical_issue_id !== null);
      if (!victim) throw new Error("the volume has no issue to re-point");
      realId = victim.canonical_issue_id;
      startsRead = victim.read;
      const issues = body.issues.map((issue) =>
        issue.canonical_issue_id === realId
          ? { ...issue, canonical_issue_id: MISSING_ISSUE }
          : issue,
      );
      return new Response(JSON.stringify({ ...body, issues }), {
        status: response.status,
        headers: { "content-type": "application/json" },
      });
    }) as typeof fetch;

    at(`#/volumes/${smallId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const opened = await wait(() => {
      const found = panel(view.container);
      if (found.getAttribute("data-fetched") !== "true") {
        throw new Error("the volume page is still loading");
      }
      return found;
    });
    expect(realId, "the page's payload never named an issue").not.toBeNull();
    const card = await wait(() => {
      const found = cards(opened).find((node) =>
        (node.querySelector("[data-issue-link]")?.getAttribute("href") ?? "").endsWith(
          `#/issues/${MISSING_ISSUE}`,
        ),
      );
      if (!found) throw new Error("the re-pointed card is not on the page");
      return found;
    });
    const toggle = card.querySelector<HTMLElement>("[data-read-toggle]");
    if (!toggle) throw new Error("the re-pointed card has no read toggle");
    const started = startsRead ? "true" : "false";
    const method = startsRead ? "DELETE" : "PUT";
    expect(toggle.getAttribute("aria-pressed")).toBe(started);
    process.stdout.write(`D153_REFUSAL_METHOD ${method}\n`);

    await user.click(toggle);

    // The server refused it — really: the write went out and came back 404.
    const refused = () =>
      recorded.filter(
        (call) =>
          call.method === method && call.url.endsWith(`/issues/${MISSING_ISSUE}/read`),
      );
    await wait(() => expect(refused()).toHaveLength(1));
    expect(refused()[0].status).toBe(404);

    // ... and the page says so, in the API's own words, and the cover wears the rose outline.
    await wait(() =>
      expect(document.querySelector('[data-toast="error"]')?.textContent ?? "").toMatch(
        /not found/i,
      ),
    );
    expect(toggle.getAttribute("data-failed")).toBe("true");
    const cover = card.querySelector<HTMLElement>("[data-morph-source]");
    expect(cover, "the re-pointed card has no cover").not.toBeNull();
    expect(cover!.getAttribute("class") ?? "").toContain("outline-2");
    expect(cover!.getAttribute("class") ?? "").toContain("outline-rose-400");

    // The mark is put back, and the rose outline is a beat rather than a state.
    await wait(() => expect(toggle.getAttribute("aria-pressed")).toBe(started));
    await wait(() => expect(toggle.getAttribute("data-failed")).toBeNull(), 5_000);
    expect(cover!.getAttribute("class") ?? "").not.toContain("outline-2");
    expect(cover!.getAttribute("class") ?? "").not.toContain("outline-rose-400");
    process.stdout.write(`D153_REFUSAL_REQUESTS ${JSON.stringify(recorded)}\n`);
  }, 120_000);
});
