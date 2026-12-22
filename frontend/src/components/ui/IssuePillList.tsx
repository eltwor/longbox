import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { durationMs, useReducedMotion } from "../../lib/motion";
import {
  collapseRuns,
  displayNumber,
  runLabel,
  runTitle,
  storyLabelMode,
  storyLineBreaks,
  type StoryLabelMode,
} from "../../lib/pills";
import { usePresence } from "../../lib/presence";
import { EntityLink, type LinkTo } from "./EntityLink";
import { motionEnter, shadowModal } from "./kit";

/** One issue as the pill list needs it. No ids, no source words. */
export type PillIssue = {
  number: string;
  read: boolean;
  /** In the catalogue but not on the shelf: the outlined chip. */
  onShelf?: boolean;
  /** D19: the issue page this chip opens. A chip without one is text. */
  link?: LinkTo;
  /** `data-` attributes for the chip itself: how a test finds one issue. */
  attrs?: Record<string, string>;
  /** Read on hover, so History needs no date column (D2). */
  title?: string;
  /** D187: the story this appearance came from, when the issue has several. */
  storyTitle?: string;
};

const chipShape =
  "inline-flex h-6 items-center rounded-md px-2.5 font-mono text-xs tabular-nums transition-colors";
const rangeShape =
  "inline-flex h-6 items-center rounded-full px-2.5 font-mono text-xs font-semibold tabular-nums transition-colors";
/**
 * D191: the `+` a labelled pill carries.
 *
 * It is the collapsed-run pill's own mark — the same `text-[13px] font-medium
 * opacity-60` — at the chip's trailing edge, **absolutely positioned inside the chip's
 * `h-6` box**. That is the whole point: it adds no wrapper and no height, so a labelled
 * pill sits on the row's baseline like every other chip instead of standing lower.
 */
const storyMarkShape =
  "absolute inset-y-0 right-1.5 flex items-center text-[13px] font-medium leading-none opacity-60 transition-opacity duration-fast hover:opacity-100";

/**
 * D192: the bubble that `+` opens, placed from the pill's own rect.
 *
 * It is `fixed`, not `absolute`, because the volume group's body is `Collapse`'s
 * `overflow-hidden` child — the clipping half of the one layout animation DESIGN.md allows
 * — and an absolutely positioned bubble is cut off at that edge, which is exactly what the
 * owner saw. Nothing can be a clipping ancestor of a fixed box, so the bubble is measured
 * against the pill and the viewport instead of against the DOM.
 */
const storyPopoverShape = `fixed z-50 flex items-center whitespace-nowrap rounded-md border border-line bg-surface px-2 py-1 max-w-[calc(100vw-1rem)] ${shadowModal}`;

/** D191: how long the bubble stays before it fades, in milliseconds. */
export const STORY_POPOVER_MS = 5000;

/** D192: the gap between the bubble and the pill, in px. */
export const STORY_POPOVER_GAP = 4;

/** D192: this close to the viewport's top edge, the bubble flips below the pill. */
export const STORY_POPOVER_EDGE = 4;

const stateClass = (issue: PillIssue): string => {
  if (issue.onShelf === false) return "border border-line/60 text-dim";
  return issue.read
    ? "bg-accent/15 text-accent-soft hover:bg-accent/25"
    : "bg-raised text-muted hover:bg-raised/80 hover:text-body";
};

/**
 * D103: which of the three states a chip is in, as an attribute.
 *
 * The read chip's colour is the one thing on a character page that becomes the page's
 * tint, and it is done by a scoped rule in `index.css` (`.entity-page
 * [data-pill-state="read"]`) rather than by a class here, because the same component
 * is drawn inside History and Search, where a tint does not exist and the accent is
 * still the right colour. The attribute is the whole handshake.
 */
const pillState = (issue: PillIssue): string =>
  issue.onShelf === false ? "off-shelf" : issue.read ? "read" : "unread";

/**
 * D187: the chip's own `title`, which always carries the story.
 *
 * Every pill names its story in `title`, in all three shapes and even when it is
 * hidden inside a collapsed run — the one place a reader can ask without expanding
 * anything.
 */
