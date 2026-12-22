import { IoAlbumsOutline, IoBookOutline } from "react-icons/io5";

import { stateBadge } from "./kit";

/**
 * The kind word on an edition row: a State badge, not a tag.
 *
 * DESIGN.md's State badge — the kit's `stateBadge` string (a rem step since D0c)
 * with a 3.5-unit icon and no pill background. The colour and the icon carry the
 * state, and the word is the server's (`kind_label`), so the page never builds a
 * label of its own.
 *
 * D21 moved it here from `OwnedEditions.tsx`: the Browse table prints the same word
 * now, and a page-local badge cannot be the shared one.
 */
export function KindBadge({ label }: { label: string }) {
  const Icon = label === "Custom" ? IoBookOutline : IoAlbumsOutline;
  return (
    <span
      data-kind-badge={label}
      className={`shrink-0 ${stateBadge} gap-1 text-dim`}
    >
      <Icon className="h-3.5 w-3.5" />
      {label}
    </span>
  );
}
