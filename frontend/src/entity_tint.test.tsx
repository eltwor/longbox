/**
 * D103: the tint on the real entity pages, jsdom against a real uvicorn.
 *
 * D98 proved the colour model on a prototype and the owner approved the look. This is
 * the rollout's browser-shaped half: the three real pages — `VolumeView`, `IssueView`,
 * `CharacterPage` — mounted by the real `LibraryPage`, reading the real API, wearing
 * one `--tint`, and painting the wash, the glow and the read-progress bar the reel
 * showed them. Nothing here is a stub: every value comes from the payload the server
 * answered with, and the values the test compares against are handed in by
 * `tests/test_volume_pages.py` from SQL, so a page and its data cannot agree by
 * accident.
 *
 * What only a browser-shaped run can say:
 *
 * - the root's inline `--tint` is the colour the *column* holds, as `hsl(...)`;
 * - the wash is a real gradient element inside the header, the glow is a real shadow,
 *   and both read `var(--tint)` rather than a literal;
 * - the progress bar sits under the badge row, its track is the title block's width,
 *   and its fill is `scaleX(read / total)` from the same two numbers the read line
 *   prints;
 * - a page with no colour falls back to `var(--color-accent)` — the rule, not a
 *   kindness;
 * - the Library's grid cards carry no `--tint` at all: a wall is not an entity page.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";

import { fetchLibrary, setApiBaseUrl } from "./api";
import { heroTitleFor } from "./components/ui/kit";
import { LibraryPage } from "./LibraryPage";
import { at, requireEnv } from "./testUtils";

// A mount is a real HTTP round trip to a real uvicorn plus jsdom's first paint of a
// page with its own aggregate read; vitest's five-second default is a unit-test budget.
vi.setConfig({ testTimeout: 30_000 });

const apiBase = process.env.LONGBOX_API_BASE;
const tintVolume = Number(process.env.LONGBOX_TEST_TINT_VOLUME ?? "0");
const tintVolumeTint = process.env.LONGBOX_TEST_TINT_VOLUME_TINT ?? "";
const plainVolume = Number(process.env.LONGBOX_TEST_PLAIN_VOLUME ?? "0");
const tintIssue = Number(process.env.LONGBOX_TEST_TINT_ISSUE ?? "0");
const issueTint = process.env.LONGBOX_TEST_ISSUE_TINT ?? "";
const tintCharacter = Number(process.env.LONGBOX_TEST_TINT_CHARACTER ?? "0");
const characterTint = process.env.LONGBOX_TEST_CHARACTER_TINT ?? "";
const plainCharacter = Number(process.env.LONGBOX_TEST_PLAIN_CHARACTER ?? "0");

const ACCENT = "var(--color-accent)";

function panel(root: HTMLElement, name: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(`[data-view-panel="${name}"]`);
  if (!found) throw new Error(`the ${name} view did not open`);
  return found;
}

/** Long enough for one real aggregate read over HTTP, which is what this mounts. */
const SETTLE = { timeout: 20000 };

async function openedVolume(root: HTMLElement, fetched = true): Promise<HTMLElement> {
  return waitFor(() => {
    // Searched from the document rather than from the render container: a page that
    // arrives after a re-render can be attached under the same root, and the assertion
    // is about the page existing, not about which div holds it.
    const found = document.querySelector<HTMLElement>('[data-view-panel="volume"]');
    // `data-fetched` is written only once the payload has arrived; a volume with no
    // stored issues never says "true", so the fallback case waits on the header.
    if (!found) throw new Error("the volume page is still loading");
    if (fetched && found.getAttribute("data-fetched") !== "true") {
      throw new Error("the volume page is still loading");
    }
    if (!found.querySelector<HTMLElement>('[data-component="EntityHeader"]')) {
      throw new Error("the volume page has no header yet");
    }
    return found;
  }, SETTLE);
}

async function openedPage(root: HTMLElement, name: string): Promise<HTMLElement> {
  return waitFor(() => {
    const found = document.querySelector<HTMLElement>(`[data-view-panel="${name}"]`);
    if (!found || !found.querySelector('[data-component="EntityHeader"]')) {
      throw new Error(`the ${name} page is still loading`);
    }
    return found;
  }, SETTLE);
}

/** The `--tint` an element was given, as the browser computes it. */
function tintOf(element: HTMLElement): string {
  return element.style.getPropertyValue("--tint").trim();
}

/** Every request the page made, with its answer: the evidence when a wait expires. */
const recorded: { url: string; status: number | string }[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  recorded.length = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    try {
      const response = await realFetch(input as RequestInfo, init);
      recorded.push({ url, status: response.status });
      return response;
    } catch (reason) {
      recorded.push({ url, status: String(reason) });
      throw reason;
    }
  }) as typeof fetch;
});

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
});

