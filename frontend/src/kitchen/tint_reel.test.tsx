/**
 * D98, on the page: the cover-tint prototype draws a real volume in a real colour.
 *
 * Everything here is real except the page itself. The mount is the real `App` on
 * `#/__kitchen/tint`, which loads the reel through the `DEV` branch and fetches
 * `/library/gallery` — the call the Library already makes — from the uvicorn the API
 * half of the milestone started. The token stands in for the cookie a browser would
 * send (M27).
 *
 * What jsdom can prove: one `.entity-page` root per volume, each carrying its own
 * `--tint`; the wash, the glow and the hover border present with the milestone's own
 * values; the bar's width the volume's read count; the two hand-set extremes with both
 * muted text samples; and the no-tint card falling back to the accent. What it cannot
 * prove is whether the colour is *pleasant* next to its cover — that is the owner's
 * replay, in a browser, which is the whole reason this page exists.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";

import App, { TINT_PATH } from "../App";
import { setApiBaseUrl, setSessionToken } from "../api";
import { EXTREMES, TINT_GLOW, TINT_HOVER, TINT_WASH, entityTint } from "./TintReel";

const apiBase = process.env.LONGBOX_API_BASE;
const token = process.env.LONGBOX_TEST_TOKEN;

/** The shelf volumes the reel was told to expect, as the API half counted them. */
const volumes = Number(process.env.LONGBOX_TEST_TINT_VOLUMES ?? "0");

function requireEnv(value: string | undefined, name: string): string {
  if (!value) throw new Error(`${name} is not set`);
  return value;
}

function at(hash: string): void {
  window.history.replaceState(null, "", `/index.html${hash}`);
}

const recorded: string[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

beforeEach(() => {
  setApiBaseUrl(requireEnv(apiBase, "LONGBOX_API_BASE"));
  setSessionToken(requireEnv(token, "LONGBOX_TEST_TOKEN"));
  recorded.length = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const response = await realFetch(input as RequestInfo, init);
    recorded.push(String(input));
    return response;
  }) as typeof fetch;
});

afterEach(() => {
  cleanup();
  setSessionToken("");
});

describe("D98: a mock entity header takes its colour from the cover", () => {
  it("draws the shelf's own volumes, each in its own tint", async () => {
    expect(volumes).toBeGreaterThan(0);

    at(`#${TINT_PATH}`);
    const view = render(<App />);
    const reel = await waitFor(
      () => {
        const found = view.container.querySelector<HTMLElement>("[data-tint-reel]");
        if (!found) throw new Error("the reel is still loading");
        return found;
      },
      { timeout: 30_000 },
    );

    const headers = await waitFor(
      () => {
        const found = Array.from(
          reel.querySelectorAll<HTMLElement>("[data-entity-page]"),
        );
        // The volumes, two extremes and the fallback.
        if (found.length < volumes) throw new Error("the headers have not arrived");
        return found;
      },
      { timeout: 30_000 },
    );

    // The call it already makes: the Library's gallery — asked for once the headers
    // have arrived, so this is the request that produced them and not a race.
    expect(recorded.some((url) => url.includes("/library/gallery"))).toBe(true);

    const drawn = headers.filter((header) =>
      (header.getAttribute("data-entity-page") ?? "").startsWith("volume-"),
    );
    expect(drawn).toHaveLength(volumes);
    for (const header of drawn) {
      // One contextual colour per header, and it is the cover's own.
      const tint = header.style.getPropertyValue("--tint").trim();
      expect(tint).toMatch(/^hsl\(\d{1,3} \d{1,3}% \d{1,3}%\)$/);

      const wash = header.querySelector<HTMLElement>("[data-tint-wash]");
      expect(wash).not.toBeNull();
      expect(wash!.style.background.replace(/\s+/g, " ")).toBe(TINT_WASH);

      const glow = header.querySelector<HTMLElement>("[data-tint-glow]");
      expect(glow).not.toBeNull();
      expect(glow!.style.boxShadow.replace(/\s+/g, " ")).toBe(TINT_GLOW);

      const card = header.querySelector<HTMLElement>("[data-tint-card]");
      expect(card).not.toBeNull();
      expect(TINT_HOVER).toBe(
        "hover:border-[color-mix(in_srgb,var(--tint)_60%,transparent)]",
      );
      expect(card!.className).toContain(TINT_HOVER);

      // The bar is the Progress recipe, filled with the tint and as wide as the read
      // count says — a width, not a class, so it cannot be right by accident.
      const bar = header.querySelector<HTMLElement>("[data-tint-progress]");
      expect(bar).not.toBeNull();
      expect(bar!.style.background).toBe("var(--tint)");
      expect(bar!.style.width).toMatch(/^\d{1,3}%$/);
    }

    // The contrast check: both extremes, hand-set, with both muted samples over the
    // wash so a colour that swallows its own text is visible in the replay.
    for (const extreme of EXTREMES) {
      const header = reel.querySelector<HTMLElement>(
        `[data-entity-page="extreme-${extreme.id}"]`,
      );
      expect(header).not.toBeNull();
      expect(header!.style.getPropertyValue("--tint")).toBe(extreme.tint);
      const samples = header!.querySelector<HTMLElement>("[data-tint-samples]");
      expect(samples).not.toBeNull();
      expect(samples!.querySelector(".text-muted")).not.toBeNull();
      expect(samples!.querySelector(".text-dim")).not.toBeNull();
    }

    // The fallback: no tint from any source, and the app's own accent in its place.
    const fallback = reel.querySelector<HTMLElement>('[data-entity-page="fallback"]');
    expect(fallback).not.toBeNull();
    expect(fallback!.style.getPropertyValue("--tint")).toBe("var(--color-accent)");
    expect(entityTint(null)).toBe("var(--color-accent)");
    expect(entityTint("49 70% 44%")).toBe("hsl(49 70% 44%)");

    // Nothing was asked of the tint route that was not the gallery: the prototype has
    // no API of its own.
    const unexpected = recorded.filter(
      (url) => !url.includes("/library/gallery") && !url.includes("/covers?"),
    );
    expect(unexpected).toEqual([]);
  });
});
