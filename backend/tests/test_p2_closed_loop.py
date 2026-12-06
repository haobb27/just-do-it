"""P2 tests: centralized M2 review queue & M4 forecast overview / calibration."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import Forecast, ForecastVersion
from app.services.analysis import persist_event


def _approve_impact(client, event_id, impact_id, reviewer="测试审核员"):
    detail = client.get(f"/api/v1/events/{event_id}/impacts/{impact_id}/reviews").json()
    res = client.post(
        f"/api/v1/events/{event_id}/impacts/{impact_id}/reviews",
        json={
            "decision": "SUPPORTED",
            "reviewer": reviewer,
            "reason": "已核对原文与上游证据链。",
            "confirmed": True,
            "expected_version": detail["version"],
            "fingerprint": detail["fingerprint"],
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_review_queue_lists_pending_gaps_and_updates_after_decision(client, db_session, news, analysis_output):
    event = persist_event(db_session, news, analysis_output, provider=None, model_name="TEST_ONLY_RQ")
    db_session.commit()

    # Initially 1 pending real impact
    q_pending = client.get("/api/v1/review-queue?status=pending").json()
    assert q_pending["counts"]["pending"] == 1
    assert q_pending["counts"]["supported"] == 0
    assert len(q_pending["items"]) == 1
    item = q_pending["items"][0]
    assert item["event_id"] == str(event.id)
    assert item["status"] == "PENDING_REVIEW"
    assert len(item["snapshot"]["evidence"]) >= 1
    assert any("不确定性" in g for g in item["evidence_gaps"])

    # Approve via existing human review endpoint
    _approve_impact(client, event.id, item["impact_id"])

    # Pending queue is now empty; reviewed queue has the approved item
    q_after = client.get("/api/v1/review-queue?status=pending").json()
    assert q_after["counts"]["pending"] == 0
    assert q_after["counts"]["supported"] == 1
    assert q_after["items"] == []

    q_reviewed = client.get("/api/v1/review-queue?status=reviewed").json()
    assert len(q_reviewed["items"]) == 1
    assert q_reviewed["items"][0]["status"] == "SUPPORTED"
    assert q_reviewed["items"][0]["eligible"] is True


def test_forecast_overview_due_queue_and_calibration(client, db_session, news, analysis_output):
    event = persist_event(db_session, news, analysis_output, provider=None, model_name="TEST_ONLY_OV")
    db_session.commit()
    graph = client.get(f"/api/v1/events/{event.id}/impacts").json()
    impact_id = graph["impacts"][0]["id"]
    source_id = str(news.source_id)

    _approve_impact(client, event.id, impact_id)

    # Register a valid official historical dataset with 5 reference cases (4 positive -> p = 0.80)
    rule = {"metric": "官方公告数", "unit": "次", "threshold": "1", "window_days": 7}
    cases = []
    base_day = datetime(2025, 1, 1, tzinfo=timezone.utc)
    for i in range(5):
        start = base_day + timedelta(days=i * 10)
        end = start + timedelta(days=7)
        cases.append({
            "case_id": f"ref-{i}",
            "role": "reference",
            "report_url": f"https://example.invalid/report-{i}",
            "excerpt": f"Official report {i} count value.",
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "available_at": (end + timedelta(hours=1)).isoformat(),
            "value": "1" if i < 4 else "0",
        })
    cases.append({
        "case_id": "holdout-0",
        "role": "holdout",
        "report_url": "https://example.invalid/holdout-0",
        "excerpt": "Holdout report count value.",
        "period_start": (base_day + timedelta(days=60)).isoformat(),
        "period_end": (base_day + timedelta(days=67)).isoformat(),
        "available_at": (base_day + timedelta(days=68)).isoformat(),
        "value": "1",
    })
    ds_res = client.post(
        "/api/v1/forecast-datasets",
        json={"name": "测试校准数据集", "source_id": source_id, "is_demo": False, "rule": rule, "cases": cases},
    )
    assert ds_res.status_code == 201, ds_res.text
    dataset_id = ds_res.json()["id"]

    # Create and publish a real forecast using that dataset
    fc_res = client.post(
        f"/api/v1/events/{event.id}/forecasts",
        json={"impact_id": impact_id, "source_id": source_id, "rule": rule, "dataset_id": dataset_id, "intent": "publish"},
    )
    assert fc_res.status_code == 201, fc_res.text
    fc = fc_res.json()
    assert fc["status"] == "open"
    assert fc["probability"] == "0.80000"

    # Overview shows 1 open forecast, 0 due
    ov1 = client.get("/api/v1/forecasts/overview").json()
    assert ov1["summary"]["total"] == 1
    assert ov1["summary"]["open"] == 1
    assert ov1["summary"]["awaiting_review"] == 0
    assert ov1["summary"]["mean_brier_score"] is None

    # Move forecast window into the past so it enters awaiting_review (due_queue)
    row = db_session.get(Forecast, fc["id"])
    past_start = datetime(2025, 6, 1, tzinfo=timezone.utc)
    past_end = past_start + timedelta(days=7)
    row.horizon_start = past_start
    row.horizon_end = past_end
    row.definition = {**row.definition, "horizon_start": past_start.isoformat(), "deadline": past_end.isoformat()}
    ver = db_session.scalar(select(ForecastVersion).where(ForecastVersion.forecast_id == row.id, ForecastVersion.version == 1))
    published_at = past_start - timedelta(days=1)
    ver.created_at = published_at
    ver.data = {
        **ver.data,
        "created_at": published_at.isoformat(),
        "data_cutoff": published_at.isoformat(),
        "definition": {**ver.data["definition"], "horizon_start": past_start.isoformat(), "deadline": past_end.isoformat()},
    }
    db_session.commit()

    ov_due = client.get("/api/v1/forecasts/overview").json()
    assert ov_due["summary"]["awaiting_review"] == 1
    assert len(ov_due["due_queue"]) == 1
    assert ov_due["due_queue"][0]["id"] == fc["id"]

    # Submit verified outcome (occurred -> value=1, Brier=(0.8-1)^2 = 0.04)
    rev_res = client.post(
        f"/api/v1/events/{event.id}/forecasts/{fc['id']}/reviews",
        json={
            "expected_review": 0,
            "reviewer": "核验员",
            "rationale": "官方完整窗口报告显示达到阈值。",
            "replace_previous": False,
            "unavailable": False,
            "reports": [{
                "report_url": "https://example.invalid/final-report",
                "excerpt": "Final verified count is 1.",
                "period_start": past_start.isoformat(),
                "period_end": past_end.isoformat(),
                "available_at": (past_end + timedelta(hours=2)).isoformat(),
                "value": "1",
            }],
        },
    )
    assert rev_res.status_code == 201, rev_res.text

    ov_resolved = client.get("/api/v1/forecasts/overview").json()
    assert ov_resolved["summary"]["resolved"] == 1
    assert ov_resolved["summary"]["awaiting_review"] == 0
    assert ov_resolved["summary"]["scored_count"] == 1
    assert ov_resolved["summary"]["mean_brier_score"] == "0.040000"
    assert ov_resolved["summary"]["baseline_50_brier_score"] == "0.250000"
    assert ov_resolved["by_domain"][0]["domain"] == "ai"
    assert ov_resolved["by_domain"][0]["mean_brier_score"] == "0.040000"
    top_bin = next(b for b in ov_resolved["calibration_bins"] if b["label"] == "80%–100%")
    assert top_bin["count"] == 1
    assert top_bin["avg_predicted"] == "0.8000"
    assert top_bin["observed_rate"] == "1.0000"
