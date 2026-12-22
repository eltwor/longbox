import { useId, type ReactNode } from "react";

import { pluralise } from "../../lib/text";
import { Collapse, CollapseChevron, useEverOpened } from "./Collapse";

/**
 * DESIGN.md pattern 3: one month of reading history, folded.
 *
 * The month name in the display face, a mono `137 issues · 15 groups` line, and a
 * **day strip**: one cell per day of the month, in three tints by how many issues
 * were read that day, with no fill where nothing was read. D0c replaced the
 * progress track with it — a track said "how far through the month", the strip
 * says *which days*, and the steps are absolute rather than scaled to the busiest
 * month on screen, so November and October are read against the same scale.
 *
 * Which months are open is the caller's business: the newest opens on load, and
 * D22 made them independent — opening January no longer closes November, because a
 * reader compares months as much as reads one.
 *
 * D61: the body opens its rows at `base` (a month with more than sixty groups fades
 * instead, so a binge month does not re-lay the page sixty times) and the chevron turns
 * with it. The day strip is the one thing on this accordion that never animates: it is
 * a picture of which days were read, and a moving picture of a fact is a lie.
 */
export function MonthAccordion({
  title,
  issueCount,
  groupCount,
  days,
  open,
  onToggle,
  children,
}: {
  title: string;
  issueCount: number;
  groupCount: number;
  /** Issues read on each day of the month, the 1st first. Length sets the strip. */
  days: readonly number[];
  open: boolean;
  onToggle: () => void;
  children?: ReactNode;
}) {
  const bodyId = useId();
  const everOpened = useEverOpened(open);
  const filled = days.filter((count) => count > 0).length;
  return (
    <section data-component="MonthAccordion" className="border-t border-line-soft py-3">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={onToggle}
        className="flex min-h-12 w-full flex-wrap items-center gap-2 text-left"
      >
        <span className="flex w-4 justify-center">
          <CollapseChevron open={open} />
        </span>
        <h2 className="font-display text-2xl font-medium text-body">{title}</h2>
        <span className="font-mono text-xs tabular-nums text-dim">
          {pluralise(issueCount, "issue")} · {pluralise(groupCount, "group")}
        </span>
        <span
          aria-hidden="true"
          data-day-strip
          data-kit-pattern="day-strip"
          title={`${pluralise(issueCount, "issue")} on ${pluralise(filled, "day")} in ${title}`}
          className="ml-auto flex items-end gap-[2px]"
        >
          {days.map((count, index) => (
            <span
              // D57: the day is the identity, not the position in the row — one cell
              // per day of that month, so the key names the month and the day.
              key={`${title}-day-${index + 1}`}
              data-day={index + 1}
              data-count={count}
              className={`h-4 w-1.5 rounded-[1px] ${dayTint(count)}`}
            />
          ))}
        </span>
      </button>
      <Collapse open={open} id={bodyId} count={groupCount}>
        {everOpened ? <div className="mt-2">{children}</div> : null}
      </Collapse>
    </section>
  );
}

/**
 * The three tints, and no fill for nothing.
 *
 * Absolute steps, not a ratio: one issue is a light day, four or more is a heavy
 * one, and the same colour means the same number of reads in every month.
 */
function dayTint(count: number): string {
  if (count <= 0) return "";
  if (count === 1) return "bg-accent/20";
  if (count <= 3) return "bg-accent/45";
  return "bg-accent/80";
}
