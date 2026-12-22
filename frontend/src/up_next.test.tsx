/**
 * R4 done-check, the browser half: `#/up-next` against the real uvicorn the
 * Python half spawns on the local test copy.
 *
 * Synthetic reading lists and notification events are seeded by
 * `tests/test_up_next.py` and removed afterwards. The jsdom covers the real
 * page's Continue reading selection from `/library/gallery`, the first six
 * lists in server order from the one bounded `/lists/previews` read — counts,
 * first unread by stored position, covers, links, empty and caught-up states,
 * and no summary or per-list detail read — the read+unread release stream
 * newest first with volume-only links and mono issue numbers, per-section
 * empty/loading/error states, the deep link and eight main views, both header
 * icons and the distributed navigation (bottom bar, header Search/bell/Menu,
 * labelled Explore and Menu panels) at the required widths, one fresh
 * notifications read on `/up-next`, and zero non-GET writes while opening any
 * Up next item.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  fetchLibrary,
  fetchLibraryGallery,
  fetchListPreviews,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import { UpNextView } from "./UpNextView";
import { continueReading } from "./lib/upNext";
import { VIEWS, destination } from "./router";
import {
  at,
  calls,
  recordFetch,
  recorded,
  requireEnv,
  stopRecording,
  wait,
} from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;

type ExpectedList = { id: number; name: string };
type ExpectedRelease = {
  id: number;
  cv_volume_id: number;
  name: string;
  issues: string;
};

const expectedLists: ExpectedList[] = JSON.parse(
  requireEnv(process.env.LONGBOX_TEST_UPNEXT_LISTS, "LONGBOX_TEST_UPNEXT_LISTS"),
);
const expectedReleases: ExpectedRelease[] = JSON.parse(
  requireEnv(process.env.LONGBOX_TEST_UPNEXT_RELEASES, "LONGBOX_TEST_UPNEXT_RELEASES"),
);
const listPositionId = Number(
  requireEnv(process.env.LONGBOX_TEST_UPNEXT_LIST_POSITION, "LONGBOX_TEST_UPNEXT_LIST_POSITION"),
);
const listFirstIssue = Number(
  requireEnv(process.env.LONGBOX_TEST_UPNEXT_LIST_FIRST_ISSUE, "LONGBOX_TEST_UPNEXT_LIST_FIRST_ISSUE"),
);
const listFirstNumber = requireEnv(
  process.env.LONGBOX_TEST_UPNEXT_LIST_FIRST_NUMBER,
  "LONGBOX_TEST_UPNEXT_LIST_FIRST_NUMBER",
);
const listDoneId = Number(
  requireEnv(process.env.LONGBOX_TEST_UPNEXT_LIST_DONE, "LONGBOX_TEST_UPNEXT_LIST_DONE"),
);
const dismissedVolume = Number(
  requireEnv(process.env.LONGBOX_TEST_UPNEXT_DISMISSED_VOLUME, "LONGBOX_TEST_UPNEXT_DISMISSED_VOLUME"),
);
const dismissedName = requireEnv(
  process.env.LONGBOX_TEST_UPNEXT_DISMISSED_NAME,
  "LONGBOX_TEST_UPNEXT_DISMISSED_NAME",
);
const releaseReadId = Number(
  requireEnv(process.env.LONGBOX_TEST_UPNEXT_RELEASE_READ, "LONGBOX_TEST_UPNEXT_RELEASE_READ"),
);
const unreadCount = Number(
  requireEnv(process.env.LONGBOX_TEST_UPNEXT_UNREAD, "LONGBOX_TEST_UPNEXT_UNREAD"),
);

const realMatchMedia = window.matchMedia;
const originalViewport = {
  width: window.innerWidth,
  height: window.innerHeight,
};

function setViewport(width: number, height = 900): void {
  Object.defineProperty(window, "innerWidth", {
    configurable: true,
    writable: true,
    value: width,
  });
  Object.defineProperty(window, "innerHeight", {
    configurable: true,
    writable: true,
    value: height,
  });
  window.matchMedia = ((query: string) => {
    const found = /^\(min-width:\s*([\d.]+)rem\)$/.exec(query.trim());
    return {
      matches: found ? width >= Number(found[1]) * 16 : false,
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

function restoreViewport(): void {
  if (realMatchMedia) window.matchMedia = realMatchMedia;
  else delete (window as unknown as { matchMedia?: unknown }).matchMedia;
  Object.defineProperty(window, "innerWidth", {
    configurable: true,
    writable: true,
    value: originalViewport.width,
  });
  Object.defineProperty(window, "innerHeight", {
    configurable: true,
    writable: true,
    value: originalViewport.height,
  });
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  if (token) setSessionToken(token);
  else setSessionToken("");
  window.history.replaceState(null, "", "/index.html#/library");
  recordFetch();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  stopRecording();
  restoreViewport();
  setSessionToken("");
});

function panel(container: HTMLElement): HTMLElement {
  const found = container.querySelector<HTMLElement>('[data-view-panel="up-next"]');
  if (!found) throw new Error("the Up next panel did not render");
  return found;
}

function section(container: HTMLElement, name: string): HTMLElement {
  const found = container.querySelector<HTMLElement>(
    `[data-up-next-section="${name}"]`,
  );
  if (!found) throw new Error(`the ${name} section did not render`);
  return found;
}

type User = ReturnType<typeof userEvent.setup>;

/** A labelled nav panel (`data-nav-menu="Explore"` / `"Menu"`), while it is open. */
function navPanel(container: HTMLElement, label: "Explore" | "Menu"): HTMLElement {
  const found = container.querySelector<HTMLElement>(`[data-nav-menu="${label}"]`);
  if (!found) throw new Error(`the ${label} panel is not open`);
  return found;
}

