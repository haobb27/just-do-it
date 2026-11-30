from uuid import UUID

from review_helpers import approve_paths
from sqlalchemy import func, select
from v21_pilot import AI_URL, JU_URL, import_link_pilot

from app.models import Event, Forecast, ModelCall
from app.services.impacts import read_impact_graph


def create_body(target, source, kind, **extra):
    return {"target_event_id": str(target.id), "relation_type": kind,
            "source_evidence_ids": [str(source.evidence[0].id)], "target_evidence_ids": [str(target.evidence[0].id)],
            "reasoning": "按公布日期与原句建立观察关联。", "uncertainties": ["当前材料不足以估计因果效应。"], **extra}


def paths(db, source, joint):
    graph = read_impact_graph(db, source)
    support = next(item for item in graph.impacts if item.world and item.world.relation_type == "policy_channel")
    target_change = read_impact_graph(db, joint).changes[0]
    return str(support.id), str(support.change_ids[0]), str(target_change.id)


def test_actual_official_cross_event_workflow(client, db_session, settings):
    settings.llm_max_calls = 0
    before = db_session.scalar(select(func.count()).select_from(ModelCall))
    policy, macro, joint, ai, entity = import_link_pilot(db_session)
    db_session.commit()
    assert client.get("/api/v1/status").json()["llm"]["zero_call_limit"]
    policy_path = f"/api/v1/events/{policy.id}"
    baseline_graph = client.get(f"{policy_path}/impacts").json()
    impact_id, source_change, target_change = paths(db_session, policy, joint)

    def post(source, body, code=201):
        response = client.post(f"/api/v1/events/{source.id}/links", json=body)
        assert response.status_code == code, response.text
        return response.json()

    invalid = create_body(policy, macro, "precedes", source_evidence_ids=[str(ai.evidence[0].id)])
    assert post(macro, invalid, 422)["error"]["code"] == "EVENT_LINK_BAD_EVIDENCE"
    assert post(policy, create_body(macro, policy, "precedes"), 422)["error"]["code"] == "EVENT_LINK_ORDER"
    assert post(policy, create_body(policy, policy, "precedes"), 422)["error"]["code"] == "EVENT_LINK_SELF"

    macro_link = post(macro, create_body(policy, macro, "precedes"))
    same = create_body(joint, policy, "shared_subject", shared_entity_id=str(entity.id))
    shared = post(policy, same)
    assert post(joint, create_body(policy, joint, "shared_subject", shared_entity_id=str(entity.id)), 200) == shared
    assert post(policy, {**same, "reasoning": "重填说明以验证冲突。"}, 409)["error"]["code"] == "EVENT_LINK_DUPLICATE"

    influence = post(policy, create_body(joint, policy, "possible_influence", supporting_impact_id=impact_id,
                                        target_change_id=target_change,
                                        reasoning="联合事业公告明示在《芯片法》下启动，法案为执行路径提供政策依据。"))
    ai_link = post(policy, create_body(ai, policy, "precedes"))
    assert post(joint, create_body(macro, joint, "precedes"), 409)["error"]["code"] == "EVENT_LINK_CYCLE"
    assert (macro_link["source"]["published_on"], macro_link["target"]["published_on"]) == ("2023-09-14", "2023-09-21")
    assert influence["verification_status"] == "inference" and influence["target"]["evidence"][0]["url"] == JU_URL
    assert ai_link["target"]["domains"] == ["ai"] and ai_link["target"]["evidence"][0]["url"] == AI_URL
    read_links = client.get(f"{policy_path}/links").json()
    assert {link["id"] for link in read_links} == {macro_link["id"], shared["id"], influence["id"], ai_link["id"]}
    assert client.get(f"{policy_path}/impacts").json()["impacts"] == baseline_graph["impacts"]

    def branch(event, change, condition):
        path = f"/api/v1/events/{event.id}/scenarios"
        response = client.post(path, json={"change_id": change, "name": "跨事件条件", "condition": condition})
        assert response.status_code == 201, response.text
        payload = response.json()
        assert client.get(f"{path}/{payload['id']}").json() == payload
        return payload

    closed = branch(policy, source_change, {"kind": "occurrence", "occurs": False})
    changed = {item["link_id"]: item["disposition"] for item in closed["result"]["event_links"]}
    assert changed == {link["id"]: "removed" if link == influence else "unchanged" for link in read_links}
    assert next(item for item in closed["result"]["changes"] if item["impact_id"] == impact_id)["disposition"] == "removed"
    timed = branch(policy, source_change, {"kind": "timing", "effective_on": "2024-01-02"})
    assert next(item for item in timed["result"]["event_links"] if item["link_id"] == influence["id"])["disposition"] == "unresolved"
    target = branch(joint, target_change, {"kind": "occurrence", "occurs": False})
    assert next(item for item in target["result"]["event_links"] if item["link_id"] == influence["id"])["disposition"] == "unresolved"

    ids = [macro_link["id"], influence["id"], ai_link["id"]]
    payload = {"impact_id": impact_id, "source_id": str(policy.news.source_id), "event_link_ids": ids,
               "rule": {"metric": "欧委会公告中可核对的芯片设计支持项目数", "threshold": "1", "unit": "项", "window_days": 90}}
    response = client.post(f"{policy_path}/forecasts", json={**payload, "scenario_id": closed["id"]})
    assert response.status_code == 422 and response.json()["error"]["code"] == "FORECAST_LINK_UNAVAILABLE"
    response = client.post(f"{policy_path}/forecasts", json={**payload, "event_link_ids": [ids[0], ids[0]]})
    assert response.status_code == 422 and response.json()["error"]["code"] == "FORECAST_LINK_REFERENCE"
    approve_paths(client, policy_path)
    response = client.post(f"{policy_path}/forecasts", json=payload)
    assert response.status_code == 201, response.text
    forecast = response.json()
    assert forecast["probability"] is None and forecast["versions"][0]["estimate"]["status"] == "insufficient_evidence"
    snapshot = forecast["versions"][0]["definition"]["event_links"]
    assert [item["id"] for item in snapshot] == ids
    assert {domain for item in snapshot for side in ("source", "target") for domain in item[side]["domains"]} == {
        "ai", "technology_policy", "macroeconomics",
    }
    assert db_session.get(Forecast, UUID(forecast["id"])).definition["event_links"] == snapshot
    later = post(policy, create_body(joint, policy, "precedes"))
    assert client.get(f"{policy_path}/scenarios/{closed['id']}").json() == closed
    assert client.get(f"{policy_path}/forecasts/{forecast['id']}").json() == forecast
    response = client.post(f"{policy_path}/forecasts", json={**payload, "scenario_id": closed["id"], "event_link_ids": [later["id"]]})
    assert response.status_code == 422 and response.json()["error"]["code"] == "FORECAST_LINK_REFERENCE"
    assert db_session.scalar(select(func.count()).select_from(Event)) == 4
    assert db_session.scalar(select(func.count()).select_from(ModelCall)) == before
