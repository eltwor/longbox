import { IoCheckmarkCircle, IoEllipseOutline } from "react-icons/io5";
import { displayNumber } from "../../lib/pills";
import { EntityLink, type LinkTo } from "./EntityLink";
import { motionLift, motionPressColor, pressScale, shadowVolume } from "./kit";
import { FadeImage } from "./FadeImage";

/** One cover and caption for the issue shelf and the volume scroller. */
export function IssueCard({
  number,
  volumeName,
  title,
  read,
  cover,
  onToggleRead,
  link,
  failed,
  busy,
  fade,
  coverPriority,
}: {
  number: string;
  volumeName?: string;
  title?: string | null;
  read: boolean;
  cover?: string | null;
  onToggleRead?: (read: boolean) => void;
  /** D19: the issue page this card opens. The check button stays its sibling. */
  link?: LinkTo | null;
  /** D58: this card's write just failed — the frame takes the rose border briefly. */
  failed?: boolean;
  /** D58: a write is in flight. `aria-busy`, never `disabled`. */
  busy?: boolean;
  /** D59: no per-node motion on a list over 100 nodes. */
  fade?: boolean;
  /** D199: `"high"` on a page's first screen, undefined after it. */
  coverPriority?: "high";
}) {
  const grid = volumeName !== undefined;
  const display = `#${displayNumber(number)}`;
  const label = volumeName ? `${volumeName} ${display}` : display;
  const fallback = (
    <span data-no-cover aria-hidden="true" className="flex h-full items-center justify-center bg-raised font-display text-2xl text-dim">
      {display}
    </span>
  );
  const body = (
    <>
      <div
        data-morph-source="true"
        className={`relative aspect-[450/691] overflow-hidden rounded-[4px] bg-raised ${shadowVolume} ${motionLift} motion-safe:group-hover:-translate-y-0.5 ${failed ? "outline-2 outline-rose-400" : ""}`}
      >
        {cover ? (
          <FadeImage src={cover} fade={fade} fetchPriority={coverPriority} placeholder={fallback} className="h-full w-full" />
        ) : fallback}
      </div>
      <div className="mt-2 text-left text-sm leading-snug [overflow-wrap:anywhere]">
        {volumeName && <span className="mr-1.5 font-medium">{volumeName}</span>}
        <span className="font-mono text-sm tabular-nums text-accent-soft">{display}</span>
        {title && <p className="mt-0.5 text-xs text-muted">{title}</p>}
        {!onToggleRead && <span className="sr-only">{read ? "Read" : "Unread"}</span>}
      </div>
    </>
  );
  const Check = read ? IoCheckmarkCircle : IoEllipseOutline;
  return (
    <div
      data-component={grid ? "IssueGridCard" : "IssueCard"}
      data-kit-pattern={grid ? "gallery-card" : undefined}
      className={`group relative ${grid ? "min-w-0" : "w-32 shrink-0 snap-start md:w-40"}`}
      title={label}
    >
      {link ? (
        <EntityLink link={link} data-issue-link="true" data-issue-frame="true" className="block rounded-[4px] hover:text-accent-soft">
          {body}
        </EntityLink>
      ) : (
        <div data-issue-frame="true">{body}</div>
      )}
      {onToggleRead ? (
        <button
          type="button"
          data-read-toggle
          aria-pressed={read}
          aria-busy={busy || undefined}
          data-failed={failed ? "true" : undefined}
          aria-label={read ? `Mark ${label} unread` : `Mark ${label} read`}
          title={read ? `Mark ${label} unread` : `Mark ${label} read`}
          onClick={() => { if (!busy) onToggleRead(!read); }}
          className={`absolute top-1 right-1 z-10 inline-flex size-10 items-center justify-center rounded-full bg-base/85 hover:text-accent-soft md:size-9 ${read ? "text-accent-soft" : "text-body"} ${motionPressColor} ${pressScale}`}
        >
          <Check aria-hidden="true" data-read-glyph className="size-5" />
        </button>
      ) : read ? (
        <IoCheckmarkCircle data-read-marker aria-hidden="true" className="absolute top-2 right-2 size-5 rounded-full bg-base text-accent-soft" />
      ) : null}
    </div>
  );
}