/** The disclosure trigger by its accessible name; only Menu carries data-nav-toggle. */
function disclosureButton(
  container: HTMLElement,
  label: "Explore" | "Menu",
): HTMLButtonElement {
  const found = Array.from(
    container.querySelectorAll<HTMLButtonElement>('[data-component="NavMenu"] button'),
  ).find((button) => button.getAttribute("aria-label") === label);
  if (!found) throw new Error(`the header has no ${label} disclosure`);
  return found;
}

/** The data-view destinations inside one open panel. */
function panelViews(panel: HTMLElement): string[] {
  return Array.from(panel.querySelectorAll<HTMLAnchorElement>("a[data-view]")).map(
    (link) => link.dataset.view ?? "",
  );
}

/**
 * Presence keeps a closing panel mounted and inert until its exit transition ends
 * (lib/presence.ts); close through the trigger and complete that exit explicitly
 * rather than waiting out the fallback timer.
 */
async function closePanel(
  user: User,
  container: HTMLElement,
  label: "Explore" | "Menu",
): Promise<void> {
  await user.click(disclosureButton(container, label));
  const panel = await wait(() => {
    const found = container.querySelector<HTMLElement>(`[data-nav-menu="${label}"]`);
    if (!found) return null;
    if (found.getAttribute("data-state") !== "closing") {
      throw new Error(`the ${label} panel is not closing`);
    }
    return found;
  });
  if (panel) {
    expect(panel.hasAttribute("inert")).toBe(true);
    fireEvent.transitionEnd(panel);
    await wait(() =>
      expect(container.querySelector(`[data-nav-menu="${label}"]`)).toBeNull(),
    );
  }
}

