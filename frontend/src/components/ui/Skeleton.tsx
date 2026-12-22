import { useEffect, useState } from "react";

/**
 * D57: the placeholder a grid draws while its first page is on the wire.
 *
 * Two design rules meet here. The pulse is an **opacity** loop (`1` ↔ `0.5` over
 * 1.6s), never a gradient shimmer — a highlight travelling across a box is a second
 * animation nobody asked for — and it waits **200ms** before it appears. The delay is
 * the important half: the local API answers in tens of milliseconds, and a skeleton
 * that flashes on and off inside one frame reads as a rendering bug.
 *
 * The element always occupies its space, even before the delay: it is the empty grid's
 * geometry, so the real cards land where the skeletons were instead of reflowing the
 * page. Before the delay it is at `opacity-0` with no animation at all.
 *
 * Under reduced motion the pulse stays. It is an opacity change, and DESIGN.md's
 * reduced-motion rule deliberately keeps opacity and colour while it stops
 * transform, size and scroll — a queue that flickered would be worse than a pulse.
 */
export function Skeleton({
  delay = 200,
  className = "",
  label = "Loading",
}: {
  /** How long a fast response stays silent. */
  delay?: number;
  className?: string;
  label?: string;
}) {
  const [visible, setVisible] = useState(delay <= 0);

  useEffect(() => {
    if (delay <= 0) return;
    const timer = setTimeout(() => setVisible(true), delay);
    return () => clearTimeout(timer);
  }, [delay]);

  return (
    <div
      data-component="Skeleton"
      data-visible={visible ? "true" : "false"}
      role="status"
      aria-label={label}
      className={`rounded-xl bg-raised ${
        visible ? "animate-[skeleton-pulse_1.6s_ease-in-out_infinite] opacity-100" : "opacity-0"
      } ${className}`}
    />
  );
}
