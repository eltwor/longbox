"""D72 done-check: volumes the issue crosswalk never reached get paired, candidates first."""

from __future__ import annotations

import csv
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import psycopg
from longbox import character_stats, editions
from longbox.api import volumes as volume_api
from longbox.api.routers.editions import get_edition_contents
from longbox.api.issues import ISSUE_SQL, load_issue_detail
from longbox.api.volume_page import load_volume_page
from longbox.canonical import ensure_cv_issue_rows
from longbox.comicvine.characters import merge_issue_credits
from longbox.matching import pairing, stragglers, volumes
from longbox.matching.normalise import normalise_publisher, series_words

from gcd_pairing_fixture import (
    GCD_PAIRING_ISSUES,
    GCD_PAIRING_ISSUE_ROWS,
    GCD_PAIRING_NAME,
    GCD_PAIRING_PUBLISHER_NAME,
    GCD_PAIRING_SERIES,
    GCD_PAIRING_YEAR,
    seed_gcd_pairing_fixture,
)
from support import BACKEND, ROOT

#: The owner's case: Robin (1991) read through ComicVine, comics.org/series/4207.
ROBIN_VOLUME = 4563
ROBIN_SERIES = 4207
ROBIN_CV_ISSUE = 33743
ROBIN_GCD_ISSUE = 49089
#: Batman 80-Page Giant (1998): one ComicVine issue stored, #2.
BATMAN_GIANT_VOLUME = 11213
BATMAN_GIANT_SERIES = 12151
#: Detective Comics #618-621: the run's 1937 series, not the 2011 restart.
DETECTIVE_VOLUME = 18058
DETECTIVE_SERIES = 87
DETECTIVE_CV_ISSUE = 113077
#: D81: the owner's second Robin read. This volume has no `cv.volume` row at all — the
#: catalogue knows it and the fetch queue never listed it — and its name is not GCD's
#: ("Robin II: The Joker's Wild!" against "Robin II"), so neither name tier can say.
#: Its four issues can: #1-#4, one for one, by number and month.
ROBIN_II_VOLUME = 4564
ROBIN_II_SERIES = 4208
#: A catalogue-only volume whose one plausible series is already another volume's, so
#: the plan holds it and declines it.
TAKEN_VOLUME = 35601

#: The pairs the dry run proposes for the live dump: (cv volume, gcd series, cv issues).
EXPECTED = (
    (ROBIN_VOLUME, ROBIN_SERIES, 5),
    (BATMAN_GIANT_VOLUME, BATMAN_GIANT_SERIES, 1),
    (DETECTIVE_VOLUME, DETECTIVE_SERIES, 4),
    (ROBIN_II_VOLUME, ROBIN_II_SERIES, 4),
)

#: Every volume the plan may hold: the pairs above plus the one it declines.
PLANNED = {volume_id for volume_id, _, _ in EXPECTED} | {TAKEN_VOLUME}


# ---------------------------------------------------------------------------
# The pure half: a volume, a catalogue, and the decision.
# ---------------------------------------------------------------------------


def series(
    series_id: int,
    name: str,
    began: int | None,
    ended: int | None = None,
    collection: bool = False,
) -> volumes.Series:
    return volumes.Series(series_id, name, began, ended, collection, series_words(name))


def catalogue(*items: volumes.Series) -> dict[str, tuple[volumes.Series, ...]]:
    return {"dc": tuple(items)}


def volume(
    name: str = "Robin",
    covers: tuple[str, ...] = ("1991-01-31",),
    start_year: int | None = None,
    publisher: str = "DC Comics",
    numbers: tuple[str, ...] | None = None,
) -> volumes.PlannedVolume:
    digits = numbers or tuple(str(index + 1) for index in range(len(covers)))
    issues = tuple(
        volumes.VolumeIssue(1000 + index, digits[index], cover, None)
        for index, cover in enumerate(covers)
    )
    return volumes.PlannedVolume(1, name, publisher, start_year, issues)


ROBIN = series(ROBIN_SERIES, "Robin", 1991, 1991)
ROBIN_II = series(4208, "Robin II", 1991, 1992)
DETECTIVE = series(DETECTIVE_SERIES, "Detective Comics", 1937, 2011)
DETECTIVE_2011 = series(60830, "Detective Comics", 2011, None)


def test_a_namesake_short_of_the_name_tier_is_the_second_look_not_the_answer() -> None:
    """`Robin II` is a Robin in 1991; the name tier must not offer it."""
    volume_ = volume()
    primary, extended = volumes.candidates(volume_, catalogue(ROBIN, ROBIN_II))
    assert [candidate.series.series_id for candidate in primary] == [ROBIN_SERIES]
    assert primary[0].name_score == 1.0
    assert primary[0].tier == volumes.NAME_TIER
    assert [candidate.series.series_id for candidate in extended] == [4208]
    assert extended[0].tier == volumes.EXTENDED_TIER


def test_the_year_gate_reads_a_long_running_series_by_its_run() -> None:
    """Detective Comics #618-621 have 1990 covers and belong to the 1937 series."""
    volume_ = volume("Detective Comics", ("1990-07-01", "1990-09-01"))
    primary, extended = volumes.candidates(volume_, catalogue(DETECTIVE, DETECTIVE_2011))
    assert [candidate.series.series_id for candidate in primary] == [DETECTIVE_SERIES]
    assert primary[0].year_rule == volumes.YEAR_RUN
    assert extended == ()
    assert volumes.year_gate(volume_, DETECTIVE_2011) is None


def test_a_volume_with_a_start_year_uses_the_shelf_rule_not_its_issues() -> None:
    """An enriched volume is compared the way a shelf volume is: by its start year."""
    volume_ = volume(start_year=1991, covers=("1994-06-01",))
    exact, extended = volumes.candidates(volume_, catalogue(ROBIN))
    assert [candidate.year_rule for candidate in exact] == [volumes.YEAR_START]
    assert extended == ()
    older = series(4300, "Robin", 1985, 1992)
    primary, extended = volumes.candidates(volume_, catalogue(older))
    assert primary == ()
    assert [candidate.year_rule for candidate in extended] == [volumes.YEAR_WINDOW]
    proposal = volumes.propose(volume_, catalogue(older))
    assert proposal.applies
    assert proposal.confidence is not None and proposal.confidence < 0.90


def test_a_publisher_that_differs_is_not_a_candidate() -> None:
    """GCD says DC, ComicVine says DC Comics; a Marvel Robin is another book."""
    volume_ = volume()
    assert volumes.candidates(volume_, {"marvel": (ROBIN,)}) == ((), ())
    assert volumes.year_gate(volume_, ROBIN) == volumes.YEAR_RUN


def test_a_collection_series_is_never_a_candidate() -> None:
    """The shelf holds single issues; a collected edition is not the volume."""
    trade = series(7000, "Robin", 1991, 1991, collection=True)
    assert volumes.candidates(volume(), catalogue(trade)) == ((), ())


def test_two_equally_good_namesakes_are_ambiguous_and_not_applied() -> None:
    """Two 1991 Robins: the dump cannot say which, so the row says so and nothing writes."""
    other = series(4301, "Robin", 1991, 1992)
    proposal = volumes.propose(volume(), catalogue(ROBIN, other))
    assert proposal.decision == volumes.DECISION_AMBIGUOUS
    assert proposal.applies is False
    assert [candidate.series.series_id for candidate in proposal.others] == [
        ROBIN_SERIES,
        4301,
    ]


def test_the_shared_pairing_fixture_stays_unique_on_a_full_catalog() -> None:
    """Real GCD series 77 is present on a full copy; the synthetic series stays alone."""
    real = series(77, "The Comics Magazine (Funny Pages)", 1936, 1936)
    synthetic = series(GCD_PAIRING_SERIES, GCD_PAIRING_NAME, GCD_PAIRING_YEAR)
    buckets: dict[str, list[volumes.Series]] = {}
    for item, publisher in (
        (real, "Comics Magazine Company"),
        (synthetic, GCD_PAIRING_PUBLISHER_NAME),
    ):
        buckets.setdefault(normalise_publisher(publisher), []).append(item)
    full_catalog = {key: tuple(items) for key, items in buckets.items()}
    synthetic_volume = volumes.PlannedVolume(
        993_821,
        GCD_PAIRING_NAME,
        GCD_PAIRING_PUBLISHER_NAME,
        GCD_PAIRING_YEAR,
        tuple(
            volumes.VolumeIssue(issue_id, number, key_date, None)
            for issue_id, number, key_date in GCD_PAIRING_ISSUE_ROWS
        ),
    )
    primary, extended = volumes.candidates(synthetic_volume, full_catalog)
    assert [candidate.series.series_id for candidate in primary] == [
        GCD_PAIRING_SERIES
    ]
    assert extended == ()
    proposal = volumes.propose(synthetic_volume, full_catalog)
    assert proposal.decision == volumes.DECISION_APPLY
    assert proposal.candidate is not None
    assert proposal.candidate.series.series_id == GCD_PAIRING_SERIES


def test_a_series_another_volume_already_owns_is_left_alone() -> None:
    """One series, one ComicVine volume: the second claimant is reported, not written."""
    proposal = volumes.propose(volume(), catalogue(ROBIN), {ROBIN_SERIES})
    assert proposal.decision == volumes.DECISION_SERIES_TAKEN
    assert proposal.applies is False


def test_a_volume_with_no_year_at_all_is_not_guessed() -> None:
    """No start year and no cover dates is nothing to gate on, so nothing is proposed."""
    silent = volumes.PlannedVolume(1, "Robin", "DC Comics", None, ())
    assert volumes.year_gate(silent, ROBIN) is None
    assert volumes.propose(silent, catalogue(ROBIN)).decision == (
        volumes.DECISION_NO_CANDIDATE
    )


def test_issue_pairs_keep_their_number_when_a_store_date_is_a_week_off() -> None:
    """ComicVine's store dates run about a week ahead; that is not a disagreement."""
    issues = (
        volumes.VolumeIssue(1, "1", "1991-01-31", "1990-11-07"),
        volumes.VolumeIssue(2, "2", "1991-02-28", "1990-12-05"),
    )
    rows = (
        volumes.SeriesIssue(11, "1", "1991-01-00", "1990-11-15"),
        volumes.SeriesIssue(12, "2", "1991-02-00", "1990-12-13"),
    )
    pairs = volumes.pair_issues(issues, rows)
    assert [(pair.cv_issue_id, pair.gcd_issue_id) for pair in pairs] == [(1, 11), (2, 12)]
    assert all(pair.cover is True and pair.store is False for pair in pairs)
    candidate = volumes.Candidate(ROBIN, 1.0, volumes.NAME_TIER, volumes.YEAR_RUN)
    assert volumes.confidence_for(candidate, pairs) < 0.95


def test_issue_pairs_refuse_a_number_whose_dates_both_disagree() -> None:
    """A number that matches while both dates contradict it is not the same issue."""
    issues = (volumes.VolumeIssue(1, "7", "1991-01-31", "1990-11-07"),)
    rows = (volumes.SeriesIssue(11, "7", "1995-06-00", "1995-04-04"),)
    assert volumes.pair_issues(issues, rows) == ()


def test_issue_pairs_abstain_on_silent_dates_and_pair_once_each_side() -> None:
    """Two silent dates pair on the number; one GCD issue never serves two ComicVine ones."""
    issues = (
        volumes.VolumeIssue(1, "2", None, None),
        volumes.VolumeIssue(2, "2", None, None),
    )
    rows = (volumes.SeriesIssue(11, "2", None, None),)
    pairs = volumes.pair_issues(issues, rows)
    assert len(pairs) == 1
    assert pairs[0].cover is None and pairs[0].store is None
    assert volumes.pair_issues(issues, ()) == ()


def test_a_volumes_own_issues_are_the_third_tier() -> None:
    """D81: a name GCD rewrote is found by the issues — and by nothing looser."""
    robin_ii_volume = volume(
        name="Robin II: The Joker's Wild!",
        covers=("1991-12-01", "1992-01-01", "1992-01-01", "1992-02-01"),
        start_year=1991,
    )
    held = {ROBIN_II_SERIES: {"1", "2", "3", "4"}}

    found = volumes.issue_tier(robin_ii_volume, [(ROBIN_II, volumes.YEAR_START)], held)
    assert len(found) == 1
    assert found[0].series.series_id == ROBIN_II_SERIES
    assert found[0].tier == volumes.ISSUE_TIER
    assert found[0].year_rule == volumes.YEAR_START
    assert found[0].name_score == 0.4

    # The volume has to be covered completely: three of its four is not the series.
    partial = {ROBIN_II_SERIES: {"1", "2", "3"}}
    assert volumes.issue_tier(robin_ii_volume, [(ROBIN_II, volumes.YEAR_START)], partial) == ()

    # A series with none of the volume's leading word in its name is not a candidate,
    # even when its #1-#4 line up: every series has a #1, and "the" is not a name.
    star_trek = series(4211, "Star Trek - The Modala Imperative", 1991, 1991)
    assert volumes.issue_tier(
        robin_ii_volume, [(star_trek, volumes.YEAR_START)], {4211: {"1", "2", "3", "4"}}
    ) == ()

    # One issue is not a volume, and the loose ten-year window is not this tier.
    single = volume(name="Robin II", covers=("1991-12-01",), start_year=1991)
    assert volumes.issue_tier(single, [(ROBIN_II, volumes.YEAR_START)], held) == ()
    assert volumes.issue_tier(robin_ii_volume, [(ROBIN_II, volumes.YEAR_WINDOW)], held) == ()


# ---------------------------------------------------------------------------
# D82: the gate the runtime pass adds to the matcher's own decision.
# ---------------------------------------------------------------------------


def runtime_volume(
    numbers: tuple[str, ...] = ("1", "2"), name: str = "Robin"
) -> volumes.PlannedVolume:
    """A fetched volume as the runtime pass sees it: issues, and no crosswalk yet."""
    issues = tuple(
        volumes.VolumeIssue(2000 + index, number, "1991-01-31", None)
        for index, number in enumerate(numbers)
    )
    return volumes.PlannedVolume(2, name, "DC Comics", 1991, issues)


def runtime_proposal(
    score: float = 1.0,
    paired: int | None = None,
    decision: str = volumes.DECISION_APPLY,
    candidates: tuple[volumes.Series, ...] = (ROBIN,),
) -> volumes.Proposal:
    """One proposal with the pairs a volume of `numbers=("1", "2")` would have."""
    planned = runtime_volume()
    counted = len(planned.issues) if paired is None else paired
    pairs = tuple(
        volumes.IssuePair(issue.cv_issue_id, 5000 + index, True, None)
        for index, issue in enumerate(planned.issues[:counted])
    )
    if decision != volumes.DECISION_APPLY:
        return volumes.Proposal(planned, decision, others=tuple(
            volumes.Candidate(item, 1.0, volumes.NAME_TIER, volumes.YEAR_START)
            for item in candidates
        ))
    return volumes.Proposal(
        planned,
        decision,
        candidate=volumes.Candidate(ROBIN, score, volumes.NAME_TIER, volumes.YEAR_START),
        pairs=pairs,
        confidence=volumes.confidence_for(
            volumes.Candidate(ROBIN, score, volumes.NAME_TIER, volumes.YEAR_START), pairs
        ),
    )


def test_a_whole_name_with_every_issue_agreeing_is_the_one_runtime_pair() -> None:
    """D82's gate opens on the whole name and nothing less, with every issue behind it."""
    assert pairing.verdict(runtime_proposal(score=1.0)) == pairing.DECISION_AUTO


def test_a_name_short_of_the_whole_name_waits_for_a_person() -> None:
    """0.92 is the extended tier's confidence: someone has to read it before it writes."""
    assert pairing.verdict(runtime_proposal(score=0.92)) == pairing.DECISION_REVIEW


def test_a_candidate_with_an_issue_left_over_waits_for_a_person() -> None:
    """One issue of two unpaired is a volume that is not quite this series."""
    assert pairing.verdict(runtime_proposal(paired=1)) == pairing.DECISION_REVIEW


def test_the_matchers_own_refusals_are_the_runtime_verdict() -> None:
    """Two namesakes, or none, or one already owned: the runtime repeats the word."""
    two = runtime_proposal(decision=volumes.DECISION_AMBIGUOUS)
    assert pairing.verdict(two) == volumes.DECISION_AMBIGUOUS
    nothing = volumes.Proposal(runtime_volume(), volumes.DECISION_NO_CANDIDATE)
    assert pairing.verdict(nothing) == volumes.DECISION_NO_CANDIDATE
    taken = volumes.propose(runtime_volume(), catalogue(ROBIN), {ROBIN_SERIES})
    assert pairing.verdict(taken) == volumes.DECISION_SERIES_TAKEN