const chipTitle = (issue: PillIssue): string | undefined => {
  const base = issue.title ?? (issue.onShelf === false ? "not on the shelf" : undefined);
  const parts = [base, issue.storyTitle].filter((part): part is string => Boolean(part));
  return parts.length > 0 ? parts.join(" · ") : undefined;
};

type Segment = { read: boolean; onShelf: boolean; issues: PillIssue[] };

type RunProps = {
  issues: PillIssue[];
  open: Set<string>;
  setOpen: React.Dispatch<React.SetStateAction<Set<string>>>;
  /** D188: `toggle` shows a `+` per labelled pill; `none` inside a story's own group. */
  mode: StoryLabelMode;
  /** D191: the pill whose story bubble is up. One at a time, never one per pill. */
  revealed: string | null;
  onReveal: (number: string) => void;
  /** D191: a hover or a focus holds the bubble; leaving restarts the five-second fade. */
  onHold: () => void;
  onRelease: () => void;
};

/** The chips and collapsed runs of one number-ordered list (pattern 2). */
function PillRuns({
  issues,
  open,
  setOpen,
  mode,
  revealed,
  onReveal,
  onHold,
  onRelease,
}: RunProps) {
  // D195: nothing here breaks. A break is only worth a row when the story is *visible* —
  // the subheading shape — and that shape draws each story in its own container, passed in
  // here as `mode: "none"`, where a spacer would be a line for nothing. A `+` pill's story
  // lives in its popover, so a toggle-mode group flows as one row (the owner's 52 record).
  const breaks = mode === "none" ? new Map<string, boolean>() : storyLineBreaks(issues);

  const segments: Segment[] = [];
  for (const issue of issues) {
    const last = segments[segments.length - 1];
    const state = { read: issue.read, onShelf: issue.onShelf !== false };
    if (last && last.read === state.read && last.onShelf === state.onShelf) {
      last.issues.push(issue);
    } else {
      segments.push({ ...state, issues: [issue] });
    }
  }

  const lineBreak = (number: string) =>
    breaks.get(number) ? (
      <span key={`${number}-break`} data-story-break="true" className="basis-full" aria-hidden="true" />
    ) : null;

  return (
    <>
      {segments.flatMap((segment, segmentIndex) => {
        const byNumber = new Map(segment.issues.map((issue) => [issue.number, issue]));
        return collapseRuns(segment.issues.map((issue) => issue.number)).map((run) => {
          const key = `${segmentIndex}:${run.numbers[0]}`;
          const sample = byNumber.get(run.numbers[0]);
          if (!sample) return null;
          const state = stateClass(sample);
          const isOpen = open.has(key);

          if (run.collapsed && !isOpen) {
            // D187: a run hides its chips, so its own title carries their stories —
            // otherwise the label would disappear with the chips it belongs to.
            const stories = Array.from(
              new Set(
                run.numbers
                  .map((number) => byNumber.get(number)?.storyTitle)
                  .filter((story): story is string => Boolean(story)),
              ),
            );
            return (
              <span key={key} className="contents">
                {lineBreak(run.numbers[0])}
                <button
                  type="button"
                  aria-expanded={false}
                  data-run={runLabel(run.numbers)}
                  data-pill-state={pillState(sample)}
                  title={`${runTitle(run.numbers.length, sample.read)} · ${runLabel(run.numbers)}. Click to show each issue.${stories.length > 0 ? ` ${stories.join("; ")}` : ""}`}
                  onClick={() => setOpen((prev) => new Set(prev).add(key))}
                  className={`${rangeShape} ${state}`}
                >
                  {runLabel(run.numbers)}
                  <span className="ml-1 text-[13px] font-medium opacity-60">+</span>
                </button>
              </span>
            );
          }

          return (
            // D192: `contents`, not a wrap of its own. The wrap is the row's single
            // pattern 2 container, so a story-change spacer is a line break of *that*
            // line (`basis-full`). Inside a per-run box the same spacer became a
            // zero-height line above the pill instead, and the box's 4.75px row gap
            // pushed every labelled pill 4.75px below its neighbours — the owner's
            // "the numbers sit lower" bug. The collapsed run above already draws as
            // `contents`, so the two branches now share one line box.
            <span key={key} className="contents">
              {run.numbers.map((number) => {
                const issue = byNumber.get(number)!;
                const link = issue.link;
                const labelled = mode === "toggle" && Boolean(issue.storyTitle);
                const open = labelled && revealed === number;
                // D191: the `+` rides inside the chip, so the chip keeps a little
                // trailing room for it and its own `h-6` box never changes.
                const shape = `${chipShape}${labelled ? " pr-5" : ""} ${stateClass(issue)}`;
                const chip = link ? (
                  <EntityLink
                    key={number}
                    link={link}
                    data-issue-pill="true"
                    // D189: the stored number, while the chip prints `#1` for `[nn]`.
                    data-issue-number={number}
                    data-pill-state={pillState(issue)}
                    {...(issue.storyTitle ? { "data-story-title": issue.storyTitle } : {})}
                    {...issue.attrs}
                    title={chipTitle(issue)}
                    className={shape}
                  >
                    #{displayNumber(number)}
                  </EntityLink>
                ) : (
                  <span
                    key={number}
                    {...(issue.storyTitle ? { "data-story-title": issue.storyTitle } : {})}
                    {...issue.attrs}
                    data-issue-number={number}
                    data-pill-state={pillState(issue)}
                    title={chipTitle(issue)}
                    className={shape}
                  >
                    #{displayNumber(number)}
                  </span>
                );

                return (
                  <span key={number} className="contents">
                    {lineBreak(number)}
                    {labelled ? (
                      // D191: the pill is the chip plus its `+`, in the chip's own box —
                      // no second element in the flow, so the row's height and the row's
                      // baseline are exactly what a plain pill gives them. The `+` never
                      // navigates; the chip still does. Hover or focus holds the bubble,
                      // and it fades five seconds after the pointer or the focus leaves.
                      <span
                        className="relative inline-flex h-6"
                        onMouseEnter={onHold}
                        onMouseLeave={onRelease}
                        onFocus={onHold}
                        onBlur={onRelease}
                      >
                        {chip}
                        <button
                          type="button"
                          data-story-toggle="true"
                          aria-expanded={open}
                          aria-label={`${open ? "Hide" : "Show"} the story of #${number}`}
                          title={issue.storyTitle}
                          onClick={() => onReveal(number)}
                          className={storyMarkShape}
                        >
                          +
                        </button>
                        <StoryPopover
                          open={open}
                          number={number}
                          story={issue.storyTitle as string}
                          onHold={onHold}
                          onRelease={onRelease}
                        />
                      </span>
                    ) : (
                      chip
                    )}
                  </span>
                );
              })}
              {run.collapsed ? (
                <button
                  type="button"
                  aria-expanded
                  aria-label={`Collapse ${runLabel(run.numbers)}`}
                  onClick={() =>
                    setOpen((prev) => {
                      const next = new Set(prev);
                      next.delete(key);
                      return next;
                    })
                  }
                  className="inline-flex h-6 items-center rounded-full border border-line px-2 text-xs text-muted transition-colors hover:text-body"
                >
                  −
                </button>
              ) : null}
            </span>
          );
        });
      })}
    </>
  );
}

