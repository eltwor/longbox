import { label, mono } from "./kit";

/**
 * A count the reader can scan: one value, mono, optionally with its noun.
 *
 * Numbers are the app's most repeated element and the one DESIGN.md is strictest
 * about — mono, `tabular-nums`, never in prose — so they get a component rather
 * than four copies of the class string. The value is formatted here so a count
 * of 9735 reads 9,735 on every page that shows it.
 */
export function MonoStat({
  value,
  label: noun,
  suffix,
}: {
  value: number | string;
  label?: string;
  suffix?: string;
}) {
  return (
    <span data-component="MonoStat" className="inline-flex items-baseline gap-1.5">
      <span className={mono}>
        {typeof value === "number" ? value.toLocaleString("en-GB") : value}
      </span>
      {noun ? <span className={label}>{noun}</span> : null}
      {suffix ? <span className="text-xs text-muted">{suffix}</span> : null}
    </span>
  );
}
