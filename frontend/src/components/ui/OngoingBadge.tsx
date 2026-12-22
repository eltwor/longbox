import { IoRadioButtonOnOutline } from "react-icons/io5";

import { stateBadge } from "./kit";

/**
 * DESIGN.md, Components: the State badge — colour and icon carry the state, no
 * pill background.
 *
 * The state is GCD's editorial flag through the series link, so it is three-valued:
 * `true` prints the badge, `false` prints nothing, and `null` — no link, nothing in
 * the database says whether the series is still running — also prints nothing. A
 * missing link must never read as "finished": silence is the honest answer, and the
 * card carries `data-ongoing="unknown"` for the test that proves it.
 *
 * The volume caption keeps the label at every width.
 */
export function OngoingBadge({
  current,
  onCard = false,
}: {
  current: boolean | null | undefined;
  /** Use quieter text in a volume caption. */
  onCard?: boolean;
}) {
  if (current !== true) return null;
  return (
    <span
      data-ongoing="true"
      className={`${stateBadge} ${onCard ? "text-muted" : "text-accent-soft"}`}
    >
      <IoRadioButtonOnOutline className="h-3.5 w-3.5" />
      <span data-ongoing-label="true">Ongoing</span>
    </span>
  );
}

/** The tri-state as a data attribute, so an unknown volume is provable in the DOM. */
export function ongoingState(current: boolean | null | undefined): string {
  if (current === true) return "true";
  if (current === false) return "false";
  return "unknown";
}
