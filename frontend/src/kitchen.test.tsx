import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act, cleanup, fireEvent, render, waitFor } from "@testing-library/react";

import App, { KITCHEN_PATH, MOTION_PATH } from "./App";
import {
  KITCHEN_COMPONENTS,
  KITCHEN_LAYOUTS,
  KITCHEN_PATTERNS,
} from "./kitchen/Kitchen";
import { DURATION_TOKENS, MOTION_DEMOS, SLOW_FACTOR, tokenProperty } from "./kitchen/MotionReel";
import { durationMs } from "./lib/motion";
import { setApiBaseUrl, setSessionToken } from "./api";
import { clearMotionLog } from "./dev/motionLog";
import { forceReducedMotion } from "./lib/motion";
import {
  buttonIconRound,
  cardGrid,
  figureStripNumber,
  figures,
  heroTitle,
  label,
  mono,
  pageTitle,
  proseLine,
  sectionTitle,
  volumeGrid,
} from "./components/ui/kit";
import { at, wait } from "./testUtils";

/**
 * D1 done-check: the kitchen route shows every component at three widths.
 *
 * jsdom is not a browser — it has no layout engine, so "mobile width" here means
 * the kit is rendered inside a 360px-bounded column and every component survives
 * it. What is measured is what jsdom can measure: the layout wrappers and their
 * grid classes, one `data-component` per component per pass, and the absence of a
 * single API request.
 *
 * The server is real (uvicorn, started by tests/test_kitchen.py) and the kitchen
 * makes no call to it. That is the assertion, not an omission: the kit takes plain
 * props, so a fetch would mean a component had grown a data layer.
 */

const apiBase = process.env.LONGBOX_API_BASE;

type Recorded = { method: string; url: string };

const recorded: Recorded[] = [];
const realFetch = globalThis.fetch.bind(globalThis);

/**
 * D27 measures the scroll arrows, and jsdom has no layout engine: every element
 * reports `scrollWidth === clientWidth === 0`, so a row never overflows and the
 * arrows never mount. These two getters are the row's own comparison, defined for
 * the duration of a test and deleted afterwards — not a stub of ScrollRow.
 */
function measureAsOverflowing(): void {
  Object.defineProperty(HTMLElement.prototype, "scrollWidth", {
    configurable: true,
    get: () => 900,
  });
  Object.defineProperty(HTMLElement.prototype, "clientWidth", {
    configurable: true,
    get: () => 300,
  });
}

function stopMeasuring(): void {
  Reflect.deleteProperty(HTMLElement.prototype, "scrollWidth");
  Reflect.deleteProperty(HTMLElement.prototype, "clientWidth");
}

beforeEach(() => {
  if (!apiBase) throw new Error("LONGBOX_API_BASE is not set");
  setApiBaseUrl(apiBase);
  setSessionToken("");
  recorded.length = 0;
  measureAsOverflowing();
  // D90: the reel's ring demo asks the scroller to scroll a card into view, and jsdom
  // has no scrolling at all. The call is the only thing there is to observe, so the
  // shim records nothing and simply exists — the same one `test_volume_page.py` uses.
  Element.prototype.scrollIntoView = function scrollIntoView() {};
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    recorded.push({ method: (init?.method ?? "GET").toUpperCase(), url: String(input) });
    return realFetch(input as RequestInfo, init);
  }) as typeof fetch;
});

afterEach(() => {
  cleanup();
  stopMeasuring();
  Reflect.deleteProperty(Element.prototype, "scrollIntoView");
  globalThis.fetch = realFetch;
  // D57: the kitchen's motion switch is external state, like the route.
  forceReducedMotion(null);
  clearMotionLog();
  at("#/library");
});

