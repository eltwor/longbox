/**
 * R6 done-check: the entity header's cover paints small, then upgrades in place.
 *
 * A first visit to a volume page was the slowest cover in the app. Every grid card asks
 * this machine's proxy for ComicVine's `scale_small` address (D92) and the browser keeps
 * that answer for a year, but the header asked for the record's own full-scale file,
 * which nothing had ever requested — so the proxy had to go and fetch the big picture
 * while the reader looked at "Loading…". Repeat visits were instant, which is what hid it.
 *
 * Measured before and after in `reports/R6.md`. What is pinned here is the shape that
 * causes the wait:
 *
 * - the first cover the header asks for is the grid card's exact address, so it is a
 *   browser-cache and disk-cache hit;
 * - the full-scale file is drawn *on top* of that picture and fades in when it loads,
 *   and the paint already on screen is never taken away to make room for it. A single
 *   `FadeImage` whose `src` changed would do exactly that: its anti-pop-in guard resets
 *   to `opacity-0` on every new URL;
 * - a cover with no second address — the owner's own paste, a data URL, another host —
 *   is one image, because stacking it would download the same file twice;
 * - either layer keeps FadeImage's chain: the proxy first, then the address itself,
 *   then the placeholder.
 */
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { EntityHeader } from "./components/ui/EntityHeader";
import { VolumeCard } from "./components/ui/VolumeCard";
import { coverSrc } from "./lib/covers";

afterEach(cleanup);

/** A ComicVine cover as the record carries it: the original file. */
const FULL = "https://comicvine.gamespot.com/a/uploads/original/6/67663/5253681-934.jpg";
/** What a grid card asks the proxy for — the same picture, small (D92). */
const GRID = coverSrc(FULL, "grid")!;
/** What the header asks for on its own: the record's file. */
const HEADER = coverSrc(FULL, "header")!;
/** The grid-scale address without the proxy in front of it, for the error chain. */
const GRID_DIRECT = "https://comicvine.gamespot.com/a/uploads/scale_small/6/67663/5253681-934.jpg";

/** The grid-scale layer: decoration under the header's own image. */
function preview(root: HTMLElement): HTMLImageElement | null {
  return root.querySelector<HTMLImageElement>("img[data-entity-cover-preview]");
}

/** The header's cover: the one that opens the lightbox and is never a second download. */
function full(root: HTMLElement): HTMLImageElement | null {
  return root.querySelector<HTMLImageElement>('[data-entity-cover="true"]');
}

/** Every image inside the cover column, in document order. */
function imgs(root: HTMLElement): HTMLImageElement[] {
  return Array.from(root.querySelectorAll<HTMLImageElement>("[data-header-cover] img"));
}

