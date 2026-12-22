/**
 * D217's done-check, in D222's shape: pairing one issue by hand, from the menu.
 *
 * The owner's Superman #1: the volume is paired, the issue is not, and the volume's
 * "Match to GCD" therefore answers "Already paired" — a true sentence about the volume
 * and a false one about the issue. The way out is one GCD issue, named by the id in the
 * comics.org page he is reading.
 *
 * D222 moved that from a field in the header's action row — which he had to look at on
 * every CV-only page — into an item of the `⋯` menu that opens a dialog. So this spec
 * drives the menu: closed by default, the item is offered only where the issue really is
 * CV-only, the dialog takes the pasted address, a wrong id is refused in the dialog
 * itself, and the badge goes when the pair lands.
 *
 * The issue is a fixture whose canonical row carries no `gcd_issue_id` and whose volume
 * carries a live `volume_crosswalk` row — the bug's exact shape. Nothing is stubbed:
 * the real `IssueView` inside the real `LibraryPage`, mounted at `#/issues/<id>` against
 * a real uvicorn, and the badge's disappearance is the payload's own flag.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { at, requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const issue = Number(process.env.LONGBOX_TEST_PAIR_ISSUE ?? "0");
const gcdIssue = process.env.LONGBOX_TEST_PAIR_GCD_ISSUE ?? "";
const unknownGcd = process.env.LONGBOX_TEST_PAIR_GCD_UNKNOWN ?? "";
const pairedIssue = Number(process.env.LONGBOX_TEST_PAIRED_ISSUE ?? "0");

function element(root: ParentNode, selector: string): HTMLElement {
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

/** The menu's item whose visible label is exactly `label`, once the panel is up. */
async function menuItem(user: ReturnType<typeof userEvent.setup>, panel: HTMLElement, label: string) {
  await user.click(element(panel, 'button[aria-haspopup="menu"]'));
  return wait(() => {
    const found = Array.from(
      document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
    ).find(
      (candidate) =>
        candidate.querySelector("[data-menu-label]")?.textContent?.trim() === label,
    );
    if (!found) throw new Error(`the menu has no "${label}" item`);
    return found;
  });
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

describe("D222: GCD Match Manual is a menu item that opens a dialog", () => {
  it("opens the dialog, refuses an unknown id in it, and pairs from a pasted address", async () => {
    const user = userEvent.setup();
    const { view, panel } = await openIssue(issue);

    // The payload says CV-only, and the page says so beside the title.
    const badge = await wait(() => element(panel, '[data-cv-only="true"]'));
    expect(badge.textContent).toBe("CV only");

    // D222's claim: the field is not in the action row any more, and nothing is open.
    expect(panel.querySelector("[data-issue-pair-gcd]")).toBeNull();
    expect(panel.querySelector("[data-pair-issue-input]")).toBeNull();
    expect(document.querySelector('[role="dialog"]')).toBeNull();

    // D217's other half, unchanged: the volume's own item still runs the matcher, and
    // when the volume is paired and the issue is not, it says exactly that.
    await user.click(await menuItem(user, panel, "Match to GCD"));
    const volumeSays = await wait(() =>
      element(view.container, '[data-toast="error"]'),
    );
    expect(volumeSays.textContent).toBe(
      "Volume already paired — this issue still has no GCD match",
    );
    // ... and the badge is still there, because the issue is still unpaired.
    expect(panel.querySelector('[data-cv-only="true"]')?.textContent).toBe("CV only");

    // The item the owner asked for: named exactly as he asked, in the menu.
    await user.click(await menuItem(user, panel, "GCD Match Manual"));

    // The dialog, with one field and its own submit.
    const dialog = await wait(() => element(document, '[role="dialog"]'));
    const field = await wait(() => element(document, "[data-issue-pair-gcd]"));
    expect(dialog.contains(field)).toBe(true);
    const input = element(field, "[data-pair-issue-input]") as HTMLInputElement;
    // The submit is the dialog's own action, beside Cancel.
    const submit = element(dialog, "[data-pair-issue-submit]") as HTMLButtonElement;
    // Nothing typed, nothing to send.
    expect(submit.disabled).toBe(true);

    // An id the catalogue does not hold is refused IN the dialog: the server's words,
    // the text the reader typed still there, and the badge still there.
    await user.type(input, unknownGcd);
    await wait(() => {
      if (submit.disabled) throw new Error("the submit is still disabled");
      return true;
    });
    await user.click(submit);
    const refused = await wait(() => element(document, "[data-pair-issue-error]"));
    expect(refused.textContent).toBe("unknown GCD issue");
    expect(document.querySelector('[role="dialog"]')).not.toBeNull();
    expect(input.value).toBe(unknownGcd);
    expect(panel.querySelector('[data-cv-only="true"]')?.textContent).toBe("CV only");

    // The address form, exactly as it comes off the page the owner copies it from.
    await user.clear(input);
    await user.type(input, `https://www.comics.org/issue/${gcdIssue}/`);
    await wait(() => {
      if (submit.disabled) throw new Error("the submit is still disabled");
      return true;
    });
    await user.click(submit);

    // The server's own sentence: the series and the number, never an id.
    const toast = await wait(() => element(view.container, '[data-toast="success"]'));
    expect(toast.textContent ?? "").toMatch(/^Paired to /);
    expect(toast.textContent ?? "").not.toContain("GCD issue");

    // The pair landed, so the dialog closes and the payload no longer carries the flag.
    await wait(() => {
      if (document.querySelector('[role="dialog"]'))
        throw new Error("the dialog survived the pair");
      return true;
    });
    await wait(() => {
      if (panel.querySelector('[data-cv-only="true"]'))
        throw new Error("the badge survived the pair");
      return true;
    });
  }, 240_000);

  it("offers nothing to a paired issue: no badge, and no dialog item", async () => {
    const user = userEvent.setup();
    const { panel } = await openIssue(pairedIssue);

    // The other side of the same flag: this issue has its own GCD identity, so the page
    // must not offer to pair it — not as a field, not as a menu item, not as a badge.
    expect(panel.querySelector("[data-cv-only]")).toBeNull();
    expect(panel.querySelector("[data-issue-pair-gcd]")).toBeNull();
    await user.click(element(panel, 'button[aria-haspopup="menu"]'));
    const labels = await wait(() => {
      const found = Array.from(
        document.querySelectorAll<HTMLElement>('[data-menu-label]'),
      ).map((item) => item.textContent?.trim() ?? "");
      if (found.length === 0) throw new Error("the menu did not open");
      return found;
    });
    expect(labels).not.toContain("GCD Match Manual");
    expect(labels).not.toContain("Match to GCD");
    expect(document.querySelector('[role="dialog"]')).toBeNull();
  }, 120_000);
});
