import { describe, expect, it } from "vitest";

import {
  PANEL_REM,
  PANEL_WIDTH_PX,
  panelShift,
  panelShiftForRects,
  panelWidth,
} from "./components/ui/OverflowMenu";

/**
 * D136: the overflow panel's placement, as arithmetic.
 *
 * The bug was a panel that grew off the right edge of the window because its clamp was
 * computed in the wrong coordinate space and against the wrong width. Both are settled
 * here, with synthetic boxes and no layout engine, so a regression is a number and not a
 * screenshot: the shift is expressed in the containing block's coordinates (which is the
 * wrapper normally and a transformed ancestor once D116's slide is on the pane), and the
 * width is the panel's own rather than a constant.
 */
const box = (left: number, right: number, top = 500, bottom = 545) => ({
  left,
  right,
  top,
  bottom,
  width: right - left,
});

describe("panelShift", () => {
  it("leaves a panel that is inside the window alone", () => {
    // The volume page's ⋯ sits on the left of its row; nothing has to move.
    expect(
      panelShift(box(428, 675), box(428, 471), { width: 1536, height: 900 }),
    ).toBeNull();
  });

  it("moves a panel back by exactly the overflow, in the containing block's coordinates", () => {
    // The History page at 1536: the ⋯ is at the right end of its row, so a 247px panel
    // growing left from it still ran 111px past the edge. `container` is deliberately
    // not the wrapper here — a transformed ancestor is a different origin, and a shift
    // measured against the wrong one lands off by the difference.
    const panel = box(2400, 2647);
    const container = { ...box(990, 1033), width: 43 };
    const shift = panelShift(panel, container, { width: 1536, height: 900 });
    expect(shift).not.toBeNull();
    const placed = container.left + shift!.left!;
    expect(placed + panel.width).toBe(1536 - 8);
    // 2647 - 1528 = 1119px of overflow, so the panel's left goes 1119px left of where
    // it would have been.
    expect(shift!.left).toBe(Math.round(panel.left - 1119 - container.left));
  });

  it("pushes a panel that overhangs the left margin back in", () => {
    const shift = panelShift(box(2, 249), box(2, 45), { width: 360, height: 800 });
    expect(shift!.left).toBe(8 - 2);
  });

  it("moves a panel up when its bottom would leave the window", () => {
    const container = box(0, 0);
    const shift = panelShift(box(100, 347, 860, 1000), container, {
      width: 1536,
      height: 900,
    });
    // 108px of overhang below the 8px margin, subtracted from the panel's own top.
    expect(shift!.top).toBe(Math.round(860 - 108 - container.top));
  });

  it("reports nothing to move when there is no layout to measure", () => {
    // jsdom: every rect is zero. The caller falls back to the geometric clamp.
    expect(panelShift(box(0, 0), box(0, 0), { width: 360, height: 800 })).toBeNull();
  });
});

describe("panelShiftForRects", () => {
  it("keeps an unclamped panel on `right-0`", () => {
    // 1536 wide, ⋯ at 280-324: 208px of panel fits with room to spare, so there is no
    // inline position and DESIGN.md's `right-0` stays the whole placement.
    expect(
      panelShiftForRects(box(280, 324), box(280, 324), PANEL_WIDTH_PX, {
        width: 1536,
      }),
    ).toBeNull();
  });

  it("clamps to the left margin when the trigger sits at the edge", () => {
    // 360 wide, ⋯ the first thing on its wrapped line: the panel cannot start left of
    // the 8px margin, whatever the trigger's own position asks for.
    const host = box(8, 52);
    const shift = panelShiftForRects(box(8, 52), host, 247, { width: 360 });
    expect(shift).not.toBeNull();
    expect(host.left + shift!.left).toBe(8);
    expect(host.left + shift!.left + 247).toBeLessThanOrEqual(360 - 8);
  });

  it("clamps to the right edge when the panel is the window's width", () => {
    // A panel wider than the window is capped at `100vw - 1rem` by `max-w-`, so the
    // clamp is the only thing left: it pins the panel to the margins.
    // 400px is capped at `100vw - 1rem` = 344, which is wider than the window's own
    // margins can hold against a trigger at the left edge, so the clamp pins it there.
    const host = box(0, 44);
    const shift = panelShiftForRects(box(0, 44), host, 400, { width: 360 });
    expect(shift?.left).toBe(8);
    expect(host.left + shift!.left).toBe(8);
    expect(host.left + shift!.left + 344).toBe(360 - 8);
  });
});

describe("panelWidth", () => {
  it("reads `w-52` off the document's root font size, not a constant", () => {
    // 13rem at this app's 19px root is 247px; the 208px constant is only the fallback
    // for a page whose root resolves at 16. That gap is half of the D136 bug.
    const root = parseFloat(getComputedStyle(document.documentElement).fontSize);
    expect(PANEL_REM).toBe(13);
    expect(panelWidth()).toBe(
      Number.isFinite(root) && root > 0 ? Math.round(PANEL_REM * root) : PANEL_WIDTH_PX,
    );
    expect(panelWidth()).toBeGreaterThanOrEqual(PANEL_WIDTH_PX);
  });
});
