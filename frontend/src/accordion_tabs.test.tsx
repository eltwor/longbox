/**
 * D61 done-check, the parts jsdom can prove.
 *
 * Three behaviours, none of them pixels:
 *
 * - `Collapse` opens its rows at `base` — one transitioned property, `grid-template-rows`
 *   — and past sixty rows it fades at `fast` instead, because a body that big re-lays
 *   its whole wall on every frame of the open. The chevron turns in the same beat.
 * - `Tabs` draws one underline and slides it: the offsets are read from the button that
 *   was pressed, `translateX` and `scaleX` at `base`, and the first paint and every
 *   non-click change place it with no transition at all.
 * - `TabPanel` brightens the new panel over one `fast` beat, and the mobile `select`
 *   moves nothing while keeping its approved `transition-colors` colour feedback.
 *
 * jsdom has no layout engine and fires no transitions, so what is asserted is the part
 * that is ours: the classes and attributes each state draws, the numbers the indicator
 * is given (stubbed offsets, since jsdom reports every box as zero), the reduced-motion
 * paths, and what `window.__motionLog` records when the browser reports the transition.
 * `tests/test_accordion_tabs.py` runs this file inside the repo harness and drives the
 * kitchen over a real uvicorn.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";

import { readFileSync } from "node:fs";
import { join } from "node:path";

import {
  COLLAPSE_FADE_AFTER,
  Collapse,
  CollapseChevron,
} from "./components/ui/Collapse";
import { MonthAccordion } from "./components/ui/MonthAccordion";
import { TabPanel, TabSelect, Tabs } from "./components/ui/Tabs";
import { clearMotionLog, installMotionLog, motionLog } from "./dev/motionLog";
import { forceReducedMotion } from "./lib/motion";
import { SWAP_FADE_MS } from "./lib/swapping";

/** Timers inside `act`, so the state a timer sets is in the DOM when we look. */
async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

/** One frame, for the panels that flip their pose on the next animation frame. */
async function frame(): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(20);
  });
}

/** What the browser would report when a transition on this element starts. */
function reportTransition(element: Element, property: string, seconds: number): void {
  const event = new Event("transitionrun", { bubbles: true }) as TransitionEvent;
  Object.defineProperty(event, "propertyName", { value: property });
  Object.defineProperty(event, "elapsedTime", { value: seconds });
  element.dispatchEvent(event);
}

/** jsdom lays nothing out; the indicator is measured, so the boxes are supplied. */
function box(button: HTMLElement, left: number, width: number): void {
  Object.defineProperty(button, "offsetLeft", { configurable: true, value: left });
  Object.defineProperty(button, "offsetWidth", { configurable: true, value: width });
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  installMotionLog();
  clearMotionLog();
});

afterEach(() => {
  cleanup();
  forceReducedMotion(null);
  vi.useRealTimers();
});

// --- the durations are the tokens ------------------------------------------

describe("D61: the two beats are the tokens, not numbers typed twice", () => {
  const css = readFileSync(join(process.cwd(), "src", "index.css"), "utf8");

  it("uses base for the rows and fast for the fade and the arrival", () => {
    expect(css).toContain("--transition-duration-base: 200ms");
    expect(css).toContain("--transition-duration-fast: 150ms");
    // The rows' 200ms lives in one class, on the token.
    expect(COLLAPSE_FADE_AFTER).toBe(60);
    expect(SWAP_FADE_MS).toBe(150);
  });
});

// --- the accordion --------------------------------------------------------