describe("R6 the header paints the grid's own cover first", () => {
  it("asks for the address a grid card asks for, before the full-scale file", () => {
    const header = render(<EntityHeader kind="Volume" title="Batman" cover={FULL} />);
    const small = preview(header.container)!;
    const large = full(header.container)!;

    // Two addresses, or everything below proves nothing.
    expect(GRID).not.toBe(HEADER);

    // The first paint is the picture the Library and Discover cards already cached.
    expect(small.getAttribute("src")).toBe(GRID);

    // And it is the card's own address, not merely a smaller one: the same call the
    // grid makes, so the browser answers out of the same cache entry.
    const card = render(<VolumeCard name="Batman" href="/volumes/1" cover={FULL} />);
    expect(card.container.querySelector("img")!.getAttribute("src")).toBe(
      small.getAttribute("src"),
    );
    card.unmount();

    // The record's full-scale file is there as well, underneath in source order and so
    // on top of it on screen.
    expect(large.getAttribute("src")).toBe(HEADER);
    expect(
      small.compareDocumentPosition(large) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    // Both live in the box that carries the D63 morph name, and both go through
    // FadeImage's placeholder, so neither pops in from nothing.
    const box = header.container.querySelector<HTMLElement>("[data-header-cover]")!;
    expect(box.contains(small)).toBe(true);
    expect(box.contains(large)).toBe(true);
    expect(header.container.querySelectorAll('[data-component="FadeImage"]')).toHaveLength(2);
  });

  it("upgrades without blinking: the small picture stays under the large one", () => {
    const { container } = render(
      <EntityHeader kind="Character" title="Kathy Kane" cover={FULL} shape="portrait" />,
    );
    const small = preview(container)!;
    const large = full(container)!;

    // The cached grid image decodes first and is on screen while the big one travels.
    fireEvent.load(small);
    expect(small.className).toContain("opacity-100");
    expect(large.className).toContain("opacity-0");

    // The full-scale file lands: it becomes the picture on top, and the small one is
    // still there beneath it. Swapping one `<img>`'s `src` instead would have held the
    // cover at zero for the length of the fetch — the blink this shape exists to avoid.
    fireEvent.load(large);
    expect(large.className).toContain("opacity-100");
    expect(preview(container)).toBe(small);
    expect(small.className).toContain("opacity-100");
    expect(small.className).not.toContain("opacity-0");
    expect(imgs(container)).toEqual([small, large]);
  });
});

describe("R6 one image when the picture has only one address", () => {
  it("does not stack a cover the proxy cannot re-scale", () => {
    const custom = "https://example.test/pasted-cover.jpg";
    const { container } = render(<EntityHeader kind="Volume" title="Batman" cover={custom} />);

    // Both sizes come back as the same URL, so a second layer would be a second download.
    expect(coverSrc(custom, "grid")).toBe(coverSrc(custom, "header"));
    expect(preview(container)).toBeNull();
    expect(imgs(container)).toHaveLength(1);
    expect(full(container)!.getAttribute("src")).toBe(coverSrc(custom, "header"));
  });

  it("does the same for a data URL, which has no scales at all", () => {
    const pasted = "data:image/gif;base64,R0lGODlhAQABAAAAACw=";
    const { container } = render(<EntityHeader kind="Volume" title="Batman" cover={pasted} />);
    expect(preview(container)).toBeNull();
    expect(imgs(container)).toHaveLength(1);
    expect(full(container)!.getAttribute("src")).toBe(pasted);
  });
});

describe("R6 both layers keep the proxy-then-direct-then-placeholder chain", () => {
  it("retries the full-scale file itself before giving up, and leaves the small picture up", () => {
    const { container } = render(<EntityHeader kind="Volume" title="Batman" cover={FULL} />);
    const small = preview(container)!;
    fireEvent.load(small);

    // The proxy said no: ask ComicVine's own address once (D92).
    fireEvent.error(full(container)!);
    expect(full(container)!.getAttribute("src")).toBe(FULL);

    // That said no too: the box is the grid-scale picture, which is still painted, and
    // the header does not fall back to an empty raised block.
    fireEvent.error(full(container)!);
    expect(full(container)).toBeNull();
    expect(preview(container)).toBe(small);
    expect(small.className).toContain("opacity-100");
  });

  it("answers for the grid-scale layer the same way", () => {
    const { container } = render(<EntityHeader kind="Volume" title="Batman" cover={FULL} />);

    fireEvent.error(preview(container)!);
    expect(preview(container)!.getAttribute("src")).toBe(GRID_DIRECT);
    fireEvent.error(preview(container)!);
    expect(preview(container)).toBeNull();

    // The full-scale layer is untouched, still the page's trigger.
    expect(full(container)!.getAttribute("role")).toBe("button");
  });
});

describe("R6 the zoom is still the full-scale picture", () => {
  it("opens the lightbox on the record's own file, from the image on top", async () => {
    const { container } = render(
      <EntityHeader kind="Volume" title="Batman" cover={FULL} lightboxName="Batman" />,
    );
    const small = preview(container)!;
    const large = full(container)!;

    // The grid-scale copy is decoration: no second tab stop, no second label, and the
    // pointer goes through it to the cover the reader is looking at.
    expect(small.getAttribute("role")).toBeNull();
    expect(small.getAttribute("tabindex")).toBeNull();
    expect(small.getAttribute("alt")).toBe("");
    expect(small.className).toContain("pointer-events-none");
    expect(large.getAttribute("aria-label")).toBe("View the cover of Batman");

    fireEvent.click(large);
    const dialog = await waitFor(() => screen.getByRole("dialog"));
    expect(dialog.querySelector("[data-cover-lightbox-image]")!.getAttribute("src")).toBe(FULL);
  });
});
