/**
 * D59 done-check, the parts jsdom can prove.
 *
 * Three behaviours, none of them pixels:
 *
 * - `Skeleton` says nothing for 200ms and then pulses, which is the delay that stops a
 *   local API's answer from flashing a placeholder.
 * - `ResultsSwap` keeps the previous results where they are, dims them only after 150ms
 *   of waiting, and brightens them back over one `fast` beat; a faster answer never
 *   dims, and a first load never dims (the page draws a skeleton instead).
 * - the pointer-rest prefetch waits for 100ms of rest, is cancelled by a leave, skips
 *   touch, and fires at once on focus.
 *
 * The clocks are fake, so the numbers here are the ones the code asks for; the covers
 * and the real API's 800ms are the driver's test, `tests/test_loading_swap.py`.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/** Timers advance inside `act`, so the state a timer sets is in the DOM when we look. */
async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

/**
 * D106: the forbidden utility, spelled so Tailwind does not emit a rule for it.
 * The compiler scans source text, test files included, so the literal here would put a
 * dead blanket-transition rule in the shipped stylesheet that no element carries.
 */
const BLANKET_TRANSITION = ["transition", "all"].join("-");
import { useState } from "react";

import { FadeImage } from "./components/ui/FadeImage";
import { ResultsSwap } from "./components/ui/ResultsSwap";
import { Skeleton } from "./components/ui/Skeleton";
import { GridSkeleton } from "./components/ui/GridSkeleton";
import { clear as clearCache } from "./lib/cache";
import { PREFETCH_REST_MS, useRestPrefetch } from "./lib/prefetch";
import {
  SWAP_DIM_AFTER_MS,
  SWAP_FADE_MS,
  swapContainerClass,
} from "./lib/swapping";
import { clearMotionLog, installMotionLog, motionLog } from "./dev/motionLog";
import { forceReducedMotion } from "./lib/motion";

import { readFileSync } from "node:fs";
import { join } from "node:path";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  forceReducedMotion(null);
});

describe("D59: the durations are the tokens, not numbers typed twice", () => {
  /**
   * The stylesheet is read from disk, as `motion_foundation.test.tsx` does: jsdom has no
   * layout engine, so a class name is only a claim until the token behind it is read.
   * This is the pairing — `duration-fast` is the 150ms the swap's dim and arrival use,
   * and `duration-base` is the 200ms the cover's fade uses.
   */
  const css = readFileSync(join(process.cwd(), "src", "index.css"), "utf8");

  it("pairs duration-fast with 150ms and duration-base with 200ms", () => {
    expect(css).toContain("--transition-duration-fast: 150ms");
    expect(css).toContain("--transition-duration-base: 200ms");
    expect(SWAP_FADE_MS).toBe(150);
    expect(SWAP_DIM_AFTER_MS).toBe(150);
    expect(swapContainerClass("dim")).toContain("duration-fast");
    expect(swapContainerClass("dim")).toContain("transition-opacity");
    expect(swapContainerClass("dim")).not.toContain(BLANKET_TRANSITION);
  });

  it("keeps opacity under reduced motion: only movement opt-ins are stopped", () => {
    // The one loop the pulse uses; its 1.6s lives on the element, which the skeleton
    // test above asserts, and the keyframes only say what moves (opacity, nothing else).
    expect(css).toContain("@keyframes skeleton-pulse");
    expect(css).toContain("prefers-reduced-motion: reduce");
    // The reduce block stops movement by targeting the `data-motion-move` opt-in, so an
    // opacity-only surface — this swap — keeps its dim and its fade.
    expect(css).toContain("[data-motion-move]");
    expect(swapContainerClass("dim")).not.toContain("motion-move");
  });
});

