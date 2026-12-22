from __future__ import annotations

from pathlib import Path

import pytest
from longbox.matching.manual import ManualSeedError, load_manual_seeds

HEADER = "kind,cv_issue_id,cv_volume_id,gcd_issue_id,gcd_series_id,note\n"


def write_seed(path: Path, body: str) -> Path:
    path.write_text(HEADER + body, encoding="utf-8")
    return path


def test_reads_issue_and_volume_seeds(tmp_path: Path) -> None:
    path = write_seed(
        tmp_path / "seeds.csv",
        "volume,,17,,23,pinned series\nissue,99,17,456,23,cross-series row\n",
    )
    seeds = load_manual_seeds(path)
    assert seeds.volumes[17].gcd_series_id == 23
    assert seeds.volumes[17].note == "pinned series"
    assert seeds.issues[99].gcd_issue_id == 456
    assert seeds.issues[99].gcd_series_id == 23


def test_missing_columns_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad.csv"
    path.write_text("kind,cv_issue_id\n", encoding="utf-8")
    with pytest.raises(ManualSeedError, match="missing columns"):
        load_manual_seeds(path)


def test_unknown_kind_is_rejected(tmp_path: Path) -> None:
    path = write_seed(tmp_path / "bad.csv", "series,1,2,3,4,\n")
    with pytest.raises(ManualSeedError, match="unknown seed kind"):
        load_manual_seeds(path)


def test_non_numeric_id_is_rejected(tmp_path: Path) -> None:
    path = write_seed(tmp_path / "bad.csv", "issue,abc,2,3,4,\n")
    with pytest.raises(ManualSeedError, match="not a positive integer"):
        load_manual_seeds(path)


def test_duplicate_issue_seed_is_rejected(tmp_path: Path) -> None:
    path = write_seed(tmp_path / "bad.csv", "issue,1,,2,,\nissue,1,,3,,\n")
    with pytest.raises(ManualSeedError, match="duplicate cv_issue_id"):
        load_manual_seeds(path)
