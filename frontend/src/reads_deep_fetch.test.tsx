import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { recordFetch, recorded, requireEnv, stopRecording, wait } from "./testUtils";

/**
 * D25, the page half: one click in the Library header runs the reads queue.
 *
 * The server behind this test is real (`LONGBOX_API_BASE`), M27's gate is live (the
 * session cookie is on every call but `/health`) and its ComicVine pages are a
 * recorded fixture, so the click stores the pages the fixture holds. The toast is
 * the assertion: `Fetched 3 read issues` is the planned count and the fetched count
 * agreeing, which is the whole milestone in one sentence.
 *
 * The button is checked in both states — busy while the call is in flight, back to
 * its own label afterwards — because a button that stays busy is a page that looks
 * broken.
 */
const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const planned = Number(process.env.LONGBOX_TEST_PLANNED ?? "0");

function element(root: HTMLElement, selector: string): HTMLElement {
  const found = root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`no element for ${selector}`);
  return found;
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  // Start on the Library: the URL is the address bar's own state, not a leftover.
  window.history.replaceState(null, "", "/index.html#/library");
  recordFetch();
});

afterEach(() => {
  cleanup();
  stopRecording();
});

describe("D25: Deep fetch reads, against the real API", () => {
  it("fetches every unread page from the Library header and says how many", async () => {
    const user = userEvent.setup();
    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);

    // The actions menu is portalled, so its items live under document.body.
    const openReadsMenu = async () => {
      await user.click(screen.getByRole("button", { name: "Library actions" }));
      return wait(() => element(document.body, "[data-deep-fetch-reads]"));
    };

    const button = await openReadsMenu();
    expect(element(button, "[data-menu-label]").textContent).toBe("Deep fetch reads");
    expect(button.getAttribute("aria-busy")).toBe("false");

    await user.click(button);

    await wait(() => {
      const toast = element(view.container, '[data-toast="success"]');
      if (!toast.textContent?.startsWith("Fetched"))
        throw new Error(`the toast did not report the run: ${toast.textContent}`);
    });

    const toast = element(view.container, '[data-toast="success"]');
    expect(toast.textContent).toBe(`Fetched ${planned} read issues`);

    // One call, a plan, and the button is its own label again.
    const posted = recorded.filter((call) => call.url.includes("/reads/deep-fetch"));
    expect(posted).toHaveLength(1);
    expect(posted[0]!.method).toBe("POST");
    expect(posted[0]!.status).toBe(202);

    const again = await openReadsMenu();
    await wait(() => {
      if (again.getAttribute("aria-busy") !== "false")
        throw new Error("the button stayed busy");
    });
    expect(element(again, "[data-menu-label]").textContent).toBe("Deep fetch reads");
    expect(again.getAttribute("aria-busy")).toBe("false");
    expect(screen.getByText("Refresh ongoing")).not.toBeNull();
  }, 240_000);
});
