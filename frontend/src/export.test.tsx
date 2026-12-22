import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchLibrary, setApiBaseUrl } from "./api";
import { LibraryPage } from "./LibraryPage";
import { type RecordedCall as Recorded, recordFetch, recorded, requireEnv, stopRecording } from "./testUtils";

const apiBase = process.env.LONGBOX_API_BASE;
const volumeId = Number(process.env.LONGBOX_TEST_VOLUME);
const volumeName = process.env.LONGBOX_TEST_VOLUME_NAME ?? "";


function calls(method: string, path: string): Recorded[] {
  return recorded.filter(
    (call) =>
      call.method === method && call.url === `${apiBase}${path}`,
  );
}

function panel(container: HTMLElement): HTMLElement {
  const found = container.querySelector<HTMLElement>(
    '[data-view-panel="volume"]',
  );
  if (!found) throw new Error("the volume view did not open");
  return found;
}

/**
 * The card's own link. D18 put the cover editor beside the link as a sibling —
 * a button inside a button is not valid HTML — so `[data-cv-volume]` is now the
 * wrapper around both: clicking the wrapper does nothing, and the card's state
 * flags (`data-enriched`, `data-ongoing`) live on the button it wraps.
 */
function cardLink(card: HTMLElement): HTMLElement {
  // D70: the card's own control is the anchor with the volume's address.
  const link = card.querySelector<HTMLElement>("a[href], button:not([data-cover-edit])");
  if (!link) throw new Error(`the card for ${card.dataset.cvVolume} has no link`);
  return link;
}

// The recorder passes every request through to the real uvicorn process. The
// status in each assertion is the server's, not a stub's.
beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  recordFetch();
});

afterEach(() => {
  cleanup();
  stopRecording();
});

describe("Obsidian export in the volume view, against the real API", () => {
  it("opens the volume, exports the YAML, and shows it copyable", async () => {
    const user = userEvent.setup();
    const view = render(<LibraryPage data={await fetchLibrary()} />);

    // --- Open the volume by filtering the catalogue -----------------------
    await user.click(screen.getByRole("link", { name: "Discover" }));
    const filter = await waitFor(() => {
      const input = view.container.querySelector<HTMLInputElement>(
        "#volume-filter",
      );
      if (!input) throw new Error("no catalogue filter");
      return input;
    });
    await user.type(filter, volumeName);

    const card = await waitFor(
      () => {
        const found = view.container.querySelector<HTMLElement>(
          `[data-cv-volume="${volumeId}"]`,
        );
        if (!found) throw new Error("the volume card never appeared");
        return found;
      },
      { timeout: 15_000 },
    );
    await user.click(cardLink(card));

    const open = await waitFor(
      () => {
        const found = panel(view.container);
        if (!found.textContent?.includes(volumeName)) {
          throw new Error("the volume has not loaded yet");
        }
        return found;
      },
      { timeout: 15_000 },
    );

    // --- Export, from the overflow menu (D4 put it there) ------------------
    const trigger = await waitFor(
      () => {
        const found = open.querySelector<HTMLElement>('[aria-haspopup="menu"]');
        if (!found) throw new Error("no overflow menu");
        return found;
      },
      { timeout: 15_000 },
    );
    await user.click(trigger);
    const button = await waitFor(
      () => {
        const found = Array.from(
          document.querySelectorAll<HTMLElement>('[role="menuitem"]'),
        ).find((item) => item.textContent === "Export YAML");
        if (!found) throw new Error("no export item");
        return found;
      },
      { timeout: 15_000 },
    );
    await user.click(button);

    const exported = await waitFor(
      () => {
        const found = view.container.querySelector<HTMLElement>(
          `[data-export-panel="${volumeId}"]`,
        );
        if (!found) throw new Error("the export panel never opened");
        return found;
      },
      { timeout: 15_000 },
    );

    const hits = calls("GET", `/volumes/${volumeId}/export`);
    expect(hits.length).toBe(1);
    expect(hits[0]?.status).toBe(200);

    const box = exported.querySelector<HTMLTextAreaElement>(
      "[data-export-yaml-text]",
    );
    if (!box) throw new Error("no YAML box");
    const text = box.value;
    expect(text.startsWith("---\n")).toBe(true);
    expect(text.trimEnd().endsWith("---")).toBe(true);
    // The exact key set and order: the owner's Obsidian template (D213).
    const keys = text
      .split("\n")
      .filter((line) => /^[a-z_]+: /.test(line))
      .map((line) => line.split(":")[0]);
    expect(keys).toEqual([
      "title",
      "cover",
      "status",
      "rating",
      "tags",
      "app_url",
    ]);
    expect(text).toContain(`title: "${volumeName}"`);
    expect(text).toContain(`app_url: "`);
    expect(text).toContain(`/#/volumes/${volumeId}`);
    // The fields Longbox cannot fill are printed, empty, in their place — the
    // block is the owner's template, and a missing line is one he would retype.
    for (const mine of ["status", "rating", "tags"]) {
      expect(text).toContain(`${mine}: null`);
    }
    // The summary line the panel prints: the volume's own app address.
    expect(exported.textContent).toContain(`/#/volumes/${volumeId}`);

    // Copy goes through the clipboard when the page has one, and says so
    // otherwise rather than throwing. `userEvent.setup()` installs a clipboard
    // stub, so the success path is the one this run exercises; the kind asserted
    // below is derived from whether a clipboard exists at all.
    await user.click(
      exported.querySelector<HTMLElement>("[data-export-copy]")!,
    );
    const hasClipboard = Boolean(navigator.clipboard?.writeText);
    await waitFor(() => {
      const toast = view.container.querySelector<HTMLElement>("[data-toast]");
      if (!toast) throw new Error("no toast after copy");
      expect(toast.getAttribute("data-toast")).toBe(
        hasClipboard ? "success" : "error",
      );
    });

    // Done closes the block, leaving the volume page where it was.
    await user.click(
      exported.querySelector<HTMLElement>("[data-export-close]")!,
    );
    await waitFor(() => {
      expect(
        view.container.querySelector("[data-export-panel]"),
      ).toBeNull();
      expect(panel(view.container).textContent).toContain(volumeName);
    });

    console.log(
      "REQUESTS " +
        JSON.stringify(
          recorded
            .filter((call) => call.url.includes("/volumes/") || call.url.includes("/library"))
            .map((call) => `${call.method} ${call.url.replace(apiBase ?? "", "")} ${call.status}`),
        ),
    );
  }, 180_000);
});