# ---------------------------------------------------------------------------
# The live half: the dump's own answer, and the apply inside a rollback.
# ---------------------------------------------------------------------------


def test_the_dry_run_names_robin_and_writes_nothing(conn: psycopg.Connection) -> None:
    """The candidates file is the review: no crosswalk row, no log row, no canonical row."""
    proposals = volumes.build_plan(conn)
    planned = {proposal.volume.cv_volume_id: proposal for proposal in proposals}
    # The plan is every fetched, unpaired ComicVine-only volume, so it grows when the
    # owner refreshes one — volume 3436 joined it on 2026-11-27. What must never happen
    # is a *paired* volume appearing here, so that is what this pins.
    unnamed = set(planned) - PLANNED
    assert all(crosswalk_row(conn, volume) is None for volume in unnamed), (
        f"the plan holds a paired volume nobody expected: {sorted(unnamed)}"
    )

    robin = planned.get(ROBIN_VOLUME)
    if robin is None:
        # Already applied: the pair is in the crosswalk and the issues after it. The
        # method is the table's own word for a whole-name match (`volumes.method_for`),
        # not the tier's name — the tier stays in `notes`.
        row = crosswalk_row(conn, ROBIN_VOLUME)
        assert row == (ROBIN_SERIES, "exact")
        assert paired_issue_count(conn, ROBIN_VOLUME, ROBIN_SERIES) == 5
    else:
        assert robin.decision == volumes.DECISION_APPLY
        assert robin.candidate is not None
        assert robin.candidate.series.series_id == ROBIN_SERIES
        assert robin.candidate.year_rule == volumes.YEAR_RUN
        assert len(robin.pairs) == 5, "Robin's five issues no longer corroborate"
        assert robin.confidence is not None and robin.confidence >= 0.90
        # The run is read-only: nothing it just decided is in the tables yet.
        assert crosswalk_row(conn, ROBIN_VOLUME) is None

    # D81: the volume the catalogue knew and the queue never listed. Its name misses
    # both tiers, so it is found by its four issues, one for one against the series'.
    second = planned.get(ROBIN_II_VOLUME)
    if second is None:
        row = crosswalk_row(conn, ROBIN_II_VOLUME)
        assert row == (ROBIN_II_SERIES, "fuzzy")
        assert paired_issue_count(conn, ROBIN_II_VOLUME, ROBIN_II_SERIES) == 4
    else:
        assert second.decision == volumes.DECISION_APPLY
        assert second.candidate is not None
        assert second.candidate.series.series_id == ROBIN_II_SERIES
        assert second.candidate.tier == volumes.ISSUE_TIER
        assert second.candidate.year_rule == volumes.YEAR_START
        assert len(second.pairs) == 4, "Robin II's four issues no longer corroborate"
        assert crosswalk_row(conn, ROBIN_II_VOLUME) is None

    # The volume whose series belongs to somebody else is planned and declined, which
    # is the file saying so rather than the run silently skipping it.
    if TAKEN_VOLUME in planned:
        assert planned[TAKEN_VOLUME].decision == volumes.DECISION_SERIES_TAKEN

    log_mark = request_log_mark(conn)
    volumes.build_plan(conn)
    spent = spent_since(conn, log_mark)
    assert not spent, f"matching spent ComicVine budget: {spent}"


def test_the_cli_default_writes_the_candidates_file_and_nothing_else(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    """`python -m longbox.matching.volumes` is the review run, not the write run."""
    target = tmp_path / "volume-candidates.csv"
    before = mutation_counts(conn)
    binary = sys.executable
    assert binary
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
    result = subprocess.run(
        [binary, "-m", "longbox.matching.volumes", "--csv", str(target)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert '"planned"' in result.stdout

    with target.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        columns = reader.fieldnames or []
    assert set(columns) == set(volumes.COLUMNS)
    # The file is the whole answer: one row per planned volume, and a volume the
    # crosswalk already pairs is not planned. After D72's apply that is no rows at all,
    # so the header is the only thing to read here.
    planned = int(re.search(r'"planned": (\d+)', result.stdout).group(1))
    assert len(rows) == planned, "the candidates file and the run disagree on the plan"
    if crosswalk_row(conn, ROBIN_VOLUME) is None:
        robin = [row for row in rows if row["cv_volume_id"] == str(ROBIN_VOLUME)]
        assert robin, "Robin is unpaired and not in the candidates file"
        assert all(row["gcd_series_id"] != "" for row in robin)
    assert mutation_counts(conn) == before, "the review run wrote to the crosswalk"


def test_the_plan_is_narrowed_to_the_volumes_a_review_named(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    """D117: `--only` is how two approved rows of the file get applied, and no others."""
    everything = volumes.plan_volumes(conn)
    named = [volume.cv_volume_id for volume in everything]
    if named:
        first = named[0]
        assert [volume.cv_volume_id for volume in volumes.plan_volumes(conn, only=first)] == [
            first
        ], "an id narrowed the plan to something else"
        pair = named[:2] if len(named) > 1 else named
        assert [
            volume.cv_volume_id for volume in volumes.plan_volumes(conn, only=pair)
        ] == pair, "a list of ids did not narrow to that list"
    # A paired volume is not planned however it is named: `only` narrows, it does not
    # re-open a decision that has already been written.
    if crosswalk_row(conn, ROBIN_VOLUME) is not None:
        assert volumes.plan_volumes(conn, only=ROBIN_VOLUME) == []

    target = tmp_path / "volume-candidates.csv"
    before = mutation_counts(conn)
    binary = sys.executable
    assert binary
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND), env.get("PYTHONPATH", "")])
    only = str(named[0]) if named else str(ROBIN_VOLUME)
    result = subprocess.run(
        [binary, "-m", "longbox.matching.volumes", "--csv", str(target), "--only", only],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    planned = int(re.search(r'"planned": (\d+)', result.stdout).group(1))
    assert planned == (1 if named else 0), result.stdout
    with target.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert {row["cv_volume_id"] for row in rows} <= {only}, (
        "the file holds a volume the review did not name"
    )
    assert mutation_counts(conn) == before, "the narrowed review run wrote to the crosswalk"


def test_the_apply_writes_the_pairs_projects_them_and_rolls_back(
    conn: psycopg.Connection,
) -> None:
    """The done-check's writes, proved inside a transaction then discarded."""
    before = mutation_counts(conn)
    log_mark = request_log_mark(conn)
    proposals = volumes.build_plan(conn)
    writing = [proposal for proposal in proposals if proposal.applies]

    try:
        if writing:
            report = volumes.apply(conn, proposals)
            assert report["volumes"] == len(writing)
            assert report["issues"] == sum(len(item.pairs) for item in writing)
        for volume_id, series_id, cv_issues in EXPECTED:
            paired = crosswalk_row(conn, volume_id)
            assert paired is not None and paired[0] == series_id, (
                f"volume {volume_id} is not paired with series {series_id}"
            )
            assert paired_issue_count(conn, volume_id, series_id) == cv_issues, (
                f"volume {volume_id} did not crosswalk all of its issues"
            )
            series_row = canonical_series_row(conn, volume_id)
            assert series_row[1] == series_id, (
                f"volume {volume_id}'s canonical series does not name series {series_id}"
            )
            assert unlinked_issues(conn, volume_id) == 0, (
                f"volume {volume_id} still has issues with no series"
            )
        # History's group key stops being the negative ComicVine volume.
        # D23's rule picks the kind: an owned book holding the issue wins, and Robin's
        # issues now sit in the owned "Robin: Tim Drake Compendium" after the driver's
        # projection run of 2026-11-26. Either answer proves what this milestone
        # changed — the read is no longer keyed by the negative ComicVine volume.
        kind, group_id = read_group(conn, ROBIN_CV_ISSUE)
        assert group_id > 0, "Robin's read is still an unlisted volume"
        assert kind in {"volume", "edition"}, f"unexpected group kind {kind!r}"
        if kind == "volume":
            assert group_id == canonical_series_row(conn, ROBIN_VOLUME)[0]
        # D71's payload: the CV-only issue now names the series it was published in.
        payload = issue_payload(conn, DETECTIVE_CV_ISSUE)
        assert payload["cv_volume_id"] == DETECTIVE_VOLUME
        assert payload["canonical_series_id"] == canonical_series_row(conn, DETECTIVE_VOLUME)[0]
        assert payload["series_name"] == "Detective Comics"
        if writing:
            drift = character_stats.drift(conn)
            assert drift.total == 0 and drift.persona_missing == 0, (
                "the rebuild left the table adrift: "
                f"{drift.missing} missing, {drift.extra} extra, {drift.changed} changed"
            )
    finally:
        conn.rollback()

    assert mutation_counts(conn) == before, "the rolled-back apply leaked a row"
    spent = spent_since(conn, log_mark)
    assert not spent, f"matching spent ComicVine budget: {spent}"


# ---------------------------------------------------------------------------
# D82: the pass that runs after a fetch, on a volume this file makes for itself.
# ---------------------------------------------------------------------------

#: A fixture volume no real fetch will ever touch, paired for one good reason: the
#: shared synthetic GCD fixture's name and publisher constants, 1936, #3-#5. The name
#: is the whole name, the year is the series' first, and the three issues pair by
#: number and month — exactly the gate, and the smallest case that opens it.
FIXTURE_AUTO_VOLUME = 993821
FIXTURE_AUTO_SERIES = GCD_PAIRING_SERIES
FIXTURE_AUTO_NAME = GCD_PAIRING_NAME
FIXTURE_AUTO_PUBLISHER = GCD_PAIRING_PUBLISHER_NAME
FIXTURE_AUTO_YEAR = GCD_PAIRING_YEAR
FIXTURE_AUTO_ISSUES = (
    (993821001, "3", "1936-07-00"),
    (993821002, "4", "1936-08-00"),
    (993821003, "5", "1936-09-00"),
)
#: T32: the synthetic GCD families standing in for the real rows the slim copy
#: excludes. Each family is one publisher, its same-named series and their issues,
#: replicating shapes read-only from the full dump (data/gcd/2026-12-01.db): five
#: 1994-1995 namesakes with two issues #1/#2 each and their original distinct key
#: dates, three 1906 namesakes with one unnumbered issue each, and the 1975/2005
#: primary/sibling pair. Every id is far above any real GCD row and every name is
#: collision-free across the whole dump; the seed fails closed before it writes if
#: any proposed row, reference or name already exists, and it never commits — the
#: calling test's existing conn.rollback() discards all of it.
class GcdFamily(NamedTuple):
    """One synthetic GCD family: a publisher, same-named series, and their issues."""

    publisher_id: int
    publisher_name: str
    series_name: str
    #: (series_id, year_began, year_ended) per series.
    series: tuple[tuple[int, int | None, int | None], ...]
    #: (issue_id, series_id, number, key_date) per issue.
    issues: tuple[tuple[int, int, str, str | None], ...]


def _gcd_family_absence_queries(
    family: GcdFamily,
) -> tuple[tuple[str, str, tuple[object, ...]], ...]:
    series_ids = [series_id for series_id, _, _ in family.series]
    issue_ids = [issue_id for issue_id, _, _, _ in family.issues]
    return (
        (
            "gcd.gcd_publisher row or name",
            "select count(*) from gcd.gcd_publisher where id = %s or name = %s",
            (family.publisher_id, family.publisher_name),
        ),
        (
            "gcd.gcd_series row, publisher reference or name",
            "select count(*) from gcd.gcd_series"
            " where id = any(%s) or publisher_id = %s or name = %s",
            (series_ids, family.publisher_id, family.series_name),
        ),
        (
            "gcd.gcd_issue row or series reference",
            "select count(*) from gcd.gcd_issue"
            " where id = any(%s) or series_id = any(%s) or variant_of_id = any(%s)",
            (issue_ids, series_ids, issue_ids),
        ),
        (
            "gcd.gcd_reprint reference",
            "select count(*) from gcd.gcd_reprint"
            " where origin_issue_id = any(%s) or target_issue_id = any(%s)",
            (issue_ids, issue_ids),
        ),
        (
            "issue_crosswalk reference",
            "select count(*) from issue_crosswalk where gcd_issue_id = any(%s)",
            (issue_ids,),
        ),
        (
            "volume_crosswalk reference",
            "select count(*) from volume_crosswalk where gcd_series_id = any(%s)",
            (series_ids,),
        ),
        (
            "canonical_series reference",
            "select count(*) from canonical_series where gcd_series_id = any(%s)",
            (series_ids,),
        ),
        (
            "canonical_issue reference",
            "select count(*) from canonical_issue where gcd_issue_id = any(%s)",
            (issue_ids,),
        ),
        (
            "canonical_edition reference",
            "select count(*) from canonical_edition where gcd_issue_id = any(%s)",
            (issue_ids,),
        ),
        (
            "character_issue reference",
            "select count(*) from character_issue where gcd_issue_id = any(%s)",
            (issue_ids,),
        ),
        (
            "creator_issue reference",
            "select count(*) from creator_issue where gcd_issue_id = any(%s)",
            (issue_ids,),
        ),
    )


def assert_gcd_family_absent(conn: psycopg.Connection, family: GcdFamily) -> None:
    """Fail closed unless every proposed synthetic row, reference and name is absent."""
    with conn.cursor() as cur:
        for label, sql, params in _gcd_family_absence_queries(family):
            cur.execute(sql, params)
            if cur.fetchone()[0]:
                raise AssertionError(f"GCD family collision: {label} already exists")


def seed_gcd_family(conn: psycopg.Connection, family: GcdFamily) -> None:
    """Seed one synthetic GCD family inside the caller's transaction.

    Modeled on tests/gcd_pairing_fixture.py: fail closed on any collision, and never
    commit — the calling test's existing ``conn.rollback()`` discards the seed and
    everything a successful pairing, projection or recount wrote on top of it.
    """
    assert_gcd_family_absent(conn, family)
    with conn.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_publisher (id, name) values (%s, %s)",
            (family.publisher_id, family.publisher_name),
        )
        cur.executemany(
            "insert into gcd.gcd_series"
            " (id, name, publisher_id, year_began, year_ended, is_current)"
            " values (%s, %s, %s, %s, %s, 0)",
            [
                (series_id, family.series_name, family.publisher_id, began, ended)
                for series_id, began, ended in family.series
            ],
        )
        cur.executemany(
            "insert into gcd.gcd_issue (id, series_id, number, key_date)"
            " values (%s, %s, %s, %s)",
            [tuple(issue) for issue in family.issues],
        )


#: The ambiguous family: five same-named 1994-1995 series — the dump cannot say which
#: is the volume, so nothing may be written and all five are recorded. Each series
#: holds two issues #1/#2 with the real models' original distinct key dates.
FIXTURE_AMBIGUOUS_VOLUME = 993822
FIXTURE_AMBIGUOUS_SERIES = (993920011, 993920012, 993920013, 993920014, 993920015)
FIXTURE_AMBIGUOUS_GCD = GcdFamily(
    publisher_id=993920001,
    publisher_name="Longbox Synthetic Ambiguous Publisher",
    series_name="Longbox Synthetic Ambiguous Magazine",
    series=tuple((series_id, 1994, 1995) for series_id in FIXTURE_AMBIGUOUS_SERIES),
    issues=(
        (993920101, 993920011, "1", "1994-00-00"),
        (993920102, 993920011, "2", "1995-01-00"),
        (993920103, 993920012, "1", "1994-00-00"),
        (993920104, 993920012, "2", "1995-00-00"),
        (993920105, 993920013, "1", "1994-00-00"),
        (993920106, 993920013, "2", "1995-00-00"),
        (993920107, 993920014, "1", "1994-03-00"),
        (993920108, 993920014, "2", "1995-05-00"),
        (993920109, 993920015, "1", "1994-01-00"),
        (993920110, 993920015, "2", "1995-01-00"),
    ),
)
FIXTURE_AMBIGUOUS_NAME = FIXTURE_AMBIGUOUS_GCD.series_name
FIXTURE_AMBIGUOUS_PUBLISHER = FIXTURE_AMBIGUOUS_GCD.publisher_name
FIXTURE_AMBIGUOUS_YEAR = 1994
FIXTURE_AMBIGUOUS_ISSUES = ((993822001, "1", "1994-03-00"),)
#: D127: three same-named 1906 series, so the matcher has three equal candidates and
#: no rule to choose between them — cv 25959's shape, built from the dump's own data.
#: Each of the three has exactly one unnumbered issue, and the volume's own issue
#: carries the middle series' number, so a pick of it pairs 1/1 while a pick of
#: either namesake pairs 0/1: the count the modal prints is the count the write
#: produces.
FIXTURE_PICK_VOLUME = 993823
FIXTURE_PICK_SERIES = (993921011, 993921012, 993921013)
FIXTURE_PICK_SERIES_ID = 993921012
FIXTURE_PICK_GCD = GcdFamily(
    publisher_id=993921001,
    publisher_name="Longbox Synthetic Pick Publisher",
    series_name="Longbox Synthetic Pick Magazine",
    series=tuple((series_id, 1906, 1906) for series_id in FIXTURE_PICK_SERIES),
    issues=(
        (993921101, 993921011, "[nn - Nox'Em All Shoes]", "1906-00-00"),
        (
            993921102,
            993921012,
            '[nn - T. Hersom / "Best" Soap and Italian Sapone]',
            "1906-00-00",
        ),
        (993921103, 993921013, "[nn - Emerson Piano]", "1906-00-00"),
    ),
)
FIXTURE_PICK_NAME = FIXTURE_PICK_GCD.series_name
FIXTURE_PICK_PUBLISHER = FIXTURE_PICK_GCD.publisher_name
FIXTURE_PICK_YEAR = 1906
FIXTURE_PICK_ISSUES = (
    (993823001, '[nn - T. Hersom / "Best" Soap and Italian Sapone]', "1906-00-00"),
)


def build_fixture_volume(
    conn: psycopg.Connection,
    cv_volume_id: int,
    name: str,
    publisher: str,
    start_year: int,
    issues: tuple[tuple[int, str, str], ...],
) -> None:
    """A catalogue volume and its fetched issues, made inside the caller's transaction."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into cv.catalog_volume "
            "(cv_volume_id, name, publisher_name, start_year) values (%s, %s, %s, %s)",
            (cv_volume_id, name, publisher, start_year),
        )
        for cv_issue_id, number, cover_date in issues:
            cur.execute(
                "insert into cv.issue "
                "(cv_issue_id, cv_volume_id, issue_number, cover_date) "
                "values (%s, %s, %s, %s)",
                (cv_issue_id, cv_volume_id, number, cover_date),
            )


def canonical_ids(conn: psycopg.Connection, cv_volume_id: int) -> dict[int, int | None]:
    """Each of the volume's ComicVine issues, and the canonical id the page links."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select i.cv_issue_id, ci.id
            from cv.issue i
            left join canonical_issue ci on ci.cv_issue_id = i.cv_issue_id
            where i.cv_volume_id = %s
            """,
            (cv_volume_id,),
        )
        return {
            int(row[0]): (int(row[1]) if row[1] is not None else None)
            for row in cur.fetchall()
        }


def issue_crosswalk_count(conn: psycopg.Connection, cv_volume_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            select count(*)
            from cv.issue i
            join issue_crosswalk ic on ic.cv_issue_id = i.cv_issue_id
            where i.cv_volume_id = %s and ic.orphaned_at is null
            """,
            (cv_volume_id,),
        )
        return cur.fetchone()[0]


