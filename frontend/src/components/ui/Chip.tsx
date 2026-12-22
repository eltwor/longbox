import type { ReactNode } from "react";

import { EntityLink, type LinkTo } from "./EntityLink";

/**
 * DESIGN.md, Components: Chips.
 *
 * One chip shape with two states, and an optional remove button for the tag row
 * and the pair picker's chosen character.
 *
 * D114: a chip can be a *link* instead of a button. DESIGN.md calls these things
 * links (pattern 2's chip, pattern 7's person), and a character name on an issue page
 * now carries its own address — a real `href`, the app's navigation on a plain click —
 * rather than reaching into React state. `onClick` stays for the chips that toggle
 * something in place: a filter, a picker's choice.
 */
export function Chip({
  children,
  active = false,
  onClick,
  link,
  onRemove,
  removeLabel,
}: {
  children: ReactNode;
  active?: boolean;
  onClick?: () => void;
  /** Where this chip's subject lives, when it has a page. Beats `onClick`. */
  link?: LinkTo;
  onRemove?: () => void;
  removeLabel?: string;
}) {
  const shape =
    "inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-xs transition-colors";
  const state = active
    ? "bg-accent/10 text-accent-soft"
    : "bg-surface text-muted hover:text-body";
  return (
    <span data-component="Chip" className={`${shape} ${state}`}>
      {link ? (
        <EntityLink link={link} className="transition-colors hover:text-accent">
          {children}
        </EntityLink>
      ) : onClick ? (
        <button type="button" aria-pressed={active} onClick={onClick}>
          {children}
        </button>
      ) : (
        <span>{children}</span>
      )}
      {onRemove ? (
        <button
          type="button"
          aria-label={removeLabel ?? "Remove"}
          onClick={onRemove}
          className="text-dim transition-colors hover:text-body"
        >
          ×
        </button>
      ) : null}
    </span>
  );
}
