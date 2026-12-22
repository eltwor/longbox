import type { ReactNode } from "react";

import { mono, sectionTitle } from "./kit";

/**
 * DESIGN.md, the skeleton: a section's heading, its count, and the rule under both.
 *
 * One role, one component: `font-display text-2xl font-medium text-body` inside
 * `border-b border-line-soft pb-2`, the count beside it in mono so a section says
 * how much it holds before the reader counts rows. The count is the section's own
 * total, never a filter's — a filter's number belongs in the mono stats line.
 */
export function SectionHeading({
  children,
  count,
}: {
  children: ReactNode;
  /** The section's total, pluralised by the caller. Omitted when there is none. */
  count?: string | null;
}) {
  return (
    <h2 data-component="SectionHeading" className={sectionTitle}>
      {children}
      {count ? <span className={`ml-2 ${mono}`}>{count}</span> : null}
    </h2>
  );
}