def test_the_runtime_pass_pairs_a_whole_name_and_links_every_issue(
    conn: psycopg.Connection,
) -> None:
    """D82's done-check, without the commit: the fetch's own follow-up, on a volume."""
    log_mark = request_log_mark(conn)
    try:
        seed_gcd_pairing_fixture(conn)
        build_fixture_volume(
            conn,
            FIXTURE_AUTO_VOLUME,
            FIXTURE_AUTO_NAME,
            FIXTURE_AUTO_PUBLISHER,
            FIXTURE_AUTO_YEAR,
            FIXTURE_AUTO_ISSUES,
        )
        # Before the pass: the fetch stored the issues and left them un-canonical,
        # which is the state that drew dead cards.
        assert canonical_ids(conn, FIXTURE_AUTO_VOLUME) == {
            issue: None for issue, _, _ in FIXTURE_AUTO_ISSUES
        }

        result = pairing.pair_after_fetch(conn, FIXTURE_AUTO_VOLUME)

        assert result.decision == pairing.DECISION_AUTO
        assert result.paired is True
        assert crosswalk_row(conn, FIXTURE_AUTO_VOLUME) == (
            FIXTURE_AUTO_SERIES,
            "exact",
        )
        assert (
            paired_issue_count(conn, FIXTURE_AUTO_VOLUME, FIXTURE_AUTO_SERIES)
            == len(FIXTURE_AUTO_ISSUES)
        )
        assert unlinked_issues(conn, FIXTURE_AUTO_VOLUME) == 0, "an issue kept no series"
        assert all(
            canonical_id is not None
            for canonical_id in canonical_ids(conn, FIXTURE_AUTO_VOLUME).values()
        )

        page = load_volume_page(conn, FIXTURE_AUTO_VOLUME)
        assert page is not None
        # The page's own payload: every issue carries the id the card links to, and
        # the pairing block says what happened.
        assert all(issue.canonical_issue_id is not None for issue in page.issues)
        assert page.pairing is not None
        assert page.pairing.decision == pairing.DECISION_AUTO
        assert page.pairing.paired is True

        # Idempotent, and it never re-pairs: the second pass writes no crosswalk row.
        again = pairing.pair_after_fetch(conn, FIXTURE_AUTO_VOLUME)
        assert again.decision == pairing.DECISION_PAIRED
        assert again.candidates == ()
        assert crosswalk_row(conn, FIXTURE_AUTO_VOLUME) == (
            FIXTURE_AUTO_SERIES,
            "exact",
        )
    finally:
        conn.rollback()

    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from volume_pairing where cv_volume_id = %s",
            (FIXTURE_AUTO_VOLUME,),
        )
        assert cur.fetchone()[0] == 0, "the rolled-back pairing left its record"
        cur.execute(
            "select count(*) from cv.catalog_volume where cv_volume_id = %s",
            (FIXTURE_AUTO_VOLUME,),
        )
        assert cur.fetchone()[0] == 0, "the rolled-back fixture volume is still there"
    spent = spent_since(conn, log_mark)
    assert not spent, f"pairing spent ComicVine budget: {spent}"


def test_an_ambiguous_volume_stays_unpaired_and_lists_its_candidates(
    conn: psycopg.Connection,
) -> None:
    """Five same-named 1994 namesakes: the page says so instead of guessing."""
    log_mark = request_log_mark(conn)
    try:
        seed_gcd_family(conn, FIXTURE_AMBIGUOUS_GCD)
        build_fixture_volume(
            conn,
            FIXTURE_AMBIGUOUS_VOLUME,
            FIXTURE_AMBIGUOUS_NAME,
            FIXTURE_AMBIGUOUS_PUBLISHER,
            FIXTURE_AMBIGUOUS_YEAR,
            FIXTURE_AMBIGUOUS_ISSUES,
        )

        result = pairing.pair_after_fetch(conn, FIXTURE_AMBIGUOUS_VOLUME)

        assert result.decision == volumes.DECISION_AMBIGUOUS
        assert result.paired is False
        assert crosswalk_row(conn, FIXTURE_AMBIGUOUS_VOLUME) is None
        assert issue_crosswalk_count(conn, FIXTURE_AMBIGUOUS_VOLUME) == 0
        assert {candidate["gcd_series_id"] for candidate in result.candidates} == set(
            FIXTURE_AMBIGUOUS_SERIES
        )
        # The read half of the claim: an unpaired issue is still openable.
        assert all(
            canonical_id is not None
            for canonical_id in canonical_ids(conn, FIXTURE_AMBIGUOUS_VOLUME).values()
        )
        page = load_volume_page(conn, FIXTURE_AMBIGUOUS_VOLUME)
        assert page is not None and page.pairing is not None
        assert page.pairing.decision == volumes.DECISION_AMBIGUOUS
        assert len(page.pairing.candidates) == len(FIXTURE_AMBIGUOUS_SERIES)
        assert pairing.read(conn, FIXTURE_AMBIGUOUS_VOLUME) == result
    finally:
        conn.rollback()

    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from volume_pairing where cv_volume_id = %s",
            (FIXTURE_AMBIGUOUS_VOLUME,),
        )
        assert cur.fetchone()[0] == 0
    spent = spent_since(conn, log_mark)
    assert not spent, f"pairing spent ComicVine budget: {spent}"


# ---------------------------------------------------------------------------
# D127: the owner's pick, from the page.
# ---------------------------------------------------------------------------


def test_an_ambiguous_volume_is_answered_on_the_page_and_a_pick_writes_it(
    conn: psycopg.Connection,
) -> None:
    """D127's done-check: three candidates read, one chosen, and the pair written."""
    log_mark = request_log_mark(conn)
    try:
        seed_gcd_family(conn, FIXTURE_PICK_GCD)
        build_fixture_volume(
            conn,
            FIXTURE_PICK_VOLUME,
            FIXTURE_PICK_NAME,
            FIXTURE_PICK_PUBLISHER,
            FIXTURE_PICK_YEAR,
            FIXTURE_PICK_ISSUES,
        )

        # A fetch decided nothing, and said why — all three namesakes are recorded.
        verdict = pairing.pair_after_fetch(conn, FIXTURE_PICK_VOLUME)
        assert verdict.decision == volumes.DECISION_AMBIGUOUS
        assert verdict.paired is False
        assert crosswalk_row(conn, FIXTURE_PICK_VOLUME) is None

        # The read route: the same verdict, with each candidate legible.
        choices = volume_api.volume_pairing(conn, FIXTURE_PICK_VOLUME)
        assert choices is not None
        assert choices.decision == volumes.DECISION_AMBIGUOUS
        assert choices.paired is False
        assert choices.gcd_series_id is None
        assert choices.checked_at is not None, "a recorded verdict with no timestamp"
        assert {candidate.gcd_series_id for candidate in choices.candidates} == set(
            FIXTURE_PICK_SERIES
        )
        by_id = {candidate.gcd_series_id: candidate for candidate in choices.candidates}
        assert {candidate.name for candidate in choices.candidates} == {FIXTURE_PICK_NAME}
        assert all(candidate.name_score == 1.0 for candidate in choices.candidates)
        assert all(candidate.year_began == FIXTURE_PICK_YEAR for candidate in choices.candidates)
        assert all(candidate.series_issues == 1 for candidate in choices.candidates)
        # The number that decides it: one of the three namesakes holds this volume's
        # issue, the other two hold issues with different numbers.
        assert by_id[FIXTURE_PICK_SERIES_ID].pair_issues == 1
        assert sum(candidate.pair_issues for candidate in choices.candidates) == 1

        # The button without a pick is still the old behaviour: ambiguous, nothing
        # written. This is the state the owner was stuck in.
        blind = volume_api.pair_with_gcd(conn, FIXTURE_PICK_VOLUME)
        assert blind is not None
        assert blind.paired is False
        assert blind.decision == volumes.DECISION_AMBIGUOUS
        assert blind.issues_crosswalked == 0
        assert blind.gcd_series_id is None
        assert crosswalk_row(conn, FIXTURE_PICK_VOLUME) is None
        # A series that does not exist is refused rather than written: `None` at this
        # layer, a 404 at the route.
        assert (
            volume_api.pair_with_gcd(conn, FIXTURE_PICK_VOLUME, 993_823_998) is None
        )

        # The pick: the owner's answer, written by the reviewed-apply code.
        picked = volume_api.pair_with_gcd(
            conn, FIXTURE_PICK_VOLUME, FIXTURE_PICK_SERIES_ID
        )
        assert picked is not None
        assert picked.paired is True
        assert picked.volume_paired is True
        assert picked.gcd_series_id == FIXTURE_PICK_SERIES_ID
        assert picked.decision == volumes.MANUAL_METHOD
        assert picked.issues_crosswalked == len(FIXTURE_PICK_ISSUES)
        assert crosswalk_row(conn, FIXTURE_PICK_VOLUME) == (
            FIXTURE_PICK_SERIES_ID,
            volumes.MANUAL_METHOD,
        )
        assert issue_crosswalk_count(conn, FIXTURE_PICK_VOLUME) == len(
            FIXTURE_PICK_ISSUES
        )
        # The canonical rows the page links: the cv-only issue now carries the GCD
        # identity the pick gave it.
        assert all(
            canonical_id is not None
            for canonical_id in canonical_ids(conn, FIXTURE_PICK_VOLUME).values()
        )
        with conn.cursor() as cur:
            cur.execute(
                "select gcd_issue_id from canonical_issue where cv_issue_id = %s",
                (FIXTURE_PICK_ISSUES[0][0],),
            )
            assert cur.fetchone()[0] is not None, "the pick left a cv-only issue"

        # The record now says a person decided, and the base payload agrees.
        after = volume_api.volume_pairing(conn, FIXTURE_PICK_VOLUME)
        assert after is not None
        assert after.paired is True
        assert after.decision == volumes.MANUAL_METHOD
        assert after.gcd_series_id == FIXTURE_PICK_SERIES_ID
        page = volume_api.load_volume(conn, FIXTURE_PICK_VOLUME)
        assert page is not None and page.paired is True

        # A second pick writes nothing: the crosswalk row is D121's idempotence.
        again = volume_api.pair_with_gcd(
            conn, FIXTURE_PICK_VOLUME, FIXTURE_PICK_SERIES[0]
        )
        assert again is not None
        assert again.already_paired is True
        assert again.issues_crosswalked == 0
        assert again.gcd_series_id == FIXTURE_PICK_SERIES_ID, "a second pick moved the pair"

        # No volume is `None` at both layers, which the routes turn into 404s.
        assert volume_api.volume_pairing(conn, 993_823_999) is None
        assert volume_api.pair_with_gcd(conn, 993_823_999) is None
    finally:
        conn.rollback()

    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from volume_crosswalk where cv_volume_id = %s",
            (FIXTURE_PICK_VOLUME,),
        )
        assert cur.fetchone()[0] == 0, "the rolled-back pick survived"
        cur.execute(
            "select count(*) from volume_pairing where cv_volume_id = %s",
            (FIXTURE_PICK_VOLUME,),
        )
        assert cur.fetchone()[0] == 0
    spent = spent_since(conn, log_mark)
    assert not spent, f"a pairing pick spent ComicVine budget: {spent}"


# ---------------------------------------------------------------------------
# Reading the state these tests describe.
# ---------------------------------------------------------------------------


def mutation_counts(conn: psycopg.Connection) -> tuple[int, int]:
    """The two tables a matching run writes, and nothing else."""
    with conn.cursor() as cur:
        cur.execute("select count(*) from volume_crosswalk")
        volumes_written = cur.fetchone()[0]
        cur.execute("select count(*) from issue_crosswalk")
        issues_written = cur.fetchone()[0]
    return volumes_written, issues_written


#: The endpoint shapes matching, pairing or the editions rebuild would leave behind if
#: they went to the API: one volume's detail, one issue's page, a cover or character
#: lookup, a search. The catalogue crawl (`volumes/?field_list=…`) is deliberately
#: absent — it is a Discovery pass's shape, nothing here can start one, and the owner
#: runs those against this database while these tests run.
WATCHED_ENDPOINTS = ("volume/4050-", "issue/4000-", "search/?", "character/4050-")


def request_log_mark(conn: psycopg.Connection) -> int:
    """The newest log id, so a check names the rows it looks at."""
    with conn.cursor() as cur:
        cur.execute("select coalesce(max(id), 0) from cv.request_log")
        return cur.fetchone()[0]


def spent_since(conn: psycopg.Connection, mark: int) -> list[str]:
    """The endpoints logged after `mark` that a call in this file could have caused."""
    with conn.cursor() as cur:
        cur.execute(
            "select endpoint from cv.request_log where id > %s order by id", (mark,)
        )
        endpoints = [row[0] for row in cur.fetchall()]
    return [
        endpoint
        for endpoint in endpoints
        if any(watched in endpoint for watched in WATCHED_ENDPOINTS)
    ]


def crosswalk_row(conn: psycopg.Connection, volume_id: int) -> tuple[int, str] | None:
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_series_id, method from volume_crosswalk "
            "where cv_volume_id = %s and orphaned_at is null "
            "order by created_at desc limit 1",
            (volume_id,),
        )
        row = cur.fetchone()
    return (int(row[0]), row[1]) if row else None


def paired_issue_count(
    conn: psycopg.Connection, volume_id: int, series_id: int
) -> int:
    """How many of the volume's ComicVine issues now point at that series' issues."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select count(distinct ic.cv_issue_id)
            from cv.issue i
            join issue_crosswalk ic on ic.cv_issue_id = i.cv_issue_id
            join gcd.gcd_issue gi on gi.id = ic.gcd_issue_id
            where i.cv_volume_id = %s and gi.series_id = %s and ic.orphaned_at is null
            """,
            (volume_id, series_id),
        )
        return cur.fetchone()[0]


