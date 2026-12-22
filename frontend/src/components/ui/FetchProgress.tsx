import { progressLine } from "../../lib/fetches";
import type { FetchJobState } from "../../api";
import { monoMuted } from "./kit";

/**
 * D43: the live counter for a fetch that is running on the server.
 *
 * One dim mono line in the mono meta role — the same role the page's counts use —
 * so "Fetching… 9 of 25" reads as a fact about the shelf rather than as a spinner.
 * The line is absent when no pass is running: there is nothing to count.
 */
export function FetchProgress({ job }: { job: FetchJobState | null }) {
  if (!job || job.state !== "running") return null;
  return (
    <p data-fetch-progress data-fetch-scope={job.scope} className={`${monoMuted} mt-2`}>
      {progressLine(job)}
    </p>
  );
}
