/**
 * D46, on the page: a person draws the best portrait in their family.
 *
 * C1 merges several ComicVine characters into one person whose own `cv_character_id`
 * is null, so D40's pull — which fills `cv.character` per persona — could never give
 * the person page a picture. The page now borrows the persona the shelf knows best,
 * and this mounts the real `CharacterPage` and the real most-read grid to see it:
 * the header's image slot holds the family's portrait, the grid card carries the same
 * URL, and a person with no imaged persona is still the monogram.
 *
 * Nothing is stubbed: the mount, the routes and every request are the real ones, and
 * only M27's cookie is stood in for by the token header a browser would not need.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { coverSrc as proxiedCover } from "./lib/covers";
import { at, requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const familyCharacter = Number(process.env.LONGBOX_TEST_FAMILY_CHARACTER ?? "0");
const familyPortrait = process.env.LONGBOX_TEST_FAMILY_PORTRAIT ?? "";
const familyName = process.env.LONGBOX_TEST_FAMILY_NAME ?? "";
const monogramCharacter = Number(process.env.LONGBOX_TEST_MONOGRAM_CHARACTER ?? "0");
const monogramName = process.env.LONGBOX_TEST_MONOGRAM_NAME ?? "";

async function openCharacter(id: number): Promise<HTMLElement> {
  at(`#/characters/${id}`);
  const view = render(<LibraryPage data={await fetchLibrary()} />);
  return wait(() => {
    const found = view.container.querySelector<HTMLElement>(
      `[data-character-panel="${id}"]`,
    );
    if (!found?.querySelector("[data-entity-cover]")) {
      throw new Error("the character page is still loading");
    }
    return found;
  });
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("D46: the person page's portrait", () => {
  it("draws the family's best portrait for a person with no row of its own", async () => {
    expect(familyPortrait).not.toBe("");
    const panel = await openCharacter(familyCharacter);

    // The header's image slot is an image, at the family's URL — not a monogram and
    // not an empty box.
    const slot = panel.querySelector<HTMLElement>('[data-entity-cover="true"]');
    expect(slot).not.toBeNull();
    expect(slot!.tagName).toBe("IMG");
    expect(slot!.getAttribute("src")).toBe(proxiedCover(familyPortrait, "header"));
    expect(panel.querySelector("[data-cover-monogram]")).toBeNull();
    expect(panel.textContent).toContain(familyName);

    // The grid card for the same person carries the same fallback: one chain, two
    // surfaces, so a card cannot show someone the page does not.
    at("#/characters");
    const grid = render(<LibraryPage data={await fetchLibrary()} />);
    const card = await wait(() => {
      const cards = Array.from(
        grid.container.querySelectorAll<HTMLElement>('[data-component="PortraitCard"]'),
      );
      const found = cards.find((candidate) =>
        candidate.textContent?.includes(familyName),
      );
      if (!found) throw new Error(`no card named ${familyName}`);
      return found;
    });
    expect(card.querySelector("img")?.getAttribute("src")).toBe(proxiedCover(familyPortrait));
  }, 240_000);

  it("keeps the monogram when no persona in the family is imaged", async () => {
    const panel = await openCharacter(monogramCharacter);

    const slot = panel.querySelector<HTMLElement>('[data-entity-cover="false"]');
    expect(slot).not.toBeNull();
    const initial = slot!.querySelector<HTMLElement>("[data-cover-monogram]");
    expect(initial).not.toBeNull();
    expect(initial!.getAttribute("aria-hidden")).toBe("true");
    expect((initial!.textContent ?? "").length).toBeGreaterThan(0);
    expect(initial!.textContent).toBe((initial!.textContent ?? "").toUpperCase());
    // Pattern 11's rule: a monogram, never the words that apologise for it.
    expect(slot!.textContent).not.toContain("No image");
    expect(panel.textContent).toContain(monogramName);
  }, 240_000);
});