def canonical_series_row(
    conn: psycopg.Connection, volume_id: int
) -> tuple[int, int | None]:
    """The volume's canonical series: its own id, and the GCD series it names."""
    with conn.cursor() as cur:
        cur.execute(
            "select id, gcd_series_id from canonical_series where cv_volume_id = %s",
            (volume_id,),
        )
        row = cur.fetchone()
    assert row is not None, f"volume {volume_id} has no canonical series"
    return int(row[0]), (int(row[1]) if row[1] is not None else None)


def unlinked_issues(conn: psycopg.Connection, volume_id: int) -> int:
    """The volume's canonical issues that still have no series: D72's whole point."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select count(*)
            from cv.issue i
            join canonical_issue ci on ci.cv_issue_id = i.cv_issue_id
            where i.cv_volume_id = %s and ci.canonical_series_id is null
            """,
            (volume_id,),
        )
        return cur.fetchone()[0]


def read_group(conn: psycopg.Connection, cv_issue_id: int) -> tuple[str, int]:
    with conn.cursor() as cur:
        cur.execute(
            "select g.group_kind, g.group_id from v_read_group g "
            "join canonical_issue ci on ci.id = g.canonical_issue_id "
            "where ci.cv_issue_id = %s",
            (cv_issue_id,),
        )
        row = cur.fetchone()
    assert row is not None, f"issue {cv_issue_id} has no read group"
    return row[0], int(row[1])


def issue_payload(conn: psycopg.Connection, cv_issue_id: int) -> dict[str, object]:
    """The issue page's own projection, read straight out of `ISSUE_SQL`."""
    with conn.cursor() as cur:
        cur.execute(ISSUE_SQL, (issue_id_for(conn, cv_issue_id),))
        row = cur.fetchone()
    assert row is not None
    return {
        "canonical_issue_id": row[0],
        "canonical_series_id": row[1],
        "series_name": row[2],
        "cv_volume_id": row[9],
    }


def issue_id_for(conn: psycopg.Connection, cv_issue_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "select id from canonical_issue where cv_issue_id = %s", (cv_issue_id,)
        )
        row = cur.fetchone()
    assert row is not None, f"cv issue {cv_issue_id} is not canonical"
    return row[0]


# ---------------------------------------------------------------------------
# D86: the pairing write also re-derives the books that reprint what it paired.
# ---------------------------------------------------------------------------

#: The three synthetic GCD issues the fixture volume pairs to: series #3, #4, #5.
FIXTURE_AUTO_GCD_ISSUES = GCD_PAIRING_ISSUES
#: A collected edition of this file's own, reprinting exactly those three — the
#: 4564/1880 shape without touching a live edition or a live reprint row.
FIXTURE_EDITION_SERIES = 993_900_001
FIXTURE_EDITION_ISSUE = 993_900_011
FIXTURE_EDITION_NAME = "Synthetic Reprint Omnibus"
FIXTURE_REPRINT_IDS = (993_900_101, 993_900_102, 993_900_103)


def build_fixture_edition(conn: psycopg.Connection) -> None:
    """An edition that reprints the fixture volume's issues, made in the caller's transaction."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_series (id, name, publisher_id, language_id, year_began)"
            " values (%s, %s, 1, 25, 2024)",
            (FIXTURE_EDITION_SERIES, FIXTURE_EDITION_NAME),
        )
        cur.execute(
            "insert into gcd.gcd_issue (id, series_id, number, key_date, page_count)"
            " values (%s, %s, '1', '2024-01-00', 200)",
            (FIXTURE_EDITION_ISSUE, FIXTURE_EDITION_SERIES),
        )
        cur.executemany(
            "insert into gcd.gcd_reprint (id, origin_issue_id, target_issue_id)"
            " values (%s, %s, %s)",
            [
                (reprint_id, origin, FIXTURE_EDITION_ISSUE)
                for reprint_id, origin in zip(
                    FIXTURE_REPRINT_IDS, FIXTURE_AUTO_GCD_ISSUES, strict=True
                )
            ],
        )


def fixture_edition(conn: psycopg.Connection) -> tuple[int, str] | None:
    with conn.cursor() as cur:
        cur.execute(
            "select id, name from canonical_edition where gcd_issue_id = %s",
            (FIXTURE_EDITION_ISSUE,),
        )
        row = cur.fetchone()
    return (int(row[0]), row[1]) if row is not None else None


def edition_links(conn: psycopg.Connection) -> list[int]:
    """The canonical issues of the fixture edition, in issue order."""
    with conn.cursor() as cur:
        cur.execute(
            "select ei.canonical_issue_id"
            " from edition_issue ei"
            " join canonical_edition ce on ce.id = ei.canonical_edition_id"
            " where ce.gcd_issue_id = %s"
            " order by ei.canonical_issue_id",
            (FIXTURE_EDITION_ISSUE,),
        )
        return [int(row[0]) for row in cur.fetchall()]


def edition_digest(conn: psycopg.Connection) -> tuple[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            "select count(*), md5(coalesce(string_agg("
            "  ei.canonical_edition_id::text || ':' || ei.canonical_issue_id::text,"
            "  '|' order by ei.canonical_edition_id, ei.canonical_issue_id"
            "), ''))"
            " from edition_issue ei"
        )
        return cur.fetchone()


def test_a_pairing_write_fills_the_compendium_that_reprints_its_issues(
    conn: psycopg.Connection,
) -> None:
    """D86's done-check: the book fills itself in as the pair lands, with no CLI."""
    log_mark = request_log_mark(conn)
    try:
        seed_gcd_pairing_fixture(conn)
        build_fixture_volume(
            conn,
            FIXTURE_AUTO_VOLUME,
            FIXTURE_AUTO_NAME,
            FIXTURE_AUTO_PUBLISHER,
            FIXTURE_AUTO_YEAR,
            FIXTURE_AUTO_ISSUES,
        )
        build_fixture_edition(conn)
        # Before the pass: no canonical issue carries a gcd id, so the book does not
        # exist — a reprint whose origin has no canonical row links nothing.
        assert fixture_edition(conn) is None, "the fixture edition exists too early"
        before_links = edition_digest(conn)

        result = pairing.pair_after_fetch(conn, FIXTURE_AUTO_VOLUME)
        assert result.decision == pairing.DECISION_AUTO

        edition = fixture_edition(conn)
        assert edition is not None, "the pairing did not re-derive the editions"
        assert edition[1] == FIXTURE_EDITION_NAME
        linked = edition_links(conn)
        assert len(linked) == len(FIXTURE_AUTO_ISSUES), (
            f"the compendium holds {len(linked)} issues, not the paired three"
        )
        assert set(linked) == set(canonical_ids(conn, FIXTURE_AUTO_VOLUME).values())

        contents = get_edition_contents(edition[0], conn)
        assert contents.issue_count == len(FIXTURE_AUTO_ISSUES)
        assert contents.display_title == FIXTURE_EDITION_NAME
        numbers = [
            issue.number
            for group in contents.groups
            for issue in group.issues
        ]
        assert sorted(numbers) == ["3", "4", "5"], (
            f"the contents endpoint lists {numbers}, not the paired issues"
        )

        # A second pass pairs nothing, and the links do not move.
        after_first = edition_digest(conn)
        again = pairing.pair_after_fetch(conn, FIXTURE_AUTO_VOLUME)
        assert again.decision == pairing.DECISION_PAIRED
        assert edition_digest(conn) == after_first, "the second pass rewrote the links"

        # And the rebuild is idempotent on its own: a third run writes nothing at all.
        rebuild = editions.sync_editions(conn)
        assert rebuild["edition_issues_inserted"] == 0
        assert rebuild["edition_issues_cleared"] == 0
        assert edition_digest(conn) == after_first
    finally:
        conn.rollback()

    # Put back means put back: no edition, no links, no record, no budget.
    assert fixture_edition(conn) is None, "the rolled-back fixture edition survived"
    assert edition_digest(conn) == before_links, "the rolled-back links survived"
    spent = spent_since(conn, log_mark)
    assert not spent, f"pairing spent ComicVine budget: {spent}"


# ---------------------------------------------------------------------------
# D121: "Match to GCD" — the same pair, on demand, from the volume's own payload.
# ---------------------------------------------------------------------------


def test_pair_with_gcd_answers_its_own_numbers_and_a_second_click_is_a_no_op(
    conn: psycopg.Connection,
) -> None:
    """D121's done-check for the route behind the button, without the HTTP half."""
    log_mark = request_log_mark(conn)
    try:
        seed_gcd_pairing_fixture(conn)
        build_fixture_volume(
            conn,
            FIXTURE_AUTO_VOLUME,
            FIXTURE_AUTO_NAME,
            FIXTURE_AUTO_PUBLISHER,
            FIXTURE_AUTO_YEAR,
            FIXTURE_AUTO_ISSUES,
        )
        build_fixture_edition(conn)

        # Before the click: the payload the page draws "CV only" from, and a
        # compendium that links nothing because no issue carries a gcd id yet.
        unpaired = volume_api.load_volume(conn, FIXTURE_AUTO_VOLUME)
        assert unpaired is not None
        assert unpaired.paired is False, "the fixture volume claims a GCD series"
        assert fixture_edition(conn) is None, "the fixture edition exists too early"

        first = volume_api.pair_with_gcd(conn, FIXTURE_AUTO_VOLUME)
        assert first is not None
        assert first.already_paired is False
        # D167 drift: `pair_with_gcd` answers D144's sentence for the verdict it reached
        # (this line expected `None`, which the route has not returned since D144).
        assert first.reason == pairing.describe(pairing.DECISION_AUTO)
        assert first.volume_paired is True
        assert first.issues_crosswalked == len(FIXTURE_AUTO_ISSUES)
        assert first.decision == pairing.DECISION_AUTO
        assert crosswalk_row(conn, FIXTURE_AUTO_VOLUME) == (
            FIXTURE_AUTO_SERIES,
            "exact",
        )

        paired_page = volume_api.load_volume(conn, FIXTURE_AUTO_VOLUME)
        assert paired_page is not None
        assert paired_page.paired is True, "the page still draws the chip after a pair"

        # The projection ran inside the call: the book exists and holds the three
        # issues that just paired, with no `python -m longbox.editions` in between.
        edition = fixture_edition(conn)
        assert edition is not None, "the pair did not re-project the editions"
        assert set(edition_links(conn)) == set(
            canonical_ids(conn, FIXTURE_AUTO_VOLUME).values()
        )
        # The projection is reported, and it is the whole derivation: the edition
        # row itself came from the pairing's own apply (D86), so this second run
        # has nothing to insert and its counts say so.
        assert first.editions["editions"] > 0
        assert first.editions["edition_issues"] > 0

        # A second click: the same code, the crosswalk row already there, nothing
        # written — and the books are not rewritten either.
        after_first = edition_digest(conn)
        again = volume_api.pair_with_gcd(conn, FIXTURE_AUTO_VOLUME)
        assert again is not None
        assert again.already_paired is True
        assert again.reason == "already paired"
        assert again.volume_paired is True
        assert again.issues_crosswalked == 0
        assert edition_digest(conn) == after_first, "the second click rewrote the books"

        # A volume that is not there is a 404 at the route, not a matcher run.
        assert volume_api.pair_with_gcd(conn, 993_821_999) is None
    finally:
        conn.rollback()

    assert fixture_edition(conn) is None, "the rolled-back fixture edition survived"
    spent = spent_since(conn, log_mark)
    assert not spent, f"the pair route spent ComicVine budget: {spent}"


# ---------------------------------------------------------------------------
# D129: a pairing write re-projects the casts of the pages it already had.
# ---------------------------------------------------------------------------

#: One synthetic volume per entry point, every id below absent before the test runs.
#: `A` is paired through `volumes.apply`, `B` through `pairing.pair_after_fetch`, and
#: `C` is paired *before* its pages are fetched, which is the order the two must agree on.
D129_A_VOLUME, D129_A_SERIES, D129_A_PUBLISHER = 993_830, 993_831, 993_832
D129_B_VOLUME, D129_B_SERIES, D129_B_PUBLISHER = 993_840, 993_841, 993_842
D129_C_VOLUME, D129_C_SERIES, D129_C_PUBLISHER = 993_850, 993_851, 993_852
#: Each fixture gets its own name and publisher, because the matcher reads names as word
#: sets inside one publisher bucket: three series sharing a name at one publisher are three
#: candidates, and the proposal would be `ambiguous` instead of a pair.
D129_NAME = "Synthetic Cast Run A"
D129_PUBLISHER_NAME = "Synthetic D129 A"
D129_YEAR = 1990
D129_CAST_NAMES = ("Synthetic Cast A", "Synthetic Cast B")


def build_cast_series(
    conn: psycopg.Connection, series: int, publisher: int, letter: str
) -> None:
    """The GCD side: a publisher and a series named for its own volume."""
    suffix = letter
    with conn.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_publisher (id, name) values (%s, %s)",
            (publisher, f"Synthetic D129 {suffix}"),
        )
        cur.execute(
            "insert into gcd.gcd_series (id, name, publisher_id, year_began) "
            "values (%s, %s, %s, %s)",
            (series, f"Synthetic Cast Run {suffix}", publisher, D129_YEAR),
        )


def build_cast_volume(
    conn: psycopg.Connection,
    *,
    volume: int,
    series: int,
    letter: str,
    cv_issues: tuple[int, int],
    gcd_issues: tuple[int, int],
    cv_characters: tuple[int, int],
    with_cast: bool = True,
) -> dict[str, tuple[int, ...]]:
    """An unpaired volume whose two pages are already stored."""
    suffix = letter
    with conn.cursor() as cur:
        cur.execute(
            "insert into cv.catalog_volume "
            "(cv_volume_id, name, publisher_name, start_year) values (%s, %s, %s, %s)",
            (
                volume,
                f"Synthetic Cast Run {suffix}",
                f"Synthetic D129 {suffix}",
                D129_YEAR,
            ),
        )
        for index, (cv_issue, gcd_issue) in enumerate(
            zip(cv_issues, gcd_issues, strict=True), start=1
        ):
            cur.execute(
                "insert into cv.issue "
                "(cv_issue_id, cv_volume_id, issue_number, cover_date) "
                "values (%s, %s, %s, %s)",
                (cv_issue, volume, str(index), f"1990-0{index}-00"),
            )
            cur.execute(
                "insert into gcd.gcd_issue (id, series_id, number, key_date) "
                "values (%s, %s, %s, %s)",
                (gcd_issue, series, str(index), f"1990-0{index}-00"),
            )
    ensure_cv_issue_rows(conn, volume)
    characters: list[int] = []
    with conn.cursor() as cur:
        for index, cv_character in enumerate(cv_characters):
            cur.execute(
                "insert into canonical_character (cv_character_id, name) "
                "values (%s, %s) returning id",
                (cv_character, D129_CAST_NAMES[index]),
            )
            characters.append(int(cur.fetchone()[0]))
        if with_cast:
            for cv_issue, cv_character in zip(cv_issues, cv_characters, strict=True):
                cur.execute(
                    "insert into cv.issue_character (cv_issue_id, cv_character_id) "
                    "values (%s, %s)",
                    (cv_issue, cv_character),
                )
    return {
        "volume": (volume,),
        "cv_issues": cv_issues,
        "gcd_issues": gcd_issues,
        "characters": tuple(characters),
    }


def projected_cast(conn: psycopg.Connection, gcd_issue_id: int) -> set[int]:
    """The canonical characters `character_issue` holds for one GCD issue."""
    with conn.cursor() as cur:
        cur.execute(
            "select canonical_character_id from character_issue "
            "where gcd_issue_id = %s",
            (gcd_issue_id,),
        )
        return {int(row[0]) for row in cur.fetchall()}


def cast_shape(conn: psycopg.Connection, gcd_issue_id: int) -> list[tuple]:
    """Everything about those rows except the ids: the order must not decide the shape."""
    with conn.cursor() as cur:
        cur.execute(
            "select source, story_count, basis, role, story_id, story_type "
            "from character_issue where gcd_issue_id = %s order by 1, 2, 3, 4, 5, 6",
            (gcd_issue_id,),
        )
        return cur.fetchall()


def stats_counts(conn: psycopg.Connection, character_id: int) -> tuple | None:
    """A character's three counts, or None when the table has no row for it yet."""
    with conn.cursor() as cur:
        cur.execute(
            "select catalog_issues, owned_issues, read_issues from character_stats "
            "where canonical_id = %s",
            (character_id,),
        )
        return cur.fetchone()


