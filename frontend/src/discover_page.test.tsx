/**
 * D9's done-check, in the browser-shaped half: jsdom against a real server.
 *
 * The claim is copy and badges, so the assertions are about text and classes on
 * the rendered page:
 *
 * - **no "1 issues" anywhere** — the driver hands over a catalogue volume with
 *   exactly one issue, the grid finds it through the local filter, and the card,
 *   the header and the whole panel are scanned for the defect;
 * - **titles are clamped to two lines** — the class on the card's `h3`;
 * - **the All / On shelf chips are there** — and On shelf asks the server, so the
 *   total it states is the shelf's, not one page's;
 * - **the header is mono and says both numbers** — "9,735 volumes · page 1 of 195";
 * - **the grid is the shared wall** — `cardGrid`'s container-query classes, no
 *   media-query step left on it, inside the page-level `@container` (D34).
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { recordFetch, recorded, requireEnv, stopRecording } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const totalVolumes = Number(process.env.LONGBOX_TEST_TOTAL ?? "0");
const pageCount = Number(process.env.LONGBOX_TEST_PAGES ?? "0");
const ownedTotal = Number(process.env.LONGBOX_TEST_OWNED_TOTAL ?? "0");
const singleName = process.env.LONGBOX_TEST_SINGLE_NAME ?? "";

function cards(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>("[data-cv-volume]"));
}

/** A chip by its word. The badge on a card says "On shelf" too, so scope to the row. */
function chip(panel: HTMLElement, name: string): HTMLElement {
  const row = panel.querySelector<HTMLElement>("[data-discover-chips]");
  if (!row) throw new Error("the chips row is missing");
  return within(row).getByRole("button", { name });
}

