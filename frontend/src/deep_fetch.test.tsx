/**
 * D14, on the page: a volume's deck and an issue's summary, plus the Deep fetch item.
 *
 * The copy is not typed into the page by this test — it is what the deep fetch stored
 * on `cv.issue` and what the catalogue already held on `cv.catalog_volume`, read back
 * through the real API. The Python half of this pair runs the recorded fetch first, so
 * the text below is in the database by the time this file mounts.
 *
 * Nothing is stubbed: the mount, the routes and every request are the real ones, and
 * only M27's cookie is stood in for by the token header a browser would not need.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { at, requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const volumeId = Number(process.env.LONGBOX_TEST_VOLUME ?? "0");
const volumeName = process.env.LONGBOX_TEST_VOLUME_NAME ?? "";
const volumeDeck = process.env.LONGBOX_TEST_DECK ?? "";
const issueId = Number(process.env.LONGBOX_TEST_ISSUE ?? "0");
const issueDeck = process.env.LONGBOX_TEST_ISSUE_DECK ?? "";

function deckOf(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(`${selector} [data-entity-deck]`);
  if (!found) throw new Error(`no deck line under ${selector}`);
  return found;
}

/** D44: the volume's copy moved into the Prose line, which is its own marker. */
function proseOf(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(`${selector} [data-entity-prose]`);
  if (!found) throw new Error(`no prose line under ${selector}`);
  return found;
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("the deck against the real API", () => {
  it("prints the volume's catalogue deck and offers Deep fetch in the menu", async () => {
    const user = userEvent.setup();
    at(`#/volumes/${volumeId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const panel = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="volume"]',
      );
      if (!found || found.getAttribute("data-fetched") !== "true") {
        throw new Error("the volume page is still loading");
      }
      return found;
    });

    // D44: the volume's copy sits in the entity header as the Prose line, under the
    // mono meta lines — the deck's words, in the italic role the spec gives a volume.
    expect(proseOf(panel, '[data-component="EntityHeader"]').textContent).toBe(
      volumeDeck,
    );
    expect(panel.textContent).toContain(volumeName);

    // The action lives in the menu, in the refresh group — not as a title-block
    // button. D18 put "Fetch volume details" between it and Refresh, so the pin
    // is "in the menu, after Refresh", not "the next item".
    await user.click(screen.getByRole("button", { name: "Volume actions" }));
    const items = await wait(() => {
      const found = document.querySelectorAll<HTMLElement>('[role="menuitem"]');
      if (found.length === 0) throw new Error("the menu did not open");
      return Array.from(found);
    });
    // D44: each item is a label span plus a mono hint, so the label is read alone.
    const labels = items.map(
      (item) => item.querySelector("[data-menu-label]")?.textContent,
    );
    expect(labels).toContain("Deep fetch");
    // D120: the issue-list item names the half it refreshes, now that it re-pulls
    // on every click instead of refusing after the first one.
    expect(labels.indexOf("Deep fetch")).toBeGreaterThan(
      labels.indexOf("Refresh issue list from ComicVine"),
    );
  }, 120_000);

  it("prints the issue's own short copy under its header", async () => {
    at(`#/issues/${issueId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const panel = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="issue"]',
      );
      // The loading state is the same panel, so wait for the header itself.
      if (!found || !found.querySelector('[data-component="EntityHeader"]')) {
        throw new Error("the issue page is still loading");
      }
      return found;
    });

    // The deck the deep fetch stored, not a fixture string from this file.
    expect(deckOf(panel, '[data-component="EntityHeader"]').textContent).toBe(issueDeck);
    // Still an entity header: one title, one meta block, no new section.
    expect(screen.getByRole("heading", { level: 1 }).textContent).toContain("#");
  }, 120_000);
});
