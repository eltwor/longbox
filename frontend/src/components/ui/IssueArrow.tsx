import { IoArrowBackOutline, IoArrowForwardOutline } from "react-icons/io5";

import { type IssueNeighbour } from "../../api";
import { buttonIcon } from "./kit";
import { neighbourLabel } from "../../lib/issue";

/** One arrow under the cover, dead at the ends of the volume rather than absent. */
export function Arrow({
  direction,
  neighbour,
  onOpen,
}: {
  direction: "previous" | "next";
  neighbour: IssueNeighbour | null;
  onOpen?: (issueId: number) => void;
}) {
  const label = neighbourLabel(direction, neighbour);
  return (
    <button
      type="button"
      data-issue-arrow={direction}
      aria-label={label}
      title={label}
      disabled={neighbour === null}
      onClick={() => {
        if (neighbour && onOpen) onOpen(neighbour.canonical_issue_id);
      }}
      className={buttonIcon}
    >
      {direction === "previous" ? (
        <IoArrowBackOutline className="h-4 w-4" />
      ) : (
        <IoArrowForwardOutline className="h-4 w-4" />
      )}
    </button>
  );
}
