import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { coverSrc as proxiedCover } from "./lib/covers";
import { at, requireEnv, wait } from "./testUtils";

/**
 * D87 done-check, the browser half: one command in the issue page's compact
 * `Issue actions` menu, one call.
 *
 * The page is the real `IssueView` inside the real `LibraryPage`, mounted at
 * `#/issues/<id>` against a real uvicorn with a recorded issue page behind it, so the
 * call the menu item makes is the route's own and the only thing replayed is ComicVine.
 * The menu is portalled to `document.body`, outside the issue panel, and selecting an
 * item closes it, so every read of the command reopens the menu through the
 * `Issue actions` trigger.
 *
 * Three cases, in the order the milestone lists them:
 *
 * - an issue whose page was never stored offers "Fetch from ComicVine"; the selection
 *   stores it and the cover, the cast, the copy and the credits appear without a
 *   reload, and the command becomes "Refetch anyway";
 * - an issue whose stored page is half-filled offers "Refetch anyway", which replaces
 *   the deck rather than merging it and re-reads the cast, so the old value is gone;
 * - a full rolling hour refuses, and the toast carries the reason.
 *
 * The refusal case runs in its own invocation (`LONGBOX_TEST_FETCH_MODE=refuse`),
 * because it depends on the hour being full and the other two depend on it not being.
 */

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const fetchIssue = Number(process.env.LONGBOX_TEST_FETCH_ISSUE ?? "0");
const refetchIssue = Number(process.env.LONGBOX_TEST_REFETCH_ISSUE ?? "0");
const refuseIssue = Number(process.env.LONGBOX_TEST_REFUSE_ISSUE ?? "0");
const fetchedCover = process.env.LONGBOX_TEST_FETCH_COVER ?? "";
const fetchedDeck = process.env.LONGBOX_TEST_FETCH_DECK ?? "";
const fetchedWriter = process.env.LONGBOX_TEST_FETCH_WRITER ?? "";
const freshDeck = process.env.LONGBOX_TEST_REFETCH_DECK ?? "";
const oldDeck = process.env.LONGBOX_TEST_REFETCH_OLD_DECK ?? "";
const freshWriter = process.env.LONGBOX_TEST_REFETCH_PERSON ?? "";
const oldWriter = process.env.LONGBOX_TEST_REFETCH_OLD_WRITER ?? "";
const refusal = process.env.LONGBOX_TEST_REFUSAL ?? "";
const mode = process.env.LONGBOX_TEST_FETCH_MODE ?? "fetch";

const realFetch = globalThis.fetch.bind(globalThis);

function element(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`no element matching ${selector}`);
  return found;
}

/** The compact menu trigger in the issue page's action row. */
function issueActionsTrigger(root: HTMLElement): HTMLElement {
  const trigger = root.querySelector<HTMLElement>(
    'button[aria-label="Issue actions"][aria-haspopup="menu"]',
  );
  if (!trigger) throw new Error("the Issue actions menu trigger is missing");
  return trigger;
}

/** The visible label of one command in the actions menu. */
function menuItemLabel(item: HTMLElement): string {
  const label = item.querySelector<HTMLElement>("[data-menu-label]");
  if (!label) throw new Error("the menu item has no label");
  return label.textContent ?? "";
}

/** Reopen the Issue actions menu and find the fetch command inside its body portal. */
async function fetchCommand(
  user: ReturnType<typeof userEvent.setup>,
  root: HTMLElement,
  panel: HTMLElement,
  label?: string,
): Promise<HTMLElement> {
  const trigger = issueActionsTrigger(root);
  if (trigger.getAttribute("aria-expanded") === "true") {
    throw new Error("the Issue actions menu is still open after a selection");
  }
  await user.click(trigger);
  const menu = await wait(() => {
    // The panel is portalled to document.body, outside the issue page panel.
    const found = document.body.querySelector<HTMLElement>(
      '[role="menu"][aria-label="Issue actions"]',
    );
    if (!found || found.getAttribute("data-state") !== "open") {
      throw new Error("the Issue actions menu is not open");
    }
    if (panel.contains(found)) {
      throw new Error("the Issue actions menu was not portalled outside the panel");
    }
    return found;
  });
  return wait(() => {
    const item = menu.querySelector<HTMLElement>(
      '[role="menuitem"][data-fetch-page]',
    );
    if (!item) throw new Error("the menu offers no fetch command");
    const text = menuItemLabel(item);
    if (label !== undefined && text !== label) {
      throw new Error(`the fetch command says ${text}, not ${label}`);
    }
    return item;
  });
}

/** The issue page for one id, mounted the way the router would. */
async function openIssue(id: number) {
  at(`#/issues/${id}`);
  const view = render(<LibraryPage data={await fetchLibrary()} />);
  const panel = await wait(() => {
    const found = view.container.querySelector<HTMLElement>(
      '[data-view-panel="issue"]',
    );
    if (!found?.querySelector("[data-issue-dates]")) {
      throw new Error(`the issue page ${id} is still loading`);
    }
    return found;
  });
  return { view, panel };
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  Element.prototype.scrollIntoView = () => undefined;
});

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
  setSessionToken("");
});

