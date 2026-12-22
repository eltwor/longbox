import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  fetchCreator,
  fetchCreatorIndex,
  fetchLibrary,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import { at, requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const creatorId = Number(process.env.LONGBOX_TEST_CREATOR ?? "0");
const creatorName = process.env.LONGBOX_TEST_CREATOR_NAME ?? "";
const readIssues = Number(process.env.LONGBOX_TEST_READ ?? "0");
const volumes = Number(process.env.LONGBOX_TEST_VOLUMES ?? "0");
const aliases = Number(process.env.LONGBOX_TEST_ALIASES ?? "0");
const people = Number(process.env.LONGBOX_TEST_PEOPLE ?? "0");
const withoutRead = Number(process.env.LONGBOX_TEST_WITHOUT_READ ?? "0");
const writers = Number(process.env.LONGBOX_TEST_WRITERS ?? "0");
const favourites = Number(process.env.LONGBOX_TEST_FAVOURITES ?? "0");
const favouriteTarget = Number(process.env.LONGBOX_TEST_FAVOURITE_TARGET ?? "0");
const favouriteTargetName = process.env.LONGBOX_TEST_FAVOURITE_TARGET_NAME ?? "";
const searchTerm = process.env.LONGBOX_TEST_SEARCH ?? "";

type Recorded = { url: string; method: string; status: number };
const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

/**
 * D132: hold a response until the test lets it go.
 *
 * What matters in this milestone is what the pane shows *while* a fetch is in flight, and
 * a local API answers inside a millisecond. So the request is real — real uvicorn, real
 * payload — and only its release belongs to the test.
 */
let holdPattern: RegExp | null = null;
const heldReleases: Array<() => void> = [];

function holdNext(pattern: RegExp): void {
  holdPattern = pattern;
  heldReleases.length = 0;
}

function held(): number {
  return heldReleases.length;
}

function releaseHeld(): void {
  holdPattern = null;
  for (const release of heldReleases.splice(0)) release();
}

/**
 * D132: the same trick for frames. The slide lives for exactly one animation frame, so a
 * test that wants to see the pose holds the frames and plays them by hand — otherwise
 * `waitFor` almost always arrives after the pose has already settled.
 */
let realRaf: typeof window.requestAnimationFrame | null = null;
let heldFrames: FrameRequestCallback[] = [];
let frameSeq = 0;

function holdFrames(): void {
  // `vi.spyOn`, not an assignment: jsdom's `requestAnimationFrame` is a getter on the
  // window, so writing over it silently does nothing and the pose settles on its own
  // before a 50ms poll can see it.
  // Both objects, because a component that calls the bare global reads *this* copy while
  // `window.matchMedia`-style code reads the other: Vitest's jsdom environment copies the
  // window's names onto the Node global, so they are two references to one function.
  realRaf = window.requestAnimationFrame;
  const hold = ((callback: FrameRequestCallback) => {
    frameSeq += 1;
    heldFrames.push(callback);
    return frameSeq;
  }) as typeof window.requestAnimationFrame;
  vi.spyOn(window, "requestAnimationFrame").mockImplementation(hold);
  vi.spyOn(globalThis, "requestAnimationFrame").mockImplementation(hold);
}

async function flushFrames(): Promise<void> {
  const pending = heldFrames.splice(0);
  await act(async () => {
    for (const callback of pending) callback(performance.now());
  });
}

function restoreFrames(): void {
  heldFrames = [];
  realRaf = null;
  vi.restoreAllMocks();
}

function view(root: HTMLElement): HTMLElement {
  const found = root.querySelector<HTMLElement>('[data-view-panel="creators"]');
  if (!found) throw new Error("the Creators view did not mount");
  return found;
}

/** The rows the panel drew, in the order it drew them. */
function rows(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>('[data-component="MasterRow"]'));
}

function readCounts(root: HTMLElement): number[] {
  return Array.from(root.querySelectorAll<HTMLElement>("[data-read-count]")).map(
    (node) => Number(node.dataset.readCount),
  );
}

function panelCount(root: HTMLElement): string {
  return root.querySelector<HTMLElement>("[data-panel-count]")?.textContent ?? "";
}

function toggle(root: HTMLElement, label: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(`[data-filter="${label}"]`);
  if (!found) throw new Error(`no "${label}" toggle`);
  return found;
}

