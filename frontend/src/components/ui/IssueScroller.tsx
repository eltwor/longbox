import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  IoPlayOutline,
  IoPlaySkipBackOutline,
  IoPlaySkipForwardOutline,
} from "react-icons/io5";

import { prefersReducedMotion } from "../../lib/motion";
import { firstScreenPriority } from "../../lib/covers";
import type { LinkTo } from "./EntityLink";
import { IssueCard } from "./IssueCard";
import { ScrollRow } from "./ScrollRow";
import { TabPanel, Tabs } from "./Tabs";
import { buttonIcon, buttonSecondary, input } from "./kit";

/** One issue in the scroller. */
export type ScrollerIssue = {
  number: string;
  title?: string | null;
  read: boolean;
  cover?: string | null;
  /** D58: this issue's write just failed, so its card wears the rose border. */
  failed?: boolean;
  /** D58: this issue's write is in flight. */
  busy?: boolean;
};

/** DESIGN.md 13a: a volume over this many issues renders one range at a time. */
export const RANGE_SIZE = 100;

/**
 * D89: the Jump group's own threshold, which is not the range count.
 *
 * DESIGN 13a hung "Jump to #", First / Next unread / Latest off the range tabs, so a
 * 57-issue volume — no ranges, one screen of covers, 39 of them read — had no way to
 * reach the next unread issue. Jumping is the same question at 57 issues as at 716.
 * The owner's line (2026-11-27) is the one screen: a volume of six issues or fewer
 * fits on a wide screen with nothing to hunt for, so the group stays off there.
 */
export const JUMP_MIN_ISSUES = 6;

/**
 * D62: the landing ring — a hold, then one fade, and the two add up to the 1.2s.
 *
 * The block asks for a border that "holds accent and fades over 1.2s". 1.2s is not a
 * duration the tokens own and an arbitrary duration is forbidden outright (the M0 test
 * fails the build on one), so the 1.2s is a 900ms hold plus the `slow` fade the Motion
 * table already gives the ring: a plain timer for the hold, and the accent-to-nothing
 * step is `duration-slow`, 300ms. One element carries it, so the node cap that keeps a
 * wall of 400 covers from animating does not apply: this is one card, once, by request.
 */
export const LANDING_HOLD_MS = 900;
export const LANDING_FADE_MS = 300;
export const LANDING_TOTAL_MS = LANDING_HOLD_MS + LANDING_FADE_MS;

/** D62: past this many cards in a range, the switch does not crossfade. */
export const RANGE_NODE_CAP = 100;

/** Positive integers sort as numbers; "23.1" and "[nn]" keep their place at the end. */
function numbered(value: string): number | null {
  return /^[1-9]\d*$/.test(value) ? Number(value) : null;
}

/** Use the same order for the volume's Start/Continue link and its cards. */
export function inReadingOrder<T extends { number: string }>(issues: readonly T[]): T[] {
  const counted = issues.filter((issue) => numbered(issue.number) !== null);
  const rest = issues.filter((issue) => numbered(issue.number) === null);
  counted.sort((a, b) => Number(a.number) - Number(b.number));
  return [...counted, ...rest];
}

/**
 * D57a: a range tab names the band of issue numbers it covers.
 *
 * The end is the last issue *inside* the band, not whatever happens to sit last in
 * the row. Batman (1940) is the case that forced this: it holds #1-#713 plus a `#0`,
 * the oddity `616a` and a `#1000000` marker, and its final chunk ends on that marker,
 * so reading the row's tail gave `701–1000000` — a number no reader pages through
 * there. The tab says `701–713`: the band's own last issue, with the outliers left to
 * the cards. `616a` never lands on a band end, and a chunk of nothing but outliers
 * prints its start alone rather than an invented range.
 */
function rangeLabel(chunk: readonly { number: string }[], rangeSize: number): string {
  const numbers = chunk
    .map((issue) => numbered(issue.number))
    .filter((value): value is number => value !== null);
  if (numbers.length === 0) return "";
  const start = Math.min(...numbers);
  const inside = numbers.filter((value) => value <= start + rangeSize - 1);
  const end = inside.length > 0 ? Math.max(...inside) : start;
  return end > start ? `${start}–${end}` : `${start}`;
}

/**
 * D170: the range caption — "5/5 issues read in this range". The read count and
 * the range's size as one M/N pair over the *visible* range; the word is
 * pluralised on the size alone, because the pair already carries the number.
 */
export function rangeCaption(visible: readonly { read: boolean }[]): string {
  const read = visible.filter((issue) => issue.read).length;
  return `${read}/${visible.length} ${
    visible.length === 1 ? "issue" : "issues"
  } read in this range`;
}

