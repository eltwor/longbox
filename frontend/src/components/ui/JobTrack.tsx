import { failureFlash, motionFlash } from "./kit";

/**
 * D62: the thin determinate track under a job's button.
 *
 * A background pass has a denominator — twenty-five volumes, or nine issues to fetch —
 * so the honest shape is a bar that fills by how far it has got, not a spinner that
 * says "something". Two pixels tall, `scaleX` from `origin-left` at the `slow` token,
 * which is DESIGN.md's Progress recipe: a bar that grew by `width` would lay the page
 * out on every frame, and a bar that animated faster than `slow` would look nervous at
 * the twenty-five calls this actually makes.
 *
 * `null` is "nothing running" and draws nothing. `total` of zero is the same: a job that
 * has not counted its work yet has nothing to be a fraction of.
 */
export function JobTrack({
  job,
  scope,
}: {
  job: { done: number; total: number; state: "running" | "done" | "failed" } | null;
  /** A name for the track, so two buttons on one page can be told apart. */
  scope: string;
}) {
  if (!job || job.total <= 0) return null;
  const fraction = Math.min(1, Math.max(0, job.done / job.total));
  return (
    <span
      aria-hidden="true"
      data-job-track={scope}
      data-job-state={job.state}
      data-job-done={job.done}
      data-job-total={job.total}
      className="block h-0.5 w-full overflow-hidden rounded-full bg-raised"
    >
      <span
        data-job-fill
        style={{ transform: `scaleX(${fraction})` }}
        className="block h-full origin-left bg-accent transition-transform duration-slow ease-out"
      />
    </span>
  );
}

/**
 * D62: a failed job keeps the rose border the rest of the app gives a failed write.
 *
 * It is the same class and the same beat D58 uses for a control whose write came back
 * wrong — one `slow` step back to the border it had — so a reader who has learnt that
 * rose means "this did not happen" does not have to learn a second signal for it.
 */
export const jobFailureClass = `${failureFlash} ${motionFlash}`;
