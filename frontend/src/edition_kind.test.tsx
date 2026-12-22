/**
 * D12's page half: the Editions badge prints the derived kind, not the binding.
 *
 * jsdom against the real server with M27's gate live. Two books are owned for this
 * run by the Python driver — The 52 Omnibus (1,224 pages, so size alone would call it
 * a compendium) and a six-issue trade — and the Owned row's badge is read from the
 * DOM. Nothing is stubbed: the label is the one the server sent, which is the whole
 * point of deriving the kind in SQL.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  fetchLibrary,
  fetchOwnedEditions,
  setApiBaseUrl,
  setSessionToken,
} from "./api";
import { LibraryPage } from "./LibraryPage";
import { recordFetch, recorded, requireEnv, stopRecording, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const omnibusId = Number(process.env.LONGBOX_TEST_OMNIBUS ?? "0");
const omnibusTitle = process.env.LONGBOX_TEST_OMNIBUS_TITLE ?? "";
const tradeTitle = process.env.LONGBOX_TEST_TRADE_TITLE ?? "";

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  window.history.replaceState(null, "", "/index.html#/editions");
  recordFetch();
});

afterEach(() => {
  cleanup();
  stopRecording();
});

describe("D12: the derived kind on the Editions page", () => {
  it("labels a collection by its kind and a single issue by its binding", async () => {
    const user = userEvent.setup();
    // The driver owned these two books for this run: the page can only say what the
    // server holds, so the server is asked first.
    const ownedNow = await fetchOwnedEditions();
    expect(ownedNow.owned_total).toBeGreaterThanOrEqual(2);
    const library = await fetchLibrary();
    const view = render(<LibraryPage data={library} />);

    await user.click(await screen.findByRole("link", { name: "Editions" }));
    const panel = await wait(() => {
      const found = view.container.querySelector<HTMLElement>('[data-view-panel="editions"]');
      if (!found) throw new Error("the editions page did not render");
      return found;
    });

    // Owned is the default tab, and the two books are owned for this run.
    const omnibusRow = await wait(() => {
      const rows = Array.from(
        panel.querySelectorAll<HTMLElement>('[data-component="MasterRow"]'),
      );
      const found = rows.find((row) =>
        (row.textContent ?? "").includes(omnibusTitle),
      );
      if (!found) throw new Error(`${omnibusTitle} is not in the Owned list`);
      return found;
    });

    // The badge is the State badge recipe's own word, and it is the derived one:
    // the book's binding is hardcover and its page count says compendium.
    const badge = omnibusRow.querySelector<HTMLElement>("[data-kind-badge]");
    expect(badge).not.toBeNull();
    expect(badge!.dataset.kindBadge).toBe("Omnibus");
    expect(omnibusRow.textContent).toContain("Omnibus");
    expect(omnibusRow.textContent).not.toContain("Hardcover");

    const tradeRow = await wait(() => {
      const rows = Array.from(
        panel.querySelectorAll<HTMLElement>('[data-component="MasterRow"]'),
      );
      const found = rows.find((row) => (row.textContent ?? "").includes(tradeTitle));
      if (!found) throw new Error(`${tradeTitle} is not in the Owned list`);
      return found;
    });
    const tradeBadge = tradeRow.querySelector<HTMLElement>("[data-kind-badge]");
    expect(tradeBadge!.dataset.kindBadge).toBe("Trade");

    // Opening the trade reads the same word from the pane's own mono line.
    await user.click(tradeRow);
    await wait(() => {
      const text = panel.textContent ?? "";
      if (!/trade · owned · \d+ read · \d+ total/.test(text))
        throw new Error("the pane's mono line does not state the derived kind");
    });

    // The badge came from the server, so the page asked for it: /editions/owned.
    expect(recorded.some((call) => call.url.endsWith("/editions/owned"))).toBe(true);

    console.log(`REQUESTS ${JSON.stringify(recorded)}`);
  }, 240_000);
});
