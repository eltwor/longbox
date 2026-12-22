/**
 * Navigation contract tests, the jsdom half.
 *
 * The approved navigation is distributed rather than one eight-link drawer
 * (DESIGN.md, Layout / Navigation at 68rem):
 *
 * - Below `68rem` (`NAV_QUERY`), Up next, Library, Discover and Explore sit in a
 *   fixed four-column bottom bar with icons above labels. Explore opens upward to
 *   Characters and Creators. Search, the notification bell and Menu stay in the
 *   header; Menu holds Editions, History and Pending.
 * - At `68rem` and above the primary row is horizontal text navigation, Explore
 *   keeps its downward disclosure, and Search, the bell and Menu stay in the
 *   header.
 * - Up next is marked `data-up-next-link="mobile"|"wide"` rather than `data-view`.
 *   NavGroup menus use `data-nav-menu="<label>"` with ids `nav-explore` and
 *   `nav-menu`, and only Menu carries `data-nav-toggle`. Presence keeps a closing
 *   menu mounted and inert until its exit transition ends; the tests fire
 *   `transitionEnd` to complete that exit explicitly.
 *
 * jsdom has no media queries, so both branches are pinned here by mocking
 * `window.matchMedia` rather than by resizing a window. The no-matchMedia
 * fallback uses 1088px for the navigation surface while `WIDE_QUERY` keeps its
 * 768px threshold.
 *
 * The page-level half is `tests/test_landing_panes.py`, which mounts this file against
 * a real uvicorn and checks the ComicVine request log did not move.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { NAV_QUERY, WIDE_QUERY, useMediaQuery } from "./lib/media";
import { requireEnv } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;

const VIEWS = [
  "search",
  "library",
  "discover",
  "characters",
  "creators",
  "editions",
  "history",
  "pending",
] as const;

const EXPLORE = ["characters", "creators"] as const;
const UTILITIES = ["editions", "history", "pending"] as const;

const SETTLE = { timeout: 20_000 };

type User = ReturnType<typeof userEvent.setup>;

/** The real one, so a mock can be taken back off. jsdom leaves it undefined. */
const realMatchMedia = window.matchMedia;

/** Answer media queries the way a window of this width would. */
function mockWindowWidth(width: number): void {
  window.matchMedia = ((query: string) => {
    const found = /^\(min-width:\s*([\d.]+)rem\)$/.exec(query.trim());
    const matches = found ? width >= Number(found[1]) * 16 : false;
    return {
      matches,
      media: query,
      onchange: null,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      dispatchEvent: () => false,
    };
  }) as unknown as typeof window.matchMedia;
}

function restoreWindow(): void {
  if (realMatchMedia) window.matchMedia = realMatchMedia;
  else delete (window as unknown as { matchMedia?: unknown }).matchMedia;
}

function viewsNav(container: HTMLElement): HTMLElement {
  const found = container.querySelector<HTMLElement>('nav[aria-label="Views"]');
  if (!found) throw new Error("the header has no Views navigation");
  return found;
}

function primaryLinks(nav: HTMLElement): HTMLAnchorElement[] {
  return Array.from(nav.children).filter(
    (child) => child.tagName === "A",
  ) as HTMLAnchorElement[];
}

function menuToggle(container: HTMLElement): HTMLButtonElement {
  const found = container.querySelector<HTMLButtonElement>("[data-nav-toggle]");
  if (!found) throw new Error("the header has no Menu button");
  return found;
}

function disclosure(
  container: HTMLElement,
  label: "Explore" | "Menu",
): HTMLButtonElement {
  const found = Array.from(
    container.querySelectorAll<HTMLButtonElement>(
      '[data-component="NavMenu"] button',
    ),
  ).find((button) => button.getAttribute("aria-label") === label);
  if (!found) throw new Error(`the header has no ${label} disclosure`);
  return found;
}

function navMenu(
  container: HTMLElement,
  label: "Explore" | "Menu",
): HTMLElement {
  const found = container.querySelector<HTMLElement>(
    `[data-nav-menu="${label}"]`,
  );
  if (!found) throw new Error(`the ${label} menu is not open`);
  return found;
}

