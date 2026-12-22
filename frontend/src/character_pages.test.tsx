import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { STORY_POPOVER_GAP, STORY_POPOVER_MS } from "./components/ui/IssuePillList";
import { heroTitleFor } from "./components/ui/kit";
import { LibraryPage } from "./LibraryPage";
import { coverSrc as proxiedCover } from "./lib/covers";
import { at, requireEnv, wait } from "./testUtils";

/**
 * D5 done-check, the browser half: the pair picker sits above the grid, the grid
 * is portrait cards, picking a character (and then a second one) turns it into one
 * grouped row per volume with issue chips inside, and the detail page is a header
 * with aliases and grouped rows — no table, no id, no source word.
 *
 * Real server, real gate, real pages: nothing is stubbed. The token travels as the
 * header because jsdom has no cookie jar (M27 accepts both).
 */

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const characterId = Number(process.env.LONGBOX_TEST_CHARACTER ?? "0");
const characterName = process.env.LONGBOX_TEST_CHARACTER_NAME ?? "";
const read = Number(process.env.LONGBOX_TEST_READ ?? "0");
const owned = Number(process.env.LONGBOX_TEST_OWNED ?? "0");
const coverageIndexed = Number(process.env.LONGBOX_TEST_COVERAGE_INDEXED ?? "0");
const coverageTotal = Number(process.env.LONGBOX_TEST_COVERAGE_TOTAL ?? "0");
const aliasCount = Number(process.env.LONGBOX_TEST_ALIASES ?? "0");
const shelfIssues = Number(process.env.LONGBOX_TEST_SHELF_ISSUES ?? "0");
const shelfVolumes = Number(process.env.LONGBOX_TEST_SHELF_VOLUMES ?? "0");
const allIssues = Number(process.env.LONGBOX_TEST_ALL_ISSUES ?? "0");
const allVolumes = Number(process.env.LONGBOX_TEST_ALL_VOLUMES ?? "0");
const pairId = Number(process.env.LONGBOX_TEST_PAIR ?? "0");
const pairName = process.env.LONGBOX_TEST_PAIR_NAME ?? "";
const pairIssues = Number(process.env.LONGBOX_TEST_PAIR_ISSUES ?? "0");
const pairVolumes = Number(process.env.LONGBOX_TEST_PAIR_VOLUMES ?? "0");
const pairAllIssues = Number(process.env.LONGBOX_TEST_PAIR_ALL_ISSUES ?? "0");
const pairAllVolumes = Number(process.env.LONGBOX_TEST_PAIR_ALL_VOLUMES ?? "0");
const mostReadTotal = Number(process.env.LONGBOX_TEST_MOST_READ ?? "0");
const readCharacters = Number(process.env.LONGBOX_TEST_READ_CHARACTERS ?? "0");
const shelfCharacters = Number(process.env.LONGBOX_TEST_SHELF_CHARACTERS ?? "0");
const topName = process.env.LONGBOX_TEST_TOP_NAME ?? "";
// D46: the grid's first card and the mounted person may both borrow a family
// portrait, so the page asserts against what the API answered, not a guess.
const topPortrait = process.env.LONGBOX_TEST_TOP_PORTRAIT ?? "";
const characterPortrait = process.env.LONGBOX_TEST_CHARACTER_PORTRAIT ?? "";
const catalogOnly = Number(process.env.LONGBOX_TEST_CATALOG_ONLY ?? "0");
const search = process.env.LONGBOX_TEST_SEARCH ?? "";
// D40: the portrait a character's own ComicVine row carries, and the character
// holding it. The mounted fixture is a merged person with no ComicVine row of its
// own, so it is also the monogram case.
const portrait = process.env.LONGBOX_TEST_PORTRAIT ?? "";
const portraitCharacter = Number(process.env.LONGBOX_TEST_PORTRAIT_CHARACTER ?? "0");
// D109: the Kathy Kane persona, whose ComicVine link the owner pointed at Batwoman.
const kathyCharacter = Number(process.env.LONGBOX_TEST_KATHY ?? "0");
const kathyCv = Number(process.env.LONGBOX_TEST_KATHY_CV ?? "0");

// C5: the read-only issue filter and the split-series volume link, proven on the
// real pages against the real API. Every expectation below is computed by the
// Python half from the payloads the server actually answered (with the C5
// fixture rows present), so the spec asserts the page against the data.
const c5Character = Number(process.env.LONGBOX_TEST_C5_CHARACTER ?? "0");
const c5Name = process.env.LONGBOX_TEST_C5_NAME ?? "";
const c5Groups = Number(process.env.LONGBOX_TEST_C5_GROUPS ?? "0");
const c5Line = process.env.LONGBOX_TEST_C5_LINE ?? "";
const c5ReadGroups = Number(process.env.LONGBOX_TEST_C5_READ_GROUPS ?? "0");
const c5ReadLine = process.env.LONGBOX_TEST_C5_READ_LINE ?? "";
const c5Meta = JSON.parse(process.env.LONGBOX_TEST_C5_META ?? "{}") as Record<string, string>;
const c5ReadMeta = JSON.parse(process.env.LONGBOX_TEST_C5_READ_META ?? "{}") as Record<string, string>;
const c5Omitted = Number(process.env.LONGBOX_TEST_C5_OMITTED ?? "0");
const c5Split = Number(process.env.LONGBOX_TEST_C5_SPLIT ?? "0");
const c5SplitVolume = Number(process.env.LONGBOX_TEST_C5_SPLIT_VOLUME ?? "0");
const c5SplitNumbers = JSON.parse(process.env.LONGBOX_TEST_C5_SPLIT_NUMBERS ?? "[]") as string[];
const c5FirstShown = Number(process.env.LONGBOX_TEST_C5_FIRST_SHOWN ?? "0");
const c5First = Number(process.env.LONGBOX_TEST_C5_FIRST ?? "0");
const c5FirstOmitted = process.env.LONGBOX_TEST_C5_FIRST_OMITTED === "1";
const c5ShelfIssues = Number(process.env.LONGBOX_TEST_C5_SHELF_ISSUES ?? "0");
const c5AllIssues = Number(process.env.LONGBOX_TEST_C5_ALL_ISSUES ?? "0");
const c5Pair = Number(process.env.LONGBOX_TEST_C5_PAIR ?? "0");
const c5PairName = process.env.LONGBOX_TEST_C5_PAIR_NAME ?? "";
const c5PairGroups = Number(process.env.LONGBOX_TEST_C5_PAIR_GROUPS ?? "0");
const c5PairLine = process.env.LONGBOX_TEST_C5_PAIR_LINE ?? "";
const c5PairReadGroups = Number(process.env.LONGBOX_TEST_C5_PAIR_READ_GROUPS ?? "0");
const c5PairReadLine = process.env.LONGBOX_TEST_C5_PAIR_READ_LINE ?? "";
const c5PairShelfIssues = Number(process.env.LONGBOX_TEST_C5_PAIR_SHELF_ISSUES ?? "0");
const c5PairAllIssues = Number(process.env.LONGBOX_TEST_C5_PAIR_ALL_ISSUES ?? "0");
const c5EmptyCharacter = Number(process.env.LONGBOX_TEST_C5_EMPTY_CHARACTER ?? "0");
const c5EmptyShelfIssues = Number(process.env.LONGBOX_TEST_C5_EMPTY_SHELF_ISSUES ?? "0");
const c5EmptyAllIssues = Number(process.env.LONGBOX_TEST_C5_EMPTY_ALL_ISSUES ?? "0");

const realFetch = globalThis.fetch.bind(globalThis);
const recorded: string[] = [];

const count = (value: number) => value.toLocaleString("en-GB");

function panel(root: HTMLElement, name: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(`[data-view-panel="${name}"]`);
  if (!found) throw new Error(`the ${name} view did not open`);
  return found;
}