/**
 * D191/D192: the `#N | story` bubble a labelled pill's `+` opens.
 *
 * It rides over the pill it belongs to and opens **upward** — the rows of the group
 * continue below, so a downward bubble sits on top of them. D192 places it from the pill's
 * own `getBoundingClientRect()` and pins it with `position: fixed`, because the group body
 * is `Collapse`'s `overflow-hidden` child and would otherwise cut the bubble off at its top
 * edge; fixed has no clipping ancestor at all. If there is not room above the pill (the pill
 * is at the viewport's top edge) it flips below instead, and it never runs off either side:
 * its left edge is clamped into the viewport. Before the pill has been laid out — jsdom,
 * where every rect is zero — the upward anchor is used as-is, because there is nothing to
 * flip against.
 *
 * The motion is the popover one DESIGN.md names: opacity plus a 4% scale on the enter,
 * opacity only on the exit, through `usePresence` (D57) so the fade has something to play
 * on. Hovering or focusing it holds it; the caller's five-second timer is what eventually
 * closes it.
 */
function StoryPopover({
  open,
  number,
  story,
  onHold,
  onRelease,
}: {
  open: boolean;
  number: string;
  story: string;
  onHold: () => void;
  onRelease: () => void;
}) {
  const presence = usePresence(open, durationMs("fast"));
  const reduced = useReducedMotion();
  const bubble = useRef<HTMLSpanElement | null>(null);
  // D192: the placed box. `up` is the rule; `down` is the flip at the viewport's top edge.
  const [place, setPlace] = useState<{ left: number; top: number; up: boolean } | null>(null);

  useLayoutEffect(() => {
    if (presence.phase === "closed") {
      setPlace(null);
      return;
    }
    const node = bubble.current;
    const pill = node?.parentElement;
    if (!node || !pill) return;
    const box = pill.getBoundingClientRect();
    // The bubble's own size comes from its layout box, not its rect: on the frame this
    // runs it is still in the enter pose, and `scale` would shrink the rect by 8% and
    // leave the settled bubble 3px low (`offsetHeight` ignores transforms).
    const own = { width: node.offsetWidth, height: node.offsetHeight };
    const width = window.innerWidth;
    // A zero-height pill is an unlaid-out one (jsdom): nothing to measure, so keep the rule.
    const laidOut = box.height > 0;
    const up = !laidOut || box.top - STORY_POPOVER_GAP - own.height >= STORY_POPOVER_EDGE;
    const top = up ? box.top - STORY_POPOVER_GAP - own.height : box.bottom + STORY_POPOVER_GAP;
    const left = Math.max(0, Math.min(box.left, width - own.width - STORY_POPOVER_EDGE));
    setPlace({ left, top, up });
  }, [presence.phase, story]);

  if (presence.phase === "closed") return null;

  const shown = presence.leaving || presence.entered;
  const timing = presence.leaving
    ? "transition-opacity duration-fast ease-in"
    : reduced
      ? "transition-opacity duration-base ease-out"
      : motionEnter;
  const pose = presence.leaving
    ? "opacity-0"
    : reduced
      ? shown
        ? "opacity-100"
        : "opacity-0"
      : `${shown ? "translate-y-0 scale-100 opacity-100" : "-translate-y-4 scale-[0.92] opacity-0"} origin-top-left`;

  return (
    <span
      ref={bubble}
      data-story-popover="true"
      data-state={presence.phase}
      data-story-anchor={place?.up === false ? "down" : "up"}
      style={place ? { left: `${place.left}px`, top: `${place.top}px` } : undefined}
      role="note"
      aria-label={`#${displayNumber(number)} | ${story}`}
      onTransitionEnd={presence.onTransitionEnd}
      onMouseEnter={onHold}
      onMouseLeave={onRelease}
      onFocus={onHold}
      onBlur={onRelease}
      className={`${storyPopoverShape} ${timing} ${pose}`}
    >
      <span className="font-mono text-xs tabular-nums text-body">
        #{displayNumber(number)}
      </span>
      <span className="px-1.5 text-dim">|</span>
      <span className="text-sm text-muted">{story}</span>
    </span>
  );
}

