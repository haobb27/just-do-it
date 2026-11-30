import json
from uuid import UUID

import httpx
import pytest
from review_helpers import approve_paths
from sqlalchemy import func, select
from test_dossiers import candidate, dossier, item, review

from app.adapters.llm import OpenAICompatibleAdapter
from app.config import DossierEvidenceGrant, Settings
from app.dossier_models import EventDossier
from app.models import Event, ModelCall, utcnow
from app.services.dossiers import scan
from app.services.provenance import material_from_item, observe_material

GRANT = DossierEvidenceGrant(
    terms_url="https://license.example.invalid/fixture", basis="Synthetic text authored for an isolated test",
    local_model_analysis=True, internal_excerpt_display=True, chinese_derivation=True, include_title=False,
)
TITLE = "Orchid Delta Quantum Consortium announces Aurora laboratory investment"


@pytest.fixture
def case(db_session, client, monkeypatch):
    official = item(db_session, "fixture-official", "official", TITLE,
                    "Orchid Delta Quantum Consortium announces US$10 billion investment in Aurora laboratory.")
    media = item(db_session, "fixture-media", "media", TITLE,
                 "Orchid Delta Quantum Consortium announces US$12 billion investment in Aurora laboratory.")
    repost = item(db_session, "fixture-reprint", "publisher", TITLE, official.summary, official.url)
    unreviewed = item(db_session, "fixture-pending", "research", TITLE,
                      "Orchid Delta Quantum Consortium announces US$9 billion investment in Aurora laboratory.")
    versions = {news.id: observe_material(db_session, news, "feed", material_from_item(news), utcnow())[0].id
                for news in (official, media, repost, unreviewed)}
    db_session.commit()
    scan(db_session, versions.keys())
    confirmed = dossier(client, review(client, candidate(db_session, official, media), decision="confirm",
                                      note="Synthetic official and independent trial reporting",
                                      verified_media=[str(media.id)]))
    joined = dossier(client, review(client, candidate(db_session, official, repost), decision="confirm",
                                   note="Synthetic copy of the same source", dossier_id=confirmed["id"]))
    assert candidate(db_session, official, unreviewed).status == "pending"
    config = Settings(llm_provider="local-llama", llm_model="synthetic-adapter", llm_max_calls=8,
                      llm_base_url="http://127.0.0.1:8012/v1", dossier_analysis_enabled=True,
                      dossier_evidence_grants={version: GRANT for version in versions.values()})
    monkeypatch.setattr("app.dossier_api.get_settings", lambda: config)
    return dict(path=f"/api/v1/dossiers/{joined['id']}/analysis", dossier=joined, official=official,
                media=media, repost=repost, version_ids=versions, config=config)


def fake_transport(monkeypatch, case, *, unknown_label=False):
    requests = []

    def handler(request):
        payload = json.loads(request.content)
        requests.append(payload)
        assert str(request.url) == "http://127.0.0.1:8012/v1/chat/completions"
        assert payload["response_format"]["type"] == "json_schema"
        assert "多组独立来源" in payload["messages"][0]["content"]
        candidates = json.loads(payload["messages"][1]["content"])["candidates"]
        assert {row["source_name"] for row in candidates.values()} == {"fixture-official", "fixture-media"}
        assert all(row["field"] == "summary" for row in candidates.values())
        labels = {row["role"]: label for label, row in candidates.items()}
        official = labels["official_original"]
        media = labels["independent_media"]
        claim = dict(description="测试：原始材料分别说明实验室投资金额。", kind="inference",
                     evidence_ids=[official, media] if not unknown_label else ["E99"])
        effect = dict(description="若资金拨付，实验室可能扩充设备。", kind="inference", evidence_ids=[official],
                      target={"name": "实验室", "entity_type": "organization"}, direction="positive",
                      reasoning="拨付后可用于设备采购。", uncertainty="实际拨付和采购计划仍需核实。", indirect_effects=[])
        model_output = dict(overview=claim, entities=[], background=[], changes=[dict(claim, direct_effects=[effect])],
                            cross_domain=[], significance=[], uncertainties=["金额口径不同，尚未核实。"],
                            verification_questions=["官方是否会发布资金拨付日期？"])
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(model_output)}}]})

    test_client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr("app.services.dossier_analysis.get_model_adapter",
                        lambda settings: OpenAICompatibleAdapter(settings, test_client))
    return requests