function discoveryRequests(): string[] {
  return recorded
    .map((call) => call.url)
    .filter((url) => url.includes("/discovery/volumes"));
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

async function openDiscover(container: HTMLElement): Promise<HTMLElement> {
  await waitFor(() => {
    const found = container.querySelector('[data-view-panel="discover"]');
    if (!(found instanceof HTMLElement)) throw new Error("no discover panel");
    return found;
  });
  return container.querySelector<HTMLElement>('[data-view-panel="discover"]')!;
}

describe("the Discover page against the real API", () => {
  it("pluralises every count, clamps its titles and filters the shelf", async () => {
    const user = userEvent.setup();
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await user.click(screen.getByRole("link", { name: "Discover" }));
    const panel = await openDiscover(view.container);
    await waitFor(() => expect(cards(panel).length).toBe(50), { timeout: 20_000 });

    // --- The header: one mono line, both numbers --------------------------
    const meta = within(panel).getByText(
      new RegExp(`^${totalVolumes.toLocaleString("en-GB")} volumes · page 1 of ${pageCount}$`),
    );
    expect(meta.className).toContain("font-mono");
    expect(meta.className).toContain("tabular-nums");

    // D30: the one sentence under the title is the Prose line role.
    const subtitle = panel.querySelector<HTMLElement>(
      '[data-component="PageHeader"] p',
    )!;
    expect(subtitle.className).toContain("font-display");
    expect(subtitle.className).toContain("italic");

    // --- Titles are clamped to two lines, and the grid is unchanged -------
    // D33: the title is the shared card's `h3`, so the pin follows the card.
    const titles = Array.from(
      panel.querySelectorAll<HTMLElement>('[data-component="VolumeCard"] h3'),
    );
    expect(titles.length).toBe(50);
    expect(titles.every((title) => title.className.includes("line-clamp-2"))).toBe(
      true,
    );
    // D34: the wall is the shared `cardGrid`, so it answers the page's container
    // rather than the window — and the page provides that container.
    const grid = panel.querySelector<HTMLElement>("[data-discover-grid]");
    expect(grid?.className).toContain("grid-cols-2");
    expect(grid?.className).toContain("@min-[48rem]:grid-cols-3");
    expect(grid?.className).toContain("@min-[80rem]:grid-cols-4");
    expect(grid?.className).toContain("@min-[96rem]:grid-cols-5");
    expect(grid?.className).not.toContain("md:grid-cols");
    expect(grid?.className).not.toContain("xl:grid-cols");
    expect(grid?.className).not.toContain("2xl:grid-cols");
    const main = view.container.querySelector<HTMLElement>("main");
    expect(main?.className).toContain("@container");
    expect(main?.className).toContain("max-w-7xl");

    // --- D33: one card, two variants -------------------------------------
    // A catalogue volume is the shared card with nothing to write to: no star, no
    // read line, no cover editor — and it states the fact it does own, its issue
    // count, in the pluralise helper's words.
    const catalogueCard = cards(panel).find(
      (card) => card.querySelector("[data-owned]") === null,
    );
    expect(catalogueCard).toBeDefined();
    expect(
      catalogueCard!.querySelector('[data-component="VolumeCard"]'),
    ).not.toBeNull();
    expect(catalogueCard!.querySelector("[data-favourite-toggle]")).toBeNull();
    expect(catalogueCard!.querySelector("[data-cover-edit]")).toBeNull();
    expect(catalogueCard!.textContent).not.toMatch(/\d+ of \d+ read/);
    expect(catalogueCard!.textContent).toMatch(/\d+ issues? · /);

    // --- "1 issue", never "1 issues" --------------------------------------
    const filter = within(panel).getByLabelText("Filter volumes by name");
    await user.type(filter, singleName);
    const single = await waitFor(
      () => {
        const found = cards(panel).find((card) =>
          card.textContent?.includes(singleName),
        );
        if (!found) throw new Error(`${singleName} is not on the filtered grid`);
        return found;
      },
      { timeout: 20_000 },
    );
    // The card that holds exactly one issue says so, in the singular, and the
    // plural is nowhere on the page — not on a card, not in the header.
    expect(single.textContent).toContain("1 issue");
    expect(single.textContent).toContain("·");
    expect(panel.textContent).not.toContain("1 issues");
    expect(view.container.textContent).not.toContain("1 issues");

    // --- The chips -------------------------------------------------------
    const chips = Array.from(
      panel.querySelectorAll<HTMLElement>("[data-discover-chips] [data-component='Chip']"),
    );
    // D11 added the third chip, and its count is the catalogue's own.
    expect(chips.map((chip) => chip.textContent?.trim()).slice(0, 2)).toEqual([
      "All",
      "On shelf",
    ]);
    expect(chips).toHaveLength(3);
    expect(chips[2]?.textContent?.trim()).toMatch(/^Ongoing · \d+$/);
    expect(chips[0]?.querySelector("button")?.getAttribute("aria-pressed")).toBe(
      "true",
    );

    await user.clear(filter);
    await waitFor(() => expect(cards(panel).length).toBe(50), { timeout: 20_000 });

    // On shelf is a server filter: the request says so, the total is the shelf's,
    // and every card that comes back carries the badge.
    await user.click(chip(panel, "On shelf"));
    await waitFor(
      () => {
        expect(discoveryRequests().some((url) => url.includes("on_shelf=true"))).toBe(
          true,
        );
      },
      { timeout: 20_000 },
    );
    const shelfMeta = await waitFor(
      () => {
        const found = within(panel).getByText(
          new RegExp(
            `^${ownedTotal.toLocaleString("en-GB")} volumes? · page 1 of \\d+$`,
          ),
        );
        return found;
      },
      { timeout: 20_000 },
    );
    expect(shelfMeta.textContent).toContain(
      `${ownedTotal.toLocaleString("en-GB")} volume`,
    );
    await waitFor(
      () => {
        const shown = cards(panel);
        expect(shown.length).toBeGreaterThan(0);
        expect(shown.length).toBeLessThanOrEqual(50);
        expect(shown.every((card) => card.querySelector("[data-owned='true']"))).toBe(
          true,
        );
      },
      { timeout: 20_000 },
    );

    // --- D33: and a shelf volume is the Library card, controls and all ----
    // The star is the selector: a shelf volume with a series row carries it, and the
    // read line, the cover editor and the chip come with the same card.
    const shelfCard = cards(panel).find(
      (card) => card.querySelector("[data-favourite-toggle]") !== null,
    )!;
    expect(shelfCard).toBeDefined();
    expect(shelfCard.querySelector("[data-cover-edit]")).not.toBeNull();
    expect(shelfCard.textContent).toMatch(/\d+ of \d+ read/);
    expect(shelfCard.textContent).toContain("On shelf");

    // --- D34: the overlay is portalled out of the containers --------------
    // A container is a layout-containment box, so a `position: fixed` overlay
    // left in the tree would anchor to the card it was opened from once every
    // card and `<main>` are containers. The dialog must therefore be a child of
    // the body, not of the page's content column.
    await user.click(shelfCard.querySelector<HTMLElement>("[data-cover-edit]")!);
    const dialog = await waitFor(() => {
      const found = document.querySelector<HTMLElement>('[role="dialog"]');
      if (!found) throw new Error("the cover dialog did not open");
      return found;
    });
    expect(dialog.closest("main")).toBeNull();
    expect(dialog.parentElement?.parentElement).toBe(document.body);
    await user.keyboard("{Escape}");
    await waitFor(() =>
      expect(document.querySelector('[role="dialog"]')).toBeNull(),
    );

    // --- D33: the star is the Library's control, wired the same way -------
    // It writes, so the driver digests user_series_favourite around this run: one
    // click toggles it, the second puts it back, and the refetch between them is
    // what re-renders the card.
    const starNow = () =>
      cards(panel)
        .find((card) => card.querySelector("[data-favourite-toggle]") !== null)!
        .querySelector<HTMLElement>("[data-favourite-toggle]")!;
    const shelfSeries = Number(starNow().getAttribute("data-favourite-toggle"));
    const before = starNow().getAttribute("aria-pressed");
    await user.click(starNow());
    await waitFor(
      () => expect(starNow().getAttribute("aria-pressed")).not.toBe(before),
      { timeout: 20_000 },
    );
    const wrote = recorded.filter(
      (call) =>
        call.url === `${apiBase}/series/${shelfSeries}/favourite` &&
        call.status === 200,
    );
    expect(wrote).toHaveLength(1);
    await user.click(starNow());
    await waitFor(
      () => expect(starNow().getAttribute("aria-pressed")).toBe(before),
      { timeout: 20_000 },
    );
    const starCalls = recorded.filter(
      (call) => call.url === `${apiBase}/series/${shelfSeries}/favourite`,
    );
    expect(starCalls.map((call) => call.method)).toEqual(
      before === "true" ? ["DELETE", "PUT"] : ["PUT", "DELETE"],
    );

    // Back to All: the catalogue again, and the shelf filter is in the URL.
    await user.click(chip(panel, "All"));
    await waitFor(
      () => {
        expect(discoveryRequests().at(-1)).toContain("on_shelf=false");
      },
      { timeout: 20_000 },
    );
    await waitFor(() => expect(cards(panel).length).toBe(50), { timeout: 20_000 });

    console.log(`REQUESTS ${JSON.stringify(recorded.map((call) => call.url))}`);
  }, 240_000);

/**
 * D91: the reload button, on the real page against the real API.
 *
 * The claim is one icon and one pass: it re-reads the publisher page, enriches the
 * volumes that were not there before, and says how many it pulled. The server this
 * file is pointed at has `LONGBOX_CV_RECORDED` set to a three-page fixture — the
 * publisher page, the fifty-id volume page, and the publisher page again — so the
 * second click has a page to read and the first has the two volumes it adds.
 *
 * jsdom proves the parts a reader sees: the button is an icon with an accessible name
 * and no words, the toast states the number, the grid is the server's answer again
 * afterwards, and the two new volumes carry their covers. The call count and the
 * refusal paths are `tests/test_fetch_status.py`'s.
 */
describe("the catalogue reload on the Discover page (D91)", () => {
  const band = process.env.LONGBOX_TEST_RELOAD_NAME ?? "";
  // The D9 run above points at a server with no recorded ComicVine transport, so the
  // case only exists when the reload server handed the fixture over.
  const whenRecorded = band ? it : it.skip;

  whenRecorded("pulls the new volumes, toasts the count, and says so again when nothing is new", async () => {
    const user = userEvent.setup();
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await user.click(screen.getByRole("link", { name: "Discover" }));
    const panel = await openDiscover(view.container);

    // The filter finds the one band volume the catalogue already has: the fixture adds
    // two more with the same prefix, so a card count of 3 is the reload's own doing.
    const filter = panel.querySelector<HTMLInputElement>("#volume-filter")!;
    await user.type(filter, band);
    await waitFor(() => expect(cards(panel).length).toBe(1), { timeout: 20_000 });

    // --- the button: an icon, a name, no words -------------------------------
    const button = within(panel).getByRole("button", {
      name: "Reload catalogue from ComicVine",
    });
    expect(button.textContent?.trim()).toBe("");
    expect(button.querySelector("svg")).toBeTruthy();
    expect(button.hasAttribute("data-catalogue-reload")).toBe(true);

    await user.click(button);

    // --- the toast states the number ----------------------------------------
    const toastText = () =>
      document.querySelector<HTMLElement>("[data-toast]")?.textContent ?? "";
    await waitFor(() => expect(toastText()).toContain("Pulled 2 new volumes"), {
      timeout: 90_000,
    });
    // The job finished, so the button is pressable again.
    await waitFor(() => expect(button.hasAttribute("disabled")).toBe(false), {
      timeout: 30_000,
    });

    // --- the grid is the server's answer again, with the covers -------------
    await waitFor(() => expect(cards(panel).length).toBe(3), { timeout: 20_000 });
    const fresh = cards(panel).filter((card) => card.dataset.enriched === "true");
    expect(fresh).toHaveLength(2);
    for (const card of fresh) {
      const cover = card.querySelector<HTMLImageElement>("img");
      // D92: the card's src is this machine's cover cache now, so the URL it names is
      // the address inside the query, not the address itself.
      expect(decodeURIComponent(cover?.getAttribute("src") ?? "")).toContain("/zz-d91-new-");
      // The year came from the same fifty-id call: enriched, not just inserted.
      expect(card.textContent ?? "").toMatch(/(1997|1998)/);
    }

    // --- and the second click says nothing is new --------------------------
    await user.click(button);
    await waitFor(() => expect(toastText()).toContain("No new volumes"), {
      timeout: 90_000,
    });
    expect(cards(panel).length).toBe(3);

    console.log(`REQUESTS ${JSON.stringify(recorded.map((call) => call.method + " " + call.url))}`);
  }, 300_000);
});
});
