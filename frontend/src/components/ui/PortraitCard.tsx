import { useRestPrefetch } from "../../lib/prefetch";
import { FadeImage } from "./FadeImage";
import { plainClick } from "./EntityLink";
import {
  motionLift,
  shadowVolume,
  initials,
  monogramLetter,
} from "./kit";

/**
 * DESIGN.md pattern 11: the Portrait card — Characters' unit.
 *
 * The Volume card with a 3/4 frame, the disambiguation or real name as the
 * second line (never omitted: "Robin" is four people), and the read/total line
 * beneath it.
 */
export function PortraitCard({
  name,
  realName,
  cover,
  readCount,
  issueCount,
  href,
  onOpen,
}: {
  name: string;
  realName?: string | null;
  cover?: string | null;
  readCount: number;
  issueCount: number;
  /** D52: the address this card opens, warmed on hover and focus. */
  href?: string;
  onOpen?: () => void;
}) {
  const frame = "group block w-full min-w-0 rounded text-left";
  const placeholder = (
    <div
      data-portrait-placeholder
      data-kit-pattern="monogram"
      aria-hidden="true"
      className="flex h-full w-full items-center justify-center bg-raised"
    >
      <span className={monogramLetter}>{initials(name).slice(0, 1)}</span>
    </div>
  );
  const body = (
    <>
      <div
        data-morph-source="true"
        className={`relative aspect-[3/4] overflow-hidden rounded-md ${shadowVolume} ${motionLift} motion-safe:group-hover:-translate-y-1`}
      >
        {cover ? (
          <FadeImage src={cover} className="h-full w-full" placeholder={placeholder} />
        ) : placeholder}
      </div>
      <div className="mt-2 text-sm leading-snug [overflow-wrap:anywhere]">
        <h3 className="font-medium text-body group-hover:text-accent-soft">{name}</h3>
        {realName && <p className="mt-0.5 text-xs text-muted">{realName}</p>}
        <p className="mt-1 text-xs tabular-nums text-dim">
          {readCount.toLocaleString("en-GB")} of {issueCount.toLocaleString("en-GB")} read
        </p>
      </div>
    </>
  );

  // D59: a portrait warms its page when the pointer rests on it, not as it sweeps by.
  const rest = useRestPrefetch(href);

  return (
    <div
      data-component="PortraitCard"
      {...rest}
    >
      {/* D70: the portrait knows its address, so the card is a link. */}
      {href !== undefined ? (
        <a
          href={href}
          onClick={(event) => plainClick(event, onOpen)}
          className={frame}
        >
          {body}
        </a>
      ) : onOpen ? (
        <button type="button" onClick={onOpen} className={frame}>
          {body}
        </button>
      ) : (
        <div className={frame}>{body}</div>
      )}
    </div>
  );
}
