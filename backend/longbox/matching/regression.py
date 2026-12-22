"""Regression gate for the quality metrics, baselined at M6.

Shelf coverage and unmatched-reason coverage are absolute invariants; gold
precision must stay at its baseline. The gate is run by every later milestone
after the matcher writes the crosswalk.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Baselines:
    # Rebaselined at M7: dump B removes four issues that the crosswalk pointed
    # at, so 4,592 valid claims is the maximum against the current catalog.
    shelf_rows: int = 4600
    shelf_matched: int = 4592
    gold_precision: float = 1.0
    unmatched_reason_share: float = 1.0


@dataclass(frozen=True)
class Snapshot:
    shelf_rows: int
    shelf_matched: int
    gold_claims: int
    gold_correct: int
    gold_precision: float
    unmatched_rows: int
    unmatched_with_reason: int

    @property
    def unmatched_reason_share(self) -> float:
        if not self.unmatched_rows:
            return 1.0
        return self.unmatched_with_reason / self.unmatched_rows


def regression_failures(
    snapshot: Snapshot, baselines: Baselines = Baselines()
) -> list[str]:
    failures: list[str] = []
    if snapshot.shelf_matched < baselines.shelf_matched:
        failures.append(
            f"shelf coverage dropped: {snapshot.shelf_matched}/{snapshot.shelf_rows} "
            f"vs baseline {baselines.shelf_matched}/{baselines.shelf_rows}"
        )
    if snapshot.gold_precision + 1e-9 < baselines.gold_precision:
        failures.append(
            f"gold precision dropped: {snapshot.gold_precision:.1%} "
            f"vs baseline {baselines.gold_precision:.1%}"
        )
    if snapshot.unmatched_reason_share + 1e-9 < baselines.unmatched_reason_share:
        failures.append(
            "unmatched rows missing a reason: "
            f"{snapshot.unmatched_rows - snapshot.unmatched_with_reason}"
        )
    return failures
