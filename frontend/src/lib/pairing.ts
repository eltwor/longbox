/**
 * D144: the one sentence a fetch's verdict becomes.
 *
 * Shared by the volume page's refresh toast and the Pending page's rows, so the two
 * cannot drift into saying different things about the same record. The words are the
 * server's: `decision` and `reason` come from `matching.pairing`, and this only chooses
 * the frame ("Paired to …" / "Still CV-only: …") and formats the candidate count.
 *
 * The owner's report is the reason it exists at all: Fetch on a CV-only volume answered
 * "fetch completed", the pair had landed at 08:21, and nothing on the page said so.
 */
import type { PairingOutcome } from "../api";

export function pairingLine(outcome: PairingOutcome): string {
  if (outcome.paired) {
    const name =
      outcome.gcd_series_name ??
      (outcome.gcd_series_id === null
        ? "a catalogue series"
        : `GCD series ${outcome.gcd_series_id}`);
    return `Paired to ${name}`;
  }
  const count = outcome.candidates.length;
  const tail =
    count === 0
      ? ""
      : count === 1
        ? "; 1 candidate weighed"
        : `; ${count} candidates weighed`;
  return `Still CV-only: ${outcome.decision} — ${outcome.reason}${tail}`;
}

/**
 * D217: the two halves of pairing one ISSUE by hand, and nothing else.
 *
 * A volume's verdict (`pairingLine` above) is the matcher's; an issue's is the owner's.
 * He reads the GCD issue on comics.org, so the id he has is the one in that page's
 * address (`comics.org/issue/123456/`) — demanding he retype it as a number is asking
 * him to be the parser. Both pure, so both are unit-tested with no server.
 */

/**
 * The address form of a GCD issue, wherever in the pasted text it sits.
 *
 * The digits have to end the id: `issue/12ab/` is a half-copied address, and reading it
 * as 12 would pair an issue nobody named.
 */
const COMICS_ORG_ISSUE = /comics\.org\/issue\/(\d+)(?!\w)/i;

/** An id, and only an id: an issue's ids are positive integers. */
function positive(digits: string): number | null {
  const id = Number(digits);
  return Number.isSafeInteger(id) && id > 0 ? id : null;
}

/**
 * The GCD issue id in what the owner typed, or `null` when there is none.
 *
 * Two forms are accepted because they are the two he will have: the comics.org address
 * he copied, and the bare number once he knows it. A series address, a half-typed one
 * and anything else are `null`, which is what keeps the button disabled rather than
 * sending a guess.
 */
export function gcdIssueIdFrom(text: string): number | null {
  const value = text.trim();
  if (!value) return null;
  const found = COMICS_ORG_ISSUE.exec(value);
  if (found) return positive(found[1]);
  return /^\d+$/.test(value) ? positive(value) : null;
}

/**
 * D217: what one issue's pair answers, in one sentence.
 *
 * The series and the number, because that is what the owner recognises — never the id
 * the tables key on (DESIGN's pattern 12). A dump row missing either still speaks:
 * "Paired to Detective Comics", or "Paired to a GCD issue".
 */
export function issuePairingLine(pair: {
  gcd_series_name: string;
  gcd_issue_number: string;
}): string {
  const name = pair.gcd_series_name.trim();
  const number = pair.gcd_issue_number.trim();
  if (name && number) return `Paired to ${name} #${number}`;
  if (name) return `Paired to ${name}`;
  return "Paired to a GCD issue";
}
