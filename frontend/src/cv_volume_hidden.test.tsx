/**
 * D218, the UI half: a wrong ComicVine volume is ignored from where the owner sees it.
 *
 * Two surfaces, two volumes, real server and real gate — nothing is stubbed, and the
 * token travels as the header because jsdom has no cookie jar (M27 accepts both).
 *
 * The Pending row's action is the owner's own report: four "52" paperbacks with no
 * series link, which no series hide could ever reach, so the ignore is offered on the
 * row itself and the row leaves the list. The volume page carries the same flag in the
 * overflow menu for the case where he is already looking at the volume.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import {
  type RecordedCall as Recorded,
  at,
  recordFetch,
  recorded,
  requireEnv,
  stopRecording,
  wait,
} from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;

/** The volume Pending lists, and the issue of it with no GCD match. */
const ignoredVolume = Number(process.env.LONGBOX_TEST_IGNORED_VOLUME ?? "0");
const ignoredIssue = Number(process.env.LONGBOX_TEST_IGNORED_ISSUE ?? "0");

/** A second volume, so the page's own toggle starts from a visible volume. */
const toggleVolume = Number(process.env.LONGBOX_TEST_TOGGLE_VOLUME ?? "0");
const toggleName = process.env.LONGBOX_TEST_TOGGLE_NAME ?? "";

function calls(method: string, path: string): Recorded[] {
  return recorded.filter(
    (call) => call.method === method && call.url === `${apiBase}${path}`,
  );
}

function panel(root: HTMLElement, name: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(`[data-view-panel="${name}"]`);
  if (!found) throw new Error(`the ${name} view did not open`);
  return found;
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

describe("D218: ignoring a wrong volume from Pending", () => {
  it("offers the action on the row and takes the row off the list", async () => {
    const user = userEvent.setup();

    at("#/pending");
    const page = render(<LibraryPage data={await fetchLibrary()} />);
    const pending = await wait(() => panel(page.container, "pending"));

    const row = await wait(() => {
      const found = pending.querySelector<HTMLElement>(
        `[data-pending-row="issue:${ignoredIssue}"]`,
      );
      if (!found) throw new Error(`issue ${ignoredIssue} is not listed as GCD-less`);
      return found;
    });

    // The action names the volume it writes: the id the reader cannot see is the one
    // the request uses.
    const ignore = row.querySelector<HTMLButtonElement>(
      '[data-pending-action="ignore-volume"]',
    );
    if (!ignore) throw new Error("the row offers no way to ignore its volume");
    expect(ignore.getAttribute("data-pending-volume")).toBe(String(ignoredVolume));
    expect(ignore.textContent).toBe("Ignore this volume");

    // No confirmation step: one press, one write, and a toast saying what it did.
    await user.click(ignore);
    await wait(() =>
      expect(calls("POST", `/cv-volumes/${ignoredVolume}/hide`)).toHaveLength(1),
    );

    // The row left because the page asked again, not because it hid itself.
    await wait(() => {
      if (pending.querySelector(`[data-pending-row="issue:${ignoredIssue}"]`)) {
        throw new Error("the ignored volume's issue is still listed");
      }
      return true;
    });
    await wait(() => {
      if (document.body.textContent?.includes("Ignore this volume") !== true) {
        throw new Error("the toast does not say what happened");
      }
      return true;
    });
  }, 120_000);
});

describe("D218: ignoring a wrong volume from its own page", () => {
  it("flips the menu item and puts the volume back", async () => {
    const user = userEvent.setup();

    at(`#/volumes/${toggleVolume}`);
    const page = render(<LibraryPage data={await fetchLibrary()} />);
    const volume = await wait(() => {
      const found = panel(page.container, "volume");
      if (!found.textContent?.includes(toggleName)) {
        throw new Error("the volume page is still loading");
      }
      return found;
    });

    const itemNamed = async (label: string) => {
      await user.click(volume.querySelector<HTMLElement>('[aria-haspopup="menu"]')!);
      const item = await wait(() => {
        const found = Array.from(
          document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
        ).find((candidate) => candidate.querySelector("[data-menu-label]")?.textContent === label);
        if (!found) throw new Error(`the menu never offered ${label}`);
        return found;
      });
      return item;
    };

    await user.click(await itemNamed("Ignore this volume"));
    await wait(() =>
      expect(calls("POST", `/cv-volumes/${toggleVolume}/hide`)).toHaveLength(1),
    );
    // The label follows the stored flag: the way back is never hidden.
    await user.click(await itemNamed("Stop ignoring this volume"));
    await wait(() =>
      expect(calls("DELETE", `/cv-volumes/${toggleVolume}/hide`)).toHaveLength(1),
    );
    await itemNamed("Ignore this volume");
  }, 120_000);
});
