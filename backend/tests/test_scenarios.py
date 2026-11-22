from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.errors import AppError
from app.models import ModelCall, Scenario
from app.scenario_schemas import OccurrenceCondition
from app.schemas import AnalysisOutput, ImpactGraphOut
from app.services.analysis import persist_event
from app.services.scenario_rules import evaluate_scenario


@pytest.fixture
def example_event(db_session, news, analysis_output):
    """Three test changes and six saved paths, all fictional."""
    payload = analysis_output.model_dump(mode="json")
    payload["changes"] = [
        {"description": description, "kind": kind, "evidence_indices": [0]}
        for description, kind in [
            (analysis_output.summary, "official_statement"),
            ("测试假设：示例实验室开放评测工具的社区文档。", "assumption"),
            ("测试假设：示例实验室扩大参与者反馈渠道。", "assumption"),
        ]
    ]
    tool, lab = analysis_output.entities[1].name, analysis_output.entities[0].name
    paths = [
        (tool, "测试：工具可复用。", [0], [], "单一工具开放路径。"),
        (lab, "测试：重复测试搭建可能减少。", [], [0], "依赖工具可复用。"),
        (tool, "测试：文档可供参与者阅读。", [1], [], "社区文档路径。"),
        (lab, "测试：入门成本可能改变。", [], [0, 2], "工具与文档均是起点，组合效果未测。"),
        (lab, "测试：实验室可能收到更多反馈。", [2], [], "独立反馈渠道。"),
        (lab, "测试：维护计划可能调整。", [0, 1], [], "多个起点，剩余条件作用未知。"),
    ]
    payload["impacts"] = [
        {"target": target, "description": description, "kind": "inference", "direction": "unknown", "evidence_indices": [0]}
        for target, description, _, _, _ in paths
    ]
    payload["impact_paths"] = [
        {"change_indices": changes, "parent_indices": parents, "reasoning": reasoning, "uncertainties": ["仅用于离线验收。"]}
        for _, _, changes, parents, reasoning in paths
    ]
    event = persist_event(db_session, news, AnalysisOutput.model_validate(payload), provider=None, model_name="TEST_ONLY_M3")
    db_session.commit()
    return event


def scenario_inputs(change_id, condition=None, name="工具不开放"):
    return {"name": name, "change_id": change_id, "condition": condition or {"kind": "occurrence", "occurs": False}}


def test_m3_saved_comparison_round_trip(client, db_session, example_event, settings):
    api = f"/api/v1/events/{example_event.id}"
    graph = client.get(f"{api}/impacts").json()
    selected = next(item for item in graph["changes"] if item["kind"] == "official_statement")
    db_session.expire_all()
    event_before = client.get(api).json()
    analysis_before = client.get(f"{api}/analysis").json()
    audit_before = db_session.scalar(select(func.count()).select_from(ModelCall))
    settings.llm_max_calls = 0

    created = client.post(f"{api}/scenarios", json=scenario_inputs(selected["id"]))
    assert created.status_code == 201, created.text
    branch = created.json()
    assert branch["original_condition"]["evidence_ids"] == selected["evidence_ids"]
    assert branch["condition"] == {"kind": "occurrence", "occurs": False}
    assert branch["baseline"]["graph"] == graph
    assert branch["result"]["counts"] == {"removed": 2, "recalculated": 2, "unchanged": 2, "added": 0, "unresolved": 0}
    impacts = {item["id"]: item for item in graph["impacts"]}
    differences = {impacts[item["impact_id"]]["description"]: item for item in branch["result"]["changes"]}
    partial = differences["测试：入门成本可能改变。"]
    assert len(partial["removed_parent_ids"]) == len(partial["active_change_ids"]) == 1
    assert partial["evidence_ids"] == selected["evidence_ids"]
    assert differences["测试：实验室可能收到更多反馈。"]["disposition"] == "unchanged"
    assert differences["测试：重复测试搭建可能减少。"]["disposition"] == "removed"

    delayed = client.post(f"{api}/scenarios", json=scenario_inputs(
        selected["id"], {"kind": "timing", "effective_on": "2027-02-01"}, "改到指定日期",
    ))
    assert delayed.status_code == 201, delayed.text
    other = delayed.json()
    assert other["id"] != branch["id"] and other["baseline_hash"] == branch["baseline_hash"]
    assert other["original_condition"]["effective_on"] is None
    assert other["result"]["counts"]["unresolved"] == 4
    assert other["result"]["status"] == "limited"
    # Read again through the normal API after expiring PostgreSQL-backed ORM instances.
    db_session.expire_all()
    assert client.get(f"{api}/scenarios/{branch['id']}").json() == branch
    assert client.get(f"{api}/scenarios/{other['id']}").json() == other
    assert {item["id"] for item in client.get(f"{api}/scenarios").json()} == {branch["id"], other["id"]}

    update = {"name": "工具仍开放", "condition": {"kind": "occurrence", "occurs": True}, "revision": 1}
    result = client.patch(f"{api}/scenarios/{branch['id']}", json=update)
    assert result.status_code == 200, result.text
    edited = result.json()
    assert edited["id"] == branch["id"] and edited["baseline"] == branch["baseline"] and edited["revision"] == 2
    assert edited["result"]["counts"]["unchanged"] == 6
    assert client.patch(f"{api}/scenarios/{branch['id']}", json=update).json()["error"]["code"] == "SCENARIO_STALE_REVISION"
    assert client.delete(f"{api}/scenarios/{branch['id']}?revision=1").status_code == 409
    assert client.delete(f"{api}/scenarios/{branch['id']}?revision=2").json() == {"archived": True}
    assert client.get(f"{api}/scenarios/{branch['id']}").status_code == 404
    assert client.get(f"{api}/scenarios/{other['id']}").json() == other
    assert client.get(api).json() == event_before
    assert client.get(f"{api}/analysis").json() == analysis_before
    assert client.get(f"{api}/impacts").json() == graph
    assert db_session.scalar(select(func.count()).select_from(ModelCall)) == audit_before


