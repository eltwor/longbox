import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import type { VolumePageHeader } from "./api";
import { EntityHeader } from "./components/ui/EntityHeader";
import { compactMetaLine, compactReadLine } from "./lib/volume";

/**
 * D160 done-check: the entity header on a phone.
 *
 * jsdom has no layout, so the breakpoint itself is not measured here — the pins are the
 * three things a class cannot lie about: the two-row structure is in the grid classes on
 * `data-header-row` (row 1 = cover beside the title, row 2 = everything else at full
 * width), the compact strings carry `md:hidden` while the desktop line carries its
 * counterpart, and the two interactions a phone gets — tap the prose, tap the thumbnail —
 * open and close on a real click. The 390x844 numbers are in `reports/D160.md`.
 */

/** `lib/media` reads `matchMedia`; jsdom has none, so a spec that wants a phone says so. */
function stubMatchMedia(wide: boolean) {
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

function unstubMatchMedia() {
  delete (window as unknown as { matchMedia?: unknown }).matchMedia;
}

afterEach(() => {
  cleanup();
  unstubMatchMedia();
});

const COVER = "https://example.test/cover.jpg";

function volumeHeader(overrides: Partial<VolumePageHeader> = {}): VolumePageHeader {
  return {
    cv_volume_id: 796,
    name: "Superman",
    start_year: 1940,
    cover_url: COVER,
    issue_total: 716,
    shelf_total: 12,
    read_total: 37,
    first_read: "1940-01-01",
    last_read: "1941-03-03",
    on_shelf: false,
    series_id: 116,
    reading: true,
    favourite: false,
    hidden: false,
    tags: [],
    tag_suggestions: [],
    ongoing: true,
    ongoing_override: null,
    deck: null,
    prose: null,
    next_release: { date: null, source: "none" } as VolumePageHeader["next_release"],
    tint: null,
    ...overrides,
  } as VolumePageHeader;
}

function renderVolume(header: VolumePageHeader, prose?: string) {
  return render(
    <EntityHeader
      kind="Volume"
      title={header.name}
      name="The Man of Steel"
      meta={<span data-desktop-meta>1940 - 1986</span>}
      prose={prose}
      cover={header.cover_url}
      lightboxName={header.name}
      compact={{ meta: compactMetaLine(header), read: compactReadLine(header) ?? undefined }}
    />,
  );
}

describe("D160 compact header strings", () => {
  it("folds the year and the run's progress into one sentence", () => {
    expect(compactMetaLine(volumeHeader())).toBe("1940 · 37 of 716 issues read");
  });

  it("drops the year rather than leaving a dangling separator", () => {
    expect(compactMetaLine(volumeHeader({ start_year: null }))).toBe(
      "37 of 716 issues read",
    );
  });

  it("singularises a one-issue volume", () => {
    expect(compactMetaLine(volumeHeader({ issue_total: 1, read_total: 1 }))).toBe(
      "1940 · 1 of 1 issue read",
    );
  });

  it("states the two dates without repeating the word read", () => {
    expect(compactReadLine(volumeHeader())).toBe("First 1 Jan 1940 · Last 3 Mar 1941");
  });

  it("prints no date line on a volume nothing has been read from", () => {
    expect(
      compactReadLine(volumeHeader({ read_total: 0, first_read: null, last_read: null })),
    ).toBeNull();
  });
});

describe("D160 the header is two rows below md", () => {
  it("draws row 1 as cover beside the title and gives row 2 the whole width", () => {
    stubMatchMedia(false);
    const { container } = renderVolume(volumeHeader());

    const row = container.querySelector<HTMLElement>("[data-header-row]");
    expect(row).not.toBeNull();
    // Two columns at the phone width, a row gap between them, and the pair it collapses
    // back into at the header's own 48rem.
    expect(row!.className).toContain("grid-cols-[auto_minmax(0,1fr)]");
    expect(row!.className).toContain("gap-y-2");
    expect(row!.className).toContain("@min-[48rem]:grid-cols-[auto_minmax(0,1fr)]");

    const cover = container.querySelector<HTMLElement>("[data-header-cover]");
    const head = container.querySelector<HTMLElement>("[data-header-head]");
    const metaRow = container.querySelector<HTMLElement>("[data-header-meta-row]");
    expect(cover).not.toBeNull();
    expect(head).not.toBeNull();
    expect(metaRow).not.toBeNull();

    // Row 1: the thumbnail in column 1, the label/title/name beside it.
    expect(cover!.className).toContain("col-start-1");
    expect(cover!.className).toContain("row-start-1");
    expect(cover!.className).toContain("w-20");
    expect(head!.className).toContain("col-start-2");
    expect(head!.className).toContain("row-start-1");

    // Row 2: spanning both columns, so nothing is squeezed into the 80px column.
    expect(metaRow!.className).toContain("col-span-2");
    expect(metaRow!.className).toContain("row-start-2");

    // One header, one row box — the pattern-6 flex row did not stay behind.
    expect(container.querySelectorAll("[data-header-row]")).toHaveLength(1);
  });

  it("shows the compact lines on a phone and the desktop line beside them for the rest", () => {
    stubMatchMedia(false);
    const { container } = renderVolume(volumeHeader());

    const compactMeta = container.querySelector<HTMLElement>("[data-compact-meta]");
    const compactRead = container.querySelector<HTMLElement>("[data-compact-read]");
    expect(compactMeta).not.toBeNull();
    expect(compactRead).not.toBeNull();
    expect(compactMeta!.textContent).toBe("1940 · 37 of 716 issues read");
    expect(compactRead!.textContent).toBe("First 1 Jan 1940 · Last 3 Mar 1941");

    // Both live in row 2, and both are hidden from `md` up.
    const row = container.querySelector<HTMLElement>("[data-header-meta-row]")!;
    expect(row.contains(compactMeta)).toBe(true);
    expect(row.contains(compactRead)).toBe(true);
    expect(compactMeta!.className).toContain("md:hidden");
    expect(compactRead!.className).toContain("md:hidden");

    // The desktop meta keeps its own node and its own class, hidden below `md` instead
    // of the other way round: one line, one breakpoint, no re-wrapping.
    const desktop = container.querySelector<HTMLElement>("[data-desktop-meta]")!;
    const desktopLine = desktop.parentElement!;
    expect(desktopLine.className).toContain("hidden");
    expect(desktopLine.className).toContain("md:block");
  });

  it("prints one meta node, not two, when the page passes no compact pair", () => {
    stubMatchMedia(false);
    const { container } = render(
      <EntityHeader
        kind="Character"
        title="Kathy Kane"
        meta={<span data-desktop-meta>1956 - 1984</span>}
        cover={COVER}
      />,
    );
    expect(container.querySelector("[data-compact-meta]")).toBeNull();
    expect(container.querySelector("[data-compact-read]")).toBeNull();
    const desktop = container.querySelector<HTMLElement>("[data-desktop-meta]")!;
    // The line the other pages have printed since D103, unchanged: no `hidden`.
    expect(desktop.parentElement!.className).not.toContain("hidden");
  });
});

describe("D160 the prose opens on a tap", () => {
  const PROSE =
    "The Man of Steel, from the first issue of Action Comics on, told across the " +
    "covers and reprints that followed him into the war years and out again, with " +
    "one paragraph of catalogue copy standing in for a synopsis.";

  it("clamps to three lines and expands on a click below md", () => {
    stubMatchMedia(false);
    const { container } = renderVolume(volumeHeader(), PROSE);

    const prose = container.querySelector<HTMLElement>("[data-entity-prose]")!;
    expect(prose.getAttribute("aria-expanded")).toBe("false");
    expect(prose.className).toContain("line-clamp-3");
    // The phone gets a cursor and a role; the container query takes both away again.
    expect(prose.className).toContain("@min-[48rem]:line-clamp-none");

    fireEvent.click(prose);
    expect(prose.getAttribute("aria-expanded")).toBe("true");
    expect(prose.className).not.toContain("line-clamp-3");

    fireEvent.click(prose);
    expect(prose.getAttribute("aria-expanded")).toBe("false");
    expect(prose.className).toContain("line-clamp-3");
  });

  it("also opens from the keyboard, so the tap is not the only way in", () => {
    stubMatchMedia(false);
    const { container } = renderVolume(volumeHeader(), PROSE);
    const prose = container.querySelector<HTMLElement>("[data-entity-prose]")!;
    expect(prose.getAttribute("role")).toBe("button");
    expect(prose.getAttribute("tabindex")).toBe("0");

    fireEvent.keyDown(prose, { key: "Enter" });
    expect(prose.getAttribute("aria-expanded")).toBe("true");
    fireEvent.keyDown(prose, { key: " " });
    expect(prose.getAttribute("aria-expanded")).toBe("false");
  });

  it("ignores the click from md up, where nothing is clamped", () => {
    stubMatchMedia(true);
    const { container } = renderVolume(volumeHeader(), PROSE);
    const prose = container.querySelector<HTMLElement>("[data-entity-prose]")!;
    fireEvent.click(prose);
    // Still collapsed state-wise, and the class list still clamps below `md` only.
    expect(prose.getAttribute("aria-expanded")).toBe("false");
    expect(prose.className).toContain("line-clamp-3");
    expect(prose.className).toContain("@min-[48rem]:line-clamp-none");
  });
});

describe("D170 the cover image itself opens the lightbox", () => {

  it("carries the click and the label on the image, with no overlay button", async () => {
    stubMatchMedia(false);
    const { container } = renderVolume(volumeHeader());

    // No [data-cover-zoom] element exists any more: the image is the trigger.
    expect(container.querySelector("[data-cover-zoom]")).toBeNull();
    const cover = container.querySelector<HTMLImageElement>('[data-entity-cover="true"]')!;
    expect(cover).not.toBeNull();
    expect(cover.getAttribute("role")).toBe("button");
    expect(cover.getAttribute("tabindex")).toBe("0");
    expect(cover.getAttribute("aria-label")).toBe("View the cover of Superman");
    // One image in the DOM, inside the cover box that wears the morph name.
    expect(container.querySelectorAll("img[data-entity-cover]")).toHaveLength(1);
    const coverBox = container.querySelector<HTMLElement>("[data-header-cover]")!;
    expect(coverBox.contains(cover)).toBe(true);
    expect(screen.queryByRole("dialog")).toBeNull();

    cover.focus();
    fireEvent.click(cover);

    const dialog = await waitFor(() => screen.getByRole("dialog"));
    const image = dialog.querySelector<HTMLImageElement>("[data-cover-lightbox-image]")!;
    expect(image.getAttribute("src")).toBe(COVER);
    expect(image.getAttribute("alt")).toBe("Superman");

    fireEvent.click(dialog.querySelector<HTMLElement>("[data-cover-lightbox-close]")!);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), {
      timeout: 3000,
    });
    // D60's rule, through the modal: focus lands back on the image that opened it.
    await waitFor(() => expect(document.activeElement).toBe(cover), { timeout: 3000 });
  });

  it("opens from the keyboard too, and closes on Escape", async () => {
    stubMatchMedia(false);
    const { container } = renderVolume(volumeHeader());
    const cover = container.querySelector<HTMLImageElement>('[data-entity-cover="true"]')!;

    fireEvent.keyDown(cover, { key: "Enter" });
    await waitFor(() => screen.getByRole("dialog"));

    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), {
      timeout: 3000,
    });
  });

  it("ignores the click from md up, where there is no zoom", () => {
    stubMatchMedia(true);
    const { container } = renderVolume(volumeHeader());
    const cover = container.querySelector<HTMLImageElement>('[data-entity-cover="true"]')!;
    fireEvent.click(cover);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("draws no trigger on an entity with no cover", () => {
    stubMatchMedia(false);
    const { container } = renderVolume(volumeHeader({ cover_url: null }));
    expect(container.querySelector("img[data-entity-cover]")).toBeNull();
    const empty = container.querySelector<HTMLElement>('[data-entity-cover="false"]')!;
    expect(empty.getAttribute("role")).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("D170 the cover controls sit in a row under the thumbnail below md", () => {

  it("renders change-image and favourite outside the cover box, not as overlays", () => {
    stubMatchMedia(false);
    const { container } = render(
      <EntityHeader
        kind="Volume"
        title="Superman"
        meta={<span data-desktop-meta>1940 - 1986</span>}
        cover={COVER}
        lightboxName="Superman"
        coverCorner={<button type="button" data-test-corner="true">edit</button>}
        coverAction={<button type="button" data-test-action="true">fav</button>}
      />,
    );

    const controls = container.querySelector<HTMLElement>("[data-cover-controls]")!;
    expect(controls).not.toBeNull();
    // Below md the row is static — a plain flex row — and the absolute overlay
    // positioning exists only from md up.
    const classes = controls.className.split(/\s+/);
    expect(classes).toContain("flex");
    expect(classes).toContain("mt-2");
    expect(classes.filter((name) => name.includes("absolute"))).toEqual(["md:absolute"]);
    // It is a sibling after the cover image inside the cover column — beneath the
    // thumbnail, above the arrows' footer — never an overlay on the picture.
    const coverBox = container.querySelector<HTMLElement>("[data-header-cover]")!;
    const image = container.querySelector('[data-entity-cover="true"]')!;
    expect(coverBox.contains(controls)).toBe(true);
    expect(
      image.compareDocumentPosition(controls) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(controls.querySelector("[data-test-corner]")).not.toBeNull();
    expect(controls.querySelector("[data-test-action]")).not.toBeNull();
    // No corner overlay divs remain anywhere in the header.
    expect(container.querySelector(".absolute.right-2")).toBeNull();
    expect(container.querySelector(".absolute.left-2")).toBeNull();
  });

  it("draws no controls row when the page passes neither", () => {
    stubMatchMedia(false);
    const { container } = renderVolume(volumeHeader());
    expect(container.querySelector("[data-cover-controls]")).toBeNull();
  });
});