describe("D59: the skeleton waits, then pulses", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  it("draws nothing for 200ms and then the pulse", async () => {
    render(<Skeleton label="Loading the shelf" />);
    const box = screen.getByRole("status");
    expect(box.dataset.visible).toBe("false");
    expect(box.className).not.toContain("skeleton-pulse");

    await advance(199);
    expect(box.dataset.visible).toBe("false");

    await advance(1);
    expect(box.dataset.visible).toBe("true");
    // An opacity pulse over 1.6s, never a shimmer: the one loop DESIGN.md allows.
    expect(box.className).toContain("skeleton-pulse_1.6s_ease-in-out");
    expect(box.className).toContain("opacity-100");
  });

  it("keeps the pulse under reduced motion, and a grid asks for it once per box", async () => {
    forceReducedMotion(true);
    render(<GridSkeleton count={3} label="Loading" />);
    expect(document.querySelector('[data-component="GridSkeleton"]')).not.toBeNull();
    await advance(200);
    const boxes = document.querySelectorAll('[data-component="Skeleton"]');
    expect(boxes).toHaveLength(3);
    for (const box of boxes) {
      expect((box as HTMLElement).dataset.visible).toBe("true");
      expect(box.className).toContain("skeleton-pulse");
    }
  });
});

describe("D59: a swap dims the old results, never blanks them", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  function Harness({ start = true }: { start?: boolean }) {
    const [pending, setPending] = useState(false);
    return (
      <>
        <button type="button" onClick={() => setPending(start)}>
          go
        </button>
        <button type="button" onClick={() => setPending(false)}>
          land
        </button>
        <ResultsSwap pending={pending} shown surface="test">
          <p data-old>volumes</p>
        </ResultsSwap>
      </>
    );
  }

  const container = () =>
    document.querySelector<HTMLElement>('[data-component="ResultsSwap"]')!;

  it("stays at full for 149ms and dims to 60% at 150ms, with the old rows still there", async () => {
    render(<Harness />);
    fireEvent.click(screen.getByText("go"));

    await advance(SWAP_DIM_AFTER_MS - 1);
    expect(container().dataset.swapPhase).toBe("idle");

    await advance(1);
    expect(container().dataset.swapPhase).toBe("dim");
    expect(container().className).toContain("opacity-60");
    // The previous results are still mounted: nothing blanked.
    expect(screen.getByText("volumes")).toBeTruthy();
  });

  it("brightens back over one fast beat on arrival", async () => {
    render(<Harness />);
    fireEvent.click(screen.getByText("go"));
    await advance(SWAP_DIM_AFTER_MS);
    expect(container().dataset.swapPhase).toBe("dim");

    await act(async () => {
      fireEvent.click(screen.getByText("land"));
    });
    // Arrival renders at the dimmed opacity first, so the transition has somewhere to
    // start from, and the class list is the one the token names.
    expect(container().dataset.swapPhase).toBe("arriving");
    expect(swapContainerClass("arriving")).toContain("duration-fast");
    expect(swapContainerClass("arriving")).toContain("opacity-60");

    await advance(16);
    expect(container().dataset.swapPhase).toBe("idle");
    expect(container().className).toContain("opacity-100");
  });

  it("never dims when the answer lands inside 150ms", async () => {
    render(<Harness />);
    fireEvent.click(screen.getByText("go"));
    await advance(40);
    await act(async () => {
      fireEvent.click(screen.getByText("land"));
    });
    await advance(SWAP_DIM_AFTER_MS * 4);
    expect(container().dataset.swapPhase).toBe("idle");
    expect(container().className).not.toContain("opacity-60");
  });

  it("never dims a region that has no previous results — that is a first load", async () => {
    render(
      <ResultsSwap pending shown={false} surface="first">
        <p>nothing yet</p>
      </ResultsSwap>,
    );
    await advance(SWAP_DIM_AFTER_MS * 4);
    expect(container().dataset.swapPhase).toBe("idle");
  });
});

