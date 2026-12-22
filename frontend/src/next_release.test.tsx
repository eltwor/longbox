/**
 * D15, on the page: the next-release line, Advance, and the date field's Set/Clear.
 *
 * The dates come from the API, not from this file: the Python half asserts that the
 * estimate equals the rule applied to the volume's real last shipped date, and hands
 * the expected strings in. What is proved here is that the page prints exactly those
 * strings, that "(est.)" disappears when the date becomes the owner's, and that a
 * finished run shows no line at all.
 *
 * Nothing is stubbed: the real `VolumeView` against a real uvicorn with M27 live. The
 * writes this test makes are the point of the milestone, and the Python fixture puts
 * `user_series_next_release` back afterwards.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { at, requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const seriesId = Number(process.env.LONGBOX_TEST_SERIES ?? "0");
const volumeId = Number(process.env.LONGBOX_TEST_VOLUME ?? "0");
const estimate = process.env.LONGBOX_TEST_ESTIMATE ?? "";
const advanceTarget = process.env.LONGBOX_TEST_ADVANCE ?? "";
const doneVolumeId = Number(process.env.LONGBOX_TEST_DONE_VOLUME ?? "0");
const doneName = process.env.LONGBOX_TEST_DONE_NAME ?? "";

/** A stored ISO date as the line prints it: "2 Dec 2026". */
function printedDate(iso: string): string {
  const [year, month, day] = iso.split("-").map(Number);
  return new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(year, month - 1, day)));
}

async function volumePanel(root: HTMLElement, id: number): Promise<HTMLElement> {
  return wait(() => {
    const panel = root.querySelector<HTMLElement>('[data-view-panel="volume"]');
    if (!panel || panel.getAttribute("data-fetched") !== "true") {
      throw new Error(`volume ${id} is still loading`);
    }
    return panel;
  });
}

function line(panel: HTMLElement): HTMLElement | null {
  return panel.querySelector<HTMLElement>("[data-next-release]");
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("the next release against the real API", () => {
  it("shows the estimate, advances it, overrides it and clears it", async () => {
    const user = userEvent.setup();
    // The URL comes first: the router reads the hash when the app mounts.
    at(`#/volumes/${volumeId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await volumePanel(view.container, volumeId);

    // --- the estimate: the rule's date, marked as derived --------------------
    const estimateLine = await wait(() => {
      const found = line(panel);
      if (!found) throw new Error("no next-release line");
      return found;
    });
    expect(estimateLine.getAttribute("data-next-release")).toBe("estimate");
    expect(estimateLine.textContent).toContain(
      `Next release ${printedDate(estimate)} (est.)`,
    );

    // --- Advance: the same date, now the owner's word -----------------------
    await user.click(
      estimateLine.querySelector<HTMLElement>("[data-next-release-advance]")!,
    );
    const advanced = await wait(() => {
      const found = line(panel);
      if (!found || found.getAttribute("data-next-release") !== "override") {
        throw new Error("the line is still an estimate");
      }
      return found;
    });
    expect(advanced.textContent).toContain(`Next release ${printedDate(advanceTarget)}`);
    // No "(est.)": the date is stored now, not derived.
    expect(advanced.textContent).not.toContain("(est.)");

    // --- the date field: Set wins, Clear hands the estimate back -------------
    // D57a: the form left the overflow menu (pattern 9 holds actions) and now opens
    // from a "Set date" affordance beside the line it writes.
    await user.click(
      await wait(() => {
        const found = panel.querySelector<HTMLElement>("[data-next-release-open]");
        if (!found) throw new Error("the header has no Set date affordance");
        return found;
      }),
    );
    const input = await wait(() => {
      const found = panel.querySelector<HTMLInputElement>("#next-release-date");
      if (!found) throw new Error("the popover has no date field");
      return found;
    });
    await user.clear(input);
    await user.type(input, "2027-06-18");
    await user.click(panel.querySelector<HTMLElement>("[data-next-release-set]")!);
    const chosen = await wait(() => {
      const found = line(panel);
      if (!found?.textContent?.includes("18 Jun 2027")) {
        throw new Error("the chosen date is not on the line");
      }
      return found;
    });
    expect(chosen.getAttribute("data-next-release")).toBe("override");
    expect(chosen.textContent).not.toContain("(est.)");

    // Saving closes the popover, so Clear opens it again.
    if (!panel.querySelector("[data-next-release-form]")) {
      await user.click(panel.querySelector<HTMLElement>("[data-next-release-open]")!);
    }
    const clear = await wait(() => {
      const button = panel.querySelector<HTMLElement>("[data-next-release-clear]");
      if (!button) throw new Error("no Clear in the form");
      return button;
    });
    await user.click(clear);
    const back = await wait(() => {
      const found = line(panel);
      if (found?.getAttribute("data-next-release") !== "estimate") {
        throw new Error("Clear did not return to the estimate");
      }
      return found;
    });
    // The derived date is what a cleared override reveals.
    expect(back.textContent).toContain(
      `Next release ${printedDate(estimate)} (est.)`,
    );
  }, 120_000);

  it("shows no date at all for a finished run", async () => {
    at(`#/volumes/${doneVolumeId}`);
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    const panel = await volumePanel(view.container, doneVolumeId);

    // The volume opened, and it is the finished one.
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(doneName);
    // A finished series has no ONGOING badge, and the line goes with it: the API may
    // compute an estimate, but promising a next issue for a run that stopped in 2000
    // would be a guess printed as a fact.
    expect(panel.textContent).not.toContain("Next release");
    expect(line(panel)).toBeNull();
  }, 120_000);
});
