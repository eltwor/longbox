"""D67 done-check: the review report, from a fixture, with no database."""

from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path


from longbox import character_merge as merge

JON = 29228862
CLARK = 29207302


def row(
    canonical_id: int,
    name: str,
    disambiguation: str | None,
    *,
    gcd: int | None = None,
    shelf: int = 0,
    catalog: int = 0,
    read: int = 0,
) -> merge.Character:
    return merge.Character(
        id=canonical_id,
        gcd_id=gcd,
        cv_id=None,
        name=name,
        disambiguation=disambiguation,
        catalog=catalog,
        shelf=shelf,
        read=read,
    )


JON_OWN = row(JON, "Jon Kent", "Lois and Clark's son", gcd=6558)
JON_MEMBERS = [
    row(JON, "Superman", "Jon Kent, Lois and Clark's son", gcd=6557),
    row(JON, "Superman", "DC, Jon Kent", gcd=44072),
    row(JON, "Superboy", "Jon Kent, Lois and Clark's son", gcd=17940),
]
CLARK_OWN = row(CLARK, "Clark Kent", "Superman / Superman / Superboy", gcd=7321)
CLARK_MEMBERS = [
    row(CLARK, "Superman", "Gary Frank; Clark Kent / Kal-El", gcd=6053),
]


def proposal(
    member: merge.Character, keep: merge.Character, person: str, decision: str = "auto"
) -> merge.Proposal:
    return merge.Proposal(
        member=member,
        keep=keep,
        decision=decision,
        method="person",
        confidence=merge.CONFIDENCE_PERSON,
        reason=f"person: {person}",
        person=person,
    )


def fixture() -> tuple[merge.Plan, dict[int, dict[str, int]], dict[str, Counter[str]]]:
    """The two persons, their merged counts, and who each name belongs to."""
    plan = merge.Plan(
        proposals=[
            proposal(JON_OWN, JON_OWN, "jon kent", decision="keep"),
            *[proposal(member, JON_OWN, "jon kent") for member in JON_MEMBERS],
            proposal(CLARK_OWN, CLARK_OWN, "clark kent", decision="keep"),
            *[proposal(member, CLARK_OWN, "clark kent") for member in CLARK_MEMBERS],
        ],
        persons=[
            merge.Person("clark kent", "Clark Kent", CLARK),
            merge.Person("jon kent", "Jon Kent", JON),
        ],
    )
    counts = {
        JON: {"shelf": 29, "catalog": 179, "read": 29},
        CLARK: {"shelf": 430, "catalog": 822, "read": 383},
    }
    # "Superman" mostly belongs to Clark Kent; "Superboy" and "Jon Kent" to Jon.
    owners = {
        "superman": Counter({"clark kent": 6, "jon kent": 3}),
        "superboy": Counter({"jon kent": 3}),
        "jon kent": Counter({"jon kent": 4}),
        "clark kent": Counter({"clark kent": 5}),
    }
    return plan, counts, owners


def test_the_groo_superman_row_is_flagged_to_its_readers() -> None:
    plan, counts, owners = fixture()
    records = merge.review_rows(plan, counts, owners)

    # Clark has the most shelf appearances, so his block comes first.
    assert [record.person_name for record in records] == ["Clark Kent", "Jon Kent"] + [
        "Jon Kent"
    ] * 2
    assert next(record.person_id for record in records) == CLARK

    by_gcd = {record.member.gcd_id: record for record in records}
    # The case the owner reported: a row named "Superman" inside Jon Kent's family.
    groo = by_gcd[6557]
    assert groo.suspicious, "the Groo-era Superman row was not flagged"
    assert "Clark Kent" in groo.suspicion
    assert "6 of the 9 rows" in groo.suspicion
    # And the son's own Superman row is flagged by the same rule — the reviewer
    # decides, which is what a review list is for.
    assert by_gcd[44072].suspicious
    # A persona the name belongs to Jon Kent's is not flagged: "Superboy" is his.
    assert not by_gcd[17940].suspicious
    # Clark's Superman row is his own name: nothing to review.
    assert not by_gcd[6053].suspicious
    # The person's own row is the entry, not a decision about it.
    assert 6558 not in by_gcd and 7321 not in by_gcd

    # Suspects sort first inside a block, so a reader who stops after a line sees them.
    jon_rows = [record for record in records if record.person_id == JON]
    assert [record.suspicious for record in jon_rows] == [True, True, False]


def test_the_limit_caps_persons_not_rows() -> None:
    plan, counts, owners = fixture()
    records = merge.review_rows(plan, counts, owners, limit=1)
    assert {record.person_id for record in records} == {CLARK}
    assert len(records) == 1

    everything = merge.review_rows(plan, counts, owners, limit=0)
    assert everything == []