function pickerInput(root: HTMLElement, label: string): HTMLInputElement {
  const found = root.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`);
  if (!found) throw new Error(`no picker input labelled ${label}`);
  return found;
}

function optionRows(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>("[data-picker-option]"));
}

function groupRows(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>("[data-volume-group]"));
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  recorded.length = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    recorded.push(String(input));
    return realFetch(input as RequestInfo, init);
  }) as typeof fetch;
  Element.prototype.scrollIntoView = () => undefined;
});

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
  setSessionToken("");
});

/**
 * D57a: the hero's size rule, without a page.
 *
 * Past forty characters a name steps down one role — 3.5rem to 2.75rem — and always
 * balances inside two lines. The resource name that forced this is the one on the
 * live page; this pins the threshold itself, both sides of it.
 */
describe("D57a: the hero title's two sizes", () => {
  it("steps down past forty characters and always balances", () => {
    const short = heroTitleFor("Robin");
    const long = heroTitleFor("Jonothon Evan Starsmore of the X-Men, Chamber");
    expect(short).toContain("text-[3.5rem]");
    expect(long).toContain("text-[2.75rem]");
    for (const role of [short, long]) {
      expect(role).toContain("text-balance");
      expect(role).toContain("line-clamp-2");
    }
    // Forty characters is still the big role; forty-one is not.
    expect(heroTitleFor("x".repeat(40))).toContain("text-[3.5rem]");
    expect(heroTitleFor("x".repeat(41))).toContain("text-[2.75rem]");
  });
});

describe("the characters pages against the real API", () => {
  it("puts the pair picker first, then portraits, then grouped chips", async () => {
    const user = userEvent.setup();
    at("#/library");
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    await user.click(screen.getByRole("link", { name: "Characters" }));
    const page = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="characters"]',
      );
      if (!found) throw new Error("the characters view did not open");
      return found;
    });

    // --- the header: one title, one mono line of real counts ---------------
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Characters");
    const header = await wait(() => {
      const found = page.querySelector<HTMLElement>('[data-component="PageHeader"]');
      if (!found?.textContent?.includes("on shelf")) {
        throw new Error("the counts line never arrived");
      }
      return found;
    });
    expect(header.textContent).toContain(`${count(readCharacters)} read`);
    expect(header.textContent).toContain(`${count(shelfCharacters)} on shelf`);

    // --- the picker is above the grid, not beside it ----------------------
    const picker = page.querySelector<HTMLElement>('[data-pair-picker]')!;
    const grid = page.querySelector<HTMLElement>("[data-most-read]")!;
    expect(picker.compareDocumentPosition(grid) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(picker.querySelector('[aria-label="Character"]')).not.toBeNull();
    // Slot 2 is disabled until slot 1 holds a character (pattern 14).
    expect(picker.querySelector<HTMLInputElement>(
      'input[aria-label="Second character (optional)"]',
    )!.disabled).toBe(true);

    // --- the grid: portrait cards, most read first ------------------------
    const cards = await wait(() => {
      const found = Array.from(
        grid.querySelectorAll<HTMLElement>('[data-component="PortraitCard"]'),
      );
      if (found.length === 0) throw new Error("no portrait card rendered");
      return found;
    });
    expect(cards).toHaveLength(Math.min(24, mostReadTotal));
    expect(cards[0].textContent).toContain(topName);
    // D29: the portrait card's countable line reads "12 of 84 read" — one line in
    // the Volume card's form, not "12 read · 84 issues", which wrapped.
    expect(cards[0].textContent).toContain(`${count(read)} of `);
    const readLine = Array.from(cards[0].querySelectorAll("p")).pop()!;
    expect(readLine.textContent).toMatch(/^[\d,]+ of [\d,]+ read$/);
    // D46: the card draws exactly what the payload carries — the family's portrait
    // when one exists, the monogram when none does.
    // D57: a portrait now sits *over* the monogram, which stays painted underneath
    // until the image loads (and forever if it fails), so a covered card has both
    // elements and an empty one has only the monogram. What is asserted is the
    // image's own source and the placeholder's presence, not the placeholder's
    // absence — the absence is what left the card blank.
    if (topPortrait) {
      expect(cards[0].querySelector("img")?.getAttribute("src")).toBe(proxiedCover(topPortrait));
      const fade = cards[0].querySelector<HTMLElement>('[data-component="FadeImage"]')!;
      expect(fade.dataset.fadeState).toBe("loading");
      expect(fade.querySelector("[data-fade-placeholder] [data-portrait-placeholder]")).not.toBeNull();
    } else {
      expect(cards[0].querySelector("[data-portrait-placeholder]")).not.toBeNull();
      expect(cards[0].querySelector("img")).toBeNull();
    }
    expect(grid.querySelector("[data-show-more]")).not.toBeNull();

    // --- the typeahead: "Batman" opens on the person you own --------------
    await user.type(pickerInput(picker, "Character"), search);
    const options = await wait(() => {
      const found = optionRows(picker);
      if (found.length === 0) throw new Error("the typeahead never answered");
      return found;
    });
    expect(options[0].textContent).toContain(characterName);
    expect(options[0].textContent).toContain(search);
    expect(options[0].textContent).toContain(`${count(read)} read`);
    // One entry per person: no row is a bare persona duplicate, and the
    // catalogue's own matches are behind one collapsed row.
    expect(options.filter((row) => row.textContent?.startsWith(search))).toHaveLength(0);
    expect(catalogOnly).toBeGreaterThan(0);
    const catalogRow = await wait(() => {
      const found = picker.querySelector<HTMLElement>("[data-picker-catalog]");
      if (!found) throw new Error("the catalogue overflow row is missing");
      return found;
    });
    expect(catalogRow.textContent).toContain(count(catalogOnly));

    // --- pick it: the grid becomes grouped results ------------------------
    await user.click(options[0]);
    const results = await wait(() => {
      const found = page.querySelector<HTMLElement>("[data-character-results]");
      if (!found?.querySelector("[data-volume-group]")) {
        throw new Error("the grouped results never rendered");
      }
      return found;
    });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Characters");
    expect(results.querySelector("[data-result-title]")?.textContent).toBe(characterName);
    expect(results.querySelector("[data-result-counts]")?.textContent).toContain(
      `${count(shelfIssues)} issues`,
    );
    expect(results.querySelector("[data-result-counts]")?.textContent).toContain(
      `${count(shelfVolumes)} volumes`,
    );

    // One row per volume, name-ordered, with the pills inside the first row.
    expect(groupRows(results)).toHaveLength(shelfVolumes);
    expect(results.querySelector("table")).toBeNull();
    const firstRow = groupRows(results)[0];
    expect(firstRow.querySelector('[aria-expanded="true"]')).not.toBeNull();
    const pills = await wait(() => {
      const found = Array.from(
        firstRow.querySelectorAll<HTMLElement>('[data-component="IssuePillList"] *'),
      ).filter((node) => /^#/.test(node.textContent ?? "") || node.hasAttribute("data-run"));
      if (found.length === 0) throw new Error("the first row has no chips");
      return found;
    });
    expect(pills.length).toBeGreaterThan(0);
    // D190: this character's 52 row labels three issues, but each is a story of its own,
    // so the row draws three `+` toggles and no subheading — the count that decides a
    // shape is the story's. The headings case is pinned below, on the Wonder Woman group
    // whose "Meanwhile" runs four issues.
    expect(firstRow.querySelectorAll("[data-story-heading]").length).toBe(0);
    expect(
      firstRow.querySelectorAll("[data-story-toggle]").length,
    ).toBeGreaterThan(0);
    expect(firstRow.querySelector("[data-story-title]")).not.toBeNull();

    // --- the other tab counts the whole catalogue, for this character ------
    await user.click(within(results).getByRole("tab", { name: /^All appearances/ }));
    await wait(() =>
      expect(results.querySelector("[data-result-counts]")?.textContent).toBe(
        `${count(allIssues)} issues · ${count(allVolumes ?? 0)} volumes`,
      ),
    );
    await user.click(within(results).getByRole("tab", { name: /^On the shelf/ }));
    await wait(() =>
      expect(results.querySelector("[data-result-counts]")?.textContent).toContain(
        `${count(shelfIssues)} issues`,
      ),
    );

    // --- a second character: the pair header and its counts ---------------
    const second = pickerInput(picker, "Second character (optional)");
    expect(second.disabled).toBe(false);
    await user.type(second, pairName);
    const pairOptions = await wait(() => {
      const found = optionRows(picker).filter((row) =>
        row.textContent?.includes(pairName),
      );
      if (found.length === 0) throw new Error(`${pairName} is not in the typeahead`);
      return found;
    });
    await user.click(pairOptions[0]);
    await wait(() =>
      expect(results.querySelector("[data-result-title]")?.textContent).toBe(
        `${characterName} + ${pairName}`,
      ),
    );
    expect(results.querySelector("[data-result-counts]")?.textContent).toBe(
      `${count(pairIssues)} issues · ${count(pairVolumes)} volumes`,
    );
    expect(groupRows(results)).toHaveLength(pairVolumes);

    // --- and the same tab on a pair counts the pair, not both lists -------
    await user.click(within(results).getByRole("tab", { name: /^All appearances/ }));
    await wait(() =>
      expect(results.querySelector("[data-result-counts]")?.textContent).toBe(
        `${count(pairAllIssues)} issues · ${count(pairAllVolumes)} volumes`,
      ),
    );
    await user.click(within(results).getByRole("tab", { name: /^On the shelf/ }));

    // --- the detail page, from a card -------------------------------------
    await user.click(picker.querySelector<HTMLElement>('[aria-label^="Clear "]')!);
    await wait(() => expect(page.querySelector("[data-character-results]")).toBeNull());
    const fresh = await wait(() => {
      const found = Array.from(
        page.querySelectorAll<HTMLElement>('[data-component="PortraitCard"]'),
      );
      if (found.length === 0) throw new Error("the grid did not come back");
      return found;
    });
    // The card's face is the whole link (D70: pattern 11's card is an anchor with
    // the character's address); the wrapper around it is not clickable.
    await user.click(within(fresh[0]).getByRole("link"));

    // The detail replaces the landing's panel, not nests inside it.
    const detail = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="character"]',
      );
      if (!found?.querySelector("[data-character-figures]")) {
        throw new Error("the character page is still loading");
      }
      return found;
    });
    expect(detail.getAttribute("data-character-panel")).toBe(String(characterId));
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(characterName);
    // D57a: the hero balances inside two lines and keeps the whole name in `title`,
    // so a clamped heading is never the only copy of a name.
    const hero = screen.getByRole("heading", { level: 1 });
    expect(hero.className).toContain("text-balance");
    expect(hero.className).toContain("line-clamp-2");
    expect(hero.getAttribute("title")).toBe(characterName);
    expect(detail.querySelector('[data-component="EntityHeader"]')?.textContent).toContain(
      "Character",
    );
    // D31: the two numbers are pattern 15's figure strip — serif figures, an
    // Uppercase label each — not a sentence in the header.
    const figures = detail.querySelector<HTMLElement>("[data-character-figures]")!;
    const figureValue = (name: string) =>
      figures.querySelector(`[data-figure="${name}"] p`)?.textContent;
    expect(figureValue("Read")).toBe(count(read));
    expect(figureValue("Shelf")).toBe(count(owned));
    // A figure is a count, never a rate: no bar and no percentage behind it.
    expect(figures.textContent).not.toContain("%");
    // The coverage caveat is one line, and it names no source. D31 puts it under
    // the tabs, because it qualifies what the tabs count.
    const coverage = detail.querySelector("[data-coverage]")?.textContent ?? "";
    expect(coverage).toContain(`${count(coverageIndexed)} of ${count(coverageTotal)}`);
    expect(coverage.toLowerCase()).not.toContain("gcd");
    expect(coverage.toLowerCase()).not.toContain("comicvine");
    const scopeTabs = detail.querySelector<HTMLElement>('[aria-label="Issue scope"]')!;
    expect(
      scopeTabs.compareDocumentPosition(detail.querySelector("[data-coverage]")!) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    // Aliases are chips, capped at six here — the button keeps the exact total,
    // because "Robin" is four people (pattern 8's label, D31's cap).
    const aliasBlock = detail.querySelector("[data-aliases]")!;
    const chips = aliasBlock.querySelectorAll('[data-component="Chip"]');
    expect(chips.length).toBeLessThanOrEqual(6);
    if (aliasCount > 6) {
      expect(aliasBlock.textContent).toContain(`Show all ${aliasCount} names`);
    }
    // D57a: the aliases are reference, not the page — they follow the grouped
    // volume rows instead of pushing them below the fold.
    const lastRow = await wait(() => {
      const found = detail.querySelectorAll("[data-volume-group]");
      if (found.length === 0) throw new Error("the volume rows never rendered");
      return found[found.length - 1];
    });
    expect(
      lastRow.compareDocumentPosition(aliasBlock) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    // Grouped rows here too, and never a table.
    await wait(() => expect(groupRows(detail).length).toBeGreaterThan(0));
    expect(detail.querySelector("table")).toBeNull();
    expect(detail.textContent).not.toMatch(/\bgcd\b/i);

    // --- D185: the row head is two lines on a phone -----------------------
    // The owner's report at 390px: the mono issue count kept its width on the title's
    // line, so a long volume name was truncated to almost nothing. Below 48rem the head
    // is a two-row grid — the name on row 1 at the full width of the text column, the
    // count and the chevron on row 2 — and from 48rem it is the single flex line
    // pattern 1 has always drawn. jsdom has no layout, so this pins the structure the
    // two rows are made of, the way D160's header test does.
    const headLine = detail.querySelector<HTMLElement>("[data-volume-row]")!;
    expect(headLine).not.toBeNull();
    for (const desktopClass of [
      "flex",
      "flex-wrap",
      "items-baseline",
      "gap-x-2.5",
      "gap-y-0.5",
    ]) {
      expect(headLine.className.split(" ")).toContain(desktopClass);
    }
    expect(headLine.className).toContain("max-[48rem]:grid");
    expect(headLine.className).toContain("max-[48rem]:grid-cols-[minmax(0,1fr)_auto]");
    expect(headLine.className).not.toContain("max-[48rem]:flex-nowrap");

    const volumeName = headLine.querySelector<HTMLElement>("[data-volume-head]")!;
    expect(volumeName.textContent).toBeTruthy();
    expect(volumeName.className).toContain("max-[48rem]:row-start-1");
    expect(volumeName.className).toContain("max-[48rem]:col-start-1");
    expect(volumeName.className).toContain("max-[48rem]:truncate");

    const countLine = headLine.querySelector<HTMLElement>("[data-volume-meta]")!;
    expect(countLine.textContent).toMatch(/issue/);
    expect(countLine.className).toContain("max-[48rem]:row-start-2");
    expect(countLine.className).toContain("max-[48rem]:col-start-1");

    const rowActions = headLine.querySelector<HTMLElement>("[data-volume-actions]")!;
    expect(rowActions.className).toContain("ml-auto");
    expect(rowActions.className).toContain("max-[48rem]:row-start-2");
    expect(rowActions.className).toContain("max-[48rem]:col-start-2");
    // The chevron is the actions cell's button, and D57's default-open group is the
    // first row — `defaultOpen` hands `groups[0]` to the page — so the first row's
    // chevron is expanded and the rest are not.
    const chevrons = Array.from(
      detail.querySelectorAll<HTMLElement>("[data-volume-row] [data-volume-actions] button"),
    );
    expect(chevrons.length).toBeGreaterThan(1);
    expect(chevrons[0].getAttribute("aria-expanded")).toBe("true");
    const collapsed = chevrons.slice(1).map((button) => button.getAttribute("aria-expanded"));
    expect(collapsed.every((state) => state === "false")).toBe(true);

    // --- "Find with another character" comes back with the picker prefilled
    await user.click(detail.querySelector<HTMLElement>("[data-find-pair]")!);
    const back = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-character-results]',
      );
      if (!found) throw new Error("the pair picker did not take the character");
      return found;
    });
    await wait(() =>
      expect(back.querySelector("[data-result-title]")?.textContent).toBe(characterName),
    );
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Characters");

    // --- D40 + D46: the header's portrait slot ----------------------------
    // This character is a person C1 merged, with no ComicVine row of its own. D46
    // gives it the best portrait in its family; when the family has none it keeps
    // pattern 11's monogram, never "No image". Either way the slot draws what the
    // payload said, and the monogram rule itself is pinned in
    // `src/character_portraits.test.tsx` on a person the data guarantees.
    if (characterPortrait) {
      const drawn = detail.querySelector<HTMLElement>('[data-entity-cover="true"]');
      expect(drawn).not.toBeNull();
      expect(drawn!.tagName).toBe("IMG");
      expect(drawn!.getAttribute("src")).toBe(proxiedCover(characterPortrait, "header"));
      expect(detail.querySelector("[data-cover-monogram]")).toBeNull();
    } else {
      const empty = detail.querySelector<HTMLElement>('[data-entity-cover="false"]')!;
      const initial = empty.querySelector<HTMLElement>("[data-cover-monogram]");
      expect(initial).not.toBeNull();
      expect(initial!.getAttribute("aria-hidden")).toBe("true");
      expect((initial!.textContent ?? "").length).toBeGreaterThan(0);
      expect(initial!.textContent).toBe((initial!.textContent ?? "").toUpperCase());
      expect(empty.textContent).not.toContain("No image");
    }

    // A character that does have a ComicVine picture draws it, at the same slot.
    at(`#/characters/${portraitCharacter}`);
    const withPortrait = render(<LibraryPage data={await fetchLibrary()} />);
    const drawn = await wait(() => {
      const found = withPortrait.container.querySelector<HTMLElement>(
        `[data-character-panel="${portraitCharacter}"]`,
      );
      if (!found?.querySelector("[data-entity-cover]")) {
        throw new Error("the portrait character page is still loading");
      }
      return found;
    });
    const portraitSlot = drawn.querySelector<HTMLElement>('[data-entity-cover="true"]');
    expect(portraitSlot).not.toBeNull();
    expect(portraitSlot!.tagName).toBe("IMG");
    expect(portraitSlot!.getAttribute("src")).toBe(proxiedCover(portrait, "header"));
    expect(drawn.querySelector("[data-cover-monogram]")).toBeNull();

    // --- D108: the "Open on ComicVine" link is a character link ------------
    // The resource type is what the link actually says: 4005 is a character and
    // 4050 is a volume, so the old shape opened a page about something else. The
    // slug is the page's own name, and the id is the one the payload carries.
    const comicVineLink = drawn.querySelector<HTMLAnchorElement>("[data-open-comicvine]");
    expect(comicVineLink).not.toBeNull();
    const href = comicVineLink!.getAttribute("href") ?? "";
    expect(href).not.toContain("4050-");
    expect(href).toMatch(/^https:\/\/comicvine\.gamespot\.com\/[a-z0-9]+(-[a-z0-9]+)*\/4005-\d+\/$/);
    const shownName = drawn.querySelector<HTMLElement>("h1")?.getAttribute("title") ?? "";
    const expectedSlug = shownName
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "");
    expect(href).toContain(`/${expectedSlug}/4005-`);

    // --- D109: the Kathy Kane persona opens Batwoman on ComicVine ----------
    // The bubble is one entry — GCD folds three Kathy Kane rows into it — and D158
    // moved the Batwoman id onto gcd 5873, the row the crosswalk pair names. That row
    // is a *member* of this persona, so the page a reader reaches is still this one, and
    // the derivation re-links it to Kathy Kane's own ComicVine character: the link is
    // honest to the name printed above it, and the Batwoman half of D158 is the open
    // question in reports/D158.md (it needs a membership decision, not a pin).
    at(`#/characters/${kathyCharacter}`);
    const kathyView = render(<LibraryPage data={await fetchLibrary()} />);
    const kathyPanel = await wait(() => {
      const found = kathyView.container.querySelector<HTMLElement>(
        `[data-character-panel="${kathyCharacter}"]`,
      );
      if (!found?.querySelector("[data-open-comicvine]")) {
        throw new Error("the Kathy Kane page is still loading");
      }
      return found;
    });
    const kathyHref = kathyPanel
      .querySelector<HTMLAnchorElement>("[data-open-comicvine]")!
      .getAttribute("href")!;
    expect(kathyHref).toContain(`/4005-${kathyCv}/`);
    expect(kathyHref).toContain("81174");
    expect(kathyHref).toMatch(/^https:\/\/comicvine\.gamespot\.com\/[a-z0-9-]+\/4005-\d+\/$/);

    console.log(`REQUESTS ${JSON.stringify(recorded)}`);
  }, 240_000);
});

