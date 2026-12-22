"""Manual crosswalk seeds. The user's own edits are the highest authority."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

COLUMNS = (
    "kind",
    "cv_issue_id",
    "cv_volume_id",
    "gcd_issue_id",
    "gcd_series_id",
    "note",
)


class ManualSeedError(ValueError):
    """A manual crosswalk row is malformed or contradictory."""


@dataclass(frozen=True, slots=True)
class ManualIssue:
    cv_issue_id: int
    gcd_issue_id: int
    gcd_series_id: int | None
    note: str


@dataclass(frozen=True, slots=True)
class ManualVolume:
    cv_volume_id: int
    gcd_series_id: int
    note: str


@dataclass(frozen=True, slots=True)
class ManualSeeds:
    issues: dict[int, ManualIssue]
    volumes: dict[int, ManualVolume]


def _int(row: dict[str, str], column: str, path: Path, line: int) -> int | None:
    value = (row.get(column) or "").strip()
    if not value:
        return None
    if not value.isdigit():
        raise ManualSeedError(
            f"{path}:{line}: {column!r} is not a positive integer: {value!r}"
        )
    return int(value)


def load_manual_seeds(path: Path) -> ManualSeeds:
    issues: dict[int, ManualIssue] = {}
    volumes: dict[int, ManualVolume] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [
            column for column in COLUMNS if column not in (reader.fieldnames or [])
        ]
        if missing:
            raise ManualSeedError(f"{path}: missing columns: {', '.join(missing)}")
        for row in reader:
            line = reader.line_num
            kind = (row.get("kind") or "").strip().lower()
            note = " ".join((row.get("note") or "").split())
            if kind == "issue":
                cv_issue_id = _int(row, "cv_issue_id", path, line)
                gcd_issue_id = _int(row, "gcd_issue_id", path, line)
                if cv_issue_id is None or gcd_issue_id is None:
                    raise ManualSeedError(
                        f"{path}:{line}: an issue seed needs cv_issue_id and gcd_issue_id"
                    )
                if cv_issue_id in issues:
                    raise ManualSeedError(
                        f"{path}:{line}: duplicate cv_issue_id {cv_issue_id}"
                    )
                issues[cv_issue_id] = ManualIssue(
                    cv_issue_id=cv_issue_id,
                    gcd_issue_id=gcd_issue_id,
                    gcd_series_id=_int(row, "gcd_series_id", path, line),
                    note=note,
                )
            elif kind == "volume":
                cv_volume_id = _int(row, "cv_volume_id", path, line)
                gcd_series_id = _int(row, "gcd_series_id", path, line)
                if cv_volume_id is None or gcd_series_id is None:
                    raise ManualSeedError(
                        f"{path}:{line}: a volume seed needs cv_volume_id and gcd_series_id"
                    )
                if cv_volume_id in volumes:
                    raise ManualSeedError(
                        f"{path}:{line}: duplicate cv_volume_id {cv_volume_id}"
                    )
                volumes[cv_volume_id] = ManualVolume(
                    cv_volume_id=cv_volume_id,
                    gcd_series_id=gcd_series_id,
                    note=note,
                )
            else:
                raise ManualSeedError(f"{path}:{line}: unknown seed kind {kind!r}")
    return ManualSeeds(issues, volumes)
