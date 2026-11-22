from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from app.release_catalog import TRANSFORMERS
from app.seed import seed_sources
from app.services.release_history import (
    END,
    EVALUATION_CUTOFF,
    REFERENCE_COUNT,
    ReleaseSnapshot,
    archive_cases,
    register_archive,
)

SNAPSHOT_PATH = Path(__file__).resolve().parents[2] / "data/historical/vllm-2025-release-metadata.json"


@pytest.fixture
def archive_snapshot():
    return ReleaseSnapshot.model_validate_json(SNAPSHOT_PATH.read_text(encoding="utf-8"))


def test_predeclared_archive_windows_and_boundary(archive_snapshot):
    now = archive_snapshot.collected_at + timedelta(minutes=1)
    provenance, cases = archive_cases(archive_snapshot, now)
    assert len(cases) == 12 and provenance.release_count == 21
    assert sum(case["value"] for case in cases) == 21
    assert cases[-1]["period_end"] == END
    assert cases[-1]["available_at"] == EVALUATION_CUTOFF
    assert all(left["period_end"] == right["period_start"] for left, right in zip(cases, cases[1:], strict=False))
    assert [case["role"] for case in cases] == ["reference"] * REFERENCE_COUNT + ["holdout"] * 6
    invalid = deepcopy(archive_snapshot)
    invalid.stable_releases[0].published_at = END
    with pytest.raises(ValueError, match="time"):
        archive_cases(invalid, now)
    with pytest.raises(ValueError, match="collection"):
        archive_cases(archive_snapshot, datetime(2025, 1, 1, tzinfo=timezone.utc))


def test_archive_registration_uses_m4_backtest_and_public_api(client, db_session, archive_snapshot):
    seed_sources(db_session)
    dataset, report = register_archive(db_session, archive_snapshot)
    db_session.commit()
    again, second = register_archive(db_session, archive_snapshot)
    assert (again.id, second.id) == (dataset.id, report.id)
    assert dataset.archive is not None and report.dataset_version == dataset.archive.version
    assert dataset.is_demo is False and report.is_demo is False
    assert report.scored_count == 6 and len(report.rows) == 6
    assert [row.estimate.sample_count for row in report.rows] == [5, 6, 6, 6, 6, 6]
    by_id = {item.case_id: item for item in dataset.cases}
    for row in report.rows:
        samples = [by_id[identifier] for identifier in row.estimate.sample_case_ids]
        assert all(case.role == "reference" and case.available_at <= row.as_of for case in samples)
        assert row.outcome_available_at > row.as_of
        assert row.estimate.probability is not None and row.brier_score is not None
        expected = (row.estimate.probability - Decimal(row.outcome)) ** 2
        assert row.brier_score == expected.quantize(Decimal("0.000001"))
    assert report.mean_brier_score == (sum(row.brier_score for row in report.rows) / 6).quantize(Decimal("0.000001"))
    path = f"/api/v1/forecast-datasets/{dataset.id}"
    assert client.get(path).json() == dataset.model_dump(mode="json")
    assert client.get(f"{path}/backtests").json() == [report.model_dump(mode="json")]
    forged = dataset.model_dump(mode="json", include={"name", "source_id", "is_demo", "rule", "cases", "archive"})
    assert client.post("/api/v1/forecast-datasets", json=forged).status_code == 422


def test_transformers_is_a_separate_archive_with_frozen_holdout(client, db_session, archive_snapshot):
    snapshot = ReleaseSnapshot.model_validate_json(
        SNAPSHOT_PATH.with_name("transformers-2025-release-metadata.json").read_text(encoding="utf-8"),
    )
    seed_sources(db_session)
    old_dataset, old_report = register_archive(db_session, archive_snapshot)
    dataset, report = register_archive(db_session, snapshot)
    db_session.commit()
    assert (dataset.id, dataset.source_id) != (old_dataset.id, old_dataset.source_id)
    assert dataset.archive is not None and str(dataset.archive.publisher_url) == TRANSFORMERS.page
    assert dataset.archive.release_count == sum(case.value for case in dataset.cases) == 34
    assert report.dataset_version == dataset.archive.version
    assert len(report.rows) == report.scored_count == 6
    assert [row.estimate.sample_count for row in report.rows] == [5, 6, 6, 6, 6, 6]
    by_id = {case.case_id: case for case in dataset.cases}
    for row in report.rows:
        assert all(by_id[key].role == "reference" and by_id[key].available_at <= row.as_of
                   for key in row.estimate.sample_case_ids)
        assert row.outcome_available_at > row.as_of
    assert client.get(f"/api/v1/forecast-datasets/{old_dataset.id}/backtests").json() == [old_report.model_dump(mode="json")]
    assert client.get(f"/api/v1/forecast-datasets/{dataset.id}/backtests").json() == [report.model_dump(mode="json")]
    with pytest.raises(ValueError, match="origin"):
        archive_cases(snapshot.model_copy(update={"origin": archive_snapshot.origin}), snapshot.collected_at)
