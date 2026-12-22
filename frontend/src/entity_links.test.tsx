/**
 * D19 done-check, the page half: every entity reference opens the thing it names.
 *
 * The driver names one record per surface — an owned edition, a character, a
 * creator, a volume and an issue — and this walks the real pages in jsdom against
 * a real server, one `it` per surface so a failure says which page broke:
 *
 * - **Editions**: a book's volume label opens that volume, its issue number opens
 *   that issue, and the read check beside it writes without navigating.
 * - **Volume**: a table row's number and title open the issue, a scroller card
 *   opens it too, and the card's check button toggles without navigating.
 * - **Issue**: the visible "Volume" button and the header's volume name both
 *   carry the volume's address.
 * - **Characters**: a grouped row's name opens the volume, a chip opens the issue.
 * - **Creators**: the same row opens the volume.
 *
 * Every assertion checks the `href` as well as the click, because the claim is
 * that these are links — a reader can copy the address or open a new tab.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  fetchCharacterVolumes,
  fetchCreatorVolumes,
  fetchEditionContents,
  fetchIssueDetail,
  fetchLibrary,
  fetchVolumePage,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import { type RecordedCall as Recorded, at, recordFetch, recorded, requireEnv, stopRecording, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const editionId = Number(process.env.LONGBOX_TEST_EDITION ?? "0");
const characterId = Number(process.env.LONGBOX_TEST_CHARACTER ?? "0");
const creatorId = Number(process.env.LONGBOX_TEST_CREATOR ?? "0");
const volumeId = Number(process.env.LONGBOX_TEST_VOLUME ?? "0");
const issueId = Number(process.env.LONGBOX_TEST_ISSUE ?? "0");

function written(method: string, fragment: string): Recorded[] {
  return recorded.filter(
    (call) => call.method === method && call.url.includes(fragment),
  );
}

function panel(root: HTMLElement, name: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(`[data-view-panel="${name}"]`);
  if (!found) throw new Error(`the ${name} view did not open`);
  return found;
}

function link(scope: ParentNode, selector: string): HTMLAnchorElement {
  const found = scope.querySelector<HTMLAnchorElement>(selector);
  if (!found) throw new Error(`no link matched ${selector}`);
  return found;
}

/** A volume page, once its header has said which volume it is. */
async function volumePanel(root: HTMLElement, name?: string): Promise<HTMLElement> {
  return wait(() => {
    const found = panel(root, "volume");
    if (name !== undefined && !found.textContent?.includes(name)) {
      throw new Error("the volume page is still loading");
    }
    return found;
  });
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  recordFetch();
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  stopRecording();
  setSessionToken("");
  vi.restoreAllMocks();
});