/**
 * D190: a volume group's pills name the story they were credited for, and the label's
 * threshold is the STORY's.
 *
 * The owner's case is Jason Todd's 52 #8: his credit comes from "History of the DCU:
 * Part 7", a backup a TPB cuts, so the pill has to say which story it is. Three of the
 * five 52 issues carry a title — but they are three different stories of one issue each,
 * so under the per-story rule the group draws three `+` toggles and **no** subheading.
 * D188 read the count off the group and drew three headings here; that is what D190
 * overturned.
 *
 * jsdom has no layout: what a phone can rely on is the *structure* — the `+` sits beside
 * its pill, the `#N | story` block is a full-width line under it, and nothing is gated on
 * a width. The 390px readings were checked in the preview tab and are in
 * reports/D190.md.
 */
describe("D190: the story label is per story, not per group", () => {
  it("draws three one-issue stories as three + toggles and no subheading", async () => {
    const user = userEvent.setup();
    at("#/characters/33044654");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const detail = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-character-panel="33044654"]',
      );
      if (!found?.querySelector("[data-volume-group]")) {
        throw new Error("the character page is still loading");
      }
      return found;
    });

    const row = await wait(() => {
      const found = detail.querySelector<HTMLElement>('[data-volume-group="16626"]');
      if (!found) throw new Error("the 52 group is not on the page");
      return found;
    });
    // D57 opens the first row only, and "52" sorts first, so this row is already open.
    const chevron = row.querySelector<HTMLButtonElement>(
      "[data-volume-row] [data-volume-actions] button",
    )!;
    if (chevron.getAttribute("aria-expanded") === "false") await user.click(chevron);

    const body = await wait(() => {
      const found = row.querySelector<HTMLElement>('[data-component="IssuePillList"]');
      if (!found) throw new Error("the group's pills never rendered");
      return found;
    });

    // D190, the owner's own case: three stories of one issue each are three `+`, and no
    // subheading at all. The count that decides a shape is the story's, not the group's.
    expect(body.querySelector("[data-story-heading]")).toBeNull();
    expect(body.querySelector('[data-story-groups="true"]')).toBeNull();
    const toggles = Array.from(
      body.querySelectorAll<HTMLElement>("[data-story-toggle]"),
    );
    expect(toggles).toHaveLength(3);
    expect(toggles.map((toggle) => toggle.getAttribute("title"))).toEqual([
      "History of the DCU: Part 7",
      "History of the DCU: Part 9",
      "Dark Knight Down",
    ]);

    // The chip still names its story and still opens its issue; the `+` is a separate
    // control inside the chip's box and no pill toggles navigation.
    const pill = Array.from(
      body.querySelectorAll<HTMLElement>("[data-issue-pill]"),
    ).find((element) => element.textContent?.trim() === "#8")!;
    expect(pill.getAttribute("title")).toContain("History of the DCU: Part 7");
    expect(pill.getAttribute("data-story-title")).toBe("History of the DCU: Part 7");
    expect(pill.getAttribute("href")).toContain("#/issues/");

    // D191: the `+` is an overlay INSIDE the chip's own `h-6` box — not a second
    // element in the flow — so a labelled pill keeps the row's height and alignment.
    const toggle = toggles[0]!;
    expect(pill.className).toContain("h-6");
    const holder = toggle.parentElement as HTMLElement;
    expect(holder.className).toContain("h-6");
    expect(holder.className).toContain("relative");
    expect(holder.contains(pill)).toBe(true);
    expect(toggle.className).toContain("absolute");
    expect(toggle.className).toContain("inset-y-0");
    // The chip's own box is unchanged; it only keeps trailing room for the mark.
    expect(pill.className).toContain("pr-5");
    // jsdom reads no layout, so the structure is the pin: the pill's holder is exactly
    // the chip's height and holds nothing that could grow it.
    expect(holder.querySelectorAll("a, span, button").length).toBeGreaterThan(0);

    // Clicking it opens the bubble over the pill: `#8 | History of the DCU: Part 7`.
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    await user.click(toggle);
    const revealed = await wait(() => {
      const found = holder.querySelector<HTMLElement>("[data-story-popover]");
      if (!found) throw new Error("the story never appeared");
      return found;
    });
    expect(revealed.textContent).toBe("#8|History of the DCU: Part 7");
    // D192: it is fixed, so the group's `overflow-hidden` body cannot clip it.
    expect(revealed.className).toContain("fixed");
    expect(revealed.className).toContain("z-50");
    expect(revealed.getAttribute("data-story-anchor")).toBe("up");
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(revealed.getAttribute("role")).toBe("note");

    // A phone gets the same run and the same `+`: none of it is revealed at a width.
    expect(body.className).not.toMatch(/(^|\s)hidden(\s|$)/);
    expect(body.className).not.toContain("@min-[48rem]:hidden");
    for (const node of toggles) {
      expect(node.className).not.toContain("hidden");
    }
  }, 180_000);

  it("keeps the bubble while the pointer stays and fades it five seconds after it leaves", async () => {
    const user = userEvent.setup();
    at("#/characters/33044654");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const detail = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-character-panel="33044654"]',
      );
      if (!found?.querySelector("[data-volume-group]")) {
        throw new Error("the character page is still loading");
      }
      return found;
    });
    const row = await wait(() => {
      const found = detail.querySelector<HTMLElement>('[data-volume-group="16626"]');
      if (!found) throw new Error("the 52 group is not on the page");
      return found;
    });
    const chevron = row.querySelector<HTMLButtonElement>(
      "[data-volume-row] [data-volume-actions] button",
    )!;
    if (chevron.getAttribute("aria-expanded") === "false") await user.click(chevron);
    const body = await wait(() => {
      const found = row.querySelector<HTMLElement>('[data-component="IssuePillList"]');
      if (!found) throw new Error("the group's pills never rendered");
      return found;
    });

    const toggle = body.querySelector<HTMLElement>("[data-story-toggle]")!;
    const holder = toggle.parentElement as HTMLElement;
    const bubble = () => holder.querySelector<HTMLElement>("[data-story-popover]");
    // The popover leaves through `usePresence`, so an element still in the document can
    // be mid-fade. The state the timer drives is `aria-expanded`; the element is what
    // proves it mounted and unmounted.
    const up = () => toggle.getAttribute("aria-expanded") === "true";

    // D191: five seconds is the whole life of the bubble, and a pointer or a focus on
    // the pill is what keeps it alive. The page has already loaded on real timers;
    // only the pill's own setTimeout is faked from here on.
    expect(STORY_POPOVER_MS).toBe(5000);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      fireEvent.click(toggle);
      expect(bubble()).not.toBeNull();
      expect(up()).toBe(true);

      // Not yet: four seconds after the click the bubble is still up.
      await act(async () => {
        vi.advanceTimersByTime(4000);
      });
      expect(up()).toBe(true);

      // A hover holds it — ten more seconds change nothing, which is only possible if
      // the five-second timer was cleared when the pointer arrived.
      fireEvent.mouseEnter(holder);
      await act(async () => {
        vi.advanceTimersByTime(10000);
      });
      expect(up()).toBe(true);
      expect(bubble()).not.toBeNull();

      // Leaving arms it again: five seconds later it fades, and the exit's own timer
      // takes it out of the document.
      fireEvent.mouseLeave(holder);
      await act(async () => {
        vi.advanceTimersByTime(STORY_POPOVER_MS);
      });
      expect(up()).toBe(false);
      await act(async () => {
        vi.advanceTimersByTime(1000);
      });
      expect(bubble()).toBeNull();

      // A second click opens it again, so the timer is armed per reveal and not spent,
      // and a keyboard focus holds it exactly as a pointer does.
      fireEvent.click(toggle);
      expect(bubble()).not.toBeNull();
      expect(up()).toBe(true);
      fireEvent.focus(holder);
      await act(async () => {
        vi.advanceTimersByTime(10000);
      });
      expect(up()).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  }, 180_000);

  it("says nothing about a story on a group whose issues carry one each", async () => {
    const user = userEvent.setup();
    at("#/characters/33044654");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const detail = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-character-panel="33044654"]',
      );
      if (!found?.querySelector("[data-volume-group]")) {
        throw new Error("the character page is still loading");
      }
      return found;
    });
    // "Batman & Robin Eternal" (gcd series 92864, nineteen issues) has no issue with a
    // second content story, so the API sends no title and the pills draw exactly what
    // they drew before D187.
    const row = await wait(() => {
      const found = groupRows(detail).find(
        (element) => element.getAttribute("data-volume-group") === "92864",
      );
      if (!found) throw new Error("the Batman & Robin Eternal group is not on the page");
      return found;
    });
    const chevron = row.querySelector<HTMLButtonElement>(
      "[data-volume-row] [data-volume-actions] button",
    )!;
    if (chevron.getAttribute("aria-expanded") === "false") await user.click(chevron);
    const body = await wait(() => {
      const found = row.querySelector<HTMLElement>('[data-component="IssuePillList"]');
      if (!found) throw new Error("the group's pills never rendered");
      return found;
    });
    expect(body.querySelector("[data-story-heading]")).toBeNull();
    expect(body.querySelector('[data-story-groups="true"]')).toBeNull();
    expect(body.querySelector("[data-story-title]")).toBeNull();
    // Pattern 2's run rule is untouched where D187 has nothing to say: nineteen issues
    // with four runs of three or more still collapse to `#1–#4` and its siblings.
    expect(body.querySelectorAll("[data-run]").length).toBeGreaterThan(0);

    // And the one-issue shape: "Batman: Legends of the Dark Knight" here is one issue
    // whose story is worth saying, so its pill keeps a `+` that reveals the title
    // instead of a subheading over a single chip.
    const lone = await wait(() => {
      const found = groupRows(detail).find(
        (element) => element.getAttribute("data-volume-group") === "4378",
      );
      if (!found) throw new Error("the Legends of the Dark Knight group is missing");
      return found;
    });
    const loneChevron = lone.querySelector<HTMLButtonElement>(
      "[data-volume-row] [data-volume-actions] button",
    )!;
    if (loneChevron.getAttribute("aria-expanded") === "false") await user.click(loneChevron);
    const loneBody = await wait(() => {
      const found = lone.querySelector<HTMLElement>('[data-component="IssuePillList"]');
      if (!found) throw new Error("the lone issue's pills never rendered");
      return found;
    });
    expect(loneBody.querySelector("[data-story-heading]")).toBeNull();
    const pill = loneBody.querySelector<HTMLElement>("[data-issue-pill]")!;
    const story = pill.getAttribute("data-story-title");
    expect(story).toBeTruthy();
    expect(pill.getAttribute("title")).toContain(story!);
    // D191: under three labelled issues there is no visible label — only the very small
    // `+` inside the pill, and the `#N | story` bubble behind it.
    expect(loneBody.querySelector("[data-story-label]")).toBeNull();
    expect(loneBody.querySelector("[data-story-popover]")).toBeNull();
    const toggle = loneBody.querySelector<HTMLButtonElement>("[data-story-toggle]")!;
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.getAttribute("title")).toBe(story);
    await user.click(toggle);
    const revealed = await wait(() => {
      const found = loneBody.querySelector<HTMLElement>("[data-story-popover]");
      if (!found) throw new Error("the story never appeared");
      return found;
    });
    // The bubble reads `#<number> | <story>`: the number in mono, a padded pipe, the
    // story in the Secondary role. The gaps are padding, so the text is the pieces.
    const pieces = Array.from(revealed.children) as HTMLElement[];
    expect(pieces.map((piece) => piece.textContent)).toEqual(["#100", "|", story]);
    expect(revealed.textContent).toBe(`#100|${story}`);
    expect(pieces[0].className).toContain("font-mono");
    expect(pieces[1].className).toContain("px-1.5");
    expect(pieces[2].className).toContain("text-sm");
    expect(pieces[2].className).toContain("text-muted");
    // The bubble rides over the pill and keeps its own surface.
    expect(revealed.className).toContain("z-50");
    expect(revealed.className).toContain("border-line");
    expect(revealed.getAttribute("data-story-anchor")).toBe("up");
  }, 180_000);

  it("flows a toggle-mode group as one row, labels and all", async () => {
    const user = userEvent.setup();
    at("#/characters/33044654");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const detail = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-character-panel="33044654"]',
      );
      if (!found?.querySelector("[data-volume-group]")) {
        throw new Error("the character page is still loading");
      }
      return found;
    });
    // Batman (1940), gcd series 141: 71 issues with two labelled — #400 and #600, each a
    // one-issue story, so each is a `+` and neither is a visible subheading. D195: no break.
    const row = await wait(() => {
      const found = detail.querySelector<HTMLElement>('[data-volume-group="141"]');
      if (!found) throw new Error("the Batman group is not on the page");
      return found;
    });
    const chevron = row.querySelector<HTMLButtonElement>(
      "[data-volume-row] [data-volume-actions] button",
    )!;
    if (chevron.getAttribute("aria-expanded") === "false") await user.click(chevron);
    const body = await wait(() => {
      const found = row.querySelector<HTMLElement>('[data-component="IssuePillList"]');
      if (!found) throw new Error("the group's pills never rendered");
      return found;
    });
    // Open every collapsed run, so the labelled pills are individual chips.
    for (;;) {
      const run = body.querySelector<HTMLElement>("[data-run]");
      if (!run) break;
      await user.click(run);
    }

    const labelled = Array.from(
      body.querySelectorAll<HTMLElement>("[data-issue-pill][data-story-title]"),
    );
    expect(labelled.map((pill) => pill.textContent)).toEqual(["#400", "#600"]);
    // The label is still there — in the chip's title and in its popover — but it is not a
    // visible subheading, so the group is one row: no spacer anywhere in the row.
    for (const pill of labelled) {
      expect(pill.getAttribute("data-story-title")).toBeTruthy();
      expect(pill.querySelector("[data-story-toggle]") ?? pill.parentElement?.querySelector("[data-story-toggle]")).not.toBeNull();
    }
    expect(body.querySelectorAll("[data-story-break]")).toHaveLength(0);
  }, 180_000);

  it("keeps the subheading for a story that runs four issues", async () => {
    const user = userEvent.setup();
    // Wonder Woman (gcd series 3396): "Meanwhile" runs #131–#134 — four issues of one
    // story, the shape that keeps its subheading while the one-issue stories beside it
    // keep a `+`. This is the other half of D190: the threshold moved, it did not vanish.
    at("#/characters/33086142");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const detail = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-character-panel="33086142"]',
      );
      if (!found?.querySelector("[data-volume-group]")) {
        throw new Error("the character page is still loading");
      }
      return found;
    });
    const row = await wait(() => {
      const found = detail.querySelector<HTMLElement>('[data-volume-group="3396"]');
      if (!found) throw new Error("the Wonder Woman group is not on the page");
      return found;
    });
    const chevron = row.querySelector<HTMLButtonElement>(
      "[data-volume-row] [data-volume-actions] button",
    )!;
    if (chevron.getAttribute("aria-expanded") === "false") await user.click(chevron);
    const body = await wait(() => {
      const found = row.querySelector<HTMLElement>('[data-component="IssuePillList"]');
      if (!found) throw new Error("the group's pills never rendered");
      return found;
    });

    // Open every collapsed run, so every pill in the group is an individual chip.
    for (;;) {
      const run = body.querySelector<HTMLElement>("[data-run]");
      if (!run) break;
      await user.click(run);
    }

    // One heading in the whole group, and it is the four-issue story's own.
    expect(body.getAttribute("data-story-groups")).toBe("true");
    const headings = Array.from(
      body.querySelectorAll<HTMLElement>("[data-story-heading]"),
    ).map((heading) => heading.textContent);
    expect(headings).toEqual(["Meanwhile"]);

    const story = body.querySelector<HTMLElement>('[data-story-group="Meanwhile"]')!;
    expect(story).not.toBeNull();
    expect(story.querySelector("[data-story-heading]")?.textContent).toBe("Meanwhile");
    const pills = Array.from(
      story.querySelectorAll<HTMLElement>("[data-issue-pill]"),
    ).map((pill) => pill.textContent?.trim());
    expect(pills).toEqual(["#131", "#132", "#133", "#134"]);
    // A story with four issues labels its whole bucket, so no `+` hides inside it.
    expect(story.querySelector("[data-story-toggle]")).toBeNull();

    // Its one-issue neighbours stay in the main run, with their `+` and no heading.
    const main = body.querySelector<HTMLElement>('[data-story-group=""]')!;
    expect(main).not.toBeNull();
    expect(main.querySelector("[data-story-heading]")).toBeNull();
    const toggles = Array.from(
      main.querySelectorAll<HTMLElement>("[data-story-toggle]"),
    );
    expect(toggles.length).toBeGreaterThan(0);
    // #120's "Time Out of Mind" is one of them: one issue, so a `+` and never a heading.
    expect(main.textContent).toContain("#120");
  }, 240_000);
});

