/**
 * D125, the jsdom half: `#/pending` against the real API.
 *
 * Three sections, a pill per entry with the address that entity already has, and two
 * actions: "Fetch page" (the D87 issue route, one recorded ComicVine page) and
 * "Match" (D121's pair route, local data). No fetch stub and no fixture payload — the
 * token stands in for the cookie a browser would send (M27), which is why both POSTs
 * also prove the gate.
 *
 * The order is the claim: the read-and-empty issue is fetched, and only then is the
 * volume matched. Each success sends the page back to `/pending`, so an entry that has
 * been answered leaves the list while the test watches.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { requireEnv } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const volumeId = Number(process.env.LONGBOX_TEST_PENDING_VOLUME);
const label = process.env.LONGBOX_TEST_PENDING_LABEL ?? "";

function wait<T>(callback: () => T) {
  return waitFor(callback, { timeout: 30_000 });
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  window.location.hash = "#/pending";
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

/** The rows of one section, in the page's own order. */
function rows(panel: HTMLElement, section: string): HTMLElement[] {
  return [
    ...panel.querySelectorAll<HTMLElement>(
      `[data-pending-section="${section}"] [data-pending-row]`,
    ),
  ];
}

describe("D125: the Pending page", () => {
  it("lists three sections, links every pill, and answers both actions", async () => {
    const user = userEvent.setup();
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const panel = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="pending"]',
      );
      if (!found) throw new Error("the pending view did not render");
      return found;
    });

    // Three sections, each with the server's count beside its heading.
    for (const section of ["volumes", "issues", "missing"]) {
      const count = await wait(() => {
        const found = panel.querySelector<HTMLElement>(
          `[data-pending-count="${section}"]`,
        );
        if (!found) throw new Error(`the ${section} section has no count`);
        return found;
      });
      expect(Number(count.textContent)).toBeGreaterThanOrEqual(0);
    }

    // A volume pill is the volume's own address, and its Match button names the same
    // volume: the id the reader cannot see is the one the action uses.
    const volumeRow = await wait(() => {
      const found = panel.querySelector<HTMLElement>(
        `[data-pending-row="volume:${volumeId}"]`,
      );
      if (!found) throw new Error(`volume ${volumeId} is not listed`);
      return found;
    });
    const volumePill = volumeRow.querySelector("a");
    expect(volumePill?.getAttribute("href")).toBe(`#/volumes/${volumeId}`);
    const match = volumeRow.querySelector<HTMLButtonElement>(
      '[data-pending-action="match"]',
    );
    expect(match?.textContent).toBe("Match");
    expect(match?.getAttribute("data-pending-volume")).toBe(String(volumeId));

    // The read issue with nothing behind it, by its label.
    const missingRow = await wait(() => {
      const found = rows(panel, "missing").find((row) =>
        (row.textContent ?? "").includes(label),
      );
      if (!found) throw new Error(`${label} is not listed as read and empty`);
      return found;
    });
    const fetch = missingRow.querySelector<HTMLButtonElement>(
      '[data-pending-action="fetch"]',
    );
    expect(fetch?.textContent).toBe("Fetch page");
    const issueId = fetch?.getAttribute("data-pending-issue");
    // One id, two places: the pill's address and the button's action agree.
    expect(missingRow.querySelector("a")?.getAttribute("href")).toBe(
      `#/issues/${issueId}`,
    );

    // --- Fetch page: one recorded call, then the entry leaves -----------------
    await user.click(fetch!);
    await wait(() => {
      if (rows(panel, "missing").some((row) => (row.textContent ?? "").includes(label))) {
        throw new Error("the fetched issue is still listed as read and empty");
      }
      return true;
    });

    // D144: what the press answered, in the server's own words — the row that left took
    // its line with it, so the footer keeps the sentence. Before this the page said
    // "Page fetched" and nothing about the pairing the same pass had just written.
    const answered = await wait(() => {
      const line = panel.querySelector<HTMLElement>('[data-pending-outcome="last"]');
      if (!line) throw new Error("the page does not print what the fetch answered");
      return line;
    });
    expect(answered.textContent ?? "").toMatch(/^(Paired to |Still CV-only: )/);

    // --- Match: the pair route, then the volume leaves ------------------------
    await user.click(match!);
    await wait(() => {
      const still = panel.querySelector(`[data-pending-row="volume:${volumeId}"]`);
      if (still) throw new Error("the matched volume is still listed");
      return true;
    });

    // D144 (d): and the volume page says so on the next visit, with no reload. The
    // cached CV-only body above has to be gone, or the badge would come back.
    await wait(() => {
      const line = panel.querySelector<HTMLElement>('[data-pending-outcome="last"]');
      if (!line || !(line.textContent ?? "").startsWith("Paired to ")) {
        throw new Error(`the match printed ${line?.textContent ?? "nothing"}`);
      }
      return line;
    });
    window.location.hash = `#/volumes/${volumeId}`;
    const volume = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="volume"]',
      );
      if (!found || found.getAttribute("data-fetched") !== "true") {
        throw new Error("the volume page is still loading");
      }
      return found;
    });
    expect(volume.querySelector("[data-cv-only]")).toBeNull();
  }, 120_000);
});

/**
 * D222: the pair field left this page.
 *
 * The owner's words: "having that field everywhere is fucking annoying. It shouldn't be
 * in pending page." Section 2 is still the list of issues with no GCD match, so it still
 * says which rows want an answer — the rows are plain link rows again, and the answer
 * lives on the issue's own page, where the issue is.
 *
 * The pytest half pairs the same row through the route and watches the list shrink, so
 * "the list is honest" and "the pair empties it" are both pinned, one on each side.
 */
describe("D222: the Pending rows are links, not forms", () => {
  const pairIssue = Number(process.env.LONGBOX_TEST_PAIR_GCD_ISSUE ?? "0");

  it("lists the GCD-less issue as a plain link row with no pair field", async () => {
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    const panel = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="pending"]',
      );
      if (!found) throw new Error("the pending view did not render");
      return found;
    });

    const row = await wait(() => {
      const found = panel.querySelector<HTMLElement>(
        `[data-pending-row="issue:${pairIssue}"]`,
      );
      if (!found) throw new Error(`issue ${pairIssue} is not listed as GCD-less`);
      return found;
    });

    // The row is a door: its pill still carries the issue's own address.
    expect(row.querySelector("a")?.getAttribute("href")).toBe(`#/issues/${pairIssue}`);

    // ... and it holds no field and no submit — not on this row, not on any row.
    expect(row.querySelector("[data-pair-issue-field]")).toBeNull();
    expect(row.querySelector("[data-pair-issue-input]")).toBeNull();
    expect(row.querySelector("[data-pair-issue-submit]")).toBeNull();
    expect(panel.querySelector("[data-pair-issue-input]")).toBeNull();
    expect(panel.querySelector("[data-issue-pair-gcd]")).toBeNull();
    expect(panel.querySelector('[role="dialog"]')).toBeNull();

    // D218's action is untouched: the volume is still dismissable from this page.
    const ignore = row.querySelector<HTMLElement>(
      '[data-pending-action="ignore-volume"]',
    );
    if (ignore) expect(ignore.textContent).toBe("Ignore this volume");
  }, 120_000);
});
