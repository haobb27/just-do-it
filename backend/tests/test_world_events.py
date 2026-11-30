from datetime import datetime

from review_helpers import approve_paths
from sqlalchemy import func, select

from app.models import ModelCall
from app.world_pilot import CHIPS_URL, ECB_URL, import_pilot


def test_official_pilot_end_to_end(client, db_session, settings):
    settings.llm_max_calls = 0
    assert client.get("/api/v1/status").json()["llm"]["zero_call_limit"]
    audit_before = db_session.scalar(select(func.count()).select_from(ModelCall))
    news_before = client.get("/api/v1/news").json()
    policy, macro = import_pilot(db_session)
    existing = import_pilot(db_session)
    assert [item.id for item in existing] == [policy.id, macro.id]
    db_session.commit()
    assert client.get("/api/v1/news").json() == news_before
    events = client.get("/api/v1/world/events").json()
    assert [item["id"] for item in events] == [str(policy.id), str(macro.id)]
    macro_events = client.get("/api/v1/world/events?domain=macroeconomics").json()
    assert {item["id"] for item in macro_events} == {str(policy.id), str(macro.id)}
    policy_events = client.get("/api/v1/world/events?domain=technology_policy").json()
    assert [item["id"] for item in policy_events] == [str(policy.id)]
    assert client.get("/api/v1/world/events?domain=other").status_code == 422
    assert events[0]["world"]["domains"] == ["technology_policy", "macroeconomics"]
    assert events[0]["world"]["published_on"] == "2023-09-21"
    assert events[1]["world"]["published_on"] == "2023-09-14"
    assert events[0]["news"]["published_at"] is None
    assert events[0]["news"]["url"] == CHIPS_URL and events[1]["news"]["url"] == ECB_URL
    path = f"/api/v1/events/{policy.id}"
    analysis = client.get(f"{path}/analysis").json()
    assert analysis["generation_method"] == "curated_official" and not analysis["is_demo"]
    assert all(item["url"] == CHIPS_URL and item["kind"] == "official_statement" for item in analysis["evidence"])
    assert analysis["provider"] is None and analysis["model_name"] is None

    graph = client.get(f"{path}/impacts").json()
    by_type = {item["world"]["relation_type"]: item for item in graph["impacts"]}
    policy_channel = by_type["policy_channel"]
    association = by_type["contextual_association"]
    combined = by_type["operational_dependency"]
    assert association["kind"] == "inference" and association["direction"] == "unknown"
    assert association["world"]["related_event_id"] == str(macro.id)
    assert association["world"]["starts_on"] == "2023-09-21"
    assert association["world"]["ends_on"] == "2024-09-21"
    assert association["evidence_ids"] and association["uncertainties"]
    assert set(combined["parent_ids"]) == {association["id"], policy_channel["id"]}

    branch_response = client.post(f"{path}/scenarios", json={
        "name": "政策生效路径假设", "change_id": policy_channel["change_ids"][0],
        "condition": {"kind": "occurrence", "occurs": True},
    })
    assert branch_response.status_code == 201, branch_response.text
    branch = branch_response.json()
    assert branch["result"]["counts"]["unchanged"] == 3
    edits = client.patch(f"{path}/scenarios/{branch['id']}", json={
        "name": branch["name"], "revision": branch["revision"], "condition": {"kind": "occurrence", "occurs": False},
    })
    assert edits.status_code == 200, edits.text
    edited = edits.json()
    differences = {row["impact_id"]: row for row in edited["result"]["changes"]}
    assert differences[policy_channel["id"]]["disposition"] == "removed"
    assert differences[association["id"]]["disposition"] == "unchanged"
    assert differences[combined["id"]]["disposition"] == "recalculated"
    assert differences[combined["id"]]["removed_parent_ids"] == [policy_channel["id"]]
    assert branch["baseline_hash"] == edited["baseline_hash"] and branch["baseline"] == edited["baseline"]
    assert client.get(f"{path}/scenarios/{branch['id']}").json() == edited
    assert client.get(f"{path}/impacts").json() == graph

    request = {"source_id": str(policy.news.source_id), "impact_id": combined["id"],
               "rule": {"metric": "欧盟委员会在本窗口内首次公布且明确援引 2023/1781 的芯片设计支持项目数",
                        "unit": "项", "threshold": "1", "window_days": 90}}
    other_source = client.post(f"{path}/forecasts", json={**request, "source_id": str(macro.news.source_id)})
    assert other_source.status_code == 422 and other_source.json()["error"]["code"] == "WORLD_FORECAST_SOURCE_MISMATCH"
    approve_paths(client, path)
    for scenario_id in (None, branch["id"]):
        response = client.post(f"{path}/forecasts", json={**request, "scenario_id": scenario_id})
        if scenario_id:
            assert response.status_code == 422 and response.json()["error"]["code"] == "insufficient_evidence"
            continue
        assert response.status_code == 201, response.text
        forecast = response.json()
        assert forecast["probability"] is None and forecast["versions"][0]["estimate"]["status"] == "insufficient_evidence"
        definition = forecast["definition"]
        assert definition["is_demo"] is False and definition["rule"] == request["rule"]
        assert definition["evidence_ids"] and definition["horizon_start"] < definition["deadline"]
        duration = datetime.fromisoformat(definition["deadline"]) - datetime.fromisoformat(definition["horizon_start"])
        assert duration.days == 90
        support = {item["id"] for item in graph["impacts"]}
        assert set(definition["world"]["supporting_impact_ids"]) == support
        related = definition["world"]["related_events"][0]
        assert related["event_id"] == str(macro.id) and related["url"] == ECB_URL and related["evidence_ids"]
        detail = client.get(f"{path}/forecasts/{forecast['id']}").json()
        assert detail == forecast and detail["versions"][0]["definition"] == definition
    assert db_session.scalar(select(func.count()).select_from(ModelCall)) == audit_before


def test_macro_pilot_uses_shared_scenario_and_forecast_services(client, db_session, settings):
    settings.llm_max_calls = 0
    _, macro = import_pilot(db_session)
    path = f"/api/v1/events/{macro.id}"
    graph = client.get(f"{path}/impacts").json()
    assert graph["world"]["event_type"] == "monetary_policy"
    result = client.post(f"{path}/scenarios", json={
        "name": "宏观利率不变条件", "change_id": graph["changes"][0]["id"],
        "condition": {"kind": "occurrence", "occurs": False},
    })
    assert result.status_code == 201, result.text
    assert result.json()["result"]["counts"]["removed"] == 1
    approve_paths(client, path)
    forecast = client.post(f"{path}/forecasts", json={
        "source_id": str(macro.news.source_id), "impact_id": graph["impacts"][0]["id"],
        "rule": {"metric": "欧洲央行官网公布的存款便利利率窗口终值", "unit": "%", "threshold": "2", "window_days": 30},
    })
    assert forecast.status_code == 201, forecast.text
    assert forecast.json()["probability"] is None
