"""Stage 4 M3 -> M4 revision linkage and admission tests."""
from uuid import uuid4

import pytest

from app.models import NewsItem
from app.schemas import AnalysisOutput
from app.services.analysis import persist_event


@pytest.fixture
def joint_event(db_session, news, analysis_output):
    payload = analysis_output.model_dump(mode="json")
    payload["changes"] = [
        {"description": analysis_output.summary, "kind": "official_statement", "evidence_indices": [0]},
        {"description": "测试假设：开放配套文档。", "kind": "assumption", "evidence_indices": [0]},
    ]
    tool, lab = analysis_output.entities[1].name, analysis_output.entities[0].name
    payload["impacts"] = [
        {"target": tool, "description": "工具可复用。", "kind": "inference", "direction": "unknown", "evidence_indices": [0]},
        {"target": lab, "description": "文档可供阅读。", "kind": "inference", "direction": "unknown", "evidence_indices": [0]},
    ]
    payload["impact_paths"] = [
        {"change_indices": [0], "parent_indices": [], "reasoning": "单一工具路径。", "uncertainties": ["测试用。"]},
        {"change_indices": [1], "parent_indices": [], "reasoning": "文档路径。", "uncertainties": ["测试用。"]},
    ]
    event = persist_event(db_session, news, AnalysisOutput.model_validate(payload), provider=None, model_name="TEST_ONLY_M4")
    db_session.commit()
    return event


def _approve_all_impacts(client, event_id, graph):
    for impact in graph["impacts"]:
        detail = client.get(f"/api/v1/events/{event_id}/impacts/{impact['id']}/reviews").json()
        res = client.post(
            f"/api/v1/events/{event_id}/impacts/{impact['id']}/reviews",
            json={
                "decision": "SUPPORTED",
                "reviewer": "测试审核员",
                "reason": "已核对原始引文与上下游传播链。",
                "confirmed": True,
                "expected_version": detail["version"],
                "fingerprint": detail["fingerprint"],
            },
        )
        assert res.status_code == 201, res.text


def test_forecast_context_and_revision_linkage(client, joint_event):
    api = f"/api/v1/events/{joint_event.id}"
    graph = client.get(api + "/impacts").json()
    source_id = client.get(api).json()["news"]["source_id"]
    changes = [row["id"] for row in graph["changes"][:2]]
    impact_id = next(i["id"] for i in graph["impacts"] if i["change_ids"] == [changes[0]])
    removed_impact_id = next(i["id"] for i in graph["impacts"] if i["change_ids"] == [changes[1]])

    # Create revision 1 with two joint conditions
    rev1_conditions = [
        {"change_id": changes[0], "condition": {"kind": "occurrence", "occurs": True}},
        {"change_id": changes[1], "condition": {"kind": "occurrence", "occurs": True}},
    ]
    branch = client.post(api + "/scenarios", json={"name": "组合分支", "conditions": rev1_conditions}).json()
    branch_id = branch["id"]
    assert branch["revision"] == 1

    # Approve all M2 paths so revision 1/2 can be published as simulation
    _approve_all_impacts(client, joint_event.id, graph)

    # Context on current revision 1: eligible
    ctx1 = client.get(f"{api}/scenarios/{branch_id}/forecast-context").json()
    assert ctx1["current_revision"] == 1
    assert ctx1["version"]["revision"] == 1
    assert ctx1["paths"][impact_id]["eligible"] is True

    # Edit branch to revision 2 (change 1 occurs=False)
    rev2_conditions = [
        {"condition_id": branch["conditions"][0]["condition_id"], "change_id": changes[0], "condition": {"kind": "occurrence", "occurs": True}},
        {"condition_id": branch["conditions"][1]["condition_id"], "change_id": changes[1], "condition": {"kind": "occurrence", "occurs": False}},
    ]
    updated = client.patch(
        f"{api}/scenarios/{branch_id}",
        json={"name": "组合分支", "expected_revision": 1, "conditions": rev2_conditions},
    ).json()
    assert updated["revision"] == 2

    # Context on historical revision 1: not eligible for publish, but readable
    ctx_hist = client.get(f"{api}/scenarios/{branch_id}/forecast-context?revision=1").json()
    assert ctx_hist["current_revision"] == 2
    assert ctx_hist["version"]["revision"] == 1
    assert ctx_hist["paths"][impact_id]["eligible"] is False
    assert any("历史" in r for r in ctx_hist["paths"][impact_id]["reasons"])

    rule = {"metric": "验收指标", "unit": "次", "threshold": "1", "window_days": 7}

    # Historical revision 1 cannot be published directly
    pub_hist = client.post(
        api + "/forecasts",
        json={"impact_id": impact_id, "scenario_id": branch_id, "scenario_revision": 1,
              "source_id": source_id, "rule": rule, "intent": "publish"},
    )
    assert pub_hist.status_code == 422
    assert pub_hist.json()["error"]["code"] == "insufficient_evidence"

    # Historical revision 1 CAN be saved as draft with frozen rev1 conditions
    draft_hist = client.post(
        api + "/forecasts",
        json={"impact_id": impact_id, "scenario_id": branch_id, "scenario_revision": 1,
              "source_id": source_id, "rule": rule, "intent": "draft"},
    )
    assert draft_hist.status_code == 201, draft_hist.text
    draft_body = draft_hist.json()
    assert draft_body["status"] == "draft"
    assert draft_body["definition"]["scenario"]["revision"] == 1
    assert draft_body["definition"]["scenario"]["conditions"] == branch["conditions"]

    # On revision 2, removed_impact_id depends on change[1] (occurs=False) so disposition != unchanged -> 422
    pub_unresolved = client.post(
        api + "/forecasts",
        json={"impact_id": removed_impact_id, "scenario_id": branch_id, "scenario_revision": 2,
              "source_id": source_id, "rule": rule, "intent": "publish"},
    )
    assert pub_unresolved.status_code == 422
    assert pub_unresolved.json()["error"]["code"] == "insufficient_evidence"

    # Current revision 2 CAN be published as simulation for impact_id (still unchanged)
    pub_cur = client.post(
        api + "/forecasts",
        json={"impact_id": impact_id, "scenario_id": branch_id, "scenario_revision": 2,
              "source_id": source_id, "rule": rule, "intent": "publish"},
    )
    assert pub_cur.status_code == 201, pub_cur.text
    pub_body = pub_cur.json()
    assert pub_body["status"] == "simulation"
    assert pub_body["probability"] is None
    assert pub_body["definition"]["scenario"]["revision"] == 2
    assert len(pub_body["versions"]) == 1


