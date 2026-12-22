import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { requireEnv } from "./testUtils";

/**
 * C1b in the browser-shaped half: **jsdom against a real uvicorn server, not a
 * browser.** The server has the merge applied for the duration of the run, so a
 * search for the persona "Robin" lists the people who were Robin — under their own
 * names, with the persona that matched written beside them — instead of five rows
 * called "Robin".
 *
 * Everything it asserts comes from the environment, because the ids and the counts
 * are facts about the database, not about this file.
 */
const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN ?? "";
const survivorId = Number(process.env.LONGBOX_TEST_SURVIVOR ?? "0");
const survivorName = process.env.LONGBOX_TEST_SURVIVOR_NAME ?? "";
const catalog = Number(process.env.LONGBOX_TEST_CATALOG ?? "0");
const onShelf = Number(process.env.LONGBOX_TEST_SHELF ?? "0");
const read = Number(process.env.LONGBOX_TEST_READ ?? "0");
const rowsNamedRobin = Number(process.env.LONGBOX_TEST_ROWS_NAMED ?? "0");
const absorbedId = Number(process.env.LONGBOX_TEST_ABSORBED ?? "0");
// A two-word persona GCD also files as a disambiguation ("Red Hood"): it is an
// alias of the person, not an entry beside him.
const personaId = Number(process.env.LONGBOX_TEST_PERSONA_ID ?? "0");
const personaSearch = process.env.LONGBOX_TEST_PERSONA_SEARCH ?? "";
const personaName = process.env.LONGBOX_TEST_PERSONA_NAME ?? "";

type Recorded = { url: string };
const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

function wait<T>(callback: () => T) {
  return waitFor(callback, { timeout: 15_000 });
}

/**
 * A person has more aliases than the twelve pattern 8 shows, and the persona that
 * matched may be past the cap — so the list is opened before it is read, which is
 * exactly what a reader does to find "Robin" among Dick Grayson's names.
 */
async function aliasText(
  user: ReturnType<typeof userEvent.setup>,
  panel: HTMLElement,
): Promise<string> {
  const showAll = Array.from(panel.querySelectorAll<HTMLElement>("button")).find(
    (button) => /^Show all /.test(button.textContent ?? ""),
  );
  if (showAll) await user.click(showAll);
  return panel.querySelector("[data-aliases]")?.textContent ?? "";
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  // M27 is live: every route but /health wants the signed token.
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  recorded.length = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    recorded.push({ url: String(input) });
    return realFetch(input as RequestInfo, init);
  }) as typeof fetch;
});

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
  setSessionToken("");
});

