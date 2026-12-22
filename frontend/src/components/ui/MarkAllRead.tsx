import { useEffect, useRef, useState } from "react";
import { IoArrowUndoOutline, IoCheckmarkCircleOutline } from "react-icons/io5";

import { today } from "../../lib/volume";
import {
  buttonIcon,
  buttonSecondary,
  input as inputClass,
  label as labelClass,
  shadowModal,
} from "./kit";

/**
 * "Mark all read" and its date.
 *
 * The date is part of the claim — "I read these in July" is what the History page
 * groups by — so the button opens a small panel holding a date input that starts on
 * today, rather than marking 716 issues with the wrong day and no way to say.
 */
export function MarkAllRead({
  onMark,
  busy,
  label = "Mark all read",
}: {
  onMark: (readAt: string) => void;
  busy: boolean;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const [readAt, setReadAt] = useState(() => today());
  const trigger = useRef<HTMLButtonElement>(null);
  const close = () => {
    setOpen(false);
    trigger.current?.focus();
  };
  const wrapper = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    const onClick = (event: MouseEvent) => {
      if (!wrapper.current?.contains(event.target as Node)) setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onClick);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onClick);
    };
  }, [open]);

  return (
    <div ref={wrapper}>
      <button
        type="button"
        ref={trigger}
        data-mark-all-toggle
        aria-haspopup="dialog"
        aria-expanded={open}
        // D113: icon-only, like the Reading toggle beside it. The word is the label
        // and the tooltip; "Marking…" stays as `aria-busy` rather than a longer glyph.
        // D170: the kit's Icon button, not a padded secondary with `px-0` stacked on
        // top — that override loses the cascade, which is what pushed the glyph right.
        aria-label={label}
        title={label}
        aria-busy={busy || undefined}
        disabled={busy}
        onClick={() => setOpen((value) => !value)}
        className={buttonIcon}
      >
        <IoCheckmarkCircleOutline className="h-4 w-4" />
      </button>

      {open ? (
        <div
          role="dialog"
          aria-label="Mark every issue read"
          data-mark-all-panel
          className={`absolute left-0 top-full z-50 mt-2 w-64 max-w-full rounded-lg border border-line bg-surface p-3 ${shadowModal}`}
        >
          <label className={`${labelClass} block`} htmlFor="mark-all-date">
            Read on
          </label>
          <input
            id="mark-all-date"
            type="date"
            value={readAt}
            onChange={(event) => setReadAt(event.target.value)}
            className={`${inputClass} mt-1 w-full`}
          />
          <div className="mt-3 flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={close}
              className={buttonSecondary}
            >
              Cancel
            </button>
            <button
              type="button"
              data-mark-all-confirm
              disabled={!readAt}
              onClick={() => {
                close();
                onMark(readAt);
              }}
              className={buttonSecondary}
            >
              Mark read
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

/**
 * D196: "Mark all unread" — the recovery, in the place the mistake was made.
 *
 * The owner pressed "Mark all read" twice by accident on a volume that was already
 * read to the last issue. A recovery that lives in the ⋯ menu is a recovery nobody
 * finds while the mistake is on screen, so this takes the mark-all button's own seat
 * whenever there is nothing left to mark — and gives it back the moment one issue is
 * unread again.
 *
 * It is not a dialog. Mark-all opens a date panel because a read carries a date; an
 * unread carries nothing, so the click is the whole instruction. The icon is the same
 * square as its neighbours (D113, D170), with the word kept as the label and tooltip.
 */
export function UnmarkAllRead({
  onUnmark,
  busy,
}: {
  onUnmark: () => void;
  busy: boolean;
}) {
  return (
    <button
      type="button"
      data-volume-unread-all
      aria-label="Mark all unread"
      title="Mark all unread"
      aria-busy={busy || undefined}
      disabled={busy}
      onClick={onUnmark}
      className={buttonIcon}
    >
      <IoArrowUndoOutline className="h-4 w-4" />
    </button>
  );
}
