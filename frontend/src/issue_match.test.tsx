import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { at, requireEnv, wait } from "./testUtils";

/**
 * D121 done-check, the browser half: the "CV only" chip, and the button that clears it.
 *
 * The page is the real `IssueView` inside the real `LibraryPage`, mounted at
 * `#/issues/<id>` against a real uvicorn, and the issue is a fixture whose canonical
 * row carries no `gcd_issue_id` — the shape a fetch writes before any pairing. The
 * chip is the payload's own flag, and the menu's "Match to GCD" is D121's route: local
 * GCD data only, so the click spends no ComicVine request and the page refetches itself
 * afterwards. The chip going away is therefore a fact about the payload, not a class
 * the page decided to drop.
 */

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const issue = Number(process.env.LONGBOX_TEST_MATCH_ISSUE ?? "0");

function element(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`no element matching ${selector}`);
  return found;
}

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
  setSessionToken("");
});

describe("D121: the CV-only chip and Match to GCD, against the real API", () => {
  it("labels the issue, matches it from the menu, and the chip goes", async () => {
    const user = userEvent.setup();
    const { view, panel } = await openIssue(issue);

    // The header says what the payload says: no GCD identity.
    const chip = await wait(() => element(panel, '[data-cv-only="true"]'));
    expect(chip.textContent).toBe("CV only");

    // The menu carries the button, and its hint says what the click costs.
    const trigger = element(panel, 'button[aria-haspopup="menu"]');
    await user.click(trigger);
    const item = await wait(() => {
      const found = Array.from(
        document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      ).find((candidate) => candidate.textContent?.includes("Match to GCD"));
      if (!found) throw new Error("the menu has no Match to GCD item");
      return found;
    });
    expect(item.textContent).toContain("no ComicVine call");

    await user.click(item);

    await wait(() => {
      const toast = element(view.container, '[data-toast="success"]');
      if (!toast.textContent?.includes("Matched"))
        throw new Error(`the toast did not report the match: ${toast.textContent}`);
    });

    // The pair landed, so the page's own payload no longer carries the flag.
    await wait(() => {
      if (panel.querySelector('[data-cv-only="true"]'))
        throw new Error("the chip survived the match");
    });
  }, 240_000);
});
