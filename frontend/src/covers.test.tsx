/**
 * D18 done-check, the page half: a volume's cover, on all three surfaces.
 *
 * The driver names the volume — 166619 "Batman", whose catalogue record has never
 * been fetched and whose fifteen issues all carry covers — and this walks the real
 * LibraryPage through the editor on each surface:
 *
 * - the Library card draws the first issue's cover, because that is the only
 *   picture its sources have;
 * - pasting an address replaces it, and the card becomes the pasted picture;
 * - the volume header agrees, and Clear hands it back to the sources;
 * - the Discover card does the same from its own editor, and the test ends on a
 *   Clear so the server is left with no row of its own.
 *
 * Real server, real gate, real page: nothing is stubbed. The token travels as a
 * header because jsdom has no cookie jar (M27 accepts both).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  fetchLibrary,
  fetchLibraryGallery,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { FadeImage } from "./components/ui/FadeImage";
import { LibraryPage } from "./LibraryPage";
import { VolumeCard } from "./components/ui/VolumeCard";
import { PAGE_SIZE, orderVolumes } from "./lib/library";
import { coverSrc as proxiedCover } from "./lib/covers";
import { type RecordedCall as Recorded, at, recordFetch, recorded, requireEnv, stopRecording, wait } from "./testUtils";

/**
 * D92: the scale a URL names, e.g. `scale_large`. A grid cell asks for a smaller file
 * than a page header does, and this is what says so without pinning ComicVine's paths.
 */