/**
 * DESIGN.md patterns 13 and 13a: the volume page's issues.
 *
 * A snapping row of Issue cards with arrows. Above 100 issues it mounts one range of
 * a hundred cards and puts the range tabs on their own line, so a 716-issue volume is
 * not a wall; past `JUMP_MIN_ISSUES` it also carries the "Jump to #" box and First /
 * Next unread / Latest, whatever the range count (D89: the tabs answer the wall, and
 * jumping is just as useful on a 57-issue volume). Next unread picks the range and
 * scrolls the card into view, which is the whole point of the buttons.
 */
export function IssueScroller({
  issues,
  heading,
  headingActions,
  onToggleRead,
  linkFor,
  canToggle,
  rangeSize = RANGE_SIZE,
}: {
  issues: ScrollerIssue[];
  /**
   * Pattern 13a (D31): the section heading the Jump group belongs on. The page owns
   * the words; the scroller owns the range state the Jump group drives, so the row
   * is built here rather than the page reaching into the scroller.
   */
  heading?: ReactNode;
  /** Page furniture for that row — the Cards/Table switch, say. */
  headingActions?: ReactNode;
  onToggleRead?: (issue: ScrollerIssue, read: boolean) => void;
  /** D19: the issue page a card opens, per issue. A card without one is not a link. */
  linkFor?: (issue: ScrollerIssue) => LinkTo | null;
  /**
   * Whether a card may toggle its own read state. An issue that is not on the
   * shelf has no read mark to give, and a check button that does nothing is a lie.
   */
  canToggle?: (issue: ScrollerIssue) => boolean;
  rangeSize?: number;
}) {
  const sorted = useMemo(() => inReadingOrder(issues), [issues]);
  const counted = useMemo(
    () => sorted.filter((issue) => numbered(issue.number) !== null),
    [sorted],
  );
  const outliers = useMemo(
    () => sorted.filter((issue) => numbered(issue.number) === null),
    [sorted],
  );

  /**
   * D149: the ranges are built from the **integer** issue numbers, so the last label
   * ends at the last real number and the oddities get a tab of their own.
   *
   * `616a`, `0` and ComicVine's `1000000` are not a band of the run. They used to ride
   * along in the last chunk, which is why D57a had to teach the label to ignore them;
   * now they are their own `Other` tab (DESIGN.md, Mobile density, range tabs) and the
   * volume's declared count and the tabs stop disagreeing. A volume with no ranges has
   * no tab row at all, and there every card is on screen anyway, so the outliers stay
   * where they are rather than opening a one-item tab.
   */
  const bands = useMemo(() => {
    const chunks: ScrollerIssue[][] = [];
    for (let index = 0; index < counted.length; index += rangeSize) {
      chunks.push(counted.slice(index, index + rangeSize));
    }
    if (outliers.length > 0 && chunks.length > 1) chunks.push(outliers);
    return chunks.length > 0 ? chunks : [sorted];
  }, [counted, outliers, sorted, rangeSize]);

  const [rangeIndex, setRangeIndex] = useState(0);
  const [jump, setJump] = useState("");
  const [jumpError, setJumpError] = useState(false);
  // D149: below md the `#` field opens from its own icon button; from md up the field
  // is always there, so this flag only changes the phone.
  const [jumpOpen, setJumpOpen] = useState(false);
  const jumpTrigger = useRef<HTMLButtonElement>(null);
  const jumpInput = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (jumpOpen) jumpInput.current?.focus();
  }, [jumpOpen]);
  const cards = useRef(new Map<string, HTMLDivElement>());
  const scrollerHost = useRef<HTMLDivElement>(null);
  // D62: the card a jump landed on. Held in state and cleared by its own timers, so a
  // parent re-render neither restarts the ring nor leaves one behind.
  const [landing, setLanding] = useState<string | null>(null);
  const [landingFading, setLandingFading] = useState(false);
  const landingTimers = useRef<number[]>([]);

  useEffect(
    () => () => {
      for (const timer of landingTimers.current) window.clearTimeout(timer);
      landingTimers.current = [];
    },
    [],
  );

  function land(number: string) {
    for (const timer of landingTimers.current) window.clearTimeout(timer);
    setLanding(number);
    setLandingFading(false);
    landingTimers.current = [
      window.setTimeout(() => setLandingFading(true), LANDING_HOLD_MS),
      window.setTimeout(() => {
        setLanding(null);
        setLandingFading(false);
      }, LANDING_TOTAL_MS),
    ];
  }

  const currentRange = Math.min(rangeIndex, Math.max(0, bands.length - 1));
  const visible = bands.length > 1 ? bands[currentRange] : sorted;

  // D89: the Jump group answers "where is the issue I want", which does not depend
  // on the volume being long enough to need ranges.
  const showJump = sorted.length > JUMP_MIN_ISSUES;

  function rangeOf(issue: ScrollerIssue): number {
    // D149: a numbered issue counts inside the integer run; an oddity lives in the
    // `Other` band, which is the last one whenever it exists.
    if (numbered(issue.number) === null) return bands.length - 1;
    const index = counted.indexOf(issue);
    return index < 0 ? 0 : Math.floor(index / rangeSize);
  }

  function reveal(issue: ScrollerIssue) {
    setRangeIndex(rangeOf(issue));
    // The ring is the answer to "where did it go": a smooth scroll alone leaves the
    // reader hunting for which of two hundred covers the button meant.
    land(issue.number);
    // After the range switch the card may not be mounted yet in this tick.
    window.requestAnimationFrame(() => {
      const card = cards.current.get(issue.number);
      card?.scrollIntoView({
        // DESIGN.md's reduce block sets `scroll-behavior: auto`; asking the browser to
        // smooth-scroll anyway would step around the reader's own setting.
        behavior: prefersReducedMotion() ? "auto" : "smooth",
        block: "nearest",
        inline: "center",
      });
    });
  }

  function jumpTo() {
    const wanted = jump.replace(/^#/, "").trim();
    const match = sorted.find((issue) => issue.number === wanted);
    if (!match) {
      setJumpError(true);
      return;
    }
    setJumpError(false);
    reveal(match);
  }

  return (
    <div data-component="IssueScroller" className="mt-4">
      <div data-issue-toolbar="true" className="mb-3 flex flex-col gap-2 md:block">
        {heading || headingActions || showJump ? (
          <div
            data-scroller-heading="true"
            className="flex flex-wrap items-end justify-between gap-x-4 gap-y-2 max-[48rem]:contents"
          >
            {heading ? <div className="min-w-0">{heading}</div> : null}
            <div className="flex flex-wrap items-end gap-3 max-[48rem]:contents">
              {headingActions}
              {showJump ? (
                <div
                  data-scroller-jump="true"
                  className="flex flex-wrap items-center gap-2 max-[48rem]:order-4"
                >
                  {/* D149: below md the Jump group is one row of 40px icon buttons, and
                      the `#` field opens in place of its own icon so the row is never
                      taller than the icon it replaced (DESIGN.md, Volume issue toolbar).
                      From md up the field and its Go button stand as they did, on the
                      heading row. */}
                  <button
                    type="button"
                    ref={jumpTrigger}
                    data-jump-open="true"
                    aria-label="Jump to issue number"
                    title="Jump to #"
                    aria-expanded={jumpOpen}
                    onClick={() => setJumpOpen(true)}
                    className={`${buttonIcon} ${jumpOpen ? "hidden" : "md:hidden"}`}
                  >
                    <span aria-hidden="true" className="font-mono text-sm">
                      #
                    </span>
                  </button>
                  <div
                    data-jump-field="true"
                    className={`items-center gap-2 ${jumpOpen ? "flex" : "hidden md:flex"}`}
                  >
                    <input
                      aria-label="Jump to issue number"
                      ref={jumpInput}
                      placeholder="Jump to #"
                      value={jump}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") jumpTo();
                        if (event.key === "Escape" && jumpOpen) {
                          setJumpOpen(false);
                          setJumpError(false);
                          requestAnimationFrame(() => jumpTrigger.current?.focus());
                        }
                      }}
                      onChange={(event) => {
                        setJump(event.target.value);
                        setJumpError(false);
                      }}
                      className={`${input} w-28`}
                    />
                    <button type="button" className={buttonSecondary} onClick={jumpTo}>
                      Go
                    </button>
                  </div>
                  {/* D113: the ends of the run are icons. Two text buttons for two
                      directions made a five-control row that wrapped on a phone; the
                      names stay as the accessible names, so the keyboard and the pins
                      read exactly what they read before. D149: below md all four are
                      icons, at the 40px touch target the Mobile density section asks
                      for, and "Next unread" keeps its word only from md up. */}
                  <button
                    type="button"
                    aria-label="First"
                    title="First issue"
                    className={buttonIcon}
                    onClick={() => {
                      setRangeIndex(0);
                      reveal(sorted[0]);
                    }}
                  >
                    <IoPlaySkipBackOutline className="h-4 w-4" />
                  </button>
                  <button
                    type="button"
                    aria-label="Next unread"
                    title="Next unread"
                    className={`${buttonSecondary} inline-flex h-10 w-10 items-center justify-center px-0 md:h-9 md:w-auto md:px-3`}
                    disabled={!sorted.some((issue) => !issue.read)}
                    onClick={() => {
                      const next = sorted.find((issue) => !issue.read);
                      if (next) reveal(next);
                    }}
                  >
                    <IoPlayOutline className="h-4 w-4 md:hidden" />
                    <span className="hidden md:inline">Next unread</span>
                  </button>
                  <button
                    type="button"
                    aria-label="Latest"
                    title="Latest issue"
                    className={buttonIcon}
                    onClick={() => {
                      setRangeIndex(Math.max(0, bands.length - 1));
                      reveal(sorted[sorted.length - 1]);
                    }}
                  >
                    <IoPlaySkipForwardOutline className="h-4 w-4" />
                  </button>
                </div>
              ) : null}
            </div>
          </div>
        ) : null}

        {/* 13a: eight ranges scroll sideways on their own line instead of wrapping
            eight ways under the heading. D149: below md that line keeps its one-line
            scrollbar-hidden form and moves above the Jump group, so a phone reads
            chips, ranges, then icons. */}
        {bands.length > 1 ? (
          <div
            data-scroller-ranges="true"
            className="flex snap-x gap-1 overflow-x-auto pb-1 [scrollbar-width:none] max-[48rem]:order-3"
          >
            <Tabs
              ariaLabel="Issue ranges"
              className="max-[48rem]:w-max max-[48rem]:flex-nowrap max-[48rem]:whitespace-nowrap"
              tabs={bands.map((chunk, index) => ({
                value: String(index),
                label: rangeLabel(chunk, rangeSize) || "Other",
              }))}
              value={String(currentRange)}
              onChange={(value) => setRangeIndex(Number(value))}
            />
          </div>
        ) : null}
      </div>

      {jumpError ? (
        <p role="alert" className="mb-2 text-sm text-rose-400">
          No issue with that number in this volume.
        </p>
      ) : null}

      <div ref={scrollerHost}>
        {/* D62: a range switch crossfades its cards, one beat, the same arrival D59 and
            D61 use. A range is `RANGE_SIZE` wide by construction, so the node cap is
            structural rather than a hope; the guard stays so a caller that widens a
            range cannot quietly start animating four hundred cards. */}
        <TabPanel
          value={visible.length > RANGE_NODE_CAP ? "capped" : `${currentRange}:${visible.length}`}
        >
          <ScrollRow count={visible.length}>
            {visible.map((issue, index) => (
              <div
                key={issue.number}
                data-landing={landing === issue.number ? (landingFading ? "fading" : "held") : undefined}
                ref={(node) => {
                  if (node) cards.current.set(issue.number, node);
                  else cards.current.delete(issue.number);
                }}
                // An outline, not a `ring`: Tailwind's ring is a box-shadow and
                // `transition-colors` does not move one. Two pixels of accent that cost
                // no layout, plus a transition that names `outline-color` at `slow` —
                // the same device `motionRows` uses for grid rows.
                className={
                  landing === issue.number
                    ? `rounded-xl outline-2 ${
                        landingFading ? "outline-transparent" : "outline-accent"
                      } [transition:outline-color_var(--transition-duration-slow)_var(--ease-out)]`
                    : ""
                }
              >
                <IssueCard
                  number={issue.number}
                  // D199: the first screen is asked for first.
                  coverPriority={firstScreenPriority(index)}
                  fade={visible.length <= 100}
                  title={issue.title}
                  read={issue.read}
                  cover={issue.cover}
                  failed={issue.failed}
                  busy={issue.busy}
                  onToggleRead={
                    onToggleRead && (!canToggle || canToggle(issue))
                      ? (read) => onToggleRead(issue, read)
                      : undefined
                  }
                  link={linkFor?.(issue) ?? null}
                />
              </div>
            ))}
          </ScrollRow>
        </TabPanel>
      </div>

      <p
        data-range-caption="true"
        className="mt-2 text-xs tabular-nums text-dim"
      >
        {bands.length > 1 ? rangeCaption(visible) : null}
      </p>
    </div>
  );
}

/** Gallery variant also supports the standalone button used by the kitchen. */
export function IssueGridCard({
  volumeName, href, onOpen, ...props
}: Omit<Parameters<typeof IssueCard>[0], "link"> & {
  volumeName: string;
  href?: string;
  onOpen?: () => void;
}) {
  return (
    <IssueCard
      {...props}
      volumeName={volumeName}
      link={href || onOpen ? { href: href ?? "#", onOpen } : null}
    />
  );
}