describe("D103: the entity pages wear their own colour", () => {
  it("lights the volume page with the stored tint, and bars its reads under the badges", async () => {
    at(`#/volumes/${tintVolume}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const page = await openedVolume(view.container);

    // The root carries the column's colour, as the CSS function its payload implies.
    expect(tintOf(page)).toBe(`hsl(${tintVolumeTint})`);
    expect(page.className).toContain("entity-page");

    const header = page.querySelector<HTMLElement>('[data-component="EntityHeader"]')!;
    // The wash: one gradient element, inside the header, painted from the tint.
    const wash = header.querySelector<HTMLElement>("[data-tint-wash]")!;
    expect(wash).not.toBeNull();
    expect(wash.getAttribute("aria-hidden")).toBe("true");
    expect(wash.style.background).toContain("radial-gradient");
    expect(wash.style.background).toContain("var(--tint)");
    // D112: the gradient is unchanged, and the element's alpha is masked so its
    // strongest stop is not sitting on the header's own top edge. jsdom normalises the
    // `to bottom` away, so the assertion is on the ramp and its 22% stop.
    const mask = wash.style.maskImage || wash.style.webkitMaskImage;
    expect(mask).toContain("linear-gradient");
    expect(mask).toContain("22%");
    // The cover's glow: a real shadow, underneath the card's own.
    const glow = header.querySelector<HTMLElement>("[data-tint-glow]")!;
    expect(glow).not.toBeNull();
    expect(glow.style.boxShadow).toContain("40px");
    expect(glow.style.boxShadow).toContain("var(--tint)");

    // The progress bar: directly under the badge row, as wide as the title block.
    const badges = header.querySelector<HTMLElement>("[data-header-badges]")!;
    expect(badges).not.toBeNull();
    const track = header.querySelector<HTMLElement>("[data-tint-progress-track]")!;
    expect(track).not.toBeNull();
    expect(
      badges.compareDocumentPosition(track) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    // D111: the bar is `w-full` of a box the TITLE sizes, not of the title's column
    // (D103 measured the column, so every volume drew the same bar). `w-fit` hugs the
    // heading's own glyphs and `max-w-full` lets a long title still wrap inside the
    // column instead of overflowing it.
    const box = track.closest<HTMLElement>("[data-header-title-block]");
    expect(box).not.toBeNull();
    expect(track.parentElement).toBe(box);
    expect(track.className).toContain("w-full");
    expect(box!.className).toContain("w-fit");
    expect(box!.className).toContain("max-w-full");
    // What sizes the box is the heading and nothing else: the h1 inside it carries the
    // size D57a gives this title, and the box still hangs in the header's own column.
    const heading = box!.querySelector<HTMLElement>("h1")!;
    expect(heading).not.toBeNull();
    // D113: the volume hero prints the whole name, so it asks for the role without
    // the clamp; every other page keeps it.
    expect(heading.className).toBe(heroTitleFor(heading.title, false));
    expect(heading.className).not.toContain("line-clamp");
    expect(box!.closest(".min-w-0")).not.toBeNull();
    expect(heading.closest(".min-w-0")).toBe(box!.closest(".min-w-0"));

    // D112: the track cannot be the page's own background — that is what the wash
    // fades into, so its end was invisible. `bg-raised` is the app's unfilled surface.
    expect(track.className).toContain("bg-raised");
    expect(track.className).not.toContain("bg-base");

    const fill = track.querySelector<HTMLElement>("[data-tint-progress]")!;
    const read = Number(fill.dataset.readNow);
    const total = Number(fill.dataset.readTotal);
    expect(total).toBeGreaterThan(0);
    expect(read).toBeGreaterThanOrEqual(0);
    expect(fill.style.transform).toBe(`scaleX(${Math.min(1, read / total)})`);
    expect(fill.style.background).toBe("var(--tint)");
    // The same two numbers the read line prints: the bar is a second reading, not a
    // second opinion.
    const line = header.querySelector<HTMLElement>("[data-read-line]")!;
    expect(line.textContent).toContain(`${read} of ${total} issues read`);
  });

  it("falls back to the accent on a volume with no cover to colour", async () => {
    at(`#/volumes/${plainVolume}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const page = await openedVolume(view.container, false);
    expect(tintOf(page)).toBe(ACCENT);
    // The surfaces are still drawn — the fallback is a colour, not an absence.
    expect(
      page.querySelector<HTMLElement>('[data-component="EntityHeader"] [data-tint-wash]'),
    ).not.toBeNull();
  });

  it("lights the issue page with its volume's tint", async () => {
    at(`#/issues/${tintIssue}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const page = await openedPage(view.container, "issue");
    expect(page.getAttribute("data-issue-panel")).toBe(String(tintIssue));
    expect(tintOf(page)).toBe(`hsl(${issueTint})`);
    expect(page.querySelector<HTMLElement>("[data-tint-wash]")).not.toBeNull();
  });

  it("lights the character page with the portrait's tint, and falls back without one", async () => {
    at(`#/characters/${tintCharacter}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const page = await openedPage(view.container, "character");
    expect(page.getAttribute("data-character-panel")).toBe(String(tintCharacter));
    expect(tintOf(page)).toBe(`hsl(${characterTint})`);

    cleanup();
    at(`#/characters/${plainCharacter}`);
    const second = render(<LibraryPage data={await fetchLibrary()} />);
    const bare = await openedPage(second.container, "character");
    expect(tintOf(bare)).toBe(ACCENT);
  });

  it("keeps the colour out of the walls", async () => {
    // The Discover wall: fifty cards, each of a different volume, and none of them "the
    // thing this page is about". A wall is not an entity page, so it has no colour.
    at("#/discover");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const cards = await waitFor(() => {
      const found = Array.from(
        view.container.querySelectorAll<HTMLElement>("[data-cv-volume]"),
      );
      if (found.length === 0) throw new Error("the wall is empty");
      return found;
    }, SETTLE);
    for (const card of cards) {
      expect(tintOf(card)).toBe("");
    }
    const wall = view.container.querySelector<HTMLElement>('[data-view-panel="discover"]');
    expect(wall!.className).not.toContain("entity-page");
  });
});