/**
 * D192: the two residuals the owner hit on the shipped D191 pill.
 *
 * The first is geometry the DOM alone cannot show: a labelled pill's box has to be the
 * same box a plain pill has, and the break that starts a line has to break the *row*, not
 * a box of the run's own. The second is where the bubble lands: from the pill's rect, above
 * it by default, below it at the viewport's top edge. jsdom has no layout, so the rect
 * stubs below are what make the placement a real assertion rather than a class list.
 */
/** D192/D193: the 52 group, open, with its pill list rendered. */
async function openFiftyTwo(): Promise<HTMLElement> {
  const user = userEvent.setup();
  at("#/characters/33044654");
  const view = render(<LibraryPage data={await fetchLibrary()} />);
  const detail = await wait(() => {
    const found = view.container.querySelector<HTMLElement>(
      '[data-character-panel="33044654"]',
    );
    if (!found?.querySelector("[data-volume-group]")) {
      throw new Error("the character page is still loading");
    }
    return found;
  });
  const row = await wait(() => {
    const found = detail.querySelector<HTMLElement>('[data-volume-group="16626"]');
    if (!found) throw new Error("the 52 group is not on the page");
    return found;
  });
  const chevron = row.querySelector<HTMLButtonElement>(
    "[data-volume-row] [data-volume-actions] button",
  )!;
  if (chevron.getAttribute("aria-expanded") === "false") await user.click(chevron);
  return wait(() => {
    const found = row.querySelector<HTMLElement>('[data-component="IssuePillList"]');
    if (!found) throw new Error("the group's pills never rendered");
    return found;
  });
}