def test_d129_a_pairing_write_projects_the_casts_of_the_pages_it_already_had(
    conn: psycopg.Connection,
) -> None:
    """D129's done-check: the owner's cv 25959, from the projection's side."""
    log_mark = request_log_mark(conn)
    try:
        for letter, series, publisher in (
            ("A", D129_A_SERIES, D129_A_PUBLISHER),
            ("B", D129_B_SERIES, D129_B_PUBLISHER),
            ("C", D129_C_SERIES, D129_C_PUBLISHER),
        ):
            build_cast_series(conn, series, publisher, letter)

        a = build_cast_volume(
            conn,
            volume=D129_A_VOLUME,
            series=D129_A_SERIES,
            letter="A",
            cv_issues=(993_830_101, 993_830_102),
            gcd_issues=(993_830_011, 993_830_012),
            cv_characters=(993_830_201, 993_830_202),
        )
        # The skip the owner hit: the cast is stored, the volume is unpaired, so the
        # fetch-time projection had nothing to key on and wrote nothing.
        assert merge_issue_credits(conn, a["cv_issues"][0]) == {
            "comicvine_rows_inserted": 0,
            "comicvine_rows_cleared": 0,
        }
        assert projected_cast(conn, a["gcd_issues"][0]) == set()
        assert stats_counts(conn, a["characters"][0]) is None

        proposal = volumes.build_plan(
            conn, volumes.plan_volumes(conn, only=D129_A_VOLUME)
        )[0]
        assert proposal.applies, proposal.decision
        written = volumes.apply(conn, [proposal])
        assert written["issue_casts_projected"] == 2, written

        # Both pages now carry the cast the fetch already paid for, keyed by the GCD ids
        # the pair gave them, labelled ComicVine's.
        assert projected_cast(conn, a["gcd_issues"][0]) == {a["characters"][0]}
        assert projected_cast(conn, a["gcd_issues"][1]) == {a["characters"][1]}
        with conn.cursor() as cur:
            cur.execute(
                "select distinct source from character_issue "
                "where gcd_issue_id = any(%s)",
                (list(a["gcd_issues"]),),
            )
            assert {row[0] for row in cur.fetchall()} == {"comicvine"}

        # The recount moved with the rows (D97's refresh, which the projection calls).
        assert stats_counts(conn, a["characters"][0]) == (1, 1, 0)
        assert stats_counts(conn, a["characters"][1]) == (1, 1, 0)

        # And the page prints them: this is the section the owner saw empty.
        detail = load_issue_detail(conn, issue_id_for(conn, a["cv_issues"][0]))
        assert detail is not None
        assert D129_CAST_NAMES[0] in {member.name for member in detail.characters}
        assert D129_CAST_NAMES[1] not in {member.name for member in detail.characters}

        # A second pairing pass is a no-op: the crosswalk exists, so `pair_after_fetch`
        # returns `paired` and writes nothing, and the rows stay exactly as they are.
        again = pairing.pair_after_fetch(conn, D129_A_VOLUME)
        assert again.decision == pairing.DECISION_PAIRED
        assert projected_cast(conn, a["gcd_issues"][0]) == {a["characters"][0]}
        assert stats_counts(conn, a["characters"][0]) == (1, 1, 0)

        # The other entry point: the runtime gate pairs `B` by itself, and the casts of
        # its stored pages land the same way — no caller had to remember to project.
        b = build_cast_volume(
            conn,
            volume=D129_B_VOLUME,
            series=D129_B_SERIES,
            letter="B",
            cv_issues=(993_840_101, 993_840_102),
            gcd_issues=(993_840_011, 993_840_012),
            cv_characters=(993_840_201, 993_840_202),
        )
        assert projected_cast(conn, b["gcd_issues"][0]) == set()
        verdict = pairing.pair_after_fetch(conn, D129_B_VOLUME)
        assert verdict.decision == pairing.DECISION_AUTO, verdict
        assert projected_cast(conn, b["gcd_issues"][0]) == {b["characters"][0]}
        assert projected_cast(conn, b["gcd_issues"][1]) == {b["characters"][1]}

        # The other order: `C` is paired before its pages are fetched, so its cast is
        # projected by the fetch itself. Both orders must produce the same rows.
        c = build_cast_volume(
            conn,
            volume=D129_C_VOLUME,
            series=D129_C_SERIES,
            letter="C",
            cv_issues=(993_850_101, 993_850_102),
            gcd_issues=(993_850_011, 993_850_012),
            cv_characters=(993_850_201, 993_850_202),
            with_cast=False,
        )
        paired_first = pairing.pair_after_fetch(conn, D129_C_VOLUME)
        assert paired_first.decision == pairing.DECISION_AUTO, paired_first
        with conn.cursor() as cur:
            cur.executemany(
                "insert into cv.issue_character (cv_issue_id, cv_character_id) "
                "values (%s, %s)",
                [
                    (cv_issue, cv_character)
                    for cv_issue, cv_character in zip(
                        c["cv_issues"], (993_850_201, 993_850_202), strict=True
                    )
                ],
            )
        for cv_issue in c["cv_issues"]:
            assert merge_issue_credits(conn, cv_issue)["comicvine_rows_inserted"] == 1
        assert cast_shape(conn, c["gcd_issues"][0]) == cast_shape(conn, b["gcd_issues"][0])
        assert cast_shape(conn, c["gcd_issues"][1]) == cast_shape(conn, b["gcd_issues"][1])
        assert stats_counts(conn, c["characters"][0]) == (1, 1, 0)
    finally:
        conn.rollback()

    for volume in (D129_A_VOLUME, D129_B_VOLUME, D129_C_VOLUME):
        with conn.cursor() as cur:
            cur.execute(
                "select count(*) from volume_crosswalk where cv_volume_id = %s",
                (volume,),
            )
            assert cur.fetchone()[0] == 0, "the rolled-back pair survived"
    spent = spent_since(conn, log_mark)
    assert not spent, f"the cast projection spent ComicVine budget: {spent}"


# ---------------------------------------------------------------------------
# D133: the two passes the volume tier cannot make.
#
# One synthetic world, in transactions the tests roll back: a volume that *is* paired
# and holds an issue nothing crosswalked, and volumes with no volume row whose issues
# the shelf import crosswalked one by one. Every id here is the fixture's, so no
# assertion can pass because of a live row.
# ---------------------------------------------------------------------------

D133_PUBLISHER = 993_860_000
D133_SERIES = 993_860_001
D133_VOLUME = 993_860_101
D133_GCD_ISSUES = (993_860_011, 993_860_012)
D133_CV_ISSUES = (993_860_201, 993_860_202)
D133_EDITION_SERIES = 993_860_301
D133_EDITION_ISSUE = 993_860_311
D133_REPRINT_ID = 993_860_321
#: The volume whose crosswalked issues all name one series: the volume row is owed.
D133_OPEN_VOLUME = 993_860_401
D133_OPEN_SERIES = 993_860_411
D133_OPEN_GCD_ISSUES = (993_860_021, 993_860_022)
D133_OPEN_CV_ISSUES = (993_860_501, 993_860_502)
#: The volume whose crosswalked issues name two series: a fault, never a majority.
D133_SPLIT_VOLUME = 993_860_601
D133_SPLIT_SERIES = (993_860_611, 993_860_612)
D133_SPLIT_GCD_ISSUES = (993_860_031, 993_860_032)
D133_SPLIT_CV_ISSUES = (993_860_701, 993_860_702)
#: The volume whose one series another volume row already holds.
D133_TAKEN_VOLUME = 993_860_801
D133_TAKEN_SERIES = 993_860_821
D133_TAKEN_GCD_ISSUE = 993_860_041
D133_TAKEN_CV_ISSUE = 993_860_901


def build_straggler_publisher(conn: psycopg.Connection) -> None:
    """The synthetic publisher every D133 series sits under."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_publisher (id, name) values (%s, %s)",
            (D133_PUBLISHER, "Synthetic D133"),
        )


def build_straggler_series(
    conn: psycopg.Connection, series: int, name: str
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_series (id, name, publisher_id, year_began) "
            "values (%s, %s, %s, 1990)",
            (series, name, D133_PUBLISHER),
        )


def build_straggler_world(conn: psycopg.Connection) -> None:
    """A paired volume with a straggler, and the book that reprints the straggler."""
    build_straggler_publisher(conn)
    build_straggler_series(conn, D133_SERIES, "Synthetic Straggler Run")
    with conn.cursor() as cur:
        cur.execute(
            "insert into gcd.gcd_series "
            "(id, name, publisher_id, language_id, year_began) "
            "values (%s, %s, 1, 25, 2024)",
            (D133_EDITION_SERIES, "Synthetic D133 Compendium"),
        )
        cur.execute(
            "insert into gcd.gcd_issue (id, series_id, number, key_date, page_count) "
            "values (%s, %s, '1', '2024-01-00', 200)",
            (D133_EDITION_ISSUE, D133_EDITION_SERIES),
        )
        for index, (cv_issue, gcd_issue) in enumerate(
            zip(D133_CV_ISSUES, D133_GCD_ISSUES, strict=True), start=1
        ):
            # `#1`: a 1990-01 cover, on sale 1990-01-02, and the cv row agrees with both.
            # `#2`: a 1990-06 cover and no store date, so the cv row's 1991 cover is a
            # disagreement and no date corroborates it.
            cur.execute(
                "insert into gcd.gcd_issue "
                "(id, series_id, number, key_date, on_sale_date) "
                "values (%s, %s, %s, %s, %s)",
                (
                    gcd_issue,
                    D133_SERIES,
                    str(index),
                    "1990-01-00" if index == 1 else "1990-06-00",
                    "1990-01-02" if index == 1 else None,
                ),
            )
            cur.execute(
                "insert into cv.issue "
                "(cv_issue_id, cv_volume_id, issue_number, cover_date, store_date) "
                "values (%s, %s, %s, %s, %s)",
                (
                    cv_issue,
                    D133_VOLUME,
                    str(index),
                    "1990-01-31" if index == 1 else "1991-03-31",
                    "1990-01-02" if index == 1 else None,
                ),
            )
        cur.execute(
            "insert into cv.catalog_volume "
            "(cv_volume_id, name, publisher_name, start_year) "
            "values (%s, %s, %s, 1990)",
            (D133_VOLUME, "Synthetic Straggler Run", "Synthetic D133"),
        )
        cur.execute(
            "insert into volume_crosswalk "
            "(cv_volume_id, gcd_series_id, method, confidence, notes) "
            "values (%s, %s, 'exact', 0.95, 'fixture')",
            (D133_VOLUME, D133_SERIES),
        )
        cur.execute(
            "insert into gcd.gcd_reprint (id, origin_issue_id, target_issue_id) "
            "values (%s, %s, %s)",
            (D133_REPRINT_ID, D133_GCD_ISSUES[0], D133_EDITION_ISSUE),
        )
    ensure_cv_issue_rows(conn, D133_VOLUME)


def build_issue_majority_volume(
    conn: psycopg.Connection,
    volume: int,
    cv_issues: tuple[int, ...],
    targets: tuple[tuple[int, int], ...],
) -> None:
    """A volume whose issues the shelf import crosswalked one by one, and no volume row."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into cv.catalog_volume "
            "(cv_volume_id, name, publisher_name, start_year) "
            "values (%s, %s, %s, 1991)",
            (volume, f"Synthetic Crosswalked {volume}", "Synthetic D133"),
        )
        for index, (cv_issue, (series, gcd_issue)) in enumerate(
            zip(cv_issues, targets, strict=True), start=1
        ):
            cur.execute(
                "insert into cv.issue "
                "(cv_issue_id, cv_volume_id, issue_number, cover_date) "
                "values (%s, %s, %s, %s)",
                (cv_issue, volume, str(index), "1991-01-31"),
            )
            cur.execute(
                "insert into gcd.gcd_issue "
                "(id, series_id, number, key_date) values (%s, %s, %s, %s)",
                (gcd_issue, series, str(index), "1991-01-00"),
            )
            cur.execute(
                "insert into issue_crosswalk "
                "(cv_issue_id, gcd_issue_id, method, confidence, notes) "
                "values (%s, %s, 'upc', 1.0, 'shelf import')",
                (cv_issue, gcd_issue),
            )
    ensure_cv_issue_rows(conn, volume)


def canonical_identity(
    conn: psycopg.Connection, cv_issue_id: int
) -> tuple[int, int | None, int | None]:
    """The canonical row a ComicVine issue links to: id, series, GCD issue."""
    with conn.cursor() as cur:
        cur.execute(
            "select id, canonical_series_id, gcd_issue_id from canonical_issue "
            "where cv_issue_id = %s",
            (cv_issue_id,),
        )
        row = cur.fetchone()
    assert row is not None, f"cv issue {cv_issue_id} has no canonical row"
    return (
        int(row[0]),
        int(row[1]) if row[1] is not None else None,
        int(row[2]) if row[2] is not None else None,
    )


def straggler_edition_links(conn: psycopg.Connection) -> list[int]:
    """The canonical issues of the synthetic compendium, in issue order."""
    with conn.cursor() as cur:
        cur.execute(
            "select ei.canonical_issue_id from edition_issue ei "
            "join canonical_edition ce on ce.id = ei.canonical_edition_id "
            "where ce.gcd_issue_id = %s order by ei.canonical_issue_id",
            (D133_EDITION_ISSUE,),
        )
        return [int(row[0]) for row in cur.fetchall()]


def straggler_issue(number: str = "7") -> stragglers.StragglerIssue:
    return stragglers.StragglerIssue(
        cv_issue_id=1,
        cv_volume_id=2,
        number=number,
        cover_date="1990-01-31",
        store_date=None,
        gcd_series_id=3,
        series_name="Synthetic Run",
        volume_name="Synthetic Volume",
        volume_issues=1,
    )


def test_d133_a_number_without_an_agreeing_date_is_listed_not_written() -> None:
    """The rule, on rows: a number is the identity and a date is the evidence."""
    issue = straggler_issue()
    agreeing = volumes.SeriesIssue(11, "7", "1990-01-00", None)
    disagreeing = volumes.SeriesIssue(12, "7", "1991-09-00", None)

    decision, pair, note, rule = stragglers.decide(issue, (agreeing,), set())
    assert (decision, pair, rule) == (
        stragglers.CORROBORATED,
        volumes.IssuePair(1, 11, True, None),
        stragglers.RULE_NUMBER,
    ), note

    assert stragglers.decide(issue, (disagreeing,), set())[:2] == (
        stragglers.UNCORROBORATED,
        None,
    )
    assert stragglers.decide(issue, (), set())[:2] == (stragglers.ABSENT, None)
    assert stragglers.decide(issue, (agreeing,), {11})[:2] == (stragglers.TAKEN, None)
    twice = (agreeing, volumes.SeriesIssue(13, "7", "1990-02-00", None))
    assert stragglers.decide(issue, twice, set())[:2] == (stragglers.AMBIGUOUS, None)


def test_d133_a_cv_only_issue_inside_a_paired_volume_gets_its_identity_and_its_book(
    conn: psycopg.Connection,
) -> None:
    """The owner's case, from both ends: one straggler written, one left for a person."""
    log_mark = request_log_mark(conn)
    try:
        build_straggler_world(conn)
        plans = {
            plan.issue.cv_issue_id: plan
            for plan in stragglers.plan_stragglers(conn, D133_VOLUME)
        }
        assert plans[D133_CV_ISSUES[0]].decision == stragglers.CORROBORATED
        assert plans[D133_CV_ISSUES[1]].decision == stragglers.UNCORROBORATED
        assert straggler_edition_links(conn) == []

        # A read the owner made while the issue had no identity: it has to survive.
        read_issue, _, before_gcd = canonical_identity(conn, D133_CV_ISSUES[0])
        assert before_gcd is None
        with conn.cursor() as cur:
            cur.execute(
                "insert into user_issue_read (canonical_issue_id, read_at) "
                "values (%s, '2026-11-27')",
                (read_issue,),
            )

        wrote = stragglers.apply_stragglers(conn, list(plans.values()))
        assert wrote["issues"] == 1, wrote

        after_issue, series_id, gcd_issue = canonical_identity(conn, D133_CV_ISSUES[0])
        assert after_issue == read_issue, "the fold replaced the row instead of filling it"
        assert gcd_issue == D133_GCD_ISSUES[0]
        assert series_id is not None
        assert canonical_identity(conn, D133_CV_ISSUES[1])[2] is None
        assert paired_issue_count(conn, D133_VOLUME, D133_SERIES) == 1

        with conn.cursor() as cur:
            cur.execute(
                "select method, confidence from issue_crosswalk where cv_issue_id = %s",
                (D133_CV_ISSUES[0],),
            )
            method, confidence = cur.fetchone()
        # The row inherits the volume's own method: the volume was an exact name, and the
        # straggler rule is in the notes, not in a word the schema has no room for.
        assert (method, float(confidence)) == ("exact", 0.99)
        assert straggler_edition_links(conn) == [read_issue]
    finally:
        conn.rollback()
    assert not spent_since(conn, log_mark), "the straggler pass spent ComicVine budget"


