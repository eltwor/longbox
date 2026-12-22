import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  fetchLibrary,
  fetchLibraryGallery,
  setApiBaseUrl,
  setSessionToken,
  type GalleryData,
  type GalleryVolume,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import { NextReleasePill } from "./components/ui/NextReleasePill";
import { clearWarmedCovers, warmedCovers } from "./lib/covers";
import { PAGE_SIZE, cardFooter, normalize, orderVolumes, tabCounts } from "./lib/library";
import { type RecordedCall as Recorded, at, recordFetch, recorded, requireEnv, stopRecording, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const totalVolumes = Number(process.env.LONGBOX_TEST_VOLUMES ?? "0");
const totalIssues = Number(process.env.LONGBOX_TEST_ISSUES ?? "0");
const totalRead = Number(process.env.LONGBOX_TEST_READ ?? "0");
const favourites = Number(process.env.LONGBOX_TEST_FAVOURITES ?? "0");
const reading = Number(process.env.LONGBOX_TEST_READING ?? "0");
const toRead = Number(process.env.LONGBOX_TEST_TO_READ ?? "0");
const caughtUp = Number(process.env.LONGBOX_TEST_CAUGHT_UP ?? "0");
const partial = Number(process.env.LONGBOX_TEST_PARTIAL ?? "0");
const finished = Number(process.env.LONGBOX_TEST_FINISHED ?? "0");
const listCount = Number(process.env.LONGBOX_TEST_LISTS ?? "0");
const tag = process.env.LONGBOX_TEST_TAG ?? "";
const tagCount = Number(process.env.LONGBOX_TEST_TAG_COUNT ?? "0");
const toReadCandidate = Number(process.env.LONGBOX_TEST_TO_READ_ID ?? "0");

function element(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`no element for ${selector}`);
  return found;
}

function calls(method: string, url: string): Recorded[] {
  return recorded.filter((call) => call.method === method && call.url === url);
}

/** The three letters of each month, written out here so the pin cannot move with the
 * code it checks: a formatter that drifted to `Dec.` or `December` has to fail. */
const MONTHS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
];

/** D229: `2026-12-23` as the card says it — `next 23 Dec`. */
function dayMonth(iso: string): string {
  const [, month, day] = iso.split("-").map(Number);
  return `next ${day} ${MONTHS[month! - 1]}`;
}

/** A gallery row to render the pill from, when the shelf's own data is not the point. */
function galleryVolume(over: Partial<GalleryVolume> = {}): GalleryVolume {
  return {
    canonical_series_id: 1,
    cv_volume_id: 796,
    name: "Batman",
    start_year: 1940,
    cover_url: null,
    tint: null,
    issue_count: 716,
    read_count: 716,
    reading: false,
    in_reading: false,
    to_read: false,
    favourite: false,
    finished: false,
    caught_up: true,
    partial: false,
    ongoing: true,
    tags: [],
    last_read: null,
    next_release: { date: null, source: "none" },
    ...over,
  };
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  // M27's gate is live: the browser would send a cookie, jsdom has no jar, so the
  // same token travels as the header the API also accepts.
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  at("#/library");
  recordFetch();
});

afterEach(() => {
  cleanup();
  setSessionToken("");
  stopRecording();
});

