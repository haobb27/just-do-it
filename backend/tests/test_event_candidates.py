from datetime import datetime, timezone

from review_helpers import approve_paths
from sqlalchemy import select
from v22_pilot import import_candidate_pilot

from app.models import ImpactRelation, NewsItem, Source
from app.schemas import AnalysisOutput
from app.services.analysis import persist_event
from app.services.translations import event_texts


def check(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def test_official_import_candidates_require_review_before_scenario_and_forecast(client, db_session, settings):
    settings.llm_max_calls = 0
    policy, joint = import_candidate_pilot(db_session)
    db_session.commit()
    source, target = f"/api/v1/events/{policy.id}", f"/api/v1/events/{joint.id}"
    view_before = check(client.get(source + "/analysis"))
    graph = check(client.get(source + "/impacts"))
    support = next(item for item in graph["impacts"] if item["world"]["relation_type"] == "policy_channel")
    candidate = next(row for row in check(client.get(target + "/link-candidates")) if row["relation_type"] == "shared_subject")
    assert candidate["status"] == "pending" and candidate["days_apart"] == 70
    assert policy.title in set(event_texts(db_session, joint))
    assert {item["kind"] for item in candidate["signals"]} >= {"shared_entity", "topic", "time"}
    assert all(side["evidence"] for side in (candidate["source"], candidate["target"]))
    assert check(client.get(source + "/links")) == []
    assert check(client.get(target + "/links")) == []
    options = {"impact_id": support["id"], "source_id": str(policy.news.source_id), "rule": {
        "metric": "公开支持项目数量", "threshold": "1", "unit": "项", "window_days": 90}}
    approve_paths(client, source)
    original = check(client.post(source + "/forecasts", json=options), 201)
    error = check(client.post(source + "/forecasts", json={**options, "event_link_ids": [candidate["id"]]}), 422)
    assert error["error"]["code"] == "FORECAST_LINK_REFERENCE"
    for path in (source, target, target):
        check(client.post(path + "/link-candidates/discover"))
    assert [item for item in check(client.get(target + "/link-candidates")) if item["relation_type"] == "shared_subject"] == [candidate]
    request = {"decision": "accepted", "reviewer": "隔离验收", "note": "核对两端官方引文指向同一部法案。", "expected_reviews": 0}
    review_url = target + f"/link-candidates/{candidate['id']}/review"
    accepted = check(client.post(review_url, json=request))
    link = check(client.get(source + "/links"))[0]
    assert accepted["status"] == "accepted" and accepted["event_link_id"] == link["id"]
    assert len(accepted["reviews"]) == 1 and accepted["reviews"][0]["note"] == request["note"]
    assert check(client.post(review_url, json=request), 409)["error"]["code"] == "CANDIDATE_STALE_REVIEW"
    branch = check(client.post(source + "/scenarios", json={"name": "审批后情景", "change_id": support["change_ids"][0],
        "condition": {"kind": "occurrence", "occurs": False}}), 201)
    assert branch["result"]["event_links"][0]["link_id"] == link["id"]
    forecast = check(client.post(source + "/forecasts", json={**options, "event_link_ids": [link["id"]]}), 201)
    assert forecast["probability"] is None and forecast["versions"][0]["estimate"]["status"] == "insufficient_evidence"
    assert forecast["definition"]["event_links"][0] == link
    assert check(client.get(source + "/analysis")) == view_before
    assert check(client.get(source + f"/forecasts/{original['id']}")) == original


def test_topic_and_same_day_cross_reference_stay_out_of_formal_graph(client, db_session):
    source = Source(name="测试假资料", website_url="https://fixture.invalid/", feed_url="", source_kind="demo", usage_notes="测试案例")
    db_session.add(source)
    db_session.flush()

    def example(key, title, note, day):
        url = f"https://fixture.invalid/{key}"
        item = NewsItem(source=source, external_id=key, title=title, summary=note, url=url, is_demo=True,
                        published_at=datetime(2024, 1, day, tzinfo=timezone.utc), domain="ai")
        db_session.add(item)
        db_session.flush()
        return persist_event(db_session, item, AnalysisOutput(summary=note, summary_kind="assumption",
            changes=[{"description": note, "kind": "assumption", "evidence_indices": [0]}], entities=[],
            evidence=[{"quote": note, "url": url, "kind": "assumption"}], uncertainties=["合成测试"],
            impacts=[{"target": "芯片企业", "description": "影响未知", "kind": "assumption", "direction": "unknown", "evidence_indices": [0]}]),
            provider=None, model_name=None, demo=True)

    old = example("old", "Chip 词条甲", "固定测试甲", 2)
    new = example("new", "Chip 词条乙", "固定测试乙提及 https://fixture.invalid/old", 2)
    path = f"/api/v1/events/{new.id}"
    db_session.commit()
    candidate, = check(client.get(path + "/link-candidates"))
    assert candidate["relation_type"] == "related_context" and candidate["days_apart"] == 0
    assert {item["kind"] for item in candidate["signals"]} == {"topic", "source_reference", "time", "impact_object"}
    assert candidate["status"] == "insufficient_evidence"
    review = {"decision": "accepted", "reviewer": "验收", "note": "尝试接受不合法候选。", "expected_reviews": 0}
    url = path + f"/link-candidates/{candidate['id']}/review"
    assert check(client.post(url, json=review), 422)["error"]["code"] == "CANDIDATE_EVIDENCE_REQUIRED"
    rejected = check(client.post(url, json={**review, "decision": "rejected"}))
    assert rejected["status"] == "rejected" and rejected["event_link_id"] is None
    check(client.post(path + "/link-candidates/discover"))
    assert check(client.get(path + "/link-candidates")) == [rejected]
    assert check(client.get(path + "/links")) == []
    assert check(client.get(f"/api/v1/events/{old.id}/links")) == []
    assert db_session.scalar(select(ImpactRelation.id).where(ImpactRelation.event_id == old.id))
