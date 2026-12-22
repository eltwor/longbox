import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl } from "./api";
import { LibraryPage } from "./LibraryPage";
import { monthTitle } from "./lib/history";
import { destination, formatHash, parseHash } from "./router";
import { at, recordFetch, recorded, requireEnv, stopRecording, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const volumeId = Number(process.env.LONGBOX_TEST_VOLUME);
const issueId = Number(process.env.LONGBOX_TEST_ISSUE);
const characterId = Number(process.env.LONGBOX_TEST_CHARACTER);
const creatorId = Number(process.env.LONGBOX_TEST_CREATOR);
const month = process.env.LONGBOX_TEST_MONTH ?? "";
const query = process.env.LONGBOX_TEST_QUERY ?? "";
const editionId = Number(process.env.LONGBOX_TEST_EDITION ?? "0");
const editionName = process.env.LONGBOX_TEST_EDITION_NAME ?? "";
const editionKind = process.env.LONGBOX_TEST_EDITION_KIND ?? "";

function hashNow(): string {
  return window.location.hash;
}

/** D70: the nav is anchors, so the view that is open is the one with `aria-current`. */
function viewCurrent(container: HTMLElement, view: string): string | null {
  return container
    .querySelector<HTMLElement>(`[data-view="${view}"]`)
    ?.getAttribute("aria-current") ?? null;
}

/** Every nav item is a link with an address, which is what open-in-new-tab needs. */
function navHref(container: HTMLElement, view: string): string | null {
  return container
    .querySelector<HTMLElement>(`[data-view="${view}"]`)
    ?.getAttribute("href") ?? null;
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  recordFetch();
});

afterEach(() => {
  cleanup();
  stopRecording();
});