#: D140/D212: the Batman 2026 Annual's shape, synthetic — one unnumbered issue in a
#: paired series, and a ComicVine `#1` with a cover date and a store date nothing can
#: compare to. D212's case is the same shape spelled `[2]` (Batman: The Vengeance of
#: Bane II, cv issue 173539 -> gcd 95978); the row test below covers that spelling.
D140_SERIES = 993_870_001
D140_VOLUME = 993_870_101
D140_GCD_ISSUE = 993_870_011
D140_CV_ISSUE = 993_870_201

#: Guard 1: a second live issue beside the `[nn]`, so the series is not one issue.
D140_TWO_SERIES = 993_870_002
D140_TWO_VOLUME = 993_870_102
D140_TWO_GCD = (993_870_012, 993_870_013)
D140_TWO_CV = 993_870_202

#: Guard 2: the `[nn]` row is a variant, and a variant is not an issue.
D140_VARIANT_SERIES = 993_870_003
D140_VARIANT_VOLUME = 993_870_103
D140_VARIANT_GCD = 993_870_014
D140_VARIANT_CV = 993_870_203

#: Guard 3: a ComicVine issue somewhere else already holds the `[nn]` row.
D140_CLAIMED_SERIES = 993_870_004
D140_CLAIMED_VOLUME = 993_870_104
D140_CLAIMED_GCD = 993_870_015
D140_CLAIMED_CV = 993_870_204
D140_HOLDER_VOLUME = 993_870_105
D140_HOLDER_CV = 993_870_205

#: D212: the owner's own shape — an UNPAIRED volume that pairs on its name, whose single
#: issue the dump files as `[2]`. Batman: The Vengeance of Bane II is cv volume 28220 ->
#: gcd series 10181, its one issue cv 173539 `#1` -> gcd 95978 `[2]`.
D212_SERIES = 993_872_001
D212_VOLUME = 993_872_101
D212_GCD_ISSUE = 993_872_011
D212_CV_ISSUE = 993_872_201


def test_d140_a_series_whose_only_live_issue_is_unnumbered_is_that_issue() -> None:
    """D140, on rows: the one number-blind rule, and three guards that keep it narrow."""
    issue = straggler_issue(number="1")
    unnumbered = volumes.SeriesIssue(11, stragglers.UNNUMBERED, "1990-00-00", None)

    decision, pair, note, rule = stragglers.decide(issue, (unnumbered,), set())
    assert (decision, pair, rule) == (
        stragglers.CORROBORATED,
        volumes.IssuePair(1, 11, None, None),
        stragglers.RULE_UNNUMBERED,
    ), note
    assert stragglers.UNNUMBERED in note and "D140" in note

    # D212: the shape is the *bracket*, not the spelling. GCD also files one-shots as
    # `[1]`, `[2]`, `[Chromium Edition]`, and the owner's Batman: The Vengeance of Bane II
    # is `[2]` — the same "printed no number" statement as `[nn]`.
    for spelled in ("[2]", "[1]", "[Chromium Edition]", "[2] [First Edition]"):
        row = volumes.SeriesIssue(11, spelled, "1990-00-00", None)
        decision, pair, note, rule = stragglers.decide(issue, (row,), set())
        assert (decision, pair, rule) == (
            stragglers.CORROBORATED,
            volumes.IssuePair(1, 11, None, None),
            stragglers.RULE_UNNUMBERED,
        ), f"{spelled}: {note}"

    # A number GCD could actually compare is never treated as unnumbered.
    for real in ("1", "2", "23.1", "616a"):
        row = volumes.SeriesIssue(11, real, "1990-00-00", None)
        assert stragglers.decide(issue, (row,), set())[0] != stragglers.CORROBORATED, real

    # A date vetoes when both sides are readable and disagree: the `[nn]` row is not it.
    later = volumes.SeriesIssue(12, stragglers.UNNUMBERED, "1991-09-00", None)
    assert stragglers.decide(issue, (later,), set())[:2] == (
        stragglers.UNCORROBORATED,
        None,
    )

    # Guard: a second live issue means the series' shape says nothing about this one.
    twice = (unnumbered, volumes.SeriesIssue(13, "2", "1990-06-00", None))
    assert stragglers.decide(issue, twice, set())[:2] == (stragglers.ABSENT, None)

    # Guard: the row is another ComicVine issue's already.
    assert stragglers.decide(issue, (unnumbered,), {11})[:2] == (stragglers.TAKEN, None)

    # Guard: a series whose only `[nn]` row is a variant holds no issue at all, which is
    # what `series_issues` answers for it.
    assert stragglers.decide(issue, (), set())[:2] == (stragglers.ABSENT, None)


#: D221: one issue on each side, whatever the numbers say. The live case is cv volume
#: 26593 (`JLA/WildC.A.T.s`) against gcd series 14839, whose only live issue is gcd
#: 256524 numbered `[nn]`: the dump's key date is 1997-09-00 and ComicVine's cover date
#: 1997-07-01, so the cover signal reads False — but the store date is 1997-07-16 on
#: both sides. D140 refused the pair on the cover alone, so the owner had to name the
#: issue by hand (D217).
def single_single_issue(
    number: str = "1",
    cover_date: str | None = "1997-07-01",
    store_date: str | None = "1997-07-16",
    volume_issues: int = 1,
) -> stragglers.StragglerIssue:
    return stragglers.StragglerIssue(
        cv_issue_id=1,
        cv_volume_id=2,
        number=number,
        cover_date=cover_date,
        store_date=store_date,
        gcd_series_id=3,
        series_name="JLA / WildC.A.T.s",
        volume_name="JLA/WildC.A.T.s",
        volume_issues=volume_issues,
    )


def test_d221_one_issue_on_each_side_and_an_agreeing_date_pairs_whatever_the_number() -> (
    None
):
    """The owner's rule on rows: both counts one, one date agrees, the number does not."""
    # The reported shape, exactly: the cover disagrees by two months and the store date
    # agrees to the day. The one signal that agrees is enough, and the row says so.
    unnumbered = volumes.SeriesIssue(11, stragglers.UNNUMBERED, "1997-09-00", "1997-07-16")
    decision, pair, note, rule = stragglers.decide(
        single_single_issue(), (unnumbered,), set()
    )
    assert (decision, pair, rule) == (
        stragglers.CORROBORATED,
        volumes.IssuePair(1, 11, False, True),
        stragglers.RULE_SINGLE_SINGLE,
    ), note
    assert "D221" in note

    # Number-blind in the other direction too: the dump files it as a real number the
    # ComicVine issue does not carry, and the cover agrees.
    numbered = volumes.SeriesIssue(11, "7", "1997-07-00", None)
    decision, pair, note, rule = stragglers.decide(
        single_single_issue(), (numbered,), set()
    )
    assert (decision, pair, rule) == (
        stragglers.CORROBORATED,
        volumes.IssuePair(1, 11, True, None),
        stragglers.RULE_SINGLE_SINGLE,
    ), note

    # Both dates readable and both disagreeing: still no pair. The rule never turns a
    # disagreement into evidence.
    disagreeing = volumes.SeriesIssue(11, "7", "1991-09-00", "1991-09-17")
    assert stragglers.decide(single_single_issue(), (disagreeing,), set())[:2] == (
        stragglers.UNCORROBORATED,
        None,
    )

    # Silent dates alone never pair — D133's rule, which the owner did not ask to change.
    silent = volumes.SeriesIssue(11, "7", "2027-00-00", None)
    assert stragglers.decide(single_single_issue(), (silent,), set())[:2] == (
        stragglers.UNCORROBORATED,
        None,
    )
    no_store = volumes.SeriesIssue(11, "7", "1997-09-00", None)
    assert stragglers.decide(
        single_single_issue(store_date=None), (no_store,), set()
    )[:2] == (stragglers.UNCORROBORATED, None)

    # Guard: the series holds two live issues, so its shape says nothing.
    twice = (numbered, volumes.SeriesIssue(12, "8", "1997-08-00", None))
    assert stragglers.decide(single_single_issue(), twice, set())[:2] == (
        stragglers.ABSENT,
        None,
    )

    # Guard: the volume holds two issues, so the series' one issue could be either of
    # them. The count is the volume's whole length — a volume whose other issue went to
    # a sibling series (D167) is not a one-issue volume.
    assert stragglers.decide(
        single_single_issue(volume_issues=2), (numbered,), set()
    )[:2] == (stragglers.ABSENT, None)

    # Guard: another ComicVine issue already holds the series' only issue.
    assert stragglers.decide(single_single_issue(), (numbered,), {11})[:2] == (
        stragglers.TAKEN,
        None,
    )

    # D140 is untouched: an unnumbered single issue on silent dates still pairs, and it
    # still answers for the annual under its own rule word.
    decision, pair, note, rule = stragglers.decide(
        single_single_issue(cover_date=None, store_date=None),
        (volumes.SeriesIssue(11, stragglers.UNNUMBERED, "2027-00-00", None),),
        set(),
    )
    assert (decision, pair, rule) == (
        stragglers.CORROBORATED,
        volumes.IssuePair(1, 11, None, None),
        stragglers.RULE_UNNUMBERED,
    ), note


def build_unnumbered_world(conn: psycopg.Connection) -> None:
    """Four paired volumes: the annual, and one volume per guard."""
    build_straggler_publisher(conn)
    series = (
        (D140_SERIES, "Synthetic Annual", D140_VOLUME, D140_CV_ISSUE, D140_GCD_ISSUE),
        (D140_TWO_SERIES, "Synthetic Annual Twice", D140_TWO_VOLUME, D140_TWO_CV, D140_TWO_GCD[0]),
        (
            D140_VARIANT_SERIES,
            "Synthetic Annual Variant",
            D140_VARIANT_VOLUME,
            D140_VARIANT_CV,
            D140_VARIANT_GCD,
        ),
        (
            D140_CLAIMED_SERIES,
            "Synthetic Annual Claimed",
            D140_CLAIMED_VOLUME,
            D140_CLAIMED_CV,
            D140_CLAIMED_GCD,
        ),
    )
    with conn.cursor() as cur:
        for gcd_series, name, volume, cv_issue, gcd_issue in series:
            cur.execute(
                "insert into gcd.gcd_series "
                "(id, name, publisher_id, language_id, year_began) "
                "values (%s, %s, %s, 25, 2026)",
                (gcd_series, name, D133_PUBLISHER),
            )
            variant_of = D140_GCD_ISSUE if gcd_series == D140_VARIANT_SERIES else None
            cur.execute(
                "insert into gcd.gcd_issue "
                "(id, series_id, number, key_date, on_sale_date, variant_of_id) "
                "values (%s, %s, %s, '2027-00-00', '', %s)",
                (gcd_issue, gcd_series, stragglers.UNNUMBERED, variant_of),
            )
            cur.execute(
                "insert into cv.catalog_volume "
                "(cv_volume_id, name, publisher_name, start_year) "
                "values (%s, %s, 'Synthetic D140', 2026)",
                (volume, name),
            )
            cur.execute(
                "insert into volume_crosswalk "
                "(cv_volume_id, gcd_series_id, method, confidence, notes) "
                "values (%s, %s, 'exact', 0.95, 'fixture')",
                (volume, gcd_series),
            )
            cur.execute(
                "insert into cv.issue "
                "(cv_issue_id, cv_volume_id, issue_number, cover_date, store_date) "
                "values (%s, %s, '1', '2027-01-01', '2026-11-25')",
                (cv_issue, volume),
            )

        # Guard 1: a second live issue beside the `[nn]` — a numbered one, so the number
        # rule still answers for it and the shape is no longer one issue.
        cur.execute(
            "insert into gcd.gcd_issue (id, series_id, number, key_date) "
            "values (%s, %s, '2', '2027-03-00')",
            (D140_TWO_GCD[1], D140_TWO_SERIES),
        )
        # Guard 3, the claim: a ComicVine issue in a volume of its own — not planned here,
        # because its volume is unpaired — holds the `[nn]` row already.
        cur.execute(
            "insert into cv.catalog_volume "
            "(cv_volume_id, name, publisher_name, start_year) "
            "values (%s, 'Synthetic Holder', 'Synthetic D140', 2025)",
            (D140_HOLDER_VOLUME,),
        )
        cur.execute(
            "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number) "
            "values (%s, %s, '1')",
            (D140_HOLDER_CV, D140_HOLDER_VOLUME),
        )
        cur.execute(
            "insert into issue_crosswalk (cv_issue_id, gcd_issue_id, method, confidence) "
            "values (%s, %s, 'manual', 1.0)",
            (D140_HOLDER_CV, D140_CLAIMED_GCD),
        )
    for volume in (D140_VOLUME, D140_TWO_VOLUME, D140_VARIANT_VOLUME, D140_CLAIMED_VOLUME):
        ensure_cv_issue_rows(conn, volume)


def test_d140_the_annual_gets_its_identity_from_the_series_shape(
    conn: psycopg.Connection,
) -> None:
    """The owner's case against real rows, and the three guards on either side of it."""
    log_mark = request_log_mark(conn)
    try:
        build_unnumbered_world(conn)
        plans = {
            plan.issue.cv_volume_id: plan
            for plan in stragglers.plan_stragglers(
                conn,
                [D140_VOLUME, D140_TWO_VOLUME, D140_VARIANT_VOLUME, D140_CLAIMED_VOLUME],
            )
        }
        annual = plans[D140_VOLUME]
        assert annual.decision == stragglers.CORROBORATED, annual.note
        assert annual.rule == stragglers.RULE_UNNUMBERED
        assert annual.pair is not None
        assert annual.pair.gcd_issue_id == D140_GCD_ISSUE

        # The three guards: no write, and each says why.
        assert plans[D140_TWO_VOLUME].decision == stragglers.ABSENT
        assert plans[D140_VARIANT_VOLUME].decision == stragglers.ABSENT
        assert plans[D140_VARIANT_VOLUME].pair is None
        assert plans[D140_CLAIMED_VOLUME].decision == stragglers.TAKEN
        assert plans[D140_CLAIMED_VOLUME].pair is None

        wrote = stragglers.apply_stragglers(conn, list(plans.values()))
        assert wrote["issues"] == 1, wrote

        with conn.cursor() as cur:
            cur.execute(
                "select gcd_issue_id, method, confidence, notes from issue_crosswalk "
                "where cv_issue_id = %s",
                (D140_CV_ISSUE,),
            )
            gcd_issue, method, confidence, notes = cur.fetchone()
            assert gcd_issue == D140_GCD_ISSUE
            assert method == "exact", "the row inherits the volume's method"
            assert float(confidence) == stragglers.UNNUMBERED_ONLY
            assert "single unnumbered issue in series (D140/D212)" in notes
            assert "cover=na store=na" in notes, notes

            # The canonical row is the one the annual had before: filled, not replaced.
            cur.execute(
                "select gcd_issue_id from canonical_issue where cv_issue_id = %s",
                (D140_CV_ISSUE,),
            )
            assert cur.fetchone()[0] == D140_GCD_ISSUE

            # And the guards wrote nothing at all.
            cur.execute(
                "select count(*) from issue_crosswalk where cv_issue_id = any(%s)",
                ([D140_TWO_CV, D140_VARIANT_CV, D140_CLAIMED_CV],),
            )
            assert cur.fetchone()[0] == 0
    finally:
        conn.rollback()
    assert not spent_since(conn, log_mark), "the straggler pass spent ComicVine budget"


#: D221 against real rows: the 4142947 shape with the live dates, one paired volume per
#: case. The main volume mirrors cv volume 26593 / gcd series 14839 / gcd issue 256524:
#: a `[nn]` the dump key-dates two months after the cover and on sale the same day.
D221_SERIES = 993_873_001
D221_VOLUME = 993_873_101
D221_GCD_ISSUE = 993_873_011
D221_CV_ISSUE = 993_873_201

#: Guard 1: the volume holds a second cv-only issue, so the series' one issue could be
#: either of them.
D221_TWO_SERIES = 993_873_002
D221_TWO_VOLUME = 993_873_102
D221_TWO_GCD = 993_873_012
D221_TWO_CV = (993_873_202, 993_873_203)

#: Guard 2: both dates readable and both disagreeing.
D221_OFF_SERIES = 993_873_003
D221_OFF_VOLUME = 993_873_103
D221_OFF_GCD = 993_873_013
D221_OFF_CV = 993_873_204

