import { useRef, useState } from "react";
import { IoCheckmark } from "react-icons/io5";

import { displayNumber } from "../../lib/pills";
import { EntityLink, type LinkTo } from "./EntityLink";
import { glyphScale, motionColour, pressScale } from "./kit";

/**
 * D224: a pill with its read circle — pattern 2's chip, plus the one control a
 * reading list's detail needs.
 *
 * The chip is two things in one `h-6` box. The circle sits at the leading edge as a
 * **sibling** of the link, because a button cannot nest inside an anchor: pressing it
 * marks the issue read (with today's date), and pressing the number still opens the
 * issue. That is the whole exception DESIGN.md pattern 2 now carries, and it is drawn
 * only where a pill list is also an edit surface — a reading list's detail.
 *
 * The box is sized once, not twice: the wrapper is `relative inline-flex h-6`, the
 * circle is absolutely positioned over the chip's own reserved left padding (`pl-7`),
 * and the chip never grows. A caller with no read handler (an edit row's plain chip)
 * gets `px-2.5` and no circle at all, so nothing reserves a hole for a control that is
 * not there.
 */
export type PillState = "read" | "unread" | "off-shelf";

/**
 * The three chip states, exactly as `IssuePillList`'s `stateClass` writes them — one
 * pill shape in two places, never two greens.
 */
export function pillStateClass(state: PillState): string {
  if (state === "off-shelf") return "border border-line/60 text-dim";
  return state === "read"
    ? "bg-accent/15 text-accent-soft hover:bg-accent/25"
    : "bg-raised text-muted hover:bg-raised/80 hover:text-body";
}

const chipShape =
  "inline-flex h-6 items-center rounded-md font-mono text-xs tabular-nums transition-colors";

export function IssuePill({
  issueId,
  number,
  state,
  name,
  link,
  title,
  attrs,
  unitAttrs,
  onMarkRead,
  onMarkUnread,
  failed,
}: {
  /** The entry the circle writes a read mark for. */
  issueId: number;
  /** The number exactly as stored — the chip prints it through `displayNumber`. */
  number: string;
  state: PillState;
  /** The volume, for the circle's accessible name: "Read Green Lantern #4". */
  name?: string;
  /** The issue page. A chip without one is text. */
  link?: LinkTo;
  title?: string;
  /** `data-` attributes for the chip itself. */
  attrs?: Record<string, string>;
  /** `data-` attributes for the `h-6` unit: how a test finds the whole pill. */
  unitAttrs?: Record<string, string>;
  onMarkRead?: (issueId: number) => Promise<boolean>;
  onMarkUnread?: (issueId: number) => Promise<boolean>;
  /** The last write for this issue was refused: the rose ring, for one slow beat. */
  failed?: boolean;
}) {
  // DESIGN.md's busy rule: a control that writes is never disabled — the handler
  // ignores a second press instead, so the reader's place and focus survive the write.
  const busy = useRef(false);
  const [writing, setWriting] = useState(false);
  const read = state === "read";
  const interactive = state !== "off-shelf" && Boolean(onMarkRead ?? onMarkUnread);

  async function press() {
    if (busy.current) return;
    const write = read ? onMarkUnread : onMarkRead;
    if (!write) return;
    busy.current = true;
    setWriting(true);
    try {
      await write(issueId);
    } finally {
      busy.current = false;
      setWriting(false);
    }
  }

  const chipClass = `${chipShape} ${interactive ? "pl-7 pr-2.5" : "px-2.5"} ${pillStateClass(state)}`;

  const chip = link ? (
    <EntityLink
      link={link}
      title={title}
      className={`${chipClass} hover:text-accent-soft`}
      {...attrs}
    >
      #{displayNumber(number) || "—"}
    </EntityLink>
  ) : (
    <span title={title} className={chipClass} {...attrs}>
      #{displayNumber(number) || "—"}
    </span>
  );

  return (
    <span className="relative inline-flex h-6" data-issue-pill-unit {...unitAttrs}>
      {chip}
      {state === "off-shelf" ? (
        // Not on the shelf is not a state to write to: the ring is a span, inert.
        <span
          aria-hidden="true"
          className="absolute left-0 top-0 flex h-6 w-7 items-center justify-center"
        >
          <span className="flex h-4 w-4 rounded-full border border-line" />
        </span>
      ) : interactive ? (
        <button
          type="button"
          data-read-toggle="true"
          aria-pressed={read}
          aria-busy={writing || undefined}
          data-failed={failed ? "true" : undefined}
          aria-label={`Read ${name ?? "this issue"} #${displayNumber(number)}`}
          title={read ? "Mark unread" : "Mark read today"}
          onClick={() => void press()}
          // The hit zone is taller than the ring (`before:-inset-y-1`) and never wider
          // than the chip's reserved padding, so a row of pills keeps its gaps.
          className={`group/read absolute left-0 top-0 flex h-6 w-7 items-center justify-center rounded-full before:absolute before:-inset-y-1 before:inset-x-0 before:content-[''] ${pressScale}`}
        >
          {/* Mark-read row (DESIGN.md): the fill fades at `base`, the check goes
              `scale-[0.85]` → `scale-100`; ease-out both ways. */}
          <span
            data-read-ring
            className={`flex h-4 w-4 items-center justify-center rounded-full border ${motionColour} ${
              read
                ? "border-accent bg-accent text-surface"
                : "border-dim text-dim group-hover/read:border-accent-soft group-hover/read:text-accent-soft group-focus-visible/read:border-accent-soft"
            } ${failed ? "border-rose-400/70" : ""}`}
          >
            <IoCheckmark
              aria-hidden="true"
              className={`h-3 w-3 ${glyphScale} ${read ? "scale-100" : "scale-[0.85] opacity-40"}`}
            />
          </span>
        </button>
      ) : null}
    </span>
  );
}
