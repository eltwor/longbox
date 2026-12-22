/**
 * D43, on the page: the counter while a pass runs, and the toast when it ends.
 *
 * The click below really fetches: the Python half of this pair starts a uvicorn whose
 * ComicVine pages are a recorded fixture of thirty issues, so one `Deep fetch` is a
 * full slice of 25 calls and 25 commits. That is what makes the counter observable —
 * the POST returns the plan, the pass runs on the server, and the page's first look at
 * `GET /fetches/status` finds it still running.
 *
 * Nothing is stubbed: the mount, the routes and every request are the real ones, and
 * only M27's cookie is stood in for by the token header a browser would not need.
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
const batch = Number(process.env.LONGBOX_TEST_BATCH ?? "0");

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("the counter against the real API", () => {
  it("prints Fetching… n of 25 while the pass runs, then the completion toast", async () => {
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

    // The action lives in the page's menu, as D14 put it.
    await user.click(screen.getByRole("button", { name: "Volume actions" }));
    const deepFetch = await wait(() => {
      const item = Array.from(
        document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      ).find(
        (candidate) =>
          candidate.querySelector("[data-menu-label]")?.textContent === "Deep fetch",
      );
      if (!item) throw new Error("the menu has no Deep fetch item");
      return item;
    });
    await user.click(deepFetch);

    // D88: the item opens the picker, ticked on everything a plain click used to
    // plan. This test is about the counter, so it takes the whole queue and presses
    // the pass — the picker's own narrowing has its own spec
    // (`src/volume_deep_range.test.tsx`).
    const picker = await wait(() => {
      const found = panel.querySelector<HTMLElement>("[data-deep-picker]");
      if (!found) throw new Error("Deep fetch opened no picker");
      return found;
    });
    const pass = picker.querySelector<HTMLElement>("[data-deep-fetch-picked]");
    if (!pass) throw new Error("the picker has no fetch button");
    await user.click(pass);

    // The server is counting; the page reads it. The denominator is the pass, not the
    // queue: this volume has 200 issues and one click asks for 25 of them.
    const counter = await wait(() => {
      const found = panel.querySelector<HTMLElement>("[data-fetch-progress]");
      if (!found) throw new Error("no counter while the pass runs");
      return found;
    });
    expect(counter.textContent).toMatch(new RegExp(`^Fetching… \\d+ of ${batch}$`));
    expect(counter.getAttribute("data-fetch-scope")).toBe("volume");

    // And the end of the pass says so, with the number it fetched — the count the
    // page only knows because it followed the job.
    await wait(
      () => screen.getByText(`Fetched details for ${batch} issues`),
      60_000,
    );
    // The counter belongs to a running pass only: it goes when the pass does.
    await wait(() => {
      if (panel.querySelector("[data-fetch-progress]")) {
        throw new Error("the counter outlived the pass");
      }
      return true;
    });
  }, 180_000);
});