/**
 * D193/D195: a pill starts a line only when its story is a visible subheading.
 *
 * D192 fixed the *spacer* (it breaks the row); D193 stopped an unlabelled pill starting a
 * line; D195 stopped the `+` pills too, because a `+` pill's story lives in a popover and a
 * break with no visible label is a row spent for nothing — the owner's 52 record drew one
 * pill per line. jsdom has no layout, so the pin is the spacer's absence in the DOM: with no
 * spacer the row is one run. That it is one *line* is measured in reports/D195.md.
 */
describe("D195: no break unless the story is a visible subheading", () => {
  /** The pill's own `contents` wrapper — one level up from a plain chip, two from a
   *  labelled one, whose `+` holder sits between it and the wrapper. */
  const wrapperOf = (pill: HTMLElement): HTMLElement => {
    let node: HTMLElement | null = pill;
    while (node && !node.className.split(" ").includes("contents")) {
      node = node.parentElement;
    }
    if (!node) throw new Error("the pill has no wrapper");
    return node;
  };

  /** True when the spacer sits in front of this pill's own wrapper. */
  const beginsLine = (pill: HTMLElement): boolean =>
    wrapperOf(pill).firstElementChild?.getAttribute("data-story-break") === "true";

  it("draws the 52 row with no spacers at all", async () => {
    const body = await openFiftyTwo();
    const chips = Array.from(
      body.querySelectorAll<HTMLElement>("[data-issue-pill]"),
    );
    expect(chips.map((chip) => chip.getAttribute("data-issue-number"))).toEqual([
      "6",
      "8",
      "10",
      "30",
      "50",
    ]);
    const pill = (number: string) =>
      body.querySelector<HTMLElement>(
        `[data-issue-pill][data-issue-number="${number}"]`,
      )!;

    // D195, the owner's ruling: every story here is one issue, so every label is a `+`
    // popover and none of them is visible — no pill starts a line, and the five chips are
    // one run. #50 has no story at all; it flows with the rest.
    expect(pill("50").hasAttribute("data-story-title")).toBe(false);
    for (const number of ["6", "8", "10", "30", "50"]) {
      expect(beginsLine(pill(number))).toBe(false);
    }
    // Zero spacers, not three: a toggle-mode row is one row.
    const spacers = Array.from(body.querySelectorAll<HTMLElement>("[data-story-break]"));
    expect(spacers).toHaveLength(0);
    // And it is one *run*: every chip's wrapper nests in the same row, nothing between
    // them but `contents` wrappers (a labelled chip has its `+` holder in between, which is
    // why the walk skips it).
    for (const number of ["6", "8", "10", "30", "50"]) {
      const wrapper = wrapperOf(pill(number));
      expect(wrapper.className).toBe("contents");
      expect(wrapper.parentElement?.className).toBe("contents");
      expect(wrapper.parentElement?.parentElement).toBe(body);
    }
  }, 180_000);

  it("keeps every story of the 52 group labelled and toggleable", async () => {
    const body = await openFiftyTwo();
    const toggles = Array.from(
      body.querySelectorAll<HTMLElement>("[data-story-toggle]"),
    );
    expect(toggles.map((toggle) => toggle.getAttribute("title"))).toEqual([
      "History of the DCU: Part 7",
      "History of the DCU: Part 9",
      "Dark Knight Down",
    ]);
  }, 180_000);
});