describe("the Library against the real API", () => {
  /**
   * D199: the page asks for its first screen first, and for the next page while the
   * reader is deciding.
   *
   */
  it("D199: marks the first screen, and warms the next page's covers on a focus", async () => {
    const viewer = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await wait(() => {
      const found = viewer.container.querySelector<HTMLElement>('[data-view-panel="library"]');
      if (!found || found.querySelectorAll("[data-volume-card]").length === 0) {
        throw new Error("the shelf is still loading");
      }
      return found;
    });
    await wait(() => {
      const found = Array.from(
        panel.querySelectorAll<HTMLElement>("img[data-fade-image]"),
      );
      if (found.length === 0) throw new Error("the cards have no covers yet");
      return found;
    });
    const covers = Array.from(panel.querySelectorAll<HTMLElement>("img[data-fade-image]"));
    const high = covers.filter((cover) => cover.getAttribute("fetchpriority") === "high");
    // The literal is deliberate: asserting against the exported constant would move
    // the expectation with the rule, and a pin that follows the code proves nothing.
    expect(high.length, "the first screen is not marked high").toBe(8);
    expect(high.length).toBeLessThan(covers.length);
    expect(covers[0].getAttribute("fetchpriority")).toBe("high");
    // ... and the cover just past the first screen keeps the browser's own order.
    expect(covers[8].getAttribute("fetchpriority")).toBeNull();

    // A focus on Next is intent at once (D59), and the shelf's data is already here,
    // so the covers the click would start are the whole of its wait.
    clearWarmedCovers();
    within(panel).getByRole("button", { name: "Next" }).focus();
    await wait(() => expect(warmedCovers().length).toBeGreaterThan(0));
    const warmed = warmedCovers();
    expect(warmed.length).toBeGreaterThanOrEqual(PAGE_SIZE - 1);
    for (const src of warmed) expect(src).toContain("/covers?src=");
  });

  it("renders the shelf as cards, filters it by tab and tag, and keeps no table", async () => {
    const user = userEvent.setup();
    const viewer = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await wait(() =>
      element(viewer.container, '[data-view-panel="library"]'),
    );

    // --- the header: the shelf's size, and the search box -----------------
    await wait(() =>
      expect(panel.textContent).toContain("Library"),
    );
    // D57a: the shelf's three numbers are the figure strip, not a mono sentence
    // one row below it — the same totals twice was two chances to disagree.
    const headerFigures = await wait(() => {
      const found = panel.querySelectorAll<HTMLElement>('[data-component="FigureStrip"] [data-figure]');
      if (found.length !== 3) throw new Error("the Library strip has no three figures");
      return found;
    });
    const figureText = (index: number) =>
      headerFigures[index].textContent?.replace(/\s+/g, " ").trim();
    expect(figureText(0)).toBe(`${totalVolumes.toLocaleString("en-GB")} volumes`);
    expect(figureText(1)).toBe(`${totalIssues.toLocaleString("en-GB")} issues`);
    expect(figureText(2)).toBe(`${totalRead.toLocaleString("en-GB")} read on the shelf`);
    const search = await wait(() =>
      screen.getByLabelText("Search volumes") as HTMLInputElement,
    );
    expect(search.getAttribute("placeholder")).toBe("Search volumes…");

    const status = within(panel).getByRole("combobox", { name: "Shelf status" });
    const options = within(status).getAllByRole("option");
    expect(options.map((option) => option.textContent)).toEqual([
      `All volumes (${totalVolumes})`, `Favourites (${favourites})`, `Reading (${reading})`,
      `To read (${toRead})`, `Caught up (${caughtUp})`, `Partial (${partial})`, `Finished (${finished})`,
    ]);
    for (const option of options) {
      await user.selectOptions(status, option);
      expect((option as HTMLOptionElement).selected).toBe(true);
    }
    await user.selectOptions(status, "all");
    const lists = within(panel).getByRole("link", { name: /^Lists/ });
    expect(lists.getAttribute("href")).toBe("#/library?tab=lists");
    expect(lists.textContent).toBe(`Lists${listCount}`);

    // --- the grid: a page of cards, and no table anywhere ------------------
    expect(panel.querySelectorAll("table")).toHaveLength(0);
    expect(panel.querySelectorAll("tbody tr")).toHaveLength(0);

    const page = Math.ceil(totalVolumes / PAGE_SIZE);
    const cardsOnFirstPage = Math.min(PAGE_SIZE, totalVolumes);
    await wait(() =>
      expect(
        panel.querySelectorAll("[data-volume-card]").length,
      ).toBe(cardsOnFirstPage),
    );

    // Every volume is reachable: walk the pages and count them once.
    const seen = new Set<string>();
    for (let index = 1; index <= page; index += 1) {
      const cards = await wait(() => {
        const found = panel.querySelectorAll<HTMLElement>("[data-volume-card]");
        if (found.length === 0) throw new Error("no cards");
        return found;
      });
      for (const card of cards) seen.add(card.getAttribute("data-volume-card")!);
      if (index < page) {
        await user.click(within(panel).getByRole("button", { name: "Next" }));
        await wait(() =>
          expect(panel.textContent).toContain(`page ${index + 1} of ${page}`),
        );
      }
    }
    expect(seen.size).toBe(totalVolumes);
    // Back to the first page for the rest of the test: Prev walks back one page
    // at a time, which is the point of it.
    for (let index = page; index > 1; index -= 1) {
      await user.click(within(panel).getByRole("button", { name: "Prev" }));
      await wait(() =>
        expect(panel.textContent).toContain(`page ${index - 1} of ${page}`),
      );
    }

    // --- a card says how much of it is read, in mono ----------------------
    const firstCard = await wait(() => {
      const found = panel.querySelector<HTMLElement>("[data-volume-card]");
      if (!found) throw new Error("no card");
      return found;
    });
    const gallery: GalleryData = await fetchLibraryGallery();
    const ordered = orderVolumes(gallery.volumes);
    expect(firstCard.textContent).toContain(cardFooter(ordered[0]!));
    expect(firstCard.textContent).toContain("read");

    // --- pattern 15: the shelf's three quantities, stated once -----------
    const strip = element(panel, '[data-component="FigureStrip"]');
    expect(strip.getAttribute("data-kit-pattern")).toBe("figure-strip");
    const figures = Array.from(strip.querySelectorAll<HTMLElement>("[data-figure]"));
    // D57a: the third figure says *on the shelf* — it counts the marks inside these
    // volumes, where History's `Read all time` counts every mark on the shelf plus
    // the ones on CV-only issues outside it.
    expect(figures.map((figure) => figure.getAttribute("data-figure"))).toEqual([
      "Volumes",
      "Issues",
      "Read",
    ]);
    // ... and the page has no counts row: the strip is the counts.
    expect(panel.querySelector("[data-page-meta]")).toBeNull();
    expect(figures.map((figure) => figure.textContent)).toEqual([
      `${totalVolumes.toLocaleString("en-GB")} volumes`,
      `${totalIssues.toLocaleString("en-GB")} issues`,
      `${totalRead.toLocaleString("en-GB")} read on the shelf`,
    ]);
    // A figure is a count, never a rate: no bar, no percentage, no "8 / 8".
    expect(strip.textContent ?? "").not.toMatch(/\d\s*\/\s*\d|%/);

    // --- the stats line belongs to a filter, not to the shelf (D57a) ------
    // Unfiltered it repeated the strip's first and third numbers one row below them,
    // which is two chances to disagree; it appears when a filter narrows the set.
    const stats = () =>
      panel.querySelector("[data-shelf-stats]")?.textContent?.replace(/\s+/g, " ").trim() ?? "";
    expect(stats()).toBe("");

    // --- tabs filter: Favourites keeps only the starred volumes -----------
    await user.selectOptions(status, "favourites");
    await wait(() =>
      expect(panel.querySelectorAll("[data-volume-card]").length).toBe(favourites),
    );
    expect(stats()).toContain(`${favourites} volume`);

    // All tags clears the tag selector.
    await user.selectOptions(status, "all");
    await wait(() => expect(panel.querySelectorAll("[data-volume-card]").length).toBe(cardsOnFirstPage));
    expect(element(panel, '[data-component="TagRow"]').textContent).toContain("All");
    const tags = within(panel).getByRole("combobox", { name: "Filter by tag" });
    await user.selectOptions(tags, tag);
    await wait(() =>
      expect(panel.querySelectorAll("[data-volume-card]").length).toBe(
        Math.min(PAGE_SIZE, tagCount),
      ),
    );
    expect(stats()).toContain(`${tagCount} volume`);
    // The tag filter narrows the other tabs too, which is what a count means.
    await wait(() =>
      expect(
        within(status)
          .getByRole("option", { name: /^All/ })
          .textContent,
      ).toContain(String(tagCount)),
    );
    await user.selectOptions(tags, "");
    await wait(() =>
      expect(
        within(status).getByRole("option", { name: /^All/ }).textContent,
      ).toContain(String(totalVolumes)),
    );
    await wait(() =>
      expect(panel.querySelectorAll("[data-volume-card]").length).toBe(cardsOnFirstPage),
    );

    // --- the search box filters by name ----------------------------------
    const firstName = ordered[0]!.name;
    await user.type(search, firstName.slice(0, 3));
    await wait(() =>
      expect(panel.querySelectorAll("[data-volume-card]").length).toBeGreaterThan(0),
    );
    expect(panel.querySelectorAll("[data-volume-card]").length).toBeLessThanOrEqual(
      cardsOnFirstPage,
    );
    await user.clear(search);
    await wait(() =>
      expect(panel.querySelectorAll("[data-volume-card]").length).toBe(cardsOnFirstPage),
    );

    // --- no plumbing on the page -----------------------------------------
    const text = panel.textContent ?? "";
    for (const word of ["canonical", "comicvine", "gcd", "crosswalk", "cv_volume"]) {
      expect(text.toLowerCase()).not.toContain(word);
    }
    expect(panel.querySelectorAll("table")).toHaveLength(0);

    // --- a card opens its volume page ------------------------------------
    const first = ordered[0]!;
    const card = element(panel, `[data-volume-card="${first.canonical_series_id}"]`);
    // D74: the card's body is its link (D70), and the only other controls inside a card
    // are the star and the cover editor — both buttons, neither of which opens a volume.
    // This used to take "the first button that is not the star", which is the editor.
    const body = card.querySelector<HTMLAnchorElement>("a[href]");
    if (!body) throw new Error("the card is not a link");
    expect(body.getAttribute("href")).toBe(`#/volumes/${first.cv_volume_id}`);
    expect(card.textContent).toContain(first.name);
    await user.click(body);
    await wait(() =>
      expect(window.location.hash).toBe(`#/volumes/${first.cv_volume_id}`),
    );
  }, 180_000);

  it("stars a volume from its card and sees the Favourites tab follow it", async () => {
    const user = userEvent.setup();
    const viewer = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await wait(() =>
      element(viewer.container, '[data-view-panel="library"]'),
    );
    const status = await within(panel).findByRole("combobox", { name: "Shelf status" });

    // The grid, once the gallery has arrived — the tabs render before it.
    await wait(() =>
      expect(panel.querySelectorAll("[data-volume-card]").length).toBeGreaterThan(0),
    );
    // A volume on the first page that is not starred yet.
    const gallery = await fetchLibraryGallery();
    const plain = orderVolumes(gallery.volumes)
      .slice(0, PAGE_SIZE)
      .find((volume) => !volume.favourite);
    if (!plain) throw new Error("every volume on page 1 is already a favourite");

    const star = element(panel, `[data-favourite-toggle="${plain.canonical_series_id}"]`);
    expect(star.getAttribute("aria-pressed")).toBe("false");

    await user.click(star);
    await wait(() => {
      const puts = calls("PUT", `${apiBase}/series/${plain.canonical_series_id}/favourite`);
      expect(puts.length).toBe(1);
      expect(puts[0]?.status).toBe(200);
    });
    // The star and the tab count both come back from the server, not from the
    // click: the page refetches the gallery once.
    await wait(() =>
      expect(
        element(panel, `[data-favourite-toggle="${plain.canonical_series_id}"]`).getAttribute(
          "aria-pressed",
        ),
      ).toBe("true"),
    );
    await wait(() =>
      expect(
        within(status).getByRole("option", { name: /^Favourites/ }).textContent,
      ).toContain(String(favourites + 1)),
    );

    // And the star comes off again, leaving the shelf as it was.
    await user.click(
      element(panel, `[data-favourite-toggle="${plain.canonical_series_id}"]`),
    );
    await wait(() => {
      const deletes = calls(
        "DELETE",
        `${apiBase}/series/${plain.canonical_series_id}/favourite`,
      );
      expect(deletes.length).toBe(1);
      expect(deletes[0]?.status).toBe(200);
    });
    await wait(() =>
      expect(
        within(status).getByRole("option", { name: /^Favourites/ }).textContent,
      ).toContain(String(favourites)),
    );
  }, 120_000);

  it("shows the lists it has, and creates one from the tab header", async () => {
    const user = userEvent.setup();
    const viewer = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await wait(() =>
      element(viewer.container, '[data-view-panel="library"]'),
    );
    await user.click(within(panel).getByRole("link", { name: /^Lists/ }));

    const tab = await wait(() => element(panel, "[data-lists-tab]"));
    // The new list is an inline input in the tab, never a modal.
    expect(screen.getByLabelText("New list name")).toBeTruthy();
    // The rows are the gallery payload's, and the gallery arrives after the tab does:
    // the count is awaited rather than read from the first render (D149 pinned this;
    // the assertion used to win the race by luck).
    await wait(() =>
      expect(tab.querySelectorAll("[data-list-row]").length).toBe(listCount),
    );
    expect(panel.querySelectorAll("[data-volume-card]")).toHaveLength(0);
    expect(panel.querySelectorAll("table")).toHaveLength(0);
  }, 60_000);

  it("derives the To read pile, and there is no stored mark to write", async () => {
    const user = userEvent.setup();
    // D4b made the tab ignore a stored mark; M18 dropped the table and its endpoints, so
    // the derived rule is the only answer there is. The tab counts the volumes with
    // nothing read and the Reading flag.
    const viewer = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await wait(() =>
      element(viewer.container, '[data-view-panel="library"]'),
    );
    const status = await within(panel).findByRole("combobox", { name: "Shelf status" });
    await user.selectOptions(status, "to_read");
    await wait(() =>
      expect(panel.querySelectorAll("[data-volume-card]").length).toBe(toRead),
    );
    expect(
      panel.querySelector<HTMLElement>(`[data-volume-card="${toReadCandidate}"]`),
    ).toBeNull();
  }, 60_000);

  /**
   * D229: a caught-up card says when the next issue lands, in its caption.
   *
   * The date is the volume page's own: the owner's override if there is one, else the
   * estimate from the book's dates, else nothing. The page draws only the date — the
   * source stays in the attribute, because a source is plumbing (DESIGN.md pattern 12).
   */
  it("D229: a caught-up card carries the series' next release in its caption", async () => {
    const gallery: GalleryData = await fetchLibraryGallery();
    const ordered = orderVolumes(gallery.volumes);
    // Every card carries the field, with a source the volume page also answers with.
    for (const volume of gallery.volumes) {
      expect(["none", "estimate", "override"]).toContain(volume.next_release.source);
      expect(volume.next_release.date === null || /^\d{4}-\d{2}-\d{2}$/.test(volume.next_release.date)).toBe(
        true,
      );
    }

    const viewer = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await wait(() =>
      element(viewer.container, '[data-view-panel="library"]'),
    );
    await wait(() => {
      if (panel.querySelectorAll("[data-volume-card]").length === 0) {
        throw new Error("the shelf is still loading");
      }
      return true;
    });

    // The rule, card by card over the first page: a pill for a caught-up volume with a
    // date, and for nothing else.
    const firstPage = ordered.slice(0, PAGE_SIZE);
    for (const volume of firstPage) {
      const card = element(panel, `[data-volume-card="${volume.canonical_series_id}"]`);
      expect(
        card.querySelector("[data-next-release]") !== null,
        `${volume.name}: caught_up=${volume.caught_up} date=${volume.next_release.date}`,
      ).toBe(Boolean(volume.caught_up && volume.next_release.date));
    }

    // A caught-up card with a date: the caption contains the year and release, and it reads as the
    // payload says. The year itself is unchanged — the pill is added, not substituted.
    const caughtUpDated = firstPage.find(
      (volume) => volume.caught_up && volume.next_release.date !== null,
    );
    if (!caughtUpDated) throw new Error("no caught-up card on page 1 carries a next release");
    const pill = element(
      element(panel, `[data-volume-card="${caughtUpDated.canonical_series_id}"]`),
      "[data-next-release]",
    );
    expect(pill.getAttribute("data-next-release")).toBe(caughtUpDated.next_release.source);
    const label = dayMonth(caughtUpDated.next_release.date!);
    expect(pill.textContent?.replace(/\s+/g, " ").trim()).toBe(label);
    const caption = pill.closest("[data-card-caption]");
    expect(caption?.querySelector(".tabular-nums > span")?.textContent).toBe(String(caughtUpDated.start_year));
    expect(caption?.querySelector("[data-card-ongoing]")?.textContent).toContain("Ongoing");

    // A volume that is not caught up says nothing, even with a date in hand.
    const plainDated = firstPage.find(
      (volume) => !volume.caught_up && volume.next_release.date !== null,
    );
    if (!plainDated) throw new Error("no other card on page 1 carries a next release");
    expect(
      element(panel, `[data-volume-card="${plainDated.canonical_series_id}"]`).querySelector(
        "[data-next-release]",
      ),
    ).toBeNull();

    // A caught-up volume nothing dates shows no pill either — and still prints its year.
    const caughtUpUndated = firstPage.find(
      (volume) => volume.caught_up && volume.next_release.date === null,
    );
    if (caughtUpUndated) {
      const card = element(panel, `[data-volume-card="${caughtUpUndated.canonical_series_id}"]`);
      expect(card.querySelector("[data-next-release]")).toBeNull();
      expect(card.textContent).toContain(String(caughtUpUndated.start_year));
    }

    // D123: the pill is a statement, never a status — the counts and the flags are the
    // server's, card for card, whether or not a date is drawn.
    for (const volume of firstPage) {
      const card = element(panel, `[data-volume-card="${volume.canonical_series_id}"]`);
      expect(card.textContent).toContain(cardFooter(volume));
    }
  }, 120_000);

  /**
   * D229's two silences, at the component's own boundary so they hold whatever the
   * shelf happens to hold today: a caught-up volume with no date, and a volume that is
   * not caught up at all.
   */
  it("D229: the pill needs both a caught-up volume and a date", () => {
    const pillFor = (over: Partial<GalleryVolume>) => {
      const { container } = render(<NextReleasePill volume={galleryVolume(over)} />);
      return container.querySelector<HTMLElement>("[data-next-release]");
    };

    // Caught up, and the estimate says when: the card's own words.
    const shown = pillFor({ next_release: { date: "2026-12-23", source: "estimate" } });
    if (!shown) throw new Error("the caught-up card drew no pill");
    expect(shown.textContent?.replace(/\s+/g, " ").trim()).toBe("next 23 Dec");
    // The source rides in the attribute; it is never printed (DESIGN.md pattern 12).
    expect(shown.getAttribute("data-next-release")).toBe("estimate");
    expect(shown.textContent).not.toContain("estimate");
    const skin = shown.getAttribute("class") ?? "";
    expect(skin).toContain("text-[0.68rem]");
    expect(skin).toContain("font-medium");
    expect(skin).toContain("text-accent-soft");
    expect(skin).not.toContain("uppercase");
    expect(shown.querySelectorAll("svg")).toHaveLength(1);
    expect(skin).not.toContain("rounded");
    expect(skin).not.toContain("bg-");

    // Nothing dates the run (`source: none`) — silence, not a guess.
    expect(pillFor({ next_release: { date: null, source: "none" } })).toBeNull();
    // A volume still being read is not waiting for its next issue.
    expect(
      pillFor({ caught_up: false, next_release: { date: "2026-12-23", source: "estimate" } }),
    ).toBeNull();
    // Neither is a finished run, nor one whose state nothing states (`ongoing: null`).
    expect(
      pillFor({
        caught_up: false,
        finished: true,
        ongoing: false,
        next_release: { date: "2026-12-23", source: "override" },
      }),
    ).toBeNull();
    expect(
      pillFor({ caught_up: false, ongoing: null, next_release: { date: "2027-01-06", source: "estimate" } }),
    ).toBeNull();
  });

  /**
   * D231: the Caught up tab leads with the nearest next release, and no other tab does.
   *
   * The owner's words: "can the caught up tab sort the comics by the nearest possible
   * results? the comics that gonna come out this week first." The expectation is built
   * here from the payload — sort the caught-up cards by the date D229 already puts on
   * them, the undated ones after all of them in the wall's order — rather than read back
   * out of the page's own function, because a pin that asks the code what to expect
   * proves nothing.
   */
  it("D231: the Caught up tab leads with the nearest next release", async () => {
    const gallery: GalleryData = await fetchLibraryGallery();
    const wall = orderVolumes(gallery.volumes);
    const caught = wall.filter((volume) => volume.caught_up);
    const dayOf = (volume: GalleryVolume) => volume.next_release.date;
    const dated = caught
      .map((volume, index) => ({ volume, index }))
      .filter((entry) => dayOf(entry.volume) !== null)
      .sort(
        (left, right) =>
          String(dayOf(left.volume)).localeCompare(String(dayOf(right.volume))) ||
          left.index - right.index,
      )
      .map((entry) => entry.volume);
    // Nothing dates the run: after every card that does, and in the wall's own order.
    const expectedCaught = [...dated, ...caught.filter((volume) => dayOf(volume) === null)];
    const ids = (volumes: GalleryVolume[]) => volumes.map((volume) => volume.canonical_series_id);
    expect(caught.length).toBe(caughtUp);
    // The pin only says something if there are two dates to put in order.
    expect(new Set(dated.map(dayOf)).size).toBeGreaterThan(1);

    const user = userEvent.setup();
    const viewer = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await wait(() => element(viewer.container, '[data-view-panel="library"]'));
    const status = await within(panel).findByRole("combobox", { name: "Shelf status" });
    await wait(() => {
      if (panel.querySelectorAll("[data-volume-card]").length === 0) {
        throw new Error("the shelf is still loading");
      }
      return true;
    });
    const rendered = () =>
      Array.from(panel.querySelectorAll<HTMLElement>("[data-volume-card]")).map((card) =>
        Number(card.getAttribute("data-volume-card")),
      );

    // --- Caught up: soonest first, undated last ----------------------------
    await user.selectOptions(status, "caught_up");
    await wait(() =>
      expect(rendered()).toEqual(ids(expectedCaught).slice(0, PAGE_SIZE)),
    );
    // Said as dates, so a failure names what the owner asked for: never a later release
    // in front of an earlier one, and never an undated card in front of either.
    const shownDays = rendered().map((id) =>
      dayOf(caught.find((volume) => volume.canonical_series_id === id)!),
    );
    const firstUndated = shownDays.indexOf(null);
    const shownHere = Math.min(caught.length, PAGE_SIZE);
    expect(shownDays.filter((day) => day === null)).toHaveLength(
      shownHere - Math.min(dated.length, shownHere),
    );
    for (let index = 1; index < (firstUndated === -1 ? shownDays.length : firstUndated); index += 1) {
      expect(String(shownDays[index - 1]) <= String(shownDays[index])).toBe(true);
    }
    // The count is the server's, and a new order moves no number: the tab says the same
    // thing it said before the sort.
    expect(
      within(status).getByRole("option", { name: /^Caught up/ }).textContent?.trim(),
    ).toBe(`Caught up (${caughtUp})`);

    // --- a box typed here still ranks, on top of that order ----------------
    // The card *named* exactly what is typed leads, and the rest of the matches keep
    // the tab's next-release order.
    const wordsOf = (volume: GalleryVolume) =>
      normalize(volume.name)
        .split(" ")
        .filter((word) => word !== "");
    const exact = expectedCaught.find((volume) => {
      const name = normalize(volume.name);
      return (
        wordsOf(volume).length === 1 &&
        expectedCaught.some((other) => other !== volume && wordsOf(other).includes(name))
      );
    });
    const search = screen.getByLabelText("Search volumes") as HTMLInputElement;
    if (exact) {
      const wanted = normalize(exact.name);
      const matches = expectedCaught.filter(
        (volume) =>
          normalize(volume.name) === wanted ||
          wordsOf(volume).some((word) => word.startsWith(wanted)),
      );
      const ranked = [
        ...matches.filter((volume) => normalize(volume.name) === wanted),
        ...matches.filter((volume) => normalize(volume.name) !== wanted),
      ];
      await user.type(search, exact.name);
      await wait(() => expect(rendered()).toEqual(ids(ranked)));
      // ... and the order it interrupted is back once the box is empty again.
      await user.clear(search);
      await wait(() =>
        expect(rendered()).toEqual(ids(expectedCaught).slice(0, PAGE_SIZE)),
      );
    }

    // --- every other tab keeps the wall ------------------------------------
    // The Reading tab over the same shelf: the wall's order, card for card, however soon
    // any of these volumes' next issues land.
    await user.selectOptions(status, "reading");
    const readingTab = wall.filter((volume) => volume.in_reading);
    await wait(() => expect(rendered()).toEqual(ids(readingTab).slice(0, PAGE_SIZE)));
    expect(readingTab.length).toBe(reading);
  }, 180_000);
});
