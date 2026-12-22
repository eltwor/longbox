/**
 * R3 done-check, the browser half: the notification bell and `#/notifications`.
 *
 * Against the real uvicorn the Python half spawns, with synthetic notification
 * rows seeded in the test copy. The jsdom covers both header widths (desktop and
 * 390x844, with the distributed navigation: bottom bar, header Search/bell/Menu
 * and the labelled Explore and Menu panels — no drawer row), accessible names,
 * the mono server badge and its refresh,
 * the deep link, newest-first visibility, Open read-then-navigate for a null
 * canonical series, Dismiss hiding, no view-side read marking, and the empty
 * and error states.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  fetchLibrary,
  fetchNotifications,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import { pluralise } from "./lib/text";
import { VIEWS } from "./router";
import {
  at,
  recordFetch,
  recorded,
  requireEnv,
  stopRecording,
  wait,
} from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const emptyMode = process.env.LONGBOX_TEST_NOTIFICATIONS_EMPTY === "1";

const ids = {
  series: Number(process.env.LONGBOX_TEST_NOTIFY_VOLUME_SERIES ?? "0"),
  offShelf: Number(process.env.LONGBOX_TEST_NOTIFY_VOLUME_OFFSHELF ?? "0"),
  dismiss: Number(process.env.LONGBOX_TEST_NOTIFY_VOLUME_DISMISS ?? "0"),
  viewOnly: Number(process.env.LONGBOX_TEST_NOTIFY_VOLUME_VIEW_ONLY ?? "0"),
};

const names = {
  series: process.env.LONGBOX_TEST_NOTIFY_NAME_SERIES ?? "",
  offShelf: process.env.LONGBOX_TEST_NOTIFY_NAME_OFFSHELF ?? "",
  dismiss: process.env.LONGBOX_TEST_NOTIFY_NAME_DISMISS ?? "",
  viewOnly: process.env.LONGBOX_TEST_NOTIFY_NAME_VIEW_ONLY ?? "",
};

const originalFetch = globalThis.fetch.bind(globalThis);
const realMatchMedia = window.matchMedia;
const originalViewport = {
  width: window.innerWidth,
  height: window.innerHeight,
};

function setViewport(width: number, height: number): void {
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
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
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

function bell(
  container: HTMLElement,
  surface?: "wide" | "mobile",
): HTMLAnchorElement | null {
  return container.querySelector<HTMLAnchorElement>(
    surface
      ? `[data-notifications-bell="${surface}"]`
      : "[data-notifications-bell]",
  );
}

function badgeText(root: ParentNode = document): string | null {
  const badge = root.querySelector<HTMLElement>("[data-notification-badge]");
  return badge ? (badge.textContent ?? "").trim() : null;
}

function waitForPanel(container: HTMLElement): Promise<HTMLElement> {
  return wait(
    () => {
      const found = container.querySelector<HTMLElement>(
        '[data-view-panel="notifications"]',
      );
      if (!found) throw new Error("the notifications panel did not render");
      return found;
    },
    60_000,
  );
}

function rowForVolume(
  container: HTMLElement,
  cvVolumeId: number,
): HTMLElement | null {
  return (
    container
      .querySelector<HTMLElement>(`[data-notification-volume="${cvVolumeId}"]`)
      ?.closest<HTMLElement>("[data-notification-id]") ?? null
  );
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

const describeMain = emptyMode ? describe.skip : describe;
const describeEmpty = emptyMode ? describe : describe.skip;

describeMain("R3: the notification bell and inbox", () => {
  it("shows an icon-only bell with the server's mono unread badge at desktop width, without a ninth nav item", async () => {
    setViewport(1440, 900);
    const before = await fetchNotifications();
    expect(before.unread_count).toBeGreaterThan(0);

    at("#/library");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const wideBell = await wait(() => {
      const found = bell(view.container, "wide");
      if (!found) throw new Error("the wide header has no notification bell");
      return found;
    });

    expect(wideBell.getAttribute("href")).toBe("#/notifications");
    expect(wideBell.getAttribute("aria-label")).toBe("Notifications");
    expect(wideBell.getAttribute("title")).toBe("Notifications");
    expect(wideBell.querySelector("svg")).not.toBeNull();
    expect(wideBell.textContent ?? "").not.toContain("Notifications");
    expect(wideBell.className).toContain("h-10");
    expect(wideBell.className).toContain("md:h-9");

    // The distributed contract at desktop width: the Views nav carries the primary
    // row (Up next is its own link, not a data-view), Search stays in the header,
    // and the remaining destinations live in the labelled Explore and Menu panels.
    const links = Array.from(
      view.container.querySelectorAll<HTMLAnchorElement>(
        'nav[aria-label="Views"] a[data-view]',
      ),
    );
    expect(links.map((link) => link.dataset.view)).toEqual(["library", "discover"]);
    expect(
      view.container.querySelector('[data-up-next-link="wide"]')?.getAttribute("href"),
    ).toBe("#/up-next");
    expect(view.container.querySelector('header a[data-view="search"]')).not.toBeNull();
    // No ninth nav item: notifications is never a data-view anchor.
    expect(view.container.querySelector('a[data-view="notifications"]')).toBeNull();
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

    const badge = await wait(() => {
      const found = wideBell.querySelector<HTMLElement>(
        "[data-notification-badge]",
      );
      if (!found) throw new Error("the wide bell has no unread badge");
      return found;
    });
    expect(badge.textContent).toBe(String(before.unread_count));
    expect(badge.className).toContain("font-mono");
    expect(badge.className).toContain("tabular-nums");

    // Neither labelled panel hides a Notifications row either — both hold only
    // their own destinations, so the bell stays the one door at this width too.
    const user = userEvent.setup();
    await user.click(disclosureButton(view.container, "Menu"));
    const menu = await wait(() => navPanel(view.container, "Menu"));
    expect(panelViews(menu)).toEqual(["editions", "history", "pending"]);
    expect(menu.querySelector('a[data-view="notifications"]')).toBeNull();
    await closePanel(user, view.container, "Menu");
    await user.click(disclosureButton(view.container, "Explore"));
    const explore = await wait(() => navPanel(view.container, "Explore"));
    expect(panelViews(explore)).toEqual(["characters", "creators"]);
    expect(explore.querySelector('a[data-view="notifications"]')).toBeNull();
    await closePanel(user, view.container, "Explore");
  });

  it("shows the bell beside Menu at 390x844 and a labeled Notifications row inside the drawer", async () => {
    setViewport(390, 844);
    const before = await fetchNotifications();
    expect(before.unread_count).toBeGreaterThan(0);
    const user = userEvent.setup();

    at("#/library");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const mobileBell = await wait(() => {
      const found = bell(view.container, "mobile");
      if (!found) throw new Error("the mobile header has no notification bell");
      return found;
    });

    expect(bell(view.container, "wide")).toBeNull();
    expect(mobileBell.getAttribute("href")).toBe("#/notifications");
    expect(mobileBell.getAttribute("aria-label")).toBe("Notifications");
    expect(mobileBell.querySelector("svg")).not.toBeNull();
    expect(mobileBell.className).toContain("h-10");
    expect(mobileBell.className).toContain("w-10");

    const toggle = view.container.querySelector<HTMLButtonElement>(
      "[data-nav-toggle]",
    );
    if (!toggle) throw new Error("the mobile header has no Menu button");
    expect(toggle.parentElement).not.toBeNull();
    // The bell and the Menu component share the header's right-hand row.
    expect(mobileBell.parentElement).toBe(toggle.parentElement?.parentElement);

    await wait(() => {
      expect(badgeText(mobileBell)).toBe(String(before.unread_count));
    });
    const mobileBadge = mobileBell.querySelector<HTMLElement>(
      "[data-notification-badge]",
    );
    expect(mobileBadge?.className).toContain("font-mono");
    expect(mobileBadge?.className).toContain("tabular-nums");

    // Below 68rem the destinations move to the fixed bottom bar and the header
    // keeps Search, the bell and Menu. Menu holds Editions, History and Pending —
    // there is no Notifications row in any panel: the bell itself is the door.
    const bar = view.container.querySelector<HTMLElement>('nav[aria-label="Views"]');
    expect(bar?.className).toContain("fixed");
    expect(bar?.className).toContain("grid-cols-4");
    expect(view.container.querySelector('[data-up-next-link="mobile"]')).not.toBeNull();

    await user.click(toggle);
    const menu = await wait(() => {
      const found = view.container.querySelector<HTMLElement>('[data-nav-menu="Menu"]');
      if (!found) throw new Error("the Menu panel did not open");
      return found;
    });
    expect(panelViews(menu)).toEqual(["editions", "history", "pending"]);
    expect(menu.querySelector('a[data-view="notifications"]')).toBeNull();
    expect(view.container.querySelector("[data-notifications-link]")).toBeNull();
    // The header bell is the one Notifications door on the page.
    expect(view.container.querySelectorAll('a[href="#/notifications"]')).toHaveLength(1);

    // Close the panel through its exit transition, then take the bell's door.
    await closePanel(user, view.container, "Menu");
    await user.click(mobileBell);
    await wait(() => expect(window.location.hash).toBe("#/notifications"));
    await waitForPanel(view.container);
    await wait(() => expect(view.container.querySelector("[data-nav-menu]")).toBeNull());
  }, 120_000);

  it("opens #/notifications directly, lists events newest first, and marks nothing read by viewing", async () => {
    setViewport(1440, 900);
    const before = await fetchNotifications();
    at("#/notifications");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await waitForPanel(view.container);

    expect(panel.querySelector("h1")?.textContent).toBe("Notifications");
    // DESIGN.md, title block for list pages: no prose line repeats the heading —
    // the removed subtitle stays removed — and the short summary rides in the
    // muted tabular meta line, not the retired mono role.
    const header = panel.querySelector<HTMLElement>('[data-component="PageHeader"]');
    expect(header?.querySelector("p:not([data-page-meta])")).toBeNull();
    const meta = await wait(() => {
      const found = panel.querySelector<HTMLElement>("[data-notifications-unread]");
      if (!found) throw new Error("the header has no server unread count");
      return found;
    });
    expect(meta.getAttribute("data-notifications-unread")).toBe(
      String(before.unread_count),
    );
    expect(meta.textContent).toContain(
      pluralise(before.unread_count, "unread notification"),
    );
    const pageMeta = panel.querySelector<HTMLElement>("[data-page-meta]");
    expect(pageMeta).not.toBeNull();
    expect(pageMeta?.contains(meta)).toBe(true);
    expect(pageMeta?.className).toContain("text-xs");
    expect(pageMeta?.className).toContain("tabular-nums");
    expect(pageMeta?.className).toContain("text-muted");
    expect(pageMeta?.className ?? "").not.toContain("font-mono");

    const rows = await wait(() => {
      const found = Array.from(
        panel.querySelectorAll<HTMLElement>("[data-notifications-list] > li"),
      );
      if (found.length < 4) throw new Error("the seeded events are not all listed");
      return found;
    });
    // Newest first, exactly the order the server returns.
    expect(
      rows.map(
        (row) =>
          row.querySelector("[data-notification-volume]")?.textContent ?? "",
      ),
    ).toEqual([names.series, names.offShelf, names.dismiss, names.viewOnly]);

    for (const row of rows) {
      const volumeLink = row.querySelector<HTMLAnchorElement>(
        "[data-notification-volume]",
      );
      expect(volumeLink?.getAttribute("href")).toMatch(/^#\/volumes\/\d+$/);
      const date = row.querySelector<HTMLElement>("[data-notification-date]");
      expect(date?.tagName).toBe("TIME");
      expect(date?.className ?? "").toContain("font-mono");
      expect(date?.className ?? "").toContain("tabular-nums");

      const rowName = volumeLink?.textContent ?? "";
      const open = row.querySelector<HTMLButtonElement>(
        '[data-notification-action="open"]',
      );
      const dismiss = row.querySelector<HTMLButtonElement>(
        '[data-notification-action="dismiss"]',
      );
      expect(open?.getAttribute("aria-label")).toBe(`Open ${rowName}`);
      expect(open?.getAttribute("title")).toBe(`Open ${rowName}`);
      expect(dismiss?.getAttribute("aria-label")).toBe(
        `Dismiss ${rowName} notification`,
      );
      expect(dismiss?.getAttribute("title")).toBe(
        `Dismiss ${rowName} notification`,
      );
      expect(open?.hasAttribute("disabled")).toBe(false);
      expect(dismiss?.hasAttribute("disabled")).toBe(false);
      expect(open?.textContent ?? "").toBe("");
      expect(dismiss?.textContent ?? "").toBe("");
      expect(open?.querySelector("svg")).not.toBeNull();
      expect(dismiss?.querySelector("svg")).not.toBeNull();
      expect(open?.className ?? "").toContain("h-10");
      expect(dismiss?.className ?? "").toContain("w-10");
    }

    const seriesRow = rowForVolume(view.container, ids.series);
    expect(seriesRow?.textContent ?? "").toContain("2 new issues");
    expect(seriesRow?.textContent ?? "").toContain("#1");
    expect(seriesRow?.textContent ?? "").toContain("#2");

    // Merely viewing the page sends no read or dismiss write.
    const writes = recorded.filter((call) => call.method !== "GET");
    expect(writes).toEqual([]);
  }, 120_000);

  it("Open calls the read route once for a same-tick double press, then navigates for a null-series event and refreshes the badge", async () => {
    setViewport(1440, 900);
    const before = await fetchNotifications();
    at("#/notifications");
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const row = await wait(() => {
      const found = rowForVolume(view.container, ids.offShelf);
      if (!found) throw new Error("the null-series event row is missing");
      return found;
    }, 60_000);
    expect(row.getAttribute("data-notification-unread")).toBe("true");
    const volumeLink = row.querySelector<HTMLAnchorElement>(
      `[data-notification-volume="${ids.offShelf}"]`,
    );
    expect(volumeLink?.getAttribute("href")).toBe(`#/volumes/${ids.offShelf}`);

    const eventId = row.getAttribute("data-notification-id");
    if (!eventId) throw new Error("the event row has no id");
    const badgeBefore = await wait(() => {
      const text = badgeText(view.container);
      if (text === null) throw new Error("the bell has no unread badge");
      return text;
    });
    expect(badgeBefore).toBe(String(before.unread_count));

    const open = row.querySelector<HTMLButtonElement>(
      '[data-notification-action="open"]',
    );
    if (!open) throw new Error("the row has no Open control");
    expect(open.hasAttribute("disabled")).toBe(false);

    // Hold the read response so the busy state is observable, then fire two
    // clicks in the same tick — before React has re-rendered the control.
    let releaseRead = () => {};
    const readHeld = new Promise<void>((resolve) => {
      releaseRead = resolve;
    });
    const passThrough = globalThis.fetch.bind(globalThis);
    let readPosts = 0;
    globalThis.fetch = (async (
      input: RequestInfo | URL,
      init?: RequestInit,
    ) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      const isRead =
        method === "POST" &&
        url.endsWith(`/notifications/${eventId}/read`);
      if (isRead) readPosts += 1;
      const response = await passThrough(input, init);
      if (isRead) await readHeld;
      return response;
    }) as typeof fetch;

    const pushes = vi.spyOn(window.history, "pushState");
    await act(async () => {
      fireEvent.click(open);
      fireEvent.click(open);
      await Promise.resolve();
    });
    expect(readPosts).toBe(1);
    expect(open.hasAttribute("disabled")).toBe(false);
    expect(open.getAttribute("aria-busy")).toBe("true");
    releaseRead();

    await wait(
      () => expect(window.location.hash).toBe(`#/volumes/${ids.offShelf}`),
      60_000,
    );
    const volumePushes = pushes.mock.calls.filter((call) =>
      String(call[2]).includes(`#/volumes/${ids.offShelf}`),
    );
    expect(volumePushes).toHaveLength(1);
    const readIndex = recorded.findIndex(
      (call) =>
        call.method === "POST" &&
        call.url.endsWith(`/notifications/${eventId}/read`),
    );
    expect(readIndex).toBeGreaterThanOrEqual(0);
    expect(recorded[readIndex].status).toBe(200);
    const volumeIndex = recorded.findIndex((call) =>
      call.url.includes(`/volumes/${ids.offShelf}/page`),
    );
    if (volumeIndex >= 0) expect(readIndex).toBeLessThan(volumeIndex);

    // The badge reflects the read on the route change.
    await wait(() => {
      expect(badgeText(view.container)).toBe(String(before.unread_count - 1));
    });

    // Read events stay visible when the inbox is opened again.
    window.location.hash = "#/notifications";
    await wait(() => {
      const again = rowForVolume(view.container, ids.offShelf);
      if (!again) throw new Error("the read event disappeared from the inbox");
      return again;
    }, 60_000);
  }, 180_000);

  it("Dismiss calls the dismiss route once for a same-tick double press, hides the event, and refreshes the badge and list", async () => {
    setViewport(1440, 900);
    const before = await fetchNotifications();
    at("#/notifications");
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const row = await wait(() => {
      const found = rowForVolume(view.container, ids.dismiss);
      if (!found) throw new Error("the dismissible event row is missing");
      return found;
    }, 60_000);
    const eventId = row.getAttribute("data-notification-id");
    if (!eventId) throw new Error("the dismissible row has no id");
    await wait(() => {
      expect(badgeText(view.container)).toBe(String(before.unread_count));
    });

    const dismiss = row.querySelector<HTMLButtonElement>(
      '[data-notification-action="dismiss"]',
    );
    if (!dismiss) throw new Error("the row has no Dismiss control");
    expect(dismiss.hasAttribute("disabled")).toBe(false);
    await act(async () => {
      fireEvent.click(dismiss);
      fireEvent.click(dismiss);
      await Promise.resolve();
    });

    await wait(
      () => expect(rowForVolume(view.container, ids.dismiss)).toBeNull(),
      60_000,
    );
    const dismissCalls = recorded.filter(
      (entry) =>
        entry.method === "POST" &&
        entry.url.endsWith(`/notifications/${eventId}/dismiss`),
    );
    expect(dismissCalls).toHaveLength(1);
    expect(dismissCalls[0].status).toBe(200);
    await wait(() => {
      const toast = view.container.querySelector<HTMLElement>('[data-toast="success"]');
      if (!toast) throw new Error("Dismiss showed no success toast");
      return toast;
    });
    await wait(() => {
      expect(badgeText(view.container)).toBe(String(before.unread_count - 1));
    });
  }, 120_000);

  it("shows an out-of-band event on the first route change and never paints a stale inbox", async () => {
    setViewport(1440, 900);
    const control = requireEnv(
      process.env.LONGBOX_TEST_NOTIFY_CONTROL,
      "LONGBOX_TEST_NOTIFY_CONTROL",
    );
    const lateVolume = Number(
      requireEnv(
        process.env.LONGBOX_TEST_NOTIFY_VOLUME_LATE,
        "LONGBOX_TEST_NOTIFY_VOLUME_LATE",
      ),
    );
    const lateName = requireEnv(
      process.env.LONGBOX_TEST_NOTIFY_NAME_LATE,
      "LONGBOX_TEST_NOTIFY_NAME_LATE",
    );
    const user = userEvent.setup();
    const before = await fetchNotifications();
    expect(before.unread_count).toBeGreaterThan(0);

    at("#/library");
    let inserted = false;
    try {
      const view = render(<LibraryPage data={await fetchLibrary()} />);
      const wideBell = await wait(() => {
        const found = bell(view.container, "wide");
        if (!found) throw new Error("the wide header has no notification bell");
        return found;
      });
      await wait(() => {
        expect(badgeText(view.container)).toBe(String(before.unread_count));
      });

      // Hovering or focusing the bell must not warm a duplicate uncached read.
      const notificationsGets = () =>
        recorded.filter(
          (call) =>
            call.method === "GET" && call.url.includes("/notifications?"),
        ).length;
      const getsBeforeHover = notificationsGets();
      await user.hover(wideBell);
      wideBell.focus();
      await new Promise((resolve) => setTimeout(resolve, 250));
      expect(notificationsGets()).toBe(getsBeforeHover);

      // Watch the FIRST inbox paint: a stale cached body would show the old count
      // and list before any background revalidate caught up.
      const paints: Array<{ count: string; volumes: string[] }> = [];
      const observer = new MutationObserver(() => {
        if (paints.length > 0) return;
        const meta = view.container.querySelector<HTMLElement>(
          "[data-notifications-unread]",
        );
        if (!meta) return;
        paints.push({
          count: meta.getAttribute("data-notifications-unread") ?? "",
          volumes: Array.from(
            view.container.querySelectorAll<HTMLElement>(
              "[data-notification-volume]",
            ),
          ).map((node) => node.getAttribute("data-notification-volume") ?? ""),
        });
      });
      observer.observe(view.container, {
        childList: true,
        subtree: true,
        characterData: true,
        attributes: true,
      });

      // The server changes out of band: a real row lands in the test copy after
      // the bell has already read the old unread count.
      const insertedResponse = await originalFetch(`${control}/insert`, {
        method: "POST",
      });
      expect(insertedResponse.ok).toBe(true);
      inserted = true;

      await user.click(wideBell);
      await wait(() => {
        if (paints.length === 0) throw new Error("the inbox never painted");
      }, 60_000);
      observer.disconnect();

      const expectedCount = before.unread_count + 1;
      expect(paints[0].count).toBe(String(expectedCount));
      expect(paints[0].volumes).toEqual([
        String(lateVolume),
        ...before.events.map((event) => String(event.cv_volume_id)),
      ]);
      await wait(() => {
        const meta = view.container.querySelector<HTMLElement>(
          "[data-notifications-unread]",
        );
        expect(meta?.getAttribute("data-notifications-unread")).toBe(
          String(expectedCount),
        );
      }, 60_000);
      expect(view.container.textContent ?? "").toContain(lateName);
    } finally {
      if (inserted) {
        await originalFetch(`${control}/cleanup`, { method: "POST" });
      }
    }
  }, 120_000);

  it("shows the error state when the notification list cannot be read", async () => {
    setViewport(1440, 900);
    at("#/notifications");
    const library = await fetchLibrary();
    globalThis.fetch = (async (
      input: RequestInfo | URL,
      init?: RequestInit,
    ) => {
      const url = String(input);
      if (url.includes("/notifications")) {
        return new Response(
          JSON.stringify({ detail: "notifications unavailable" }),
          {
            status: 500,
            headers: { "Content-Type": "application/json" },
          },
        );
      }
      return originalFetch(input, init);
    }) as typeof fetch;

    const view = render(<LibraryPage data={library} />);
    const error = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        "[data-notifications-error]",
      );
      if (!found) throw new Error("the error state did not render");
      return found;
    });
    expect(error.getAttribute("role")).toBe("alert");
    expect(error.textContent).toContain("notifications unavailable");
    expect(
      view.container.querySelector('[data-component="EmptyState"]'),
    ).toBeNull();
  }, 60_000);
});

describeEmpty("R3: empty notifications", () => {
  it("shows the empty state and no bell badge when the server has no visible events", async () => {
    setViewport(1440, 900);
    const before = await fetchNotifications();
    expect(before.unread_count).toBe(0);
    expect(before.events).toEqual([]);

    at("#/notifications");
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await waitForPanel(view.container);
    const empty = await wait(() => {
      const found = panel.querySelector<HTMLElement>(
        '[data-component="EmptyState"]',
      );
      if (!found) throw new Error("the empty state did not render");
      return found;
    }, 30_000);
    expect(empty.textContent).toContain("No notifications yet.");
    expect(panel.querySelector("[data-notifications-list]")).toBeNull();
    const meta = panel.querySelector<HTMLElement>("[data-notifications-unread]");
    expect(meta?.getAttribute("data-notifications-unread")).toBe("0");
    expect(meta?.textContent).toContain(
      pluralise(0, "unread notification"),
    );
    expect(view.container.querySelector("[data-notifications-bell]")).not.toBeNull();
    expect(view.container.querySelector("[data-notification-badge]")).toBeNull();
  }, 120_000);
});
