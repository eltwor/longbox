/**
 * D47's browser-shaped half: a person's portrait, on the real page against a server.
 *
 * Three assertions, in the order a reader makes them:
 *
 * - the character page's portrait carries the editor even when the chain below it has
 *   given the person nothing to draw but a monogram — that is the case it exists for;
 * - the same editor, told it is a character, saves a pasted URL and the header takes
 *   it in place of the family's portrait D46 draws;
 * - Clear hands the header back to that portrait, and the row is gone.
 *
 * No fetch is stubbed: `LibraryPage` is the real page and every request goes to the
 * uvicorn process the driver started. The recorder only reads back what it saw.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { coverSrc as proxiedCover } from "./lib/covers";
import { at, recordFetch, recorded, requireEnv, stopRecording, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const character = Number(process.env.LONGBOX_TEST_CHARACTER ?? "0");
const characterName = process.env.LONGBOX_TEST_CHARACTER_NAME ?? "";
const fallback = process.env.LONGBOX_TEST_FALLBACK ?? "";
const monogramCharacter = Number(process.env.LONGBOX_TEST_MONOGRAM_CHARACTER ?? "0");
const monogramName = process.env.LONGBOX_TEST_MONOGRAM_NAME ?? "";
const custom = process.env.LONGBOX_TEST_CUSTOM ?? "";

/** The character page's panel, once its header has drawn a portrait slot. */
async function openCharacter(id: number): Promise<HTMLElement> {
  at(`#/characters/${id}`);
  const view = render(<LibraryPage data={await fetchLibrary()} />);
  return wait(() => {
    const found = view.container.querySelector<HTMLElement>(`[data-character-panel="${id}"]`);
    if (!found?.querySelector("[data-entity-cover]")) {
      throw new Error("the character page is still loading");
    }
    return found;
  });
}

/** The portrait's own button: the editor, in the cover's corner. */
function portraitEditor(root: HTMLElement): HTMLElement | null {
  return root.querySelector<HTMLElement>('[data-cover-edit][data-cover-target="character"]');
}

function portraitSrc(root: HTMLElement): string | null {
  return root
    .querySelector<HTMLElement>('[data-entity-cover="true"]')
    ?.getAttribute("src") ?? null;
}

/**
 * D64: the portrait's editor is drawn on hover or focus of the picture, and always
 * below `48rem` — the same rule the cards use, on the one surface whose group is the
 * cover itself rather than a card around it. D115: that `48rem` is the window, not the
 * cover's container; see `coverTrigger` for the measurement that moved it.
 */
function drawnOnHoverOnly(button: HTMLElement): void {
  const classes = button.getAttribute("class") ?? "";
  for (const name of [
    "opacity-0",
    "group-hover:opacity-100",
    "group-focus-within:opacity-100",
    "focus-within:opacity-100",
    "max-[48rem]:opacity-100",
    "duration-fast",
  ]) {
    expect(classes, `the portrait trigger has no ${name}`).toContain(name);
  }
  const group = button.closest(".group");
  expect(group, "no group ancestor to hover").not.toBeNull();
  // The group is the cover, not the header: hovering the name does not reveal it.
  expect(group!.getAttribute("class") ?? "").toContain("relative");
  expect(group!.querySelector("img, [data-entity-cover]")).not.toBeNull();
}

/** Nothing this page does may name a ComicVine route: a portrait is a local read. */
function comicvineRoutes(): string[] {
  const forbidden = ["/enrich", "/fetch", "/deep-fetch", "/refresh"];
  return recorded
    .map((call) => call.url.replace(apiBase ?? "", ""))
    .filter((url) => forbidden.some((path) => url.includes(path)));
}

/** Open the portrait's editor and hand back its field. */
async function openEditor(
  root: HTMLElement,
  user: ReturnType<typeof userEvent.setup>,
): Promise<HTMLInputElement> {
  const button = portraitEditor(root);
  expect(button).not.toBeNull();
  expect(button!.getAttribute("data-cover-edit")).toBe(String(character));
  drawnOnHoverOnly(button!);
  await user.click(button!);
  return wait(() => {
    const field = document.querySelector<HTMLInputElement>("#cover-url");
    if (!field) throw new Error("the editor never opened");
    return field;
  });
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  if (token) setSessionToken(token);
  recordFetch();
});