describe("Collapse", () => {
  it("opens its rows at base, and stays mounted while shut", async () => {
    const view = render(
      <Collapse open={false}>
        <p>body</p>
      </Collapse>,
    );
    const node = () => view.container.querySelector<HTMLElement>("[data-component='Collapse']")!;
    expect(node().dataset.collapseMode).toBe("rows");
    expect(node().style.gridTemplateRows).toBe("0fr");
    expect(node().className).toContain("transition:grid-template-rows");
    expect(node().className).toContain("--transition-duration-base");
    // Mounted but out of the way: a collapse that is only visually shut is a trap.
    expect(view.getByText("body")).toBeTruthy();
    expect(view.container.querySelector("[inert]")).not.toBeNull();

    view.rerender(
      <Collapse open>
        <p>body</p>
      </Collapse>,
    );
    expect(node().style.gridTemplateRows).toBe("1fr");
    expect(view.container.querySelector("[inert]")).toBeNull();
  });

  it("records grid-template-rows at 200ms in the motion log", async () => {
    render(
      <Collapse open>
        <p>body</p>
      </Collapse>,
    );
    const node = document.querySelector<HTMLElement>("[data-component='Collapse']")!;
    reportTransition(node, "grid-template-rows", 0.2);
    expect(motionLog().at(-1)).toMatchObject({
      property: "grid-template-rows",
      durationMs: 200,
      kind: "transition",
    });
  });

  it("fades instead when the body holds more than sixty rows", async () => {
    const rows = Array.from({ length: COLLAPSE_FADE_AFTER + 1 }, (_, index) => (
      <p key={index}>row {index}</p>
    ));
    const view = render(<Collapse open={false} count={rows.length}>{rows}</Collapse>);
    const node = () => view.container.querySelector<HTMLElement>("[data-component='Collapse']")!;
    expect(node().dataset.collapseMode).toBe("fade");
    // No height animation at all: the rows snap, so the wall is laid out once.
    expect(node().className).not.toContain("transition:grid-template-rows");
    const body = node().firstElementChild as HTMLElement;
    expect(body.className).toContain("transition-opacity");
    expect(body.className).toContain("duration-fast");
    expect(body.className).toContain("opacity-0");

    view.rerender(<Collapse open count={rows.length}>{rows}</Collapse>);
    const openBody = node().firstElementChild as HTMLElement;
    expect(openBody.className).toContain("opacity-100");
    reportTransition(openBody, "opacity", 0.15);
    expect(motionLog().at(-1)).toMatchObject({ property: "opacity", durationMs: 150 });
  });

  it("drops the row transition under reduced motion and keeps the fade", () => {
    forceReducedMotion(true);
    const view = render(<Collapse open><p>body</p></Collapse>);
    const node = view.container.querySelector<HTMLElement>("[data-component='Collapse']")!;
    expect(node.dataset.motion).toBe("instant");
    expect(node.className).not.toContain("transition:grid-template-rows");
    // The rows still *are* the mechanism; only the movement is gone.
    expect(node.style.gridTemplateRows).toBe("1fr");

    const fading = render(<Collapse open count={COLLAPSE_FADE_AFTER + 1}><p>big</p></Collapse>);
    const body = fading.container.querySelector<HTMLElement>(
      "[data-component='Collapse']",
    )!.firstElementChild as HTMLElement;
    // Opacity is state: the rules keep it, and so does this.
    expect(body.className).toContain("transition-opacity");
  });
});

describe("CollapseChevron", () => {
  it("turns with the body, at move", () => {
    const view = render(<CollapseChevron open />);
    const glyph = view.container.querySelector<HTMLElement>("[data-chevron]")!;
    expect(glyph.dataset.chevron).toBe("open");
    expect(glyph.className).toContain("rotate-90");
    // D96: `rotate-90` sets the `rotate` property, so the transition has to name it —
    // `transition-transform` alone left the chevron snapping round.
    expect(glyph.className).toContain("transition-[transform,translate,scale,rotate]");
    // D156: the marker turns at `move`, the slowest token, because at `base` the flip
    // was over before the eye found it — the owner read that as no animation at all.
    // The rows themselves still open at `base`; only the glyph took the longer clock.
    expect(glyph.className).toContain("duration-move");

    view.rerender(<CollapseChevron open={false} />);
    expect(glyph.className).not.toContain("rotate-90");
    expect(glyph.dataset.chevron).toBe("closed");
  });

  it("turns without a transition under reduced motion", () => {
    forceReducedMotion(true);
    const view = render(<CollapseChevron open />);
    const glyph = view.container.querySelector<HTMLElement>("[data-chevron]")!;
    expect(glyph.className).toContain("rotate-90");
    expect(glyph.className).not.toContain("transition-[transform,translate,scale,rotate]");
  });
});

// --- the month accordion --------------------------------------------------

describe("MonthAccordion", () => {
  it("folds its groups through a Collapse and never animates the day strip", () => {
    const view = render(
      <MonthAccordion
        title="November 2026"
        issueCount={137}
        groupCount={15}
        days={[0, 1, 2, 4, 0, 0, 3]}
        open={false}
        onToggle={() => {}}
      >
        <ul>
          <li>row</li>
        </ul>
      </MonthAccordion>,
    );
    const body = view.container.querySelector<HTMLElement>("[data-component='Collapse']")!;
    expect(body.dataset.state).toBe("closed");
    expect(body.dataset.collapseMode).toBe("rows");
    // The chevron and the trigger agree about the state.
    expect(view.container.querySelector<HTMLElement>("[data-chevron]")!.dataset.chevron).toBe(
      "closed",
    );
    expect(screen.getByRole("button", { name: /November 2026/ }).getAttribute("aria-expanded")).toBe(
      "false",
    );

    // The strip is a picture of which days were read; a moving picture of a fact is a lie.
    const cells = Array.from(view.container.querySelectorAll<HTMLElement>("[data-day]"));
    expect(cells).toHaveLength(7);
    for (const cell of cells) expect(cell.className).not.toContain("transition");
  });

  it("fades a month with more groups than the cap", () => {
    const children = Array.from({ length: COLLAPSE_FADE_AFTER + 1 }, (_, index) => (
      <li key={index}>group {index}</li>
    ));
    const view = render(
      <MonthAccordion
        title="December 2026"
        issueCount={900}
        groupCount={children.length}
        days={[1]}
        open
        onToggle={() => {}}
      >
        <ul>{children}</ul>
      </MonthAccordion>,
    );
    const body = view.container.querySelector<HTMLElement>("[data-component='Collapse']")!;
    expect(body.dataset.collapseMode).toBe("fade");
  });
});