function menuAnchors(
  container: HTMLElement,
  label: "Explore" | "Menu",
): HTMLAnchorElement[] {
  return Array.from(
    navMenu(container, label).querySelectorAll<HTMLAnchorElement>("a[data-view]"),
  );
}

async function openDisclosure(
  user: User,
  container: HTMLElement,
  label: "Explore" | "Menu",
): Promise<{ trigger: HTMLButtonElement; panel: HTMLElement }> {
  const trigger = disclosure(container, label);
  await user.click(trigger);
  const panel = await waitFor(() => navMenu(container, label), SETTLE);
  return { trigger, panel };
}

/**
 * Presence keeps a closing panel mounted and inert until its exit transition
 * ends (a real `transitionend` in a browser; the fallback timer is only the
 * safety net). Fire the transition explicitly and prove the panel then leaves.
 */
async function finishExit(
  container: HTMLElement,
  label: "Explore" | "Menu",
): Promise<void> {
  const panel = container.querySelector<HTMLElement>(
    `[data-nav-menu="${label}"]`,
  );
  if (!panel) {
    throw new Error(`the ${label} menu left before its exit transition`);
  }
  expect(panel.getAttribute("data-state")).toBe("closing");
  expect(panel.hasAttribute("inert")).toBe(true);
  fireEvent.transitionEnd(panel);
  await waitFor(
    () => expect(container.querySelector(`[data-nav-menu="${label}"]`)).toBeNull(),
    SETTLE,
  );
}

async function closeByToggle(
  user: User,
  container: HTMLElement,
  label: "Explore" | "Menu",
): Promise<void> {
  await user.click(disclosure(container, label));
  await finishExit(container, label);
}

function expectMenuLink(
  link: HTMLAnchorElement,
  view: string,
  label: string,
  current: string | null = null,
): void {
  expect(link.tagName).toBe("A");
  expect(link.dataset.view).toBe(view);
  expect(link.getAttribute("href")).toBe(`#/${view}`);
  expect(link.textContent).toBe(label);
  expect(link.getAttribute("aria-current")).toBe(current);
  expect(link.className).toContain("min-h-10");
  expect(link.className).toContain("rounded-md");
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  restoreWindow();
});