async function openCreators(
  user: ReturnType<typeof userEvent.setup>,
  root: HTMLElement,
) {
  await user.click(screen.getByRole("link", { name: "Creators" }));
  await wait(() => expect(view(root)).not.toBeNull());
  // The panel is drawn when its first query has answered.
  await wait(() => expect(rows(root).length).toBeGreaterThan(0));
}

type RoleSelectPlace = "wide" | "mobile";

const ROLE_OPTIONS = [
  ["all", "All"],
  ["writer", "Writers"],
  ["artist", "Artists"],
  ["cover", "Cover"],
] as const;

/**
 * D149: the Creators role control is one shared value drawn by two native selects —
 * the wide header action and the mobile filter-row select. jsdom has no stylesheet,
 * so both are in the DOM; the responsive wrappers are what leave one visible.
 */
function roleSelect(root: HTMLElement, place: RoleSelectPlace): HTMLSelectElement {
  const selector =
    place === "wide"
      ? '[data-component="PageHeader"] [data-page-actions] [class~="hidden"][class~="md:block"] select[data-component="TabSelect"][aria-label="Roles"]'
      : '[data-component="MasterDetail"] [data-pane="list"] [class~="md:hidden"] select[data-component="TabSelect"][aria-label="Roles"]';
  const found = root.querySelector<HTMLSelectElement>(selector);
  if (!found) throw new Error(`no ${place} Roles select`);
  return found;
}

function expectRoleSelects(root: HTMLElement, value: string): void {
  const wide = roleSelect(root, "wide");
  const mobile = roleSelect(root, "mobile");
  expect(wide).not.toBe(mobile);
  expect(root.querySelectorAll('select[aria-label="Roles"]')).toHaveLength(2);
  expect(root.querySelectorAll('[role="tab"]')).toHaveLength(0);
  for (const select of [wide, mobile]) {
    expect(select.getAttribute("aria-label")).toBe("Roles");
    expect(Array.from(select.options).map((option) => option.value)).toEqual(
      ROLE_OPTIONS.map(([optionValue]) => optionValue),
    );
    expect(Array.from(select.options).map((option) => option.textContent)).toEqual(
      ROLE_OPTIONS.map(([, label]) => label),
    );
    expect(select.value).toBe(value);
  }
  expect(wide.parentElement?.className).toContain("hidden");
  expect(wide.parentElement?.className).toContain("md:block");
  expect(mobile.parentElement?.className).toContain("md:hidden");
}

function chooseRole(root: HTMLElement, place: RoleSelectPlace, value: string): void {
  fireEvent.change(roleSelect(root, place), { target: { value } });
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  recorded.length = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (holdPattern?.test(String(input))) {
      await new Promise<void>((resolve) => {
        heldReleases.push(resolve);
      });
    }
    const response = await realFetch(input as RequestInfo, init);
    recorded.push({
      url: String(input),
      method: init?.method ?? "GET",
      status: response.status,
    });
    return response;
  }) as typeof fetch;
});

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
  setSessionToken("");
  holdPattern = null;
  heldReleases.length = 0;
  restoreFrames();
  // Back to the width jsdom ships: the auto-selection tests change it.
  Object.defineProperty(window, "innerWidth", { value: 1024, configurable: true });
});

