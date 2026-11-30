from uuid import UUID

from review_helpers import approve_paths
from sqlalchemy import func, select
from test_event_candidates import check
from test_event_links import create_body
from v23_corpus import SOURCE, seed_corpus

from app.models import ModelCall


def test_world_search_combines_filters_and_pages(client, db_session):
    corpus = seed_corpus(db_session)
    endpoint = "/api/v1/world/workbench"
    result = check(client.get(endpoint, params={"limit": 2}))
    assert result["total"] == 9 and len(result["items"]) == 2
    assert {item["world"]["importance"] for item in result["items"]} == {5}
    page_two = check(client.get(endpoint, params={"limit": 2, "offset": 2}))
    assert {item["id"] for item in page_two["items"]}.isdisjoint(item["id"] for item in result["items"])
    options = check(client.get(endpoint + "/options"))
    assert options["regions"] == ["CA", "EU", "GB", "JP"]
    assert options["sources"] == [{"id": str(corpus["ai"].news.source_id), "name": SOURCE}]
    for term in ("港湾电网", "Harbor Grid", "allocations"):
        result = check(client.get(endpoint, params={"domain": "energy_climate", "q": term, "region": "CA",
                       "date_from": "2026-11-02", "date_to": "2026-11-02", "source_id": options["sources"][0]["id"]}))
        item, = result["items"]
        assert item["id"] == str(corpus["energy"].id)
        assert item["subjects"] == ["Harbor Grid"] and item["evidence_status"] == "demo"
        assert item["news"]["translation"]["title_zh"] == "港湾电网试验调峰配额"
        assert item["news"]["title"] == "Harbor Grid pilots balancing allocations"
        assert item["world"]["published_on"] == "2026-11-03"
    assert check(client.get(endpoint, params={"q": "错峰演练", "domain": "ai"}))["total"] == 2
    assert check(client.get(endpoint, params={"q": "%"}))["total"] == 0
    assert check(client.get(endpoint, params={"date_from": "2026-11-03", "date_to": "2026-11-02"}), 422)
    assert check(client.get(endpoint, params={"sort": "recent", "limit": 1}))["items"][0]["id"] == str(corpus["culture"].id)


def test_corpus_link_review_reuse_and_m1_to_m4(client, db_session, settings):
    settings.llm_max_calls = 0
    corpus = seed_corpus(db_session)
    ai, energy, finance, macro, diplomacy, geo, policy, culture, repeat = (
        corpus[key] for key in ("ai", "energy", "finance", "macro", "diplomacy", "geo", "policy", "culture", "repeat-ai")
    )

    def path(event):
        return f"/api/v1/events/{event.id}"

    def candidate(left, right):
        return next(row for row in check(client.get(path(left) + "/link-candidates"))
                    if {row["source"]["id"], row["target"]["id"]} == {str(left.id), str(right.id)})

    def review(left, row, decision, expected_status=200):
        return check(client.post(path(left) + f"/link-candidates/{row['id']}/review", json={
            "decision": decision, "reviewer": "隔离验收", "note": "已核对虚构测试材料。", "expected_reviews": 0,
        }), expected_status)

    direct, indirect = candidate(ai, energy), candidate(ai, finance)
    for row, signal in ((direct, "direct_impact"), (indirect, "indirect_impact")):
        assert row["relation_type"] == "possible_influence" and row["status"] == "pending"
        assert row["chronology_basis"] == "occurrence" and row["source"]["id"] == str(ai.id)
        assert signal in {item["kind"] for item in row["signals"]}
        assert row["source"]["evidence"] and row["target"]["evidence"]
    chronology = candidate(diplomacy, geo)
    assert chronology["relation_type"] == "precedes" and chronology["source"]["id"] == str(diplomacy.id)

    duplicate = candidate(ai, repeat)
    assert "duplicate_source" in {item["kind"] for item in duplicate["signals"]}
    assert review(ai, duplicate, "accepted", 422)["error"]["code"] == "CANDIDATE_EVIDENCE_REQUIRED"
    assert check(client.post(path(ai) + "/links", json=create_body(repeat, ai, "precedes")), 422)["error"]["code"] == "EVENT_LINK_DUPLICATE_SOURCE"
    weak = candidate(policy, culture)
    assert weak["status"] == "insufficient_evidence" and weak["proposal"] is None
    rejected = review(policy, weak, "rejected")
    assert rejected["status"] == "rejected" and rejected["event_link_id"] is None
    check(client.post(path(culture) + "/link-candidates/discover"))
    assert candidate(policy, culture) == rejected

    assert check(client.post(path(finance) + "/links", json=create_body(ai, finance, "precedes")), 422)["error"]["code"] == "EVENT_LINK_ORDER"
    accepted = review(ai, direct, "accepted")
    indirect_link = review(ai, indirect, "accepted")
    check(client.post(path(energy) + "/link-candidates/discover"))
    assert candidate(ai, energy) == accepted and candidate(ai, finance) == indirect_link
    assert check(client.post(path(finance) + "/links", json=create_body(ai, finance, "precedes")), 409)["error"]["code"] == "EVENT_LINK_CYCLE"
    assert check(client.post(path(energy) + "/links", json=create_body(macro, energy, "precedes")), 201)
    graph = check(client.get(path(ai) + "/impacts"))
    link = next(link for link in graph["event_links"] if link["id"] == accepted["event_link_id"])
    impact = next(item for item in graph["impacts"] if item["id"] == link["supporting_impact_id"])
    assert UUID(link["source"]["evidence"][0]["id"]) == ai.evidence[0].id
    branch = check(client.post(path(ai) + "/scenarios", json={"name": "测试关停",
                   "change_id": impact["change_ids"][0], "condition": {"kind": "occurrence", "occurs": False}}), 201)
    assert next(row for row in branch["result"]["event_links"] if row["link_id"] == link["id"])["disposition"] == "removed"
    approve_paths(client, path(ai))
    forecast = check(client.post(path(ai) + "/forecasts", json={
        "impact_id": impact["id"], "source_id": str(ai.news.source_id), "event_link_ids": [link["id"]],
        "rule": {"metric": "合成调峰配额记录数", "threshold": "1", "unit": "条", "window_days": 30},
    }), 201)
    assert forecast["probability"] is None and forecast["versions"][0]["estimate"]["status"] == "insufficient_evidence"
    assert forecast["versions"][0]["definition"]["event_links"] == [link]
    assert check(client.get(path(ai) + "/forecasts/" + forecast["id"])) == forecast
    for status, expected in (("accepted", {ai.id, energy.id, finance.id, macro.id}), ("rejected", {policy.id, culture.id})):
        found = check(client.get("/api/v1/world/workbench", params={"review_status": status}))["items"]
        assert {UUID(item["id"]) for item in found} == expected
    assert db_session.scalar(select(func.count()).select_from(ModelCall)) == 0