#: Guard 3: no date on either side that a person could compare.
D221_SILENT_SERIES = 993_873_004
D221_SILENT_VOLUME = 993_873_104
D221_SILENT_GCD = 993_873_014
D221_SILENT_CV = 993_873_205


def build_single_single_world(conn: psycopg.Connection) -> None:
    """Four paired volumes: the reported shape, and one volume per guard."""
    build_straggler_publisher(conn)
    with conn.cursor() as cur:
        cases = (
            # The reported shape: `[nn]`, key 1997-09-00, on sale 1997-07-16, against a
            # `#1` whose cover is 1997-07-01 and whose store date is the same 07-16.
            (D221_SERIES, "Synthetic JLA / WildC.A.T.s", D221_VOLUME, D221_GCD_ISSUE,
             stragglers.UNNUMBERED, "1997-09-00", "1997-07-16"),
            # Guard 1's series holds one issue too, so only the volume's count refuses.
            (D221_TWO_SERIES, "Synthetic Two Issues", D221_TWO_VOLUME, D221_TWO_GCD,
             "7", "1997-07-00", None),
            # Guard 2: cover and store both readable, both disagreeing.
            (D221_OFF_SERIES, "Synthetic Off Dates", D221_OFF_VOLUME, D221_OFF_GCD,
             "7", "1991-09-00", "1991-09-17"),
            # Guard 3: the dump's year-without-month and no store date at all.
            (D221_SILENT_SERIES, "Synthetic Silent Dates", D221_SILENT_VOLUME,
             D221_SILENT_GCD, "7", "2027-00-00", None),
        )
        for series_id, name, volume, gcd_issue, number, key_date, on_sale in cases:
            cur.execute(
                "insert into gcd.gcd_series (id, name, publisher_id, year_began) "
                "values (%s, %s, %s, 1997)",
                (series_id, name, D133_PUBLISHER),
            )
            cur.execute(
                "insert into gcd.gcd_issue "
                "(id, series_id, number, key_date, on_sale_date) "
                "values (%s, %s, %s, %s, %s)",
                (gcd_issue, series_id, number, key_date, on_sale),
            )
            cur.execute(
                "insert into cv.catalog_volume "
                "(cv_volume_id, name, publisher_name, start_year) "
                "values (%s, %s, 'Synthetic D221', 1997)",
                (volume, name),
            )
            cur.execute(
                "insert into volume_crosswalk "
                "(cv_volume_id, gcd_series_id, method, confidence, notes) "
                "values (%s, %s, 'exact', 0.90, 'fixture')",
                (volume, series_id),
            )
        cur.execute(
            "insert into cv.issue "
            "(cv_issue_id, cv_volume_id, issue_number, cover_date, store_date) "
            "values (%s, %s, '1', '1997-07-01', '1997-07-16')",
            (D221_CV_ISSUE, D221_VOLUME),
        )
        for cv_issue in D221_TWO_CV:
            cur.execute(
                "insert into cv.issue "
                "(cv_issue_id, cv_volume_id, issue_number, cover_date, store_date) "
                "values (%s, %s, '1', '1997-07-01', '1997-07-16')",
                (cv_issue, D221_TWO_VOLUME),
            )
        cur.execute(
            "insert into cv.issue "
            "(cv_issue_id, cv_volume_id, issue_number, cover_date, store_date) "
            "values (%s, %s, '1', '1997-07-01', '1997-07-16')",
            (D221_OFF_CV, D221_OFF_VOLUME),
        )
        cur.execute(
            "insert into cv.issue "
            "(cv_issue_id, cv_volume_id, issue_number, cover_date, store_date) "
            "values (%s, %s, '1', null, null)",
            (D221_SILENT_CV, D221_SILENT_VOLUME),
        )
    for volume in (D221_VOLUME, D221_TWO_VOLUME, D221_OFF_VOLUME, D221_SILENT_VOLUME):
        ensure_cv_issue_rows(conn, volume)


def written_pair(
    conn: psycopg.Connection, cv_issue_id: int
) -> tuple[int, str, float, str] | None:
    """The crosswalk row a pairing wrote: gcd issue, method, confidence, notes."""
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_issue_id, method, confidence, notes from issue_crosswalk "
            "where cv_issue_id = %s",
            (cv_issue_id,),
        )
        row = cur.fetchone()
    return (int(row[0]), row[1], float(row[2]), row[3]) if row else None


def test_d221_the_rematch_crosswalks_a_single_issue_volume_with_agreeing_dates(
    conn: psycopg.Connection,
) -> None:
    """The dump's own re-match pairs it — the caller `load_gcd --pair` reaches."""
    log_mark = request_log_mark(conn)
    try:
        build_single_single_world(conn)
        assert written_pair(conn, D221_CV_ISSUE) is None, "the fixture paired the issue"

        wrote = stragglers.reconcile(
            conn,
            [D221_VOLUME, D221_TWO_VOLUME, D221_OFF_VOLUME, D221_SILENT_VOLUME],
        )
        assert wrote["issue_rows"] == 1, wrote

        gcd_issue, method, confidence, notes = written_pair(conn, D221_CV_ISSUE)
        assert gcd_issue == D221_GCD_ISSUE
        # The row inherits the volume's method, and the evidence is one date, not two.
        assert (method, confidence) == ("exact", stragglers.ONE_DATE)
        assert "D221" in notes, notes
        assert "cover=no store=ok" in notes, notes

        # The canonical row knows its identity, which is what the page draws.
        with conn.cursor() as cur:
            cur.execute(
                "select gcd_issue_id from canonical_issue where cv_issue_id = %s",
                (D221_CV_ISSUE,),
            )
            assert cur.fetchone()[0] == D221_GCD_ISSUE

        # The three guards wrote nothing at all.
        for cv_issue in (*D221_TWO_CV, D221_OFF_CV, D221_SILENT_CV):
            assert written_pair(conn, cv_issue) is None, cv_issue
    finally:
        conn.rollback()
    assert not spent_since(conn, log_mark), "the straggler pass spent ComicVine budget"


def test_d221_a_fetch_on_the_paired_volume_links_it_too(conn: psycopg.Connection) -> None:
    """The other caller: `pair_after_fetch`, which reconciles before it says paired."""
    log_mark = request_log_mark(conn)
    try:
        build_single_single_world(conn)
        result = pairing.pair_after_fetch(conn, D221_VOLUME)
        # The volume row was already there, so the pass wrote nothing about the volume —
        # and the straggler that was waiting on it is linked anyway.
        assert (result.paired, result.decision) == (True, pairing.DECISION_PAIRED)
        assert written_pair(conn, D221_CV_ISSUE)[0] == D221_GCD_ISSUE
    finally:
        conn.rollback()
    assert not spent_since(conn, log_mark), "pairing spent ComicVine budget"


def test_d212_pairing_a_volume_also_gives_its_unnumbered_issue_an_identity(
    conn: psycopg.Connection,
) -> None:
    """D212: one click that pairs a volume links its `[2]`-numbered one-shot too.

    The owner's case end to end. Batman: The Vengeance of Bane II is unpaired; its only
    ComicVine issue is `#1` and the dump files the same issue as `[2]`. The volume name
    and year clear the gate, so `pair_after_fetch` pairs it — and before D212 it stopped
    there, because the straggler pass had already run while the volume still had no
    series, so the issue stayed cv-only and the page kept saying it had no identity.
    """
    log_mark = request_log_mark(conn)
    try:
        build_straggler_publisher(conn)
        # The series' year is the volume's, so the name tier passes as it does for the
        # owner's own pair (both 1995); `build_straggler_series` writes 1990.
        with conn.cursor() as cur:
            cur.execute(
                "insert into gcd.gcd_series (id, name, publisher_id, year_began) "
                "values (%s, %s, %s, 1995)",
                (D212_SERIES, "Synthetic Vengeance of Bane II", D133_PUBLISHER),
            )
        with conn.cursor() as cur:
            # The dump's single issue, numbered the bracket way: `[2]`, not `[nn]`.
            cur.execute(
                "insert into gcd.gcd_issue (id, series_id, number, key_date, on_sale_date) "
                "values (%s, %s, '[2]', '1995-10-00', '1995-08-17')",
                (D212_GCD_ISSUE, D212_SERIES),
            )
            cur.execute(
                "insert into cv.catalog_volume "
                "(cv_volume_id, name, publisher_name, start_year) "
                "values (%s, %s, 'Synthetic D133', 1995)",
                (D212_VOLUME, "Synthetic Vengeance of Bane II"),
            )
            cur.execute(
                "insert into cv.issue "
                "(cv_issue_id, cv_volume_id, issue_number, cover_date, store_date) "
                "values (%s, %s, '1', '1995-10-01', null)",
                (D212_CV_ISSUE, D212_VOLUME),
            )
        ensure_cv_issue_rows(conn, D212_VOLUME)
        assert crosswalk_row(conn, D212_VOLUME) is None, "the fixture paired the volume"
        assert unlinked_issues(conn, D212_VOLUME) == 1, "the fixture linked the issue"

        # One call — the route's own path, not a second pass somebody has to remember.
        result = pairing.pair_after_fetch(conn, D212_VOLUME)
        assert result.paired is True, result
        assert result.decision == pairing.DECISION_AUTO, result
        assert crosswalk_row(conn, D212_VOLUME) == (D212_SERIES, "exact")

        # The issue came with it: one crosswalk row, the D140/D212 confidence, and the
        # sentence that says which question was answered.
        with conn.cursor() as cur:
            cur.execute(
                "select gcd_issue_id, confidence, notes from issue_crosswalk "
                "where cv_issue_id = %s",
                (D212_CV_ISSUE,),
            )
            row = cur.fetchone()
        assert row is not None, "the unnumbered issue stayed cv-only"
        gcd_issue, confidence, notes = row
        assert gcd_issue == D212_GCD_ISSUE
        # The cover date agrees (1995-10 either side), so the row takes ONE_DATE; the
        # number-blind confidence is the floor for when neither date speaks.
        assert float(confidence) == stragglers.ONE_DATE
        assert "D140/D212" in notes, notes
        assert unlinked_issues(conn, D212_VOLUME) == 0

        # And the canonical row knows its identity, which is what the page draws.
        with conn.cursor() as cur:
            cur.execute(
                "select gcd_issue_id from canonical_issue where cv_issue_id = %s",
                (D212_CV_ISSUE,),
            )
            assert cur.fetchone()[0] == D212_GCD_ISSUE
    finally:
        conn.rollback()
    assert not spent_since(conn, log_mark), "pairing spent ComicVine budget"


def test_d212_a_manual_pick_also_links_the_unnumbered_issue(
    conn: psycopg.Connection,
) -> None:
    """D212: the click the owner actually makes links the issue in the same request.

    The runtime gate deliberately wants the whole name (`AUTO_NAME_SCORE`), and "Batman:
    Vengeance of Bane II" scores 0.833 against GCD's "...The Vengeance..." — so this
    volume is one a person has to pair. That click used to write the volume row and stop,
    leaving the issue with no identity; this pins that it now links both.
    """
    log_mark = request_log_mark(conn)
    try:
        build_straggler_publisher(conn)
        with conn.cursor() as cur:
            # Same name shape as the owner's case: GCD carries an extra "The", so the
            # name tier finds it but the runtime gate refuses it for a person to confirm.
            cur.execute(
                "insert into gcd.gcd_series (id, name, publisher_id, year_began) "
                "values (%s, %s, %s, 1995)",
                (D212_SERIES, "Synthetic The Vengeance of Bane II", D133_PUBLISHER),
            )
            cur.execute(
                "insert into gcd.gcd_issue (id, series_id, number, key_date, on_sale_date) "
                "values (%s, %s, '[2]', '1995-10-00', '1995-08-17')",
                (D212_GCD_ISSUE, D212_SERIES),
            )
            cur.execute(
                "insert into cv.catalog_volume "
                "(cv_volume_id, name, publisher_name, start_year) "
                "values (%s, %s, 'Synthetic D133', 1995)",
                (D212_VOLUME, "Synthetic Vengeance of Bane II"),
            )
            cur.execute(
                "insert into cv.issue "
                "(cv_issue_id, cv_volume_id, issue_number, cover_date, store_date) "
                "values (%s, %s, '1', '1995-10-01', null)",
                (D212_CV_ISSUE, D212_VOLUME),
            )
        ensure_cv_issue_rows(conn, D212_VOLUME)

        # The gate would refuse this one, which is why a person's pick is the path.
        planned = volumes.plan_volumes(conn, only=D212_VOLUME)
        assert pairing.verdict(volumes.build_plan(conn, planned)[0]) == (
            pairing.DECISION_REVIEW
        ), "the fixture must be a volume the gate refuses"

        result = volume_api.pair_with_gcd(conn, D212_VOLUME, D212_SERIES)
        assert result is not None, "the pick answered nothing"
        assert result.paired is True
        assert result.issues_crosswalked == 1, result

        with conn.cursor() as cur:
            cur.execute(
                "select gcd_issue_id from issue_crosswalk where cv_issue_id = %s",
                (D212_CV_ISSUE,),
            )
            row = cur.fetchone()
        assert row is not None, "the pick paired the volume but left the issue"
        assert row[0] == D212_GCD_ISSUE
        assert unlinked_issues(conn, D212_VOLUME) == 0
    finally:
        conn.rollback()
    assert not spent_since(conn, log_mark), "the pick spent ComicVine budget"


def test_d212e_pairing_a_volume_indexes_its_creators(
    conn: psycopg.Connection,
) -> None:
    """D212e: the issue's writers reach the Creators index in the same call.

    The owner's report: an issue with four writers appeared nowhere on the Creators page.
    `creator_issue` had no ComicVine rows for it, because `CREDITS_CV_SQL` keys on a
    `canonical_issue` that only exists once the crosswalk row is written — and nothing
    rebuilt the index afterwards. So a freshly paired volume's credits were invisible
    until somebody ran `python -m longbox.creators` by hand.
    """
    log_mark = request_log_mark(conn)
    try:
        build_straggler_publisher(conn)
        with conn.cursor() as cur:
            cur.execute(
                "insert into gcd.gcd_series (id, name, publisher_id, year_began) "
                "values (%s, %s, %s, 1995)",
                (D212_SERIES, "Synthetic Credit Index Run", D133_PUBLISHER),
            )
            cur.execute(
                "insert into gcd.gcd_issue (id, series_id, number, key_date) "
                "values (%s, %s, '1', '1995-10-00')",
                (D212_GCD_ISSUE, D212_SERIES),
            )
            cur.execute(
                "insert into cv.catalog_volume "
                "(cv_volume_id, name, publisher_name, start_year) "
                "values (%s, %s, 'Synthetic D133', 1995)",
                (D212_VOLUME, "Synthetic Credit Index Run"),
            )
            cur.execute(
                "insert into cv.issue "
                "(cv_issue_id, cv_volume_id, issue_number, cover_date) "
                "values (%s, %s, '1', '1995-10-01')",
                (D212_CV_ISSUE, D212_VOLUME),
            )
        # A writer the canonical index already knows, and one it does not.
        with conn.cursor() as cur:
            cur.execute(
                "select id, cv_creator_id from canonical_creator "
                "where cv_creator_id is not null order by id limit 1"
            )
            canonical_id, person_id = cur.fetchone()
            cur.execute(
                "insert into cv.issue_person (cv_issue_id, cv_person_id, role) "
                "values (%s, %s, 'writer') on conflict do nothing",
                (D212_CV_ISSUE, person_id),
            )
        ensure_cv_issue_rows(conn, D212_VOLUME)
        with conn.cursor() as cur:
            cur.execute(
                "select count(*) from creator_issue "
                "where gcd_issue_id = %s and source = 'comicvine'",
                (D212_GCD_ISSUE,),
            )
            assert cur.fetchone()[0] == 0, "the fixture already indexed the credits"

        result = pairing.pair_after_fetch(conn, D212_VOLUME)
        assert result.paired is True, result

        with conn.cursor() as cur:
            cur.execute(
                "select canonical_creator_id, role, source from creator_issue "
                "where gcd_issue_id = %s and source = 'comicvine'",
                (D212_GCD_ISSUE,),
            )
            rows = cur.fetchall()
        assert rows, "the pairing wrote the issue but left its writers unindexed"
        assert {row[0] for row in rows} == {canonical_id}
        assert {row[1] for row in rows} == {"writer"}
    finally:
        conn.rollback()
    assert not spent_since(conn, log_mark), "pairing spent ComicVine budget"