describe("an edition's contents", () => {
  it("opens the volume its group names and the issue its row numbers", async () => {
    const user = userEvent.setup();
    const contents = await fetchEditionContents("edition", editionId);
    const group = contents.groups.find((item) => item.cv_volume_id != null);
    expect(group, "the book's contents have no volume with a page").toBeDefined();
    const first = group!.issues[0];

    // --- the group label is a link to the volume --------------------------
    at(`#/editions?ed=edition:${editionId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const pane = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-edition-pane]");
      if (!found) throw new Error("the book is still loading");
      return found;
    });
    const groupLink = link(pane, "[data-volume-group] [data-volume-link]");
    expect(groupLink.getAttribute("href")).toBe(`#/volumes/${group!.cv_volume_id}`);
    await user.click(groupLink);
    const volume = await volumePanel(view.container, group!.volume_name);
    expect(volume.textContent).toContain(group!.volume_name);

    // --- and the issue's number is a link to the issue --------------------
    view.unmount();
    at(`#/editions?ed=edition:${editionId}`);
    const again = render(<LibraryPage data={await fetchLibrary()} />);
    const reopened = await wait(() => {
      const found = again.container.querySelector<HTMLElement>("[data-edition-pane]");
      if (!found) throw new Error("the book is still loading");
      return found;
    });
    const row = reopened.querySelector<HTMLElement>(
      `[data-contents-issue="${first.canonical_issue_id}"]`,
    );
    expect(row, "the first issue is not in the pane").not.toBeNull();
    const issueLink = link(row!, "[data-issue-link]");
    expect(issueLink.getAttribute("href")).toBe(
      `#/issues/${first.canonical_issue_id}`,
    );
    await user.click(issueLink);
    await wait(() =>
      expect(
        panel(again.container, "issue").getAttribute("data-issue-panel"),
      ).toBe(String(first.canonical_issue_id)),
    );
  }, 300_000);

  it("writes from the read check without leaving the page", async () => {
    const user = userEvent.setup();
    const contents = await fetchEditionContents("edition", editionId);
    const row = contents.groups.flatMap((group) => group.issues)[0];

    at(`#/editions?ed=edition:${editionId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const pane = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-edition-pane]");
      if (!found) throw new Error("the book is still loading");
      return found;
    });
    const check = await wait(() => {
      const found = pane.querySelector<HTMLElement>("[data-read-check]");
      if (!found) throw new Error("the pane has no read check");
      return found;
    });
    await user.click(check);
    // The write lands, and the page is still the book: a button inside a linked
    // row toggles, it does not navigate.
    await wait(() => {
      const calls = [
        ...written("PUT", `/issues/${row.canonical_issue_id}/read`),
        ...written("DELETE", `/issues/${row.canonical_issue_id}/read`),
      ];
      expect(calls.length).toBeGreaterThan(0);
      return calls;
    });
    expect(view.container.querySelector("[data-edition-pane]")).not.toBeNull();
    expect(view.container.querySelector('[data-view-panel="volume"]')).toBeNull();
  }, 300_000);
});

describe("the volume page's issues", () => {
  it("opens an issue from a table row and from a scroller card", async () => {
    const user = userEvent.setup();
    const page = await fetchVolumePage(volumeId);

    // --- table mode -------------------------------------------------------
    at(`#/volumes/${volumeId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const volume = await volumePanel(view.container);
    const tableTab = await wait(() => screen.getByRole("tab", { name: "Table" }));
    await user.click(tableTab);
    // The table shows fifty rows at a time, and its order is the page's, so the
    // row is taken as the table draws it and checked against the payload.
    const rowLink = await wait(() => {
      const found = volume.querySelector<HTMLAnchorElement>(
        "[data-issue-row] [data-issue-link]",
      );
      if (!found) throw new Error("the table has no linked row");
      return found;
    });
    const row = rowLink.closest<HTMLElement>("[data-issue-row]")!;
    const cvIssueId = Number(row.getAttribute("data-issue-row"));
    const payload = page.issues.find((item) => item.cv_issue_id === cvIssueId);
    expect(payload, "the row is not in the page's issues").toBeDefined();
    expect(payload!.canonical_issue_id, "the row links a catalogue-only issue").not.toBeNull();
    expect(rowLink.getAttribute("href")).toBe(
      `#/issues/${payload!.canonical_issue_id}`,
    );
    await user.click(rowLink);
    await wait(() =>
      expect(panel(view.container, "issue").getAttribute("data-issue-panel")).toBe(
        String(payload!.canonical_issue_id),
      ),
    );

    // --- card mode --------------------------------------------------------
    view.unmount();
    at(`#/volumes/${volumeId}`);
    const cards = render(<LibraryPage data={await fetchLibrary()} />);
    const scroller = await volumePanel(cards.container);
    const cardLink = await wait(() => {
      const found = scroller.querySelector<HTMLAnchorElement>(
        '[data-component="IssueCard"] [data-issue-link]',
      );
      if (!found) throw new Error("the scroller has no linked card");
      return found;
    });
    expect(cardLink.getAttribute("href")).toMatch(/^#\/issues\/\d+$/);
    const opened = cardLink.getAttribute("href")!.replace("#/issues/", "");
    await user.click(cardLink);
    await wait(() =>
      expect(
        panel(cards.container, "issue").getAttribute("data-issue-panel"),
      ).toBe(opened),
    );
  }, 300_000);

  it("toggles a card's read state without navigating", async () => {
    const user = userEvent.setup();
    at(`#/volumes/${volumeId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const volume = await volumePanel(view.container);
    const check = await wait(() => {
      const found = volume.querySelector<HTMLElement>(
        '[data-component="IssueCard"] [data-read-toggle]',
      );
      if (!found) throw new Error("the scroller has no check button");
      return found;
    });
    await user.click(check);
    await wait(() => {
      const calls = [
        ...written("PUT", "/read"),
        ...written("DELETE", "/read"),
      ];
      expect(calls.length).toBeGreaterThan(0);
      return calls;
    });
    expect(view.container.querySelector('[data-view-panel="volume"]')).not.toBeNull();
    expect(view.container.querySelector('[data-view-panel="issue"]')).toBeNull();
  }, 300_000);
});

describe("the issue page", () => {
  it("offers its volume once, as the line above the title", async () => {
    const user = userEvent.setup();
    const detail = await fetchIssueDetail(issueId);
    expect(detail.cv_volume_id, "this issue has no volume page").not.toBeNull();
    const href = `#/volumes/${detail.cv_volume_id}`;

    at(`#/issues/${issueId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const issue = await wait(() => {
      const found = panel(view.container, "issue");
      if (!found.textContent?.includes(detail.series_name)) {
        throw new Error("the issue page is still loading");
      }
      return found;
    });
    // D145: one door, and it is the volume's name above the title rather than a button.
    const door = link(issue, "[data-issue-volume]");
    expect(door.getAttribute("href")).toBe(href);
    expect(door.textContent).toBe(detail.series_name);
    expect(issue.querySelectorAll("[data-issue-volume]")).toHaveLength(1);

    // The link line is what a reader reaches for.
    await user.click(door);
    const volume = await volumePanel(view.container, detail.series_name);
    expect(volume).not.toBeNull();
  }, 300_000);
});

describe("the character page", () => {
  it("opens the volume its row names and the issue its chip names", async () => {
    const user = userEvent.setup();
    const volumes = await fetchCharacterVolumes(characterId, "shelf");
    const group = volumes.groups.find((item) => item.cv_volume_id != null);
    expect(group, "this character has no volume with a page").toBeDefined();
    const chip = group!.issues.find((item) => item.canonical_issue_id != null);
    expect(chip, "this character has no shelf issue to open").toBeDefined();

    at(`#/characters/${characterId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const page = await wait(() => panel(view.container, "character"));
    const row = await wait(() => {
      const found = page.querySelector<HTMLElement>(
        `[data-volume-group="${group!.series_id}"]`,
      );
      if (!found) throw new Error("the character's volumes are still loading");
      return found;
    });
    const rowLink = link(row, "[data-volume-link]");
    expect(rowLink.getAttribute("href")).toBe(`#/volumes/${group!.cv_volume_id}`);

    // The chips live under the row's chevron, which opens the first row only.
    if (!row.querySelector("[data-issue-pill]")) {
      await user.click(row.querySelector<HTMLElement>('[aria-expanded]')!);
    }
    const pill = await wait(() => {
      const found = row.querySelector<HTMLAnchorElement>(
        `[data-issue-pill][href="#/issues/${chip!.canonical_issue_id}"]`,
      );
      if (!found) throw new Error("the row shows no linked chip");
      return found;
    });
    await user.click(pill);
    await wait(() =>
      expect(panel(view.container, "issue").getAttribute("data-issue-panel")).toBe(
        String(chip!.canonical_issue_id),
      ),
    );

    // --- and back to the row's volume ------------------------------------
    view.unmount();
    at(`#/characters/${characterId}`);
    const second = render(<LibraryPage data={await fetchLibrary()} />);
    const again = await wait(() => panel(second.container, "character"));
    const reopened = await wait(() => {
      const found = again.querySelector<HTMLElement>(
        `[data-volume-group="${group!.series_id}"]`,
      );
      if (!found) throw new Error("the character's volumes are still loading");
      return found;
    });
    await user.click(link(reopened, "[data-volume-link]"));
    await volumePanel(second.container, group!.name);
  }, 300_000);
});

describe("the creator page", () => {
  it("opens the volume a grouped row names", async () => {
    const user = userEvent.setup();
    const volumes = await fetchCreatorVolumes(creatorId, "all", false);
    const group = volumes.groups.find((item) => item.cv_volume_id != null);
    expect(group, "this creator has no volume with a page").toBeDefined();

    at(`#/creators/${creatorId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const page = await wait(() => panel(view.container, "creators"));
    const row = await wait(() => {
      const found = page.querySelector<HTMLElement>(
        `[data-creator-volume="${group!.series_id}"]`,
      );
      if (!found) throw new Error("the creator's volumes are still loading");
      return found;
    });
    const rowLink = link(row, "[data-volume-link]");
    expect(rowLink.getAttribute("href")).toBe(`#/volumes/${group!.cv_volume_id}`);
    await user.click(rowLink);
    await volumePanel(view.container, group!.name);
  }, 300_000);
});
