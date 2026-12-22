import type { ButtonHTMLAttributes, ReactNode } from "react";

import { useBusy } from "../../lib/busy";
import { motionColour } from "./kit";

/**
 * D57: a button that writes, with the busy contract built in.
 *
 * It has no `disabled` attribute — see `useBusy` for why — and it shows its waiting
 * state only after 300ms. `data-busy` and `data-pending` are there for the tests and
 * for a caller that wants a spinner in the label; the classes only dim on `pending`,
 * which is the state a reader could actually notice.
 *
 * Nothing in the app uses it yet: D58 replaces the `disabled`-while-busy controls with
 * it one surface at a time, and this milestone only has to prove it behaves.
 */
export function BusyButton({
  onRun,
  children,
  busyLabel,
  className = "",
  ariaLabel,
  ...rest
}: {
  /** The write. Called once per press, ignored while a call is in flight. */
  onRun: () => Promise<unknown>;
  children: ReactNode;
  /** What the label says while working, if it says anything at all. */
  busyLabel?: ReactNode;
  className?: string;
  ariaLabel?: string;
} & Omit<ButtonHTMLAttributes<HTMLButtonElement>, "onClick" | "disabled" | "children">) {
  const { busy, pending, run } = useBusy(onRun);

  return (
    <button
      type="button"
      aria-busy={busy || undefined}
      aria-label={ariaLabel}
      data-component="BusyButton"
      data-busy={busy ? "true" : "false"}
      data-pending={pending ? "true" : "false"}
      onClick={() => {
        void run();
      }}
      className={`${motionColour} ${pending ? "opacity-70" : ""} ${className}`}
      {...rest}
    >
      {busy && busyLabel ? busyLabel : children}
    </button>
  );
}
