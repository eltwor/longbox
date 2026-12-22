/**
 * D94 done-check, the page half: the owner's issue prints its story's cast and the
 * ComicVine cast that was fetched for it, and nothing else.
 *
 * The report was `#/issues/62` (Absolute Batman #3): Aquaman printed from a "promo (ad
 * from the publisher)" story and Superman from an "in-house column", beside a comic
 * story whose cast is AI and Doctor Benjamin — and the fourteen people ComicVine
 * credits, which a fetch had stored but nothing projected. So the file proves two
 * things and refuses a third:
 *
 * - the story's own cast is printed, from GCD's wording, with no role invented;
 * - the fetched cast is printed after it, under one ComicVine label, each person once;
 * - no promo, column, advert or cover character reaches the page at all.
 *
 * Real server, real gate: the names and their source labels come over HTTP, and a
 * person printed twice would fail here. The issue and its cast are handed in by
 * `tests/test_issue_pages.py`, which has just refetched the page through a recorded
 * transport, so the list this reads is the one the fetch wrote.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { at, requireEnv } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const issueId = Number(process.env.LONGBOX_TEST_D94_ISSUE ?? "0");
//: The story text's names, in the order the story names them.
const storyNames: string[] = JSON.parse(process.env.LONGBOX_TEST_D94_STORY ?? "[]");
//: The fetched cast, which the projection wrote with source `comicvine`.
const castNames: string[] = JSON.parse(process.env.LONGBOX_TEST_D94_CAST ?? "[]");
//: What must not appear: the promo's Aquaman and the column's Superman.
const furniture: string[] = JSON.parse(
  process.env.LONGBOX_TEST_D94_FURNITURE ?? "[]",
);

type Chip = {
  name: string;
  source: string;
  id: string;
  element: HTMLElement;
};

function characters(root: HTMLElement): Chip[] {
  return Array.from(
    root.querySelectorAll<HTMLElement>("[data-issue-character]"),
  ).map((element) => ({
    name: element.dataset.issueCharacterName ?? "",
    source: element.dataset.issueCharacterSource ?? "",
    id: element.dataset.issueCharacter ?? "none",
    element,
  }));
}

/**
 * D114: the cast is a row of links, D95's rule.
 *
 * Every chip the index can name carries `#/characters/<id>` on a real anchor, a plain
 * click lands on that page, and a name the index cannot resolve stays text — because a
 * link to nowhere is worse than a name, and a link that guessed between two people who
 * share a name would open the wrong one.
 */
describe("D114: the issue page's cast opens character pages", () => {
  it("wraps each resolvable name in an anchor and leaves the rest as text", async () => {
    const user = userEvent.setup();
    at(`#/issues/${issueId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await waitFor(
      () => {
        const found = view.container.querySelector<HTMLElement>(
          '[data-view-panel="issue"]',
        );
        if (!found || !found.querySelector("[data-issue-dates]")) {
          throw new Error("the issue page is still loading");
        }
        return found;
      },
      { timeout: 30_000 },
    );

    const chips = characters(panel);
    expect(chips.length).toBeGreaterThan(0);
    let linked = 0;
    for (const chip of chips) {
      const anchor = chip.element.querySelector<HTMLAnchorElement>("a");
      if (chip.id === "none") {
        // Unresolved: the name prints, and there is nothing to open.
        expect(anchor, `${chip.name} has no page but is a link`).toBeNull();
        continue;
      }
      expect(anchor, `${chip.name} is not a link`).not.toBeNull();
      expect(anchor!.getAttribute("href")).toBe(`#/characters/${chip.id}`);
      expect(anchor!.textContent).toContain(chip.name);
      linked += 1;
    }
    expect(linked).toBeGreaterThan(0);

    // --- a plain click lands on that character's page ------------------------
    const first = chips.find((chip) => chip.id !== "none")!;
    await user.click(first.element.querySelector<HTMLAnchorElement>("a")!);
    await waitFor(
      () => expect(window.location.hash).toBe(`#/characters/${first.id}`),
      { timeout: 20_000 },
    );
    await waitFor(
      () =>
        expect(
          document.querySelector('[data-view-panel="character"]'),
        ).not.toBeNull(),
      { timeout: 20_000 },
    );
  }, 240_000);
});

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("D94: the issue page's cast is story content plus the fetched credits", () => {
  it("prints both lists, labels the source, and drops the promo and the column", async () => {
    expect(issueId).toBeGreaterThan(0);
    expect(storyNames.length).toBeGreaterThan(0);
    expect(castNames.length).toBeGreaterThan(0);

    at(`#/issues/${issueId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await waitFor(
      () => {
        const found = view.container.querySelector<HTMLElement>(
          '[data-view-panel="issue"]',
        );
        if (!found || !found.querySelector("[data-issue-dates]")) {
          throw new Error("the issue page is still loading");
        }
        return found;
      },
      { timeout: 30_000 },
    );

    const chips = characters(panel);
    const names = chips.map((chip) => chip.name);

    // --- the story's own cast, first, in the story's order -------------------
    expect(names.slice(0, storyNames.length)).toEqual(storyNames);
    for (const chip of chips.slice(0, storyNames.length)) {
      expect(chip.source).toBe("gcd");
    }

    // --- the fetched cast, after it, under one label -------------------------
    const fetched = chips.filter((chip) => chip.source === "comicvine");
    expect(fetched.map((chip) => chip.name).sort()).toEqual([...castNames].sort());
    const label = panel.querySelector<HTMLElement>(
      '[data-issue-character-source-label="comicvine"]',
    );
    expect(label, "the ComicVine half is not labelled").not.toBeNull();
    // The label sits before the first ComicVine chip and after the story's cast.
    const first = fetched[0].element;
    expect(
      label!.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    // Every person once: a name printed twice is a person counted twice.
    expect(new Set(names).size).toBe(names.length);
    const ids = chips.map((chip) => chip.id).filter((id) => id !== "none");
    expect(new Set(ids).size).toBe(ids.length);

    // --- and nothing from a promo, a column, an advert or a cover -----------
    for (const ghost of furniture) {
      expect(names).not.toContain(ghost);
      expect(panel.textContent ?? "").not.toContain(ghost);
    }

    // D170: the header prints no count line; the chips themselves are the list.
    expect(panel.querySelector("[data-issue-counts]")).toBeNull();
  }, 240_000);
});
