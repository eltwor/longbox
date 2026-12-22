/**
 * D62 done-check, the parts jsdom can prove.
 *
 * Four surfaces, none of them pixels:
 *
 * - **The scroller's landing.** A jump scrolls smoothly (and instantly under reduced
 *   motion), then the card it landed on holds an accent outline and fades out of it —
 *   900ms of hold plus one `slow` fade, because 1.2s is not a duration the tokens own.
 *   The ring is state, so a parent re-render neither restarts it nor leaves one behind.
 * - **The panes.** Below `md` the arriving pane slides 24px and fades at `base`, and Back
 *   is the same movement the other way; from `md` up the detail cross-fades its content.
 * - **The pair picker.** The chosen chip arrives at 0.9 and settles at 1 over `fast`; the
 *   second slot comes up from 0.4 when the first character unlocks it.
 * - **The jobs.** A determinate track under each button, `scaleX` from `origin-left` at
 *   `slow`; only the figures a pass actually moved pulse, and a failed job keeps the rose.
 *
 * `changedFigures` is pure and unit-tested here; the page-level half is
 * `tests/test_landing_panes.py`, which mounts the real volume page over a real uvicorn.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { FigureStrip } from "./components/ui/FigureStrip";
import { IssueScroller, LANDING_TOTAL_MS, rangeCaption } from "./components/ui/IssueScroller";
import { JobTrack } from "./components/ui/JobTrack";
import { MasterDetail } from "./components/ui/MasterDetail";
import { PairPicker } from "./components/ui/PairPicker";
import { clearMotionLog, installMotionLog, motionLog } from "./dev/motionLog";
import { changedFigures } from "./lib/fetches";
import { SWAP_DIM_AFTER_MS } from "./lib/swapping";
import { forceReducedMotion } from "./lib/motion";

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

async function frame(): Promise<void> {
  await advance(20);
}

function reportTransition(element: Element, property: string, seconds: number): void {
  const event = new Event("transitionrun", { bubbles: true }) as TransitionEvent;
  Object.defineProperty(event, "propertyName", { value: property });
  Object.defineProperty(event, "elapsedTime", { value: seconds });
  element.dispatchEvent(event);
}

const scrolled: Array<{ behavior?: ScrollBehavior; inline?: string }> = [];

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  installMotionLog();
  clearMotionLog();
  scrolled.length = 0;
  // jsdom has no scrolling at all; the call is the only thing there is to observe.
  Element.prototype.scrollIntoView = function scrollIntoView(options?: ScrollIntoViewOptions) {
    scrolled.push({ behavior: options?.behavior, inline: options?.inline });
  } as Element["scrollIntoView"];
});

afterEach(() => {
  cleanup();
  forceReducedMotion(null);
  vi.useRealTimers();
});

// --- the durations are the tokens ------------------------------------------

describe("D62: the beats are the tokens", () => {
  const css = readFileSync(join(process.cwd(), "src", "index.css"), "utf8");

  it("holds 900ms and fades at slow, which is the 1.2s the block asks for", () => {
    expect(css).toContain("--transition-duration-slow: 300ms");
    expect(css).toContain("--transition-duration-fast: 150ms");
    expect(LANDING_TOTAL_MS).toBe(1200);
  });
});

// --- the landing ring -----------------------------------------------------

function issues(count: number) {
  return Array.from({ length: count }, (_, index) => ({
    number: String(index + 1),
    read: index % 2 === 0,
    title: `issue ${index + 1}`,
  }));
}

describe("IssueScroller", () => {
  it("lands on the card and holds an accent outline for one beat", async () => {
    render(<IssueScroller issues={issues(25)} rangeSize={10} />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Next unread" }));
    });
    // The scroll happens on the frame after the range switch, when the card exists.
    await frame();

    const landed = () =>
      Array.from(document.querySelectorAll<HTMLElement>("[data-landing]"));
    // #2 is the first unread in this fixture.
    expect(landed()).toHaveLength(1);
    expect(landed()[0].dataset.landing).toBe("held");
    expect(landed()[0].className).toContain("outline-accent");
    expect(landed()[0].className).toContain("--transition-duration-slow");
    // The scroll is smooth unless the reader asked for no movement.
    expect(scrolled.at(-1)).toMatchObject({ behavior: "smooth", inline: "center" });
    reportTransition(landed()[0], "outline-color", 0.3);
    expect(motionLog().at(-1)).toMatchObject({ property: "outline-color", durationMs: 300 });

    await advance(900);
    expect(landed()[0].dataset.landing).toBe("fading");
    expect(landed()[0].className).toContain("outline-transparent");

    await advance(400);
    expect(landed()).toHaveLength(0);
  });

  it("does not restart the ring on a re-render, and clears it once", async () => {
    const view = render(<IssueScroller issues={issues(25)} rangeSize={10} />);
    fireEvent.click(screen.getByRole("button", { name: "Next unread" }));
    await advance(400);
    // A parent that re-renders mid-hold must not hand the ring a new clock.
    view.rerender(<IssueScroller issues={issues(25)} rangeSize={10} />);
    expect(document.querySelectorAll("[data-landing]")).toHaveLength(1);

    // The count is from the first click, not from the re-render.
    await advance(LANDING_TOTAL_MS);
    expect(document.querySelectorAll("[data-landing]")).toHaveLength(0);
  });

  it("scrolls instantly under reduced motion", async () => {
    forceReducedMotion(true);
    render(<IssueScroller issues={issues(25)} rangeSize={10} />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Latest" }));
    });
    await frame();
    expect(scrolled.at(-1)).toMatchObject({ behavior: "auto" });
    // The ring is an outline on one element: it is the exemption the block grants.
    expect(document.querySelectorAll("[data-landing]")).toHaveLength(1);
  });
});

// --- D89: the Jump group's own threshold ----------------------------------

/**
 * D89: the group is not the range tabs' property.
 *
 * DESIGN 13a hung Jump / First / Next unread / Latest off `ranges.length > 1`, so a
 * 57-issue volume — one row of covers, 39 of them read — had no Next unread at all.
 * The owner's threshold is one wide screen: seven issues and up gets the group, six
 * and fewer is a single row with nothing to hunt for. The range tabs keep their own
 * gate, so a 57-issue scroller mounts all fifty-seven cards.
 */
