import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import App from "./App";
import { setApiBaseUrl, setSessionToken } from "./api";

/**
 * The gate, through the page, against a real gated server.
 *
 * jsdom is not a browser: Node's fetch has no cookie jar, so the cookie the
 * server sets is never sent back by anything here. That is why the API accepts
 * the same token in `X-Longbox-Token` — the panel keeps it and `api.ts` attaches
 * it, exactly as a browser attaches the cookie. Nothing is stubbed: the 401, the
 * 200 and every read after them come from the uvicorn process.
 *
 * No request bodies are recorded. One of them is the secret, and the milestone
 * says the secret never reaches a log.
 */

const apiBase = process.env.LONGBOX_API_BASE;
const secret = process.env.LONGBOX_TEST_SECRET ?? "";

type Recorded = { method: string; url: string; status: number };

const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

function wait<T>(check: () => T, timeout = 15_000): Promise<T> {
  return waitFor(check, { timeout });
}

beforeEach(() => {
  if (!apiBase) throw new Error("LONGBOX_API_BASE is not set");
  if (!secret) throw new Error("LONGBOX_TEST_SECRET is not set");
  setApiBaseUrl(apiBase);
  setSessionToken("");
  recorded.length = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const response = await realFetch(input as RequestInfo, init);
    recorded.push({
      method: (init?.method ?? "GET").toUpperCase(),
      url: String(input),
      status: response.status,
    });
    return response;
  }) as typeof fetch;
});

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
});

describe("the access gate", () => {
  it("refuses the library, then opens it with the secret", async () => {
    const user = userEvent.setup();
    render(<App />);

    // The first read is refused: the panel, not the shelf. The refusal is the
    // route's own — the Library paints from /library/gallery, and P1 keeps the
    // exact /library path off the wire entirely. Completions are recorded in
    // finish order, not start order, so the gallery is asserted by path and
    // waited for, never by its position in the log.
    const panel = await wait(() => {
      const found = document.querySelector<HTMLElement>("[data-session-panel]");
      if (!found) throw new Error("the gate did not ask for the secret");
      return found;
    });
    await wait(() => {
      const refused = recorded.filter(
        (call) => call.url.endsWith("/library/gallery") && call.status === 401,
      );
      expect(refused.length).toBeGreaterThanOrEqual(1);
    });
    expect(document.querySelector('[data-view="library"]')).toBeNull();

    // A wrong secret keeps the panel up and says so.
    const input = screen.getByLabelText("Session secret");
    await user.type(input, "not-the-secret");
    await user.click(screen.getByRole("button", { name: "Unlock" }));
    await wait(() => {
      const error = document.querySelector<HTMLElement>("[data-session-error]");
      if (!error) throw new Error("a wrong secret said nothing");
      return error;
    });
    expect(panel.isConnected).toBe(true);
    // Nothing of the Library is on screen, not even its volume grid.
    expect(document.querySelector("[data-volume-grid]")).toBeNull();
    expect(document.querySelector("[data-volume-card]")).toBeNull();

    // The right one opens the door and the app remounts: the route retries its
    // own reads with the new token, and the Library's volume cards — the gallery's
    // answer — are the first thing it shows.
    await user.clear(input);
    await user.type(input, secret);
    await user.click(screen.getByRole("button", { name: "Unlock" }));
    await wait(() => {
      const found = document.querySelectorAll("[data-volume-card]");
      if (found.length === 0) throw new Error("the library never arrived");
      return found;
    });
    expect(document.querySelector("[data-session-panel]")).toBeNull();
    // D70: the nav is anchors, so the open view is the one with `aria-current`.
    const current = document
      .querySelector<HTMLElement>('[data-view="library"]')
      ?.getAttribute("aria-current");
    expect(current).toBe("page");

    const session = recorded.filter((call) => call.url.endsWith("/session"));
    expect(session).toHaveLength(2);
    expect(session.map((call) => call.status)).toEqual([401, 200]);
    // P1: the full shelf is never read on this visit — not before the gate, not
    // after it. The gallery is the Library's own read: refused once, answered
    // once the unlock remounts the app. Waited for by path, since the log is in
    // finish order.
    const shelfReads = recorded.filter((call) => call.url.endsWith("/library"));
    expect(shelfReads).toHaveLength(0);
    await wait(() => {
      const galleryReads = recorded.filter((call) =>
        call.url.endsWith("/library/gallery"),
      );
      expect(galleryReads.map((call) => call.status)).toEqual([401, 200]);
    });

    console.log(`REQUESTS ${JSON.stringify(recorded)}`);
  }, 120_000);
});
