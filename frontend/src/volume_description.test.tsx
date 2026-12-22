/**
 * D44, on the page: the fetch hints in the menu, and the description's pencil.
 *
 * Both halves are driven against the real API. The hints come from the volume
 * payload's `cv_state` — the same numbers the deep fetch and the enrich route plan
 * from — so a menu that said "all issues fetched" over a button that would still ask
 * for a page would fail here. The prose line is the catalogue's first paragraph, cut
 * out of the HTML server-side: the second paragraph's sentence must not appear
 * anywhere on the page, and no tag may leak.
 *
 * Nothing is stubbed: the mount, the routes and every request are the real ones, and
 * only M27's cookie is stood in for by the token header a browser would not need.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl, setSessionToken } from "./api";
import { LibraryPage } from "./LibraryPage";
import { at, requireEnv, wait } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;
const menus: {
  id: number;
  details_hint: string;
  deep_hint: string;
  details_disabled: boolean;
  deep_disabled: boolean;
}[] = JSON.parse(process.env.LONGBOX_TEST_MENUS ?? "[]");
const volumeId = Number(process.env.LONGBOX_TEST_VOLUME ?? "0");
const seriesId = Number(process.env.LONGBOX_TEST_SERIES ?? "0");
const prose = process.env.LONGBOX_TEST_PROSE ?? "";
const secondParagraph = process.env.LONGBOX_TEST_SECOND ?? "";
const override = process.env.LONGBOX_TEST_OVERRIDE ?? "";

async function mountVolume(id: number): Promise<HTMLElement> {
  at(`#/volumes/${id}`);
  const view = render(<LibraryPage data={await fetchLibrary()} />);
  return wait(() => {
    const found = view.container.querySelector<HTMLElement>('[data-view-panel="volume"]');
    if (!found || found.getAttribute("data-fetched") !== "true") {
      throw new Error("the volume page is still loading");
    }
    return found;
  });
}

function menuItem(panel: HTMLElement, label: string): HTMLElement {
  const found = Array.from(
    document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
  ).find((item) => item.querySelector("[data-menu-label]")?.textContent === label);
  if (!found) throw new Error(`the menu has no ${label} item`);
  return found;
}

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("D44: the fetch state the menu states", () => {
  it("prints each fetch's state and disables the ones that would do nothing", async () => {
    const user = userEvent.setup();
    expect(menus.length).toBeGreaterThanOrEqual(3);

    for (const entry of menus) {
      const panel = await mountVolume(entry.id);
      await user.click(screen.getByRole("button", { name: "Volume actions" }));

      const details = await wait(() => menuItem(panel, "Fetch volume details"));
      expect(within(details).getByText(entry.details_hint)).not.toBeNull();
      expect(details).toHaveProperty("disabled", entry.details_disabled);

      const deep = menuItem(panel, "Deep fetch");
      expect(within(deep).getByText(entry.deep_hint)).not.toBeNull();
      expect(deep).toHaveProperty("disabled", entry.deep_disabled);

      // The hint is the mono meta role, never a second sentence in the label.
      const hint = deep.querySelector("[data-menu-hint]");
      expect(hint?.className).toContain("font-mono");
      cleanup();
    }
  }, 240_000);
});

describe("D44: the description on the page", () => {
  it("prints the first paragraph only, and hands the line to the pencil", async () => {
    const user = userEvent.setup();
    const panel = await mountVolume(volumeId);

    // The line is the catalogue's first paragraph, as prose — DESIGN.md section 6:
    // clamped to three lines while collapsed, Show more/Show less on actual
    // overflow, and the description editor alongside.
    const line = await wait(() => {
      const found = panel.querySelector<HTMLElement>("[data-entity-prose]");
      if (!found) throw new Error("the header prints no prose line");
      return found;
    });
    expect(line.textContent).toBe(prose);
    for (const token of [
      "text-sm",
      "leading-relaxed",
      "text-muted",
      "[overflow-wrap:anywhere]",
      "line-clamp-3",
    ]) {
      expect(line.className).toContain(token);
    }
    expect(line.textContent).not.toContain("<");

    // The clamp's toggle appears only on actual overflow: this line fits, so no
    // Show more/Show less button is rendered (jsdom measures no overflow), and the
    // description editor sits alongside the line in the prose row.
    const proseRow = line.closest<HTMLElement>("[data-entity-prose-row]");
    expect(proseRow).not.toBeNull();
    expect(
      within(proseRow as HTMLElement).queryByText(/^Show (more|less)$/),
    ).toBeNull();

    // The second paragraph is not on the page at all: one <p>, not a synopsis.
    expect(panel.textContent).not.toContain(secondParagraph);

    // The pencil sits beside the line, in the header, and is not inside it.
    const pencil = panel.querySelector<HTMLElement>(`[data-description-edit="${seriesId}"]`);
    expect(pencil).not.toBeNull();
    expect(line.contains(pencil)).toBe(false);
    expect(proseRow?.contains(pencil as HTMLElement)).toBe(true);
    // D50: the glyph is the Ionic set's, which draws on a 512 square — Font Awesome's
    // edit is 576 wide, so this one number tells the two families apart.
    const glyph = pencil?.querySelector("svg");
    expect(glyph).not.toBeNull();
    expect(glyph?.getAttribute("viewBox")).toBe("0 0 512 512");

    // Write the owner's words: the line becomes them.
    await user.click(pencil as HTMLElement);
    const field = await wait(() => {
      const found = document.querySelector<HTMLTextAreaElement>(
        "[data-description-field]",
      );
      if (!found) throw new Error("the editor did not open");
      return found;
    });
    // The field opens on the owner's words, which are none: the catalogue's paragraph
    // is not copied into an override by opening the editor.
    expect(field.value).toBe("");
    await user.type(field, override);
    // D56: every keystroke survives. The field is seeded before it is shown, so the
    // read that brings the owner's words cannot land on top of what the reader typed —
    // which is what it did: the first character went missing and the line saved short.
    expect(field.value).toBe(override);
    await user.click(document.querySelector<HTMLElement>("[data-description-save]")!);

    await wait(() => {
      const found = panel.querySelector<HTMLElement>("[data-entity-prose]");
      if (found?.textContent !== override) {
        throw new Error(`the line still reads ${found?.textContent}`);
      }
      return found;
    });

    // Clear hands the volume back to the catalogue: the paragraph returns.
    await user.click(
      panel.querySelector<HTMLElement>(`[data-description-edit="${seriesId}"]`)!,
    );
    const reopened = await wait(() => {
      const found = document.querySelector<HTMLTextAreaElement>(
        "[data-description-field]",
      );
      if (!found) throw new Error("the editor did not reopen");
      return found;
    });
    await wait(() => {
      if (reopened.value !== override) {
        throw new Error(`the field did not open on the override: ${reopened.value}`);
      }
      return true;
    });
    await user.click(document.querySelector<HTMLElement>("[data-description-clear]")!);

    await wait(() => {
      const found = panel.querySelector<HTMLElement>("[data-entity-prose]");
      if (found?.textContent !== prose) {
        throw new Error(`the line did not return to the catalogue: ${found?.textContent}`);
      }
      return found;
    });
  }, 240_000);
});