afterEach(() => {
  cleanup();
  stopRecording();
});

describe("a person's portrait, against the real API", () => {
  it("takes the owner's address over the family's picture, and hands it back", async () => {
    const user = userEvent.setup();
    const panel = await openCharacter(character);

    // --- the chain's answer: the family's best portrait (D46) --------------
    expect(fallback).not.toBe("");
    await wait(() => expect(portraitSrc(panel)).toBe(proxiedCover(fallback, "header")));
    expect(panel.textContent).toContain(characterName);

    // --- Save: the owner's address, and the header takes it ---------------
    const field = await openEditor(panel, user);
    // D51: a person's modal is the portrait's, not a cover's — the title says
    // "Portrait" and the sentence under it says "portrait".
    expect(document.body.textContent).toContain(`Portrait for ${characterName}`);
    expect(document.body.textContent).toContain("It replaces the portrait the sources");
    await user.clear(field);
    await user.type(field, custom);
    await user.click(document.querySelector<HTMLElement>("[data-cover-save]")!);
    await wait(() => expect(portraitSrc(panel)).toBe(custom));
    const writes = recorded.filter(
      (call) => call.url === `${apiBase}/characters/${character}/cover`,
    );
    expect(writes.map((call) => [call.method, call.status])).toEqual([["PUT", 200]]);

    // --- Clear: back to the family's portrait, and the row goes -----------
    const again = await openEditor(panel, user);
    expect(again.value).toBe("");
    await user.click(document.querySelector<HTMLElement>("[data-cover-clear]")!);
    await wait(() => expect(portraitSrc(panel)).toBe(proxiedCover(fallback, "header")));
    const cleared = recorded.filter(
      (call) => call.url === `${apiBase}/characters/${character}/cover`,
    );
    expect(cleared.map((call) => [call.method, call.status])).toEqual([
      ["PUT", 200],
      ["PUT", 200],
    ]);
    expect(
      cleared.every((call) => call.method === "PUT"),
      "the clear is the same route with a null body",
    ).toBe(true);
    expect(comicvineRoutes()).toEqual([]);
    console.log(
      `REQUESTS ${JSON.stringify(recorded.map((call) => `${call.method} ${call.url.replace(apiBase ?? "", "")}`))}`,
    );
  }, 240_000);

  it("offers the editor on a person the sources picture with nothing at all", async () => {
    const user = userEvent.setup();
    const panel = await openCharacter(monogramCharacter);

    // No picture: pattern 11's monogram, and still a button that can give one.
    expect(panel.querySelector('[data-entity-cover="false"]')).not.toBeNull();
    expect(panel.querySelector("[data-cover-monogram]")).not.toBeNull();
    expect(panel.textContent).toContain(monogramName);

    const button = portraitEditor(panel);
    expect(button).not.toBeNull();
    expect(button!.getAttribute("data-cover-edit")).toBe(String(monogramCharacter));
    // D51: a person's picture is a portrait, and the control says so.
    expect(button!.getAttribute("aria-label")).toBe(`Change the portrait for ${monogramName}`);
    expect(button!.getAttribute("title")).toBe("Change the portrait");
    await user.click(button!);
    await wait(() => expect(document.querySelector("#cover-url")).not.toBeNull());
    // It is the same modal, told the noun: a person with a portrait, not a volume
    // with a cover — the title says "Portrait", the sentence says "portrait".
    expect(document.body.textContent).toContain(`Portrait for ${monogramName}`);
    expect(document.body.textContent).toContain("It replaces the portrait the sources");
    expect(document.body.textContent).toContain("this person");
    await user.keyboard("{Escape}");
    await wait(() => expect(document.querySelector("#cover-url")).toBeNull());

    // Opening and closing writes nothing, and asks ComicVine nothing.
    expect(
      recorded.filter((call) => call.url.includes(`/characters/${monogramCharacter}/cover`)),
    ).toEqual([]);
    expect(comicvineRoutes()).toEqual([]);
  }, 240_000);
});
