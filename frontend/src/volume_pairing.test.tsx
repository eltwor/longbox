/**
 * D82, on the page: the issues a runtime fetch stored link, and an unpaired volume
 * says how many series it considered.
 *
 * The defect this pins is the owner's `#/volumes/4564`: a volume whose issues were
 * fetched at runtime had no crosswalk row, so its issues had no canonical row, and the
 * page drew them as plain text — no href, and a read toggle with no id to write. The
 * server now creates the canonical row for every stored issue (D82's first half), so
 * the card links whatever the matcher decides.
 *
 * The second half is the sentence under the header: an unpaired volume with candidates
 * prints `unpaired · N candidates`, which is the page saying why its series block is
 * empty instead of leaving the reader to guess.
 *
 * Nothing is stubbed: the mount and every request are the real ones, against the same
 * uvicorn the API half of the milestone ran.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";

import { fetchLibrary, setApiBaseUrl } from "./api";
import { LibraryPage } from "./LibraryPage";
import { at, requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const volumeId = Number(process.env.LONGBOX_TEST_VOLUME ?? "0");
const issueCount = Number(process.env.LONGBOX_TEST_VOLUME_ISSUES ?? "0");
const candidateCount = Number(process.env.LONGBOX_TEST_CANDIDATES ?? "0");
const decision = process.env.LONGBOX_TEST_DECISION ?? "";

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
});

afterEach(() => {
  cleanup();
});

describe("D82: a fetched volume's issues open, paired or not", () => {
  it("links every stored issue and states the candidates it could not pick", async () => {
    expect(volumeId).toBeGreaterThan(0);
    expect(issueCount).toBeGreaterThan(0);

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

    // Every stored issue is a door: the number and the title both point at the issue
    // page, and the set of distinct addresses is the volume's whole issue list.
    const hrefs = new Set(
      Array.from(
        panel.querySelectorAll<HTMLAnchorElement>('a[href^="#/issues/"]'),
      ).map((link) => link.getAttribute("href") ?? ""),
    );
    expect(hrefs.size).toBe(issueCount);

    const status = await wait(() => {
      const found = panel.querySelector<HTMLElement>("[data-pairing-status]");
      if (!found) throw new Error("the page does not state its pairing");
      return found;
    });
    expect(status.getAttribute("data-pairing-status")).toBe(decision);
    expect(status.textContent).toMatch(
      new RegExp(`unpaired · ${candidateCount} candidates`),
    );
  });
});
