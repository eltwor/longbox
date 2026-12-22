from __future__ import annotations

from longbox.matching.regression import Baselines, Snapshot, regression_failures


def snapshot(**overrides) -> Snapshot:
    values = {
        "shelf_rows": 4600,
        "shelf_matched": 4592,
        "gold_claims": 48,
        "gold_correct": 48,
        "gold_precision": 1.0,
        "unmatched_rows": 8,
        "unmatched_with_reason": 8,
    }
    values.update(overrides)
    return Snapshot(**values)


def test_baseline_passes() -> None:
    assert regression_failures(snapshot()) == []


def test_shelf_coverage_drop_fails() -> None:
    failures = regression_failures(snapshot(shelf_matched=4591))
    assert any("shelf coverage dropped" in failure for failure in failures)


def test_precision_drop_fails() -> None:
    failures = regression_failures(snapshot(gold_precision=0.98))
    assert any("gold precision dropped" in failure for failure in failures)


def test_missing_reason_fails() -> None:
    failures = regression_failures(snapshot(unmatched_with_reason=3))
    assert any("missing a reason" in failure for failure in failures)


def test_no_unmatched_rows_counts_as_full_reason_coverage() -> None:
    assert (
        regression_failures(snapshot(unmatched_rows=0, unmatched_with_reason=0)) == []
    )


def test_custom_baseline_is_respected() -> None:
    lower = Baselines(
        shelf_matched=4000, gold_precision=0.95, unmatched_reason_share=0.5
    )
    assert (
        regression_failures(snapshot(shelf_matched=4100, gold_precision=0.96), lower)
        == []
    )