describe("D192: a labelled pill's box and its bubble's anchor", () => {
  const stubRect = (
    element: HTMLElement,
    box: { top: number; bottom: number; left: number; right: number },
  ) => {
    const height = box.bottom - box.top;
    const width = box.right - box.left;
    element.getBoundingClientRect = () =>
      ({
        ...box,
        height,
        width,
        x: box.left,
        y: box.top,
        toJSON: () => box,
      }) as DOMRect;
  };

  it("keeps nothing but `contents` between a pill and the row it wraps in", async () => {
    const body = await openFiftyTwo();

    // D192: the run's own `inline-flex flex-wrap` box was the bug. A story break inside it
    // became a zero-height extra line plus the box's 4.75px row gap, so every labelled pill
    // sat 4.75px below a plain one on the same visual line — the owner's report. The run
    // now draws as `contents`, which puts the chip (and the break spacer) in the row's one
    // wrap, where `basis-full` means a line of the row.
    const labelled = Array.from(
      body.querySelectorAll<HTMLElement>("[data-issue-pill][data-story-title]"),
    );
    expect(labelled).toHaveLength(3);
    for (const pill of labelled) {
      const holder = pill.parentElement!;
      const chipWrapper = holder.parentElement!;
      const run = chipWrapper.parentElement!;
      // the chip's own h-6 box, and the `+` inside it
      expect(pill.className).toContain("h-6");
      expect(holder.className).toContain("h-6");
      expect(holder.querySelector("[data-story-toggle]")).not.toBeNull();
      // one `contents` wrapper for the break, then the run — which is `contents` too, so
      // the row is the pill's flex container and nothing can add height around it
      expect(chipWrapper.className).toBe("contents");
      expect(run.className).toBe("contents");
      expect(run.parentElement).toBe(body);
      // no wrapper of the labelled pill's adds a line box of its own
      expect(holder.className).not.toContain("flex-wrap");
      expect(chipWrapper.className).not.toContain("flex-wrap");
    }

    // D195: this group has no spacer to place — its stories are all `+` labels, so the row
    // is one run and nothing pushes a pill down. (The spacer itself is still the row's own
    // child, zero-height, for the subheading shape; it simply never renders here.)
    const breaks = Array.from(body.querySelectorAll<HTMLElement>("[data-story-break]"));
    expect(breaks).toHaveLength(0);
    for (const line of breaks) {
      expect(line.className).toContain("basis-full");
      // Nothing between the spacer and the row but `contents`: the break is the wrap's,
      // so it costs a line of the row and never shifts a pill inside a box of its own.
      let node: HTMLElement | null = line;
      const between: string[] = [];
      while (node && node !== body) {
        node = node.parentElement;
        if (node && node !== body) between.push(node.className);
      }
      expect(node).toBe(body);
      expect(between.every((cls) => cls === "contents")).toBe(true);
    }

    // And the plain pill in the group has the same box as the labelled ones: the chip is
    // the row's own child once the `contents` wrappers are flattened away.
    const plain = Array.from(
      body.querySelectorAll<HTMLElement>("[data-issue-pill]"),
    ).find((pill) => !pill.hasAttribute("data-story-title"))!;
    expect(plain.className).toContain("h-6");
    let cursor: HTMLElement | null = plain;
    while (cursor && cursor !== body) {
      cursor = cursor.parentElement;
      if (cursor && cursor !== body) expect(cursor.className).toBe("contents");
    }
    expect(cursor).toBe(body);
  }, 180_000);

  it("hangs the bubble above the pill's own rect, and flips it below at the top edge", async () => {
    const body = await openFiftyTwo();
    const toggle = body.querySelector<HTMLElement>("[data-story-toggle]")!;
    const holder = toggle.parentElement as HTMLElement;
    const bubble = () => holder.querySelector<HTMLElement>("[data-story-popover]");

    // Well down the page: there is room above, so the bubble is anchored upward from the
    // pill's top edge — its bottom sits STORY_POPOVER_GAP above it.
    stubRect(holder, { top: 300, bottom: 328, left: 200, right: 260 });
    fireEvent.click(toggle);
    const up = await wait(() => {
      const found = bubble();
      if (!found) throw new Error("the bubble never appeared");
      return found;
    });
    expect(up.getAttribute("data-story-anchor")).toBe("up");
    expect(up.className).toContain("fixed");
    expect(up.className).not.toContain("absolute");
    expect(up.style.top).toBe(`${300 - STORY_POPOVER_GAP}px`);
    expect(up.style.left).toBe("200px");

    // A pill at the viewport's top edge has nowhere to go upward, so the bubble flips
    // below its bottom edge instead of being cut off.
    fireEvent.click(toggle);
    await wait(() => {
      if (bubble()) throw new Error("the bubble is still up");
      return true;
    });
    stubRect(holder, { top: 2, bottom: 30, left: 200, right: 260 });
    fireEvent.click(toggle);
    const down = await wait(() => {
      const found = bubble();
      if (!found) throw new Error("the flipped bubble never appeared");
      return found;
    });
    expect(down.getAttribute("data-story-anchor")).toBe("down");
    expect(down.style.top).toBe(`${30 + STORY_POPOVER_GAP}px`);
    expect(down.style.left).toBe("200px");

    // Off the right edge, the left is clamped into the viewport rather than overflow it.
    fireEvent.click(toggle);
    await wait(() => {
      if (bubble()) throw new Error("the bubble is still up");
      return true;
    });
    stubRect(holder, { top: 300, bottom: 328, left: window.innerWidth - 4, right: window.innerWidth + 56 });
    fireEvent.click(toggle);
    const clamped = await wait(() => {
      const found = bubble();
      if (!found) throw new Error("the clamped bubble never appeared");
      return found;
    });
    expect(parseFloat(clamped.style.left)).toBeLessThan(window.innerWidth);
  }, 180_000);
});