def test_dossier_analysis_uses_distinct_sources_and_existing_m2_m3_m4(client, db_session, case, monkeypatch):
    requests = fake_transport(monkeypatch, case)
    path = case["path"]
    prior_events = db_session.scalar(select(func.count()).select_from(Event))
    status = client.get(path).json()
    assert status["state"] == "not_started" and status["can_start"]
    assert [item["code"] for item in status["excluded"]] == ["non_independent"]
    assert len(status["sources"]) == 2
    first = client.post(path)
    assert first.status_code == 200, first.text
    event_id = first.json()["event_id"]
    assert first.json()["reused"] is False
    assert client.post(path).json() == {"event_id": event_id, "reused": True}
    assert client.get(path).json()["state"] == "completed"
    assert len(requests) == 1
    event_api = f"/api/v1/events/{event_id}"
    read = client.get(event_api + "/analysis")
    assert read.status_code == 200, read.text
    data = read.json()
    assert data["dossier_id"] == case["dossier"]["id"]
    assert {item["kind"] for item in data["evidence"]} == {"official_statement", "media_report"}
    assert {item["news_item_id"] for item in data["dossier_citations"]} == {str(case["official"].id), str(case["media"].id)}
    assert {item["value"] for item in data["dossier_comparison"]["conflicts"][0]["observations"]} == {
        "10000000000", "12000000000",
    }
    assert all(item["evidence_id"].startswith("ev-") for item in data["dossier_citations"])
    event = db_session.get(Event, UUID(event_id))
    assert {item.news_item_id for item in event.evidence} == {case["official"].id, case["media"].id}
    assert all(entry.verification_status == "unverified" for entry in event.evidence)
    assert db_session.scalar(select(func.count()).select_from(Event)) == prior_events + 1
    assert client.get(f"/api/v1/news/{case['official'].id}/reading").json()["state"] == "new"
    assert db_session.get(EventDossier, UUID(case["dossier"]["id"])).existing_event_id is None
    graph = client.get(event_api + "/impacts").json()
    assert len(graph["impacts"]) == 1
    hypothetical = client.post(event_api + "/scenarios", json={
        "name": "测试：假设投资变化未发生", "change_id": graph["changes"][0]["id"],
        "condition": {"kind": "occurrence", "occurs": False},
    })
    assert hypothetical.status_code in (200, 201), hypothetical.text
    branch = hypothetical.json()
    assert client.get(f"{event_api}/scenarios/{branch['id']}").json() == branch
    assert client.get(event_api + "/impacts").json() == graph
    approve_paths(client, event_api)
    for index, extra in enumerate([{}, {"scenario_id": branch["id"]}], 1):
        forecast = client.post(event_api + "/forecasts", json={
            "impact_id": graph["impacts"][0]["id"], "source_id": str(case["official"].source_id),
            "rule": {"metric": f"测试窗口内实验室拨付公告数量 {index}", "unit": "次", "threshold": "1", "window_days": 2},
            **extra,
        })
        if extra:
            assert forecast.status_code == 422 and forecast.json()["error"]["code"] == "insufficient_evidence"
            continue
        assert forecast.status_code == 201, forecast.text
        record = forecast.json()
        assert record["probability"] is None
        assert record["versions"][0]["estimate"]["status"] == "insufficient_evidence"
        assert client.get(f"{event_api}/forecasts/{record['id']}").json() == record
    assert client.get(event_api + "/analysis").json() == data

    updated = material_from_item(case["media"]).model_copy(update={
        "summary": "Orchid Delta Quantum Consortium announces US$13 billion investment in Aurora laboratory.",
    })
    version, created = observe_material(db_session, case["media"], "feed", updated, utcnow())
    assert created
    db_session.commit()
    assert client.get(path).json()["event_id"] == event_id
    case["config"].dossier_evidence_grants[version.id] = GRANT
    no_current = client.get(path).json()
    assert no_current["state"] == "not_started" and no_current["versions"][0]["event_id"] == event_id
    second = client.post(path)
    assert second.status_code == 200, second.text
    assert second.json()["event_id"] != event_id and len(requests) == 2
    assert client.get(event_api + "/analysis").json() == data
    assert len(client.get(path).json()["versions"]) == 2


def test_missing_grant_and_budget_stop_before_adapter(client, db_session, case, monkeypatch):
    def never(_):
        pytest.fail("Model was reached without a complete grant")

    monkeypatch.setattr("app.services.dossier_analysis.get_model_adapter", never)
    orig = case["config"].dossier_evidence_grants.pop(case["version_ids"][case["media"].id])
    response = client.post(case["path"])
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "DOSSIER_INSUFFICIENT_MATERIAL"
    assert client.get(case["path"]).json()["state"] == "insufficient_material"
    assert db_session.scalar(select(func.count()).select_from(ModelCall)) == 0
    case["config"].dossier_evidence_grants[case["version_ids"][case["media"].id]] = orig
    case["config"].llm_provider = "qoder-sdk"
    assert client.post(case["path"]).status_code == 503
    assert db_session.scalar(select(func.count()).select_from(ModelCall)) == 0


def test_unknown_evidence_id_is_audited_and_never_saved(client, db_session, case, monkeypatch):
    requests = fake_transport(monkeypatch, case, unknown_label=True)
    response = client.post(case["path"])
    assert response.status_code == 502, response.text
    assert response.json()["error"]["code"] == "ANALYSIS_UNGROUNDED_EVIDENCE"
    status = client.get(case["path"]).json()
    assert status["state"] == "evidence_failed" and not status["versions"]
    assert len(requests) == 1
    call = db_session.scalar(select(ModelCall))
    assert call.status == "failed" and call.error_code == "ANALYSIS_UNGROUNDED_EVIDENCE"
    assert not db_session.scalars(select(Event).where(Event.analysis_dossier_id.is_not(None))).all()
