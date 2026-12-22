/**
 * The two modal shapes `DESIGN.md` allows: a confirm and an alert-style panel.
 *
 * They live here rather than inside `LibraryPage` because a second view (the
 * custom editions section) needs the same overlay, Escape handling and focus
 * rule. Nothing decorative was added: the classes are the ones DESIGN.md
 * records for the overlay, the panel and the two buttons.
 *
 * D60: both shapes leave instead of vanishing. `open` is the whole contract — a caller
 * that renders the modal unconditionally hands it `open={…}` and the panel stays
 * mounted for one `fast` exit before it goes; a caller that mounts it conditionally
 * keeps the old instant close, which is why the prop defaults to true. Focus comes back
 * to whatever held it when the modal opened, on the frame the exit finishes, so a
 * keyboard reader is never dropped on `<body>`. The two recipes live in
 * `overlayMotion`/`panelMotion` so the test asserts the classes rather than the markup.
 *
 * D34: the overlay is portalled to `document.body`, because the kit's containers
 * are layout-containment boxes and a layout-containment box is the containing
 * block for `position: fixed` descendants. Every card is one (`@container`), and
 * now `<main>` is too — so an overlay left in the tree would anchor to the card
 * or the column it was opened from instead of the window.
 */
import {
  useEffect,
  useId,
  useRef,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";

import { durationMs, useReducedMotion } from "./lib/motion";
import { motionEnter } from "./components/ui/kit";
import { usePresence, type Presence } from "./lib/presence";

const panel =
  "max-h-[80vh] max-w-md overflow-y-auto rounded-xl border border-line bg-surface p-5 shadow-[0_20px_60px_-20px_rgba(0,0,0,0.9)]";
const secondaryButton =
  "rounded-md border border-line bg-surface px-3 py-1.5 text-sm text-body transition-colors hover:border-muted hover:bg-raised";
const primaryButton =
  "rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-[#1b1720] transition-colors hover:bg-accent-soft";

/** DESIGN.md Motion, Modal row: the backdrop fades, the panel fades and scales up. */
export function overlayMotion(presence: Presence, reduced: boolean): string {
  if (presence.leaving) return "pointer-events-none opacity-0 transition-opacity duration-fast ease-in";
  return `transition-opacity duration-fast ease-out ${presence.entered ? "opacity-100" : "opacity-0"}`;
}

export function panelMotion(presence: Presence, reduced: boolean): string {
  if (presence.leaving) {
    return "pointer-events-none opacity-0 transition-opacity duration-fast ease-in";
  }
  if (reduced) {
    return `transition-opacity duration-base ease-out ${presence.entered ? "opacity-100" : "opacity-0"}`;
  }
  // D106: opacity at `fast` on `ease-out`, movement at `move` on `ease-move`, in one
  // shorthand. The panel's own travel is DESIGN.md's Modal row: 24px up and 8% in from
  // its centre, still arriving after the backdrop has finished fading.
  return `${motionEnter} ${
    presence.entered ? "translate-y-0 scale-100 opacity-100" : "translate-y-6 scale-[0.92] opacity-0"
  }`;
}

export function Modal({
  open = true,
  title,
  onCancel,
  focusRef,
  children,
  footer,
}: {
  /** False starts the exit; the panel stays mounted until it has played. */
  open?: boolean;
  title: string;
  onCancel: () => void;
  /**
   * The control that takes focus when the dialog opens: the confirm button on a confirm
   * modal, the field on a one-field edit dialog (D222's manual GCD match).
   */
  focusRef?: RefObject<HTMLElement | null>;
  children: ReactNode;
  footer: ReactNode;
}) {
  const titleId = useId();
  const reduced = useReducedMotion();
  const presence = usePresence(open, durationMs("fast"));

  // Focus returns to the trigger every time — twenty rapid open/close cycles included,
  // because the restore hangs off the mount, not off a click handler.
  const restoreTo = useRef<HTMLElement | null>(null);
  const wasMounted = useRef(false);

  useEffect(() => {
    if (presence.mounted && !wasMounted.current) {
      wasMounted.current = true;
      const active = document.activeElement;
      restoreTo.current = active instanceof HTMLElement ? active : null;
      return;
    }
    if (!presence.mounted && wasMounted.current) {
      wasMounted.current = false;
      const target = restoreTo.current;
      restoreTo.current = null;
      // A trigger that navigation took away cannot take focus back; focusing it would
      // throw instead of landing somewhere useful.
      if (target?.isConnected) target.focus();
    }
  }, [presence.mounted]);

  useEffect(() => {
    // On `open`, not on `mounted`: reopening while the exit is still playing has to
    // take focus back into the dialog, and `mounted` has not changed in that case.
    if (presence.phase !== "open") return;
    focusRef?.current?.focus();
  }, [focusRef, presence.phase]);

  useEffect(() => {
    if (!presence.mounted) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") onCancel();
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onCancel, presence.mounted]);

  if (!presence.mounted) return null;

  return createPortal(
    <div
      role="presentation"
      onClick={onCancel}
      data-state={presence.phase}
      data-motion={reduced ? "instant" : "animate"}
      onTransitionEnd={presence.onTransitionEnd}
      className={`fixed inset-0 z-[100] flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm ${overlayMotion(presence, reduced)}`}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onClick={(event) => event.stopPropagation()}
        data-motion={reduced ? "instant" : "animate"}
        onTransitionEnd={presence.onTransitionEnd}
        className={`${panel} ${panelMotion(presence, reduced)}`}
      >
        <h2 id={titleId} className="text-lg font-semibold text-body">
          {title}
        </h2>
        {children}
        <div className="mt-4 flex justify-end gap-2">{footer}</div>
      </div>
    </div>,
    document.body,
  );
}

export function ConfirmModal({
  open = true,
  title,
  message,
  confirmLabel = "Confirm",
  onCancel,
  onConfirm,
}: {
  open?: boolean;
  title: string;
  message: string;
  confirmLabel?: string;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const confirmRef = useRef<HTMLButtonElement>(null);
  return (
    <Modal
      open={open}
      title={title}
      onCancel={onCancel}
      focusRef={confirmRef}
      footer={
        <>
          <button type="button" onClick={onCancel} className={secondaryButton}>
            Cancel
          </button>
          <button
            ref={confirmRef}
            type="button"
            onClick={onConfirm}
            className={primaryButton}
          >
            {confirmLabel}
          </button>
        </>
      }
    >
      <p className="mt-2 text-sm text-muted">{message}</p>
    </Modal>
  );
}