function scaleOf(url: string | null): string | undefined {
  return decodeURIComponent(url ?? "").match(/\/a\/uploads\/([^/]+)\//)?.[1];
}

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const series = Number(process.env.LONGBOX_TEST_SERIES ?? "0");
const volume = Number(process.env.LONGBOX_TEST_VOLUME ?? "0");
const label = process.env.LONGBOX_TEST_LABEL ?? "";
const fallback = process.env.LONGBOX_TEST_FALLBACK ?? "";
const custom = process.env.LONGBOX_TEST_CUSTOM ?? "";
const discoverQuery = process.env.LONGBOX_TEST_DISCOVER_Q ?? "";
const discoverPage = Number(process.env.LONGBOX_TEST_DISCOVER_PAGE ?? "1");

function calls(method: string, path: string): Recorded[] {
  return recorded.filter(
    (call) => call.method === method && call.url === `${apiBase}${path}`,
  );
}

function panel(root: HTMLElement, name: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(`[data-view-panel="${name}"]`);
  if (!found) throw new Error(`the ${name} view did not open`);
  return found;
}

/** The one place the editor is allowed to live, on each surface. */
function editor(scope: HTMLElement): HTMLElement {
  const found = scope.querySelector<HTMLElement>(`[data-cover-edit="${series}"]`);
  if (!found) throw new Error("the cover editor is not on this surface");
  return found;
}

/**
 * D64: the trigger is drawn while its cover is being looked at, never at rest.
 *
 * `opacity-0` with the three reveals — the card's hover, keyboard focus inside the
 * card, and focus on the button itself — plus the narrow-width rule, which is where
 * there is no hover to wait for. D115: that rule answers the *window*
 * (`max-[48rem]`), not the cover's container. A card's container is under 48rem at
 * every width — measured, 134px on a phone and 390px on a desktop — so the container
 * form drew the trigger on a desktop card too, which is what left the ongoing badge
 * half-covered instead of covered on hover. One transition, `fast`, and it moves
 * opacity only.
 *
 * D130: on a *card* that narrow-width rule no longer decides anything — the wrapper
 * around the trigger is `hidden` below 48rem and the card does not draw the trigger at
 * all. The class stays on the button because the volume page's header draws the same
 * control, and there a phone does mean "always visible": changing a cover from a phone
 * still has to work. The card is the only surface that hides it.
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
    expect(classes, `the cover trigger has no ${name}`).toContain(name);
  }
  // The classes hang off `group`, so something above the button has to be one.
  expect(button.closest(".group"), "no group ancestor to hover").not.toBeNull();
}

/**
 * D130: answer a media query the way a window of this width would.
 *
 * jsdom implements no media queries at all (`lib/media` falls back to `innerWidth`,
 * which is 1024 there — the wide branch), so a spec that wants the phone branch says so
 * here. `matches` is what `useMediaQuery` reads, and the listener pair is the shape a
 * real `MediaQueryList` has, so nothing has to be re-rendered by hand.
 */
function pretendWindow(wide: boolean): void {
  window.matchMedia = ((query: string) => ({
    matches: wide,
    media: query,
    onchange: null,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
}

/** The dialog that is currently open. There is never more than one. */
function dialog(): HTMLElement {
  const found = document.querySelector<HTMLElement>('[role="dialog"]');
  if (!found) throw new Error("the cover dialog did not open");
  return found;
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  recordFetch();
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  stopRecording();
  setSessionToken("");
  vi.restoreAllMocks();
  // D130: a stubbed `matchMedia` would otherwise answer the next spec too.
  delete (window as { matchMedia?: unknown }).matchMedia;
});

/**
 * D96: a cover fades in over something, or the fade is invisible.
 *
 * The component always painted a placeholder *slot*, but `placeholder` is the caller's
 * and most cards passed none — so the slot was an empty box and the owner, replaying
 * the reel in Firefox and Edge, saw a cover appear out of nothing. The slot now holds
 * a raised block when the caller has nothing to put there; a card that passes a
 * monogram still wins.
 */
/**
 * D197: when a cover is asked for.
 *
 * The owner's report was that scrolling a wall of covers lags. Every wall in this app
 * is a page — a volume's range of a hundred, a library page of fifty, a month of
 * history, a character's own volumes — so lazy loading never saved a page anything and
 * charged the scroll instead: on /volumes/796 at 1440x900 the browser fetched 20 of
 * the 113 mounted covers and left 93 to arrive as they came into view. Eager is the
 * default now, and the one unbounded list (search results) keeps `lazy` explicitly.
 */
describe("D197: eager by default, lazy only where the list is unbounded", () => {
  it("asks for a cover immediately when the caller says nothing", () => {
    const view = render(<FadeImage src="https://example.test/cover.jpg" ratio="3 / 4" />);
    const image = view.container.querySelector<HTMLImageElement>("[data-fade-image]")!;
    expect(image.getAttribute("loading")).toBe("eager");
    // The fade still holds the frame: eager is about when the bytes are asked for,
    // not about when the cover is allowed to appear.
    expect(image.getAttribute("decoding")).toBe("async");
    expect(image.className).toContain("opacity-0");
    view.unmount();
  });

  it("still defers when the caller says the list is unbounded", () => {
    const view = render(
      <FadeImage src="https://example.test/cover.jpg" ratio="3 / 4" loading="lazy" />,
    );
    const image = view.container.querySelector<HTMLImageElement>("[data-fade-image]")!;
    expect(image.getAttribute("loading")).toBe("lazy");
    view.unmount();
  });
});

describe("D96: the box behind a cover", () => {
  it("paints a raised block when the caller passes no placeholder", () => {
    const bare = render(<FadeImage src="https://example.test/cover.jpg" ratio="3 / 4" />);
    const box = bare.container.querySelector<HTMLElement>("[data-fade-placeholder]")!;
    expect(box).not.toBeNull();
    const block = box.querySelector<HTMLElement>("[data-fade-placeholder-block]");
    expect(block, "there is nothing behind the cover to fade over").not.toBeNull();
    expect(block!.className).toContain("bg-raised");
    expect(block!.className).toContain("h-full");
    // The image is above it, at opacity 0 until its own load: the block is what a
    // reader sees in the meantime.
    expect(bare.container.querySelector("[data-fade-state]")?.getAttribute("data-fade-state")).toBe(
      "loading",
    );
    bare.unmount();
  });

  it("keeps the caller's monogram instead", () => {
    const withMonogram = render(
      <FadeImage
        src="https://example.test/cover.jpg"
        ratio="3 / 4"
        placeholder={<span data-monogram>BW</span>}
      />,
    );
    const box = withMonogram.container.querySelector<HTMLElement>("[data-fade-placeholder]")!;
    expect(box.querySelector("[data-monogram]")).not.toBeNull();
    expect(box.querySelector("[data-fade-placeholder-block]")).toBeNull();
  });
});

describe("a volume's cover", () => {
  it("falls back to the first issue, takes a pasted address, and gives it back", async () => {
    const user = userEvent.setup();

    // --- the Library card draws the first issue's cover ----------------------
    // The grid is ordered by name, so the page the volume sits on is the page the
    // component must be opened at. Computed with the component's own ordering.
    const gallery = await fetchLibraryGallery();
    const ordered = orderVolumes(gallery.volumes);
    const index = ordered.findIndex((item) => item.canonical_series_id === series);
    expect(index, `${label} is not on the shelf`).toBeGreaterThanOrEqual(0);
    const libraryPage = Math.floor(index / PAGE_SIZE) + 1;

    at(`#/library?page=${libraryPage}`);
    const shelfView = render(<LibraryPage data={await fetchLibrary()} />);
    const shelf = await wait(() => panel(shelfView.container, "library"));
    const card = () => shelf.querySelector<HTMLElement>(`li[data-volume-card="${series}"]`);
    const cardCover = () => card()?.querySelector("img")?.getAttribute("src") ?? null;
    // D92: the card asks this machine's cover cache, not ComicVine, for the picture.
    await wait(() => expect(cardCover()).toBe(proxiedCover(fallback)));
    // ...and it asks for the small scale: a 160px tile was being handed the large file.
    expect(scaleOf(cardCover())).toBe("scale_small");

    // --- D64: the editor is quiet until its cover is looked at --------------
    drawnOnHoverOnly(editor(card()!));

    // --- paste one in: the card becomes the pasted picture -------------------
    await user.click(editor(card()!));
    const first = dialog();
    await user.type(within(first).getByLabelText("Image address"), custom);
    await user.click(within(first).getByRole("button", { name: "Save" }));
    await wait(() => expect(cardCover()).toBe(custom));
    expect(calls("PUT", `/series/${series}/cover`)).toHaveLength(1);

    // --- the volume header agrees, and Clear hands it back -------------------
    shelfView.unmount();
    at(`#/volumes/${volume}`);
    const volumeView = render(<LibraryPage data={await fetchLibrary()} />);
    const page = await wait(() => {
      const found = panel(volumeView.container, "volume");
      if (!found.textContent?.includes(label)) {
        throw new Error("the volume page is still loading");
      }
      return found;
    });
    const header = page.querySelector<HTMLElement>(
      'header[data-component="EntityHeader"]',
    )!;
    // R6: the header now draws the grid card's own picture first and the record's file
    // over it, so "the header's cover" is the layer that carries the larger scale —
    // `data-entity-cover` — and not whichever image happens to be first in the box.
    const headerCover = () =>
      header.querySelector('[data-entity-cover="true"]')?.getAttribute("src") ?? null;
    await wait(() => expect(headerCover()).toBe(custom));
    // D64: the same rule on the header's cover, which had no group of its own.
    drawnOnHoverOnly(editor(header));

    await user.click(editor(header));
    await user.click(
      within(dialog()).getByRole("button", { name: "Clear" }),
    );
    // A header keeps the record's larger scale (D92), so it is the unscaled proxy.
    await wait(() => expect(headerCover()).toBe(proxiedCover(fallback, "header")));
    expect(scaleOf(headerCover())).toBe(scaleOf(fallback));
    expect(scaleOf(headerCover())).not.toBe("scale_small");
    expect(calls("PUT", `/series/${series}/cover`)).toHaveLength(2);

    // --- the Discover card does the same, from its own editor ----------------
    volumeView.unmount();
    at(`#/discover?q=${encodeURIComponent(discoverQuery)}&page=${discoverPage}`);
    const discoverView = render(<LibraryPage data={await fetchLibrary()} />);
    const grid = await wait(() => panel(discoverView.container, "discover"));
    const found = () =>
      grid.querySelector<HTMLElement>(`[data-cv-volume="${volume}"]`);
    drawnOnHoverOnly(editor(await wait(() => {
      const card = found();
      if (!card) throw new Error("the catalogue card is not on this page");
      return card;
    })));
    await wait(() => {
      if (!found()) throw new Error("the catalogue card is not on this page");
      return found();
    });
    const discoverCover = () =>
      found()?.querySelector("img[data-volume-cover]")?.getAttribute("src") ?? null;
    await wait(() => expect(discoverCover()).toBe(proxiedCover(fallback)));
    expect(scaleOf(discoverCover())).toBe("scale_small");

    await user.click(editor(found()!));
    await user.type(within(dialog()).getByLabelText("Image address"), custom);
    await user.click(within(dialog()).getByRole("button", { name: "Save" }));
    await wait(() => expect(discoverCover()).toBe(custom));

    // --- and the test leaves no row behind: the last act is a Clear ---------
    await user.click(editor(found()!));
    await user.click(within(dialog()).getByRole("button", { name: "Clear" }));
    await wait(() => expect(discoverCover()).toBe(proxiedCover(fallback)));
    expect(calls("PUT", `/series/${series}/cover`)).toHaveLength(4);
  }, 300_000);
});

/**
 * D115: the wall is sorted by the last read, and a phone can reach both controls.
 *
 * Three claims, all on the Library's own data:
 *
 * - the order the page draws is the order the server states — newest read first,
 *   every never-read volume after them, alphabetical within a group;
 * - the cover trigger and the star are drawn on a desktop card, and neither is drawn on
 *   a phone card at all. jsdom computes no media query, so the phone branch stubs
 *   `matchMedia` — `lib/media` reads exactly what a 360px window would answer — and the
 *   class list is checked on both sides of the breakpoint;
 * - and the two never share the left corner, which on a phone belongs to the badge.
 */
describe("D115: the wall's order and a phone's two controls", () => {
  it("draws the last read first and leaves the never-read volumes after them", async () => {
    const gallery = await fetchLibraryGallery();
    // The rule, not a copy of one comparator: every read volume comes before every
    // unread one, and the read ones run newest first. Ties inside a day are the
    // server's collation in the payload and the browser's in the page, so the order
    // those two produce for the same day is deliberately not pinned here.
    const rule = (volumes: { last_read: string | null }[]) => {
      const seenUnread = volumes.findIndex((item) => item.last_read === null);
      if (seenUnread === -1) return;
      expect(
        volumes.slice(seenUnread).every((item) => item.last_read === null),
        "a read volume is below an unread one",
      ).toBe(true);
    };
    rule(gallery.volumes);
    const read = gallery.volumes.filter((item) => item.last_read !== null);
    expect(read.length, "nothing on the shelf has been read").toBeGreaterThan(0);
    const dates = read.map((item) => item.last_read!);
    expect(dates).toEqual([...dates].sort().reverse());
    // The newest mark is the shelf's newest, not a date from one volume's run.
    expect(dates[0]).toBe(gallery.volumes.map((item) => item.last_read ?? "").sort().pop());

    // --- the page draws that order ----------------------------------------
    at("#/library");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const grid = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-volume-grid]");
      if (!found || !found.querySelector("[data-volume-card]"))
        throw new Error("the library grid did not render");
      return found;
    });
    const drawn = Array.from(grid.querySelectorAll<HTMLElement>("[data-volume-card]")).map(
      (card) => Number(card.dataset.volumeCard),
    );
    // The page's own order is the component's, page-sliced; that it is also the rule
    // is what stops a filter from putting an unread volume above a read one.
    const expected = orderVolumes(gallery.volumes).map((item) => item.canonical_series_id);
    expect(drawn).toEqual(expected.slice(0, drawn.length));
    rule(orderVolumes(gallery.volumes).slice(0, drawn.length));
    console.log(`REQUESTS ${JSON.stringify(recorded)}`);
  }, 240_000);

  it("keeps both controls off a phone card, and draws them from 48rem up", async () => {
    at("#/library");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const grid = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-volume-grid]");
      if (!found || !found.querySelector("[data-volume-card]"))
        throw new Error("the library grid did not render");
      return found;
    });

    // --- 48rem and up: the trigger waits for hover, the star is drawn ------
    const card = await wait(() => {
      const found = grid.querySelector<HTMLElement>("[data-volume-card] [data-cover-edit]");
      if (!found) throw new Error("no card draws a cover trigger");
      return found.closest<HTMLElement>('[data-component="VolumeCard"]')!;
    });
    const trigger = card.querySelector<HTMLElement>("[data-cover-edit]")!;
    drawnOnHoverOnly(trigger);
    const star = card.querySelector<HTMLElement>("[data-favourite-toggle]")!;
    expect(star.getAttribute("class") ?? "").not.toContain("opacity-0");
    // D130: from this width the cover's control is back in the left corner, under the
    // badge rather than beside it.
    const corner = trigger.parentElement!;
    expect(corner.getAttribute("class") ?? "").toContain("min-[48rem]:left-2");
    const badge = card.querySelector<HTMLElement>("[data-card-ongoing]");
    if (badge) {
      expect(badge.getAttribute("class") ?? "").toContain("left-2 top-2");
      expect(badge.getAttribute("class") ?? "").toContain("z-0");
    }

    // --- below 48rem: neither control is on the card at all ----------------
    cleanup();
    pretendWindow(false);
    const phone = render(<LibraryPage data={await fetchLibrary()} />);
    const phoneGrid = await wait(() => {
      const found = phone.container.querySelector<HTMLElement>("[data-volume-grid]");
      if (!found || !found.querySelector("[data-volume-card]"))
        throw new Error("the library grid did not render on a phone");
      return found;
    });
    expect(phoneGrid.querySelectorAll("[data-volume-card]").length).toBeGreaterThan(0);
    expect(
      phoneGrid.querySelectorAll("[data-favourite-toggle]").length,
      "a phone card still draws the favourite star",
    ).toBe(0);
    expect(
      phoneGrid.querySelectorAll("[data-cover-edit]").length,
      "a phone card still draws the cover trigger",
    ).toBe(0);
  }, 240_000);
});