describe("the component kitchen", () => {
  it("renders every component at 2 and 5 columns and at mobile width", async () => {
    at(`#${KITCHEN_PATH}`);
    const view = render(<App />);

    const kitchen = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-kitchen]");
      if (!found) throw new Error("the kitchen route did not render");
      return found;
    });

    // Three layout passes, each with the grid the label promises.
    const passes = Array.from(
      kitchen.querySelectorAll<HTMLElement>("[data-layout]"),
    );
    expect(passes.map((pass) => pass.getAttribute("data-layout"))).toEqual([
      ...KITCHEN_LAYOUTS,
    ]);

    // D27: a pass is a *width*. Each used to be a grid with exactly one child —
    // the whole sample stream — so the 5-column pass handed it one column (about
    // 290px at 2xl) and every card inside was drawn a fifth of the window wide.
    // The card grids inside the samples are what respond; the pass only sets how
    // much room they get, and no pass may constrain the stream to a slice of
    // itself.
    const [two, five, mobile] = passes;
    for (const pass of passes) {
      expect(pass.className).not.toContain("grid-cols");
      expect(pass.className).toContain("space-y-6");
      // D29: a pass is a container, so the rules inside it answer its width and a
      // 360px pass behaves like a phone even on a wide screen.
      expect(pass.className).toContain("@container");
    }
    expect(two.className).toContain("md:w-1/2");
    expect(five.className).not.toContain("w-[360px]");
    expect(five.className).not.toContain("md:w-1/2");
    // The phone column is bounded, so a component that needs width has to wrap
    // rather than stretch.
    expect(mobile.className).toContain("w-[360px]");

    // ... and the card grids inside the samples are still the responsive ones.
    const cardGrids = Array.from(five.querySelectorAll<HTMLElement>("[data-kit-grid]"));
    expect(cardGrids.length).toBeGreaterThan(0);
    const shelf = cardGrids.find((grid) => grid.getAttribute("data-kit-grid") === "card")!;
    expect(shelf.className).toBe(cardGrid);
    for (const gridClass of [
      "grid",
      "grid-cols-2",
      "gap-4",
      "@min-[48rem]:grid-cols-3",
      "@min-[80rem]:grid-cols-4",
      "@min-[96rem]:grid-cols-5",
    ]) {
      expect(shelf.className).toContain(gridClass);
    }
    // ... and never the window: a `md:`/`2xl:` grid asked a 360px column for five
    // cards and drew them 60px wide.
    expect(shelf.className).not.toContain("md:grid-cols");
    expect(shelf.className).not.toContain("2xl:grid-cols");

    // Every component, once per pass.
    for (const pass of passes) {
      const found = new Set(
        Array.from(pass.querySelectorAll<HTMLElement>("[data-component]")).map(
          (node) => node.getAttribute("data-component"),
        ),
      );
      const missing = KITCHEN_COMPONENTS.filter((name) => !found.has(name));
      expect(missing, `pass ${pass.getAttribute("data-layout")} is missing`).toEqual([]);
    }

    // Every component is also NAMED in a visible label above its sample
    // (data-kit-component; "A + B" labels cover both), so notes can reference
    // components by name in every pass.
    for (const pass of passes) {
      const labels = new Set(
        Array.from(pass.querySelectorAll<HTMLElement>("[data-kit-component]")).flatMap(
          (node) => (node.getAttribute("data-kit-component") ?? "").split(/\s*\+\s*/),
        ),
      );
      const missing = KITCHEN_COMPONENTS.filter((name) => !labels.has(name));
      expect(
        missing,
        `pass ${pass.getAttribute("data-layout")} has unnamed components`,
      ).toEqual([]);
    }

    // The layout headings say what each pass actually is.
    expect(kitchen.textContent).toContain("2 columns, fixed");
    expect(kitchen.textContent).toContain("Responsive card grid at full width");
    expect(kitchen.textContent).toContain("one 360px column");

    // --- D0c's patterns, in every pass ------------------------------------
    // The claim is that the kitchen shows the new design language at all three
    // widths, so every pattern marker has to survive all three.
    for (const pass of passes) {
      const marks = new Set(
        Array.from(pass.querySelectorAll<HTMLElement>("[data-kit-pattern]")).map(
          (node) => node.getAttribute("data-kit-pattern"),
        ),
      );
      const missing = KITCHEN_PATTERNS.filter((name) => !marks.has(name));
      expect(
        missing,
        `pass ${pass.getAttribute("data-layout")} is missing patterns`,
      ).toEqual([]);
    }

    // The current shared type roles (DESIGN.md Type), attached through kit.ts
    // rather than re-derived class recipes.
    const types = kitchen.querySelector<HTMLElement>('[data-kit-pattern="type-roles"]')!;
    const paragraphs = Array.from(types.querySelectorAll<HTMLElement>("p"));

    const pageTitleNode = paragraphs.find((node) => node.className === pageTitle);
    expect(pageTitleNode?.textContent).toBe("Page title");
    expect(pageTitleNode?.className).toContain("font-display");
    expect(pageTitleNode?.className).toContain("text-[1.875rem]");
    expect(pageTitleNode?.className).toContain("@min-[48rem]:text-[2rem]");
    expect(pageTitleNode?.className).toContain("leading-[1.1]");
    expect(pageTitleNode?.className).toContain("tracking-[-0.02em]");

    const heroTitleNode = paragraphs.find((node) => node.className === heroTitle);
    expect(heroTitleNode?.textContent).toBe("Hero title");
    expect(heroTitleNode?.className).toContain("font-display");
    expect(heroTitleNode?.className).toContain("text-[1.875rem]");
    expect(heroTitleNode?.className).toContain("@min-[48rem]:text-[2.625rem]");
    expect(heroTitleNode?.className).toContain("leading-[1.1]");
    expect(heroTitleNode?.className).toContain("tracking-[-0.02em]");

    const prose = paragraphs.find((node) => node.className === proseLine);
    expect(prose?.textContent).toContain("A prose line");
    expect(prose?.className).toContain("font-display");
    expect(prose?.className).toContain("italic");
    expect(prose?.className).toContain("text-lg");
    expect(prose?.className).toContain("text-muted");
    expect(prose?.className).toContain("line-clamp-1");
    expect(prose?.className).toContain("@min-[48rem]:line-clamp-none");

    const heading = types.querySelector<HTMLElement>('[data-component="SectionHeading"]')!;
    expect(heading.className).toBe(sectionTitle);
    expect(heading.className).toContain("mb-3");
    expect(heading.className).toContain("font-display");
    expect(heading.className).toContain("text-xl");
    expect(heading.className).not.toContain("border-b");
    expect(heading.className).not.toContain("text-2xl");
    // The count sits beside the heading, in the mono role.
    const count = heading.querySelector<HTMLElement>("span")!;
    expect(count).not.toBeNull();
    expect(count.className).toContain(mono);
    expect(count.className).toContain("ml-2");
    expect(count.className).toContain("font-mono");
    expect(count.className).toContain("tabular-nums");
    expect(count.textContent).toBe("110 volumes");

    const upper = paragraphs.find((node) => node.className === label);
    expect(upper?.textContent).toBe("Uppercase label");
    expect(upper?.className).toContain("text-[0.65rem]");
    expect(upper?.className).toContain("uppercase");
    expect(upper?.className).toContain("tracking-[0.12em]");
    expect(upper?.className).toContain("text-dim");

    // The >=2rem rule: the big figure takes the shared serif/figure roles, the
    // small one is the shared mono role and unadorned.
    const figuresBlock = kitchen.querySelector<HTMLElement>(
      '[data-kit-pattern="serif-figures"]',
    )!;
    const big = figuresBlock.querySelector<HTMLElement>("p")!;
    expect(big.className).toContain(figureStripNumber);
    expect(big.className).toContain(figures);
    expect(big.className).toContain("font-display");
    expect(big.className).toContain("text-2xl");
    expect(big.className).toContain("leading-none");
    expect(big.className).toContain("tabular-nums");
    expect(big.className).toContain("[font-feature-settings:'lnum'_1,'tnum'_1]");
    const monoCount = Array.from(
      figuresBlock.querySelectorAll<HTMLElement>("p"),
    ).find((node) => node.className.startsWith(mono));
    expect(monoCount).toBeDefined();
    expect(monoCount?.className).toContain(mono);
    expect(monoCount?.className).toContain("text-base");
    expect(monoCount?.className).not.toContain("font-display");

    // Pattern 15: equal columns on small screens, then the wrapping row from
    // 36rem — three figures at most, the shared figure role, and short labels.
    const strips = Array.from(
      kitchen.querySelectorAll<HTMLElement>('[data-kit-pattern="figure-strip"]'),
    );
    expect(strips.length).toBeGreaterThanOrEqual(3);
    for (const strip of strips) {
      const classes = strip.className.split(/\s+/);
      expect(classes).toContain("grid");
      expect(classes).toContain("grid-flow-col");
      expect(classes).toContain("auto-cols-fr");
      expect(classes).toContain("gap-x-2");
      expect(classes).toContain("@min-[36rem]:flex");
      expect(classes).toContain("@min-[36rem]:flex-wrap");
      expect(classes).toContain("@min-[36rem]:gap-x-8");
      expect(classes).not.toContain("gap-x-10");
      expect(classes).not.toContain("gap-y-3");
      const stripFigures = Array.from(strip.querySelectorAll<HTMLElement>("[data-figure]"));
      expect(stripFigures.length).toBeGreaterThan(0);
      expect(stripFigures.length).toBeLessThanOrEqual(3);
      const first = stripFigures[0]!;
      expect(first.className).toContain("flex-col");
      expect(first.className).toContain("@min-[36rem]:flex-row");
      const [number, caption] = Array.from(first.querySelectorAll<HTMLElement>("p"));
      expect(number?.className).toContain(figureStripNumber);
      expect(number?.className).toContain(figures);
      expect(number?.className).toContain("font-display");
      expect(number?.className).toContain("text-2xl");
      expect(number?.className).toContain("leading-none");
      expect(number?.className).toContain("tabular-nums");
      expect(number?.className).not.toContain("text-[2.75rem]");
      expect(caption?.className).toBe(label);
      expect(caption?.className).toContain("uppercase");
      expect(caption?.className).toContain("text-[0.65rem]");
      expect(caption?.className).toContain("tracking-[0.12em]");
      for (const figure of stripFigures) {
        const labelNode = figure.querySelectorAll<HTMLElement>("p")[1];
        expect(labelNode?.className).toBe(label);
        expect((labelNode?.textContent ?? "").trim().split(/\s+/).length).toBeLessThanOrEqual(2);
      }
    }

    // Pattern 13b: the cover-first grid card — art first, the wrapping volume
    // and issue-number caption below it, and the read toggle as a sibling of
    // the frame at the phone 40px / desktop 36px touch sizes. The old scrim and
    // fixed clamp recipes are gone.
    const cards = Array.from(
      kitchen.querySelectorAll<HTMLElement>('[data-kit-pattern="gallery-card"]'),
    );
    expect(cards.length).toBeGreaterThan(0);
    for (const card of cards) {
      expect(card.getAttribute("data-component")).toBe("IssueGridCard");
      expect(card.getAttribute("title")).toMatch(/#/);
      expect(card.querySelector("[data-card-scrim]")).toBeNull();
      const frame = card.querySelector<HTMLElement>("[data-issue-frame]")!;
      expect(frame).not.toBeNull();
      const art = frame.querySelector<HTMLElement>("[data-morph-source]")!;
      expect(art).not.toBeNull();
      expect(frame.firstElementChild).toBe(art);
      expect(art.className).toContain("aspect-[450/691]");
      expect(art.className).toContain("rounded-[4px]");
      expect(art.className).toContain("overflow-hidden");
      expect(art.className).toContain("bg-raised");
      const caption = art.nextElementSibling as HTMLElement | null;
      expect(caption).not.toBeNull();
      expect(caption?.tagName).toBe("DIV");
      expect(caption?.className).toContain("mt-2");
      expect(caption?.className).toContain("text-left");
      expect(caption?.className).toContain("text-sm");
      expect(caption?.className).toContain("leading-snug");
      expect(caption?.className).toContain("[overflow-wrap:anywhere]");
      expect(caption?.textContent ?? "").not.toMatch(/read/i);
      // The caption carries the series name and the mono issue number below art.
      const volumeName = card.getAttribute("title")!.split(" #")[0]!;
      expect(caption?.textContent).toContain(volumeName);
      const number = caption?.querySelector<HTMLElement>("span.font-mono")!;
      expect(number).not.toBeNull();
      expect(number.textContent).toMatch(/^#/);
      expect(number.className).toContain("font-mono");
      expect(number.className).toContain("text-sm");
      expect(number.className).toContain("tabular-nums");
      expect(number.className).toContain("text-accent-soft");
      expect(number.className).not.toContain("font-display");
      expect(number.className).not.toContain("clamp(");
      // The missing-cover fallback still shows the issue number on raised.
      const fallback = art.querySelector<HTMLElement>("[data-no-cover]")!;
      expect(fallback).not.toBeNull();
      expect(fallback.textContent).toBe(number.textContent);
      expect(fallback.className).toContain("bg-raised");
      // The read toggle is a sibling of the frame, not inside it.
      const check = card.querySelector<HTMLElement>("[data-read-toggle]")!;
      expect(check).not.toBeNull();
      expect(check.parentElement).toBe(card);
      expect(frame.contains(check)).toBe(false);
      expect(check.className).toContain("absolute");
      expect(check.className).toContain("top-1");
      expect(check.className).toContain("right-1");
      expect(check.className).toContain("size-10");
      expect(check.className).toContain("md:size-9");
      expect(check.className).toContain("rounded-full");
      expect(check.className).not.toContain("clamp(");
      expect(["true", "false"]).toContain(check.getAttribute("aria-pressed"));
      expect(check.getAttribute("aria-label")).toMatch(/^Mark .+ (read|unread)$/);
      expect(check.querySelector("[data-read-glyph]")).not.toBeNull();
    }

    const wall = kitchen.querySelector<HTMLElement>('[data-kit-pattern="gallery-wall"]')!;
    expect(wall.className).toBe(volumeGrid);
    for (const gridClass of [
      "grid",
      "grid-cols-2",
      "gap-x-4",
      "gap-y-6",
      "@min-[28rem]:grid-cols-3",
      "@min-[38rem]:grid-cols-4",
      "@min-[49rem]:grid-cols-5",
      "@min-[60rem]:grid-cols-6",
      "@min-[72rem]:grid-cols-7",
      "@min-[49rem]:gap-x-5",
      "@min-[49rem]:gap-y-8",
    ]) {
      expect(wall.className).toContain(gridClass);
    }
    expect(wall.className).not.toContain("@min-[96rem]:grid-cols-8");

    // Pattern 11: the monogram is a serif letter on the raised box.
    const monogram = kitchen.querySelector<HTMLElement>('[data-kit-pattern="monogram"]')!;
    expect(monogram.className).toContain("bg-raised");
    expect(monogram.getAttribute("aria-hidden")).toBe("true");
    const letter = monogram.querySelector<HTMLElement>("span")!;
    expect(letter.className).toContain("font-display");
    expect(letter.className).toContain("text-[4rem]");
    expect(letter.textContent).toHaveLength(1);

    // Pattern 3: one cell per day, three absolute tints, nothing for a quiet day.
    const strip = kitchen.querySelector<HTMLElement>("[data-day-strip]")!;
    const cells = Array.from(strip.querySelectorAll<HTMLElement>("[data-day]"));
    expect(cells).toHaveLength(30);
    const tints = cells.map((cell) => cell.className);
    expect(tints.filter((value) => value.includes("bg-accent/20"))).toHaveLength(1);
    expect(tints.filter((value) => value.includes("bg-accent/45"))).toHaveLength(2);
    expect(tints.filter((value) => value.includes("bg-accent/80"))).toHaveLength(1);
    expect(tints.filter((value) => !value.includes("bg-accent"))).toHaveLength(26);

    // The empty state: a serif-italic sentence and exactly one action.
    const empty = kitchen.querySelector<HTMLElement>('[data-kit-pattern="empty-state"]')!;
    const sentence = empty.querySelector<HTMLElement>("p")!;
    expect(sentence.className).toContain("font-display");
    expect(sentence.className).toContain("italic");
    expect(empty.querySelectorAll("button")).toHaveLength(1);

    // No plumbing on a page a reader could see: no ids, no source words.
    const text = kitchen.textContent ?? "";
    for (const forbidden of ["gcd", "comicvine", "canonical", "crosswalk", "cv_time"]) {
      expect(text.toLowerCase()).not.toContain(forbidden);
    }

    // --- D27 owner-reported rendering defects, current contracts ------------
    // 1. The cards are cover-first in every pass (DESIGN.md Volume card, Issue
    //    card, Portrait card): art first, the wrapping caption below it, and
    //    no old scrim overlay or fixed clamp recipe.
    for (const pass of passes) {
      const cardNodes = Array.from(
        pass.querySelectorAll<HTMLElement>(
          '[data-component="VolumeCard"], [data-component="PortraitCard"], [data-component="IssueCard"], [data-component="IssueGridCard"]',
        ),
      );
      expect(cardNodes.length).toBeGreaterThanOrEqual(3);
      for (const card of cardNodes) {
        const component = card.getAttribute("data-component");
        expect(card.querySelector("[data-card-scrim]")).toBeNull();
        const art = card.querySelector<HTMLElement>("[data-morph-source]")!;
        expect(art, `${component} has no cover art`).not.toBeNull();
        expect(art.parentElement?.firstElementChild).toBe(art);
        expect(art.className).toContain(
          component === "PortraitCard" ? "aspect-[3/4]" : "aspect-[450/691]",
        );
        expect(art.className).toContain("overflow-hidden");
        expect(art.className).not.toContain("clamp(");
        const caption =
          card.querySelector<HTMLElement>("[data-card-caption]") ??
          (art.nextElementSibling as HTMLElement | null);
        expect(caption, `${component} has no caption`).not.toBeNull();
        expect(caption?.className).toContain("[overflow-wrap:anywhere]");
        expect(caption?.className).not.toContain("clamp(");
        expect(
          art.compareDocumentPosition(caption!) & Node.DOCUMENT_POSITION_FOLLOWING,
        ).toBeTruthy();
        expect(caption?.textContent?.trim()).not.toBe("");
        if (component === "VolumeCard" || component === "PortraitCard") {
          expect(caption?.querySelector("h3")?.textContent?.trim()).toBeTruthy();
        } else {
          const number = caption?.querySelector<HTMLElement>("span.font-mono");
          expect(number?.textContent).toMatch(/^#/);
          expect(number?.className).toContain("tabular-nums");
          if (component === "IssueCard") {
            expect(caption?.textContent).toContain("The Lazarus Pit");
          }
        }
      }
      // Static issue cards keep the read marker as a sibling of their frame.
      const readMarkers = Array.from(
        pass.querySelectorAll<HTMLElement>('[data-component="IssueCard"] [data-read-marker]'),
      );
      expect(readMarkers.length).toBeGreaterThan(0);
      for (const marker of readMarkers) {
        const card = marker.closest<HTMLElement>('[data-component="IssueCard"]')!;
        const frame = card.querySelector<HTMLElement>("[data-issue-frame]")!;
        expect(marker.parentElement).toBe(card);
        expect(frame.contains(marker)).toBe(false);
        const markerClass = marker.getAttribute("class") ?? "";
        expect(markerClass).toContain("absolute");
        expect(markerClass).toContain("size-5");
      }
    }

    // 3. The scroll arrows mount only when the row overflows, stay centred at
    //    each edge with the overlay stopping at the cards' bottom edge, and are
    //    hidden below md so touch scrolling is the phone control. Each 40px
    //    phone target carries the round 40px/36px control and its glyph.
    // The arrows mount from a measured effect, so they need one flush to appear.
    await wait(() => {
      if (kitchen.querySelectorAll("[data-scroll-arrows] button").length === 0) {
        throw new Error("the scroll arrows never mounted");
      }
    });
    for (const pass of passes) {
      const overlays = Array.from(
        pass.querySelectorAll<HTMLElement>("[data-scroll-arrows]"),
      );
      expect(overlays.length).toBeGreaterThanOrEqual(1);
      for (const overlay of overlays) {
        const row = overlay.closest<HTMLElement>('[data-component="ScrollRow"]')!;
        expect(row).not.toBeNull();
        expect(row.className).toContain("relative");
        const scroller = row.querySelector<HTMLElement>(".snap-x")!;
        expect(scroller).not.toBeNull();
        expect(scroller.className).toContain("overflow-x-auto");
        expect(scroller.className).toContain("snap-x");
        expect(scroller.className).toContain("gap-4");
        expect(overlay.className).toContain("pointer-events-none");
        expect(overlay.className).toContain("absolute");
        expect(overlay.className).toContain("inset-x-0");
        expect(overlay.className).toContain("top-0");
        expect(overlay.className).toContain("flex");
        expect(overlay.className).toContain("items-center");
        expect(overlay.className).not.toContain("items-stretch");
        expect(overlay.className).toContain("justify-between");
        expect(overlay.className).toContain("h-[calc(100%-0.5rem)]");
        const arrows = Array.from(overlay.querySelectorAll<HTMLButtonElement>("button"));
        expect(arrows).toHaveLength(2);
        expect(arrows.map((arrow) => arrow.getAttribute("aria-label"))).toEqual([
          "Scroll left",
          "Scroll right",
        ]);
        for (const arrow of arrows) {
          expect(arrow.className).not.toContain("h-full");
          expect(arrow.className).toContain("size-10");
          expect(arrow.className).toContain("items-center");
          expect(arrow.className).toContain("justify-center");
          expect(arrow.className).toContain("rounded-full");
          expect(arrow.className).not.toContain("top-1/2");
          expect(arrow.className).not.toContain("clamp(");
          expect(arrow.className).toContain("pointer-events-auto");
          expect(arrow.className).toContain("hidden");
          expect(arrow.className).toContain("md:flex");
          const circle = arrow.querySelector<HTMLElement>("span")!;
          expect(circle).not.toBeNull();
          expect(circle.className).toBe(buttonIconRound);
          expect(circle.className).toContain("rounded-full");
          expect(circle.className).toContain("h-10");
          expect(circle.className).toContain("w-10");
          expect(circle.className).toContain("md:h-9");
          expect(circle.className).toContain("md:w-9");
          expect(circle.querySelector("svg")?.getAttribute("class")).toContain("size-4");
        }
      }
    }

    // 5. The current PageHeader: the meta line lives in the title block (not a
    //    direct child of the outer header, not mono), the actions container
    //    steps to auto width and right alignment from 48rem, the search fills
    //    what the actions leave, and Export CSV is icon-only below md and icon
    //    plus label from md up.
    for (const pass of passes) {
      const head = pass.querySelector<HTMLElement>('[data-component="PageHeader"]')!;
      const row = head.querySelector<HTMLElement>("[data-page-actions]")!;
      expect(row.className).toContain("flex");
      expect(row.className).toContain("min-w-0");
      expect(row.className).toContain("max-w-full");
      expect(row.className).toContain("flex-wrap");
      expect(row.className).toContain("items-center");
      expect(row.className).toContain("gap-2");
      expect(row.className).toContain("w-full");
      expect(row.className).toContain("@min-[48rem]:w-auto");
      expect(row.className).toContain("@min-[48rem]:justify-end");
      expect(row.className).not.toContain("@min-[48rem]:flex-nowrap");
      // The counts sit in the title block beneath the heading, separate from
      // the actions row.
      const counts = head.querySelector<HTMLElement>("[data-page-meta]")!;
      expect(counts).not.toBeNull();
      expect(counts.parentElement).not.toBe(head);
      expect(row.contains(counts)).toBe(false);
      const titleBlock = counts.parentElement as HTMLElement;
      expect(titleBlock.className).toContain("min-w-0");
      expect(titleBlock.querySelector("h1")).not.toBeNull();
      expect(titleBlock.parentElement?.className).toContain("flex-wrap");
      expect(titleBlock.parentElement?.contains(row)).toBe(true);
      expect(counts.className).toContain("mt-1");
      expect(counts.className).toContain("text-xs");
      expect(counts.className).toContain("tabular-nums");
      expect(counts.className).toContain("text-muted");
      expect(counts.className).toContain("[overflow-wrap:anywhere]");
      expect(counts.className).not.toContain("font-mono");
      // The title uses the shared page-title role.
      const title = head.querySelector("h1")!;
      expect(title.className).toBe(pageTitle);
      expect(title.className).toContain("text-[1.875rem]");
      expect(title.className).toContain("@min-[48rem]:text-[2rem]");
      const search = head.querySelector<HTMLElement>("[data-page-search]")!;
      expect(search.className).toContain("min-w-0");
      expect(search.className).toContain("flex-1");
      expect(search.className).toContain("[&_input]:w-full");
      expect(search.className).toContain("@min-[48rem]:w-64");
      expect(search.className).toContain("@min-[48rem]:flex-none");
      expect(search.querySelector("input")?.getAttribute("aria-label")).toBe("Search volumes");
      const exportCsv = Array.from(head.querySelectorAll("button")).find(
        (button) => button.getAttribute("aria-label") === "Export CSV",
      )!;
      expect(exportCsv.getAttribute("aria-label")).toBe("Export CSV");
      expect(exportCsv.className).toContain("inline-flex");
      expect(exportCsv.className).toContain("shrink-0");
      // D45: io5's grid is 512, Lucide's is 24 — the sample uses the app's family.
      expect(exportCsv.querySelector("svg")?.getAttribute("viewBox")).toBe(
        "0 0 512 512",
      );
      expect(exportCsv.querySelector("span")?.className).toBe("hidden md:inline");
      expect(exportCsv.querySelector("span")?.textContent).toBe("Export CSV");
    }

    // 6. The T4-approved pattern-6 entity header: the row is a two-column grid
    //    with the cover first — w-24 beside the head by default, spanning both
    //    rows at w-44 from 34rem of the header's own width and w-56 at 55rem —
    //    with the head in column 2 row 1 and the metadata/actions row below.
    //    No window sm/md/lg layout breakpoints.
    for (const pass of passes) {
      const header = pass.querySelector<HTMLElement>('[data-component="EntityHeader"]')!;
      // D103 put the tint's wash inside the header, so the grid row is one
      // level in: `data-header-row` is that row, and the cover column is still
      // its first child.
      const row = header.querySelector<HTMLElement>("[data-header-row]")!;
      expect(row).not.toBeNull();
      expect(row.className).toContain("grid");
      expect(row.className).toContain("grid-cols-[auto_minmax(0,1fr)]");
      expect(row.className).toContain("items-start");
      expect(row.className).toContain("gap-4");
      expect(row.className).toContain("@min-[34rem]:grid-rows-[auto_1fr]");
      expect(row.className).toContain("@min-[34rem]:gap-x-7");
      expect(row.className).toContain("@min-[34rem]:gap-y-1");
      expect(row.className).not.toContain("flex-row");
      expect(row.className).not.toContain("md:flex-row");
      expect(row.className).not.toContain("sm:flex-row");
      expect(row.className).not.toContain("@min-[48rem]");
      expect(row.className).not.toMatch(/\b(sm|md|lg):/);
      const cover = row.firstElementChild as HTMLElement;
      expect(cover).not.toBeNull();
      expect(cover.getAttribute("data-header-cover")).toBe("");
      expect(cover.className).toContain("col-start-1");
      expect(cover.className).toContain("row-start-1");
      expect(cover.className).toContain("w-24");
      expect(cover.className).toContain("shrink-0");
      expect(cover.className).toContain("@min-[34rem]:row-span-2");
      expect(cover.className).toContain("@min-[34rem]:w-44");
      expect(cover.className).toContain("@min-[55rem]:w-56");
      expect(cover.className).not.toContain("w-20");
      expect(cover.className).not.toContain("@min-[48rem]");
      expect(cover.className).not.toMatch(/\b(sm|md|lg):/);
      const head = row.querySelector<HTMLElement>("[data-header-head]")!;
      expect(head).not.toBeNull();
      expect(head.className).toContain("col-start-2");
      expect(head.className).toContain("row-start-1");
      expect(head.className).toContain("min-w-0");
      expect(head.className).toContain("[overflow-wrap:anywhere]");
      expect(head.className).toContain("@min-[34rem]:pt-3");
      expect(head.className).not.toMatch(/\b(sm|md|lg):/);
      const title = head.querySelector<HTMLElement>("h1")!;
      expect(title).not.toBeNull();
      expect(title.className).toContain(heroTitle);
      expect(title.className).toContain("text-balance");
      expect(title.className).not.toContain("line-clamp-2");
      expect(title.textContent).toBe("Batman");
      const meta = row.querySelector<HTMLElement>("[data-header-meta-row]")!;
      expect(meta).not.toBeNull();
      expect(meta.className).toContain("col-span-2");
      expect(meta.className).toContain("row-start-2");
      expect(meta.className).toContain("min-w-0");
      expect(meta.className).toContain("@min-[34rem]:col-span-1");
      expect(meta.className).toContain("@min-[34rem]:col-start-2");
      expect(meta.className).not.toMatch(/\b(sm|md|lg):/);
      expect(meta.textContent).toContain("2016 · 52 issues · 5 of 52 read");
    }

    // 7. The cover-first card captions hold in the 360px pass: art first, the
    //    wrapping caption beneath with the name, real name and read counts all
    //    visible (not hidden, truncated or clamped), and the mobile read
    //    toggles at their 40px/36px touch sizes as siblings of the frame.
    const mobileCards = Array.from(
      mobile.querySelectorAll<HTMLElement>('[data-component="VolumeCard"], [data-component="PortraitCard"]'),
    );
    expect(mobileCards).toHaveLength(3);
    let countable = 0;
    const mobileCaptions: string[] = [];
    for (const card of mobileCards) {
      const component = card.getAttribute("data-component")!;
      expect(card.querySelector("[data-card-scrim]")).toBeNull();
      const art = card.querySelector<HTMLElement>("[data-morph-source]")!;
      expect(art.parentElement?.firstElementChild).toBe(art);
      expect(art.className).toContain(
        component === "PortraitCard" ? "aspect-[3/4]" : "aspect-[450/691]",
      );
      expect(art.className).toContain("shadow-[0_3px_10px_rgba(0,0,0,0.28)]");
      const caption =
        card.querySelector<HTMLElement>("[data-card-caption]") ??
        (art.nextElementSibling as HTMLElement);
      expect(caption).not.toBeNull();
      expect(caption.className).toContain("[overflow-wrap:anywhere]");
      expect(caption.className).not.toContain("clamp(");
      const heading = caption.querySelector<HTMLElement>("h3")!;
      expect(heading).not.toBeNull();
      expect(heading.textContent?.trim()).toBeTruthy();
      expect(heading.className).toContain("font-medium");
      if (component === "VolumeCard") {
        expect(heading.className).toContain("text-sm");
        expect(heading.className).toContain("leading-snug");
        expect(heading.className).toContain("text-body");
      } else {
        expect(caption.className).toContain("text-sm");
        expect(caption.className).toContain("leading-snug");
        expect(
          Array.from(caption.querySelectorAll<HTMLElement>("p")).some((line) =>
            line.className.includes("text-muted"),
          ),
        ).toBe(true);
      }
      const count = Array.from(caption.querySelectorAll<HTMLElement>("*")).find((node) =>
        /^[\d,]+ of [\d,]+ read$/.test((node.textContent ?? "").trim()),
      );
      expect(count, `${component} is missing its read count`).toBeDefined();
      expect(count?.className).toContain("tabular-nums");
      expect(count?.className).not.toContain("clamp(");
      expect(count?.className).not.toContain("hidden");
      expect(count?.className).not.toContain("truncate");
      countable += 1;
      mobileCaptions.push(caption.textContent?.trim() ?? "");
    }
    expect(countable).toBe(3);
    expect(mobileCaptions[0]).toContain("Batman");
    expect(mobileCaptions[0]).toContain("50 of 163 read");
    expect(mobileCaptions[1]).toContain("Robin");
    expect(mobileCaptions[1]).toContain("Tim Drake");
    expect(mobileCaptions[1]).toContain("12 of 84 read");
    expect(mobileCaptions[2]).toContain("Nightwing");
    expect(mobileCaptions[2]).toContain("Dick Grayson");
    expect(mobileCaptions[2]).toContain("31 of 153 read");
    const mobileWall = mobile.querySelectorAll<HTMLElement>(
      '[data-kit-pattern="gallery-wall"] [data-read-toggle]',
    );
    expect(mobileWall.length).toBeGreaterThan(0);
    for (const check of Array.from(mobileWall)) {
      expect(check.parentElement?.getAttribute("data-kit-pattern")).toBe("gallery-card");
      expect(check.className).toContain("size-10");
      expect(check.className).toContain("md:size-9");
      expect(check.className).toContain("rounded-full");
      expect(check.className).not.toContain("clamp(");
      expect(check.querySelector("svg")).not.toBeNull();
    }

    // D29 item 5: Prev, the label and Next in one tight row rather than spread
    // across the page width, which read as a caption for the page.
    for (const pass of passes) {
      const nav = pass.querySelector<HTMLElement>('[data-component="Pagination"]')!;
      expect(nav.className).toContain("flex");
      expect(nav.className).toContain("gap-2");
      expect(nav.className).not.toContain("justify-between");
      const [prev, label, next] = Array.from(nav.children);
      expect(prev?.textContent).toBe("Prev");
      expect(label?.textContent).toMatch(/^page \d+ of \d+$/);
      expect(next?.textContent).toBe("Next");
    }

    // Every colour is a token. The only literal the design allows is the primary
    // button's ink.
    for (const node of Array.from(kitchen.querySelectorAll<HTMLElement>("*"))) {
      const classes = node.className;
      if (typeof classes !== "string") continue;
      for (const hex of classes.match(/#[0-9a-fA-F]{3,8}/g) ?? []) {
        expect(hex.toLowerCase()).toBe("#1b1720");
      }
    }

    // And the kit fetched nothing: it has no data layer to fetch with.
    expect(recorded).toEqual([]);

    process.stdout.write(
      `RENDERED ${KITCHEN_COMPONENTS.length} components × ${passes.length} layouts\n`,
    );
    process.stdout.write(
      `PATTERNS ${KITCHEN_PATTERNS.join(" ")} × ${passes.length} layouts\n`,
    );
  }, 120_000);

  it("stays out of the way on a normal route", async () => {
    at("#/library");
    const view = render(<App />);
    // The library route asks the API for its own reads (the gallery, and 401
    // without the secret); what matters here is that it does not paint the kitchen.
    await wait(() => expect(recorded.length).toBeGreaterThan(0));
    expect(view.container.querySelector("[data-kitchen]")).toBeNull();
  }, 60_000);
});

/**
 * D90: the motion reel — every D59-D63 animation, one card each, replayable and slow.
 *
 * A browser is the only place the *feel* of a 150ms fade can be judged, and this is
 * where the owner judges it. What jsdom can prove is the machinery underneath: the
 * reel carries one card and one Replay per animation, a Replay restarts that card's
 * beat (its play count moves and its own state goes back to the start), the slow
 * switch writes the four duration tokens as multiples of themselves on the root
 * element and takes them away again, and the route card really navigates.
 */
describe("the motion reel", () => {
  /** The four tokens as `index.css` declares them, which is what slow multiplies. */
  const TOKEN_BASE: Record<string, number> = {
    press: 80,
    fast: 150,
    base: 200,
    slow: 300,
    move: 320,
  };

  async function mountReel() {
    at(`#${MOTION_PATH}`);
    const view = render(<App />);
    const reel = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-motion-reel]");
      if (!found) throw new Error("the motion reel route did not render");
      return found;
    });
    return { view, reel };
  }

  const demo = (reel: HTMLElement, id: string) =>
    reel.querySelector<HTMLElement>(`[data-motion-demo="${id}"]`)!;

  function stopSlow(): void {
    for (const token of DURATION_TOKENS) {
      document.documentElement.style.removeProperty(tokenProperty(token));
    }
  }

  it("carries one replayable card per D59-D63 animation, and fetches nothing", async () => {
    const { reel } = await mountReel();

    const ids = Array.from(reel.querySelectorAll<HTMLElement>("[data-motion-demo]")).map(
      (card) => card.getAttribute("data-motion-demo"),
    );
    expect(ids).toEqual(MOTION_DEMOS.map((entry) => entry.id));
    // Every card starts at no plays and offers its own Replay.
    for (const entry of MOTION_DEMOS) {
      const card = demo(reel, entry.id);
      expect(card.dataset.motionPlays).toBe("0");
      expect(card.querySelector(`[data-motion-replay="${entry.id}"]`)).toBeTruthy();
      expect(card.textContent).toContain(entry.name);
    }
    // The switch, the reduced-motion switch and the live log, as on the kitchen.
    expect(reel.querySelector("[data-motion-slow]")).toBeTruthy();
    expect(reel.querySelector("[data-motion-reduced]")).toBeTruthy();
    expect(reel.querySelector("[data-motion-log]")?.textContent).toContain(
      "nothing has animated yet",
    );
    // The reel is props and samples: it asks the server for nothing.
    expect(recorded).toEqual([]);

    // D57's log is the reel's own readout too: the browser's account of what moved,
    // recorded from the events it dispatches. jsdom fires none, so the test dispatches
    // the one a browser would — and the page has to show it.
    await act(async () => {
      const event = new Event("transitionrun", { bubbles: true }) as TransitionEvent;
      Object.defineProperty(event, "propertyName", { value: "grid-template-rows" });
      Object.defineProperty(event, "elapsedTime", { value: 0.2 });
      demo(reel, "accordion")
        .querySelector('[data-component="Collapse"]')!
        .dispatchEvent(event);
    });
    await wait(() =>
      expect(reel.querySelector("[data-motion-log]")?.textContent).toContain(
        "grid-template-rows",
      ),
    );
  }, 120_000);

  it("stretches the four duration tokens when slow motion is on, and puts them back", async () => {
    const { reel } = await mountReel();
    const root = document.documentElement;
    const read = (token: string) =>
      root.style.getPropertyValue(`--transition-duration-${token}`);

    for (const token of DURATION_TOKENS) expect(read(token)).toBe("");
    const slow = reel.querySelector<HTMLButtonElement>("[data-motion-slow]")!;
    expect(slow.dataset.slow).toBe("false");
    expect(slow.textContent).toContain("off");

    await act(async () => {
      fireEvent.click(slow);
    });
    expect(slow.dataset.slow).toBe("true");
    expect(slow.textContent).toContain(`${SLOW_FACTOR}\u00d7`);
    // The tokens, multiplied — and `durationMs`, the JS half of the same tokens, agrees,
    // which is what makes the presence helper's exit timer slow down with the CSS.
    for (const token of DURATION_TOKENS) {
      expect(read(token)).toBe(`${TOKEN_BASE[token] * SLOW_FACTOR}ms`);
    }
    expect(durationMs("base")).toBe(TOKEN_BASE.base * SLOW_FACTOR);

    await act(async () => {
      fireEvent.click(slow);
    });
    expect(slow.dataset.slow).toBe("false");
    for (const token of DURATION_TOKENS) expect(read(token)).toBe("");
    expect(durationMs("base")).toBe(TOKEN_BASE.base);
  }, 120_000);

  it("flips the CSS reduction with the switch, and hands it back to the system", async () => {
    const { reel } = await mountReel();
    const root = document.documentElement;
    const button = reel.querySelector<HTMLButtonElement>("[data-motion-reduced]")!;

    // The system's answer, with nothing written on the document.
    expect(root.hasAttribute("data-motion-override")).toBe(false);
    expect(button.textContent).toContain("system (");

    // null -> forced on: the stylesheet's reduction now applies even when the OS query
    // does not, which is the half D105 adds.
    await act(async () => {
      fireEvent.click(button);
    });
    expect(button.dataset.reduced).toBe("true");
    expect(root.getAttribute("data-motion-override")).toBe("on");
    expect(button.textContent).toContain("forced on");

    // forced on -> forced off: the one state that has to *undo* a system reduce, and
    // the state the owner needs, because his OS already asks for less movement.
    await act(async () => {
      fireEvent.click(button);
    });
    expect(button.dataset.reduced).toBe("false");
    expect(root.getAttribute("data-motion-override")).toBe("off");
    expect(button.textContent).toContain("forced off");

    // And back to the system: the attribute is gone, which is what a reload gives.
    await act(async () => {
      fireEvent.click(button);
    });
    expect(root.hasAttribute("data-motion-override")).toBe(false);
    expect(button.textContent).toContain("system (");
  }, 120_000);

  it("prints both beats on every moving demo, and the movement outlasts the fade", async () => {
    // D106 step 5: opacity 95% and movement 95%, in that order and at least 100ms
    // apart. jsdom runs no transitions, so the numbers come from the tokens — the same
    // claim, read from the declaration; in a browser the reel polls getAnimations() and
    // prints the measured pair instead.
    const { reel } = await mountReel();
    const beats = (id: string) =>
      reel.querySelector<HTMLElement>(`[data-motion-demo="${id}"] [data-motion-beats]`)!;

    for (const id of ["menu", "toast", "panes"]) {
      expect(beats(id).dataset.motionBeats).toBe("tokens");
      expect(beats(id).textContent).toContain("opacity 95% @ 150ms");
      expect(beats(id).textContent).toContain("movement 95% @ 320ms");
    }
    // 320 - 150 = 170ms of travel after the fade is done, and the row asks for 100.
    const gap = durationMs("move") - durationMs("fast");
    expect(gap).toBeGreaterThanOrEqual(100);
    expect(beats("menu").textContent).toContain(`outlasts the fade by ${gap}ms`);

    // Slow motion stretches both, so the gap stretches with them.
    const slow = reel.querySelector<HTMLButtonElement>("[data-motion-slow]")!;
    await act(async () => {
      fireEvent.click(slow);
    });
    expect(beats("menu").textContent).toContain(`opacity 95% @ ${150 * SLOW_FACTOR}ms`);
    expect(beats("menu").textContent).toContain(`movement 95% @ ${320 * SLOW_FACTOR}ms`);
    expect(beats("menu").textContent).toContain(`outlasts the fade by ${gap * SLOW_FACTOR}ms`);
  }, 120_000);

  it("plays a beat on mount and plays it again on Replay", async () => {
    const { reel } = await mountReel();
    const replay = async (id: string) => {
      const button = reel.querySelector<HTMLButtonElement>(`[data-motion-replay="${id}"]`)!;
      await act(async () => {
        fireEvent.click(button);
      });
    };

    // --- the cover: the fade hangs off the image's load, so a replay is a new load --
    await replay("cover");
    expect(demo(reel, "cover").dataset.motionPlays).toBe("1");
    const cover = demo(reel, "cover").querySelector<HTMLElement>('[data-component="FadeImage"]')!;
    expect(cover.dataset.fadeState).toBe("loading");
    expect(cover.querySelector("[data-fade-placeholder]")).toBeTruthy();

    // --- the skeleton: silent for 200ms, then it pulses ---
    await replay("skeleton");
    const skeletons = () =>
      Array.from(
        demo(reel, "skeleton").querySelectorAll<HTMLElement>('[data-component="Skeleton"]'),
      );
    expect(skeletons().every((node) => node.dataset.visible === "false")).toBe(true);
    await wait(() => skeletons().some((node) => node.dataset.visible === "true"));

    // --- the results: dim after the wait, brighten when the answer lands ---
    await replay("results");
    const swap = () => demo(reel, "results").querySelector<HTMLElement>("[data-swap-phase]")!;
    await wait(() => expect(swap().dataset.swapPhase).toBe("dim"));
    await wait(() => expect(swap().dataset.swapPhase).toBe("idle"));

    // --- the menu: it opens, then it leaves ---
    await replay("menu");
    const menu = () => demo(reel, "menu").querySelector<HTMLElement>('[role="menu"]');
    await wait(() => expect(menu()?.dataset.state).toBe("open"));
    await wait(() => expect(menu()).toBeNull());

    // --- the toast: in, then out, on its own presence ---
    await replay("toast");
    const toast = () => document.querySelector<HTMLElement>("[data-toast]");
    await wait(() => expect(toast()?.dataset.state).toBe("open"));
    await wait(() => expect(toast()).toBeNull());

    // --- the accordion: folds, then opens again, and the chevron turns with it ---
    await replay("accordion");
    const body = () =>
      demo(reel, "accordion").querySelector<HTMLElement>('[data-component="Collapse"]')!;
    const chevron = () => demo(reel, "accordion").querySelector<HTMLElement>("[data-chevron]")!;
    await wait(() => expect(body().dataset.state).toBe("closed"));
    expect(chevron().dataset.chevron).toBe("closed");
    await wait(() => expect(body().dataset.state).toBe("open"));
    expect(chevron().dataset.chevron).toBe("open");

    // --- the tabs: a click is what slides the underline, so its state moves ---
    await replay("tabs");
    const indicator = () =>
      demo(reel, "tabs").querySelector<HTMLElement>("[data-tab-indicator]")!;
    await wait(() => expect(indicator().dataset.sliding).toBe("true"));
    expect(indicator().dataset.motion).toBe("animate");

    // --- the ring: Next unread lands and holds the accent outline ---
    await replay("ring");
    const landed = () => demo(reel, "ring").querySelector<HTMLElement>('[data-landing="held"]');
    await wait(() => expect(landed()).toBeTruthy());
    expect(landed()!.className).toContain("outline-accent");
    expect(landed()!.textContent).toContain("#7");

    // --- the panes: the detail arrives, then Back is the same movement ---
    await replay("panes");
    const panes = () =>
      demo(reel, "panes").querySelector<HTMLElement>('[data-component="MasterDetail"]')!;
    await wait(() => expect(panes().dataset.detailOpen).toBe("true"));
    await wait(() => expect(panes().dataset.detailOpen).toBe("false"));

    // --- the job: the bar is a counter the track scales to ---
    await replay("job");
    const track = () => demo(reel, "job").querySelector<HTMLElement>("[data-job-track]")!;
    await wait(() => expect(track().dataset.jobDone).not.toBe("0"));
    await wait(() => expect(track().dataset.jobDone).toBe(track().dataset.jobTotal));

    // "Replay all" is the same press, once per card.
    const before = demo(reel, "cover").dataset.motionPlays;
    await act(async () => {
      fireEvent.click(reel.querySelector<HTMLButtonElement>("[data-motion-replay-all]")!);
    });
    expect(demo(reel, "cover").dataset.motionPlays).not.toBe(before);
  }, 240_000);

  it("navigates and morphs from the route card, and comes back", async () => {
    const { reel } = await mountReel();
    const card = demo(reel, "route");
    // The card's own control: a cover, and a button that navigates and morphs.
    expect(card.querySelector('[data-morph-cover="card"]')).toBeTruthy();

    await act(async () => {
      fireEvent.click(card.querySelector<HTMLButtonElement>("[data-motion-morph]")!);
    });
    await wait(() =>
      expect(document.querySelector('[data-morph-cover="arriving"]')).toBeTruthy(),
    );
    // jsdom has no View Transition API, so the wrapper's honest fallback is the plain
    // swap — and the address is the destination either way.
    expect(window.location.hash).toBe(`#${MOTION_PATH}/volume`);
    const arriving = document.querySelector<HTMLElement>('[data-morph-cover="arriving"]')!;
    // D63: the name comes from the destination's address, so both sides agree.
    expect(arriving.style.viewTransitionName).toBe("vt-__kitchen-motion-volume");

    await act(async () => {
      fireEvent.click(document.querySelector<HTMLButtonElement>("[data-motion-back]")!);
    });
    await wait(() => expect(window.location.hash).toBe(`#${MOTION_PATH}`));
    expect(demo(reel, "route").querySelector('[data-morph-cover="card"]')).toBeTruthy();
  }, 120_000);

  it("points the kitchen's Motion panel at this page", async () => {
    at(`#${KITCHEN_PATH}`);
    const view = render(<App />);
    const link = await wait(() => {
      const found = view.container.querySelector<HTMLAnchorElement>("[data-kit-motion-reel]");
      if (!found) throw new Error("the kitchen's motion panel has no reel link");
      return found;
    });
    // The address is `App`'s own constant: a link that drifted would land on the library.
    expect(link.getAttribute("href")).toBe(`#${MOTION_PATH}`);
  }, 120_000);

  afterEach(() => {
    stopSlow();
  });
});