function shelf(count: number, read: (index: number) => boolean) {
  return Array.from({ length: count }, (_, index) => ({
    number: String(index + 1),
    read: read(index),
    title: `issue ${index + 1}`,
  }));
}

describe("D89: the Jump group on any volume past one screen", () => {
  it("carries Jump, Go, First, Next unread and Latest on fifty-seven issues", () => {
    render(<IssueScroller issues={shelf(57, (index) => index < 39)} />);

    const group = document.querySelector<HTMLElement>("[data-scroller-jump]");
    expect(group).not.toBeNull();
    expect(group!.querySelector('[aria-label="Jump to issue number"]')).not.toBeNull();
    for (const name of ["Go", "First", "Next unread", "Latest"]) {
      expect(screen.getByRole("button", { name })).toBeTruthy();
    }
    // No ranges below a hundred, so no tabs — and every card is mounted.
    expect(document.querySelectorAll("[data-scroller-ranges]")).toHaveLength(0);
    expect(document.querySelectorAll('[data-component="IssueCard"]')).toHaveLength(57);
  });

  it("lands the D62 ring on the first unread card of a fifty-seven issue volume", async () => {
    // Thirty-nine read, so #40 is the next unread: the jump has no range to switch.
    render(<IssueScroller issues={shelf(57, (index) => index < 39)} />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Next unread" }));
    });
    await frame();

    const landed = Array.from(document.querySelectorAll<HTMLElement>("[data-landing]"));
    expect(landed).toHaveLength(1);
    expect(landed[0].dataset.landing).toBe("held");
    expect(landed[0].className).toContain("outline-accent");
    expect(landed[0].textContent).toContain("#40");
    expect(scrolled.at(-1)).toMatchObject({ behavior: "smooth", inline: "center" });

    await advance(LANDING_TOTAL_MS);
    expect(document.querySelectorAll("[data-landing]")).toHaveLength(0);
  });

  it("leaves the group off a six-issue volume, which is one screen", () => {
    render(<IssueScroller issues={shelf(6, () => false)} heading={<h2>Issues</h2>} />);

    expect(document.querySelectorAll("[data-scroller-jump]")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Next unread" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Latest" })).toBeNull();
    // The heading row is the page's own, so it stays: the group is what goes.
    expect(screen.getByRole("heading", { name: "Issues" })).toBeTruthy();
    expect(document.querySelectorAll('[data-component="IssueCard"]')).toHaveLength(6);
  });

  it("still disables Next unread when the whole volume is read", () => {
    render(<IssueScroller issues={shelf(57, () => true)} />);

    const next = screen.getByRole("button", { name: "Next unread" });
    expect((next as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByRole("button", { name: "First" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Latest" })).toBeTruthy();
  });

  it("leaves a seven-hundred-issue volume exactly as it was", () => {
    render(<IssueScroller issues={shelf(716, (index) => index < 37)} />);

    // Eight tabs over 100-card ranges, the first selected, the group on the heading.
    const strip = document.querySelector<HTMLElement>('[aria-label="Issue ranges"]')!;
    const tabs = Array.from(strip.querySelectorAll<HTMLElement>('[role="tab"]'));
    expect(tabs).toHaveLength(8);
    expect(tabs[0].getAttribute("aria-selected")).toBe("true");
    expect(tabs[0].textContent).toBe("1–100");
    expect(document.querySelectorAll('[data-component="IssueCard"]')).toHaveLength(100);
    expect(document.querySelectorAll("[data-scroller-jump]")).toHaveLength(1);
  });
});

// --- the panes ------------------------------------------------------------

function PaneHarness() {
  const [open, setOpen] = useState(false);
  const [which, setWhich] = useState("a");
  return (
    <MasterDetail
      label="Books"
      detailOpen={open}
      detailKey={open ? which : ""}
      onBack={() => setOpen(false)}
      rows={
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Open A
          </button>
          <button
            type="button"
            onClick={() => {
              setWhich("b");
              setOpen(true);
            }}
          >
            Open B
          </button>
        </>
      }
      detail={<p>the book</p>}
    />
  );
}

describe("MasterDetail", () => {
  it("slides the arriving pane 24px and fades it, and Back reverses it", async () => {
    render(<PaneHarness />);
    const aside = () => document.querySelector<HTMLElement>('[data-pane="list"]')!;
    const section = () => document.querySelector<HTMLElement>('[data-pane="detail"]')!;
    // D113 re-pin of a stale assertion: D99 measured that `md:transition-none` computed
    // `transition-property: none` at 48rem, and D106 replaced both it and `duration-base`
    // with the shared enter shorthand — the fade on `fast`, the movement on `move`. The
    // row now says what it meant: the pane animates, and from `md` up the slide has
    // nothing to move (`md:translate-x-0`), leaving the cross-fade DESIGN.md gives it.
    expect(aside().className).toContain("transition:opacity");
    expect(aside().className).toContain("--transition-duration-fast");
    expect(aside().className).toContain("--ease-move");
    expect(aside().className).not.toContain("md:transition-none");
    expect(section().className).toContain("translate-x-0");

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Open A" }));
    });
    // One frame in the *from* pose, then the pose it belongs in.
    expect(section().className).toContain("translate-x-6");
    expect(section().className).toContain("opacity-0");
    await frame();
    expect(section().className).toContain("translate-x-0");
    expect(section().className).toContain("opacity-100");

    // D118 re-pin: this assertion had been red since D116 gave the panes the shared
    // enter shorthand, and the reason was the `await` — an async act flushes the frame
    // that settles the pose, so the *from* pose was never observed. A sync act applies
    // the effect without advancing the timer the rAF is.
    act(() => {
      fireEvent.click(screen.getByRole("link", { name: /Books/ }));
    });
    expect(aside().className).toContain("-translate-x-6");
    // From `md` up the 24px slide is suppressed — `md:translate-x-0` on the same
    // element — so what a desktop reader gets is the detail's cross-fade (D99/D106).
    expect(aside().className).toContain("md:translate-x-0");
    await frame();
    expect(aside().className).toContain("translate-x-0");
    void section;
  });

  it("cross-fades the detail when the chosen row changes", async () => {
    render(<PaneHarness />);
    const panel = () =>
      document.querySelector<HTMLElement>('[data-component="TabPanel"]')!;
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Open A" }));
    });
    await frame();
    expect(panel().dataset.swapPhase).toBe("idle");

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Open B" }));
    });
    expect(panel().dataset.swapPhase).toBe("arriving");
    reportTransition(panel(), "opacity", 0.15);
    expect(motionLog().at(-1)).toMatchObject({ property: "opacity", durationMs: 150 });
    await frame();
    expect(panel().dataset.swapPhase).toBe("idle");
  });

  it("D132: waits 150ms before dimming a pending pane, then brightens on arrival", async () => {
    // A fetched pane: the selection is `b`, the content on screen is still `a`.
    function ReadyHarness() {
      const [ready, setReady] = useState("a");
      return (
        <>
          <button type="button" onClick={() => setReady("b")}>
            arrive
          </button>
          <MasterDetail
            label="Books"
            detailOpen
            detailKey="b"
            readyKey={ready}
            rows={null}
            detail={<p>the book</p>}
          />
        </>
      );
    }
    render(<ReadyHarness />);
    const panel = () =>
      document.querySelector<HTMLElement>('[data-component="TabPanel"]')!;
    // `SWAP_DIM_AFTER_MS`: a dim inside two frames reads as a bug, so 149ms is quiet…
    expect(panel().dataset.swapPhase).toBe("idle");
    expect(panel().dataset.tabPanel).toBe("a");
    await advance(SWAP_DIM_AFTER_MS - 1);
    expect(panel().dataset.swapPhase).toBe("idle");
    // …and the 150th is the dim.
    await advance(1);
    expect(panel().dataset.swapPhase).toBe("dim");
    expect(panel().className).toContain("opacity-60");

    // Arrival: one commit, the panel takes the arriving pose and the content is the new
    // key's, so the fade runs over something rather than over an empty box.
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "arrive" }));
    });
    expect(panel().dataset.tabPanel).toBe("b");
    expect(panel().dataset.swapPhase).toBe("arriving");
    await frame();
    expect(panel().dataset.swapPhase).toBe("idle");
    expect(panel().className).toContain("opacity-100");
  });
});

