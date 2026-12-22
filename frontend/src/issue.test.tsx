import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  fetchIssueDetail,
  fetchLibrary,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import { heroTitleFor } from "./components/ui/kit";
import { parseSelection } from "./lib/editions";
import { at, recordFetch, recorded, requireEnv, stopRecording } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const issueId = Number(process.env.LONGBOX_TEST_ISSUE ?? "0");
const seriesName = process.env.LONGBOX_TEST_SERIES ?? "";
const issueNumber = process.env.LONGBOX_TEST_NUMBER ?? "";
const characterCount = Number(process.env.LONGBOX_TEST_CHARACTERS ?? "0");
const creatorCount = Number(process.env.LONGBOX_TEST_CREATORS ?? "0");
const editingCount = Number(process.env.LONGBOX_TEST_EDITING ?? "0");
const editionCount = Number(process.env.LONGBOX_TEST_EDITIONS ?? "0");
const editionId = Number(process.env.LONGBOX_TEST_EDITION ?? "0");
const volumeId = Number(process.env.LONGBOX_TEST_VOLUME ?? "0");
const nextId = Number(process.env.LONGBOX_TEST_NEXT_ID ?? "0");
const nextNumber = process.env.LONGBOX_TEST_NEXT_NUMBER ?? "";
const prevNumber = process.env.LONGBOX_TEST_PREV_NUMBER ?? "";
const chipCap = Number(process.env.LONGBOX_TEST_CHIP_CAP ?? "12");
// D68b: Batman #428 — the issue whose cast is its story text plus the ComicVine
// credits the owner asked back, labelled and deduped by person.
const issue428 = Number(process.env.LONGBOX_TEST_ISSUE_428 ?? "0");
const issue428Names: string[] = JSON.parse(
  process.env.LONGBOX_TEST_ISSUE_428_NAMES ?? "[]",
);
// How many of those names the issue's own story text gives; the rest are ComicVine's.
const issue428Gcd = Number(process.env.LONGBOX_TEST_ISSUE_428_GCD ?? "0");
const issue428Gone: string[] = JSON.parse(
  process.env.LONGBOX_TEST_ISSUE_428_GONE ?? "[]",
);
// D71: an issue with no catalogue series row, and the ComicVine volume it names.
const cvOnlyIssue = Number(process.env.LONGBOX_TEST_CV_ONLY_ISSUE ?? "0");
// D135: "1" when the run has marked collections that reprint this issue as owned,
// "0" when it has made sure none is. Empty means the spec is not being run for this.
const ownedCollections = process.env.LONGBOX_TEST_OWNED_COLLECTIONS ?? "";
const cvOnlyVolume = Number(process.env.LONGBOX_TEST_CV_ONLY_VOLUME ?? "0");
const cvOnlySeries = process.env.LONGBOX_TEST_CV_ONLY_SERIES ?? "";

// The database behind this test has just been rebuilt when it runs in the full
// suite, so the first query of the run is genuinely slow. 20s, not the 1s default.
function wait<T>(callback: () => T) {
  return waitFor(callback, { timeout: 20_000 });
}

function panel(root: HTMLElement): HTMLElement {
  const found = root.querySelector<HTMLElement>('[data-view-panel="issue"]');
  if (!found) throw new Error("the issue page is not mounted");
  return found;
}

/** The page is ready when its header's date line has arrived from the server. */
function ready(root: HTMLElement): HTMLElement {
  const found = panel(root);
  if (!found.querySelector("[data-issue-dates]")) {
    throw new Error("the issue page is still loading");
  }
  return found;
}

function chips(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>("[data-issue-character]"));
}

function editionRows(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>("[data-issue-edition]"));
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  recordFetch();
});

afterEach(() => {
  cleanup();
  stopRecording();
  setSessionToken("");
});