/**
 * DESIGN.md pattern 2: the issue pill list.
 *
 * Chips in number order, a state change treated as a gap, and a run of three or
 * more collapsed to `#24–#27` until it is opened. The pure part — which numbers
 * form a run — lives in `lib/pills`, because it is the rule most easily got
 * wrong and the one with unit tests.
 *
 * D187/D188/D190 add the story labels. The threshold is **per story**, not per group:
 * the labelled pills bucket by story title, a bucket of three or more gets its own
 * subheading and container, and a bucket of one or two stays in the main run with a
 * small `+` beside each pill that opens a `#N | story` popover. Every chip's `title`
 * carries its story in both shapes. D193/D195: **no pill starts a new line unless its story
 * is rendered as a visible subheading** — the one shape that already draws each story under
 * its own heading, where a spacer would be a line for nothing. A `+` pill carries its story
 * in a popover, so it never breaks, and a group of one- and two-issue stories flows as a
 * single row: 52 draws [#6 #8 #10 #30 #50] on one line.
 */
export function IssuePillList({ issues }: { issues: PillIssue[] }) {
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  // D191: one bubble at a time. It stays while the pointer or the focus is on its pill
  // and fades `STORY_POPOVER_MS` after that leaves, so the timer is armed on open,
  // cleared on hover or focus and armed again on the way out.
  const [revealed, setRevealed] = useState<string | null>(null);
  const hold = useRef<number | null>(null);

  const clearHold = () => {
    if (hold.current !== null) {
      window.clearTimeout(hold.current);
      hold.current = null;
    }
  };
  const armHold = () => {
    clearHold();
    hold.current = window.setTimeout(() => {
      hold.current = null;
      setRevealed(null);
    }, STORY_POPOVER_MS);
  };
  useEffect(() => clearHold, []);

  // D192: the bubble is placed from the pill's rect, so a page that moves under it would
  // leave it pointing at nothing. A scroll or a resize closes it rather than let it drift.
  useEffect(() => {
    if (revealed === null) return;
    const dismiss = () => {
      clearHold();
      setRevealed(null);
    };
    window.addEventListener("scroll", dismiss, true);
    window.addEventListener("resize", dismiss);
    return () => {
      window.removeEventListener("scroll", dismiss, true);
      window.removeEventListener("resize", dismiss);
    };
  }, [revealed]);

  const reveal = (number: string) => {
    const next = revealed === number ? null : number;
    setRevealed(next);
    if (next === null) clearHold();
    else armHold();
  };
  /** A pointer or a keyboard holding the bubble: the fade waits while it does. */
  const onHold = () => clearHold();
  const onRelease = () => {
    if (revealed !== null) armHold();
  };

  // D190: consecutive pills of one story are a bucket, and the bucket's own size — not
  // the group's labelled total — decides its shape. A bucket of three or more is a
  // subheading with its own pattern 2 container; everything else (unlabelled pills, and
  // the one- and two-issue stories) stays in the main run in number order, where a
  // labelled pill carries the `+`.
  const buckets: { title: string; issues: PillIssue[] }[] = [];
  for (const issue of issues) {
    if (!issue.storyTitle) continue;
    const last = buckets[buckets.length - 1];
    if (last && last.title === issue.storyTitle) last.issues.push(issue);
    else buckets.push({ title: issue.storyTitle, issues: [issue] });
  }
  const headlined = buckets.filter(
    (bucket) => storyLabelMode(bucket.issues.length) === "groups",
  );

  if (headlined.length === 0) {
    return (
      <div data-component="IssuePillList" className="flex min-w-0 flex-wrap gap-1">
        <PillRuns
          issues={issues}
          open={open}
          setOpen={setOpen}
          mode="toggle"
          revealed={revealed}
          onReveal={reveal}
          onHold={onHold}
          onRelease={onRelease}
        />
      </div>
    );
  }

  const headed = new Set(
    headlined.flatMap((bucket) => bucket.issues.map((issue) => issue.number)),
  );
  const main = issues.filter((issue) => !headed.has(issue.number));

  return (
    <div
      data-component="IssuePillList"
      data-story-groups="true"
      className="flex min-w-0 flex-col gap-1.5"
    >
      {main.length > 0 ? (
        <div data-story-group="" className="flex min-w-0 flex-wrap gap-1">
          <PillRuns
            issues={main}
            open={open}
            setOpen={setOpen}
            mode="toggle"
            revealed={revealed}
            onReveal={reveal}
            onHold={onHold}
            onRelease={onRelease}
          />
        </div>
      ) : null}
      {headlined.map((bucket) => (
        <div
          key={bucket.title}
          data-story-group={bucket.title}
          className="flex min-w-0 flex-col gap-1"
        >
          <p data-story-heading className="text-sm text-muted">
            {bucket.title}
          </p>
          <div className="flex min-w-0 flex-wrap gap-1">
            <PillRuns
              issues={bucket.issues}
              open={open}
              setOpen={setOpen}
              mode="none"
              revealed={revealed}
              onReveal={reveal}
              onHold={onHold}
              onRelease={onRelease}
            />
          </div>
        </div>
      ))}
    </div>
  );
}
