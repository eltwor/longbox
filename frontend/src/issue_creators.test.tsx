/**
 * D95 done-check, the page half: a credit is a person's door.
 *
 * DESIGN.md's pattern 7 says a name is a link and its roles are not, and until now
 * the issue page's credits were text in every row: a reader who wanted more of a
 * writer had to go to Creators and search. The driver names one issue — one the
 * catalogue can name most of the people behind — and this mounts the real page in
 * jsdom over a real server, then checks three things:
 *
 * - every person the index knows is an `a[href="#/creators/<id>"]`, one anchor per
 *   line, and the name is the whole of what the anchor says;
 * - the roles follow the name in `text-dim` and are never inside the anchor, so a
 *   link never turns "penciler, inker" into a promise;
 * - a person the index cannot name stays text (`Scott Snyder` on the owner's own
 *   issue 62 is such a row), because a link to nowhere is worse than a name.
 *
 * The last `it` clicks one and holds the landing: the hash is the creator's address
 * and the creator page is open on that person, listing the issues they worked on.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  fetchIssueDetail,
  fetchLibrary,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import { at, recordFetch, recorded, requireEnv, stopRecording, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const issueId = Number(process.env.LONGBOX_TEST_CREATORS_ISSUE ?? "0");
const links: [string, number][] = JSON.parse(
  process.env.LONGBOX_TEST_CREATORS_LINKS ?? "[]",
);
const plain: string[] = JSON.parse(process.env.LONGBOX_TEST_CREATORS_PLAIN ?? "[]");


function panel(root: ParentNode, name: string): HTMLElement | null {
  return root.querySelector<HTMLElement>(`[data-view-panel="${name}"]`);
}

/** Every credit row, as `[li, anchor-or-null]`. */
function rows(credits: HTMLElement): { row: HTMLElement; anchor: HTMLAnchorElement | null }[] {
  return Array.from(credits.querySelectorAll("li")).map((row) => ({
    row: row as HTMLElement,
    anchor: (row as HTMLElement).querySelector<HTMLAnchorElement>("a"),
  }));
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

async function openIssue() {
  const detail = await fetchIssueDetail(issueId);
  at(`#/issues/${issueId}`);
  const view = render(<LibraryPage data={await fetchLibrary()} />);
  const credits = await wait(() => {
    const issue = panel(view.container, "issue");
    const block = issue?.querySelector<HTMLElement>("[data-credits]");
    if (!block || !issue?.textContent?.includes(detail.series_name)) {
      throw new Error("the issue page is still loading");
    }
    return block;
  });
  return { detail, view, credits };
}

describe("the issue page's credits", () => {
  it("gives each person the index can name their page, and nobody else", async () => {
    expect(links.length, "the driver named no linkable creator").toBeGreaterThan(0);
    expect(plain.length, "the driver named nobody unresolved").toBeGreaterThan(0);
    const { credits } = await openIssue();

    const found = rows(credits);
    const linked = found.filter((item) => item.anchor !== null);
    expect(linked.map((item) => item.anchor!.getAttribute("href"))).toEqual(
      links.map(([, id]) => `#/creators/${id}`),
    );
    // The anchor says the name and only the name.
    for (const [name] of links) {
      const row = found.find((item) => item.anchor?.textContent === name);
      expect(row, `${name} is not a link`).toBeDefined();
      const anchor = row!.anchor!;
      // A real address, not a button that reaches into the app (pattern 7).
      expect(anchor.getAttribute("href")).toMatch(/^#\/creators\/\d+$/);
      expect(anchor.className).toContain("hover:text-accent");
    }

    // The roles follow the name, in dim, outside the anchor.
    for (const [name] of links) {
      const row = found.find((item) => item.anchor?.textContent === name)!;
      const dim = row.row.querySelector<HTMLElement>("span.text-dim");
      expect(dim, `${name} lost their roles`).not.toBeNull();
      expect(dim!.textContent?.trim().startsWith("·")).toBe(true);
      expect(row.anchor!.contains(dim), `${name}'s roles are inside the link`).toBe(false);
      expect(row.row.textContent).toContain(name);
    }

    // ... and a person the catalogue cannot name is text with a role after it.
    for (const name of plain) {
      const row = found.find((item) => item.row.textContent?.includes(name));
      expect(row, `${name} is not on the page`).toBeDefined();
      expect(row!.anchor, `${name} became a link to nowhere`).toBeNull();
    }
  });

  it("lands on the person's page with their issues listed", async () => {
    const user = userEvent.setup();
    const { credits } = await openIssue();
    const [name, creatorId] = links[0]!;
    const anchor = rows(credits).find((item) => item.anchor?.textContent === name)!.anchor!;

    await user.click(anchor);

    await wait(() => expect(window.location.hash).toBe(`#/creators/${creatorId}`));
    const creator = await wait(() => {
      const found = panel(document.body, "creator");
      if (!found) throw new Error("the creator page did not open");
      return found;
    });
    expect(creator.getAttribute("data-creator-panel")).toBe(String(creatorId));
    // Their issues, not an empty page: a group of them, or the pills inside one.
    await wait(() => {
      const listed =
        creator.querySelectorAll("[data-creator-volume]").length +
        creator.querySelectorAll("[data-pill-issue]").length;
      if (listed === 0) throw new Error("the creator page lists no issue");
      return listed;
    });
  });
});