describe("D104: the distributed navigation below the breakpoint", () => {
  it("distributes the eight destinations across the bottom bar and header menus below the breakpoint", async () => {
    mockWindowWidth(390);
    const user = userEvent.setup();
    window.history.replaceState(null, "", "/index.html#/library");
    const library = await fetchLibrary();
    const page = render(<LibraryPage data={library} />);

    // Below 68rem the Views nav is the fixed four-column bottom bar, not a drawer.
    const nav = viewsNav(page.container);
    expect(nav.className).toContain("fixed");
    expect(nav.className).toContain("inset-x-0");
    expect(nav.className).toContain("bottom-0");
    expect(nav.className).toContain("grid-cols-4");
    expect(nav.className).toContain("border-t");
    expect(nav.hasAttribute("data-nav-menu")).toBe(false);
    expect(page.container.querySelector("[data-nav-menu]")).toBeNull();

    // The three primary anchors share the bar with the Explore disclosure.
    const primary = primaryLinks(nav);
    expect(primary.map((link) => link.getAttribute("aria-label"))).toEqual([
      "Up next",
      "Library",
      "Discover",
    ]);
    const upNext = primary[0];
    expect(upNext.getAttribute("href")).toBe("#/up-next");
    expect(upNext.hasAttribute("data-view")).toBe(false);
    expect(upNext.getAttribute("data-up-next-link")).toBe("mobile");
    expect(upNext.getAttribute("aria-current")).toBeNull();
    const libraryLink = primary[1];
    expect(libraryLink.dataset.view).toBe("library");
    expect(libraryLink.getAttribute("href")).toBe("#/library");
    expect(libraryLink.getAttribute("aria-current")).toBe("page");
    const discoverLink = primary[2];
    expect(discoverLink.dataset.view).toBe("discover");
    expect(discoverLink.getAttribute("href")).toBe("#/discover");
    expect(discoverLink.getAttribute("aria-current")).toBeNull();
    for (const link of primary) {
      // Every one is still an address, so open-in-new-tab still works.
      expect(link.tagName).toBe("A");
      // Icons above labels in the full-width bottom-bar item.
      expect(link.className).toContain("flex-col");
      expect(link.className).toContain("w-full");
      expect(link.className).toContain("border-t-2");
      expect(link.firstElementChild?.tagName.toLowerCase()).toBe("svg");
      expect(link.querySelector("svg")).not.toBeNull();
    }
    expect(upNext.textContent).toBe("Up next");
    expect(libraryLink.textContent).toBe("Library");
    expect(discoverLink.textContent).toBe("Discover");

    const exploreTrigger = disclosure(page.container, "Explore");
    expect(exploreTrigger.getAttribute("aria-expanded")).toBe("false");
    expect(exploreTrigger.hasAttribute("data-nav-toggle")).toBe(false);
    expect(exploreTrigger.className).toContain("flex-col");
    expect(exploreTrigger.querySelector("svg")).not.toBeNull();
    expect(exploreTrigger.textContent).toBe("Explore");
    expect(exploreTrigger.parentElement?.parentElement).toBe(nav);

    // Search, the bell and Menu remain in the header at this width.
    const search = page.container.querySelector<HTMLAnchorElement>(
      'a[data-view="search"]',
    );
    if (!search) throw new Error("the header has no Search link");
    expect(search.getAttribute("href")).toBe("#/search");
    expect(search.textContent).toBe("");
    expect(search.getAttribute("aria-label")).toBe("Search");
    expect(search.getAttribute("title")).toBe("Search");
    expect(search.getAttribute("aria-current")).toBeNull();
    expect(search.querySelector("svg")).not.toBeNull();
    expect(search.closest('nav[aria-label="Views"]')).toBeNull();

    const bell = page.container.querySelector<HTMLAnchorElement>(
      '[data-notifications-bell="mobile"]',
    );
    if (!bell) throw new Error("the mobile header has no notification bell");
    expect(page.container.querySelector('[data-notifications-bell="wide"]')).toBeNull();
    expect(bell.getAttribute("href")).toBe("#/notifications");
    expect(bell.getAttribute("aria-label")).toBe("Notifications");
    expect(bell.querySelector("svg")).not.toBeNull();
    expect(bell.closest('nav[aria-label="Views"]')).toBeNull();
    expect(page.container.querySelectorAll('a[data-view="notifications"]')).toHaveLength(0);

    const toggle = menuToggle(page.container);
    expect(page.container.querySelectorAll("[data-nav-toggle]")).toHaveLength(1);
    expect(toggle.getAttribute("data-nav-toggle")).toBe("true");
    expect(toggle.getAttribute("aria-label")).toBe("Menu");
    expect(toggle.getAttribute("title")).toBe("Menu");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.getAttribute("aria-controls")).toBeNull();
    expect(toggle.closest('nav[aria-label="Views"]')).toBeNull();

    // Explore opens upward to Characters and Creators.
    await user.click(exploreTrigger);
    const explorePanel = await waitFor(
      () => navMenu(page.container, "Explore"),
      SETTLE,
    );
    expect(explorePanel.id).toBe("nav-explore");
    expect(explorePanel.getAttribute("data-nav-menu")).toBe("Explore");
    expect(explorePanel.getAttribute("data-state")).toBe("open");
    expect(explorePanel.hasAttribute("inert")).toBe(false);
    expect(explorePanel.className).toContain("bottom-full");
    expect(explorePanel.className).toContain("origin-bottom-right");
    expect(explorePanel.className).not.toContain("top-full");
    expect(exploreTrigger.getAttribute("aria-expanded")).toBe("true");
    expect(exploreTrigger.getAttribute("aria-controls")).toBe("nav-explore");

    const exploreLinks = menuAnchors(page.container, "Explore");
    expect(exploreLinks.map((link) => link.dataset.view)).toEqual([...EXPLORE]);
    expectMenuLink(exploreLinks[0], "characters", "Characters");
    expectMenuLink(exploreLinks[1], "creators", "Creators");
    const exploreViews = exploreLinks.map((link) => link.dataset.view);
    await closeByToggle(user, page.container, "Explore");
    expect(exploreTrigger.getAttribute("aria-expanded")).toBe("false");
    expect(exploreTrigger.getAttribute("aria-controls")).toBeNull();
    expect(page.container.querySelector("[data-nav-menu]")).toBeNull();

    // Menu stays in the header and opens downward to Editions, History, Pending.
    await user.click(toggle);
    const menuPanel = await waitFor(() => navMenu(page.container, "Menu"), SETTLE);
    expect(menuPanel.id).toBe("nav-menu");
    expect(menuPanel.getAttribute("data-nav-menu")).toBe("Menu");
    expect(menuPanel.className).toContain("top-full");
    expect(menuPanel.className).toContain("origin-top-right");
    expect(menuPanel.className).not.toContain("bottom-full");
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(toggle.getAttribute("aria-controls")).toBe("nav-menu");

    const utilityLinks = menuAnchors(page.container, "Menu");
    expect(utilityLinks.map((link) => link.dataset.view)).toEqual([...UTILITIES]);
    expectMenuLink(utilityLinks[0], "editions", "Editions");
    expectMenuLink(utilityLinks[1], "history", "History");
    expectMenuLink(utilityLinks[2], "pending", "Pending");
    const utilityViews = utilityLinks.map((link) => link.dataset.view);

    // All eight data-view destinations are reachable through their distributed controls.
    const reachable = [
      search.dataset.view,
      libraryLink.dataset.view,
      discoverLink.dataset.view,
      ...exploreViews,
      ...utilityViews,
    ];
    expect(reachable).toEqual([...VIEWS]);
  });

  it("navigates and closes when an item is picked", async () => {
    mockWindowWidth(390);
    const user = userEvent.setup();
    window.history.replaceState(null, "", "/index.html#/library");
    const library = await fetchLibrary();
    const page = render(<LibraryPage data={library} />);

    const exploreTrigger = disclosure(page.container, "Explore");
    await openDisclosure(user, page.container, "Explore");
    const characters = page.container.querySelector<HTMLAnchorElement>(
      '[data-nav-menu="Explore"] a[data-view="characters"]',
    );
    if (!characters) throw new Error("the Explore menu has no Characters link");
    await user.click(characters);

    await waitFor(
      () => expect(window.location.hash).toMatch(/^#\/characters(?:\?|$)/),
      SETTLE,
    );
    await finishExit(page.container, "Explore");
    expect(exploreTrigger.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(exploreTrigger);

    // Reopened, Explore marks the destination that is now open.
    await openDisclosure(user, page.container, "Explore");
    expectMenuLink(
      navMenu(page.container, "Explore").querySelector<HTMLAnchorElement>(
        'a[data-view="characters"]',
      ) as HTMLAnchorElement,
      "characters",
      "Characters",
      "page",
    );
    expectMenuLink(
      navMenu(page.container, "Explore").querySelector<HTMLAnchorElement>(
        'a[data-view="creators"]',
      ) as HTMLAnchorElement,
      "creators",
      "Creators",
    );
    await closeByToggle(user, page.container, "Explore");

    // The Menu disclosure navigates the same way for the utility destinations.
    const menuToggleButton = menuToggle(page.container);
    await openDisclosure(user, page.container, "Menu");
    const history = page.container.querySelector<HTMLAnchorElement>(
      '[data-nav-menu="Menu"] a[data-view="history"]',
    );
    if (!history) throw new Error("the Menu has no History link");
    await user.click(history);

    await waitFor(
      () => expect(window.location.hash).toMatch(/^#\/history(?:\?|$)/),
      SETTLE,
    );
    await finishExit(page.container, "Menu");
    expect(menuToggleButton.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(menuToggleButton);

    // Reopened, Menu marks History and Library marks its section as location.
    await openDisclosure(user, page.container, "Menu");
    expectMenuLink(
      navMenu(page.container, "Menu").querySelector<HTMLAnchorElement>(
        'a[data-view="history"]',
      ) as HTMLAnchorElement,
      "history",
      "History",
      "page",
    );
    expectMenuLink(
      navMenu(page.container, "Menu").querySelector<HTMLAnchorElement>(
        'a[data-view="editions"]',
      ) as HTMLAnchorElement,
      "editions",
      "Editions",
    );
    expect(
      viewsNav(page.container)
        .querySelector('a[data-view="library"]')
        ?.getAttribute("aria-current"),
    ).toBe("location");
    await closeByToggle(user, page.container, "Menu");
  }, 120_000);

  it("closes on Escape and puts focus back on the disclosure", async () => {
    mockWindowWidth(390);
    const user = userEvent.setup();
    const library = await fetchLibrary();
    const page = render(<LibraryPage data={library} />);

    for (const label of ["Menu", "Explore"] as const) {
      const trigger = disclosure(page.container, label);
      await user.click(trigger);
      await waitFor(() => navMenu(page.container, label), SETTLE);
      expect(trigger.getAttribute("aria-expanded")).toBe("true");

      await user.keyboard("{Escape}");
      expect(trigger.getAttribute("aria-expanded")).toBe("false");
      expect(document.activeElement).toBe(trigger);
      await finishExit(page.container, label);
    }
  }, 30_000);

  it("closes on a click outside the disclosure", async () => {
    mockWindowWidth(390);
    const user = userEvent.setup();
    const library = await fetchLibrary();
    const page = render(<LibraryPage data={library} />);

    for (const label of ["Menu", "Explore"] as const) {
      const trigger = disclosure(page.container, label);
      await user.click(trigger);
      await waitFor(() => navMenu(page.container, label), SETTLE);
      expect(trigger.getAttribute("aria-expanded")).toBe("true");

      await user.click(document.body);
      expect(trigger.getAttribute("aria-expanded")).toBe("false");
      await finishExit(page.container, label);
    }
  }, 30_000);
});

describe("D104: the view switcher at and above the breakpoint", () => {
  it("stays the horizontal text nav and keeps Menu at the top width", async () => {
    mockWindowWidth(1440);
    const user = userEvent.setup();
    window.history.replaceState(null, "", "/index.html#/library");
    const library = await fetchLibrary();
    const page = render(<LibraryPage data={library} />);

    const nav = viewsNav(page.container);
    expect(nav.className).toContain("flex");
    expect(nav.className).toContain("items-center");
    expect(nav.className).toContain("gap-4");
    expect(nav.className).not.toContain("fixed");
    expect(nav.className).not.toContain("grid-cols-4");
    expect(nav.hasAttribute("data-nav-menu")).toBe(false);
    expect(page.container.querySelector("[data-nav-menu]")).toBeNull();

    const primary = primaryLinks(nav);
    expect(primary.map((link) => link.getAttribute("aria-label"))).toEqual([
      "Up next",
      "Library",
      "Discover",
    ]);
    const upNext = primary[0];
    expect(upNext.hasAttribute("data-view")).toBe(false);
    expect(upNext.getAttribute("data-up-next-link")).toBe("wide");
    expect(upNext.getAttribute("href")).toBe("#/up-next");
    expect(upNext.getAttribute("aria-current")).toBeNull();
    expect(page.container.querySelector('[data-up-next-link="mobile"]')).toBeNull();
    const libraryLink = primary[1];
    expect(libraryLink.dataset.view).toBe("library");
    expect(libraryLink.getAttribute("href")).toBe("#/library");
    expect(libraryLink.getAttribute("aria-current")).toBe("page");
    const discoverLink = primary[2];
    expect(discoverLink.dataset.view).toBe("discover");
    expect(discoverLink.getAttribute("href")).toBe("#/discover");
    expect(discoverLink.getAttribute("aria-current")).toBeNull();
    for (const link of primary) {
      expect(link.tagName).toBe("A");
      expect(link.className).toContain("items-center");
      expect(link.className).toContain("border-b-2");
      expect(link.className).not.toContain("flex-col");
      expect(link.querySelector("svg")).toBeNull();
    }
    expect(upNext.textContent).toBe("Up next");
    expect(libraryLink.textContent).toBe("Library");
    expect(discoverLink.textContent).toBe("Discover");

    const exploreTrigger = disclosure(page.container, "Explore");
    expect(exploreTrigger.hasAttribute("data-nav-toggle")).toBe(false);
    expect(exploreTrigger.className).toContain("border-b-2");
    expect(exploreTrigger.className).not.toContain("flex-col");
    expect(exploreTrigger.textContent).toBe("Explore");
    expect(exploreTrigger.querySelector("svg")).not.toBeNull();

    // Search stays in the header as the icon alone, with its name as label and tooltip.
    const search = page.container.querySelector<HTMLAnchorElement>(
      'a[data-view="search"]',
    );
    if (!search) throw new Error("the header has no Search link");
    expect(search.dataset.view).toBe("search");
    expect(search.getAttribute("href")).toBe("#/search");
    expect(search.textContent).toBe("");
    expect(search.getAttribute("aria-label")).toBe("Search");
    expect(search.getAttribute("title")).toBe("Search");
    expect(search.getAttribute("aria-current")).toBeNull();
    expect(search.querySelector("svg")).not.toBeNull();
    expect(search.closest('nav[aria-label="Views"]')).toBeNull();

    const bell = page.container.querySelector<HTMLAnchorElement>(
      '[data-notifications-bell="wide"]',
    );
    if (!bell) throw new Error("the wide header has no notification bell");
    expect(page.container.querySelector('[data-notifications-bell="mobile"]')).toBeNull();
    expect(bell.getAttribute("href")).toBe("#/notifications");
    expect(bell.getAttribute("aria-label")).toBe("Notifications");
    expect(bell.querySelector("svg")).not.toBeNull();

    // Menu stays in the header at 68rem and above; no other control toggles a menu.
    const toggle = menuToggle(page.container);
    expect(page.container.querySelectorAll("[data-nav-toggle]")).toHaveLength(1);
    expect(toggle.getAttribute("aria-label")).toBe("Menu");
    expect(toggle.getAttribute("title")).toBe("Menu");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.getAttribute("aria-controls")).toBeNull();
    expect(toggle.closest('nav[aria-label="Views"]')).toBeNull();

    // Explore is a labelled text disclosure opening downward, like Menu.
    await user.click(exploreTrigger);
    const explorePanel = await waitFor(
      () => navMenu(page.container, "Explore"),
      SETTLE,
    );
    expect(explorePanel.className).toContain("top-full");
    expect(explorePanel.className).not.toContain("bottom-full");
    expect(explorePanel.className).toContain("origin-top-right");
    expect(exploreTrigger.getAttribute("aria-expanded")).toBe("true");
    const exploreLinks = menuAnchors(page.container, "Explore");
    expect(exploreLinks.map((link) => link.dataset.view)).toEqual([...EXPLORE]);
    expectMenuLink(exploreLinks[0], "characters", "Characters");
    expectMenuLink(exploreLinks[1], "creators", "Creators");
    await closeByToggle(user, page.container, "Explore");

    await user.click(toggle);
    const menuPanel = await waitFor(() => navMenu(page.container, "Menu"), SETTLE);
    expect(menuPanel.className).toContain("top-full");
    const utilityLinks = menuAnchors(page.container, "Menu");
    expect(utilityLinks.map((link) => link.dataset.view)).toEqual([...UTILITIES]);
    expectMenuLink(utilityLinks[0], "editions", "Editions");
    expectMenuLink(utilityLinks[1], "history", "History");
    expectMenuLink(utilityLinks[2], "pending", "Pending");
    await closeByToggle(user, page.container, "Menu");
  });
});

describe("R4: the header-only 68rem breakpoint", () => {
  it.each([
    [768, "mobile"],
    [800, "mobile"],
    [1088, "wide"],
    [1152, "wide"],
  ] as const)(
    "at %ipx selects the %s surface, distributed destinations, and the matching icons",
    async (width, surface) => {
      mockWindowWidth(width);
      window.history.replaceState(null, "", "/index.html#/library");
      const user = userEvent.setup();
      const page = render(<LibraryPage data={await fetchLibrary()} />);

      expect([...VIEWS]).toHaveLength(8);
      expect(page.container.querySelectorAll('a[data-view="notifications"]')).toHaveLength(0);
      // Initially only the always-visible destinations are mounted, and Up next
      // uses its surface attribute instead of data-view.
      expect(
        Array.from(page.container.querySelectorAll<HTMLAnchorElement>("a[data-view]"))
          .map((link) => link.dataset.view)
          .sort(),
      ).toEqual(["discover", "library", "search"]);
      expect(page.container.querySelector('a[data-view="up-next"]')).toBeNull();

      // Menu remains in the header at both widths, and only Menu toggles a menu.
      const toggle = menuToggle(page.container);
      expect(page.container.querySelectorAll("[data-nav-toggle]")).toHaveLength(1);
      expect(toggle.getAttribute("aria-label")).toBe("Menu");
      expect(page.container.querySelector('a[data-view="search"]')).not.toBeNull();
      expect(disclosure(page.container, "Explore").hasAttribute("data-nav-toggle")).toBe(false);

      const nav = viewsNav(page.container);
      const primary = primaryLinks(nav);
      expect(primary.map((link) => link.getAttribute("aria-label"))).toEqual([
        "Up next",
        "Library",
        "Discover",
      ]);

      if (surface === "mobile") {
        expect(nav.className).toContain("fixed");
        expect(nav.className).toContain("bottom-0");
        expect(nav.className).toContain("grid-cols-4");
        expect(nav.className).not.toContain("gap-4");
        for (const link of primary) {
          expect(link.className).toContain("flex-col");
          expect(link.querySelector("svg")).not.toBeNull();
        }
        const exploreTrigger = disclosure(page.container, "Explore");
        expect(exploreTrigger.className).toContain("flex-col");
        expect(exploreTrigger.querySelector("svg")).not.toBeNull();
        expect(page.container.querySelector('[data-notifications-bell="mobile"]')).not.toBeNull();
        expect(page.container.querySelector('[data-notifications-bell="wide"]')).toBeNull();
        expect(page.container.querySelector('[data-up-next-link="mobile"]')).not.toBeNull();
        expect(page.container.querySelector('[data-up-next-link="wide"]')).toBeNull();

        await user.click(exploreTrigger);
        const panel = await waitFor(() => navMenu(page.container, "Explore"), SETTLE);
        expect(panel.className).toContain("bottom-full");
        expect(panel.className).not.toContain("top-full");
        expect(menuAnchors(page.container, "Explore").map((link) => link.dataset.view)).toEqual([
          ...EXPLORE,
        ]);
        await closeByToggle(user, page.container, "Explore");
      } else {
        expect(nav.className).toContain("flex");
        expect(nav.className).toContain("gap-4");
        expect(nav.className).not.toContain("fixed");
        expect(nav.className).not.toContain("grid-cols-4");
        for (const link of primary) {
          expect(link.className).not.toContain("flex-col");
          expect(link.querySelector("svg")).toBeNull();
        }
        const exploreTrigger = disclosure(page.container, "Explore");
        expect(exploreTrigger.className).not.toContain("flex-col");
        expect(exploreTrigger.querySelector("svg")).not.toBeNull();
        expect(page.container.querySelector('[data-notifications-bell="wide"]')).not.toBeNull();
        expect(page.container.querySelector('[data-notifications-bell="mobile"]')).toBeNull();
        expect(page.container.querySelector('[data-up-next-link="wide"]')).not.toBeNull();
        expect(page.container.querySelector('[data-up-next-link="mobile"]')).toBeNull();

        await user.click(toggle);
        const panel = await waitFor(() => navMenu(page.container, "Menu"), SETTLE);
        expect(panel.className).toContain("top-full");
        expect(menuAnchors(page.container, "Menu").map((link) => link.dataset.view)).toEqual([
          ...UTILITIES,
        ]);
        await closeByToggle(user, page.container, "Menu");
      }
    },
    60_000,
  );

  it("keeps the no-matchMedia fallback at 1088px for the nav surface while WIDE_QUERY stays 768px", async () => {
    const originalWidth = window.innerWidth;
    function Probe() {
      return (
        <div
          data-wide={String(useMediaQuery(WIDE_QUERY))}
          data-nav={String(useMediaQuery(NAV_QUERY))}
        />
      );
    }
    function answersAt(width: number): { wide: string | null; nav: string | null } {
      Object.defineProperty(window, "innerWidth", {
        configurable: true,
        writable: true,
        value: width,
      });
      const probe = render(<Probe />);
      const node = probe.container.querySelector<HTMLElement>("[data-wide]");
      const answer = {
        wide: node?.getAttribute("data-wide") ?? null,
        nav: node?.getAttribute("data-nav") ?? null,
      };
      probe.unmount();
      return answer;
    }

    try {
      delete (window as unknown as { matchMedia?: unknown }).matchMedia;
      expect(answersAt(768)).toEqual({ wide: "true", nav: "false" });
      expect(answersAt(800)).toEqual({ wide: "true", nav: "false" });
      expect(answersAt(1087)).toEqual({ wide: "true", nav: "false" });
      expect(answersAt(1088)).toEqual({ wide: "true", nav: "true" });
      expect(answersAt(1152)).toEqual({ wide: "true", nav: "true" });

      // The page's own header follows the same fallback threshold: below 1088px
      // it is the fixed bottom bar; at 1088px it is the horizontal text nav.
      Object.defineProperty(window, "innerWidth", {
        configurable: true,
        writable: true,
        value: 800,
      });
      const narrow = render(<LibraryPage data={await fetchLibrary()} />);
      const narrowNav = viewsNav(narrow.container);
      expect(narrowNav.className).toContain("fixed");
      expect(narrowNav.className).toContain("grid-cols-4");
      expect(narrow.container.querySelector('[data-up-next-link="mobile"]')).not.toBeNull();
      expect(narrow.container.querySelector('[data-up-next-link="wide"]')).toBeNull();
      expect(narrow.container.querySelector('[data-notifications-bell="mobile"]')).not.toBeNull();
      expect(narrow.container.querySelector('[data-notifications-bell="wide"]')).toBeNull();
      expect(narrow.container.querySelector("[data-nav-toggle]")).not.toBeNull();
      expect(disclosure(narrow.container, "Explore").hasAttribute("data-nav-toggle")).toBe(false);
      narrow.unmount();

      Object.defineProperty(window, "innerWidth", {
        configurable: true,
        writable: true,
        value: 1088,
      });
      const wide = render(<LibraryPage data={await fetchLibrary()} />);
      const wideNav = viewsNav(wide.container);
      expect(wideNav.className).toContain("flex");
      expect(wideNav.className).not.toContain("fixed");
      expect(wide.container.querySelector('[data-up-next-link="wide"]')).not.toBeNull();
      expect(wide.container.querySelector('[data-up-next-link="mobile"]')).toBeNull();
      expect(wide.container.querySelector('[data-notifications-bell="wide"]')).not.toBeNull();
      expect(wide.container.querySelector('[data-notifications-bell="mobile"]')).toBeNull();
      expect(wide.container.querySelector("[data-nav-toggle]")).not.toBeNull();
      expect(wide.container.querySelector("[data-nav-menu]")).toBeNull();
      wide.unmount();
    } finally {
      Object.defineProperty(window, "innerWidth", {
        configurable: true,
        writable: true,
        value: originalWidth,
      });
    }
  }, 60_000);
});
