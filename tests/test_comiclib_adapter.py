from __future__ import annotations

import json
from pathlib import Path

import pytest
from longbox.ingest.comiclib import (
    ShelfFormatError,
    read_shelf,
    read_shelf_jsonl,
    write_shelf,
)

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "comiclib-sample.csv"


def test_fixture_yields_one_row_per_item() -> None:
    batch = read_shelf(FIXTURE)
    assert batch.rows_read == 8
    assert len(batch.issues) == 8
    assert batch.duplicates_dropped == 0


def test_issue_number_stays_a_string() -> None:
    numbers = [issue.issue_number for issue in read_shelf(FIXTURE).issues]
    assert numbers[1] == "1.5"
    assert numbers[2] == "616a"
    assert "23.10" in numbers and "23.1" in numbers
    assert numbers[-1] == "1000000"


def test_text_is_collapsed_and_blanks_are_null() -> None:
    issues = {issue.issue_id: issue for issue in read_shelf(FIXTURE).issues}
    assert issues[4].issue_name is None
    assert issues[4].writers == ("Ada Example",)
    assert issues[7].issue_name is None
    assert issues[7].writers == ()
    assert issues[6].issue_name == "Spaced Title"
    assert issues[6].writers == ("Ada Example", "Ben Sample")


def test_blank_dates_are_null_and_present_dates_survive() -> None:
    issues = {issue.issue_id: issue for issue in read_shelf(FIXTURE).issues}
    assert issues[2].store_date is None
    assert issues[2].cover_date.isoformat() == "2020-04-01"
    assert issues[3].cover_date is None
    assert issues[1].store_date.isoformat() == "2020-01-08"


def test_record_shape_is_stable() -> None:
    record = read_shelf(FIXTURE).issues[0].to_record()
    assert list(record) == [
        "issue_id",
        "volume_id",
        "issue_number",
        "publisher",
        "volume_name",
        "volume_start_year",
        "store_date",
        "cover_date",
        "issue_name",
        "writers",
    ]
    assert record["issue_number"] == "1"
    assert record["store_date"] == "2020-01-08"
    assert record["writers"] == ["Ada Example", "Ben Sample"]


def test_writing_twice_is_byte_stable(tmp_path: Path) -> None:
    first = tmp_path / "first.jsonl"
    second = tmp_path / "second.jsonl"
    write_shelf(read_shelf(FIXTURE).issues, first)
    write_shelf(read_shelf(FIXTURE).issues, second)
    assert first.read_bytes() == second.read_bytes()


def test_output_lines_are_exactly_the_normalised_rows(tmp_path: Path) -> None:
    output = tmp_path / "shelf.jsonl"
    write_shelf(read_shelf(FIXTURE).issues, output)
    lines = output.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 8
    first = json.loads(lines[0])
    assert first["issue_id"] == 1
    assert first["cover_date"] == "2020-03-01"
    assert first["writers"] == ["Ada Example", "Ben Sample"]


def test_duplicate_issue_id_keeps_the_first_row(tmp_path: Path) -> None:
    csv_path = tmp_path / "dupes.csv"
    csv_path.write_text(
        "issue_id,volume_id,issue_number,publisher,volume_name,volume_start_year,"
        "published_date,cover_date,issue_name,writer\n"
        "7,20,1,Example Comics,Example Man,2020,,,,Ada Example\n"
        "7,20,2,Example Comics,Example Man,2020,,,,Ada Example\n",
        encoding="utf-8",
    )
    batch = read_shelf(csv_path)
    assert batch.rows_read == 2
    assert batch.duplicates_dropped == 1
    assert [issue.issue_number for issue in batch.issues] == ["1"]


def test_bom_and_crlf_are_accepted(tmp_path: Path) -> None:
    csv_path = tmp_path / "bom.csv"
    csv_path.write_bytes(
        "\ufeffissue_id,volume_id,issue_number,publisher,volume_name,volume_start_year,"
        "published_date,cover_date,issue_name,writer\r\n"
        "9,30,1.5,Example Comics,Example Man,2020,2020-01-01,2020-02-01,,Ada Example\r\n".encode(
            "utf-8"
        )
    )
    batch = read_shelf(csv_path)
    assert batch.issues[0].issue_number == "1.5"
    assert batch.issues[0].store_date.isoformat() == "2020-01-01"


def test_missing_column_is_rejected(tmp_path: Path) -> None:
    csv_path = tmp_path / "short.csv"
    csv_path.write_text("issue_id,volume_id\n1,2\n", encoding="utf-8")
    with pytest.raises(ShelfFormatError, match="missing required columns"):
        read_shelf(csv_path)


def test_bad_date_names_the_line(tmp_path: Path) -> None:
    csv_path = tmp_path / "bad-date.csv"
    csv_path.write_text(
        "issue_id,volume_id,issue_number,publisher,volume_name,volume_start_year,"
        "published_date,cover_date,issue_name,writer\n"
        "1,2,3,Example Comics,Example Man,2020,2020-13-40,,\n",
        encoding="utf-8",
    )
    with pytest.raises(ShelfFormatError, match=r"bad-date\.csv:2"):
        read_shelf(csv_path)


def test_jsonl_round_trip_preserves_the_rows(tmp_path: Path) -> None:
    output = tmp_path / "shelf.jsonl"
    original = read_shelf(FIXTURE).issues
    write_shelf(original, output)
    loaded = read_shelf_jsonl(output)
    assert loaded == original