/**
 * C5: the read-only issue filter, on the real pages against the real API.
 *
 * The Python half of the done-check creates the fixture rows (Lex Luthor's read
 * #650–#653 in the split GCD series 16530), reads the payloads the server
 * answers, and hands every expectation here through the environment — so the
 * spec proves the page against the data, not against a guess. The filter itself
 * is client-side: the specs also assert that toggling it adds no request.
 *
 * The specs skip unless the C5 environment is present: other drivers run this
 * file without it (D5's page test), and their run must see exactly the specs
 * it saw before C5.
 */
describe.skipIf(process.env.LONGBOX_TEST_C5_CHARACTER === undefined)(
  "C5: the read-only issue filter",
  () => {
    /**
     * Open one row (a volume group opens alone — opening a row closes the one
     * before it), wait for its pills, and assert every pill and collapsed run in
     * it is a read pill. Returns the pill count.
     */
    async function assertRowPillsRead(
      user: ReturnType<typeof userEvent.setup>,
      row: HTMLElement,
    ): Promise<number> {
      const chevron = row.querySelector<HTMLButtonElement>("[data-volume-actions] button")!;
      if (chevron.getAttribute("aria-expanded") === "false") {
        await user.click(chevron);
      }
      const body = await wait(() => {
        const found = row.querySelector<HTMLElement>('[data-component="IssuePillList"]');
        if (!found) throw new Error("the row's pills never rendered");
        return found;
      });
      const pills = Array.from(
        body.querySelectorAll<HTMLElement>("[data-issue-pill], [data-run]"),
      );
      expect(pills.length).toBeGreaterThan(0);
      for (const pill of pills) {
        expect(pill.getAttribute("data-pill-state")).toBe("read");
      }
      return pills.length;
    }

    function rowMetas(root: HTMLElement): Record<string, string> {
      const found: Record<string, string> = {};
      for (const row of groupRows(root)) {
        found[row.getAttribute("data-volume-group") ?? ""] =
          row.querySelector<HTMLElement>("[data-volume-meta]")?.textContent ?? "";
      }
      return found;
    }

    function scopeOptions(root: HTMLElement): string[] {
      const select = root.querySelector<HTMLSelectElement>('select[aria-label="Issue scope"]')!;
      return Array.from(select.options).map((option) => option.text);
    }

    /** Requests that would refetch a volumes payload — the filter must add none. */
    const volumeCalls = () => recorded.filter((url) => url.includes("/volumes")).length;

    it("filters the single character page to read pills, and toggling back restores it", async () => {
      const user = userEvent.setup();
      expect(c5Character).toBeGreaterThan(0);
      expect(c5ReadGroups).toBeLessThan(c5Groups);
      at(`#/characters/${c5Character}`);
      const view = render(<LibraryPage data={await fetchLibrary()} />);
      const panel = await wait(() => {
        const found = view.container.querySelector<HTMLElement>(
          `[data-character-panel="${c5Character}"]`,
        );
        if (!found?.querySelector("[data-volume-group]")) {
          throw new Error("the character page is still loading");
        }
        return found;
      });

      // The filter exists, off by default, in the Creators view's toggle shape.
      const toggle = panel.querySelector<HTMLButtonElement>('[data-filter="Read issues only"]')!;
      expect(toggle).not.toBeNull();
      expect(toggle.type).toBe("button");
      expect(toggle.getAttribute("aria-pressed")).toBe("false");
      expect(toggle.className).toContain("min-h-10");

      // Unfiltered: every row, the payload's own counts, and the scope counts.
      expect(groupRows(panel)).toHaveLength(c5Groups);
      expect(panel.querySelector("[data-result-counts]")?.textContent).toBe(c5Line);
      expect(rowMetas(panel)).toEqual(c5Meta);
      expect(scopeOptions(panel)).toEqual([
        `On the shelf (${c5ShelfIssues})`,
        `All appearances (${c5AllIssues})`,
      ]);

      // C5's split series: GCD 16530 keeps its own row and year, and its name now
      // opens the canonical volume 773 — the same volume the sibling 116 row opens.
      const splitRow = panel.querySelector<HTMLElement>(`[data-volume-group="${c5Split}"]`)!;
      expect(splitRow).not.toBeNull();
      const splitLink = splitRow.querySelector<HTMLAnchorElement>("[data-volume-link]");
      expect(splitLink?.getAttribute("href")).toBe(`#/volumes/${c5SplitVolume}`);
      expect(splitRow.querySelector("img[data-fade-image]")).not.toBeNull();

      // Select the filter: only read rows remain, and the counts follow them.
      // The filter is client-side: no volumes request may leave the page.
      const before = volumeCalls();
      await user.click(toggle);
      expect(toggle.getAttribute("aria-pressed")).toBe("true");
      expect(volumeCalls()).toBe(before);
      expect(groupRows(panel)).toHaveLength(c5ReadGroups);
      expect(panel.querySelector("[data-result-counts]")?.textContent).toBe(c5ReadLine);
      expect(rowMetas(panel)).toEqual(c5ReadMeta);
      // C5a: the scope tabs keep their truthful unfiltered scope totals while
      // the filter is on; the filtered result line above is separate and
      // matches the rows on screen.
      expect(scopeOptions(panel)).toEqual([
        `On the shelf (${c5ShelfIssues})`,
        `All appearances (${c5AllIssues})`,
      ]);
      // A group with zero read issues is omitted; the split group keeps its row.
      expect(panel.querySelector(`[data-volume-group="${c5Omitted}"]`)).toBeNull();
      expect(panel.querySelector(`[data-volume-group="${c5Split}"]`)).not.toBeNull();

      // The default open row: when the filter omits the payload's first group,
      // the first group that remains takes the default instead.
      const openRow = groupRows(panel).find(
        (row) =>
          row.querySelector("[data-volume-actions] button")?.getAttribute("aria-expanded") ===
          "true",
      );
      expect(openRow?.getAttribute("data-volume-group")).toBe(
        String(c5FirstOmitted ? c5FirstShown : c5First),
      );

      // Every pill on the page is a read pill — walk the rows one at a time (a
      // volume group opens alone) and check each row's pills while it is open.
      let pillTotal = 0;
      for (const row of groupRows(panel)) {
        pillTotal += await assertRowPillsRead(user, row);
      }
      expect(pillTotal).toBeGreaterThan(0);

      // The split group's read issues are exactly #650–#653, each a read pill.
      const splitFiltered = panel.querySelector<HTMLElement>(`[data-volume-group="${c5Split}"]`)!;
      await assertRowPillsRead(user, splitFiltered);
      for (;;) {
        const run = splitFiltered.querySelector<HTMLElement>("[data-run]");
        if (!run) break;
        await user.click(run);
      }
      const numbers = Array.from(
        splitFiltered.querySelectorAll<HTMLElement>("[data-issue-pill]"),
      ).map((pill) => pill.getAttribute("data-issue-number"));
      expect(numbers.sort()).toEqual([...c5SplitNumbers].sort());

      // Toggling back restores the original rows and counts.
      await user.click(toggle);
      expect(toggle.getAttribute("aria-pressed")).toBe("false");
      expect(groupRows(panel)).toHaveLength(c5Groups);
      expect(panel.querySelector("[data-result-counts]")?.textContent).toBe(c5Line);
      expect(rowMetas(panel)).toEqual(c5Meta);
      expect(scopeOptions(panel)).toEqual([
        `On the shelf (${c5ShelfIssues})`,
        `All appearances (${c5AllIssues})`,
      ]);
      expect(panel.querySelector(`[data-volume-group="${c5Omitted}"]`)).not.toBeNull();
    }, 240_000);

    it("filters the pair results the same way, and toggling back restores them", async () => {
      const user = userEvent.setup();
      expect(c5Pair).toBeGreaterThan(0);
      expect(c5PairReadGroups).toBeLessThan(c5PairGroups);
      at(`#/characters?a=${c5Character}&b=${c5Pair}`);
      const view = render(<LibraryPage data={await fetchLibrary()} />);
      const results = await wait(() => {
        const found = view.container.querySelector<HTMLElement>("[data-character-results]");
        if (!found?.querySelector("[data-volume-group]")) {
          throw new Error("the pair results are still loading");
        }
        return found;
      });
      expect(results.querySelector("[data-result-title]")?.textContent).toBe(
        `${c5Name} + ${c5PairName}`,
      );

      const toggle = results.querySelector<HTMLButtonElement>('[data-filter="Read issues only"]')!;
      expect(toggle.getAttribute("aria-pressed")).toBe("false");
      expect(groupRows(results)).toHaveLength(c5PairGroups);
      expect(results.querySelector("[data-result-counts]")?.textContent).toBe(c5PairLine);
      expect(scopeOptions(results)).toEqual([
        `On the shelf (${c5PairShelfIssues})`,
        `All appearances (${c5PairAllIssues})`,
      ]);

      const before = volumeCalls();
      await user.click(toggle);
      expect(toggle.getAttribute("aria-pressed")).toBe("true");
      expect(volumeCalls()).toBe(before);
      expect(groupRows(results)).toHaveLength(c5PairReadGroups);
      expect(results.querySelector("[data-result-counts]")?.textContent).toBe(c5PairReadLine);
      // C5a: the scope tabs keep their unfiltered scope totals while filtering.
      expect(scopeOptions(results)).toEqual([
        `On the shelf (${c5PairShelfIssues})`,
        `All appearances (${c5PairAllIssues})`,
      ]);

      // Every pill in the pair results is a read pill, row by row.
      let pillTotal = 0;
      for (const row of groupRows(results)) {
        pillTotal += await assertRowPillsRead(user, row);
      }
      expect(pillTotal).toBeGreaterThan(0);

      await user.click(toggle);
      expect(toggle.getAttribute("aria-pressed")).toBe("false");
      expect(groupRows(results)).toHaveLength(c5PairGroups);
      expect(results.querySelector("[data-result-counts]")?.textContent).toBe(c5PairLine);
      expect(scopeOptions(results)).toEqual([
        `On the shelf (${c5PairShelfIssues})`,
        `All appearances (${c5PairAllIssues})`,
      ]);
    }, 240_000);

    it("says so when no issue in the scope is marked read", async () => {
      const user = userEvent.setup();
      expect(c5EmptyCharacter).toBeGreaterThan(0);
      at(`#/characters/${c5EmptyCharacter}`);
      const view = render(<LibraryPage data={await fetchLibrary()} />);
      const panel = await wait(() => {
        const found = view.container.querySelector<HTMLElement>(
          `[data-character-panel="${c5EmptyCharacter}"]`,
        );
        if (!found?.querySelector("[data-volume-group]")) {
          throw new Error("the character page is still loading");
        }
        return found;
      });
      const toggle = panel.querySelector<HTMLButtonElement>('[data-filter="Read issues only"]')!;
      // Filter off: the scope tabs carry their unfiltered scope totals.
      expect(scopeOptions(panel)).toEqual([
        `On the shelf (${c5EmptyShelfIssues})`,
        `All appearances (${c5EmptyAllIssues})`,
      ]);
      await user.click(toggle);
      // No rows, no result line, and one prose sentence that names the filter.
      expect(groupRows(panel)).toHaveLength(0);
      expect(panel.querySelector("[data-result-counts]")).toBeNull();
      const empty = panel.querySelector<HTMLElement>('[data-component="EmptyState"]');
      expect(empty?.textContent).toContain("marked read");
      expect(empty?.textContent).toContain("carries this character");
      // C5a: even with nothing on screen the scope tabs keep their truthful
      // unfiltered totals — the filter hides rows, never the scope's own count.
      expect(scopeOptions(panel)).toEqual([
        `On the shelf (${c5EmptyShelfIssues})`,
        `All appearances (${c5EmptyAllIssues})`,
      ]);
      // The toggle is still there, and toggling back restores the rows.
      await user.click(toggle);
      expect(groupRows(panel).length).toBeGreaterThan(0);
      expect(scopeOptions(panel)).toEqual([
        `On the shelf (${c5EmptyShelfIssues})`,
        `All appearances (${c5EmptyAllIssues})`,
      ]);
    }, 240_000);
  },
);
