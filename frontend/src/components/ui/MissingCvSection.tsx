import { useId, useState } from "react";

import {
  recheckMissingCv,
  type FetchJobState,
  type MissingCvPage,
} from "../../api";
import { Collapse, CollapseChevron, useEverOpened } from "./Collapse";
import { EntityLink, issueHref } from "./EntityLink";
import { FetchProgress } from "./FetchProgress";
import { JobTrack } from "./JobTrack";
import { errorMessage } from "../../lib/errors";
import { watchFetch } from "../../lib/fetches";
import { buttonSecondary } from "./kit";
import { readTitle } from "../../lib/history";

/**
 * D201: the read issues ComicVine has not credited yet, folded on History.
 *
 * The owner's question is "has ComicVine filled these in by now?" — asked about the
 * issues they have read, because those are the pages they can judge. The list is
 * computed live on every load, so an issue leaves it the moment a re-fetch fills
 * its rows, and the whole section hides when the count reaches zero: nothing has to
 * be remembered. The shape is DESIGN.md's pattern 3 accordion — one full-width
 * toggle, a mono count beside the title — seated above the months, and each entry
 * is a link to the issue's own page saying what is missing and when it was read.
 *
 * The button is the one that spends the calls: it POSTs the whole list into the
 * existing fetch queue and follows the pass with the same `JobTrack`/`FetchProgress`
 * the other fetch buttons use, then reloads the list — which is what shrinks or
 * hides the section.
 */
export function MissingCvSection({
  data,
  onOpenIssue,
  onChanged,
  show,
}: {
  data: MissingCvPage;
  onOpenIssue?: (issueId: number) => void;
  /** Re-read the list after a re-check: the section's own count may have moved. */
  onChanged: () => Promise<void> | void;
  show: (kind: "success" | "error", message: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [checking, setChecking] = useState(false);
  const [job, setJob] = useState<FetchJobState | null>(null);
  const bodyId = useId();
  const everOpened = useEverOpened(open);

  async function recheck() {
    if (checking) return;
    setChecking(true);
    setJob(null);
    try {
      const plan = await recheckMissingCv();
      if (!plan.queued) {
        // Nothing to do is an answer, not a failure: say which.
        show("success", plan.reason ?? "Nothing to re-check");
        return;
      }
      // The POST answered with the plan and returned; the pass is the server's.
      const finished = await watchFetch(setJob);
      if (finished && finished.state === "failed") {
        show("error", `Re-check stopped: ${finished.reason ?? "the pass failed"}`);
      } else {
        show(
          "success",
          `Re-checked ${finished?.fetched ?? 0} of ${plan.planned_calls} on ComicVine`,
        );
      }
      await onChanged();
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setChecking(false);
      setJob(null);
    }
  }

  return (
    <section
      data-component="MissingCvSection"
      data-missing-cv-section
      data-missing-cv-count={data.count}
      className="py-5"
    >
      <button
        type="button"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen(!open)}
        data-missing-cv-toggle
        className="mb-2 flex w-full flex-wrap items-center gap-2 text-left"
      >
        <span className="flex w-4 justify-center">
          <CollapseChevron open={open} />
        </span>
        <h2 className="font-display text-xl font-medium text-body">Missing CV details</h2>
        <span className="font-mono text-xs tabular-nums text-dim">({data.count})</span>
      </button>
      <Collapse open={open} id={bodyId} count={data.count}>
        {everOpened ? (
          <div className="mt-2">
            <ul className="list-none p-0">
              {data.issues.map((issue) => {
                const missing = [
                  issue.missing_credits ? "credits" : null,
                  issue.missing_characters ? "characters" : null,
                ]
                  .filter(Boolean)
                  .join(" and ");
                return (
                  <li
                    key={issue.canonical_issue_id}
                    data-missing-cv-entry={issue.canonical_issue_id}
                    className="flex flex-wrap items-baseline gap-x-2 py-1"
                  >
                    <EntityLink
                      link={{
                        href: issueHref(issue.canonical_issue_id),
                        ...(onOpenIssue
                          ? { onOpen: () => onOpenIssue(issue.canonical_issue_id) }
                          : {}),
                      }}
                      className="font-mono text-sm tabular-nums text-accent-soft transition-colors hover:text-accent hover:underline hover:underline-offset-4"
                    >
                      {`#${issue.issue_number}`}
                    </EntityLink>
                    <span className="text-sm text-muted">
                      {`${issue.volume_name} · no ${missing} · ${readTitle(issue.read_at)}`}
                    </span>
                  </li>
                );
              })}
            </ul>
            <div className="mt-2 flex flex-col gap-1">
              <button
                type="button"
                data-missing-cv-fetch
                aria-busy={checking}
                disabled={checking}
                onClick={() => void recheck()}
                className={buttonSecondary}
              >
                {checking ? "Checking…" : "Re-check on ComicVine"}
              </button>
              <JobTrack job={job} scope="missing-cv" />
            </div>
            <FetchProgress job={job} />
          </div>
        ) : null}
      </Collapse>
    </section>
  );
}
