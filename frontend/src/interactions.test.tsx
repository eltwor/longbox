import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  fetchLibrary,
  fetchLibraryGallery,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import { cardFooter } from "./lib/library";
import { at, recordFetch, recorded, requireEnv, stopRecording } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
//: Present when the module under test runs a gated server; these two do not.
const token = process.env.LONGBOX_TEST_TOKEN;
const issueId = Number(process.env.LONGBOX_TEST_ISSUE_ID);
const seriesId = Number(process.env.LONGBOX_TEST_SERIES_ID);

function wait<T>(callback: () => T) {
  return waitFor(callback, { timeout: 15_000 });
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  // These two modules run against an ungated test server, so the token is
  // optional here; the gate itself is D3's own module and M27's.
  setSessionToken(token ?? "");
  recordFetch();
});

afterEach(() => {
  cleanup();
  setSessionToken("");
  stopRecording();
});

/** The card's mono footer for one series, as the page draws it. */
async function footerFor(container: HTMLElement, series: number): Promise<string> {
  const card = await wait(() => {
    const found = container.querySelector<HTMLElement>(`[data-volume-card="${series}"]`);
    if (!found) throw new Error(`no card for series ${series}`);
    return found;
  });
  return card.textContent ?? "";
}

describe("reading an issue, and the Library counting it", () => {
  it("marks an issue read on its page and the volume's card follows", async () => {
    const user = userEvent.setup();

    // --- the Library first, so the card's count is known before the read --
    at("#/library");
    const first = render(<LibraryPage data={await fetchLibrary()} />);
    const before = await footerFor(first.container, seriesId);
    const volume = (await fetchLibraryGallery()).volumes.find(
      (item) => item.canonical_series_id === seriesId,
    );
    if (!volume) throw new Error(`series ${seriesId} is not in the gallery`);
    const expectedBefore = cardFooter(volume);
    expect(before).toContain(expectedBefore);
    first.unmount();

    // --- the issue page: the read toggle is the only control that writes --
    at(`#/issues/${issueId}`);
    const second = render(<LibraryPage data={await fetchLibrary()} />);
    const toggle = await wait(() => {
      const found = second.container.querySelector<HTMLElement>(
        `[data-read-toggle="${issueId}"]`,
      );
      if (!found) throw new Error("the issue page drew no read toggle");
      return found;
    });
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    await user.click(toggle);
    await wait(() => {
      const puts = recorded.filter(
        (call) => call.method === "PUT" && call.url === `${apiBase}/issues/${issueId}/read`,
      );
      expect(puts.length).toBe(1);
      expect(puts[0]?.status).toBe(200);
    });
    second.unmount();

    // --- back on the Library: one more read on that volume, from the server
    at("#/library");
    const third = render(<LibraryPage data={await fetchLibrary()} />);
    const after = await footerFor(third.container, seriesId);
    const refreshed = (await fetchLibraryGallery()).volumes.find(
      (item) => item.canonical_series_id === seriesId,
    );
    if (!refreshed) throw new Error("the series left the gallery");
    expect(refreshed.read_count).toBe(volume.read_count + 1);
    expect(after).toContain(cardFooter(refreshed));
    expect(after).not.toContain(expectedBefore);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    third.unmount();

    // --- put the read mark back, so the shelf is as it was ---------------
    at(`#/issues/${issueId}`);
    const fourth = render(<LibraryPage data={await fetchLibrary()} />);
    const toggleAgain = await wait(() => {
      const found = fourth.container.querySelector<HTMLElement>(
        `[data-read-toggle="${issueId}"]`,
      );
      if (!found) throw new Error("the issue page drew no read toggle");
      return found;
    });
    expect(toggleAgain.getAttribute("aria-pressed")).toBe("true");
    await user.click(toggleAgain);
    await wait(() => {
      const deletes = recorded.filter(
        (call) =>
          call.method === "DELETE" && call.url === `${apiBase}/issues/${issueId}/read`,
      );
      expect(deletes.length).toBe(1);
      expect(deletes[0]?.status).toBe(200);
    });

    console.log(`REQUESTS ${JSON.stringify(recorded)}`);
  }, 120_000);
});