describe("Creators as a master-detail against the real API", () => {
  it("ranks by read count, hides the plumbing, and opens one person in one pane", async () => {
    const user = userEvent.setup();
    at("#/creators");
    const first = render(<LibraryPage data={await fetchLibrary()} />);
    await wait(() => expect(view(first.container)).not.toBeNull());
    const opened = await wait(() => {
      const found = view(first.container);
      if (rows(found).length === 0) throw new Error("the panel is still loading");
      return found;
    });

    // --- read-first: the counts descend, and the panel says how many people ---
    const counts = readCounts(opened);
    expect(counts.length).toBeGreaterThan(4);
    expect(counts).toEqual([...counts].sort((a, b) => b - a));
    expect(panelCount(opened)).toBe(`${people.toLocaleString("en-GB")} people`);

    // --- D31: from md up the pane opens the first person by itself -----------
    // jsdom has no media queries, so the component reads the window width there;
    // the default is 1024, which is wide. It is a local selection: the address
    // bar still says just #/creators.
    const autoOpened = await wait(() => {
      const found = opened.querySelector<HTMLElement>('[data-view-panel="creator"]');
      if (!found) throw new Error("the pane did not open by itself");
      return found;
    });
    expect(window.location.hash).toBe("#/creators");
    // The pane holds the panel's first row — exactly one row is current, and the
    // pane names it.
    const current = rows(opened).filter(
      (row) => row.getAttribute("aria-current") === "true",
    );
    expect(current).toHaveLength(1);
    expect(current[0]).toBe(rows(opened)[0]);
    expect(autoOpened.getAttribute("data-creator-panel")).not.toBeNull();

    // --- the thing this milestone is about: no id, no source, no rate -------
    const text = opened.textContent ?? "";
    expect(text).not.toMatch(/\bgcd\s*\d+/i);
    expect(text).not.toMatch(/\bcv\s*\d+/i);
    expect(text).not.toMatch(/\d+\s*on shelf\s*·\s*\d+\s*read/i);
    expect(text.toLowerCase()).not.toContain("comicvine");
    expect(text.toLowerCase()).not.toContain("crosswalk");
    expect(opened.querySelectorAll("[data-source]")).toHaveLength(0);
    expect(opened.querySelectorAll("table")).toHaveLength(0);
    expect(opened.querySelectorAll("[data-creator-identity]")).toHaveLength(0);

    // --- the role letters, in mono, before the read count -------------------
    const firstLetters = Array.from(
      rows(opened)[0]!.querySelectorAll<HTMLElement>("[data-role-letter]"),
    ).map((node) => node.dataset.roleLetter);
    expect(firstLetters).toContain("W");
    expect(firstLetters).not.toContain("A");

    // --- "/" focuses the panel's search ------------------------------------
    fireEvent.keyDown(window, { key: "/" });
    const search = opened.querySelector<HTMLInputElement>(
      '[data-component="MasterDetail"] input',
    )!;
    expect(document.activeElement).toBe(search);

    // --- searching reaches him, and one click opens him in the right pane ---
    await user.type(search, searchTerm);
    const row = await wait(() => {
      const found = rows(opened).find(
        (item) => item.textContent?.includes(creatorName) === true,
      );
      if (!found) throw new Error(`${creatorName} is not in the matches`);
      return found;
    });
    await user.click(row);
    await wait(() => expect(window.location.hash).toBe(`#/creators/${creatorId}`));

    const detail = await wait(() => {
      const found = opened.querySelector<HTMLElement>(
        `[data-view-panel="creator"][data-creator-panel="${creatorId}"]`,
      );
      if (!found || !found.querySelector("[data-counts]")) {
        throw new Error("the creator pane is still loading");
      }
      return found;
    });
    expect(
      opened
        .querySelector<HTMLElement>('[data-component="MasterDetail"]')
        ?.getAttribute("data-detail-open"),
    ).toBe("true");
    expect(detail.querySelector("h2")?.textContent).toBe(creatorName);
    expect(detail.querySelector("[data-creator-roles]")?.textContent).toBe("writer");
    await wait(() =>
      expect(detail.querySelector("[data-counts]")?.textContent).toBe(
        `${readIssues} read · ${volumes} volumes`,
      ),
    );
    // Six aliases, three names and a count: the cap is pattern 8's, applied to prose.
    expect(detail.querySelector("[data-aliases]")?.textContent).toContain(
      `+${aliases - 3} more`,
    );

    // --- pattern 4: one row per volume, the most-read one already open ------
    const volumeRows = Array.from(
      detail.querySelectorAll<HTMLElement>("[data-creator-volume]"),
    );
    expect(volumeRows).toHaveLength(volumes);
    const openRow = volumeRows.find(
      (node) => node.querySelector("[data-creator-run]") !== null,
    );
    expect(openRow).toBe(volumeRows[0]);
    const runs = Array.from(
      openRow!.querySelectorAll<HTMLElement>("[data-creator-run]"),
    );
    expect(runs.length).toBeGreaterThan(0);
    expect(runs[0]?.getAttribute("data-creator-run")).toBe("Writer");
    expect(openRow!.querySelectorAll("[data-component='IssuePillList']")).toHaveLength(
      runs.length,
    );
    expect(detail.querySelectorAll("table")).toHaveLength(0);

    // --- the Roles selects narrow the pane, too ----------------------------
    // D149: no role tab row. One shared role value drives the wide header select
    // and the mobile filter-row select. jsdom applies no stylesheet, so both are in
    // the DOM; the responsive wrappers are what leave one visible at each width.
    expectRoleSelects(opened, "all");

    // Changing the wide-header select narrows the pane and syncs the mobile one.
    chooseRole(opened, "wide", "artist");
    await wait(() => expectRoleSelects(opened, "artist"));
    // He drew nothing, so Artists is one sentence, not a wrong list.
    await wait(() =>
      expect(
        view(first.container)
          .querySelector("[data-creator-issues]")
          ?.textContent ?? "",
      ).toContain("as an artist"),
    );
    expect(
      view(first.container).querySelectorAll("[data-creator-volume]").length,
    ).toBe(0);

    // Changing the mobile select drives the same shared state back to All.
    chooseRole(opened, "mobile", "all");
    await wait(() => expectRoleSelects(opened, "all"));
    await wait(() =>
      expect(
        view(first.container).querySelectorAll("[data-creator-volume]").length,
      ).toBe(volumes),
    );

    // And the mobile select can narrow the pane while the wide select follows.
    chooseRole(opened, "mobile", "artist");
    await wait(() => expectRoleSelects(opened, "artist"));
    await wait(() =>
      expect(
        view(first.container)
          .querySelector("[data-creator-issues]")
          ?.textContent ?? "",
      ).toContain("as an artist"),
    );
    chooseRole(opened, "wide", "all");
    await wait(() => expectRoleSelects(opened, "all"));
    await wait(() =>
      expect(
        view(first.container).querySelectorAll("[data-creator-volume]").length,
      ).toBe(volumes),
    );

    // --- back to the panel, which remembers the search ---------------------
    await user.click(
      view(first.container).querySelector<HTMLElement>("[data-creator-back]")!,
    );
    await wait(() => expect(window.location.hash).toBe("#/creators"));
    // Back means back: the pane does not helpfully re-open the first person.
    expect(
      view(first.container).querySelector('[data-view-panel="creator"]'),
    ).toBeNull();
    expect(
      view(first.container).querySelector<HTMLInputElement>(
        '[data-component="MasterDetail"] input',
      )?.value,
    ).toBe(searchTerm);

    // The search has done its job: the toggle assertions are about the whole
    // index, so the panel goes back to unfiltered first.
    await user.clear(
      view(first.container).querySelector<HTMLInputElement>(
        '[data-component="MasterDetail"] input',
      )!,
    );
    await wait(() => expect(rows(view(first.container)).length).toBeGreaterThan(10));

    // --- the three toggles: each one changes the set the panel offers ------
    await user.click(toggle(view(first.container), "Read issues only"));
    await wait(() =>
      expect(panelCount(view(first.container))).toBe(
        `${withoutRead.toLocaleString("en-GB")} people`,
      ),
    );
    await user.click(toggle(view(first.container), "Read issues only"));
    await wait(() =>
      expect(panelCount(view(first.container))).toBe(
        `${people.toLocaleString("en-GB")} people`,
      ),
    );

    // --- the Roles selects: everybody left writes something ----------------
    expectRoleSelects(view(first.container), "all");
    chooseRole(view(first.container), "wide", "writer");
    await wait(() => expectRoleSelects(view(first.container), "writer"));
    await wait(() =>
      expect(panelCount(view(first.container))).toBe(
        `${writers.toLocaleString("en-GB")} people`,
      ),
    );
    expect(
      rows(view(first.container)).every(
        (item) => item.querySelector("[data-role-letter='W']") !== null,
      ),
    ).toBe(true);
    chooseRole(view(first.container), "mobile", "all");
    await wait(() => expectRoleSelects(view(first.container), "all"));
    await wait(() =>
      expect(panelCount(view(first.container))).toBe(
        `${people.toLocaleString("en-GB")} people`,
      ),
    );

    // --- Favourites only, then a star that writes and unwrites -------------
    await user.click(toggle(view(first.container), "Favourites only"));
    await wait(() => expect(rows(view(first.container)).length).toBe(favourites));
    expect(
      view(first.container).querySelectorAll(
        '[data-favourite-toggle][aria-pressed="true"]',
      ).length,
    ).toBe(favourites);
    await user.click(toggle(view(first.container), "Favourites only"));

    const star = await wait(() => {
      const found = view(first.container).querySelector<HTMLElement>(
        `[data-favourite-toggle="${favouriteTarget}"]`,
      );
      if (!found) throw new Error(`${favouriteTargetName} is not in the panel`);
      return found;
    });
    expect(star.getAttribute("data-favourite")).toBe("false");
    await user.click(star);
    await wait(() =>
      expect(
        view(first.container)
          .querySelector(`[data-favourite-toggle="${favouriteTarget}"]`)
          ?.getAttribute("data-favourite"),
      ).toBe("true"),
    );
    expect((await fetchCreator(favouriteTarget)).favourite).toBe(true);
    await user.click(
      view(first.container).querySelector<HTMLElement>(
        `[data-favourite-toggle="${favouriteTarget}"]`,
      )!,
    );
    await wait(() =>
      expect(
        view(first.container)
          .querySelector(`[data-favourite-toggle="${favouriteTarget}"]`)
          ?.getAttribute("data-favourite"),
      ).toBe("false"),
    );
    expect((await fetchCreator(favouriteTarget)).favourite).toBe(false);

    // --- a pill is an issue: clicking one opens it ------------------------
    await user.type(
      view(first.container).querySelector<HTMLInputElement>(
        '[data-component="MasterDetail"] input',
      )!,
      searchTerm,
    );
    const again = await wait(() => {
      const found = rows(view(first.container)).find(
        (item) => item.textContent?.includes(creatorName) === true,
      );
      if (!found) throw new Error(`${creatorName} left the matches`);
      return found;
    });
    await user.click(again);
    await wait(() => expect(window.location.hash).toBe(`#/creators/${creatorId}`));
    const pane = await wait(() => {
      const found = view(first.container).querySelector<HTMLElement>(
        `[data-creator-panel="${creatorId}"]`,
      );
      if (!found) throw new Error("the pane did not open on the second visit");
      return found;
    });
    // A run of consecutive read issues is one collapsed pill until it is opened,
    // which is pattern 2 doing its job on a 56-issue volume.
    const collapsed = await wait(() => {
      const found = pane.querySelector<HTMLElement>("[data-run]");
      if (!found) throw new Error("the open volume drew no collapsed run");
      return found;
    });
    expect(collapsed.getAttribute("aria-expanded")).toBe("false");
    await user.click(collapsed);
    const pill = await wait(() => {
      const found = pane.querySelector<HTMLElement>("[data-pill-issue]");
      if (!found) throw new Error("an open volume drew no issue pill");
      return found;
    });
    const target = Number(pill.dataset.pillIssue);
    await user.click(pill);
    await wait(() => expect(window.location.hash).toBe(`#/issues/${target}`));

    // The default index still answers with the count the panel opened on.
    expect((await fetchCreatorIndex()).total).toBe(people);
    process.stdout.write(`REQUESTS ${JSON.stringify(recorded)}\n`);
  }, 300_000);

  it("leaves the pane shut on a narrow screen, where one pane at a time is the rule", async () => {
    // Below md the detail replaces the panel, so opening somebody unasked would
    // hide the list the reader came for. jsdom has no media queries; the window
    // width is what the component falls back to.
    Object.defineProperty(window, "innerWidth", { value: 360, configurable: true });
    at("#/creators");
    const narrow = render(<LibraryPage data={await fetchLibrary()} />);
    const view = narrow.container.querySelector<HTMLElement>(
      '[data-view-panel="creators"]',
    );
    if (!view) throw new Error("the creators view did not open");
    await wait(() => expect(rows(view).length).toBeGreaterThan(0));
    // Give the effect that would auto-select a beat to (not) run.
    await wait(() =>
      expect(
        view
          .querySelector('[data-component="MasterDetail"]')
          ?.getAttribute("data-detail-open"),
      ).toBe("false"),
    );
    expect(view.querySelector('[data-view-panel="creator"]')).toBeNull();
  }, 120_000);
});