def test_the_review_csv_carries_the_flag_and_the_columns(tmp_path: Path) -> None:
    plan, counts, owners = fixture()
    records = merge.review_rows(plan, counts, owners)
    path = tmp_path / "review" / "character-review.csv"
    assert merge.write_review(path, records) == len(records)

    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert tuple(reader.fieldnames or ()) == merge.REVIEW_COLUMNS
        written = list(reader)

    assert len(written) == len(records)
    flagged = [item for item in written if item["suspicious"] == "yes"]
    assert {item["member_gcd_id"] for item in flagged} == {"6557", "44072"}
    groo = next(item for item in written if item["member_gcd_id"] == "6557")
    assert groo["person_name"] == "Jon Kent"
    assert groo["shelf"] == "29"
    assert groo["member_name"] == "Superman"
    assert groo["method"] == "person"
    assert groo["confidence"] == "1.000"
    assert "Jon Kent" in groo["suspicion"]
    assert all(item["suspicious"] == "" for item in written if item["member_gcd_id"] == "6053")


def test_the_table_prints_each_person_once() -> None:
    plan, counts, owners = fixture()
    table = merge.review_table(merge.review_rows(plan, counts, owners))
    assert table.count("Clark Kent (29207302)") == 1
    assert table.count("Jon Kent (29228862)") == 1
    assert "shelf" in table
    assert any(line.strip().startswith("^ named") for line in table.splitlines())


# ---------------------------------------------------------------------------
# D75: GCD's own relations, read as evidence and never as a verdict.
# ---------------------------------------------------------------------------


def link(kind: int, source: int, target: int) -> merge.Link:
    return merge.Link(relation_type=kind, source=source, target=target)


def plain(canonical_id: int, gcd: int, name: str, disambiguation: str | None) -> merge.Character:
    return row(canonical_id, name, disambiguation, gcd=gcd)


def test_an_alias_of_fold_joins_two_rows_filed_the_same_way() -> None:
    """`alias of` on rows with the same identity is one person, filed twice."""
    rows = [
        plain(1, 500, "Superman", "Clark Kent / Kal-El"),
        plain(2, 501, "Superman", "Clark Kent / Kal-El / Kal-L"),
    ]
    folds = merge.relation_folds(rows, [link(2, 500, 501)], {}, {})
    assert [(fold.member, fold.keep) for fold in folds] == [(2, 1)]
    assert "alias of" in folds[0].reason


def test_the_identity_also_held_by_link_never_folds() -> None:
    """The mantle is not the man: Iron Man is worn by Tony Stark and by Jim Rhodes."""
    rows = [
        plain(1, 2497, "Iron Man", "Tony Stark"),
        plain(2, 2499, "Iron Man", "Jim Rhodes"),
    ]
    assert merge.relation_folds(rows, [link(4, 2497, 2499)], {}, {}) == []


def test_a_different_version_or_universe_never_folds() -> None:
    rows = [
        plain(1, 700, "Spider-Man", "Peter Parker, Earth-616"),
        plain(2, 701, "Spider-Man", "Peter Parker, Earth-1610"),
    ]
    for kind in (3, 5, 6):
        assert merge.relation_folds(rows, [link(kind, 700, 701)], {}, {}) == []


def test_a_republished_chain_resolves_to_the_live_target() -> None:
    """6557 "republished as" 44072 is one row; a dead row in between changes nothing."""
    rows = [
        plain(1, 44072, "Superman", "DC, Jon Kent"),
        plain(2, 6557, "Superman", "Jon Kent, Lois and Clark's son"),
    ]
    links = [link(1, 6557, 44072)]
    folds = merge.relation_folds(rows, links, {}, {})
    assert [(fold.member, fold.keep) for fold in folds] == [(2, 1)]


def test_a_row_with_no_identity_never_bridges_two_families() -> None:
    """"Green Lantern" with nothing else says who it is not, not who it is."""
    rows = [
        plain(1, 900, "Green Lantern", "Hal Jordan"),
        plain(2, 901, "Green Lantern", "John Stewart of Earth, Sector 2814"),
        plain(3, 902, "Green Lantern", None),
    ]
    links = [link(2, 902, 900), link(2, 902, 901)]
    assert merge.relation_folds(rows, links, {}, {}) == []
    # ... and with a single answer it follows it.
    one = merge.relation_folds(rows[:2] + [rows[2]], [link(2, 900, 902)], {}, {})
    assert [(fold.member, fold.keep) for fold in one] == [(3, 1)]


def test_the_owner_still_has_the_last_word_over_a_relation_fold() -> None:
    """`never_merge` is applied after the relations, so a fold can always be undone."""
    joint = plain(1, 500, "Superman", "Clark Kent / Kal-El")
    twice = plain(2, 501, "Superman", "Clark Kent / Kal-El / Kal-L")
    never = merge.Overrides(merge={}, never={501: (1, "different editors' filings")})
    plan = merge.propose([joint, twice], frozenset(), never, [link(2, 500, 501)])
    verdict = next(p for p in plan.proposals if p.member.gcd_id == 501)
    assert verdict.decision == "needs review"
    assert verdict.override == "never_merge"
    assert "different editors' filings" in verdict.reason

    folded = merge.propose([joint, twice], frozenset(), merge.Overrides({}, {}), [link(2, 500, 501)])
    verdict = next(p for p in folded.proposals if p.member.gcd_id == 501)
    assert (verdict.method, verdict.decision) == ("relation", "auto")
    assert verdict.keep.id == 1
    assert verdict.confidence == merge.CONFIDENCE_RELATION