def test_scenario_revision_validation_and_cross_event_rejection(client, db_session, source, article_data, analysis_output, joint_event):
    api = f"/api/v1/events/{joint_event.id}"
    graph = client.get(api + "/impacts").json()
    source_id = client.get(api).json()["news"]["source_id"]
    impact_id = graph["impacts"][0]["id"]
    rule = {"metric": "验收指标", "unit": "次", "threshold": "1", "window_days": 7}

    # scenario_revision without scenario_id -> 422
    bad = client.post(
        api + "/forecasts",
        json={"impact_id": impact_id, "scenario_revision": 1, "source_id": source_id, "rule": rule, "intent": "draft"},
    )
    assert bad.status_code == 422

    # Create a second event with its own branch
    other_news = NewsItem(
        source=source, source_id=source.id, external_id=uuid4().hex,
        title=article_data["title"] + " (2)", summary=article_data["summary"],
        url=article_data["url"], published_at=None, domain="ai", is_demo=False,
    )
    db_session.add(other_news)
    db_session.flush()
    other_event = persist_event(db_session, other_news, analysis_output, provider=None, model_name="TEST_ONLY_OTHER")
    db_session.commit()

    other_graph = client.get(f"/api/v1/events/{other_event.id}/impacts").json()
    other_branch = client.post(
        f"/api/v1/events/{other_event.id}/scenarios",
        json={"name": "他事件分支", "conditions": [{"change_id": other_graph["changes"][0]["id"],
                                                "condition": {"kind": "occurrence", "occurs": True}}]},
    ).json()

    # Cross-event scenario_id rejected with 404
    cross_ctx = client.get(f"{api}/scenarios/{other_branch['id']}/forecast-context")
    assert cross_ctx.status_code == 404
    assert cross_ctx.json()["error"]["code"] == "SCENARIO_NOT_FOUND"

    cross_create = client.post(
        api + "/forecasts",
        json={"impact_id": impact_id, "scenario_id": other_branch["id"], "scenario_revision": 1,
              "source_id": source_id, "rule": rule, "intent": "draft"},
    )
    assert cross_create.status_code == 404
    assert cross_create.json()["error"]["code"] == "SCENARIO_NOT_FOUND"
