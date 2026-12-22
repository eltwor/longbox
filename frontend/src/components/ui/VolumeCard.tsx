import type { ReactNode } from "react";

import { initials, motionLift, shadowVolume } from "./kit";
import { OngoingBadge, ongoingState } from "./OngoingBadge";
import { FadeImage } from "./FadeImage";
import { plainClick } from "./EntityLink";
import { useRestPrefetch } from "../../lib/prefetch";
import { WIDE_QUERY, useMediaQuery } from "../../lib/media";

/** The cover alone travels to the detail page. Actions are siblings of the link. */
export function VolumeCard({
  coverPriority,
  name,
  subtitle,
  cover,
  href,
  onOpen,
  action,
  coverCorner,
  footer,
  progress,
  badge,
  ongoing,
}: {
  name: string;
  subtitle?: ReactNode;
  cover?: string | null;
  href?: string;
  onOpen?: () => void;
  action?: ReactNode;
  /** D18: the cover's own control, at the left corner. The star keeps the right. */
  coverCorner?: ReactNode;
  footer?: ReactNode;
  progress?: { read: number; total: number };
  badge?: ReactNode;
  /** D11: GCD's flag through the series link; `null` is unknown, not finished. */
  ongoing?: boolean | null;
  /** D199: `"high"` on a page's first screen, undefined after it. */
  coverPriority?: "high";
}) {
  const intent = useRestPrefetch(href);
  const wide = useMediaQuery(WIDE_QUERY);
  const fraction = progress && progress.total > 0
    ? Math.min(1, Math.max(0, progress.read / progress.total))
    : 0;
  const placeholder = (
    <div className="flex h-full items-center justify-center bg-raised" aria-hidden="true">
      <span className="font-display text-[22cqw] leading-none text-dim">{initials(name)}</span>
    </div>
  );
  const body = (
    <>
      <div
        data-morph-source="true"
        className={`relative aspect-[450/691] overflow-hidden rounded-[4px] bg-raised ${shadowVolume} ${motionLift} motion-safe:group-hover:-translate-y-0.5`}
      >
        {cover ? (
          <FadeImage
            src={cover}
            fetchPriority={coverPriority}
            imageAttrs={{ "data-volume-cover": "true" }}
            className="h-full w-full"
            placeholder={placeholder}
          />
        ) : placeholder}
      </div>
      {progress && (
        <span aria-hidden="true" className="mt-1 block h-0.5 bg-line">
          <span
            data-volume-progress
            className={`block h-full origin-left bg-accent ${motionLift}`}
            style={{ transform: `scaleX(${fraction})` }}
          />
        </span>
      )}
      <div data-card-caption className="mt-2 text-left [overflow-wrap:anywhere]">
        <h3 className="text-sm font-medium leading-snug text-body transition-colors group-hover:text-accent-soft">
          {name}
        </h3>
        {(subtitle || footer) && (
          <div className="mt-0.5 text-xs leading-snug tabular-nums text-muted">
            {subtitle && <span>{subtitle}</span>}
            {subtitle && footer && <span aria-hidden="true"> · </span>}
            {footer && <span>{footer}</span>}
          </div>
        )}
        {(ongoing || badge) && (
          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-muted">
            {ongoing && (
              <span data-card-ongoing="true" className="inline-flex">
                <OngoingBadge current={ongoing} onCard />
              </span>
            )}
            {badge}
          </div>
        )}
      </div>
    </>
  );

  return (
    <div
      data-component="VolumeCard"
      data-ongoing={ongoingState(ongoing)}
      className="@container group relative"
      {...intent}
    >
      {href !== undefined ? (
        <a
          href={href}
          onClick={(event) => plainClick(event, onOpen)}
          className="block rounded-[4px]"
        >
          {body}
        </a>
      ) : onOpen ? (
        <button type="button" onClick={onOpen} className="block w-full rounded-[4px]">
          {body}
        </button>
      ) : body}
      {/* Phone users edit on the detail page. A touch tablet needs both triggers
          without hovering. Keep active favourites and owned editions visible. */}
      {wide && action && (
        <div className="absolute right-1.5 top-1.5 z-10 opacity-0 transition-opacity duration-fast group-hover:opacity-100 group-focus-within:opacity-100 has-[[aria-pressed=true]]:opacity-100 [@media(hover:none)]:opacity-100 [@media(any-pointer:coarse)]:opacity-100">
          {action}
        </div>
      )}
      {wide && coverCorner && (
        <div className="absolute left-1.5 top-1.5 z-10">{coverCorner}</div>
      )}
    </div>
  );
}
