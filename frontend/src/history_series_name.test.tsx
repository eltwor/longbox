/**
 * D84, on the page: History prints the name the catalogue gave a volume, not the
 * projection's placeholder.
 *
 * The case is the owner's own — cv 4564, "Robin II: The Joker's Wild!", paired by D81's
 * apply. `sync_canonical` named its series from `cv.volume`, which holds no row for that
 * volume, so the row read `CV volume 4564`; the first marked read would have printed
 * that under November. The projection now falls back to `cv.catalog_volume` before the
 * placeholder, and the row's label is the book's real name.
 *
 * Nothing is stubbed: the mount is the real `LibraryPage`, every request goes to the
 * uvicorn the API half of the milestone started, and the token stands in for the cookie
 * a browser would send (M27).
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
//: D84: the group key History uses (`volume-<canonical series id>`) …
const group = process.env.LONGBOX_TEST_GROUP ?? "";
//: … the name it must print, and the placeholder it must not.
const label = process.env.LONGBOX_TEST_LABEL ?? "";
const placeholder = process.env.LONGBOX_TEST_PLACEHOLDER ?? "";

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("D84: a volume group is named the way the catalogue names it", () => {
  it("prints the book's real name and never the projection's placeholder", async () => {
    expect(group).not.toBe("");
    expect(label).not.toBe("");

    const user = userEvent.setup();
    const view = render(<LibraryPage data={await fetchLibrary()} />);
    await user.click(screen.getByRole("link", { name: "History" }));
    const panel = await wait(() => {
      const found = view.container.querySelector<HTMLElement>(
        '[data-view-panel="history"]',
      );
      if (!found) throw new Error("History is still loading");
      return found;
    });

    const row = await wait(() => {
      const found = panel.querySelector<HTMLElement>(
        `[data-history-group="${group}"]`,
      );
      if (!found) throw new Error(`History has no row for ${group}`);
      return found;
    });
    expect(row.getAttribute("data-history-label")).toBe(label);
    expect(row.textContent).toContain(label);

    // The whole page: the placeholder the projection used to write is nowhere.
    expect(panel.textContent).not.toContain(placeholder);
    // The row is still a door and still has its action.
    const link = row.querySelector<HTMLAnchorElement>("[data-volume-link]");
    expect(link?.getAttribute("href")).toBe(
      `#/volumes/${process.env.LONGBOX_TEST_VOLUME ?? ""}`,
    );
    expect(row.querySelector('button[aria-label="Read via"]')).not.toBeNull();
  });
});