describe("deep links against the real API", () => {
  it("renders every view from its URL, and keeps Back, forward and bookmarks", async () => {
    const user = userEvent.setup();
    const library = await fetchLibrary();

    // --- The route table, parsed without a browser ------------------------
    expect(destination("/library").view).toBe("library");
    expect(destination("/discover").view).toBe("discover");
    expect(destination("/volumes/42").volumeId).toBe(42);
    expect(destination("/issues/42").issueId).toBe(42);
    expect(destination("/characters/42").characterId).toBe(42);
    expect(destination("/creators/42").creatorId).toBe(42);
    expect(destination("/history").view).toBe("history");
    expect(destination("/pending").view).toBe("pending");
    expect(destination("/editions").view).toBe("editions");
    // D146: the Gallery's address is retired and folded onto the Library.
    expect(destination("/gallery").view).toBe("library");
    expect(destination("/nonsense").view).toBe("library");
    expect(formatHash(parseHash("#/discover?page=3&q=batman"))).toBe(
      "#/discover?page=3&q=batman",
    );

    // --- D70: every nav item is a link with its own address ----------------
    // A button has no href, so there was no context menu and no open-in-new-tab.
    at("#/library");
    const nav = render(<LibraryPage data={library} />);
    for (const item of ["search", "library", "discover"]) {
      expect(navHref(nav.container, item)).toBe(`#/${item}`);
      expect(viewCurrent(nav.container, item)).toBe(item === "library" ? "page" : null);
    }
    for (const [name, items] of [
      ["Explore", ["characters", "creators"]],
      ["Menu", ["editions", "history", "pending"]],
    ] as const) {
      const trigger = screen.getByRole("button", { name });
      trigger.focus();
      await user.keyboard("{Enter}");
      expect(trigger.getAttribute("aria-expanded")).toBe("true");
      for (const item of items) {
        await user.tab();
        expect(document.activeElement).toBe(nav.container.querySelector(`a[data-view="${item}"]`));
        expect(navHref(nav.container, item)).toBe(`#/${item}`);
        expect(destination(`/${item}`).view).toBe(item);
        expect(viewCurrent(nav.container, item)).toBeNull();
      }
      await user.keyboard("{Escape}");
      expect(trigger.getAttribute("aria-expanded")).toBe("false");
      expect(document.activeElement).toBe(trigger);
    }
    expect(screen.getByRole("link", { name: "Issues" }).getAttribute("href")).toBe("#/issues");
    expect(destination("/issues").view).toBe("issues");
    // The address it names is the view it opens: the hash the browser would follow.
    expect(nav.container.querySelector('a[data-view="discover"]')?.tagName).toBe("A");
    nav.unmount();

    // --- Each URL on its own, mounted cold ---------------------------------
    // D146: the Gallery's address is retired, and a bookmark of it is not a dead
    // end. The page paints the Library and rewrites the hash to match, replacing
    // rather than pushing, so Back cannot walk into the page that is gone. The
    // cover wall it used to show is the Library's own — the shelf of volume covers,
    // which is what the redirect lands on.
    at("#/gallery");
    let view = render(<LibraryPage data={library} />);
    await wait(() => expect(hashNow()).toBe("#/library"));
    await wait(() => expect(viewCurrent(view.container, "library")).toBe("page"));
    await wait(() =>
      expect(
        view.container.querySelector("[data-volume-card]"),
      ).not.toBeNull(),
    );
    view.unmount();

    at(`#/volumes/${volumeId}`);
    view = render(<LibraryPage data={library} />);
    const volumePanel = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        `[data-volume-panel="${volumeId}"]`,
      );
      if (!found) throw new Error("the volume URL did not open the volume");
      return found;
    });
    expect(viewCurrent(view.container, "discover")).toBe("page");
    // The volume page's own Back knows where a deep link came from.
    await user.click(volumePanel.querySelector<HTMLElement>("[data-volume-back]")!);
    await wait(() =>
      expect(
        view.container.querySelector<HTMLElement>('[data-view-panel="discover"]'),
      ).not.toBeNull(),
    );
    view.unmount();

    // --- D36: a volume's edition card opens that book ---------------------
    // The card is a link with the book's id, so the Editions page has to open it
    // in the tab it lands on and in the other one, where a row is the book.
    at(`#/volumes/${volumeId}`);
    view = render(<LibraryPage data={library} />);
    const editionRow = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        `[data-edition-card="${editionId}"]`,
      );
      if (!found) throw new Error("the volume's edition cards never rendered");
      return found;
    });
    const editionLink = editionRow.querySelector<HTMLAnchorElement>("a[href]")!;
    expect(editionLink.getAttribute("href")).toBe(`#/editions?ed=${editionId}`);
    await user.click(editionLink);
    await wait(() => expect(hashNow()).toContain("#/editions"));
    const openedBook = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-edition-pane]");
      if (!found) throw new Error("the book did not open from its card");
      return found;
    });
    expect(openedBook.textContent).toContain(editionName);
    // The URL keeps the book when the page normalises its own params.
    expect(hashNow()).toContain(String(editionId));

    // Browse has rows, not a pane, and the address is what carries the book there.
    //
    // D137 re-pin: this used to expect the same link to narrow Browse after a click on
    // its tab. D77 changed that deliberately — a tab *swap* is the reader saying "not
    // this book", so `chooseTab` drops the selection and `syncParams` removes `ed=`,
    // which is what stops Browse sitting on "page 1 of 1" with a search box it cannot
    // move. The deep link itself still narrows Browse when the address names the tab,
    // which is the half pinned below (and again in `editions.test.tsx` for D77).
    await user.click(screen.getByRole("tab", { name: /^Browse/ }));
    await wait(() => {
      const browse = view.container.querySelector<HTMLElement>(
        "[data-browse-editions]",
      );
      if (!browse) throw new Error("the Browse tab never opened");
      // Search-first: no book named, so no table until there is a question.
      if (browse.querySelector("[data-edition-row]")) {
        throw new Error("Browse still holds a book the tab swap should have dropped");
      }
      return browse;
    });
    await wait(() => expect(hashNow()).not.toContain("ed="));
    view.unmount();

    // A cold link that names the tab: Browse is the only view that holds this book as a
    // row, so the address has to say which tab it wants.
    at(`#/editions?tab=browse&ed=edition%3A${editionId}`);
    view = render(<LibraryPage data={library} />);
    const browseRow = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        `[data-edition-row="${editionId}"]`,
      );
      if (!found) throw new Error("Browse did not open the linked book");
      return found;
    });
    expect(browseRow.getAttribute("data-selected")).toBe("true");
    expect(browseRow.textContent).toContain(editionKind);
    // D204: the deep link arrives with the book's full pane open under the
    // narrowed list — and no accordion expand state anywhere on the page.
    await wait(() => {
      const pane = view.container.querySelector<HTMLElement>(
        `[data-browse-pane="${editionId}"] [data-edition-pane="edition:${editionId}"]`,
      );
      if (!pane || !pane.querySelector("[data-contents-issue]")) {
        throw new Error("the deep-linked book did not open its pane");
      }
      return pane;
    });
    expect(view.container.querySelector("[data-expanded]")).toBeNull();
    // The address survives its own render in the short form a shared link uses.
    expect(hashNow()).toContain(`ed=${editionId}`);
    view.unmount();

    at(`#/issues/${issueId}`);
    view = render(<LibraryPage data={library} />);
    await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        `[data-issue-panel="${issueId}"]`,
      );
      if (!found) throw new Error("the issue URL did not open the issue");
      return found;
    });
    await user.click(
      view.container.querySelector<HTMLElement>("[data-issue-back]")!,
    );
    await wait(() =>
      expect(
        view.container.querySelector("[data-issue-panel]"),
      ).toBeNull(),
    );
    // Back from a bookmarked issue falls back to the Library, which exists —
    // as a gallery of volume cards, which is the page it lands on now.
    expect(viewCurrent(view.container, "library")).toBe("page");
    await wait(() =>
      expect(
        view.container.querySelectorAll("[data-volume-card]").length,
      ).toBeGreaterThan(0),
    );
    view.unmount();

    at(`#/characters/${characterId}`);
    view = render(<LibraryPage data={library} />);
    await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        `[data-character-panel="${characterId}"]`,
      );
      if (!found) throw new Error("the character URL did not open the character");
      return found;
    });
    view.unmount();

    at(`#/creators/${creatorId}`);
    view = render(<LibraryPage data={library} />);
    await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        `[data-creator-panel="${creatorId}"]`,
      );
      if (!found) throw new Error("the creator URL did not open the creator");
      return found;
    });
    view.unmount();

    at(`#/history?month=${month}`);
    view = render(<LibraryPage data={library} />);
    const openMonth = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="history"] [data-component="MonthAccordion"] button[aria-expanded="true"] h2',
      );
      if (!found) throw new Error("the history URL did not open history");
      return found;
    });
    // The month came from the URL, not from today's clock. History has no month
    // input any more (D2): the open accordion is the URL's month, by name.
    expect(openMonth.textContent?.trim()).toBe(monthTitle(month));
    view.unmount();

    at("#/editions");
    view = render(<LibraryPage data={library} />);
    await wait(() =>
      expect(
        view.container.querySelector<HTMLElement>('[data-view-panel="editions"]'),
      ).not.toBeNull(),
    );
    view.unmount();

    at(`#/discover?q=${encodeURIComponent(query)}`);
    view = render(<LibraryPage data={library} />);
    const filter = await wait(() => {
      const found = view.container.querySelector<HTMLInputElement>(
        "#volume-filter",
      );
      if (!found) throw new Error("the discover URL did not open discover");
      return found;
    });
    expect(filter.value).toBe(query);
    await wait(() => {
      const titles = view.container.querySelectorAll("[data-discover-grid] [data-card-caption] h3");
      expect(titles.length).toBeGreaterThan(0);
      for (const title of titles) expect(title.textContent?.toLowerCase()).toContain(query.toLowerCase());
    });
    // The filter is in the URL, so a bookmark of a filtered grid is the same grid.
    expect(hashNow()).toContain(`q=${encodeURIComponent(query)}`);
    view.unmount();

    // --- Navigating writes the URL ----------------------------------------
    at("#/library");
    view = render(<LibraryPage data={library} />);
    await user.click(screen.getByRole("link", { name: "Discover" }));
    await wait(() => expect(hashNow()).toContain("#/discover"));
    const card = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-cv-volume]");
      if (!found) throw new Error("the grid never rendered");
      return found;
    });
    // D70: the card itself is the link, and it carries the volume's address — the
    // cover editor and the star sit beside it, so a plain click lands on the volume.
    const cardLink = card.querySelector<HTMLAnchorElement>("a[href]");
    expect(cardLink?.getAttribute("href")).toMatch(/^#\/volumes\/\d+$/);

    // D63: the click is a route change, and the card's cover is the thing that travels.
    // The API is supplied the way a browser that supports View Transitions supplies it:
    // the update callback runs at once, and each name is read while the snapshot is
    // still being taken — after `run()`, before React has re-rendered.
    const morphs: string[] = [];
    Object.defineProperty(document, "startViewTransition", {
      configurable: true,
      value: (callback: () => Promise<void> | void) => {
        const update = Promise.resolve(callback());
        // The one element that gained a name for this transition — the clicked cover.
        const travelling = Array.from(
          document.querySelectorAll<HTMLElement>("[style]"),
        ).filter((element) => element.style.viewTransitionName !== "");
        morphs.push(...travelling.map((element) => element.style.viewTransitionName));
        return { ready: update, finished: update };
      },
    });

    await user.click(cardLink ?? card);
    await wait(() => expect(hashNow()).toMatch(/^#\/volumes\/\d+$/));
    const openedVolume = view.container.querySelector<HTMLElement>(
      "[data-volume-panel]",
    );
    expect(openedVolume).not.toBeNull();

    // Exactly one transition, and its cover wears the address that was opened.
    expect(morphs).toHaveLength(1);
    const opened = Number(/^#\/volumes\/(\d+)$/.exec(hashNow())?.[1]);
    expect(morphs[0]).toBe(`vt-volumes-${opened}`);
    // The far end of that morph: the header the app arrives at wears the same name, so
    // the browser has exactly one element to pair the cover with.
    //
    // D137 re-pin: this read `header > div`, which D103 turned into the tint wash — the
    // cover moved one level in when the header's row became `data-header-row`, and that
    // attribute is the hook D103 left for exactly this. The assertion is unchanged.
    const headerCover = await wait(() => {
      const found = openedVolume?.querySelector<HTMLElement>(
        "[data-header-row] > div",
      );
      if (!found) throw new Error("the volume header has not rendered");
      if (!found.querySelector("[data-entity-cover]")) {
        throw new Error("the named element is not the header's cover");
      }
      return found;
    });
    expect(headerCover.style.viewTransitionName).toBe(`vt-volumes-${opened}`);
    Reflect.deleteProperty(document, "startViewTransition");

    // --- Back and forward walk the entries --------------------------------
    window.history.back();
    await wait(() => expect(hashNow()).toContain("#/discover"));
    await wait(() =>
      expect(
        view.container.querySelector<HTMLElement>('[data-view-panel="discover"]'),
      ).not.toBeNull(),
    );

    window.history.forward();
    await wait(() => expect(hashNow()).toMatch(/^#\/volumes\/\d+$/));
    await wait(() =>
      expect(
        view.container.querySelector<HTMLElement>("[data-volume-panel]"),
      ).not.toBeNull(),
    );

    // --- A hand-edited address bar is a navigation too --------------------
    window.location.hash = "#/history";
    await wait(() =>
      expect(screen.getByRole("link", { name: "History" }).getAttribute("aria-current")).toBe("page"),
    );

    console.log(`REQUESTS ${JSON.stringify(recorded.slice(0, 40))}`);
  }, 300_000);
});
