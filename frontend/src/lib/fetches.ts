import { fetchStatus, type FetchJobState } from "../api";

/**
 * D43: how often a page asks the server how far its fetch has got.
 *
 * Two seconds is DESIGN's "about two seconds" for a live status change, and slow
 * enough that a 25-call pass costs a dozen reads rather than a hundred.
 */
export const POLL_MS = 2000;

/** The line the page prints while a pass runs, in the mono meta role. */
export function progressLine(job: FetchJobState): string {
  return `Fetching… ${job.done} of ${job.total}`;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * Follow the fetch this page just started, and answer with the job that ended it.
 *
 * The POST returns the plan and puts the work on the server, so the only way to know
 * when it is done is to ask. The first look is immediate — a recorded pass can finish
 * before the first interval — and each job is handed to `onTick` so the page can
 * print its counters.
 *
 * `current === null` is the end, not an error: the job has left the slot and the
 * finished one is the `last` record. A page that polls while another tab's fetch is
 * running would follow that job instead of its own; in this app the buttons are
 * disabled while they run, and a second pass is refused rather than queued, so there
 * is only ever one to follow.
 */
export async function watchFetch(
  onTick: (job: FetchJobState) => void,
  options: { interval?: number; timeout?: number } = {},
): Promise<FetchJobState | null> {
  const interval = options.interval ?? POLL_MS;
  const deadline = Date.now() + (options.timeout ?? 15 * 60_000);
  for (;;) {
    const status = await fetchStatus();
    const job = status.current ?? status.last;
    if (job) onTick(job);
    if (status.current === null) return status.last;
    if (Date.now() > deadline) return status.last;
    await sleep(interval);
  }
}

/**
 * D62: which of a page's figures a finished job actually changed.
 *
 * The pulse is only worth drawing where a number moved, and a comparison of formatted
 * values is the only honest way to know: the job's own counters say how much work it
 * did, not what it moved (a pass that fetched nine issue pages but left every count
 * where it was should pulse nothing). Pure, so it is testable without a server.
 */
export function changedFigures(
  before: Readonly<Record<string, string>>,
  after: Readonly<Record<string, string>>,
): string[] {
  return Object.keys(after).filter((label) => before[label] !== after[label]);
}
