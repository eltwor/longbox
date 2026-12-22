/**
 * D83, on the page: a refreshed volume's issues are doors before any deep fetch.
 *
 * The defect D82 left: the canonical rows came from the deep fetch's pairing hook, so
 * a volume the owner refreshed and left alone — the `#/volumes/4564` shape — stored its
 * issue list and drew every card as plain text. The refresh route now creates the
 * canonical row for each stored issue itself, and this file is the page's half of that
 * pin: the volume has never been deep-fetched, and still every card carries an
 * `#/issues/` href.
 *
 * D117 added the matcher to the same route, so the page does print a verdict now — an
 * unpaired one, with the candidates behind it. The doors are still the refresh's own
 * work, which is what the first half of this file asserts.
 *
 * Nothing is stubbed. The mount is the real `LibraryPage`, every request goes to the
 * uvicorn the API half of the milestone started, and the token stands in for the cookie
 * a browser would send (M27).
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
const issueCount = Number(process.env.LONGBOX_TEST_VOLUME_ISSUES ?? "0");

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
});

describe("D83: a refreshed volume's issues open without a deep fetch", () => {
  it("links every stored issue, unpaired and never deep-fetched", async () => {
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

    // D117: the refresh asks the matcher, so a verdict is on the page — the closed
    // gate, not a pair. The links above are the refresh's own work either way.
    const status = panel.querySelector<HTMLElement>("[data-pairing-status]");
    expect(status).not.toBeNull();
    expect(status?.getAttribute("data-pairing-status")).not.toBe("auto");

    // --- D144: the refresh says what the pairing decided ----------------------
    // The owner's report was the toast, not the chip: "fetch completed" over a volume
    // whose pairing had landed. One line back, in the record's own words, whichever
    // verdict this volume gets — a pass that pairs says which series, a pass that does
    // not says why and how many candidates it weighed.
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Actions" }));
    const item = await wait(() => {
      const found = Array.from(
        document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      ).find(
        (candidate) =>
          candidate.querySelector("[data-menu-label]")?.textContent ===
          "Refresh issue list from ComicVine",
      );
      if (!found) throw new Error("the menu has no refresh item");
      return found;
    });
    await user.click(item);

    const toast = await wait(() => {
      const box = document.querySelector<HTMLElement>("[data-toast]");
      if (!box) throw new Error("the refresh printed nothing");
      if (!/^(Paired to |Still CV-only: )/.test(box.textContent ?? "")) {
        throw new Error(`the refresh printed ${box.textContent}`);
      }
      return box;
    });
    expect(toast.getAttribute("data-toast")).toBe("success");
  }, 120_000);
});