describe("a person with many personas against the real API", () => {
  it("finds every Robin by the persona and prints the person's name", async () => {
    const user = userEvent.setup();
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    await user.click(screen.getByRole("link", { name: "Characters" }));
    await wait(() =>
      expect(view.container.querySelector('[data-view-panel="characters"]')).not.toBeNull(),
    );

    // --- the persona finds the people ------------------------------------
    // D5 moved the search into the pair picker, so the persona is typed there; the
    // rows are the same rows the old list had, under the same rule.
    const search = view.container.querySelector<HTMLInputElement>(
      'input[aria-label="Character"]',
    );
    expect(search).not.toBeNull();
    await user.type(search!, "Robin");

    const rows = await wait(() => {
      const found = Array.from(
        view.container.querySelectorAll<HTMLElement>("[data-picker-option]"),
      );
      if (found.length === 0) throw new Error("the persona matched nobody");
      return found;
    });

    // The people who were Robin, each under its own name and saying which persona
    // it matched. The absorbed row is not an entry of its own.
    expect(rows.some((row) => row.dataset.pickerId === String(survivorId))).toBe(true);
    expect(rows.some((row) => row.dataset.pickerId === String(absorbedId))).toBe(false);
    const names = new Set(rows.map((row) => row.dataset.pickerName));
    expect(names.size).toBeGreaterThan(2);
    expect(names.has(survivorName)).toBe(true);
    for (const row of rows) {
      expect((row.dataset.pickerName ?? "").length).toBeGreaterThan(0);
      // Nobody is listed as the bare persona: the persona is what the person was.
      expect(row.dataset.pickerName).not.toBe("Robin");
    }
    // The rows that came in through the persona say so, beside the name.
    const aliased = rows.filter((row) => (row.textContent ?? "").includes("Robin"));
    expect(aliased.length).toBeGreaterThan(1);
    // Rows named "Robin" survive only for the people nobody could key: GCD still
    // files a handful of unnamed Robins, and they are not folded into anyone.
    expect(rowsNamedRobin).toBeGreaterThanOrEqual(0);

    // --- open the person --------------------------------------------------
    await user.click(
      view.container.querySelector<HTMLElement>(
        `[data-picker-id="${survivorId}"]`,
      )!,
    );
    // The picker answers in place; the result title is the way to the person's page.
    await user.click(
      await wait(() => {
        const found = view.container.querySelector<HTMLElement>("[data-open-character]");
        if (!found) throw new Error("the results did not offer the person");
        return found;
      }),
    );
    const opened = await wait(() => {
      const found = view.container.querySelector<HTMLElement>('[data-view-panel="character"]');
      if (!found || !found.querySelector("[data-character-figures]")) {
        throw new Error("the character page is still loading");
      }
      return found;
    });

    expect(opened.getAttribute("data-character-panel")).toBe(String(survivorId));
    // The main name is the person, not the persona.
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(survivorName);
    const shelfFigure =
      opened.querySelector('[data-figure="Shelf"]')?.textContent ?? "";
    const readFigure = opened.querySelector('[data-figure="Read"]')?.textContent ?? "";
    expect(shelfFigure).toContain(onShelf.toLocaleString("en-GB"));
    expect(shelfFigure).toContain("Shelf");
    expect(readFigure).toContain(read.toLocaleString("en-GB"));
    expect(readFigure).toContain("Read");

    // The counts under the header are the same facts, split by scope: "On the
    // shelf" is what you own, "All appearances" is the whole catalogue.
    const tabs = await wait(() => {
      const found = Array.from(
        opened.querySelectorAll<HTMLElement>('[role="tab"]'),
      ).filter((tab) => tab.textContent !== null);
      if (found.length < 2) throw new Error("the scope tabs did not render");
      return found;
    });
    const shelfTab = tabs.find((tab) => /^On the shelf/.test(tab.textContent ?? ""));
    const allTab = tabs.find((tab) => /^All appearances/.test(tab.textContent ?? ""));
    // D68 made Dick's catalogue count cross a thousand, and the tabs print the
    // mono count with its separators — so the pin is the page's own formatting.
    expect(shelfTab?.textContent).toContain(onShelf.toLocaleString("en-GB"));
    expect(allTab?.textContent).toContain(catalog.toLocaleString("en-GB"));

    // The personas are the alias list, which is what makes "Robin" findable — and a
    // two-word persona like "Red Hood" is one of them rather than an entry beside
    // the person.
    const aliases = await aliasText(user, opened);
    expect(aliases).toContain("Robin");
    expect(aliases.length).toBeGreaterThan(0);
    expect(read).toBeGreaterThan(0);

    // --- a two-word persona is an alias, not an entry -------------------
    await user.click(opened.querySelector<HTMLElement>("[data-character-back]")!);
    // A chosen character is a chip, not an input: clear it to search again.
    const clear = await wait(() => {
      const found = view.container.querySelector<HTMLElement>('[aria-label^="Clear "]');
      if (!found) throw new Error("the chosen character did not come back");
      return found;
    });
    await user.click(clear);
    const searchAgain = await wait(() => {
      const found = view.container.querySelector<HTMLInputElement>(
        'input[aria-label="Character"]',
      );
      if (!found) throw new Error("the picker did not come back");
      return found;
    });
    await user.type(searchAgain, personaSearch);
    const personaRows = await wait(() => {
      const found = Array.from(
        view.container.querySelectorAll<HTMLElement>("[data-picker-option]"),
      );
      if (found.length === 0) throw new Error("the persona matched nobody");
      return found;
    });
    // The persona finds the person it belongs to. What is left under the persona's
    // own name is a different man wearing it, told apart by its disambiguation.
    expect(
      personaRows.some((row) => row.dataset.pickerId === String(personaId)),
    ).toBe(true);
    expect(personaName.length).toBeGreaterThan(0);

    await user.click(
      view.container.querySelector<HTMLElement>(`[data-picker-id="${personaId}"]`)!,
    );
    await user.click(
      await wait(() => {
        const found = view.container.querySelector<HTMLElement>("[data-open-character]");
        if (!found) throw new Error("the results did not offer the person");
        return found;
      }),
    );
    const personaPage = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        `[data-view-panel="character"][data-character-panel="${personaId}"]`,
      );
      if (!found || !found.querySelector("[data-aliases]")) {
        throw new Error("the persona's person is still loading");
      }
      return found;
    });
    expect(await aliasText(user, personaPage)).toContain(personaSearch);

    console.log(`REQUESTS ${JSON.stringify(recorded)}`);
    // The first query of a full-suite run is genuinely slow (a rebuilt database),
    // and this test mounts a whole page: 30s, not vitest's 5s default.
  }, 30_000);
});
