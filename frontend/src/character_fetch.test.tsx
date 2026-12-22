import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { coverSrc as proxiedCover } from "./lib/covers";
import { at, requireEnv, wait } from "./testUtils";

/**
 * D41 done-check, the browser half: "Fetch from ComicVine" is offered only where
 * it can do something — the character is linked and has no portrait — and the
 * click puts the portrait on the page without a reload.
 *
 * Three characters are mounted, in the order the milestone lists them: one linked
 * with no portrait (the button, and the click that fills it), one already imaged
 * (no button, the picture), and one with no ComicVine row of its own (no button,
 * the monogram). Everything is the real page against a real server; the one
 * ComicVine call is a recorded page on the server side, so no budget is spent.
 */

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const fetchCharacterId = Number(process.env.LONGBOX_TEST_FETCH_CHARACTER ?? "0");
const fetchName = process.env.LONGBOX_TEST_FETCH_NAME ?? "";
const imagedCharacterId = Number(process.env.LONGBOX_TEST_IMAGED_CHARACTER ?? "0");
const imagedPortrait = process.env.LONGBOX_TEST_IMAGED_PORTRAIT ?? "";
const unlinkedCharacterId = Number(process.env.LONGBOX_TEST_UNLINKED_CHARACTER ?? "0");
const portrait = process.env.LONGBOX_TEST_PORTRAIT ?? "";
// D46: what the unlinked character's page draws — the family's portrait, or nothing.
const unlinkedPortrait = process.env.LONGBOX_TEST_UNLINKED_PORTRAIT ?? "";

const realFetch = globalThis.fetch.bind(globalThis);

function element(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`no element matching ${selector}`);
  return found;
}

/** The character page for one id, mounted the way the router would. */
async function openCharacter(id: number) {
  at(`#/characters/${id}`);
  const view = render(<LibraryPage data={await fetchLibrary()} />);
  const panel = await wait(() => {
    const found = view.container.querySelector<HTMLElement>(
      '[data-view-panel="character"]',
    );
    if (!found?.querySelector("[data-character-figures]")) {
      throw new Error(`the character page ${id} is still loading`);
    }
    return found;
  });
  return { view, panel };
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

describe("D41: the portrait fetch, against the real API", () => {
  it("offers the fetch for a linked character with no portrait, and fills it", async () => {
    const user = userEvent.setup();
    const { view, panel } = await openCharacter(fetchCharacterId);

    // No portrait yet: the header draws pattern 11's monogram, not an image.
    const header = element(panel, '[data-component="EntityHeader"]');
    expect(header.textContent).toContain(fetchName);
    expect(header.querySelector('[data-entity-cover="false"]')).not.toBeNull();
    expect(header.querySelector("[data-cover-monogram]")).not.toBeNull();

    // The button is in the actions row, beside the ComicVine link.
    const button = await wait(() => {
      const found = panel.querySelector<HTMLButtonElement>("[data-fetch-portrait]");
      if (!found) throw new Error("the portrait button is not in the actions row");
      return found;
    });
    expect(button.textContent).toBe("Fetch from ComicVine");
    expect(button.disabled).toBe(false);
    const actions = button.parentElement!;
    expect(actions.querySelector("[data-open-comicvine]")).not.toBeNull();

    await user.click(button);

    // The toast reports the call before the refetched detail arrives.
    await wait(() => {
      const toast = element(view.container, '[data-toast="success"]');
      if (toast.textContent !== "Portrait fetched")
        throw new Error(`the toast did not report the fetch: ${toast.textContent}`);
    });

    // The portrait appears without a reload, and the button goes: there is
    // nothing left to ask for.
    const cover = await wait(() => {
      const found = element(panel, '[data-entity-cover="true"]');
      if (found.getAttribute("src") !== proxiedCover(portrait, "header"))
        throw new Error(`the portrait is ${found.getAttribute("src")}`);
      return found;
    });
    expect(cover.tagName).toBe("IMG");
    expect(panel.querySelector("[data-cover-monogram]")).toBeNull();
    expect(panel.querySelector("[data-fetch-portrait]")).toBeNull();
  });

  it("offers nothing for a character that already has a portrait", async () => {
    const { panel } = await openCharacter(imagedCharacterId);

    const cover = await wait(() => element(panel, '[data-entity-cover="true"]'));
    expect(cover.getAttribute("src")).toBe(proxiedCover(imagedPortrait, "header"));
    expect(panel.querySelector("[data-fetch-portrait]")).toBeNull();
  });

  it("offers nothing for a character with no ComicVine row of its own", async () => {
    const { panel } = await openCharacter(unlinkedCharacterId);

    // D41's claim is the absence of the two controls: there is no row to ask about.
    expect(panel.querySelector("[data-fetch-portrait]")).toBeNull();
    expect(panel.querySelector("[data-open-comicvine]")).toBeNull();
    // D46: the slot itself draws whatever the API answered — a merged person may
    // borrow a family portrait without having a ComicVine row to fetch one from.
    if (unlinkedPortrait) {
      expect(
        panel.querySelector('[data-entity-cover="true"]')?.getAttribute("src"),
      ).toBe(proxiedCover(unlinkedPortrait, "header"));
    } else {
      expect(panel.querySelector('[data-entity-cover="false"]')).not.toBeNull();
      expect(panel.querySelector("[data-cover-monogram]")).not.toBeNull();
    }
  });
});
