// The shapes more than one domain answers with: every fetch route's plan, and the
// pairing verdict a plan and a fetch job both carry.

/**
 * D144: what a fetch decided about the volume's catalogue match.
 *
 * The record's own word (`decision`), the sentence that explains it (`reason`), the
 * series when it paired, and the candidates it weighed when it did not. Before this the
 * fetch answered `queued` and nothing else, so a volume that stayed CV-only had no
 * answer on the page — the pair had landed and the toast still said "fetch completed".
 */
export type PairingOutcome = {
  cv_volume_id: number;
  decision: string;
  paired: boolean;
  reason: string;
  gcd_series_id: number | null;
  gcd_series_name: string | null;
  candidates: VolumePairingChoice[];
};

export type VolumeFetchPlan = {
  planned_calls: number;
  queued: boolean;
  reason: string | null;
  /** D144: the pass's own pairing step, when it ran one. */
  pairing?: PairingOutcome | null;
};

/** D15: `estimate` is derived, `override` is the owner's word, `none` is silent. */
export type NextRelease = {
  date: string | null;
  source: "none" | "estimate" | "override";
};

/** D25: what "Deep fetch reads" planned, and how much of it it just did. */
export type ReadsFetchPlan = VolumeFetchPlan & { fetched: number };

/**
 * D127: one candidate, as the picker prints it.
 *
 * The record keeps what the matcher weighed (`name`, `name_score`, `tier`,
 * `year_rule`); the route adds the years the series ran and two counts — the series'
 * issues in the dump, and how many of *this* volume's issues would pair with it. The
 * second number is what settles a 1993 fix-up against a 2016 ongoing of the same name.
 */
export type VolumePairingChoice = {
  gcd_series_id: number;
  name: string;
  name_score: number;
  tier: string;
  year_rule: string;
  year_began: number | null;
  year_ended: number | null;
  series_issues: number;
  pair_issues: number;
};
