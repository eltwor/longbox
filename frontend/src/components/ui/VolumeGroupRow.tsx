import { useId, type ReactNode } from "react";

import { Collapse, CollapseChevron, useEverOpened } from "./Collapse";
import { EntityLink, type LinkTo } from "./EntityLink";
import { initials, label as uppercaseLabel, monoMuted } from "./kit";
import { FadeImage } from "./FadeImage";

/**
 * DESIGN.md pattern 1: one volume with its issues folded away.
 *
 * The row a shelf, a character page, a creator page and a history month all use
 * instead of a wide issue table: a 40px cover at the 450/691 ratio, the title as
 * a link (D19 — it navigates, so it is an anchor, not a button), the count in
 * mono, and a chevron that is the only expand affordance.
 * The body is the pill list; a nested table here is what this pattern exists to
 * stop.
 */
export function VolumeGroupRow({
  name,
  meta,
  cover,
  label,
  open,
  onToggle,
  link,
  attrs,
  action,
  count = 0,
  children,
}: {
  name: string;
  meta: ReactNode;
  cover?: string | null;
  /** An uppercase word above the title: `Edition`, `Volume`, `Writer`. */
  label?: ReactNode;
  open: boolean;
  onToggle: () => void;
  /** D19: the volume this row names, as a link. Absent when there is no page. */
  link?: LinkTo | null;
  /** `data-` attributes for whoever has to find this row later. */
  attrs?: Record<string, string>;
  /**
   * D23: one control that acts on the row rather than opening it — History's
   * "read via" menu. It sits beside the chevron, which stays the only way to
   * expand, so a row that carries an action is still a row and not a button.
   */
  action?: ReactNode;
  /** D61: issues in the body — over sixty it fades rather than opening its height. */
  count?: number;
  children?: ReactNode;
}) {
  const bodyId = useId();
  const everOpened = useEverOpened(open);
  return (
    <li
      data-component="VolumeGroupRow"
      {...attrs}
      className="group grid grid-cols-[3rem_minmax(0,1fr)] gap-4 border-b border-line-soft py-4 last:border-b-0"
    >
      {cover ? (
        <FadeImage
          src={cover}
          className="aspect-[450/691] w-12 shrink-0 self-start rounded-md"
        />
      ) : (
        <div
          aria-hidden="true"
          className="flex aspect-[450/691] w-12 shrink-0 items-end self-start rounded-md bg-raised p-1 text-[0.53rem] font-semibold leading-none tracking-wide text-muted"
        >
          {initials(name)}
        </div>
      )}

      <div className="min-w-0">
        {label ? <div className={uppercaseLabel}>{label}</div> : null}
        {/* D185: below 48rem the head is two rows, not one line. D149 put the name and
            the mono count on one line and let the name truncate, but a long volume name
            at 390px was cut to almost nothing while the count kept its width — the
            owner's report. So the name takes row 1 at the full width of the text column
            (still truncating, as a last resort) and the count joins the chevron on row 2.
            From 48rem the line is exactly what pattern 1 has always drawn: everything on
            one line, the count after the name and the chevron at the far edge. The
            breakpoint is the container's own 48rem, the header's rule (D29). */}
        <div
          data-volume-row=""
          className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5 max-[48rem]:grid max-[48rem]:grid-cols-[minmax(0,1fr)_auto] max-[48rem]:items-baseline max-[48rem]:gap-y-1"
        >
          {link ? (
            <EntityLink
              link={link}
              data-volume-link="true"
              data-volume-head=""
              className="min-w-0 text-sm font-medium text-body transition-colors hover:text-accent hover:underline hover:underline-offset-4 max-[48rem]:col-start-1 max-[48rem]:row-start-1 [overflow-wrap:anywhere]"
            >
              {name}
            </EntityLink>
          ) : (
            <span
              data-volume-head=""
              className="min-w-0 text-sm font-medium text-body max-[48rem]:col-start-1 max-[48rem]:row-start-1 [overflow-wrap:anywhere]"
            >
              {name}
            </span>
          )}
          <span
            data-volume-meta=""
            className={`${monoMuted} max-[48rem]:col-start-1 max-[48rem]:row-start-2`}
          >
            {meta}
          </span>
          <span
            data-volume-actions=""
            className="ml-auto flex shrink-0 items-center gap-1 max-[48rem]:col-start-2 max-[48rem]:row-start-2"
          >
            {/* D57a: History's read-via menu is quiet until the row is the one being
                read — dimmed on a mouse, full as soon as the row is hovered or holds
                focus, and always full below `md`, where there is no hover to wait for. */}
            {action ? (
              <span
                data-row-action
                className="opacity-100 transition-opacity duration-base ease-out md:opacity-40 md:group-hover:opacity-100 md:group-focus-within:opacity-100"
              >
                {action}
              </span>
            ) : null}
            <button
              type="button"
              aria-expanded={open}
              aria-controls={bodyId}
              aria-label={open ? `Collapse ${name}` : `Expand ${name}`}
              onClick={onToggle}
              className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded text-dim transition-colors hover:text-body md:h-9 md:w-9"
            >
              <CollapseChevron open={open} />
            </button>
          </span>
        </div>
        <Collapse open={open} id={bodyId} count={count}>
          {everOpened ? <div className="mt-2">{children}</div> : null}
        </Collapse>
      </div>
    </li>
  );
}