def test_m3_invalid_condition_and_foreign_change_rejected(client, db_session, example_event):
    api = f"/api/v1/events/{example_event.id}"
    change = client.get(f"{api}/impacts").json()["changes"][0]["id"]
    before = db_session.scalar(select(func.count()).select_from(Scenario))
    for condition in ({"kind": "timing", "effective_on": "2026-02-30"}, {"kind": "occurrence", "occurs": "false"}, {"kind": "text", "text": "ambiguous"}):
        result = client.post(f"{api}/scenarios", json=scenario_inputs(change, condition))
        assert result.status_code == 422 and result.json()["error"]["code"] == "SCENARIO_INVALID_CONDITION"
    result = client.post(f"{api}/scenarios", json=scenario_inputs(str(uuid4())))
    assert result.status_code == 422 and result.json()["error"]["code"] == "SCENARIO_CHANGE_NOT_FOUND"
    assert db_session.scalar(select(func.count()).select_from(Scenario)) == before


@pytest.mark.parametrize("fault", ["cycle", "duplicate", "missing_parent"])
def test_m3_rejects_invalid_dependency_graph(client, example_event, fault):
    graph = ImpactGraphOut.model_validate(client.get(f"/api/v1/events/{example_event.id}/impacts").json())
    if fault == "cycle":
        graph.impacts[0].parent_ids = [graph.impacts[0].id]
    elif fault == "duplicate":
        graph.impacts.append(graph.impacts[0])
    else:
        graph.impacts[0].parent_ids = [uuid4()]
    with pytest.raises(AppError) as error:
        evaluate_scenario(graph, graph.changes[0].id, OccurrenceCondition(kind="occurrence", occurs=False))
    assert error.value.code == "SCENARIO_INVALID_GRAPH"


def test_m3_shared_evidence_and_missing_roots_stay_unresolved(client, example_event):
    graph = ImpactGraphOut.model_validate(client.get(f"/api/v1/events/{example_event.id}/impacts").json())
    root = next(item for item in graph.changes if item.kind == "official_statement")
    shared = next(item for item in graph.impacts if item.change_ids == [root.id] and not item.parent_ids)
    shared.origin = "shared_evidence"
    result = evaluate_scenario(graph, root.id, OccurrenceCondition(kind="occurrence", occurs=False))
    item = next(row for row in result.changes if row.impact_id == shared.id)
    assert item.disposition == "unresolved" and not item.active_change_ids
    shared.change_ids = []
    shared.origin = "unlinked"
    result = evaluate_scenario(graph, root.id, OccurrenceCondition(kind="occurrence", occurs=False))
    assert next(row for row in result.changes if row.impact_id == shared.id).disposition == "unresolved"