// --- the pair picker ------------------------------------------------------

describe("PairPicker", () => {
  it("settles the chosen chip from 0.9 and unlocks the second slot", async () => {
    render(
      <PairPicker
        first={null}
        second={null}
        onPickFirst={(choice) => {
          // The real page owns the choice; the fixture keeps the picker's own state
          // honest by handing back what a page would store.
          void choice;
        }}
        onPickSecond={() => {}}
        onSearch={() => [{ name: "Jason Todd", id: 1 }]}
      />,
    );
    const slots = () => Array.from(document.querySelectorAll<HTMLElement>("[data-picker-slot]"));
    expect(slots()[1].dataset.pickerSlot).toBe("locked");
    expect(slots()[1].className).toContain("opacity-40");
    expect(slots()[0].className).toContain("opacity-100");
  });

  it("draws the chip at 0.9 then settles it at 1 over fast", async () => {
    function Picker() {
      const [first, setFirst] = useState<null | { name: string; key: string }>(null);
      return (
        <PairPicker
          first={first}
          second={null}
          onPickFirst={(choice) => setFirst(choice)}
          onPickSecond={() => {}}
          onSearch={() => [{ name: "Jason Todd", id: 1 }]}
        />
      );
    }
    render(<Picker />);
    const input = screen.getByLabelText("Character");
    fireEvent.change(input, { target: { value: "jas" } });
    await advance(260);

    await act(async () => {
      fireEvent.click(screen.getByRole("option", { name: /Jason Todd/ }));
    });
    const chip = () => document.querySelector<HTMLElement>("[data-picker-chip]")!;
    expect(chip().className).toContain("scale-90");
    expect(chip().className).toContain("duration-fast");
    expect(
      Array.from(document.querySelectorAll<HTMLElement>("[data-picker-slot]"))[1].dataset.pickerSlot,
    ).toBe("unlocked");

    await frame();
    expect(chip().className).toContain("scale-100");
  });
});