describe("an issue page against the real API", () => {
  it("fits one screen: header, arrows, credits, twelve chips, five-row collections", async () => {
    const user = userEvent.setup();
    const detail = await fetchIssueDetail(issueId);

    at(`#/issues/${issueId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const opened = await wait(() => ready(view.container));

    expect(opened.getAttribute("data-issue-panel")).toBe(String(issueId));

    // --- the entity header: ISSUE label, "#2" hero, title, one mono line ------
    const hero = screen.getByRole("heading", { level: 1 });
    expect(hero.textContent).toBe(`#${issueNumber}`);
    // D31: the issue number is the hero, so it takes the figure settings — the
    // approved hero role on the heading, and lining, tabular figures on the span
    // the heading wraps its figure in (the entity header draws a figure title that
    // way, so the settings live one level in).
    expect(hero.className).toContain("font-display");
    expect(hero.className).toContain(heroTitleFor(`#${issueNumber}`, false));
    const figure = hero.querySelector("span");
    expect(figure?.className).toContain("[font-feature-settings:'lnum'_1,'tnum'_1]");
    // D145: the series name is its own line above the title, so the meta line under it
    // is the date and nothing else. D170: one bare date — store, else cover, else
    // "unknown" — and no counts line anywhere in the hero.
    const dates = opened.querySelector<HTMLElement>("[data-issue-dates]")!;
    expect(dates.textContent).toBe(detail.store_date || detail.cover_date || "unknown");
    expect(dates.textContent).not.toContain("Published");
    expect(dates.textContent).not.toContain("·");
    expect(dates.textContent).not.toContain(seriesName);
    expect(dates.className).not.toContain("max-[48rem]:truncate");
    expect(opened.querySelector("[data-issue-counts]")).toBeNull();
    const metaLine = opened.querySelector<HTMLElement>(
      "[data-header-meta-row] > div.text-sm.tabular-nums",
    )!;
    expect(metaLine).not.toBeNull();
    expect(metaLine.contains(dates)).toBe(true);
    expect(metaLine.textContent).toBe(dates.textContent);
    expect(metaLine.textContent).not.toContain(`${characterCount} characters`);
    expect(metaLine.textContent).not.toContain(`${creatorCount} creators`);
    expect(metaLine.textContent).not.toContain(`${editionCount} collections`);
    expect(opened.querySelector("[data-on-shelf]")?.textContent).toContain(
      "On shelf",
    );

    // --- no table at all: the two full-width ones are gone -------------------
    expect(opened.querySelectorAll("table")).toHaveLength(0);

    // --- characters: twelve chips, the name and the role the text gave -------
    expect(chips(opened)).toHaveLength(chipCap);
    const firstChip = chips(opened)[0]!;
    const firstCharacter = detail.characters[0]!;
    const roleOf = (character: { role?: string | null; unnamed?: boolean }) =>
      [character.role, character.unnamed ? "unnamed" : null]
        .filter(Boolean)
        .join(" · ");
    // D68: the chip is GCD's own wording, with the role after it when the story
    // text gave one — nothing else on screen.
    expect(firstChip.textContent).toBe(
      `${firstCharacter.name}${roleOf(firstCharacter)}`,
    );
    expect(firstChip.getAttribute("data-issue-character-name")).toBe(
      firstCharacter.name,
    );
    // The disambiguation is hover text, never on screen.
    if (firstCharacter.disambiguation) {
      expect(firstChip.textContent).not.toContain(
        firstCharacter.disambiguation,
      );
      expect(firstChip.querySelector("[title]")?.getAttribute("title")).toContain(
        firstCharacter.disambiguation,
      );
    }
    const showAll = opened.querySelector<HTMLElement>("[data-show-characters]")!;
    expect(showAll.textContent).toBe(`Show all ${characterCount}`);
    await user.click(showAll);
    await wait(() => expect(chips(opened).length).toBeGreaterThan(chipCap));
    expect(chips(opened)).toHaveLength(characterCount);
    await user.click(opened.querySelector<HTMLElement>("[data-show-characters]")!);
    await wait(() => expect(chips(opened)).toHaveLength(chipCap));

    // --- credits: two columns, and the editors only behind a count -----------
    expect(opened.querySelector("[data-credits]")).not.toBeNull();
    expect(opened.querySelector("[data-credits]")?.textContent).toContain("Writer");
    expect(opened.querySelector("[data-editing-list]")).toBeNull();
    const editing = opened.querySelector<HTMLElement>("[data-editing-toggle]")!;
    expect(editing.textContent).toBe(`Editing (${editingCount})`);
    expect(editing.getAttribute("aria-expanded")).toBe("false");
    await user.click(editing);
    await wait(() =>
      expect(
        opened.querySelectorAll("[data-editing-list] li").length,
      ).toBe(editingCount),
    );
    expect(editing.getAttribute("aria-expanded")).toBe("true");

    // --- collected in: one row per edition, an Own toggle on each -----------
    expect(editionRows(opened)).toHaveLength(editionCount);

    // D35: the page count belongs beside the title, in the row's left cluster,
    // not stranded between the title and the toggle. A lone right-hand number
    // read as a second column and pushed the toggle away from the words it owns.
    for (const row of editionRows(opened)) {
      const left = row.firstElementChild as HTMLElement;
      expect(left.tagName).toBe("SPAN");
      expect(left.className).toContain("min-w-0");
      expect(left.className).toContain("flex");
      expect(left.className).toContain("items-baseline");
      expect(left.className).toContain("gap-2");
      const pages = row.querySelector<HTMLElement>(".font-mono")!;
      // "168 pp", or empty when the edition has no recorded page count.
      expect(pages.textContent).toMatch(/^(\d[\d,]* pp)?$/);
      expect(pages.parentElement).toBe(left);
      // The title is a wrapping link, so a long name stays whole and cannot push the
      // pages out.
      const title = left.firstElementChild as HTMLAnchorElement;
      expect(title.className).not.toContain("truncate");
      expect(title.className).toContain("min-w-0");
      expect(title.className).toContain("text-sm");
      expect(title.className).toContain("text-body");
      expect(title.className).toContain("transition-colors");
      // D93: the title is the row's way to its book — a real anchor at the address
      // the Editions pane reads, so a row can be copied, middle-clicked or prefetched
      // and is only ever as interactive as its title (DESIGN.md, pattern 1).
      expect(title.tagName).toBe("A");
      expect(title.hasAttribute("data-issue-edition-link")).toBe(true);
      expect(title.getAttribute("href")).toBe(
        `#/editions?ed=edition:${row.getAttribute("data-issue-edition")}`,
      );
      expect(title.className).toContain("hover:text-accent");
      expect(title.className).toContain("hover:underline");
      expect(title.className).toContain("hover:underline-offset-4");
      // And the toggle stays the row's last child, right of the cluster.
      const toggle = row.lastElementChild as HTMLElement;
      expect(toggle.tagName).toBe("BUTTON");
      expect(toggle.getAttribute("data-owned-toggle")).not.toBeNull();
      expect(left.contains(toggle)).toBe(false);
      expect(row.children).toHaveLength(2);
    }

    const own = opened.querySelector<HTMLElement>(`[data-owned-toggle="${editionId}"]`)!;
    expect(own.getAttribute("data-owned")).toBe("false");
    // D93: the toggle is the row's other half, and it is a control, not a door —
    // flipping it writes and stays on the issue. The hash is read before the click
    // and after the write has landed, so "it did not navigate" is about a write that
    // really happened.
    const stay = window.location.hash;
    const writes = recorded.filter(
      (call) => call.method === "PUT" && call.url.endsWith(`/editions/${editionId}/owned`),
    ).length;
    await user.click(own);
    await wait(() =>
      expect(
        opened
          .querySelector(`[data-owned-toggle="${editionId}"]`)
          ?.getAttribute("data-owned"),
      ).toBe("true"),
    );
    expect(window.location.hash).toBe(stay);
    expect(
      recorded.filter(
        (call) =>
          call.method === "PUT" && call.url.endsWith(`/editions/${editionId}/owned`),
      ).length,
    ).toBe(writes + 1);

    // --- the arrows walk the volume, in the volume's own order --------------
    const prev = opened.querySelector<HTMLElement>('[data-issue-arrow="previous"]')!;
    expect(prev.getAttribute("aria-label")).toBe(`Previous issue #${prevNumber}`);
    expect(prev.hasAttribute("disabled")).toBe(false);
    await user.click(opened.querySelector<HTMLElement>('[data-issue-arrow="next"]')!);
    await wait(() =>
      expect(
        window.location.hash,
      ).toBe(`#/issues/${nextId}`),
    );
    const neighbour = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        `[data-view-panel="issue"][data-issue-panel="${nextId}"]`,
      );
      if (!found || !found.querySelector("[data-issue-dates]")) {
        throw new Error("the next issue did not open");
      }
      return found;
    });
    expect(neighbour.querySelector("h1")?.textContent).toBe(`#${nextNumber}`);
    await user.click(
      neighbour.querySelector<HTMLElement>('[data-issue-arrow="previous"]')!,
    );
    await wait(() =>
      expect(
        view.container
          .querySelector('[data-view-panel="issue"]')
          ?.getAttribute("data-issue-panel"),
      ).toBe(String(issueId)),
    );

    // --- the read control: a toggle and a date that is the read's own day ----
    const reopened = panel(view.container);
    const toggle = reopened.querySelector<HTMLElement>("[data-read-toggle]")!;
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    await user.click(toggle);
    await wait(() =>
      expect(
        panel(view.container)
          .querySelector("[data-read-toggle]")
          ?.getAttribute("aria-pressed"),
      ).toBe("true"),
    );
    // D58: the mark is drawn on the press, so `aria-pressed` is no longer proof the
    // server has answered. The date write below deletes and re-inserts, and racing
    // it would test the interleaving instead of the endpoint's own rule.
    await wait(async () => expect((await fetchIssueDetail(issueId)).read).toBe(true));
    const date = panel(view.container).querySelector<HTMLInputElement>(
      "[data-read-date]",
    )!;
    expect(date.value).not.toBe("");

    // D116 (f): the mark and its date are one joined control. One borderless
    // rounded surface, a hairline between the two, and no "Read at" caption — the
    // picker keeps that name as its own label, so it is still "Read at" to a screen
    // reader.
    const readControl = panel(view.container).querySelector<HTMLElement>(
      "[data-read-control]",
    )!;
    expect(readControl, "the read mark and its date are two controls").not.toBeNull();
    expect(readControl.className).toContain("inline-flex");
    expect(readControl.className).toContain("max-w-full");
    expect(readControl.className).toContain("items-stretch");
    expect(readControl.className).toContain("rounded-md");
    expect(readControl.className).toContain("bg-surface");
    expect(readControl.className).not.toContain("border");
    expect(readControl.querySelector("[data-read-toggle]")).not.toBeNull();
    expect(readControl.contains(date)).toBe(true);
    expect(readControl.querySelector("[data-read-divider]")).not.toBeNull();
    expect(readControl.querySelector("[data-read-divider]")?.className).toContain("w-px");
    expect(readControl.textContent).not.toContain("Read at");
    expect(date.getAttribute("aria-label")).toBe("Read at");
    // Nothing else on the row is framed the same way: one control, not two boxes.
    expect(panel(view.container).querySelectorAll("[data-read-control]")).toHaveLength(1);

    // D116 (e): the two arrows are centred under the cover as a pair, not left-justified
    // inside two grid cells.
    const arrows = panel(view.container).querySelector<HTMLElement>("[data-issue-arrows]")!;
    expect(arrows).not.toBeNull();
    expect(arrows.className).toContain("justify-center");
    expect(arrows.className).not.toContain("grid-cols-2");
    expect(arrows.querySelectorAll("[data-issue-arrow]")).toHaveLength(2);

    // Setting the date is a delete and a dated insert: the endpoint keeps an
    // existing mark's day rather than overwriting it.
    fireEvent.change(date, { target: { value: "2024-03-05" } });
    await wait(() =>
      expect(
        panel(view.container).querySelector<HTMLInputElement>("[data-read-date]")
          ?.value,
      ).toBe("2024-03-05"),
    );
    expect((await fetchIssueDetail(issueId)).read_at).toBe("2024-03-05");

    await user.click(panel(view.container).querySelector<HTMLElement>("[data-read-toggle]")!);
    await wait(() =>
      expect(
        panel(view.container)
          .querySelector("[data-read-toggle]")
          ?.getAttribute("aria-pressed"),
      ).toBe("false"),
    );
    expect(
      panel(view.container).querySelector<HTMLInputElement>("[data-read-date]")?.value,
    ).toBe("");
    // ... and the row is really gone: the driver asserts that too, and a race would
    // leave it for the next fixture to trip over.
    await wait(async () => expect((await fetchIssueDetail(issueId)).read).toBe(false));

    await user.click(
      panel(view.container).querySelector<HTMLElement>(`[data-owned-toggle="${editionId}"]`)!,
    );
    await wait(() =>
      expect(
        panel(view.container)
          .querySelector(`[data-owned-toggle="${editionId}"]`)
          ?.getAttribute("data-owned"),
      ).toBe("false"),
    );

    // --- the compact actions menu: one item, and it goes to the volume --------
    await user.click(screen.getByRole("button", { name: "Issue actions" }));
    // D80: the menu's own fade-in ends with a `transitionend`, and the panel used to
    // close on it — the menu the owner saw for 200ms. It stays.
    fireEvent.transitionEnd(screen.getByRole("menu"));
    const openVolume = await wait(() => {
      const found = screen.getByRole("menuitem", { name: "Open the volume" });
      expect(found).toBeEnabled();
      return found;
    });
    await user.click(openVolume);
    await wait(() => expect(window.location.hash).toBe(`#/volumes/${volumeId}`));

    process.stdout.write(`REQUESTS ${JSON.stringify(recorded)}\n`);
  }, 300_000);

  it("D93: a collected row opens its book, and the toggle beside it never does", async () => {
    const user = userEvent.setup();
    const detail = await fetchIssueDetail(issueId);
    const book = detail.editions[0];
    expect(book, "the showcase issue has no collected edition").toBeDefined();
    const href = `#/editions?ed=edition:${book.canonical_edition_id}`;

    at(`#/issues/${issueId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const opened = await wait(() => ready(view.container));

    const target = editionRows(opened).find(
      (row) => row.getAttribute("data-issue-edition") === String(book.canonical_edition_id),
    );
    expect(target, `no Collected in row names edition ${book.canonical_edition_id}`).toBeDefined();
    const link = target!.querySelector<HTMLAnchorElement>("[data-issue-edition-link]")!;
    expect(link.getAttribute("href")).toBe(href);

    // The click is the row's whole purpose: the book's page, with the book selected.
    // The view then normalises its own parameters around the selection (its tab, kind
    // and page), so "that book is open" is read back the way the page reads it.
    await user.click(link);
    await wait(() => expect(window.location.hash.startsWith("#/editions")).toBe(true));
    const query = window.location.hash.split("?")[1] ?? "";
    expect(parseSelection(new URLSearchParams(query).get("ed") ?? undefined)).toEqual({
      kind: "edition",
      id: book.canonical_edition_id,
    });
    expect(
      view.container.querySelector('[data-view-panel="editions"]'),
      "the click left the app on the issue",
    ).not.toBeNull();
    const pane = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        `[data-edition-pane="edition:${book.canonical_edition_id}"]`,
      );
      if (!found) throw new Error("the address did not select the book");
      return found;
    });
    expect(pane.textContent ?? "").not.toBe("");
  }, 300_000);

  it("prints Batman #428's cast from the story text, then ComicVine's, labelled", async () => {
    // D68: comics.org renders the story's own `characters` field, so this page
    // prints it too — "Ayatollah Khomeini of Iran (cameo, unnamed); Bahrām …".
    // D68b: and the owner asked the ComicVine cast back, so the text's two rows come
    // first and ComicVine's follow under one label, deduped by person. The name no
    // character row carries is still printed, without a link.
    const detail = await fetchIssueDetail(issue428);
    at(`#/issues/${issue428}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const opened = await wait(() => ready(view.container));

    const listed = chips(opened);
    expect(listed.map((chip) => chip.getAttribute("data-issue-character-name"))).toEqual(
      issue428Names,
    );
    // D170: the header no longer prints the cast's count — the chips are the list.
    expect(opened.querySelector("[data-issue-counts]")).toBeNull();
    expect(detail.characters.map((character) => character.name)).toEqual(
      issue428Names,
    );

    // The cameo is labelled where GCD said so, and the unnamed flag rides along.
    const cameo = listed[0]!;
    expect(cameo.textContent).toContain("cameo");
    expect(cameo.textContent).toContain("unnamed");
    expect(cameo.getAttribute("data-issue-character")).not.toBe("none");
    expect(cameo.getAttribute("data-issue-character-source")).toBe("gcd");

    // The villain has no character row: it prints, and there is nothing to open.
    const unresolvable = listed[1]!;
    expect(unresolvable.getAttribute("data-issue-character")).toBe("none");
    expect(unresolvable.querySelector("button")).toBeNull();
    expect(unresolvable.querySelector("a")).toBeNull();
    expect(unresolvable.textContent).toContain("villain");
    expect(detail.characters[1]!.canonical_character_id).toBeNull();
    expect(unresolvable.getAttribute("data-issue-character-source")).toBe("gcd");

    // D68b: the story text's rows first, then ComicVine's, one label between them.
    expect(issue428Gcd).toBeGreaterThan(0);
    const text = listed.slice(0, issue428Gcd);
    const credits = listed.slice(issue428Gcd);
    expect(text.map((chip) => chip.getAttribute("data-issue-character-source"))).toEqual(
      text.map(() => "gcd"),
    );
    expect(credits.length).toBeGreaterThan(1);
    expect(
      credits.map((chip) => chip.getAttribute("data-issue-character-source")),
    ).toEqual(credits.map(() => "comicvine"));
    // Every ComicVine row has a character to open, and D114 made that opening an
    // address rather than a button: nobody is listed twice.
    for (const credit of credits) {
      const id = credit.getAttribute("data-issue-character");
      expect(id).not.toBe("none");
      expect(credit.querySelector("a")?.getAttribute("href")).toBe(`#/characters/${id}`);
    }
    const openedIds = credits
      .map((chip) => chip.getAttribute("data-issue-character"))
      .concat(
        text
          .map((chip) => chip.getAttribute("data-issue-character"))
          .filter((id) => id !== "none"),
      );
    expect(new Set(openedIds).size).toBe(openedIds.length);

    // The one word that tells the reader where the second run came from: it sits
    // after the text's rows and before the first credit, not on any chip.
    const sourceLabel = opened.querySelector<HTMLElement>(
      "[data-issue-character-source-label]",
    );
    expect(sourceLabel?.textContent).toBe("ComicVine");
    expect(sourceLabel?.getAttribute("data-issue-character-source-label")).toBe(
      "comicvine",
    );
    expect(cameo.textContent).not.toContain("ComicVine");
    expect(credits[0]!.textContent).not.toContain("ComicVine");
    if (sourceLabel) {
      const order = opened.querySelector("[data-characters]")!;
      const all = Array.from(order.querySelectorAll("*"));
      expect(all.indexOf(sourceLabel)).toBeGreaterThan(all.indexOf(cameo));
      expect(all.indexOf(sourceLabel)).toBeLessThan(all.indexOf(credits[0]!));
    }

    // And the names the issue's structured rows used to give are not on the page.
    for (const gone of issue428Gone) {
      expect(opened.querySelector("[data-characters]")?.textContent).not.toContain(
        gone,
      );
    }
    process.stdout.write(`REQUESTS ${JSON.stringify(recorded)}\n`);
  }, 300_000);
});