describe("D87: the per-issue fetch, against the real API", () => {
  it("offers the fetch where no page is stored, and fills the issue", async () => {
    if (mode === "refuse") return;
    const user = userEvent.setup();
    const { view, panel } = await openIssue(fetchIssue);

    // Nothing stored: a monogram, no copy, and the button that asks for both.
    const header = element(panel, '[data-component="EntityHeader"]');
    expect(header.querySelector('[data-entity-cover="false"]')).not.toBeNull();
    expect(panel.textContent).not.toContain(fetchedDeck);
    const command = await fetchCommand(
      user,
      view.container,
      panel,
      "Fetch from ComicVine",
    );
    expect(menuItemLabel(command)).toBe("Fetch from ComicVine");
    expect(command.getAttribute("role")).toBe("menuitem");
    expect(command.getAttribute("data-fetch-overwrite")).toBe("false");
    expect(command.getAttribute("data-fetch-page")).toBe(String(fetchIssue));

    await user.click(command);

    await wait(() => {
      const toast = element(view.container, '[data-toast="success"]');
      if (toast.textContent !== "Fetched from ComicVine")
        throw new Error(`the toast did not report the fetch: ${toast.textContent}`);
    });

    // The cover arrives without a reload, from the page the call stored.
    const cover = await wait(() => element(panel, '[data-entity-cover="true"]'));
    expect(cover.getAttribute("src")).toBe(proxiedCover(fetchedCover, "header"));

    // The copy and the credit are the same page's. The cast lands in
    // `cv.issue_character`; the page draws ComicVine faces only where the index can
    // resolve them, so the route's own tests assert the rows and this asserts what
    // the page prints.
    await wait(() => {
      if (!panel.textContent?.includes(fetchedDeck))
        throw new Error("the deck the fetch stored is not on the page");
    });
    expect(panel.textContent).toContain(fetchedWriter);

    // And the reopened menu says what is left to do: correct it.
    const after = await fetchCommand(user, view.container, panel, "Refetch anyway");
    expect(menuItemLabel(after)).toBe("Refetch anyway");
    expect(after.getAttribute("data-fetch-overwrite")).toBe("true");
  });

  it("replaces what a half-filled first pass stored", async () => {
    if (mode === "refuse") return;
    const user = userEvent.setup();
    const { view, panel } = await openIssue(refetchIssue);

    // The stored page is there — its deck and its writer, and not the fresh ones.
    await wait(() => {
      if (!panel.textContent?.includes(oldDeck))
        throw new Error("the stored deck is not on the page");
    });
    expect(panel.textContent).not.toContain(freshDeck);
    expect(panel.textContent).toContain(oldWriter);
    const command = await fetchCommand(
      user,
      view.container,
      panel,
      "Refetch anyway",
    );
    expect(menuItemLabel(command)).toBe("Refetch anyway");
    expect(command.getAttribute("data-fetch-overwrite")).toBe("true");

    await user.click(command);

    await wait(() => {
      const toast = element(view.container, '[data-toast="success"]');
      if (toast.textContent !== "Page replaced")
        throw new Error(`the toast did not report the refetch: ${toast.textContent}`);
    });

    // Overwritten, not merged: the fresh deck is printed and the old one is gone.
    await wait(() => {
      if (!panel.textContent?.includes(freshDeck))
        throw new Error("the refetched deck is not on the page");
    });
    expect(panel.textContent).not.toContain(oldDeck);
    // The person the old page credited is gone, and the fresh page's writer is there:
    // the rows were replaced, not merged.
    await wait(() => {
      if (!panel.textContent?.includes(freshWriter))
        throw new Error("the refetched writer is not on the page");
    });
    expect(panel.textContent).not.toContain(oldWriter);
  });

  it("prints the reason a full rolling hour gives", async () => {
    if (mode !== "refuse") return;
    const user = userEvent.setup();
    const { view, panel } = await openIssue(refuseIssue);

    const command = await fetchCommand(user, view.container, panel);
    const label = menuItemLabel(command);
    await user.click(command);

    // A refusal is a refusal: the rose toast carries the server's reason, and nothing
    // was fetched, so the reopened menu still offers the command that was pressed and
    // the issue panel itself carries no fetch button.
    await wait(() => {
      const toast = element(view.container, '[data-toast="error"]');
      if (!toast.textContent?.includes(refusal))
        throw new Error(`the toast says ${toast.textContent}`);
    });
    expect(view.container.querySelector('[data-toast="success"]')).toBeNull();
    const reopened = await fetchCommand(user, view.container, panel, label);
    expect(menuItemLabel(reopened)).toBe(label);
    expect(panel.querySelector("[data-fetch-page]")).toBeNull();
  });
});
