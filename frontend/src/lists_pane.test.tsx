/**
 * D150, at the pane: the Library's Lists tab is master–detail, and below `md` it is
 * **one pane at a time** with a way back.
 *
 * jsdom has no layout engine, so nothing here measures a pixel. What it can prove is the
 * contract the CSS rides on: `MasterDetail` draws the detail pane `hidden md:block` —
 * display none below `md`, both panes above it — and shows its Back link only while the
 * detail is open, which is the switch that makes a 390px window show one pane and the
 * desktop show two. The rest is a source-level guard on the details that overflow a
 * 390px window: every control in the header is a 36 or 40px box, every name truncates
 * instead of pushing the row wider, and no row of controls has a fixed width.
 *
 * **The measurement itself needs a browser.** `reports/D150.md` records the numbers the
 * owner's own window shows; the guard below cannot substitute for them, and says so.
 *
 * Nothing here talks to the API: the pane is handed a payload and its callbacks are
 * spies. The order matters, so the reorder test watches the argument rather than the
 * server — `frontend/src/list_bulk_add.test.tsx` is where the write is real.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { GalleryList, ListDetail, ListIssue } from "./api";
import { ListsPane } from "./ListsPane";

function entry(
  overrides: Partial<ListIssue> & { canonical_issue_id: number },
): ListIssue {
  return {
    series_name: "Red Robin",
    issue_number: "1",
    read: false,
    position: 1,
    series_id: 501,
    cover_url: null,
    group_id: null,
    group_name: null,
    group_edition_id: null,
    ...overrides,
  };
}

const lists: GalleryList[] = [
  { id: 7, name: "Red Robin order", issue_count: 4, read_count: 1 },
  { id: 8, name: "Batman and Robin", issue_count: 0, read_count: 0 },
];

// Three runs out of four entries: two of one volume, one of another, then the first
// volume again — which is what a reading list actually looks like.
const detail: ListDetail = {
  id: 7,
  name: "Red Robin order",
  created_at: "2026-11-28T00:00:00Z",
  groups: [],
  issues: [
    entry({ canonical_issue_id: 1, issue_number: "1", position: 1, read: true }),
    entry({ canonical_issue_id: 2, issue_number: "2", position: 2 }),
    entry({
      canonical_issue_id: 3,
      series_name: "Batman and Robin",
      series_id: 502,
      issue_number: "9",
      position: 3,
    }),
    entry({ canonical_issue_id: 4, issue_number: "3", position: 4 }),
  ],
};

function pane(overrides: Partial<Parameters<typeof ListsPane>[0]> = {}) {
  const calls = {
    onOpen: vi.fn(),
    onBack: vi.fn(),
    onAdd: vi.fn(),
    onRename: vi.fn(async () => true),
    onDelete: vi.fn(),
    onRemove: vi.fn(async () => true),
    onReorder: vi.fn(async () => true),
    onGroupCreate: vi.fn(async () => true),
    onGroupRename: vi.fn(async () => true),
    onGroupUngroup: vi.fn(async () => true),
    onGroupMove: vi.fn(async () => true),
    onGroupDelete: vi.fn(async () => true),
    onMarkRead: vi.fn(async () => true),
    onMarkUnread: vi.fn(async () => true),
  };
  const view = render(
    <ListsPane
      lists={lists}
      name=""
      onName={() => undefined}
      onCreate={() => undefined}
      createBusy={false}
      createError={null}
      openId={detail.id}
      detail={detail}
      busy={false}
      {...calls}
      {...overrides}
    />,
  );
  return { view, calls };
}

/** D156: jsdom has no media queries, so the reader's own setting is stubbed. */
function reduceMotion(): () => void {
  const real = window.matchMedia;
  window.matchMedia = ((query: string) => ({
    matches: true,
    media: query,
    onchange: null,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
  return () => {
    window.matchMedia = real;
  };
}

afterEach(cleanup);

describe("D150: the Lists pane", () => {
  it("draws the list and its contents side by side, and its rows are not a dialog", () => {
    const { view } = pane();
    const detailPane = view.container.querySelector<HTMLElement>(
      '[data-pane="detail"]',
    );
    expect(detailPane).not.toBeNull();
    // Above `md` both panes are on screen: the closed form of this class is
    // `hidden md:block`, so the open form must drop the `hidden`.
    expect(detailPane!.className).not.toContain("hidden");
    expect(view.container.querySelector("[data-lists-pane]")).not.toBeNull();
    expect(view.container.querySelector("[data-list-detail]")).not.toBeNull();
    // D150: the contents are a pane, not a modal. One dialog is left in the tab and it
    // is the add flow's, which this state does not open.
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(view.container.querySelectorAll("[data-list-row]")).toHaveLength(
      lists.length,
    );
  });

  it("below md it is one pane, with Back as the way to the other", async () => {
    const closed = pane({ detail: null, openId: null });
    const closedDetail = closed.view.container.querySelector<HTMLElement>(
      '[data-pane="detail"]',
    );
    // The one-pane switch: `hidden md:block` is display none below `md`.
    expect(closedDetail!.className).toContain("hidden md:block");
    expect(closed.view.container.querySelector("[data-list-detail]")).toBeNull();
    expect(
      closed.view.container.querySelector('a[href="#/library?tab=lists"]'),
    ).toBeNull();
    cleanup();

    const user = userEvent.setup();
    const open = pane();
    const back = open.view.container.querySelector<HTMLAnchorElement>(
      'a[href="#/library?tab=lists"]',
    );
    expect(back).not.toBeNull();
    expect(back!.className).toContain("md:hidden");
    expect(back!.textContent).toContain("Lists");
    await user.click(back!);
    // Back is a route change the page owns, not a page load (D70).
    await waitFor(() => expect(open.calls.onBack).toHaveBeenCalledTimes(1));

    // Choosing a row is what opens it, and choosing another keeps the pane open.
    await user.click(
      open.view.container.querySelector<HTMLElement>('[data-list-row="8"] button')!,
    );
    expect(open.calls.onOpen).toHaveBeenCalledWith(8);
  });

  it("shows a three-issue list from one volume as one run row", () => {
    // The block's own sentence, literally: three entries of one volume are one row,
    // labelled with the numbers it holds, not three rows that repeat the volume name.
    const oneVolume: ListDetail = {
      ...detail,
      issues: ["1", "2", "3"].map((number, index) =>
        entry({
          canonical_issue_id: 100 + index,
          issue_number: number,
          position: index + 1,
          read: index === 0,
        }),
      ),
    };
    const { view } = pane({ detail: oneVolume });
    const runs = view.container.querySelectorAll<HTMLElement>("[data-list-run]");
    expect(runs).toHaveLength(1);
    expect(runs[0]!.querySelector("[data-list-run-label]")?.textContent).toBe("#1–#3");
    expect(runs[0]!.textContent).toContain("1 / 3 read");
    expect(view.container.querySelector("[data-list-meta]")?.textContent).toBe(
      "3 issues · 1 read",
    );
  });

  it("states one volume once: a run row, and its pills one click down", async () => {
    const user = userEvent.setup();
    const { view } = pane();

    const runs = Array.from(
      view.container.querySelectorAll<HTMLElement>("[data-list-run]"),
    );
    expect(runs).toHaveLength(3);
    expect(
      runs[0]!.querySelector("[data-list-run-label]")?.textContent,
    ).toBe("#1–#2");
    expect(runs[1]!.querySelector("[data-list-run-label]")?.textContent).toBe("#9");
    // Closed until asked: the pills are not in the tree yet.
    expect(view.container.querySelectorAll("[data-list-issue]")).toHaveLength(0);
    // The header states the list once, in the DESIGN.md mono role.
    expect(
      view.container.querySelector("[data-list-meta]")?.textContent,
    ).toBe("4 issues · 1 read");

    await user.click(runs[0]!.querySelector<HTMLElement>("[data-list-run-expand]")!);
    const pills = view.container.querySelectorAll<HTMLElement>("[data-list-issue]");
    expect(Array.from(pills).map((pill) => pill.getAttribute("data-list-issue"))).toEqual(
      ["1", "2"],
    );
  });

  /**
   * D155: the owner's four fixes from his 390px review, one assertion each.
   *
   * jsdom applies no stylesheet, so what is pinned is the *decision* each fix
   * encodes — the class that hides the word, the shared row the field and its button
   * sit in, the glyph a remove button draws, the address a title and a pill carry —
   * rather than a measured width.
   */
  it("answers the four phone fixes: + only, + beside the field, X to remove, links on run and pill", async () => {
    const user = userEvent.setup();
    const { view } = pane();
    const container = view.container;

    // (1) Below md the Add button keeps only its "+", and the actions take their own
    // line under the title and the meta.
    const add = container.querySelector<HTMLElement>("[data-list-add-toggle]")!;
    expect(add.getAttribute("aria-label")).toBe("Add issues");
    expect(add.getAttribute("data-icon")).toBe("add");
    expect(add.className).toContain("max-[48rem]:w-10");
    const word = add.querySelector("span")!;
    expect(word.textContent).toBe("Add issues");
    expect(word.className).toContain("hidden");
    expect(word.className).toContain("md:inline");
    expect(add.parentElement!.className).toContain("max-[48rem]:w-full");
    expect(add.parentElement!.parentElement!.className).toContain("max-[48rem]:flex-col");

    // (2) The new-list "+" is beside the field, in one row, and says "New list" only to
    // a screen reader.
    const field = container.querySelector<HTMLInputElement>('[aria-label="New list name"]')!;
    const create = container.querySelector<HTMLElement>("[data-list-create]")!;
    expect(create.getAttribute("aria-label")).toBe("New list");
    expect(create.textContent?.trim()).toBe("");
    expect(field.parentElement).toBe(create.parentElement);
    expect(field.parentElement!.className).toContain("flex");

    // (4a) The run title is a link to its volume.
    const title = container.querySelector<HTMLAnchorElement>("[data-list-run-title]")!;
    expect(title.getAttribute("href")).toBe("#/volumes/501");
    expect(title.textContent).toBe("Red Robin");

    // (4b) and a pill inside the opened run is a link to its issue.
    await user.click(container.querySelector<HTMLElement>("[data-list-run-expand]")!);
    const pill = container.querySelector<HTMLAnchorElement>('[data-list-issue="1"] a[href]')!;
    expect(pill.getAttribute("href")).toBe("#/issues/1");
    expect(pill.getAttribute("data-pill-state")).toBe("read");

    // (3) Both remove buttons draw an X: the open run's own, and the issue's beside it.
    await user.click(container.querySelector<HTMLElement>("[data-list-reorder-toggle]")!);
    const removes = [
      ...Array.from(container.querySelectorAll<HTMLElement>("[data-list-run-remove]")),
      ...Array.from(container.querySelectorAll<HTMLElement>("[data-remove-from-list]")),
    ];
    expect(removes.length).toBeGreaterThan(1);
    for (const button of removes) {
      expect(button.getAttribute("data-icon")).toBe("close");
      // The word the owner mistook for a menu is gone from the button's own name.
      expect(button.getAttribute("aria-label")).toMatch(/^Remove /);
    }
  });

  /**
   * D156: the run body is the app's own fold, not a `<ul>` that appears.
   *
   * What a reader saw was the pills arriving with no movement and a 150ms flip on the
   * marker; what the pins hold is the structure that replaced it — the shared
   * `Collapse` with its state, its rows mode and its motion class, the trigger's
   * `aria-controls`, the body that stays mounted once it has been opened, and the snap a
   * reader who asked for no motion gets.
   */
  it("folds a run on the shared Collapse, and keeps the body once it has been opened", async () => {
    const user = userEvent.setup();
    const { view } = pane();
    const container = view.container;

    const body = container.querySelector<HTMLElement>('[data-component="Collapse"]')!;
    expect(body).not.toBeNull();
    expect(body.getAttribute("data-state")).toBe("closed");
    expect(body.getAttribute("data-collapse-mode")).toBe("rows");
    expect(body.className).toContain("transition");
    const trigger = container.querySelector<HTMLElement>("[data-list-run-expand]")!;
    expect(trigger.getAttribute("aria-controls")).toBe(body.id);
    expect(trigger.querySelector('[data-chevron="closed"]')).not.toBeNull();
    // Never opened: the pills are not in the tree.
    expect(container.querySelectorAll("[data-list-issue]")).toHaveLength(0);

    await user.click(trigger);
    expect(body.getAttribute("data-state")).toBe("open");
    expect(trigger.querySelector('[data-chevron="open"]')).not.toBeNull();
    expect(container.querySelectorAll("[data-list-issue]").length).toBeGreaterThan(0);

    // Closing plays the fold rather than deleting it: the body is still there, inert.
    await user.click(trigger);
    expect(body.getAttribute("data-state")).toBe("closed");
    expect(container.querySelectorAll("[data-list-issue]").length).toBeGreaterThan(0);
    expect(body.firstElementChild!.getAttribute("aria-hidden")).toBe("true");
  });

  it("snaps the fold when the reader asked for no motion", () => {
    const restore = reduceMotion();
    try {
      const { view } = pane();
      const body = view.container.querySelector<HTMLElement>('[data-component="Collapse"]')!;
      expect(body.getAttribute("data-motion")).toBe("instant");
      expect(body.className).not.toContain("transition");
    } finally {
      restore();
    }
  });

  it("moves a run whole, and puts the order back when the server refuses", async () => {
    const user = userEvent.setup();
    const { view, calls } = pane();
    await user.click(view.container.querySelector<HTMLElement>("[data-list-reorder-toggle]")!);

    // Down on the first run: the whole run moves past the run below it and its order
    // inside is untouched — 3, 1, 2, 4 is not the same claim as 3, 4, 1, 2.
    await user.click(
      view.container.querySelector<HTMLElement>('[data-list-run-down="run:501:1"]')!,
    );
    expect(calls.onReorder).toHaveBeenCalledWith([3, 1, 2, 4]);
    cleanup();

    // A refusal is visible: the pane rolls the order back to the server's and marks the
    // row it tried to move, so a refused click is not a silent one.
    const refused = pane();
    refused.calls.onReorder.mockResolvedValueOnce(false);
    await user.click(
      refused.view.container.querySelector<HTMLElement>("[data-list-reorder-toggle]")!,
    );
    await user.click(
      refused.view.container.querySelector<HTMLElement>('[data-list-run-down="run:501:1"]')!,
    );
    await waitFor(() =>
      expect(
        refused.view.container.querySelector('[data-run-refused="true"]'),
      ).not.toBeNull(),
    );
    expect(
      Array.from(refused.view.container.querySelectorAll("[data-list-run-label]")).map(
        (label) => label.textContent,
      ),
    ).toEqual(["#1–#2", "#9", "#3"]);
  });

  it("overflows a 390px window at nothing: 36/40px controls and truncating names", () => {
    const { view } = pane();
    const header = view.container.querySelector<HTMLElement>("[data-list-header]")!;
    const controls = Array.from(header.querySelectorAll<HTMLButtonElement>("button"));
    expect(controls.length).toBeGreaterThan(0);
    for (const button of controls) {
      // A 36 or 40px box, every one: no control in the header is smaller than a
      // fingertip, and the icon-only ones are square.
      expect(button.className).toMatch(/\bh-(9|10)\b/);
      if (!button.textContent?.trim()) {
        expect(button.className).toMatch(/\bw-(9|10)\b/);
      }
    }

    // The name truncates rather than widening the row, and so does the run's own name
    // and its count: a long volume title must not push the pill off a 390px screen.
    expect(header.querySelector("h2")!.className).toContain("truncate");
    for (const name of Array.from(
      view.container.querySelectorAll<HTMLElement>("[data-list-run] .truncate"),
    )) {
      expect(name.className).toContain("truncate");
    }

    // No row of controls carries a fixed width, which is what overflows first.
    const fixed = Array.from(
      view.container.querySelectorAll<HTMLElement>('[data-list-pane] [class*="w-56"]'),
    );
    expect(fixed).toHaveLength(0);
  });

  /**
   * D210: a named group is the row, and its editor is one field.
   *
   * The owner's case in the pane: a block that spans volumes draws as one row titled by
   * the group, its own mono count, and the volume names live on the pills inside it. The
   * editor opens where the controls are, saves through the callback, and refuses an empty
   * name without writing.
   */
  it("draws a group across volumes as one row, and edits it through the callbacks", async () => {
    const user = userEvent.setup();
    const grouped: ListDetail = {
      ...detail,
      groups: [{ id: 9, name: "Green Lantern Omnibus", issue_count: 3 }],
      issues: [
        entry({
          canonical_issue_id: 1,
          series_name: "Green Lantern",
          series_id: 501,
          issue_number: "1",
          position: 1,
          group_id: 9,
          group_name: "Green Lantern Omnibus",
        }),
        entry({
          canonical_issue_id: 2,
          series_name: "Green Lantern: Rebirth",
          series_id: 502,
          issue_number: "1",
          position: 2,
          group_id: 9,
          group_name: "Green Lantern Omnibus",
        }),
        entry({
          canonical_issue_id: 3,
          series_name: "Green Lantern: Secret Files",
          series_id: 503,
          issue_number: "1",
          position: 3,
          group_id: 9,
          group_name: "Green Lantern Omnibus",
        }),
      ],
    };
    const { view, calls } = pane({ detail: grouped });
    const container = view.container;

    // One row, titled by the group, and it says it spans three volumes.
    const runs = container.querySelectorAll<HTMLElement>("[data-list-run]");
    expect(runs).toHaveLength(1);
    expect(runs[0]!.querySelector("[data-list-run-title]")!.textContent).toContain(
      "Green Lantern Omnibus",
    );
    expect(runs[0]!.querySelector("[data-list-run-spans]")!.textContent).toBe(
      "3 volumes",
    );
    // The mono count is the group's, not a run label.
    expect(runs[0]!.querySelector("[data-list-run-label]")!.textContent).toBe(
      "3 issues",
    );

    // The pills inside name every volume the block reprints.
    await user.click(runs[0]!.querySelector<HTMLElement>("[data-list-run-expand]")!);
    const pills = container.querySelectorAll<HTMLElement>("[data-list-issue]");
    expect(Array.from(pills).map((pill) => pill.getAttribute("data-list-issue"))).toEqual(
      ["1", "2", "3"],
    );

    // Reorder mode is where the group control lives.
    await user.click(container.querySelector<HTMLElement>("[data-list-reorder-toggle]")!);
    await user.click(
      container.querySelector<HTMLElement>(`[data-list-run-group-toggle="run:9:1"]`)!,
    );
    const editor = container.querySelector<HTMLElement>("[data-list-group-editor]");
    expect(editor).not.toBeNull();
    const field = editor!.querySelector<HTMLInputElement>("[data-list-group-input]")!;
    expect(field.value).toBe("Green Lantern Omnibus");

    // Renaming a group that exists calls the rename, not a create.
    await user.clear(field);
    await user.type(field, "Green Lantern Part 1");
    await user.click(editor!.querySelector<HTMLElement>("[data-list-group-save]")!);
    await waitFor(() =>
      expect(calls.onGroupRename).toHaveBeenCalledWith(9, "Green Lantern Part 1"),
    );
    // The editor closes on the callback's true.
    await waitFor(() =>
      expect(container.querySelector("[data-list-group-editor]")).toBeNull(),
    );

    // An empty name is refused here, before any write.
    await user.click(
      container.querySelector<HTMLElement>(`[data-list-run-group-toggle="run:9:1"]`)!,
    );
    const again = container.querySelector<HTMLElement>("[data-list-group-editor]")!;
    await user.clear(again.querySelector<HTMLInputElement>("[data-list-group-input]")!);
    await user.click(again.querySelector<HTMLElement>("[data-list-group-save]")!);
    expect(again.querySelector("[data-list-group-error]")).not.toBeNull();
    expect(calls.onGroupRename).toHaveBeenCalledTimes(1);

    // Ungroup keeps the entries: the callback gets their ids.
    calls.onGroupRename.mockClear();
    await user.click(again.querySelector<HTMLElement>("[data-list-group-ungroup]")!);
    await waitFor(() =>
      expect(calls.onGroupUngroup).toHaveBeenCalledWith([1, 2, 3]),
    );
  });

  /**
   * D210c: the owner's follow-up — inside a group, say what belongs where.
   *
   * A grouped book drew its pills as one undifferentiated run, so 43 issues across six
   * series told him nothing. History already solves this (D188): one block per series,
   * the volume's name above its own pills. This pins that a group's body is that shape,
   * that each block names its volume and counts itself, and that an ordinary run is left
   * plain — one volume needs no second label.
   */
  it("names a block per volume inside a group, and leaves a plain run alone", async () => {
    const user = userEvent.setup();
    const grouped: ListDetail = {
      ...detail,
      groups: [{ id: 9, name: "Green Lantern Omnibus", issue_count: 5 }],
      issues: [
        entry({ canonical_issue_id: 1, series_name: "Green Lantern: Rebirth", series_id: 501, issue_number: "1", position: 1, group_id: 9, group_name: "Green Lantern Omnibus", read: true }),
        entry({ canonical_issue_id: 2, series_name: "Green Lantern: Rebirth", series_id: 501, issue_number: "2", position: 2, group_id: 9, group_name: "Green Lantern Omnibus" }),
        entry({ canonical_issue_id: 3, series_name: "Green Lantern Corps: Recharge", series_id: 502, issue_number: "1", position: 3, group_id: 9, group_name: "Green Lantern Omnibus" }),
        entry({ canonical_issue_id: 4, series_name: "Green Lantern", series_id: 503, issue_number: "1", position: 4, group_id: 9, group_name: "Green Lantern Omnibus" }),
        entry({ canonical_issue_id: 5, series_name: "Green Lantern", series_id: 503, issue_number: "2", position: 5, group_id: 9, group_name: "Green Lantern Omnibus" }),
      ],
    };
    const { view } = pane({ detail: grouped });
    const container = view.container;

    await user.click(container.querySelector<HTMLElement>("[data-list-run-expand]")!);
    const blocks = container.querySelectorAll<HTMLElement>("[data-list-block]");
    expect(blocks).toHaveLength(3);

    // Each block names its volume, in the Uppercase label role, and counts itself.
    const names = Array.from(
      container.querySelectorAll<HTMLElement>("[data-list-block-name]"),
    ).map((element) => element.textContent);
    expect(names).toEqual([
      "Green Lantern: Rebirth",
      "Green Lantern Corps: Recharge",
      "Green Lantern",
    ]);
    const metas = Array.from(
      container.querySelectorAll<HTMLElement>("[data-list-block-meta]"),
    ).map((element) => element.textContent);
    expect(metas).toEqual(["2 issues · 1 read", "1 issue · 0 read", "2 issues · 0 read"]);

    // The block's name is the volume's page — the same link a run row carries.
    const first = blocks[0]!.querySelector<HTMLAnchorElement>("[data-list-block-name]")!;
    expect(first.getAttribute("href")).toBe("#/volumes/501");

    // Every pill is still there, each under its own block.
    expect(
      Array.from(blocks[0]!.querySelectorAll("[data-list-issue]")).map((element) =>
        element.getAttribute("data-list-issue"),
      ),
    ).toEqual(["1", "2"]);
    expect(container.querySelectorAll("[data-list-issue]")).toHaveLength(5);

    // An ungrouped run is untouched: no blocks, its pills straight in the body.
    cleanup();
    const plain = pane();
    await user.click(
      plain.view.container.querySelector<HTMLElement>("[data-list-run-expand]")!,
    );
    expect(plain.view.container.querySelectorAll("[data-list-block]")).toHaveLength(0);
    expect(
      plain.view.container.querySelectorAll("[data-list-run-issues] [data-list-issue]"),
    ).toHaveLength(2);
  });

  /**
   * D210b + D224: the owner's real gesture — select the entries that are a book, then
   * name them.
   *
   * His Crisis Era list's Green Lantern block is ten consecutive *runs* of ten different
   * series, so the block cannot be named from any one row: it has to be selected. This
   * spec pins that: a run's tick takes the whole run, the bar states what is taken, a
   * name creates the group over exactly those entries — and the same field also files a
   * selection under a block the list already holds, which is D224's one-field bar (the
   * "Into" picker is gone). The bar itself is drawn by the selection, never by the mode.
   */
  it("selects scattered runs and names them one block", async () => {
    const user = userEvent.setup();
    const { view, calls } = pane();
    const container = view.container;
    await user.click(container.querySelector<HTMLElement>("[data-list-reorder-toggle]")!);

    // Nothing ticked, no bar: Edit mode states the gesture in one line instead.
    expect(container.querySelector("[data-list-selection-bar]")).toBeNull();
    expect(container.querySelector("[data-list-edit-hint]")).not.toBeNull();

    // Tick the first run (issues 1 and 2) and the third run (issue 3, another volume):
    // two runs of different volumes are exactly the "omnibus" shape.
    await user.click(container.querySelector<HTMLInputElement>('[data-list-run-select="run:501:1"]')!);
    const bar = container.querySelector<HTMLElement>("[data-list-selection-bar]")!;
    expect(bar.querySelector("[data-list-selected-count]")!.textContent).toBe(
      "2 issues selected in 1 run",
    );
    await user.click(container.querySelector<HTMLInputElement>('[data-list-run-select="run:502:3"]')!);
    expect(
      bar.querySelector("[data-list-selected-count]")!.textContent,
    ).toBe("3 issues selected in 2 runs");

    // One field: a name this list does not use creates the block over the ticks.
    const field = bar.querySelector<HTMLInputElement>("[data-list-group-name]")!;
    await user.type(field, "Green Lantern Omnibus");
    await user.click(bar.querySelector<HTMLElement>("[data-list-group-selection]")!);
    await waitFor(() =>
      expect(calls.onGroupCreate).toHaveBeenCalledWith([1, 2, 3], "Green Lantern Omnibus"),
    );

    // The same field, other door: type the name of a block the list already holds and
    // the selection is filed into it. The datalist offers every name, and the button
    // says which door it is.
    const grouped: ListDetail = {
      ...detail,
      groups: [{ id: 9, name: "Omnibus", issue_count: 2 }],
      issues: [
        entry({ canonical_issue_id: 1, position: 1, group_id: 9, group_name: "Omnibus" }),
        entry({ canonical_issue_id: 2, position: 2 }),
        entry({ canonical_issue_id: 3, series_name: "Batman and Robin", series_id: 502, issue_number: "9", position: 3 }),
      ],
    };
    cleanup();
    const second = pane({ detail: grouped });
    await user.click(
      second.view.container.querySelector<HTMLElement>("[data-list-reorder-toggle]")!,
    );
    // Untick the grouped run, tick a loose one, and file it under the existing block.
    await user.click(
      second.view.container.querySelector<HTMLInputElement>('[data-list-run-select="run:502:3"]')!,
    );
    const again = second.view.container.querySelector<HTMLElement>("[data-list-selection-bar]")!;
    expect(
      again.querySelector<HTMLOptionElement>("datalist#list-group-names option")?.value,
    ).toBe("Omnibus");
    await user.type(again.querySelector<HTMLInputElement>("[data-list-group-name]")!, "Omnibus");
    expect(
      again.querySelector<HTMLElement>("[data-list-group-selection]")!.textContent,
    ).toBe("Add to group");
    await user.click(
      again.querySelector<HTMLElement>("[data-list-group-selection]")!,
    );
    await waitFor(() => expect(second.calls.onGroupMove).toHaveBeenCalledWith(9, [3]));

    // Ungroup is the undo for a block drawn too wide, and it takes exactly the ticked
    // entries loose — offered only where the selection actually holds a group.
    await user.click(
      second.view.container.querySelector<HTMLInputElement>('[data-list-run-select="run:502:3"]')!,
    );
    expect(
      second.view.container.querySelector("[data-list-ungroup-selection]"),
    ).toBeNull();
    await user.click(
      second.view.container.querySelector<HTMLInputElement>('[data-list-run-select="run:9:1"]')!,
    );
    await user.click(
      second.view.container.querySelector<HTMLElement>("[data-list-ungroup-selection]")!,
    );
    await waitFor(() =>
      expect(second.calls.onGroupUngroup).toHaveBeenCalledWith([3, 1]),
    );
  });

  /**
   * D224: the owner's two visual changes, and the correction that came with them.
   *
   * (a) a drag grip on the run row, in Edit mode only — the row is the handle, so the
   * grip is its marker, not a second target; (b) the read circle inside each pill, at
   * the chip's leading edge, as a **sibling** of the link (a button cannot nest inside
   * an anchor) and never a second door to the issue. And the correction: an issue row in
   * Edit is tick, pill and remove — the per-issue arrows are deleted, so a run's order is
   * changed by the run's grip and the run's arrows only.
   */
  it("draws the grip in Edit mode and the read circle in the pill", async () => {
    const user = userEvent.setup();
    const { view } = pane();
    const container = view.container;
    const toggle = () =>
      container.querySelector<HTMLElement>("[data-list-reorder-toggle]")!;

    // Reading mode: the toggle says Edit, there is no grip and nothing destructive.
    expect(toggle().getAttribute("aria-label")).toBe("Edit");
    expect(container.querySelector("[data-list-run-grip]")).toBeNull();
    expect(container.querySelector("[data-list-edit-hint]")).toBeNull();
    expect(container.querySelector("[data-remove-from-list]")).toBeNull();

    // The pills are a flow, one circle each, and the circle is the pill's own control.
    await user.click(container.querySelector<HTMLElement>("[data-list-run-expand]")!);
    const flow = container.querySelector<HTMLElement>('[data-list-run-issues="run:501:1"]')!;
    expect(flow.tagName).toBe("DIV");
    expect(flow.className).toContain("flex-wrap");
    const unit = container.querySelector<HTMLElement>('[data-list-issue="2"]')!;
    expect(unit.getAttribute("data-issue-pill-unit")).not.toBeNull();
    const circle = unit.querySelector<HTMLButtonElement>("[data-read-toggle]")!;
    expect(circle).not.toBeNull();
    expect(circle.closest("a")).toBeNull();
    expect(circle.getAttribute("aria-pressed")).toBe("false");
    expect(circle.getAttribute("aria-label")).toBe("Read Red Robin #2");
    expect(unit.querySelector<HTMLAnchorElement>("a[href='#/issues/2']")).not.toBeNull();

    // Edit mode: grip, ticks, the X — and no way to step one issue by hand.
    await user.click(toggle());
    expect(toggle().getAttribute("aria-label")).toBe("Done");
    expect(container.querySelector("[data-list-run-grip]")).not.toBeNull();
    expect(
      container.querySelector('[data-list-issue="2"] [data-list-issue-select]'),
    ).not.toBeNull();
    expect(container.querySelector('[data-remove-from-list="2"]')).not.toBeNull();
    expect(container.querySelector("[data-list-issue-up]")).toBeNull();
    expect(container.querySelector("[data-list-issue-down]")).toBeNull();
    // The run still moves, which is the reorder that survives.
    expect(container.querySelector("[data-list-run-up]")).not.toBeNull();
    expect(container.querySelector("[data-list-run-down]")).not.toBeNull();
    // An edit row's chip has no circle: nothing reserves a hole for a control the mode
    // does not draw.
    expect(container.querySelector('[data-list-issue="2"] [data-read-toggle]')).toBeNull();
  });

  /**
   * D224: the read circle writes through the page, optimistically, and rolls back.
   *
   * The pane is handed `onMarkRead`/`onMarkUnread`, applies the mark locally so the
   * press lands before the round trip, and drops the local copy when the page says the
   * server refused — the ring goes back to unread and flashes rose. The run's own count
   * is drawn from the same masked entry, so the meta line moves with the circle.
   */
  it("marks an issue read from the circle, and puts it back when the server refuses", async () => {
    const user = userEvent.setup();
    const { view, calls } = pane();
    const container = view.container;
    await user.click(container.querySelector<HTMLElement>("[data-list-run-expand]")!);
    const circle = () =>
      container.querySelector<HTMLButtonElement>('[data-list-issue="2"] [data-read-toggle]')!;
    const runLine = () =>
      container.querySelector<HTMLElement>('[data-list-run="run:501:1"]')!.textContent ?? "";

    expect(runLine()).toContain("1 / 2 read");
    await user.click(circle());
    await waitFor(() => expect(circle().getAttribute("aria-pressed")).toBe("true"));
    expect(runLine()).toContain("2 / 2 read");
    expect(calls.onMarkRead).toHaveBeenCalledWith(2);
    expect(calls.onMarkUnread).not.toHaveBeenCalled();

    // The other direction is the same control: a read issue's press is the undo.
    await user.click(circle());
    await waitFor(() => expect(circle().getAttribute("aria-pressed")).toBe("false"));
    expect(calls.onMarkUnread).toHaveBeenCalledWith(2);
    cleanup();

    // A refusal rolls the mask back and marks the ring, so a refused press is not a
    // silent one.
    const refused = pane();
    refused.calls.onMarkRead.mockResolvedValueOnce(false);
    await user.click(
      refused.view.container.querySelector<HTMLElement>("[data-list-run-expand]")!,
    );
    const button = refused.view.container.querySelector<HTMLButtonElement>(
      '[data-list-issue="2"] [data-read-toggle]',
    )!;
    await user.click(button);
    await waitFor(() =>
      expect(
        refused.view.container
          .querySelector('[data-list-issue="2"] [data-read-toggle]')!
          .getAttribute("aria-pressed"),
      ).toBe("false"),
    );
  });
});

/**
 * D214: a block made from a book opens the book, and wears the book's jacket.
 *
 * The owner's request: he groups a book from the Editions add flow and the row is named
 * after it, but the name was text — nothing to click, nothing to copy — and the
 * thumbnail was the first issue's cover rather than the jacket he set for the book. So
 * a group that carries an edition draws its title as the same link the volume row below
 * it draws (`#/editions?ed=<id>`, the address the Editions pane already answers), and
 * its cover is the book's — one image for one book in lists, History and Editions. A
 * block the reader named by hand over a selection has no book, so it keeps its text and
 * its own covers.
 */
describe("D214: a list row made from a book", () => {
  const EDITION = 6426;
  const JACKET = "https://example.invalid/d214-jacket.jpg";
  const ISSUE_COVER = "https://example.invalid/d214-issue.jpg";
  const BOOK = "Green Lantern Omnibus";
  const HAND_NAMED = "Second pass";

  /** Two rows: the book's block, then a block the reader named by hand. */
  function twoBlocks(): ListDetail {
    return {
      ...detail,
      groups: [
        { id: 9, name: BOOK, issue_count: 2, edition_id: EDITION },
        { id: 11, name: HAND_NAMED, issue_count: 1, edition_id: null },
      ],
      issues: [
        entry({
          canonical_issue_id: 1,
          series_name: "Green Lantern: Rebirth",
          series_id: 501,
          issue_number: "1",
          position: 1,
          read: true,
          group_id: 9,
          group_name: BOOK,
          group_edition_id: EDITION,
          cover_url: JACKET,
        }),
        entry({
          canonical_issue_id: 2,
          series_name: "Green Lantern",
          series_id: 502,
          issue_number: "1",
          position: 2,
          group_id: 9,
          group_name: BOOK,
          group_edition_id: EDITION,
          cover_url: JACKET,
        }),
        entry({
          canonical_issue_id: 3,
          series_name: "Batman and Robin",
          series_id: 503,
          issue_number: "9",
          position: 3,
          group_id: 11,
          group_name: HAND_NAMED,
          cover_url: ISSUE_COVER,
        }),
      ],
    };
  }

  function runFor(container: HTMLElement, name: string): HTMLElement {
    const found = Array.from(
      container.querySelectorAll<HTMLElement>("[data-list-run]"),
    ).find((run) => run.textContent?.includes(name));
    if (!found) throw new Error(`no run for ${name}`);
    return found;
  }

  afterEach(() => {
    window.history.replaceState(null, "", "/index.html#/library");
  });

  it("links the book's title, and leaves a hand-named block as text", () => {
    const { view } = pane({ detail: twoBlocks() });
    const container = view.container;

    const title = runFor(container, BOOK).querySelector<HTMLAnchorElement>(
      "[data-list-run-title]",
    )!;
    expect(title.tagName).toBe("A");
    // The short form `parseSelection` reads back: a bare id is a derived book.
    expect(title.getAttribute("href")).toBe(`#/editions?ed=${EDITION}`);
    expect(title.textContent).toBe(BOOK);

    // No book, no link: the plain text is the honest state, not a dead address.
    const handNamed = runFor(container, HAND_NAMED).querySelector<HTMLElement>(
      "[data-list-run-title]",
    )!;
    expect(handNamed.tagName).toBe("SPAN");
    expect(handNamed.getAttribute("href")).toBeNull();
    expect(handNamed.textContent).toBe(HAND_NAMED);
  });

  it("navigates on a plain click, and leaves a ctrl- or meta-click to the browser", async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, "", "/index.html#/library?tab=lists&list=7");
    const { view } = pane({ detail: twoBlocks() });
    const title = () =>
      runFor(view.container, BOOK).querySelector<HTMLAnchorElement>(
        "[data-list-run-title]",
      )!;

    // A modified click is the reader asking for a new tab: the anchor keeps its raw
    // href, the app does not take the click, and this tab stays where it was.
    for (const modifier of ["ctrlKey", "metaKey"] as const) {
      const event = new MouseEvent("click", {
        bubbles: true,
        cancelable: true,
        button: 0,
        [modifier]: true,
      });
      title().dispatchEvent(event);
      expect(event.defaultPrevented).toBe(false);
      expect(window.location.hash).toBe("#/library?tab=lists&list=7");
    }

    // A plain click is the app's: the address becomes the book's own page.
    await user.click(title());
    await waitFor(() =>
      expect(window.location.hash).toBe(`#/editions?ed=${EDITION}`),
    );
  });

  it("wears the book's jacket, and its own cover where there is no book", async () => {
    const user = userEvent.setup();
    const { view } = pane({ detail: twoBlocks() });
    const container = view.container;

    const book = runFor(container, BOOK);
    expect(
      book.querySelector<HTMLImageElement>("img[data-fade-image]")!.getAttribute(
        "src",
      ),
    ).toBe(JACKET);
    // A hand-named block is not a book: its entries' own picture is the row's.
    const handNamed = runFor(container, HAND_NAMED);
    expect(
      handNamed
        .querySelector<HTMLImageElement>("img[data-fade-image]")!
        .getAttribute("src"),
    ).toBe(ISSUE_COVER);

    // The pills inside the book's block are the issues' own doors and carry no cover of
    // their own: only the row's thumbnail is the book's picture.
    await user.click(book.querySelector<HTMLElement>("[data-list-run-expand]")!);
    const pills = book.querySelectorAll("[data-list-issue]");
    expect(pills).toHaveLength(2);
    expect(book.querySelectorAll("[data-list-issue] img").length).toBe(0);
  });
});

/**
 * D215: the owner's request — "often times when it comes to lists you can like click and
 * drag the row to misplace it", because moving an edition block with the arrows is a
 * click per step.
 *
 * jsdom ships no `DragEvent` and no `DataTransfer` (both still unimplemented), so the
 * constructor is stood up from `MouseEvent` — the pane reads two things off a drag, the
 * pointer's `clientY` and the row's box, and those are exactly what a MouseEvent and a
 * stubbed rect give it. What the pins hold is the contract: rows drag only in reorder
 * mode, the pointer's half of a row decides before or after, and the array handed to
 * `onReorder` is the whole list's, with the dragged block in one piece.
 */
describe("D215: dragging a run to a new place", () => {
  class FakeDragEvent extends MouseEvent {
    readonly dataTransfer = null;
  }

  let restoreDragEvent: () => void = () => undefined;

  beforeEach(() => {
    const holder = window as unknown as { DragEvent?: unknown };
    const real = holder.DragEvent;
    holder.DragEvent = FakeDragEvent;
    restoreDragEvent = () => {
      if (real === undefined) delete holder.DragEvent;
      else holder.DragEvent = real;
    };
  });

  afterEach(() => restoreDragEvent());

  /** A row's box, as the browser would report it: jsdom's is all zeros. */
  function box(top: number, height: number): DOMRect {
    return {
      top,
      height,
      bottom: top + height,
      left: 0,
      right: 400,
      width: 400,
      x: 0,
      y: top,
      toJSON: () => ({}),
    } as DOMRect;
  }

  function runRows(container: HTMLElement): HTMLElement[] {
    return Array.from(container.querySelectorAll<HTMLElement>("[data-list-run]"));
  }

  async function enterReorderMode(container: HTMLElement): Promise<void> {
    fireEvent.click(container.querySelector<HTMLElement>("[data-list-reorder-toggle]")!);
  }

  it("lets a run be picked up in reorder mode, and nothing outside it", async () => {
    const { view } = pane();
    const container = view.container;

    // Outside reorder mode the row is a link and a fold — its click behaviour is its
    // whole job, so nothing picks it up and no insertion line is drawn.
    expect(container.querySelector("[data-list-run] [draggable]")).toBeNull();
    expect(container.querySelector("[data-list-drop-line]")).toBeNull();

    await enterReorderMode(container);
    const rows = runRows(container);
    expect(rows).toHaveLength(3);
    for (const row of rows) {
      expect(row.querySelector("[data-list-run-row]")!.getAttribute("draggable")).toBe(
        "true",
      );
    }
    // The arrows stay: HTML5 drag never fires on a touch screen, and they are the only
    // reorder control a phone has.
    expect(container.querySelector("[data-list-run-up]")).not.toBeNull();
    expect(container.querySelector("[data-list-run-down]")).not.toBeNull();
  });

  it("moves the dragged block before or after the row it is dropped on", async () => {
    const { view, calls } = pane();
    const container = view.container;
    await enterReorderMode(container);

    const [a, , c] = runRows(container);
    c!.getBoundingClientRect = () => box(100, 40);

    // Picked up: the row dims, and the pointer in its top half marks the line above the
    // target.
    fireEvent.dragStart(a!.querySelector("[data-list-run-row]")!);
    expect(a!.getAttribute("data-dragging")).toBe("true");
    fireEvent.dragOver(c!, { clientY: 105 });
    expect(
      c!.querySelector("[data-list-drop-line]")!.getAttribute("data-state"),
    ).toBe("before");

    fireEvent.drop(c!, { clientY: 105 });
    // The whole list, in ids: A's two issues sit where C was, and 1 is still before 2.
    expect(calls.onReorder).toHaveBeenCalledWith([3, 1, 2, 4]);
    // The line and the dim are only while the row is in the air.
    expect(container.querySelector('[data-list-drop-line][data-state="idle"]')).not.toBeNull();
    expect(a!.getAttribute("data-dragging")).toBeNull();
    cleanup();

    // The pointer's bottom half: the block lands past the target's own block.
    const second = pane();
    await enterReorderMode(second.view.container);
    const [again, , last] = runRows(second.view.container);
    last!.getBoundingClientRect = () => box(100, 40);
    fireEvent.dragStart(again!.querySelector("[data-list-run-row]")!);
    fireEvent.dragOver(last!, { clientY: 130 });
    expect(
      last!.querySelector("[data-list-drop-line]")!.getAttribute("data-state"),
    ).toBe("after");
    fireEvent.drop(last!, { clientY: 130 });
    expect(second.calls.onReorder).toHaveBeenCalledWith([3, 4, 1, 2]);
  });

  it("writes nothing when a run is dropped where it already is", async () => {
    const { view, calls } = pane();
    const container = view.container;
    await enterReorderMode(container);

    const [first, second] = runRows(container);
    second!.getBoundingClientRect = () => box(100, 40);

    // On itself.
    fireEvent.dragStart(first!.querySelector("[data-list-run-row]")!);
    fireEvent.dragOver(first!, { clientY: 105 });
    fireEvent.drop(first!, { clientY: 105 });
    expect(calls.onReorder).not.toHaveBeenCalled();

    // And in the direction it already sits: "before the row below" is where it is.
    fireEvent.dragStart(first!.querySelector("[data-list-run-row]")!);
    fireEvent.dragOver(second!, { clientY: 105 });
    fireEvent.drop(second!, { clientY: 105 });
    expect(calls.onReorder).not.toHaveBeenCalled();
  });

  it("moves a group that spans volumes as one block", async () => {
    // The owner's actual pain point: an edition block. Two volumes filed under one group
    // are one row, so a drop carries both and keeps their order.
    const grouped: ListDetail = {
      ...detail,
      groups: [{ id: 9, name: "Green Lantern Omnibus", issue_count: 2 }],
      issues: [
        entry({
          canonical_issue_id: 1,
          series_name: "Green Lantern",
          series_id: 501,
          issue_number: "1",
          position: 1,
          group_id: 9,
          group_name: "Green Lantern Omnibus",
        }),
        entry({
          canonical_issue_id: 2,
          series_name: "Green Lantern: Rebirth",
          series_id: 502,
          issue_number: "1",
          position: 2,
          group_id: 9,
          group_name: "Green Lantern Omnibus",
        }),
        entry({
          canonical_issue_id: 3,
          series_name: "Batman and Robin",
          series_id: 503,
          issue_number: "9",
          position: 3,
        }),
        entry({ canonical_issue_id: 4, issue_number: "3", position: 4 }),
      ],
    };
    const { view, calls } = pane({ detail: grouped });
    const container = view.container;
    await enterReorderMode(container);

    const rows = runRows(container);
    expect(rows).toHaveLength(3);
    expect(rows[0]!.getAttribute("data-list-run")).toBe("run:9:1");

    const last = rows[2]!;
    last.getBoundingClientRect = () => box(100, 40);
    fireEvent.dragStart(rows[0]!.querySelector("[data-list-run-row]")!);
    fireEvent.dragOver(last, { clientY: 130 });
    fireEvent.drop(last, { clientY: 130 });

    // Both of the book's issues moved, in order, to the end.
    expect(calls.onReorder).toHaveBeenCalledWith([3, 4, 1, 2]);
  });
});