/**
 * D130: the card's two corner controls, on both sides of `48rem`.
 *
 * The page spec above drives the real wall; this one drives the component, because the
 * rule is the component's and a card carrying an ongoing badge is what proves the corner
 * is still the badge's. `matchMedia` is stubbed rather than the window resized: jsdom
 * has no media queries, `lib/media` says so, and the stub is the shape a browser hands
 * back.
 */
describe("D130: a phone card carries neither corner control", () => {
  function card() {
    return (
      <VolumeCard
        name="Batman"
        subtitle="50 of 163 read"
        ongoing
        action={
          <button type="button" data-testid="star">
            star
          </button>
        }
        coverCorner={
          <button type="button" data-cover-edit="1">
            img
          </button>
        }
      />
    );
  }

  function root(view: ReturnType<typeof render>): HTMLElement {
    const found = view.container.querySelector<HTMLElement>(
      '[data-component="VolumeCard"]',
    );
    if (!found) throw new Error("the card did not render");
    return found;
  }

  it("draws both from 48rem up, and the cover's control keeps the left corner", () => {
    pretendWindow(true);
    const drawn = root(render(card()));
    expect(drawn.querySelector('[data-testid="star"]')).not.toBeNull();
    expect(drawn.querySelector('[data-cover-edit="1"]')).not.toBeNull();
    // The stylesheet's half of the rule is on both wrappers, so a first paint without
    // the hook's answer is still the right paint.
    for (const selector of ['[data-testid="star"]', '[data-cover-edit="1"]']) {
      const wrapper = drawn.querySelector(selector)!.parentElement!;
      expect(wrapper.getAttribute("class") ?? "").toContain("max-[48rem]:hidden");
    }
    const badge = drawn.querySelector<HTMLElement>("[data-card-ongoing]");
    expect(badge, "the ongoing badge is missing").not.toBeNull();
    expect(badge!.getAttribute("class") ?? "").toContain("left-2 top-2");
  });

  it("draws neither below 48rem, and the badge keeps the corner alone", () => {
    pretendWindow(false);
    const drawn = root(render(card()));
    expect(drawn.querySelector('[data-testid="star"]')).toBeNull();
    expect(drawn.querySelector('[data-cover-edit="1"]')).toBeNull();
    // The badge is not gated: it is what the corner is for on a phone.
    const badge = drawn.querySelector<HTMLElement>("[data-card-ongoing]");
    expect(badge, "the ongoing badge went with the controls").not.toBeNull();
    expect(badge!.getAttribute("class") ?? "").toContain("left-2 top-2");
    expect(badge!.getAttribute("class") ?? "").toContain("z-0");
  });
});