describe("R4: Up next dashboard against the real API", () => {
  it("renders Continue reading, lists and releases, makes one fresh notifications read, and keeps VIEWS at eight", async () => {
    setViewport(1440);
    expect(destination("/up-next").view).toBe("up-next");
    expect([...VIEWS]).toEqual([
      "search",
      "library",
      "discover",
      "characters",
      "creators",
      "editions",
      "history",
      "pending",
    ]);
    at("#/up-next");

    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);
    const root = await wait(() => panel(view.container), 60_000);

    expect(root.querySelector("h1")?.textContent).toBe("Up next");
    // DESIGN.md, title block for list pages: the heading names the page and the
    // sections carry their own counts, so no prose line repeats them — the removed
    // subtitle stays removed, and no meta line stands in for it either.
    const header = root.querySelector<HTMLElement>('[data-component="PageHeader"]');
    expect(header).not.toBeNull();
    expect(header?.querySelector("p")).toBeNull();

    // --- Continue reading: derived in_reading volumes in the wall's order ---
    const expectedVolumes = continueReading((await fetchLibraryGallery()).volumes);
    expect(expectedVolumes.length).toBeGreaterThan(0);
    expect(expectedVolumes.length).toBeLessThanOrEqual(12);
    const continueSection = section(view.container, "continue-reading");
    await wait(() => {
      const nodes = Array.from(
        continueSection.querySelectorAll<HTMLElement>("[data-up-next-volume]"),
      );
      if (nodes.length !== expectedVolumes.length) {
        throw new Error("Continue reading cards are not all rendered");
      }
      return nodes;
    }, 60_000);
    const volumeIds = Array.from(
      continueSection.querySelectorAll<HTMLElement>("[data-up-next-volume]"),
    ).map((node) => Number(node.getAttribute("data-up-next-volume")));
    expect(volumeIds).toEqual(
      expectedVolumes.map((volume) => volume.cv_volume_id),
    );
    expect(continueSection.querySelector('[data-component="ScrollRow"]')).not.toBeNull();
    for (const volume of expectedVolumes) {
      const card = continueSection.querySelector<HTMLElement>(
        `[data-up-next-volume="${volume.cv_volume_id}"]`,
      );
      expect(card?.querySelector("[data-component='VolumeCard']")).not.toBeNull();
      expect(
        card?.querySelector<HTMLAnchorElement>("a[href]")?.getAttribute("href"),
      ).toBe(`#/volumes/${volume.cv_volume_id}`);
    }

    // --- Reading lists: first six in server order, first unread by position --
    const listSection = section(view.container, "reading-lists");
    await wait(() => {
      const rows = Array.from(
        listSection.querySelectorAll<HTMLElement>("[data-up-next-list]"),
      );
      if (rows.length !== 6) throw new Error("the six lists are not all rendered");
      return rows;
    }, 60_000);
    const listRows = Array.from(
      listSection.querySelectorAll<HTMLElement>("[data-up-next-list]"),
    );
    expect(listRows.map((row) => Number(row.getAttribute("data-up-next-list")))).toEqual(
      expectedLists.map((list) => list.id),
    );
    expect(
      listRows.map(
        (row) =>
          row.querySelector<HTMLAnchorElement>("a[href]")?.textContent ?? "",
      ),
    ).toEqual(expectedLists.map((list) => list.name));
    for (const list of expectedLists) {
      const row = listSection.querySelector<HTMLElement>(
        `[data-up-next-list="${list.id}"]`,
      );
      expect(
        row?.querySelector<HTMLAnchorElement>("a[href]")?.getAttribute("href"),
      ).toBe(`#/library?tab=lists&list=${list.id}`);
    }
    expect(
      listSection.querySelector<HTMLAnchorElement>("[data-up-next-all-lists]")?.getAttribute(
        "href",
      ),
    ).toBe("#/library?tab=lists");

    const positionRow = listSection.querySelector<HTMLElement>(
      `[data-up-next-list="${listPositionId}"]`,
    );
    const firstUnread = await wait(() => {
      const found = positionRow?.querySelector<HTMLElement>("[data-up-next-list-issue]");
      if (!found) throw new Error("the unfinished list showed no first unread issue");
      return found;
    }, 60_000);
    expect(firstUnread.getAttribute("data-up-next-list-issue")).toBe(String(listFirstIssue));
    expect(firstUnread.textContent ?? "").toContain(`#${listFirstNumber}`);
    expect(firstUnread.querySelector(".font-mono")?.textContent).toBe(
      `#${listFirstNumber}`,
    );

    const doneRow = listSection.querySelector<HTMLElement>(
      `[data-up-next-list="${listDoneId}"]`,
    );
    const caughtUp = await wait(() => {
      const found = doneRow?.querySelector<HTMLElement>("[data-up-next-list-caught-up]");
      if (!found) throw new Error("the fully read list showed no caught-up state");
      return found;
    });
    expect(caughtUp.textContent).toBe("Caught up");

    // P4: the reading-lists section is ONE bounded preview read — no summary
    // read, no per-list detail reads, whatever the lists hold.
    expect(calls("GET", "/lists/previews")).toHaveLength(1);
    expect(calls("GET", "/lists")).toHaveLength(0);
    expect(
      recorded.filter(
        (call) =>
          call.method === "GET" && /\/lists\/\d+$/.test(call.url.split("?")[0]),
      ),
    ).toHaveLength(0);

    // P4 parity: the rendered rows are exactly the preview payload — counts,
    // first unread by stored position, cover or monogram fallback, and the
    // empty and caught-up states.
    const previews = await fetchListPreviews();
    expect(previews).toHaveLength(6);
    expect(previews.map((preview) => preview.id)).toEqual(
      expectedLists.map((list) => list.id),
    );
    for (const preview of previews) {
      const row = listSection.querySelector<HTMLElement>(
        `[data-up-next-list="${preview.id}"]`,
      );
      expect(row).not.toBeNull();
      expect(row?.textContent ?? "").toContain(
        `${preview.read_count} of ${preview.issue_count} read`,
      );
      if (preview.first_unread === null) {
        if (preview.issue_count === 0) {
          expect(row?.textContent ?? "").toContain("No issues yet.");
        } else {
          expect(
            row?.querySelector(
              `[data-up-next-list-caught-up="${preview.id}"]`,
            )?.textContent,
          ).toBe("Caught up");
        }
        // No issue to draw: the monogram fallback, never a broken image.
        expect(row?.querySelector("img[data-fade-image]")).toBeNull();
        expect(row?.querySelector("[data-cover-monogram]")).not.toBeNull();
      } else {
        const issue = row?.querySelector<HTMLElement>("[data-up-next-list-issue]");
        expect(issue?.getAttribute("data-up-next-list-issue")).toBe(
          String(preview.first_unread.canonical_issue_id),
        );
        expect(issue?.textContent ?? "").toContain(preview.first_unread.series_name);
        expect(issue?.textContent ?? "").toContain(
          `#${preview.first_unread.issue_number}`,
        );
        if (preview.first_unread.cover_url) {
          expect(row?.querySelector("img[data-fade-image]")).not.toBeNull();
        } else {
          expect(row?.querySelector("[data-cover-monogram]")).not.toBeNull();
        }
      }
    }

    // --- New releases: read and unread visible, dismissed hidden, server order -
    const releaseSection = section(view.container, "new-releases");
    await wait(() => {
      const rows = Array.from(
        releaseSection.querySelectorAll<HTMLElement>("[data-up-next-release]"),
      );
      if (rows.length !== expectedReleases.length) {
        throw new Error("the visible release rows are not all rendered");
      }
      return rows;
    }, 60_000);
    const releaseRows = Array.from(
      releaseSection.querySelectorAll<HTMLElement>("[data-up-next-release]"),
    );
    expect(releaseRows.map((row) => Number(row.getAttribute("data-up-next-release")))).toEqual(
      expectedReleases.map((event) => event.id),
    );
    expect(releaseRows.some((row) => Number(row.getAttribute("data-up-next-release")) === releaseReadId)).toBe(true);
    expect(releaseSection.textContent ?? "").not.toContain(dismissedName);
    expect(
      releaseSection.querySelector(`[data-up-next-release-volume="${dismissedVolume}"]`),
    ).toBeNull();
    expect(
      releaseSection.querySelectorAll('a[href^="#/issues/"]'),
    ).toHaveLength(0);
    for (const expected of expectedReleases) {
      const row = releaseSection.querySelector<HTMLElement>(
        `[data-up-next-release="${expected.id}"]`,
      );
      expect(row).not.toBeNull();
      const anchors = Array.from(row?.querySelectorAll<HTMLAnchorElement>("a[href]") ?? []);
      // Volume links only: exactly one anchor, to the volume.
      expect(anchors).toHaveLength(1);
      expect(anchors[0].getAttribute("href")).toBe(
        `#/volumes/${expected.cv_volume_id}`,
      );
      expect(anchors[0].textContent).toBe(expected.name);
      const numbers = row?.querySelector<HTMLElement>("[data-up-next-release-issues]");
      expect(numbers?.textContent).toBe(expected.issues);
      expect(numbers?.className ?? "").toContain("font-mono");
      expect(numbers?.className ?? "").toContain("tabular-nums");
      const date = row?.querySelector<HTMLElement>("[data-up-next-release-date]");
      expect(date?.tagName).toBe("TIME");
      expect(date?.className ?? "").toContain("font-mono");
      expect(date?.className ?? "").toContain("tabular-nums");
      expect((date?.textContent ?? "").trim()).not.toBe("");
    }

    // --- One fresh notifications read for the whole page --------------------
    const notificationGets = recorded.filter(
      (call) =>
        call.method === "GET" && call.url.includes("/notifications"),
    );
    expect(notificationGets).toHaveLength(1);
    expect(notificationGets[0].url).toMatch(/\/notifications\?limit=50$/);
    expect(notificationGets[0].status).toBe(200);

    // Header: two icons, shared badge count, and the distributed nav contract.
    const upNextIcon = view.container.querySelector<HTMLAnchorElement>(
      '[data-up-next-link="wide"]',
    );
    expect(upNextIcon?.getAttribute("href")).toBe("#/up-next");
    expect(upNextIcon?.getAttribute("aria-label")).toBe("Up next");
    expect(upNextIcon?.getAttribute("aria-current")).toBe("page");
    // Wide primary anchors are text-only; the icon belongs to the mobile bar.
    expect(upNextIcon?.querySelector("svg")).toBeNull();
    expect(upNextIcon?.textContent).toBe("Up next");
    const bell = view.container.querySelector<HTMLAnchorElement>(
      '[data-notifications-bell="wide"]',
    );
    expect(bell?.getAttribute("href")).toBe("#/notifications");
    expect(bell?.getAttribute("aria-label")).toBe("Notifications");
    await wait(() => {
      const badge = view.container.querySelector<HTMLElement>(
        "[data-notification-badge]",
      );
      if (!badge) throw new Error("the header badge did not appear");
      return badge;
    }, 60_000);
    expect(
      view.container.querySelector<HTMLElement>("[data-notification-badge]")
        ?.textContent,
    ).toBe(String(unreadCount));
    // The eight VIEWS are distributed, not one drawer: the mounted header anchors
    // are Search plus the primary row's Library and Discover, Up next is its own
    // link rather than a data-view, and only Menu carries data-nav-toggle. The
    // labelled Explore and Menu panels reach the other five (pinned in the widths
    // case below).
    const mounted = Array.from(
      view.container.querySelectorAll<HTMLAnchorElement>("header a[data-view]"),
    ).map((link) => link.dataset.view);
    expect(mounted.sort()).toEqual(["discover", "library", "search"]);
    expect(view.container.querySelector('a[data-view="up-next"]')).toBeNull();
    expect(view.container.querySelectorAll("[data-nav-toggle]")).toHaveLength(1);
    expect(view.container.querySelector("[data-nav-menu]")).toBeNull();

    const writes = recorded.filter((call) => call.method !== "GET");
    expect(writes).toEqual([]);
  }, 120_000);

  it("opens Continue reading, a reading list, and a release without any non-GET write", async () => {
    setViewport(1440);
    const library = await fetchLibrary();

    // Continue reading volume card.
    at("#/up-next");
    const first = render(<LibraryPage data={library} />);
    await wait(() => panel(first.container), 60_000);
    const volumeWrapper = await wait(() => {
      const found = first.container.querySelector<HTMLElement>(
        "[data-up-next-volume]",
      );
      if (!found) throw new Error("no Continue reading card rendered");
      return found;
    }, 60_000);
    const volumeId = Number(volumeWrapper.getAttribute("data-up-next-volume"));
    const volumeLink = volumeWrapper.querySelector<HTMLAnchorElement>("a[href]");
    if (!volumeLink) throw new Error("the Continue reading card has no link");
    const user = userEvent.setup();
    await user.click(volumeLink);
    await wait(() => expect(window.location.hash).toBe(`#/volumes/${volumeId}`), 60_000);
    first.unmount();

    // Reading list row.
    at("#/up-next");
    const second = render(<LibraryPage data={library} />);
    await wait(() => panel(second.container), 60_000);
    const listRow = await wait(() => {
      const found = second.container.querySelector<HTMLElement>(
        `[data-up-next-list="${listPositionId}"]`,
      );
      if (!found) throw new Error("the unfinished list row did not render");
      return found;
    }, 60_000);
    const listLink = listRow.querySelector<HTMLAnchorElement>("a[href]");
    if (!listLink) throw new Error("the list row has no link");
    await user.click(listLink);
    await wait(
      () => expect(window.location.hash).toBe(`#/library?tab=lists&list=${listPositionId}`),
      60_000,
    );
    second.unmount();

    // New release volume link.
    at("#/up-next");
    const third = render(<LibraryPage data={library} />);
    await wait(() => panel(third.container), 60_000);
    const releaseRow = await wait(() => {
      const found = third.container.querySelector<HTMLElement>(
        `[data-up-next-release="${expectedReleases[0].id}"]`,
      );
      if (!found) throw new Error("the first release row did not render");
      return found;
    }, 60_000);
    const releaseLink = releaseRow.querySelector<HTMLAnchorElement>("a[href]");
    if (!releaseLink) throw new Error("the release row has no volume link");
    await user.click(releaseLink);
    await wait(
      () =>
        expect(window.location.hash).toBe(
          `#/volumes/${expectedReleases[0].cv_volume_id}`,
        ),
      60_000,
    );
    third.unmount();

    const writes = recorded.filter((call) => call.method !== "GET");
    expect(writes).toEqual([]);
  }, 180_000);

  it("shows both header icons, eight views, and the labeled Up next drawer row at the required widths", async () => {
    const library = await fetchLibrary();
    const user = userEvent.setup();

    for (const width of [1088, 1152, 1440]) {
      setViewport(width);
      window.history.replaceState(null, "", "/index.html#/library");
      const view = render(<LibraryPage data={library} />);
      expect([...VIEWS]).toHaveLength(8);
      // At 68rem and above the Views nav is the horizontal text row; Up next is a
      // text-only primary anchor of its own, and Menu stays in the header.
      const nav = view.container.querySelector<HTMLElement>('nav[aria-label="Views"]');
      expect(nav).not.toBeNull();
      expect(nav?.className).toContain("flex");
      expect(nav?.className).toContain("gap-4");
      expect(nav?.className).not.toContain("grid-cols-4");
      expect(
        Array.from(
          nav?.querySelectorAll<HTMLAnchorElement>("a[data-view]") ?? [],
        ).map((link) => link.dataset.view),
      ).toEqual(["library", "discover"]);
      // Only Menu carries data-nav-toggle, and it sits outside the Views nav.
      expect(view.container.querySelectorAll("[data-nav-toggle]")).toHaveLength(1);
      expect(nav?.querySelector("[data-nav-toggle]")).toBeNull();
      const upNext = view.container.querySelector<HTMLAnchorElement>(
        '[data-up-next-link="wide"]',
      );
      const bell = view.container.querySelector<HTMLAnchorElement>(
        '[data-notifications-bell="wide"]',
      );
      expect(upNext?.getAttribute("href")).toBe("#/up-next");
      expect(upNext?.getAttribute("aria-label")).toBe("Up next");
      expect(upNext?.querySelector("svg")).toBeNull();
      expect(upNext?.textContent).toBe("Up next");
      expect(bell?.getAttribute("href")).toBe("#/notifications");
      expect(bell?.getAttribute("aria-label")).toBe("Notifications");
      expect(bell?.querySelector("svg")).not.toBeNull();
      expect(view.container.querySelector('[data-up-next-link="mobile"]')).toBeNull();
      expect(view.container.querySelector('[data-notifications-bell="mobile"]')).toBeNull();
      expect(view.container.querySelector('header a[data-view="search"]')).not.toBeNull();

      // The remaining five VIEWS live in the labelled panels: Explore opens
      // downward to Characters and Creators, Menu to Editions, History, Pending.
      await user.click(disclosureButton(view.container, "Explore"));
      const explore = await wait(() => navPanel(view.container, "Explore"));
      expect(explore.className).toContain("top-full");
      expect(panelViews(explore)).toEqual(["characters", "creators"]);
      await closePanel(user, view.container, "Explore");
      await user.click(disclosureButton(view.container, "Menu"));
      const menu = await wait(() => navPanel(view.container, "Menu"));
      expect(menu.className).toContain("top-full");
      expect(panelViews(menu)).toEqual(["editions", "history", "pending"]);
      await closePanel(user, view.container, "Menu");
      // Mounted header anchors plus both panels reach exactly the eight VIEWS.
      const reachable = [
        ...Array.from(
          view.container.querySelectorAll<HTMLAnchorElement>(
            'header a[data-view="search"]',
          ),
        ).map((link) => link.dataset.view),
        ...Array.from(
          nav?.querySelectorAll<HTMLAnchorElement>("a[data-view]") ?? [],
        ).map((link) => link.dataset.view),
        ...panelViews(explore),
        ...panelViews(menu),
      ];
      expect(reachable.sort()).toEqual([...VIEWS].sort());
      view.unmount();
    }

    for (const width of [768, 800, 390, 320]) {
      setViewport(width, width <= 390 ? 844 : 900);
      window.history.replaceState(null, "", "/index.html#/library");
      const view = render(<LibraryPage data={library} />);
      expect([...VIEWS]).toHaveLength(8);
      // Below 68rem the Views nav is the fixed four-column bottom bar with icons
      // above labels; the header keeps Search, the bell and Menu.
      const nav = view.container.querySelector<HTMLElement>('nav[aria-label="Views"]');
      expect(nav).not.toBeNull();
      expect(nav?.className).toContain("fixed");
      expect(nav?.className).toContain("bottom-0");
      expect(nav?.className).toContain("grid-cols-4");
      expect(view.container.querySelectorAll("[data-nav-toggle]")).toHaveLength(1);
      const upNext = view.container.querySelector<HTMLAnchorElement>(
        '[data-up-next-link="mobile"]',
      );
      const bell = view.container.querySelector<HTMLAnchorElement>(
        '[data-notifications-bell="mobile"]',
      );
      expect(upNext?.getAttribute("href")).toBe("#/up-next");
      expect(upNext?.getAttribute("aria-label")).toBe("Up next");
      expect(upNext?.querySelector("svg")).not.toBeNull();
      expect(upNext?.className).toContain("flex-col");
      expect(bell?.getAttribute("href")).toBe("#/notifications");
      expect(bell?.getAttribute("aria-label")).toBe("Notifications");
      expect(view.container.querySelector('[data-up-next-link="wide"]')).toBeNull();
      expect(view.container.querySelector('[data-notifications-bell="wide"]')).toBeNull();

      // Menu opens downward to Editions, History and Pending — three links, not an
      // eight-link drawer — and no Notifications row exists in any panel: the
      // header bell is the only door.
      await user.click(disclosureButton(view.container, "Menu"));
      const menu = await wait(() => navPanel(view.container, "Menu"));
      expect(menu.className).toContain("top-full");
      expect(panelViews(menu)).toEqual(["editions", "history", "pending"]);
      expect(view.container.querySelector('a[data-view="notifications"]')).toBeNull();
      expect(view.container.querySelector("[data-notifications-link]")).toBeNull();
      await closePanel(user, view.container, "Menu");

      // Explore opens upward from the bottom bar to Characters and Creators.
      await user.click(disclosureButton(view.container, "Explore"));
      const explore = await wait(() => navPanel(view.container, "Explore"));
      expect(explore.className).toContain("bottom-full");
      expect(panelViews(explore)).toEqual(["characters", "creators"]);
      await closePanel(user, view.container, "Explore");
      view.unmount();
    }
  }, 180_000);

  it("shows a per-section error state for each section while the others still render", async () => {
    setViewport(1440);
    const baseFetch = globalThis.fetch.bind(globalThis);

    function failOn(needle: string): void {
      globalThis.fetch = (async (
        input: RequestInfo | URL,
        init?: RequestInit,
      ) => {
        const url = String(input);
        if (url.includes(needle)) {
          return new Response(JSON.stringify({ detail: "synthetic failure" }), {
            status: 500,
            headers: { "Content-Type": "application/json" },
          });
        }
        return baseFetch(input, init);
      }) as typeof fetch;
    }

    const cases: Array<{
      needle: string;
      selector: string;
      section: string;
      stillRendered: string;
      noPerListMarkers?: boolean;
    }> = [
      {
        needle: "/library/gallery",
        selector: '[data-up-next-error="continue-reading"]',
        section: "continue-reading",
        stillRendered: "[data-up-next-release]",
      },
      {
        needle: "/lists/previews",
        selector: '[data-up-next-error="reading-lists"]',
        section: "reading-lists",
        stillRendered: "[data-up-next-volume]",
        noPerListMarkers: true,
      },
      {
        needle: "/notifications",
        selector: '[data-up-next-error="new-releases"]',
        section: "new-releases",
        stillRendered: "[data-up-next-volume]",
      },
    ];

    try {
      for (const entry of cases) {
        failOn(entry.needle);
        // Start each scenario cold: a cached body from the previous case would
        // hide the failed revalidation behind stale-render.
        setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
        at("#/up-next");
        const view = render(<LibraryPage data={await fetchLibrary()} />);
        await wait(() => panel(view.container), 60_000);
        const alert = await wait(() => {
          const found = view.container.querySelector<HTMLElement>(entry.selector);
          if (!found) throw new Error(`no error state for ${entry.needle}`);
          return found;
        }, 60_000);
        expect(alert.getAttribute("role")).toBe("alert");
        expect(alert.textContent ?? "").toContain("synthetic failure");
        const area = section(view.container, entry.section);
        expect(area.querySelector('[data-component="EmptyState"]')).toBeNull();
        if (entry.noPerListMarkers) {
          // P4: a failed preview read is the section's own error. The obsolete
          // per-list loading and error markers never appear, and the All lists
          // link still renders.
          expect(
            view.container.querySelector("[data-up-next-list-loading]"),
          ).toBeNull();
          expect(
            view.container.querySelector("[data-up-next-list-error]"),
          ).toBeNull();
          expect(
            view.container.querySelector("[data-up-next-all-lists]"),
          ).not.toBeNull();
        }
        await wait(() => {
          if (!view.container.querySelector(entry.stillRendered)) {
            throw new Error(`the other sections stopped rendering for ${entry.needle}`);
          }
        }, 60_000);
        view.unmount();
        globalThis.fetch = baseFetch;
      }
    } finally {
      globalThis.fetch = baseFetch;
    }
  }, 180_000);
});