// --- the tabs -------------------------------------------------------------

const SHELF_TABS = [
  { value: "all", label: "All", count: 113 },
  { value: "favourites", label: "Favourites", count: 4 },
];

/** The tabs own nothing but their value, exactly as a page hands them one. */
function TwoTabs() {
  const [value, setValue] = useState<string>("all");
  return (
    <Tabs
      tabs={SHELF_TABS}
      value={value}
      onChange={setValue}
      ariaLabel="Shelf status"
    />
  );
}

describe("Tabs", () => {
  it("places the underline without a transition, then slides it on a click", async () => {
    render(<TwoTabs />);
    const indicator = () =>
      document.querySelector<HTMLElement>("[data-tab-indicator]")!;
    const tabs = () => Array.from(document.querySelectorAll<HTMLElement>('[role="tab"]'));

    // Nothing animates on first paint: the underline is placed, not animated there.
    expect(indicator().dataset.sliding).toBe("false");
    expect(indicator().className).not.toContain("transition-transform");

    box(tabs()[0], 0, 40);
    box(tabs()[1], 120, 90);

    await act(async () => {
      fireEvent.click(tabs()[1]);
    });
    expect(indicator().dataset.sliding).toBe("true");
    expect(indicator().className).toContain("transition-transform");
    expect(indicator().className).toContain("duration-base");
    expect(indicator().style.transform).toBe("translateX(120px) scaleX(90)");
    expect(indicator().dataset.indicatorLeft).toBe("120");
    expect(indicator().dataset.indicatorWidth).toBe("90");

    reportTransition(indicator(), "transform", 0.2);
    expect(motionLog().at(-1)).toMatchObject({
      property: "transform",
      durationMs: 200,
    });

    // The slide is over inside one beat; the flag clears so the next placement is
    // instant again.
    await advance(300);
    expect(indicator().dataset.sliding).toBe("false");
    expect(indicator().className).not.toContain("transition-transform");
  });

  it("places the underline instantly under reduced motion", async () => {
    forceReducedMotion(true);
    render(<TwoTabs />);
    const tabs = () => Array.from(document.querySelectorAll<HTMLElement>('[role="tab"]'));
    box(tabs()[1], 120, 90);
    await act(async () => {
      fireEvent.click(tabs()[1]);
    });
    const indicator = document.querySelector<HTMLElement>("[data-tab-indicator]")!;
    expect(indicator.dataset.motion).toBe("instant");
    expect(indicator.className).not.toContain("transition-transform");
    // It still lands where the label is: the placement is not the animation.
    expect(indicator.style.transform).toBe("translateX(120px) scaleX(90)");
  });

  it("leaves the mobile select without movement while keeping colour feedback", () => {
    const view = render(
      <TabSelect
        tabs={SHELF_TABS}
        value="all"
        onChange={() => {}}
        ariaLabel="Shelf status"
      />,
    );
    const select = view.container.querySelector<HTMLSelectElement>("[data-component='TabSelect']")!;
    expect(select.tagName).toBe("SELECT");
    expect(select.className).toContain("transition-colors");
    expect(select.className).not.toContain("transition-transform");
    expect(select.className).not.toContain("transition-opacity");
    expect(select.className).not.toContain("transition-all");
  });
});

// --- the panel ------------------------------------------------------------

function Panelled({ value }: { value: string }) {
  return (
    <TabPanel value={value}>
      <p>panel {value}</p>
    </TabPanel>
  );
}

describe("TabPanel", () => {
  it("brightens the new panel over one canary beat, and not on first paint", async () => {
    const view = render(<Panelled value="all" />);
    const panel = () => view.container.querySelector<HTMLElement>("[data-component='TabPanel']")!;
    expect(panel().dataset.swapPhase).toBe("idle");
    expect(panel().dataset.tabPanel).toBe("all");
    expect(panel().className).toContain("opacity-100");

    view.rerender(<Panelled value="favourites" />);
    expect(panel().dataset.tabPanel).toBe("favourites");
    expect(panel().dataset.swapPhase).toBe("arriving");
    expect(panel().className).toContain("opacity-60");
    reportTransition(panel(), "opacity", 0.15);
    expect(motionLog().at(-1)).toMatchObject({ property: "opacity", durationMs: 150 });

    await frame();
    expect(panel().dataset.swapPhase).toBe("idle");
    expect(panel().className).toContain("opacity-100");
  });
});
