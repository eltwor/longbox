import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, fetchLibraryGallery, setApiBaseUrl } from "./api";
import { LibraryPage } from "./LibraryPage";
import { PAGE_SIZE } from "./lib/library";
import { at, recordFetch, recorded, requireEnv, stopRecording } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const readingSeries = Number(process.env.LONGBOX_TEST_READING_SERIES ?? "0");
const readingName = process.env.LONGBOX_TEST_READING_NAME ?? "";
const tagName = process.env.LONGBOX_TEST_TAG ?? "";
const tagCount = Number(process.env.LONGBOX_TEST_TAG_COUNT ?? "0");
const tagSeries = Number(process.env.LONGBOX_TEST_TAG_SERIES ?? "0");
const characterId = Number(process.env.LONGBOX_TEST_CHARACTER ?? "0");
const characterSearch = process.env.LONGBOX_TEST_CHARACTER_SEARCH ?? "";
const ownedVolume = process.env.LONGBOX_TEST_OWNED_VOLUME ?? "";

// The database behind this test has just been rebuilt when it runs in the full
// suite, so the first query of the run is genuinely slow. 15s, not the 1s default.
function wait<T>(callback: () => T) {
  return waitFor(callback, { timeout: 15_000 });
}

function element(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`${selector} is missing`);
  return found;
}

async function mount() {
  return render(<LibraryPage data={await fetchLibrary()} />);
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  at("#/library");
  recordFetch();
});

afterEach(() => {
  cleanup();
  stopRecording();
});

describe("the shelf's stored marks, in the UI", () => {
  it("shows the reading and tagged volumes and writes only the favourite", async () => {
    const user = userEvent.setup();
    const viewer = await mount();
    const panel = await wait(() =>
      element(viewer.container, '[data-view-panel="library"]'),
    );
    const status = within(panel).getByRole("combobox", { name: "Shelf status" });
    await wait(() =>
      expect(panel.querySelectorAll("[data-volume-card]").length).toBeGreaterThan(0),
    );

    // --- Reading is the stored mark *and* work still in progress (D20) ----
    // D20 derived the tab: a flagged volume with nothing read is "To read" and a
    // finished one is "Finished", so neither belongs here. `in_reading` is the
    // server's answer to that rule, and the page reads the same field.
    const gallery = await fetchLibraryGallery();
    const reading = gallery.volumes.filter((volume) => volume.in_reading);
    await user.selectOptions(status, "reading");
    await wait(() =>
      expect(panel.querySelectorAll("[data-volume-card]").length).toBe(
        Math.min(PAGE_SIZE, reading.length),
      ),
    );

    // The named one is in there, found the way a reader would find it.
    const search = screen.getByLabelText("Search volumes") as HTMLInputElement;
    await user.type(search, readingName);
    const readingCard = await wait(() =>
      element(panel, `[data-volume-card="${readingSeries}"]`),
    );
    expect(readingCard.textContent).toContain(readingName);
    await user.clear(search);

    // --- Tags are stored per series, and the chip row reads them ----------
    await user.selectOptions(status, "all");
    await wait(() => element(panel, `[data-tag-chip="${tagName}"]`));
    const tagFilter = within(panel).getByRole("combobox", { name: "Filter by tag" });
    await user.selectOptions(tagFilter, tagName);
    await wait(() =>
      expect(panel.querySelectorAll("[data-volume-card]").length).toBe(
        Math.min(PAGE_SIZE, tagCount),
      ),
    );
    expect(element(panel, `[data-volume-card="${tagSeries}"]`)).toBeTruthy();
    await user.selectOptions(tagFilter, "");

    // --- Favourite is the one mark the page writes ------------------------
    // A volume on the page that is not starred yet, found the way a reader
    // finds it: it is the first card with an empty star.
    const unstarred = await wait(() => {
      const found = panel.querySelector<HTMLElement>(
        '[data-favourite-toggle][data-favourite="false"]',
      );
      if (!found) throw new Error("no unstarred card on this page");
      return found;
    });
    const written = Number(unstarred.getAttribute("data-favourite-toggle"));
    const star = () => element(panel, `[data-favourite-toggle="${written}"]`);
    expect(star().getAttribute("aria-pressed")).toBe("false");

    await user.click(star());
    await wait(() =>
      expect(
        recorded.filter(
          (call) =>
            call.method === "PUT" && call.url === `${apiBase}/series/${written}/favourite`,
        ).map((call) => call.status),
      ).toEqual([200]),
    );
    await wait(() => expect(star().getAttribute("aria-pressed")).toBe("true"));

    await user.click(star());
    await wait(() =>
      expect(
        recorded.filter(
          (call) =>
            call.method === "DELETE" &&
            call.url === `${apiBase}/series/${written}/favourite`,
        ).map((call) => call.status),
      ).toEqual([200]),
    );
    await wait(() => expect(star().getAttribute("aria-pressed")).toBe("false"));

    // --- the M20 vocabulary rule holds everywhere -------------------------
    // The library view carries no shelf-membership badge at all, so there is no
    // "Owned" label to find. (Issue titles are prose: one of them really is
    // called "The Man Who Owned Superman!", so a text-wide regex would lie.)
    expect(panel.querySelectorAll("[data-owned]")).toHaveLength(0);
    expect(panel.querySelectorAll("table")).toHaveLength(0);

    // A character page calls shelf membership "on shelf" too, never "owned".
    await user.click(screen.getByRole("button", { name: "Explore" }));
    await user.click(screen.getByRole("link", { name: "Characters" }));
    const picker = await wait(() => {
      const found = viewer.container.querySelector<HTMLInputElement>(
        'input[aria-label="Character"]',
      );
      if (!found) throw new Error("the character picker did not render");
      return found;
    });
    await user.type(picker, characterSearch);
    const firstOption = await wait(() => {
      const found = viewer.container.querySelector<HTMLElement>("[data-picker-option]");
      if (!found) throw new Error("the typeahead never answered");
      return found;
    });
    await user.click(firstOption);
    await user.click(
      await wait(() => {
        const found = viewer.container.querySelector<HTMLElement>("[data-open-character]");
        if (!found) throw new Error("the results did not offer the person");
        return found;
      }),
    );
    const characterPanel = await wait(() => {
      const found = viewer.container.querySelector<HTMLElement>(
        '[data-view-panel="character"]',
      );
      if (!found || !found.querySelector("[data-character-figures]")) {
        throw new Error("the character page is still loading");
      }
      return found;
    });
    expect(characterPanel.getAttribute("data-character-panel")).toBe(String(characterId));
    const shelfFigure =
      characterPanel.querySelector('[data-figure="On shelf"]')?.textContent ?? "";
    expect(shelfFigure).toContain("On shelf");
    expect(shelfFigure).not.toMatch(/owned/i);

    // A Discover card for a volume on the shelf says "On shelf" too.
    await user.click(screen.getByRole("link", { name: "Discover" }));
    const discoverFilter = await wait(() => {
      const found = viewer.container.querySelector<HTMLInputElement>("#volume-filter");
      if (!found) throw new Error("the discovery filter did not render");
      return found;
    });
    await user.type(discoverFilter, ownedVolume);
    const badge = await wait(() => {
      const panels = viewer.container.querySelector('[data-view-panel="discover"]');
      const found = panels?.querySelector<HTMLElement>("[data-owned='true']");
      if (!found) throw new Error("no owned volume card rendered");
      return found;
    });
    expect(badge.textContent).toContain("On shelf");
    expect(badge.textContent).not.toMatch(/owned/i);

    console.log(`REQUESTS ${JSON.stringify(recorded)}`);
  }, 240_000);
});