describe("D59: a pointer that rests warms the page, a sweep does not", () => {
  const realFetch = globalThis.fetch;

  beforeEach(() => {
    vi.useFakeTimers();
    // D52's cache is module state: a URL warmed by the previous test would make this
    // one's intent a no-op, and the assertion would be about the cache, not the hook.
    clearCache();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({}), { status: 200 })),
    );
  });

  afterEach(() => {
    vi.stubGlobal("fetch", realFetch);
  });

  function Card() {
    const rest = useRestPrefetch("#/volumes/424242");
    // `tabIndex` because a real card's link is what receives focus; the div only has to
    // be reachable for jsdom to fire the same events a browser does.
    return (
      <div data-card tabIndex={0} {...rest}>
        Batman
      </div>
    );
  }

  const calls = () => (globalThis.fetch as unknown as { mock: { calls: unknown[] } }).mock.calls.length;

  it("waits 100ms of rest, then asks once", async () => {
    render(<Card />);
    fireEvent.pointerEnter(document.querySelector("[data-card]")!, { pointerType: "mouse" });
    await advance(PREFETCH_REST_MS - 1);
    expect(calls()).toBe(0);
    await advance(1);
    expect(calls()).toBe(1);
  });

  it("cancels when the pointer moves on", async () => {
    render(<Card />);
    fireEvent.pointerEnter(document.querySelector("[data-card]")!, { pointerType: "mouse" });
    await advance(PREFETCH_REST_MS - 20);
    fireEvent.pointerLeave(document.querySelector("[data-card]")!);
    await advance(PREFETCH_REST_MS * 3);
    expect(calls()).toBe(0);
  });

  it("skips touch, where the tap is the decision", async () => {
    render(<Card />);
    fireEvent.pointerEnter(document.querySelector("[data-card]")!, { pointerType: "touch" });
    await advance(PREFETCH_REST_MS * 3);
    expect(calls()).toBe(0);
  });

  it("goes at once on focus, because tabbing to a card is intent", async () => {
    render(<Card />);
    await act(async () => {
      // A real focus: the element is focusable, so jsdom sends `focus` and `focusin`.
      document.querySelector<HTMLElement>("[data-card]")!.focus();
      await Promise.resolve();
    });
    expect(calls()).toBe(1);
    await advance(PREFETCH_REST_MS * 2);
    expect(calls()).toBe(1);
  });
});

describe("D59: what the motion log records for a swap", () => {
  /**
   * jsdom fires no transitions, so the event is dispatched and the log reads it the way
   * `motion_foundation.test.tsx` does: the element is the swap container, the property is
   * `opacity`, and the duration is the 150ms the `fast` token names. What this pins is
   * that the dim and the arrival are one opacity transition on one element, not a
   * cascade of them.
   */
  it("records an opacity transition of 150ms on the container", async () => {
    installMotionLog();
    clearMotionLog();
    render(
      <ResultsSwap pending={false} shown surface="log">
        <p>rows</p>
      </ResultsSwap>,
    );
    const container = document.querySelector<HTMLElement>('[data-component="ResultsSwap"]')!;
    container.style.transitionDuration = `${SWAP_FADE_MS}ms`;
    const event = new Event("transitionrun", { bubbles: true }) as TransitionEvent;
    Object.defineProperty(event, "propertyName", { value: "opacity" });
    container.dispatchEvent(event);

    const entry = motionLog().at(-1);
    expect(entry).toMatchObject({
      selector: 'div[data-component="ResultsSwap"]',
      property: "opacity",
      durationMs: SWAP_FADE_MS,
      kind: "transition",
    });
    expect(window.__motionLog?.at(-1)?.property).toBe("opacity");
  });
});

describe("D59: the cover fade is the asset's, and it steps aside on a long list", () => {
  it("fades an image when it loads, and never before", () => {
    render(<FadeImage src="/cover.jpg" />);
    const image = document.querySelector<HTMLImageElement>("[data-fade-image]")!;
    // Held at zero until the browser says it decoded: the fade hangs off the asset, so a
    // route mounted from D52's cache does not animate its grid.
    expect(image.className).toContain("opacity-0");
    expect(image.className).toContain("transition-opacity");
    fireEvent.load(image);
    expect(image.className).toContain("opacity-100");
    expect(document.querySelector('[data-component="FadeImage"]')?.getAttribute("data-fade-state")).toBe("loaded");
  });

  it("does not animate a list past the 100-node cap", () => {
    render(<FadeImage src="/cover.jpg" fade={false} />);
    const image = document.querySelector<HTMLImageElement>("[data-fade-image]")!;
    expect(image.className).not.toContain("transition-opacity");
  });
});