/**
 * D132: the pane shows the person it already has, not "Loading…".
 *
 * The owner's correction on D116 was that swapping people blanked the pane, so the slide
 * had nothing to play over. Three assertions carry the claim: the previous person is
 * still there while the next fetch is parked, the panel dims at the house rule's 150ms,
 * and the arrival — new name in the panel, slide in the incoming pose — happens in one
 * commit with the payload.
 */
describe("D132: the pane keeps the last person while the next one is on the wire", () => {
  it("shows the previous person, dims, then slides the new one in on arrival", async () => {
    const user = userEvent.setup();
    at("#/creators");
    const rendered = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await wait(() => view(rendered.container));
    await wait(() => {
      if (rows(panel).length < 2) throw new Error("the panel needs two people");
    });

    const pane = () => panel.querySelector<HTMLElement>('[data-view-panel="creator"]');
    const heading = () => pane()?.querySelector("h2")?.textContent ?? "";
    const first = await wait(() => {
      const found = pane();
      if (!found || !found.querySelector("[data-counts]"))
        throw new Error("the first person has not arrived");
      return found;
    });
    const oldName = first.querySelector("h2")?.textContent ?? "";
    const oldKey = first.dataset.creatorPanel ?? "";
    expect(oldName).not.toBe("");
    expect(oldKey).not.toBe("");

    const currentRow = rows(panel).find((row) => row.getAttribute("aria-current") === "true");
    if (!currentRow) throw new Error("the open person's row is not marked current");
    const target = rows(panel).find((row) => row.getAttribute("aria-current") !== "true");
    if (!target) throw new Error("the panel drew no second person");
    const targetText = target.textContent ?? "";
    // D116: the direction is the list's own order — a row further down arrives from the
    // right, a row further up from the left.
    const expectedSlide =
      rows(panel).indexOf(target) < rows(panel).indexOf(currentRow) ? "backward" : "forward";

    const swap = panel.querySelector<HTMLElement>(
      '[data-component="MasterDetail"] [data-component="TabPanel"]',
    );
    // At rest: the master-detail knows which person is on screen (it animates that, not
    // the click), the pane is at full opacity, and nothing is waiting.
    await wait(() => expect(swap?.dataset.tabPanel).toBe(oldKey));
    await wait(() => expect(swap?.dataset.swapPhase).toBe("idle"));
    expect(swap?.className ?? "").toContain("opacity-100");

    // --- the next person is on the wire, and the pane does not move -----------
    holdNext(/\/creators\/\d+/);
    holdFrames();
    await user.click(target);
    await wait(() => {
      if (held() === 0) throw new Error("nothing was asked for");
    });
    expect(heading()).toBe(oldName);
    expect(pane()?.textContent ?? "").not.toMatch(/Loading/);
    expect(pane()?.dataset.creatorPanel).toBe(oldKey);

    // --- and it dims, rather than blanking ------------------------------------
    // The 149/150 boundary is `landing_panes.test.tsx`'s, on fake clocks; the claim on
    // this page is the sequence — full opacity before the click, the dim pose while the
    // next person is on the wire, and no "Loading…" in between.
    await wait(() => expect(swap?.dataset.swapPhase).toBe("dim"));
    expect(swap?.className ?? "").toContain("opacity-60");

    // --- arrival: the payload, and the slide, in one commit -------------------
    releaseHeld();
    const arrived = await wait(() => {
      const name = heading();
      if (name === "" || name === oldName) throw new Error("the next person has not arrived");
      return name;
    });
    expect(targetText.includes(arrived)).toBe(true);
    expect(pane()?.dataset.creatorPanel).not.toBe(oldKey);
    // The slide is D116's, driven by D132's arrival key: it plays over the content that
    // just landed, in the direction the list says the reader moved.
    const slide = panel.querySelector<HTMLElement>("[data-detail-slide]");
    await wait(() => expect(slide?.dataset.detailSlide).not.toBe("idle"));
    expect(slide?.dataset.detailSlide).toBe(expectedSlide);
    expect(slide?.className ?? "").toContain(
      slide?.dataset.detailSlide === "backward" ? "md:-translate-x-6" : "md:translate-x-6",
    );
    await flushFrames();
    expect(slide?.dataset.detailSlide).toBe("idle");
    expect(swap?.dataset.swapPhase).toBe("idle");
  }, 240_000);

  it("still shows Loading… on a first open, because there is nothing to keep", async () => {
    at("#/creators");
    holdNext(/\/creators\/\d+/);
    const rendered = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await wait(() => view(rendered.container));
    await wait(() => {
      if (held() === 0) throw new Error("the first person's fetch never started");
    });
    expect(panel.querySelector('[data-view-panel="creator"]')).toBeNull();
    expect(panel.textContent ?? "").toContain("Loading…");

    releaseHeld();
    await wait(() => {
      const found = panel.querySelector<HTMLElement>('[data-view-panel="creator"]');
      if (!found || !found.querySelector("[data-counts]"))
        throw new Error("the first person never arrived");
      return found;
    });
    // The pane's own wait is over; "Loading issues…" is the section under it, which is
    // its own D59 swap and not this milestone's.
    expect(panel.querySelector('[data-creator-panel]')?.textContent ?? "").not.toContain(
      "Loading…",
    );
  }, 240_000);
});
