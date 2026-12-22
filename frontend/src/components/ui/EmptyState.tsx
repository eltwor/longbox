import type { ReactNode } from "react";

import { proseLine } from "./kit";

/**
 * DESIGN.md, the skeleton: an empty state is a sentence and one action.
 *
 * The sentence is the Prose line role — serif, italic — because an empty page is
 * the one place with nothing but words on it, and it should read like a book's
 * blank page rather than like a broken table. Exactly one action: two buttons
 * would be a choice the page has no right to hand back.
 */
export function EmptyState({
  children,
  action,
}: {
  children: ReactNode;
  /** The one thing to do next. Omitted when the page has nothing to offer. */
  action?: ReactNode;
}) {
  return (
    <div data-component="EmptyState" data-kit-pattern="empty-state" className="py-6">
      <p className={proseLine}>{children}</p>
      {action ? <div className="mt-3 flex flex-wrap items-center gap-2">{action}</div> : null}
    </div>
  );
}