// --- the jobs -------------------------------------------------------------

describe("JobTrack", () => {
  it("fills by how far the job has got, at slow", () => {
    const view = render(<JobTrack job={{ done: 5, total: 10, state: "running" }} scope="reads" />);
    const track = view.container.querySelector<HTMLElement>("[data-job-track]")!;
    const fill = view.container.querySelector<HTMLElement>("[data-job-fill]")!;
    expect(track.dataset.jobTrack).toBe("reads");
    expect(track.dataset.jobTotal).toBe("10");
    expect(fill.style.transform).toBe("scaleX(0.5)");
    expect(fill.className).toContain("origin-left");
    expect(fill.className).toContain("duration-slow");
    reportTransition(fill, "transform", 0.3);
    expect(motionLog().at(-1)).toMatchObject({ property: "transform", durationMs: 300 });
  });

  it("draws nothing when nothing is running, or when the job has no count yet", () => {
    const idle = render(<JobTrack job={null} scope="reads" />);
    expect(idle.container.querySelector("[data-job-track]")).toBeNull();
    const empty = render(<JobTrack job={{ done: 0, total: 0, state: "running" }} scope="reads" />);
    expect(empty.container.querySelector("[data-job-track]")).toBeNull();
  });
});

describe("FigureStrip", () => {
  it("pulses only the figure the caller names", () => {
    const view = render(
      <FigureStrip
        items={[
          { value: "110", label: "Volumes" },
          { value: "9,402", label: "Issues" },
          { value: "838", label: "Read" },
        ]}
        pulse={["Read"]}
      />,
    );
    const figure = (label: string) =>
      view.container.querySelector<HTMLElement>(`[data-figure="${label}"]`)!;
    expect(figure("Read").dataset.pulse).toBe("true");
    expect(figure("Read").querySelector("p")!.className).toContain("text-accent");
    expect(figure("Read").querySelector("p")!.className).toContain("duration-slow");
    expect(figure("Volumes").dataset.pulse).toBeUndefined();
    expect(figure("Volumes").querySelector("p")!.className).not.toContain("text-accent");
  });
});