def test_d133_the_volume_row_comes_from_the_issue_majority(
    conn: psycopg.Connection,
) -> None:
    """A volume crosswalked one issue at a time gets its volume row from that vote."""
    log_mark = request_log_mark(conn)
    try:
        build_straggler_publisher(conn)
        build_straggler_series(conn, D133_OPEN_SERIES, "Synthetic Crosswalked Run")
        build_issue_majority_volume(
            conn,
            D133_OPEN_VOLUME,
            D133_OPEN_CV_ISSUES,
            (
                (D133_OPEN_SERIES, D133_OPEN_GCD_ISSUES[0]),
                (D133_OPEN_SERIES, D133_OPEN_GCD_ISSUES[1]),
            ),
        )
        assert crosswalk_row(conn, D133_OPEN_VOLUME) is None, "the fixture wrote a row"

        row = {
            plan.cv_volume_id: plan
            for plan in stragglers.plan_majorities(conn, D133_OPEN_VOLUME)
        }[D133_OPEN_VOLUME]
        assert (row.decision, row.gcd_series_id) == (
            stragglers.DERIVED,
            D133_OPEN_SERIES,
        )
        assert (row.total, row.share) == (2, 1.0)

        wrote = stragglers.apply_majorities(conn, [row])
        assert wrote["volumes"] == 1, wrote
        assert crosswalk_row(conn, D133_OPEN_VOLUME) == (
            D133_OPEN_SERIES,
            volumes.MANUAL_METHOD,
        )
        _, gcd_series = canonical_series_row(conn, D133_OPEN_VOLUME)
        assert gcd_series == D133_OPEN_SERIES
        assert unlinked_issues(conn, D133_OPEN_VOLUME) == 0

        with conn.cursor() as cur:
            cur.execute(
                "select notes from volume_crosswalk where cv_volume_id = %s",
                (D133_OPEN_VOLUME,),
            )
            notes = cur.fetchone()[0]
        assert notes == (
            f"volume-level: issue-majority 2/2 crosswalked issues in gcd {D133_OPEN_SERIES}"
        ), notes

        # A second run owes nothing: the row is written and the pass is idempotent.
        again = stragglers.apply_majorities(
            conn, stragglers.plan_majorities(conn, D133_OPEN_VOLUME)
        )
        assert again["volumes"] == 0, again
    finally:
        conn.rollback()
    assert not spent_since(conn, log_mark), "the majority pass spent ComicVine budget"


def test_d133_a_split_majority_and_a_taken_target_are_listed_not_written(
    conn: psycopg.Connection,
) -> None:
    """The two refusals, because a vote is only evidence when it is unanimous."""
    log_mark = request_log_mark(conn)
    try:
        build_straggler_publisher(conn)
        for series in D133_SPLIT_SERIES:
            build_straggler_series(conn, series, f"Synthetic Split {series}")
        build_straggler_series(conn, D133_TAKEN_SERIES, "Synthetic Taken Run")
        build_issue_majority_volume(
            conn,
            D133_SPLIT_VOLUME,
            D133_SPLIT_CV_ISSUES,
            (
                (D133_SPLIT_SERIES[0], D133_SPLIT_GCD_ISSUES[0]),
                (D133_SPLIT_SERIES[1], D133_SPLIT_GCD_ISSUES[1]),
            ),
        )
        build_issue_majority_volume(
            conn,
            D133_TAKEN_VOLUME,
            (D133_TAKEN_CV_ISSUE,),
            ((D133_TAKEN_SERIES, D133_TAKEN_GCD_ISSUE),),
        )
        # Another volume already holds that series, so the target is somebody else's.
        with conn.cursor() as cur:
            cur.execute(
                "insert into volume_crosswalk "
                "(cv_volume_id, gcd_series_id, method, confidence, notes) "
                "values (%s, %s, 'manual', 1.0, 'fixture holder')",
                (D133_VOLUME, D133_TAKEN_SERIES),
            )

        rows = {
            row.cv_volume_id: row
            for row in stragglers.plan_majorities(
                conn, [D133_SPLIT_VOLUME, D133_TAKEN_VOLUME]
            )
        }
        assert rows[D133_SPLIT_VOLUME].decision == stragglers.SPLIT
        assert rows[D133_SPLIT_VOLUME].gcd_series_id is None
        assert rows[D133_TAKEN_VOLUME].decision == stragglers.TAKEN

        wrote = stragglers.apply_majorities(conn, list(rows.values()))
        assert wrote == {"volumes": 0}, wrote
        assert crosswalk_row(conn, D133_SPLIT_VOLUME) is None
        assert crosswalk_row(conn, D133_TAKEN_VOLUME) is None
    finally:
        conn.rollback()
    assert not spent_since(conn, log_mark), "the refusal spent ComicVine budget"


def test_d133_the_fetch_hook_runs_both_passes_before_it_calls_a_volume_paired(
    conn: psycopg.Connection,
) -> None:
    """The hook, which is the half a report cannot see: `pair_after_fetch` reaches it."""
    log_mark = request_log_mark(conn)
    try:
        build_straggler_publisher(conn)
        build_straggler_series(conn, D133_OPEN_SERIES, "Synthetic Crosswalked Run")
        build_issue_majority_volume(
            conn,
            D133_OPEN_VOLUME,
            D133_OPEN_CV_ISSUES,
            (
                (D133_OPEN_SERIES, D133_OPEN_GCD_ISSUES[0]),
                (D133_OPEN_SERIES, D133_OPEN_GCD_ISSUES[1]),
            ),
        )
        assert pairing.already_paired(conn, D133_OPEN_VOLUME) is True
        result = pairing.pair_after_fetch(conn, D133_OPEN_VOLUME)
        assert result.decision == pairing.DECISION_PAIRED
        assert crosswalk_row(conn, D133_OPEN_VOLUME) == (
            D133_OPEN_SERIES,
            volumes.MANUAL_METHOD,
        )
    finally:
        conn.rollback()
    assert not spent_since(conn, log_mark), "the hook spent ComicVine budget"


# ---------------------------------------------------------------------------
# D167: one ComicVine volume, several GCD series of the same name.
# ---------------------------------------------------------------------------

#: The split family: two same-named series — a 1975 primary holding #1-#2 and a
#: 2005-2006 sibling holding #3-#4, the revival continuing the first run's numbering
#: (the real dump's shape, read-only). One ComicVine volume holding all four numbers
#: is cv 773's shape in miniature: the volume row must name the primary (the
#: majority, and where #1 lives) and the crosswalk must reach the sibling for the
#: two numbers the primary has no row for.
FIXTURE_SPLIT_VOLUME = 993824
FIXTURE_SPLIT_PRIMARY = 993922011
FIXTURE_SPLIT_SIBLING = 993922012
FIXTURE_SPLIT_GCD = GcdFamily(
    publisher_id=993922001,
    publisher_name="Longbox Synthetic Split Publisher",
    series_name="Longbox Synthetic Split Magazine",
    series=(
        (FIXTURE_SPLIT_PRIMARY, 1975, 1975),
        (FIXTURE_SPLIT_SIBLING, 2005, 2006),
    ),
    issues=(
        (993922101, FIXTURE_SPLIT_PRIMARY, "1", "1975-05-00"),
        (993922102, FIXTURE_SPLIT_PRIMARY, "2", "1975-07-01"),
        (993922103, FIXTURE_SPLIT_SIBLING, "3", "2005-08-00"),
        (993922104, FIXTURE_SPLIT_SIBLING, "4", "2005-11-00"),
    ),
)
FIXTURE_SPLIT_NAME = FIXTURE_SPLIT_GCD.series_name
FIXTURE_SPLIT_PUBLISHER = FIXTURE_SPLIT_GCD.publisher_name
FIXTURE_SPLIT_YEAR = 1975
FIXTURE_SPLIT_ISSUES = (
    (993824001, "1", "1975-05-00"),
    (993824002, "2", "1975-07-00"),
    (993824003, "3", "2005-08-00"),
    (993824004, "4", "2005-11-00"),
)

#: The two GCD series as the pure half sees them.
GIANT_SIZE_1975 = series(FIXTURE_SPLIT_PRIMARY, FIXTURE_SPLIT_NAME, 1975, 1975)
GIANT_SIZE_2005 = series(FIXTURE_SPLIT_SIBLING, FIXTURE_SPLIT_NAME, 2005, 2005)


def giant_size_catalogue(
    *items: volumes.Series,
) -> dict[str, tuple[volumes.Series, ...]]:
    """The volume's own publisher bucket: `catalogue` keys everything at DC."""
    return {normalise_publisher(FIXTURE_SPLIT_PUBLISHER): tuple(items)}


def giant_size_volume() -> volumes.PlannedVolume:
    issues = tuple(
        volumes.VolumeIssue(7000 + index, number, cover, None)
        for index, (_, number, cover) in enumerate(FIXTURE_SPLIT_ISSUES)
    )
    return volumes.PlannedVolume(
        FIXTURE_SPLIT_VOLUME,
        FIXTURE_SPLIT_NAME,
        FIXTURE_SPLIT_PUBLISHER,
        FIXTURE_SPLIT_YEAR,
        issues,
    )


def giant_size_rows() -> dict[int, tuple[volumes.SeriesIssue, ...]]:
    return {
        FIXTURE_SPLIT_PRIMARY: (
            volumes.SeriesIssue(1, "1", "1975-05-00", None, FIXTURE_SPLIT_PRIMARY),
            volumes.SeriesIssue(2, "2", "1975-07-00", None, FIXTURE_SPLIT_PRIMARY),
        ),
        FIXTURE_SPLIT_SIBLING: (
            volumes.SeriesIssue(3, "3", "2005-08-00", None, FIXTURE_SPLIT_SIBLING),
            volumes.SeriesIssue(4, "4", "2005-11-00", None, FIXTURE_SPLIT_SIBLING),
        ),
    }


def test_d167_a_number_the_primary_lacks_is_paired_into_the_same_named_sibling() -> None:
    """The policy, as a pure decision: 4 issues, 2 rows in each of the two series."""
    volume_ = giant_size_volume()
    rows = giant_size_rows()
    proposal = volumes.propose(
        volume_,
        giant_size_catalogue(GIANT_SIZE_1975, GIANT_SIZE_2005),
        frozenset(),
        rows[FIXTURE_SPLIT_PRIMARY],
        (),
        (volumes.Sibling(GIANT_SIZE_2005, rows[FIXTURE_SPLIT_SIBLING]),),
    )
    assert proposal.decision == volumes.DECISION_APPLY
    assert proposal.candidate is not None
    assert proposal.candidate.series.series_id == FIXTURE_SPLIT_PRIMARY
    assert len(proposal.pairs) == 4, "the volume did not pair every issue it holds"
    split = {pair.split_series_id for pair in proposal.pairs if pair.split_series_id}
    assert split == {FIXTURE_SPLIT_SIBLING}
    assert sum(1 for pair in proposal.pairs if pair.split_series_id) == 2
    assert (
        f"split volume: 2 in sibling series {FIXTURE_SPLIT_SIBLING}" in proposal.note
    )


def test_d167_a_differently_named_series_is_never_a_sibling() -> None:
    """A namesake of a different name is not a sibling, however the numbers line up."""
    volume_ = giant_size_volume()
    other = series(41879, "X-Men", 1991, 2001)
    assert (
        volumes.namesakes(giant_size_catalogue(GIANT_SIZE_1975, other), volume_, GIANT_SIZE_1975)
        == ()
    )
    # And the primary is never its own sibling.
    assert (
        volumes.namesakes(giant_size_catalogue(GIANT_SIZE_1975), volume_, GIANT_SIZE_1975)
        == ()
    )


def test_d167_the_split_never_reuses_a_row_the_primary_claimed() -> None:
    """A GCD row serves one ComicVine issue: the primary's claim is not re-offered."""
    volume_ = giant_size_volume()
    rows = giant_size_rows()
    paired = volumes.pair_issues(volume_.issues, rows[FIXTURE_SPLIT_PRIMARY])
    assert len(paired) == 2
    # The sibling is handed the primary's own rows: nothing may double-claim them.
    extra = volumes.split_pairs(
        volume_.issues,
        paired,
        (volumes.Sibling(GIANT_SIZE_2005, rows[FIXTURE_SPLIT_PRIMARY]),),
    )
    assert extra == (), "a row the primary had already claimed was paired twice"


def test_d167_the_primary_is_the_majority_else_where_number_one_lives() -> None:
    """Both rules, in the owner's order: most issues first, then the series with #1."""
    volume_ = giant_size_volume()
    rows = giant_size_rows()
    tier = (
        volumes.Candidate(GIANT_SIZE_1975, 1.0, volumes.NAME_TIER, volumes.YEAR_START),
        volumes.Candidate(GIANT_SIZE_2005, 1.0, volumes.NAME_TIER, volumes.YEAR_WINDOW),
    )
    # Both hold two of the volume's numbers: the tie goes to the series with #1.
    assert volumes.split_primary(volume_, tier, rows) == tier[0]
    # Two numbers in the second series and one in the first: the majority decides.
    lopsided = {
        FIXTURE_SPLIT_PRIMARY: rows[FIXTURE_SPLIT_PRIMARY][:1],
        FIXTURE_SPLIT_SIBLING: (
            rows[FIXTURE_SPLIT_SIBLING][0],
            rows[FIXTURE_SPLIT_SIBLING][1],
            volumes.SeriesIssue(9, "2", "2005-07-00", None, FIXTURE_SPLIT_SIBLING),
        ),
    }
    assert volumes.split_primary(volume_, tier, lopsided) == tier[1]
    # One namesake holding everything and the other nothing is D127's modal, not a split.
    assert (
        volumes.split_primary(
            volume_,
            tier,
            {
                FIXTURE_SPLIT_PRIMARY: rows[FIXTURE_SPLIT_PRIMARY],
                FIXTURE_SPLIT_SIBLING: (),
            },
        )
        is None
    )


def test_d167_a_volume_spanning_two_same_named_series_crosswalks_into_both(
    conn: psycopg.Connection,
) -> None:
    """The write half: one volume row naming the primary, issue rows in both series."""
    log_mark = request_log_mark(conn)
    try:
        seed_gcd_family(conn, FIXTURE_SPLIT_GCD)
        build_fixture_volume(
            conn,
            FIXTURE_SPLIT_VOLUME,
            FIXTURE_SPLIT_NAME,
            FIXTURE_SPLIT_PUBLISHER,
            FIXTURE_SPLIT_YEAR,
            FIXTURE_SPLIT_ISSUES,
        )
        planned = volumes.plan_volumes(conn, only=FIXTURE_SPLIT_VOLUME)
        assert [item.cv_volume_id for item in planned] == [FIXTURE_SPLIT_VOLUME]
        proposals = volumes.build_plan(conn, planned)
        assert len(proposals) == 1
        proposal = proposals[0]
        assert proposal.applies, f"the split volume was not paired: {proposal.decision}"
        assert proposal.candidate is not None
        assert proposal.candidate.series.series_id == FIXTURE_SPLIT_PRIMARY
        assert len(proposal.pairs) == len(FIXTURE_SPLIT_ISSUES)

        report = volumes.apply(conn, proposals)
        assert report["volumes"] == 1
        assert report["issues"] == len(FIXTURE_SPLIT_ISSUES)

        assert crosswalk_row(conn, FIXTURE_SPLIT_VOLUME) == (
            FIXTURE_SPLIT_PRIMARY,
            "exact",
        )
        assert paired_issue_count(conn, FIXTURE_SPLIT_VOLUME, FIXTURE_SPLIT_PRIMARY) == 2
        assert paired_issue_count(conn, FIXTURE_SPLIT_VOLUME, FIXTURE_SPLIT_SIBLING) == 2
        assert unlinked_issues(conn, FIXTURE_SPLIT_VOLUME) == 0

        # The note on the sibling's rows says how they got there.
        with conn.cursor() as cur:
            cur.execute(
                """
                select g.series_id, ic.notes
                from issue_crosswalk ic
                join gcd.gcd_issue g on g.id = ic.gcd_issue_id
                join cv.issue i on i.cv_issue_id = ic.cv_issue_id
                where i.cv_volume_id = %s
                """,
                (FIXTURE_SPLIT_VOLUME,),
            )
            notes = {int(row[0]): row[1] for row in cur.fetchall()}
        assert (
            f"split volume: number in sibling series {FIXTURE_SPLIT_SIBLING}"
            in notes[FIXTURE_SPLIT_SIBLING]
        )
        assert "number+date inside a paired volume" in notes[FIXTURE_SPLIT_PRIMARY]
    finally:
        conn.rollback()

    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from cv.catalog_volume where cv_volume_id = %s",
            (FIXTURE_SPLIT_VOLUME,),
        )
        assert cur.fetchone()[0] == 0, "the rolled-back fixture volume is still there"
    spent = spent_since(conn, log_mark)
    assert not spent, f"the split pairing spent ComicVine budget: {spent}"
