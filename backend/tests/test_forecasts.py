from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

from review_helpers import approve_paths
from sqlalchemy import func, select

from app.models import ForecastVersion, ModelCall

RULE = {"metric": "测试窗口内工具开放公告数", "unit": "次", "threshold": "1", "window_days": 2}


def at(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def case(identity, role, start, value, available=None):
    begin = at(start)
    end = begin + timedelta(days=2)
    return {
        "case_id": identity, "role": role, "period_start": begin.isoformat(), "period_end": end.isoformat(),
        "available_at": at(available).isoformat() if available else end.isoformat(), "value": str(value),
        "report_url": f"https://example.invalid/forecast-tests/{identity}", "excerpt": "固定历史测试替身，仅验收预测业务。",
    }


def example_setup(client):
    response = client.post("/api/v1/demo")
    assert response.status_code == 200, response.text
    event_id = response.json()["event_id"]
    api = f"/api/v1/events/{event_id}"
    graph = client.get(f"{api}/impacts").json()
    event = client.get(api).json()
    dataset = {
        "name": "M4 固定历史测试 · 演示", "source_id": event["news"]["source_id"], "is_demo": True,
        "rule": RULE,
        "cases": [
            *[case(f"reference-{n}", "reference", f"2026-01-{1 + (n - 1) * 3:02}", int(n <= 3)) for n in range(1, 6)],
            case("late-reference", "reference", "2026-01-24", 1, "2026-02-01T16:00:00"),
            case("too-early-holdout", "holdout", "2026-01-02", 1),
            case("early-holdout", "holdout", "2026-01-18", 1),
            case("late-holdout", "holdout", "2026-02-10", 0),
            case("cutoff-excluded", "holdout", "2026-02-20", 0, "2026-03-02"),
        ],
    }
    approve_paths(client, api)
    return api, graph, dataset


def test_m4_lifecycle_and_walk_forward(client, db_session, monkeypatch):
    api, graph, dataset = example_setup(client)
    scenario = client.post(f"{api}/scenarios", json={
        "name": "测试：假设工具继续开源", "change_id": graph["changes"][0]["id"],
        "condition": {"kind": "occurrence", "occurs": True},
    }).json()
    answer = client.post("/api/v1/forecast-datasets", json=dataset)
    assert answer.status_code == 201, answer.text
    registered = answer.json()
    assert client.get(f"/api/v1/forecast-datasets/{registered['id']}").json() == registered
    data = {"impact_id": graph["impacts"][0]["id"], "source_id": dataset["source_id"], "rule": RULE, "dataset_id": registered["id"]}

    now = at("2026-02-01T12:00:00")
    monkeypatch.setattr("app.services.forecasts.utcnow", lambda: now)
    monkeypatch.setattr("app.forecast_api.utcnow", lambda: now)
    audit_before = db_session.scalar(select(func.count()).select_from(ModelCall))
    created = client.post(f"{api}/forecasts", json=data)
    assert created.status_code == 201, created.text
    original = created.json()
    initial = original["versions"][0]
    assert original["probability"] == "0.60000"
    assert initial["estimate"]["sample_count"] == 5
    assert "late-reference" not in initial["estimate"]["sample_case_ids"]
    assert original["definition"]["scenario"] is None and original["definition"]["is_demo"] is True
    detail = f"{api}/forecasts/{original['id']}"
    assert client.get(detail).json() == original
    review = {
        "expected_review": 0, "reviewer": "TEST_ONLY", "rationale": "固定资料人工核对测试。", "reports": [],
    }
    assert client.post(f"{detail}/reviews", json=review).status_code == 409
    assert not client.get(detail).json()["reviews"]

    conditional_response = client.post(f"{api}/forecasts", json={**data, "scenario_id": scenario["id"]})
    assert conditional_response.status_code == 201, conditional_response.text
    conditional = conditional_response.json()
    assert conditional["status"] == "simulation"
    assert conditional["id"] != original["id"] and conditional["probability"] is None
    assert conditional["versions"][0]["estimate"]["status"] == "insufficient_evidence"
    condition_ref = conditional["definition"]["scenario"]
    assert condition_ref["revision"] == scenario["revision"] and condition_ref["baseline_hash"] == scenario["baseline_hash"]
    assert condition_ref["condition"] == scenario["condition"]

    now = at("2026-02-01T18:00:00")
    request = {"expected_version": 1, "dataset_id": registered["id"], "note": "加入新公开的参考案例。"}
    revised = client.post(f"{detail}/versions", json=request)
    assert revised.status_code == 201, revised.text
    history = revised.json()["versions"]
    assert history[0] == initial and history[1]["estimate"]["probability"] == "0.66667"
    assert client.post(f"{detail}/versions", json=request).status_code == 409

    now = datetime.fromisoformat(original["definition"]["horizon_start"])
    denied = client.post(f"{detail}/versions", json={**request, "expected_version": 2})
    assert denied.status_code == 409 and denied.json()["error"]["code"] == "FORECAST_WINDOW_STARTED"
    assert client.get(detail).json()["revisions_open"] is False

    now = at("2026-02-05T12:00:00")
    assert client.get(detail).json()["status"] == "awaiting_review"
    assert client.post(f"{detail}/versions", json={**request, "expected_version": 2}).status_code == 409
    assert client.post(f"{api}/forecasts/{conditional['id']}/reviews", json=review).status_code == 409
    pending = client.post(f"{detail}/reviews", json=review).json()
    assert pending["reviews"][0]["outcome"] == "uncertain"
    report = {
        "report_url": "https://example.invalid/forecast-tests/actual", "excerpt": "固定测试文献中的完整窗口值。",
        "period_start": original["definition"]["horizon_start"], "period_end": original["definition"]["deadline"],
        "available_at": "2026-02-04T11:00:00Z", "value": "1",
    }
    future = client.post(f"{detail}/reviews", json={**review, "expected_review": 1, "reports": [{**report, "available_at": "2026-02-06T00:00:00Z"}]})
    assert future.status_code == 422
    yes = client.post(f"{detail}/reviews", json={**review, "expected_review": 1, "reports": [report]}).json()
    assert yes["reviews"][-1]["outcome"] == "occurred"
    assert [row["brier_score"] for row in yes["versions"]] == ["0.160000", "0.111109"]
    no = {**report, "report_url": "https://example.invalid/forecast-tests/alternative", "value": "0"}
    disputed = client.post(f"{detail}/reviews", json={**review, "expected_review": 2, "reports": [no]}).json()
    assert disputed["reviews"][-1]["outcome"] == "uncertain" and disputed["status"] == "awaiting_review"
    assert all(row["brier_score"] is None for row in disputed["versions"])
    assert client.post(f"{detail}/reviews", json={**review, "expected_review": 2}).status_code == 409
    corrected = client.post(f"{detail}/reviews", json={
        **review, "expected_review": 3, "reports": [no], "replace_previous": True, "rationale": "更正测试：核对发现前份报告不适用。",
    }).json()
    assert [row["outcome"] for row in corrected["reviews"]] == ["uncertain", "occurred", "uncertain", "not_occurred"]
    assert [row["brier_score"] for row in corrected["versions"]] == ["0.360000", "0.444449"]
    db_session.expire_all()
    assert client.get(detail).json() == corrected
    raw = db_session.scalars(select(ForecastVersion).where(ForecastVersion.forecast_id == original["id"])
                             .order_by(ForecastVersion.version)).all()
    assert raw[0].data == {key: value for key, value in initial.items() if key != "is_pre_window"}
    assert raw[1].data == {key: value for key, value in history[1].items() if key != "is_pre_window"}
    assert initial["is_pre_window"] and history[1]["is_pre_window"]

    # Reproduce an older version published at the start of the window.
    legacy_time = original["definition"]["horizon_start"]
    legacy = {**raw[1].data, "created_at": legacy_time, "data_cutoff": legacy_time, "version": 3}
    db_session.add(ForecastVersion(
        forecast_id=UUID(original["id"]), version=3, dataset_id=UUID(registered["id"]),
        created_at=datetime.fromisoformat(legacy_time), data=legacy,
    ))
    db_session.flush()
    response = client.get(detail).json()
    assert response["versions"][2]["is_pre_window"] is False
    assert response["versions"][2]["brier_score"] is None
    assert response["versions"][2]["estimate"] == history[1]["estimate"]
    assert db_session.scalar(select(func.count()).select_from(ModelCall)) == audit_before

    run_url = f"/api/v1/forecast-datasets/{registered['id']}/backtests"
    run_response = client.post(run_url, json={"cutoff": "2026-03-01T00:00:00Z"})
    assert run_response.status_code == 201, run_response.text
    run = run_response.json()
    assert run["scored_count"] == 2 and run["excluded_not_public"] == 1
    assert Decimal(run["mean_brier_score"]) == Decimal("0.302224")
    assert run["baseline"] == {
        "method": "fixed_50_percent", "probability": "0.50", "scored_count": 2, "mean_brier_score": "0.250000",
    }
    early, first, second = run["rows"]
    assert early["estimate"]["status"] == "insufficient_evidence" and early["brier_score"] is None
    assert "late-reference" not in first["estimate"]["sample_case_ids"]
    assert "late-reference" in second["estimate"]["sample_case_ids"]
    assert all("holdout" not in cid for row in run["rows"] for cid in row["estimate"]["sample_case_ids"])
    assert client.get(run_url).json() == [run]


def test_m4_rejects_wrong_sources_and_duplicate_cases(client):
    api, graph, dataset = example_setup(client)
    item = dataset["cases"][0]
    duplicate = client.post("/api/v1/forecast-datasets", json={**dataset, "cases": [item, {**item, "case_id": "clone"}]})
    assert duplicate.status_code == 422
    overlap = client.post("/api/v1/forecast-datasets", json={
        **dataset, "cases": [item, case("overlap", "reference", "2026-01-02", 1)],
    })
    assert overlap.status_code == 422 and overlap.json()["error"]["code"] == "FORECAST_OVERLAPPING_WINDOWS"
    bad = client.post("/api/v1/forecast-datasets", json={**dataset, "cases": [{**item, "report_url": "https://unrelated.invalid/report"}]})
    assert bad.status_code == 422
    real = client.post("/api/v1/forecast-datasets", json={**dataset, "is_demo": False})
    assert real.status_code == 422
    body = {"impact_id": graph["impacts"][0]["id"], "source_id": dataset["source_id"], "rule": RULE}
    created = client.post(f"{api}/forecasts", json=body)
    assert created.status_code == 201
    assert created.json()["versions"][0]["estimate"]["status"] == "insufficient_evidence"


def test_m4_incomplete_review_is_not_a_negative_outcome(client, monkeypatch):
    api, graph, dataset = example_setup(client)
    now = at("2026-02-01T09:00:00")
    monkeypatch.setattr("app.services.forecasts.utcnow", lambda: now)
    created = client.post(f"{api}/forecasts", json={
        "impact_id": graph["impacts"][0]["id"], "source_id": dataset["source_id"], "rule": RULE,
    }).json()
    detail = f"{api}/forecasts/{created['id']}"
    now = at("2026-02-05T10:00:00")
    input = {"expected_review": 0, "reviewer": "TEST_ONLY", "rationale": "原始资料无法取得。", "reports": []}
    invalid = client.post(f"{detail}/reviews", json={**input, "reports": [{
        "report_url": "https://example.invalid/forecast-tests/partial", "excerpt": "只覆盖了一天。", "value": "0",
        "period_start": created["definition"]["horizon_start"], "period_end": "2026-02-03T00:00:00Z",
        "available_at": "2026-02-04T00:00:00Z",
    }]})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "FORECAST_REPORT_WINDOW_MISMATCH"
    result = client.post(f"{detail}/reviews", json={**input, "unavailable": True}).json()
    assert result["reviews"][0]["outcome"] == "undeterminable"
    assert result["versions"][0]["brier_score"] is None