describe("R4: Up next empty and loading states", () => {
  it("shows each section's own EmptyState when all three sources are empty", async () => {
    const real = globalThis.fetch.bind(globalThis);
    const requested: string[] = [];
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      requested.push(url);
      if (url.includes("/library/gallery")) {
        return new Response(
          JSON.stringify({
            volumes: [],
            tags: [],
            lists: [],
            total_issues: 0,
            total_read: 0,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/lists/previews")) {
        return new Response("[]", {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/notifications")) {
        return new Response(
          JSON.stringify({ events: [], unread_count: 0 }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return real(input, init);
    }) as typeof fetch;

    const view = render(
      <UpNextView
        onOpenVolume={() => undefined}
        onOpenList={() => undefined}
        onOpenAllLists={() => undefined}
      />,
    );
    await wait(() => {
      expect(
        view.container.querySelectorAll('[data-component="EmptyState"]'),
      ).toHaveLength(3);
    }, 30_000);
    expect(
      section(view.container, "continue-reading").querySelector(
        '[data-component="EmptyState"]',
      )?.textContent,
    ).toContain("Nothing is marked as reading right now.");
    expect(
      section(view.container, "reading-lists").querySelector(
        '[data-component="EmptyState"]',
      )?.textContent,
    ).toContain("No reading lists yet.");
    expect(
      section(view.container, "new-releases").querySelector(
        '[data-component="EmptyState"]',
      )?.textContent,
    ).toContain("No new releases yet.");
    expect(
      section(view.container, "reading-lists").querySelector(
        "[data-up-next-all-lists]",
      ),
    ).not.toBeNull();
    // P4: zero lists still costs exactly the three section requests — one
    // gallery read, one preview read, one stream read, and nothing else.
    expect(requested).toHaveLength(3);
    expect(requested.some((url) => url.includes("/library/gallery"))).toBe(true);
    expect(requested.some((url) => url.includes("/lists/previews"))).toBe(true);
    expect(requested.some((url) => url.includes("/notifications"))).toBe(true);
  }, 60_000);

  it("shows a loading state per section, then renders six unfinished lists from the same three requests", async () => {
    const requested: string[] = [];
    const pending: Array<{ url: string; resolve: (response: Response) => void }> = [];
    globalThis.fetch = ((input: RequestInfo | URL) => {
      const url = String(input);
      requested.push(url);
      return new Promise<Response>((resolve) => {
        pending.push({ url, resolve });
      });
    }) as typeof fetch;
    const view = render(
      <UpNextView
        onOpenVolume={() => undefined}
        onOpenList={() => undefined}
        onOpenAllLists={() => undefined}
      />,
    );
    expect(
      view.container.querySelector('[data-up-next-loading="continue-reading"]'),
    ).not.toBeNull();
    expect(
      view.container.querySelector('[data-up-next-loading="reading-lists"]'),
    ).not.toBeNull();
    expect(
      view.container.querySelector('[data-up-next-loading="new-releases"]'),
    ).not.toBeNull();
    expect(
      view.container.querySelectorAll('[data-component="EmptyState"]'),
    ).toHaveLength(0);

    // P4: six unfinished lists cost exactly the same three section requests
    // as zero lists — the preview read carries every first unread, so no
    // per-list detail request exists to make.
    expect(requested).toHaveLength(3);
    const previews = Array.from({ length: 6 }, (_, index) => ({
      id: index + 1,
      name: `List ${index + 1}`,
      issue_count: 2,
      read_count: 1,
      first_unread: {
        canonical_issue_id: 100 + index,
        series_name: `Series ${index + 1}`,
        issue_number: String(index + 1),
        cover_url: null,
      },
    }));
    for (const call of pending) {
      const body = call.url.includes("/library/gallery")
        ? { volumes: [], tags: [], lists: [], total_issues: 0, total_read: 0 }
        : call.url.includes("/lists/previews")
          ? previews
          : { events: [], unread_count: 0 };
      call.resolve(
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    }
    await wait(() => {
      const rows = view.container.querySelectorAll("[data-up-next-list]");
      if (rows.length !== 6) throw new Error("the six preview rows did not render");
      return rows;
    }, 30_000);
    for (let index = 0; index < 6; index += 1) {
      const row = view.container.querySelector<HTMLElement>(
        `[data-up-next-list="${index + 1}"]`,
      );
      expect(
        row?.querySelector("[data-up-next-list-issue]")?.getAttribute(
          "data-up-next-list-issue",
        ),
      ).toBe(String(100 + index));
      expect(row?.textContent ?? "").toContain("1 of 2 read");
      expect(row?.textContent ?? "").toContain(`Series ${index + 1}`);
      expect(row?.textContent ?? "").toContain(`#${index + 1}`);
    }
    expect(requested).toHaveLength(3);
  });
});
