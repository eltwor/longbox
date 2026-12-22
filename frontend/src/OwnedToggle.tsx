import { motionPressColor, pressScale } from "./components/ui/kit";

/**
 * The one owned toggle, shared by the Editions list and the History groups.
 *
 * Ownership is a user table, never a derived column: the button writes it and
 * the view re-reads, so nothing optimistic is ever shown.
 */
// D58: a toggle is a fill and a press — the colour at `duration-base`, the scale at
// `duration-press`. It keeps `disabled` while busy, because its caller has no write
// guard of its own yet; `aria-busy` is set as well so the state is announced.
const ownedToggleBase = `rounded-md border px-2 py-1 text-xs disabled:opacity-40 ${motionPressColor} ${pressScale}`;

function ownedToggleClass(owned: boolean): string {
  return owned
    ? `${ownedToggleBase} border-accent/60 bg-accent/10 text-accent-soft hover:border-accent`
    : `${ownedToggleBase} border-line bg-surface text-body hover:border-muted hover:bg-raised`;
}

export function OwnedToggle({
  editionId,
  owned,
  busy,
  onToggle,
}: {
  editionId: number;
  owned: boolean;
  busy: boolean;
  onToggle: (editionId: number, owned: boolean) => void;
}) {
  return (
    <button
      type="button"
      data-owned-toggle={editionId}
      data-owned={owned ? "true" : "false"}
      aria-pressed={owned}
      aria-busy={busy || undefined}
      disabled={busy}
      onClick={() => onToggle(editionId, !owned)}
      className={ownedToggleClass(owned)}
    >
      {owned ? "Owned" : "Own"}
    </button>
  );
}
