/**
 * D127, on the page: the ambiguous volume, its candidates, and the pick.
 *
 * The defect this pins is the owner's cv 25959: deep-fetched, three candidates, nothing
 * written — and no way to settle it except asking the driver to run a script. The page
 * now asks. `Match to GCD` still runs the matcher, and when the verdict is an ambiguity
 * the modal lists what the matcher weighed with the one number a person chooses by: how
 * many of *this* volume's issues each candidate would pair.
 *
 * Nothing is stubbed: the mount and every request are the real ones against the same
 * uvicorn the Python half ran, and the cookie is the session M27 hands a browser.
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
const candidates = Number(process.env.LONGBOX_TEST_CANDIDATES ?? "0");
const pick = Number(process.env.LONGBOX_TEST_PICK ?? "0");
const pickName = process.env.LONGBOX_TEST_PICK_NAME ?? "";

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("D127: an ambiguous volume is settled on the page", () => {
  it("lists the candidates and pairs the one that is clicked", async () => {
    expect(volumeId).toBeGreaterThan(0);
    expect(candidates).toBeGreaterThan(1);
    expect(pick).toBeGreaterThan(0);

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

    // The chip is the page's own statement that nothing pairs this volume: no live
    // crosswalk row, so the panel says so before anything is clicked.
    expect(panel.querySelector('[data-cv-only="true"]')).toBeTruthy();

    // The action lives in the page's menu, where D14 put it.
    await user.click(screen.getByRole("button", { name: "Actions" }));
    const match = await wait(() => {
      const item = Array.from(
        document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      ).find(
        (candidate) =>
          candidate.querySelector("[data-menu-label]")?.textContent === "Match to GCD",
      );
      if (!item) throw new Error("the menu has no Match to GCD item");
      return item;
    });
    await user.click(match);

    // The verdict was ambiguous, so the page asks instead of doing nothing. The modal
    // is portalled to `document.body` (D34), so it is not inside the panel.
    const list = await wait(() => {
      const found = document.querySelector<HTMLElement>("[data-pair-candidates]");
      if (!found) throw new Error("the match opened no candidate picker");
      return found;
    });
    const rows = Array.from(
      list.querySelectorAll<HTMLElement>("[data-pair-candidate]"),
    );
    expect(rows.length).toBe(candidates);

    // Every row states the number the choice turns on, and one of them pairs this
    // volume's single issue while the others do not.
    for (const row of rows) {
      expect(row.textContent).toMatch(/pairs \d+\/1 issues/);
    }
    const chosen = document.querySelector<HTMLElement>(
      `[data-pair-candidate="${pick}"]`,
    );
    if (!chosen) throw new Error(`no candidate row for ${pick}`);
    expect(chosen.textContent).toContain("pairs 1/1 issues");
    expect(chosen.textContent).toContain(pickName);

    // The click is the route: the pair is written server-side, not predicted here.
    const pairButton = document.querySelector<HTMLButtonElement>(
      `[data-pair-candidate-pair="${pick}"]`,
    );
    if (!pairButton) throw new Error(`no Pair button for ${pick}`);
    await user.click(pairButton);

    await wait(() =>
      screen.getByText(`Paired with ${pickName}; 1 issue crosswalked`),
      60_000,
    );

    // The picker closes because the pair landed, and the chip goes because the reloaded
    // payload says the volume has a crosswalk row — not because the page hid it.
    await wait(() => {
      if (document.querySelector("[data-pair-candidates]")) {
        throw new Error("the picker outlived the pick");
      }
      if (panel.querySelector('[data-cv-only="true"]')) {
        throw new Error("the page still calls a paired volume CV only");
      }
      return true;
    }, 60_000);
  }, 180_000);
});
