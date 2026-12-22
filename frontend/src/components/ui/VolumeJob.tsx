import type { FetchJobState } from "../../api";
import { JobTrack, jobFailureClass } from "./JobTrack";

/**
 * D96: one row per fetch job on this page, under the action bar.
 *
 * The Library's two buttons each carry a `JobTrack` (D62); this page's two are menu
 * items, and a menu that has closed cannot hold a bar. So the rows live here, beside
 * the counter `FetchProgress` already prints: the bar is the Progress recipe
 * (`scaleX`, `origin-left`, `slow`), and the row that failed keeps the rose frame for
 * one `slow` beat, because "it stopped early" has to be visible after the menu is
 * gone. Nothing renders while no job has counted its work.
 */
export function VolumeJob({
  job,
  scope,
  failed,
}: {
  job: FetchJobState | null;
  scope: string;
  failed: boolean;
}) {
  if (!job || job.total <= 0) return null;
  return (
    <span
      data-volume-job={scope}
      data-volume-job-state={job.state}
      className={`mt-2 block rounded-md border border-transparent px-1 py-1 ${
        failed ? jobFailureClass : ""
      }`}
    >
      <JobTrack job={job} scope={scope} />
    </span>
  );
}
