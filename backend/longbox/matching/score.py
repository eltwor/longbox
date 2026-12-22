"""Score the crosswalk against fixtures/gold.csv.

The classification is shared by `scripts/score_gold.py` and the regression
gate so both count a claim the same way.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

STRATA = ("easy", "hard", "edge", "fresh")
REASONS = ("not_in_gcd", "not_yet", "ambiguous")


@dataclass(slots=True)
class Stats:
    rows: int = 0
    expected_match: int = 0
    claims: int = 0
    correct: int = 0
    wrong: int = 0
    unverifiable: int = 0
    missed: int = 0
    false_positive: int = 0

    @property
    def coverage(self) -> float:
        return self.claims / self.rows if self.rows else 0.0

    @property
    def judged(self) -> int:
        return self.correct + self.wrong + self.false_positive

    @property
    def precision(self) -> float:
        return self.correct / self.judged if self.judged else 0.0


@dataclass(slots=True)
class Report:
    stats: dict[str, Stats] = field(default_factory=dict)
    details: list[str] = field(default_factory=list)


def read_gold(path: Path) -> list[dict[str, str]]:
    return list(csv.DictReader(path.open(encoding="utf-8")))


def read_shelf_ids(path: Path) -> list[int]:
    ids = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            ids.append(json.loads(line)["issue_id"])
    return ids


def load_claims(conn: psycopg.Connection) -> dict[int, dict]:
    with conn.cursor() as cur:
        cur.execute(
            "select cw.cv_issue_id, cw.gcd_issue_id, cw.method, cw.confidence, i.series_id "
            "from issue_crosswalk cw left join gcd.gcd_issue i on i.id = cw.gcd_issue_id "
            "where cw.orphaned_at is null"
        )
        return {
            row[0]: {
                "gcd_issue_id": row[1],
                "method": row[2],
                "confidence": float(row[3]),
                "series_id": row[4],
            }
            for row in cur.fetchall()
        }


def load_orphans(conn: psycopg.Connection) -> dict[int, int]:
    with conn.cursor() as cur:
        cur.execute(
            "select cv_issue_id, gcd_issue_id from issue_crosswalk "
            "where orphaned_at is not null"
        )
        return {row[0]: row[1] for row in cur.fetchall()}


def load_unmatched_reasons(conn: psycopg.Connection) -> dict[int, tuple[str, str]]:
    with conn.cursor() as cur:
        cur.execute("select cv_issue_id, reason, notes from issue_unmatched")
        return {row[0]: (row[1], row[2]) for row in cur.fetchall()}


def classify(
    gold_rows: list[dict[str, str]], claims: dict[int, dict], include_manual: bool
) -> Report:
    report = Report()
    for stratum in STRATA:
        report.stats[stratum] = Stats()
    report.stats["overall"] = Stats()

    for gold in gold_rows:
        stratum = gold["stratum"]
        cv_issue_id = int(gold["cv_issue_id"])
        expected_outcome = gold["expected_outcome"]
        expected_issue = (
            int(gold["expected_gcd_issue_id"])
            if gold["expected_gcd_issue_id"]
            else None
        )
        expected_series = (
            int(gold["expected_gcd_series_id"])
            if gold["expected_gcd_series_id"]
            else None
        )
        claim = claims.get(cv_issue_id)
        if claim is not None and claim["method"] == "manual" and not include_manual:
            claim = None

        for bucket in (report.stats[stratum], report.stats["overall"]):
            bucket.rows += 1
            if expected_outcome == "match":
                bucket.expected_match += 1

        if expected_outcome == "match":
            if claim is None:
                for bucket in (report.stats[stratum], report.stats["overall"]):
                    bucket.missed += 1
                report.details.append(
                    f"MISS {stratum} cv={cv_issue_id} {gold['cv_volume_name']} "
                    f"#{gold['cv_issue_number']} expected={expected_issue or expected_series}"
                )
                continue
            for bucket in (report.stats[stratum], report.stats["overall"]):
                bucket.claims += 1
            if expected_issue is not None:
                if claim["gcd_issue_id"] == expected_issue:
                    for bucket in (report.stats[stratum], report.stats["overall"]):
                        bucket.correct += 1
                else:
                    for bucket in (report.stats[stratum], report.stats["overall"]):
                        bucket.wrong += 1
                    report.details.append(
                        f"WRONG {stratum} cv={cv_issue_id} {gold['cv_volume_name']} "
                        f"#{gold['cv_issue_number']} claimed={claim['gcd_issue_id']} "
                        f"expected={expected_issue} method={claim['method']}"
                    )
            elif expected_series is not None and claim["series_id"] == expected_series:
                for bucket in (report.stats[stratum], report.stats["overall"]):
                    bucket.unverifiable += 1
                report.details.append(
                    f"UNVERIFIABLE {stratum} cv={cv_issue_id} claimed issue "
                    f"{claim['gcd_issue_id']} in expected series {expected_series}; gold has no issue id"
                )
            else:
                for bucket in (report.stats[stratum], report.stats["overall"]):
                    bucket.wrong += 1
                report.details.append(
                    f"WRONG-SERIES {stratum} cv={cv_issue_id} claimed series "
                    f"{claim['series_id']} expected={expected_series}"
                )
        else:
            if claim is None:
                continue
            for bucket in (report.stats[stratum], report.stats["overall"]):
                bucket.claims += 1
                bucket.false_positive += 1
            report.details.append(
                f"FALSE-POSITIVE {stratum} cv={cv_issue_id} {gold['cv_volume_name']} "
                f"#{gold['cv_issue_number']} claimed={claim['gcd_issue_id']} "
                f"expected={gold['expected_reason']} method={claim['method']}"
            )
    return report


def print_report(label: str, report: Report) -> None:
    print(f"\n{label}")
    print(
        f"{'stratum':8} {'rows':>5} {'exp':>4} {'claims':>6} {'ok':>4} {'wrong':>5} "
        f"{'unver':>5} {'miss':>4} {'fp':>3} {'cover':>7} {'prec':>7}"
    )
    for stratum, stats in report.stats.items():
        print(
            f"{stratum:8} {stats.rows:5d} {stats.expected_match:4d} {stats.claims:6d} "
            f"{stats.correct:4d} {stats.wrong:5d} {stats.unverifiable:5d} {stats.missed:4d} "
            f"{stats.false_positive:3d} {stats.coverage:7.1%} {stats.precision:7.1%}"
        )
    for line in report.details:
        print("  ", line)
