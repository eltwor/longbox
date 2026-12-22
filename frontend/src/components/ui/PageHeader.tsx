import type { ReactNode } from "react";

import { pageTitle, proseLine } from "./kit";

/**
 * DESIGN.md, the page skeleton: a title block for list pages.
 *
 * Counts wrap with the title. Search groups get their own line on narrow screens.
 */
export function PageHeader({
  title,
  subtitle,
  meta,
  actions,
  search,
  subtitleClassName,
  fullWidthActions = false,
}: {
  title: string;
  subtitle?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  search?: ReactNode;
  fullWidthActions?: boolean;
  /**
   * D149: a page may withhold its prose line below `md` where the strip or the rows
   * already say the same thing (DESIGN.md, Mobile density: Library and History).
   */
  subtitleClassName?: string;
}) {
  return (
    <div data-component="PageHeader" className="mb-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h1 className={pageTitle}>{title}</h1>
          {subtitle ? (
            <p className={`mt-1 ${proseLine} ${subtitleClassName ?? ""}`}>{subtitle}</p>
          ) : null}
          {meta && (
            <p data-page-meta="true" className="mt-1 text-xs tabular-nums text-muted [overflow-wrap:anywhere]">
              {meta}
            </p>
          )}
        </div>
        {/* One row on a narrow header, and the search takes whatever the actions
            leave — a default-width input beside a button clipped its own
            placeholder. Sits beside the title once the header is 48rem wide. */}
        {actions || search ? (
          <div
            data-page-actions="true"
            className={`flex min-w-0 max-w-full flex-wrap items-center gap-2 @min-[48rem]:w-auto @min-[48rem]:justify-end ${search || fullWidthActions ? "w-full" : ""}`}
          >
            {actions}
            {search ? (
              <div
                data-page-search
                className="min-w-0 flex-1 [&_input]:w-full @min-[48rem]:w-64 @min-[48rem]:flex-none"
              >
                {search}
              </div>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}
