/**
 * D144: one verdict, one sentence — and the page never invents its own.
 *
 * The owner's report: Fetch on a CV-only volume answered "fetch completed", the pair had
 * landed, and nothing said so. The fix has two halves, and this is the pure one: the
 * server's `decision` and `reason` decide the words, so the volume page's toast and the
 * Pending page's rows cannot drift into two different stories about one record.
 *
 * No server here on purpose: `pairingLine` is a function of the outcome, so every shape
 * the API can answer with is checked without a database or a fixture.
 */
import { describe, expect, it } from "vitest";

import { apiUrl, forgetVolume, type PairingOutcome } from "./api";
import { cachedAt, epochNow, isCached, remember } from "./lib/cache";
import { gcdIssueIdFrom, issuePairingLine, pairingLine } from "./lib/pairing";

function outcome(over: Partial<PairingOutcome>): PairingOutcome {
  return {
    cv_volume_id: 92966,
    decision: "auto",
    paired: false,
    reason: "one candidate at the whole name, and every issue agreed",
    gcd_series_id: null,
    gcd_series_name: null,
    candidates: [],
    ...over,
  };
}

const candidate = {
  gcd_series_id: 105112,
  name: "Red Hood and the Outlaws",
  name_score: 1,
  tier: "exact",
  year_rule: "year",
  year_began: 2011,
  year_ended: 2015,
  series_issues: 52,
  pair_issues: 26,
};

describe("D144: the pairing sentence", () => {
  it("names the series the volume paired with", () => {
    const line = pairingLine(
      outcome({
        paired: true,
        decision: "auto",
        gcd_series_id: 105112,
        gcd_series_name: "Red Hood and the Outlaws",
      }),
    );
    expect(line).toBe("Paired to Red Hood and the Outlaws");
    // The word the record kept is not in the sentence: the reader wants the series.
    expect(line).not.toContain("auto");
  });

  it("falls back to the series id when the name is missing", () => {
    expect(
      pairingLine(outcome({ paired: true, gcd_series_id: 105112, gcd_series_name: null })),
    ).toBe("Paired to GCD series 105112");
  });

  it("says why a volume is still CV-only, with the reason and the candidate count", () => {
    const line = pairingLine(
      outcome({
        decision: "ambiguous",
        reason: "more than one candidate, and none of them settles it",
        candidates: [candidate, { ...candidate, gcd_series_id: 9 }],
      }),
    );
    expect(line).toBe(
      "Still CV-only: ambiguous — more than one candidate, and none of them settles it; 2 candidates weighed",
    );
  });

  it("keeps one candidate singular, and says nothing about zero", () => {
    expect(
      pairingLine(outcome({ decision: "review", reason: "one candidate, but it did not clear the gate", candidates: [candidate] })),
    ).toContain("; 1 candidate weighed");
    expect(
      pairingLine(outcome({ decision: "no_candidate", reason: "nothing in the catalogue matches the name" })),
    ).toBe("Still CV-only: no_candidate — nothing in the catalogue matches the name");
  });
});

describe("D144: forgetting one volume's reads", () => {
  it("drops that volume's bodies, and only that volume's", () => {
    // A pairing that lands in a background pass commits after the POST cleared the
    // store, so the page has to name the volume it acted on. The id boundary is the
    // whole risk here: 92966 must not take 929661's body with it.
    const paths = ["/volumes/92966", "/volumes/92966/page", "/volumes/929661", "/pending"];
    for (const path of paths) remember(apiUrl(path), { path }, Date.now(), epochNow());

    forgetVolume(92966);

    expect(isCached(apiUrl("/volumes/92966"))).toBe(false);
    expect(isCached(apiUrl("/volumes/92966/page"))).toBe(false);
    expect(isCached(apiUrl("/volumes/929661"))).toBe(true);
    expect(isCached(apiUrl("/pending"))).toBe(true);
    expect(cachedAt(apiUrl("/pending"))).toBeGreaterThan(0);
  });
});

/**
 * D217: the two pure halves of pairing one issue by hand.
 *
 * The owner fixes CV↔GCD mismatches himself, and the id he has is the one in the address
 * bar of comics.org — so the field accepts the address as well as the number, and the
 * parse is a function of the text, which is why it can be checked with no server at all.
 * The sentence he sees afterwards is the same kind of function: the series and the
 * number, never the id the tables key on.
 */
describe("D217: the id behind a pasted comics.org address", () => {
  it("reads the id out of an issue address, and out of a bare number", () => {
    expect(gcdIssueIdFrom("https://www.comics.org/issue/123456/")).toBe(123456);
    expect(gcdIssueIdFrom("http://comics.org/issue/123456")).toBe(123456);
    expect(gcdIssueIdFrom("  https://www.comics.org/issue/4208/#123  ")).toBe(4208);
    expect(gcdIssueIdFrom("4208")).toBe(4208);
    expect(gcdIssueIdFrom("  4208  ")).toBe(4208);
  });

  it("refuses everything that is not one issue's id", () => {
    expect(gcdIssueIdFrom("")).toBeNull();
    expect(gcdIssueIdFrom("   ")).toBeNull();
    expect(gcdIssueIdFrom("batman")).toBeNull();
    // A series is not an issue, and a half-typed address is not an answer.
    expect(gcdIssueIdFrom("https://www.comics.org/series/4208/")).toBeNull();
    expect(gcdIssueIdFrom("https://www.comics.org/issue/12ab/")).toBeNull();
    expect(gcdIssueIdFrom("https://www.comics.org/issue/")).toBeNull();
    // Ids are positive integers: ComicVine's 0 is a placeholder, and nothing is -5.
    expect(gcdIssueIdFrom("0")).toBeNull();
    expect(gcdIssueIdFrom("-5")).toBeNull();
    expect(gcdIssueIdFrom("4.5")).toBeNull();
  });
});

describe("D217: the sentence an issue pair answers with", () => {
  it("names the series and the number, and no id", () => {
    expect(
      issuePairingLine({
        gcd_series_name: "Detective Comics",
        gcd_issue_number: "618",
      }),
    ).toBe("Paired to Detective Comics #618");
  });

  it("still speaks when the dump carries no number or no name", () => {
    expect(
      issuePairingLine({ gcd_series_name: "Detective Comics", gcd_issue_number: "" }),
    ).toBe("Paired to Detective Comics");
    expect(
      issuePairingLine({ gcd_series_name: "", gcd_issue_number: "618" }),
    ).toBe("Paired to a GCD issue");
  });
});