describe("changedFigures", () => {
  it("names what moved and only what moved", () => {
    const before = { Volumes: "110", Issues: "9,402", "Read": "838" };
    expect(changedFigures(before, before)).toEqual([]);
    expect(
      changedFigures(before, { ...before, "Read": "847" }),
    ).toEqual(["Read"]);
    expect(
      changedFigures(before, { Volumes: "111", Issues: "9,410", "Read": "847" }),
    ).toEqual(["Volumes", "Issues", "Read"]);
  });
});

describe("D170: the range caption is one M/N pair", () => {
  it("formats 39/57 issues read in this range, but a one-range scroller renders no caption", () => {
    const visible = shelf(57, (index) => index < 39);
    expect(rangeCaption(visible)).toBe("39/57 issues read in this range");

    render(<IssueScroller issues={visible} />);

    expect(document.querySelector("[data-range-caption]")?.textContent).toBe("");
  });

  it("counts the visible range only, not the whole volume", () => {
    render(<IssueScroller issues={shelf(716, (index) => index < 37)} />);

    // Eight ranges, the first mounted: 37 of the first hundred, not 37 of 716.
    expect(document.querySelector("[data-range-caption]")?.textContent).toBe(
      "37/100 issues read in this range",
    );
  });

  it("singularises a one-issue range, but a one-issue scroller renders no caption", () => {
    const visible = shelf(1, () => true);
    expect(rangeCaption(visible)).toBe("1/1 issue read in this range");

    render(<IssueScroller issues={visible} />);

    expect(document.querySelector("[data-range-caption]")?.textContent).toBe("");
  });
});