/**
 * D57: the motion primitives, the reduced-motion switch and the live log.
 *
 * jsdom fires no transitions, so the log is proven the way a browser would prove it:
 * the test dispatches the event the browser would dispatch, and the panel has to show
 * what was recorded. The switch is the one thing the kitchen adds — a reviewer can see
 * both states on the dev route without changing a system setting, and the primitives
 * re-render as the reader with reduced motion would see them.
 */
describe("the motion foundation in the kitchen", () => {
  it("shows every primitive, switches reduced motion, and logs what moved", async () => {
    at(`#${KITCHEN_PATH}`);
    const view = render(<App />);
    const kitchen = await wait(() => {
      const found = view.container.querySelector<HTMLElement>("[data-kitchen]");
      if (!found) throw new Error("the kitchen route did not render");
      return found;
    });

    // --- the primitives, in every pass -----------------------------------
    for (const layout of KITCHEN_LAYOUTS) {
      const pass = kitchen.querySelector<HTMLElement>(`[data-layout="${layout}"]`)!;
      for (const name of ["Collapse", "Popover", "FadeImage", "Skeleton", "BusyButton"]) {
        expect(
          pass.querySelector(`[data-component="${name}"]`),
          `${name} is missing from the ${layout} pass`,
        ).toBeTruthy();
      }
      // The bead under the fade: the placeholder is painted before the image is.
      const fade = pass.querySelector<HTMLElement>('[data-component="FadeImage"]')!;
      expect(fade.dataset.fadeState).toBe("loading");
      expect(fade.querySelector("[data-fade-placeholder]")).toBeTruthy();
      // The skeleton says nothing for 200ms.
      const skeleton = pass.querySelector<HTMLElement>('[data-component="Skeleton"]')!;
      expect(skeleton.dataset.visible).toBe("false");
    }

    // --- the switch ------------------------------------------------------
    const toggle = () => kitchen.querySelector<HTMLButtonElement>("[data-kit-motion-toggle]")!;
    expect(toggle().dataset.reduced).toBe("false");
    expect(toggle().textContent).toContain("system");

    await act(async () => {
      fireEvent.click(toggle());
    });
    expect(toggle().dataset.reduced).toBe("true");
    expect(toggle().textContent).toContain("forced on");
    // Movement is off in every pass; the rows are still there, set instantly.
    for (const node of Array.from(
      kitchen.querySelectorAll<HTMLElement>('[data-component="Collapse"]'),
    )) {
      expect(node.dataset.motion).toBe("instant");
      expect(node.className).not.toContain("grid-template-rows");
    }

    // A second click forces it off, a third hands it back to the system.
    await act(async () => {
      fireEvent.click(toggle());
    });
    expect(toggle().textContent).toContain("forced off");
    await act(async () => {
      fireEvent.click(toggle());
    });
    expect(toggle().textContent).toContain("system");
    for (const node of Array.from(
      kitchen.querySelectorAll<HTMLElement>('[data-component="Collapse"]'),
    )) {
      expect(node.dataset.motion).toBe("animate");
    }

    // --- the live log ----------------------------------------------------
    const log = () => kitchen.querySelector<HTMLElement>("[data-kit-motion-log]")!;
    expect(log().textContent).toContain("nothing has animated yet");

    const target = kitchen.querySelector<HTMLElement>('[data-component="Collapse"]')!;
    await act(async () => {
      const event = new Event("transitionrun", { bubbles: true }) as TransitionEvent;
      Object.defineProperty(event, "propertyName", { value: "grid-template-rows" });
      target.dispatchEvent(event);
    });
    await wait(() => expect(log().textContent).toContain("grid-template-rows"));
    expect(log().textContent).toContain("Collapse");

    // The skeleton becomes visible after its delay, without a network answer.
    await wait(() => {
      const visible = Array.from(
        kitchen.querySelectorAll<HTMLElement>('[data-component="Skeleton"]'),
      ).some((node) => node.dataset.visible === "true");
      if (!visible) throw new Error("no skeleton appeared");
      return visible;
    });

    // The primitives still ask for nothing: the kit has no data layer.
    expect(recorded).toEqual([]);
  }, 120_000);
});