/**
 * D71: a ComicVine-only issue has a Volume door like any other.
 *
 * An issue can belong to a published volume that the catalogue never made a series
 * row for — the crosswalk is built from shelf reads, and these reads came straight
 * from ComicVine. The page is addressed by the ComicVine volume id either way, so
 * the door is there — one line of small dim text above the title, holding the volume's
 * own name (D145 moved it there from the button beside Back and from the date line).
 * Read-only: this render marks nothing and owns nothing.
 */
/**
 * D145: the volume is one line of small dim text above the title, not a button.
 *
 * The owner's report: "the volume link on the issue detail page shouldn't be a button —
 * smaller text than the issue title/number, above them, volume name as a link". The page
 * used to state it twice and both were control-shaped: a `Volume` button beside Back, and
 * the series name inside the date line under the title. This is the shape now — one line
 * above the title, the volume's own name as the link, pattern 7's hover accent, and no
 * chrome on it.
 */
describe("D145: the volume line above the title", () => {
  it("names the volume as a link above the title, with no button chrome", async () => {
    at(`#/issues/${cvOnlyIssue}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const opened = await wait(() => ready(view.container));

    const line = opened.querySelector<HTMLElement>("[data-issue-volume-line]")!;
    expect(line).not.toBeNull();
    const door = line.querySelector<HTMLAnchorElement>("a[data-issue-volume]")!;
    // The text is the volume's name, not the word "Volume".
    expect(door.textContent).toBe(cvOnlySeries);
    expect(door.getAttribute("href")).toBe(`#/volumes/${cvOnlyVolume}`);

    // Not a button: an anchor, no secondary-button chrome (the border and the padding
    // that made the old door look like the Back button beside it), and no ARIA role
    // turning it into a control.
    expect(door.tagName).toBe("A");
    expect(door.getAttribute("role")).toBeNull();
    expect(door.className).not.toContain("border");
    expect(door.className).not.toContain("px-");

    // One door, in one place: the date line under the title no longer repeats the name.
    expect(opened.querySelectorAll("[data-issue-volume]")).toHaveLength(1);
    expect(opened.querySelector("[data-issue-dates]")?.textContent).not.toContain(
      cvOnlySeries,
    );

    // Above the title: the hero heading comes after this line in document order, and the
    // line is the smaller role — `text-xs` against the approved hero role.
    const title = opened.querySelector("h1")!;
    expect(
      line.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(line.className).toContain("text-xs");
    expect(line.className).toContain("text-dim");
    expect(title.className).toContain(heroTitleFor(title.textContent ?? "", false));
  }, 240_000);
});

describe("D71: a CV-only issue still opens its volume", () => {
  it("puts the volume's name, as a link, above the title", async () => {
    const user = userEvent.setup();
    at(`#/issues/${cvOnlyIssue}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const opened = await wait(() => ready(view.container));

    const detail = await fetchIssueDetail(cvOnlyIssue);
    expect(detail.cv_volume_id).toBe(cvOnlyVolume);
    expect(detail.series_name).toBe(cvOnlySeries);

    const door = opened.querySelector<HTMLElement>("[data-issue-volume]")!;
    expect(door.textContent).toBe(cvOnlySeries);
    expect(door.getAttribute("href")).toBe(`#/volumes/${cvOnlyVolume}`);

    await user.click(door);
    await wait(() =>
      expect(window.location.hash).toBe(`#/volumes/${cvOnlyVolume}`),
    );
    await wait(() => {
      if (!view.container.querySelector('[data-view-panel="volume"]')) {
        throw new Error("the volume page did not open");
      }
    });

    process.stdout.write(`REQUESTS ${JSON.stringify(recorded)}\n`);
  }, 240_000);

  // D135: the header answers the question "On shelf" does not — is this issue already
  // collected in a book you own? One State badge beside the shelf badge, and nothing at
  // all when no owned book reprints it.
  it.skipIf(ownedCollections === "")(
    "D135: the header says Owned when a collection you own reprints the issue",
    async () => {
      at(`#/issues/${issueId}`);
      const view = render(<LibraryPage data={await fetchLibrary()} />);
      const opened = await wait(() => ready(view.container));

      // The chip is the header's: a row's own toggle carries data-owned-toggle, and
      // an owned row carries data-owned too, so the attribute alone would not say
      // which one this is.
      const chips = Array.from(
        opened.querySelectorAll<HTMLElement>(
          '[data-owned="true"]:not([data-owned-toggle]):not([data-owned-elsewhere])',
        ),
      );
      if (ownedCollections === "0") {
        expect(chips, "the header draws Owned with no owned collection").toHaveLength(0);
      } else {
        expect(chips).toHaveLength(1);
        const chip = chips[0]!;
        expect(chip.textContent?.trim()).toBe("Owned");
        // Beside "On shelf", in the header — not inside a Collected-in row.
        expect(opened.querySelector('[data-on-shelf="true"]')).not.toBeNull();
        expect(chip.closest("[data-issue-edition]")).toBeNull();
        // D135: the header badge is the approved State badge — an inline icon
        // label with no pill and no uppercase role.
        for (const token of [
          "inline-flex",
          "items-center",
          "gap-1.5",
          "text-[0.68rem]",
          "font-medium",
        ]) {
          expect(chip.classList.contains(token), `the badge is missing ${token}`).toBe(true);
        }
        expect(chip.className).not.toContain("uppercase");
        expect(chip.querySelector("svg")).not.toBeNull();
      }
      process.stdout.write(`REQUESTS ${JSON.stringify(recorded)}\n`);
    },
    120_000,
  );
});

/**
 * D187: a credit names the story it came from, when the issue has several.
 *
 * 52 #8 is the owner's case: its cast is two stories — "Thief" and the "History of the
 * DCU: Part 7" backup a TPB cuts — so each name says which one it belongs to, and Jason
 * Todd is printed under the history feature rather than as a fact about the issue. An
 * issue with a single content story says nothing: the cast is obviously that story, and
 * the API sends no title at all, so this checks both sides of that rule over HTTP.
 */
describe("D187: the cast names its story when the issue has several", () => {
  it("groups 52 #8's names under their two stories", async () => {
    at("#/issues/15");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const cast = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-characters]");
      if (!found?.querySelector("[data-issue-character]")) {
        throw new Error("the cast never rendered");
      }
      return found;
    });

    // D94's twelve-chip cap keeps the history feature's cast behind "Show all": the
    // first twelve names of 52 #8 are all "Thief". The reader asks for the rest.
    const showAll = cast.querySelector<HTMLElement>("[data-show-characters]");
    expect(showAll, "52 #8's cast is short enough that the cap hid nothing").not.toBeNull();
    await userEvent.setup().click(showAll!);

    const headings = await wait(() => {
      const found = Array.from(
        cast.querySelectorAll<HTMLElement>("[data-story-heading]"),
      ).map((heading) => heading.textContent);
      if (found.length < 2) throw new Error("the second story never rendered");
      return found;
    });
    expect(headings).toEqual(["Thief", "History of the DCU: Part 7"]);

    // Every GCD chip under the history heading says so, and carries it on its own row.
    const history = cast.querySelector<HTMLElement>(
      '[data-issue-cast-group="History of the DCU: Part 7"]',
    )!;
    expect(history).not.toBeNull();
    const names = Array.from(
      history.querySelectorAll<HTMLElement>("[data-issue-character]"),
    ).map((element) => element.dataset.issueCharacterName);
    expect(names).toContain("Jason Todd");
    for (const element of Array.from(
      history.querySelectorAll<HTMLElement>("[data-issue-character]"),
    )) {
      expect(element.dataset.issueCharacterSource).toBe("gcd");
      expect(element.dataset.issueCharacterStory).toBe("History of the DCU: Part 7");
    }

    // The publisher's run is not a story, so its chips carry no story label at all.
    for (const element of Array.from(
      cast.querySelectorAll<HTMLElement>('[data-issue-character-source="comicvine"]'),
    )) {
      expect(element.dataset.issueCharacterStory).toBeUndefined();
    }

    // A phone draws the same stacked blocks: nothing here waits for 48rem.
    for (const node of Array.from(cast.querySelectorAll<HTMLElement>("[data-issue-cast-group]"))) {
      expect(node.className).toContain("flex-col");
      expect(node.className).not.toContain("@min-[48rem]");
    }
  }, 180_000);

  it("says nothing on an issue whose stories are one story", async () => {
    const user = userEvent.setup();
    at("#/issues/3310");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const cast = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-characters]");
      if (!found?.querySelector("[data-issue-character]")) {
        throw new Error("the cast never rendered");
      }
      return found;
    });
    // Infinite Crisis #7: 287 names, one content story. No heading, no label, no change.
    expect(cast.querySelector("[data-story-heading]")).toBeNull();
    expect(cast.querySelector("[data-issue-cast-group]")).toBeNull();
    expect(cast.querySelector("[data-issue-character-story]")).toBeNull();
    // D188: the story's own billing sits `ml-1.5` off the name it qualifies instead
    // of running into it. The page opens with the names it knows best — none of them
    // cameos — so the 287-name list is opened first, where 166 chips carry a role.
    if (cast.querySelector("[data-issue-character-tag]") === null) {
      const more = cast.querySelector<HTMLElement>("[data-show-characters]");
      expect(more).not.toBeNull();
      await user.click(more!);
      await wait(() => {
        if (cast.querySelector("[data-issue-character-tag]") === null) {
          throw new Error("no role tag after opening the whole cast");
        }
        return true;
      });
    }
    const tags = Array.from(
      cast.querySelectorAll<HTMLElement>("[data-issue-character-tag]"),
    );
    expect(tags.length).toBeGreaterThan(0);
    for (const tag of tags) {
      expect(tag.className).toContain("ml-1.5");
      expect(tag.className).toContain("text-[0.65rem]");
      // After the name, not before it.
      expect(tag.parentElement?.querySelector("span")?.textContent).toBeTruthy();
    }
    expect(tags[0].textContent).toBe("cameo");
  }, 180_000);
});
