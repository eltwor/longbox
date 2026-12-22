from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from longbox.comicvine.queue import (
    LiveVolumeSource,
    OwnedVolume,
    RecordedVolumeSource,
    VolumeMeta,
    queue_reasons,
    run_queue,
)

from support import ROOT
FIXTURE = ROOT / "fixtures" / "comicvine" / "queue-sample.json"

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
OWNED = [
    OwnedVolume(990101, 224468, "Queue Sample A"),
    OwnedVolume(990102, 3386, "Queue Sample B"),
    OwnedVolume(990103, 90343, "Queue Sample C"),
]


def meta(volume_id: int, count: int, last_issue: int | None) -> VolumeMeta:
    return VolumeMeta(
        cv_volume_id=volume_id,
        name=f"Series {volume_id}",
        cv_publisher_id=9901,
        publisher_name="Sample Publisher",
        count_of_issues=count,
        last_issue_id=last_issue,
        date_last_updated=NOW,
    )


def test_reasons_compare_the_api_against_stored_issue_rows() -> None:
    stored = {46, 47, 48, 49, 50}
    assert queue_reasons(meta(1, 6, 51), stored) == (
        "count 5->6",
        "last_issue 51 not stored",
    )
    assert queue_reasons(meta(1, 5, 50), stored) == ()
    assert queue_reasons(meta(1, 5, 51), stored) == ("last_issue 51 not stored",)


class FakeClient:
    def __init__(self, pages: list[dict]) -> None:
        self.pages = list(pages)
        self.calls: list[tuple[str, dict]] = []

    def get(self, path: str, params: dict) -> dict:
        self.calls.append((path, dict(params)))
        return self.pages.pop(0)


def raw_volume(volume_id: int) -> dict:
    return {
        "id": volume_id,
        "name": f"Series {volume_id}",
        "publisher": {"id": 10, "name": "DC Comics"},
        "count_of_issues": 1,
        "last_issue": {"id": volume_id * 10},
        "date_last_updated": "2026-11-01 00:00:00",
    }


def test_live_source_only_asks_for_ids_never_publishers() -> None:
    client = FakeClient(
        [
            {"results": [raw_volume(i) for i in range(1, 51)]},
            {"results": [raw_volume(i) for i in range(51, 61)]},
        ]
    )
    source = LiveVolumeSource(client)
    metas = source.volumes_by_ids(list(range(1, 61)))

    assert len(metas) == 60
    assert len(client.calls) == 2
    filters = [params["filter"] for _, params in client.calls]
    assert all(filter_value.startswith("id:") for filter_value in filters)
    assert all("publisher:" not in filter_value for filter_value in filters)


def cleanup(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "delete from cv.issue where cv_volume_id in (990101, 990102, 990103)"
        )
        cur.execute(
            "delete from cv.volume where cv_volume_id in (990101, 990102, 990103)"
        )
        cur.execute("update cv.queue_state set last_checked_at = null")
    conn.commit()


@pytest.fixture
def conn():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    with psycopg.connect(url) as connection:
        with connection.cursor() as cur:
            cur.execute("select to_regclass('cv.queue_state')")
            if cur.fetchone()[0] is None:
                pytest.skip("cv.queue_state is not migrated")
        cleanup(connection)
        with connection.cursor() as cur:
            for issue_id in range(880001, 880006):
                cur.execute(
                    "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number) "
                    "values (%s, 990101, %s)",
                    (issue_id, str(issue_id)),
                )
            for issue_id in range(880011, 880014):
                cur.execute(
                    "insert into cv.issue (cv_issue_id, cv_volume_id, issue_number) "
                    "values (%s, 990102, %s)",
                    (issue_id, str(issue_id)),
                )
        connection.commit()
        yield connection
        cleanup(connection)


def test_queue_then_empty_second_run(conn: psycopg.Connection) -> None:
    source = RecordedVolumeSource.from_file(FIXTURE)

    first = run_queue(conn, source, NOW, owned=OWNED)
    assert first.registered == 3
    assert first.refreshed is True
    assert first.unbootstrapped == 0
    assert [item.cv_volume_id for item in first.queue] == [990101, 990103]
    assert first.queue[0].gcd_series_id == 224468
    assert first.queue[0].reasons == ("count 5->6", "last_issue 880006 not stored")
    assert first.queue[1].reasons == ("never fetched",)
    assert len(source.calls) == 1  # one id-batch call

    second = run_queue(conn, source, NOW + timedelta(hours=1), owned=OWNED)
    assert second.queue == []
    assert second.refreshed is False
    assert len(source.calls) == 1  # no request inside the window
