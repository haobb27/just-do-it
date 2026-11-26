"""PostgreSQL integration tests with test-only HTTP/model stubs."""

import hashlib
import json
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import func, select

from app import api
from app.adapters.llm import PROMPT_VERSION, OpenAICompatibleAdapter
from app.adapters.sources import RSSAdapter
from app.evidence import model_source
from app.models import (
    Entity,
    Event,
    EventChange,
    Evidence,
    Forecast,
    ImpactRelation,
    NewsItem,
    Scenario,
    Source,
)
from app.schemas import AnalysisOutput, ErrorEnvelope
from app.seed import SOURCE_DEFINITIONS, seed_sources
from app.services import ingestion
from app.services.analysis import source_snapshot

pytestmark = pytest.mark.usefixtures("db_session")


def count_rows(db, model):
    return db.scalar(select(func.count()).select_from(model))


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    envelope = ErrorEnvelope.model_validate(response.json())
    assert set(response.json()) == {"error"}
    assert set(response.json()["error"]) == {"code", "message", "request_id"}
    assert envelope.error.code == code
    assert envelope.error.message
    UUID(envelope.error.request_id)
    return envelope.error


def completion(content, finish_reason="stop"):
    return httpx.Response(
        200,
        json={
            "choices": [{"finish_reason": finish_reason, "message": {"content": content}}],
        },
    )


@pytest.fixture
def install_model(settings, llm_settings, monkeypatch):
    """Opt in to a fake configured model ONLY with a pinned MockTransport."""
    with ExitStack() as stack:

        def install(handler):
            for field in ("llm_provider", "llm_base_url", "llm_api_key", "llm_model"):
                setattr(settings, field, getattr(llm_settings, field))
            requests = []

            def capture(request):
                requests.append(request)
                return handler(request)

            http_client = stack.enter_context(httpx.Client(transport=httpx.MockTransport(capture)))
            adapter = OpenAICompatibleAdapter(settings, http_client)
            monkeypatch.setattr(api, "get_model_adapter", lambda configured_settings: adapter)
            return requests

        yield install


def test_health_uses_dedicated_test_engine_and_status_disables_model(client, settings):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
    assert UUID(response.headers["x-request-id"])
    response = client.get("/api/v1/status")
    assert response.status_code == 200
    body = response.json()
    assert settings.llm_provider == "disabled"
    assert body["llm"] == {"configured": False, "zero_call_limit": False, "provider": "disabled", "model": None}
    assert body["domains"] == [
        "ai", "macroeconomics", "technology_policy", "finance", "international_politics",
        "geopolitics", "policy_regulation", "energy_climate", "culture_society",
    ]
    assert body["forecast_engine_enabled"] is True
    assert body["scenario_engine_enabled"] is True


def test_seed_sources_is_idempotent_and_does_not_create_news_or_demo(db_session, client):
    news_before = count_rows(db_session, NewsItem)
    events_before = count_rows(db_session, Event)
    names = [definition["name"] for definition in SOURCE_DEFINITIONS]
    seed_sources(db_session)
    first = {item.name: item.id for item in db_session.scalars(select(Source).where(Source.name.in_(names)))}
    seed_sources(db_session)
    second = list(db_session.scalars(select(Source).where(Source.name.in_(names))))
    assert len(first) == len(names) == len(second)
    assert {item.name: item.id for item in second} == first
    expected = {item["name"]: (item["adapter_type"], item["enabled"]) for item in SOURCE_DEFINITIONS}
    assert {item.name: (item.adapter_type, item.enabled) for item in second} == expected
    assert count_rows(db_session, NewsItem) == news_before
    assert count_rows(db_session, Event) == events_before
    response = client.get("/api/v1/sources")
    assert response.status_code == 200
    assert set(first.values()) <= {UUID(item["id"]) for item in response.json()}
    assert db_session.get_bind().in_transaction(), "seed commit must not commit the outer test transaction"


def test_demo_is_explicit_idempotent_and_never_model_generated(client, db_session, monkeypatch):
    def forbidden_model(settings):
        pytest.fail("Demo creation must not invoke a model adapter")

    monkeypatch.setattr(api, "get_model_adapter", forbidden_model)
    live_before = db_session.scalar(
        select(func.count()).select_from(NewsItem).where(NewsItem.is_demo.is_(False))
    )
    first = client.post("/api/v1/demo")
    assert first.status_code == 200, first.text
    second = client.post("/api/v1/demo")
    assert second.status_code == 200
    assert first.json() == second.json()
    assert "非模型输出" in first.json()["message"]
    event_id = first.json()["event_id"]
    news_id = first.json()["news_id"]
    detail_response = client.get(f"/api/v1/news/{news_id}")
    assert detail_response.status_code == 200
    detail = detail_response.json()
    assert detail["is_demo"] is True
    assert detail["published_at"] is None
    assert "演示" in detail["title"]
    response = client.get(f"/api/v1/events/{event_id}/analysis")
    assert response.status_code == 200
    analysis = response.json()
    assert analysis["is_demo"] is True
    assert analysis["generation_method"] == "demo_fixture"
    assert analysis["model_name"] is None and analysis["provider"] is None
    assert all(item["verification_status"] == "demo" for item in analysis["evidence"])
    assert all(item["source_kind"] == "demo" for item in analysis["evidence"])
    assert analysis["limitations"]
    event = db_session.get(Event, UUID(event_id))
    assert event.input_snapshot["is_demo"] is True
    assert event.news.source.enabled is False
    assert event.news.source.adapter_type == "demo"
    assert (
        db_session.scalar(select(func.count()).select_from(NewsItem).where(NewsItem.is_demo.is_(False)))
        == live_before
    )


def test_demo_disabled_does_not_create_data(client, db_session, settings):
    before = {model: count_rows(db_session, model) for model in (Source, NewsItem, Event)}
    settings.allow_demo = False
    assert_error(client.post("/api/v1/demo"), 403, "DEMO_DISABLED")
    assert {model: count_rows(db_session, model) for model in before} == before


def test_demo_analyze_returns_409_without_model_call(client, monkeypatch):
    demo = client.post("/api/v1/demo")
    assert demo.status_code == 200
    adapter = Mock()
    monkeypatch.setattr(api, "get_model_adapter", lambda settings: adapter)
    assert_error(
        client.post(f"/api/v1/news/{demo.json()['news_id']}/analyze"), 409, "DEMO_ANALYSIS_FORBIDDEN"
    )
    adapter.analyze.assert_not_called()


def test_news_pagination_source_and_demo_filters(client, db_session, source, news):
    start = datetime(2026, 11, 20, tzinfo=timezone.utc)
    news.fetched_at = start

    def add_news(owner, offset, *, demo=False, domain="ai"):
        item = NewsItem(
            source=owner,
            source_id=owner.id,
            external_id=uuid4().hex,
            title=f"TEST ONLY page {offset}",
            summary="Test-only pagination row",
            url=f"https://openai.com/test-only/page-{offset}",
            published_at=None,
            fetched_at=start + timedelta(seconds=offset),
            domain=domain,
            is_demo=demo,
        )
        db_session.add(item)
        db_session.flush()
        return item

    newer = add_news(source, 1)
    demo = add_news(source, 2, demo=True)
    out_of_domain = add_news(source, 3, domain="other")
    other_source = Source(
        name=f"TEST_ONLY other {uuid4().hex}",
        adapter_type="rss",
        source_kind="publisher",
        feed_url="https://huggingface.co/blog/feed.xml",
        website_url="https://huggingface.co",
        usage_notes="Test-only pagination fixture",
        enabled=True,
    )
    db_session.add(other_source)
    db_session.flush()
    other = add_news(other_source, 4)
    params = {"source_id": str(source.id), "limit": 1, "offset": 1}
    response = client.get("/api/v1/news", params=params)
    assert response.status_code == 200, response.text
    page = response.json()
    assert (page["total"], page["limit"], page["offset"]) == (3, 1, 1)
    assert [item["id"] for item in page["items"]] == [str(newer.id)]
    for mode, expected in [("all", [demo, newer, news]), ("live", [newer, news]), ("demo", [demo])]:
        response = client.get("/api/v1/news", params={"source_id": str(source.id), "data_mode": mode})
        assert response.status_code == 200
        page = response.json()
        assert page["total"] == len(expected)
        assert [item["id"] for item in page["items"]] == [str(item.id) for item in expected]
        assert all(item["id"] != str(other.id) for item in page["items"])
        assert all(item["domain"] == "ai" for item in page["items"])
    empty = client.get("/api/v1/news", params={"source_id": str(source.id), "offset": 99}).json()
    assert empty["items"] == [] and empty["total"] == 3
    assert_error(client.get(f"/api/v1/news/{out_of_domain.id}"), 404, "NEWS_NOT_FOUND")
    detail = client.get(f"/api/v1/news/{news.id}")
    assert detail.status_code == 200
    assert detail.json()["event_id"] is None


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("/api/v1/news/{id}", "NEWS_NOT_FOUND"),
        ("/api/v1/events/{id}", "EVENT_NOT_FOUND"),
        ("/api/v1/events/{id}/analysis", "EVENT_NOT_FOUND"),
        ("/api/v1/route-that-does-not-exist", "HTTP_ERROR"),
    ],
)
def test_get_404_uses_uniform_error_envelope(client, path, code):
    response = client.get(path.format(id=uuid4()))
    error = assert_error(response, 404, code)
    assert response.headers["x-request-id"] == error.request_id


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/news/not-a-uuid",
        "/api/v1/events/not-a-uuid",
        "/api/v1/events/not-a-uuid/analysis",
        "/api/v1/news?limit=0",
        "/api/v1/news?limit=101",
        "/api/v1/news?offset=-1",
        "/api/v1/news?source_id=invalid",
        "/api/v1/news?data_mode=production",
    ],
)
def test_get_422_uses_uniform_error_envelope(client, path):
    response = client.get(path)
    error = assert_error(response, 422, "VALIDATION_ERROR")
    assert response.headers["x-request-id"] == error.request_id


@pytest.mark.parametrize(
    "body", [{"source_ids": []}, {"source_ids": ["invalid"]}, {"url": "http://127.0.0.1"}]
)
def test_ingestion_validation_forbids_empty_ids_and_arbitrary_urls(client, body):
    assert_error(client.post("/api/v1/ingestions", json=body), 422, "VALIDATION_ERROR")


@pytest.mark.parametrize("path", ["/api/v1/demo", "/api/v1/ingestions"])
def test_untrusted_origin_is_rejected_before_writes(client, db_session, path):
    before = {model: count_rows(db_session, model) for model in (Source, NewsItem, Event)}
    response = client.post(path, json={}, headers={"origin": "https://evil.invalid"})
    assert_error(response, 403, "ORIGIN_FORBIDDEN")
    assert {model: count_rows(db_session, model) for model in before} == before


def test_allowed_origin_write_is_not_rejected_as_untrusted(client, settings):
    settings.allow_demo = False
    assert_error(
        client.post("/api/v1/demo", headers={"origin": "http://localhost:3000"}), 403, "DEMO_DISABLED"
    )


@pytest.mark.parametrize("mode", ["missing", "disabled", "demo"])
def test_ingestion_rejects_ineligible_source_before_fetch(client, source, db_session, monkeypatch, mode):
    def forbidden_fetch(*args):
        pytest.fail("An ineligible source must not be fetched")

    monkeypatch.setattr(ingestion, "get_source_adapter", forbidden_fetch)
    requested_id = source.id
    if mode == "missing":
        requested_id = uuid4()
    elif mode == "disabled":
        source.enabled = False
    else:
        source.adapter_type = "demo"
    db_session.flush()
    assert_error(
        client.post("/api/v1/ingestions", json={"source_ids": [str(requested_id)]}), 404, "SOURCE_NOT_FOUND"
    )


def test_rss_ingestion_is_idempotent_and_not_demo(client, db_session, source, settings, monkeypatch):
    document = b"""<rss version="2.0"><channel><title>TEST ONLY</title><item>
    <guid>test-only-ingested</guid><title>TEST ONLY ingested release</title>
    <link>https://openai.com/test-only/ingested</link><description>Test-only excerpt</description>
    </item></channel></rss>"""
    events_before = count_rows(db_session, Event)
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=document))
    ) as http_client:
        monkeypatch.setattr(
            ingestion, "get_source_adapter", lambda adapter_type, config: RSSAdapter(settings, http_client)
        )
        for inserted, skipped in [(1, 0), (0, 1)]:
            response = client.post("/api/v1/ingestions", json={"source_ids": [str(source.id)]})
            assert response.status_code == 200, response.text
            result = response.json()
            assert result["inserted"] == inserted
            assert len(result["results"]) == 1
            assert result["results"][0]["status"] == "ok"
            assert result["results"][0]["skipped"] == skipped
            assert result["results"][0]["error"] is None
    items = list(db_session.scalars(select(NewsItem).where(NewsItem.source_id == source.id)))
    assert len(items) == 1
    assert items[0].is_demo is False and items[0].published_at is None
    assert items[0].external_id == hashlib.sha256(b"test-only-ingested").hexdigest()
    assert items[0].event is None
    db_session.refresh(source)
    assert source.last_status == "ok" and source.last_error is None
    assert source.last_fetched_at is not None
    assert count_rows(db_session, Event) == events_before


@pytest.mark.parametrize(
    ("mode", "code"),
    [("http", "FEED_HTTP_ERROR"), ("invalid", "FEED_INVALID"), ("timeout", "FEED_TIMEOUT")],
)
def test_ingestion_error_persists_status_but_never_creates_demo(
    client, db_session, source, settings, monkeypatch, mode, code
):
    before = {model: count_rows(db_session, model) for model in (Source, NewsItem, Event)}

    def handler(request):
        if mode == "timeout":
            raise httpx.ReadTimeout("TEST ONLY timeout", request=request)
        return httpx.Response(503 if mode == "http" else 200, content=b"TEST ONLY invalid XML")

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        monkeypatch.setattr(
            ingestion, "get_source_adapter", lambda adapter_type, config: RSSAdapter(settings, http_client)
        )
        response = client.post("/api/v1/ingestions", json={"source_ids": [str(source.id)]})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["inserted"] == 0
    assert len(result["results"]) == 1
    assert result["results"][0]["status"] == "error"
    assert result["results"][0]["inserted"] == 0
    assert result["results"][0]["skipped"] == 0
    assert result["results"][0]["error"].startswith(code + ":")
    assert {model: count_rows(db_session, model) for model in before} == before
    db_session.refresh(source)
    assert source.last_status == "error"
    assert source.last_error == result["results"][0]["error"]
    assert source.last_fetched_at is not None


def test_model_analysis_persists_graph_and_repeat_does_not_call_model(
    client, db_session, news, analysis_output, install_model, model_response
):
    requests = install_model(
        lambda request: completion(model_response(
            json.loads(json.loads(request.content)["messages"][1]["content"]), analysis_output
        ))
    )
    expected_snapshot = source_snapshot(news)
    response = client.post(f"/api/v1/news/{news.id}/analyze")
    assert response.status_code == 200, response.text
    body = response.json()
    event_id = UUID(body["id"])
    assert body["generation_method"] == "model"
    assert body["is_demo"] is False
    assert body["provider"] == "openai-compatible"
    assert body["model_name"] == "TEST_ONLY_MODEL"
    assert body["news"]["event_id"] == str(event_id)
    assert body["prompt_version"] == PROMPT_VERSION
    expected_hash = hashlib.sha256(
        json.dumps(expected_snapshot, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    assert body["input_hash"] == expected_hash
    assert len(requests) == 1
    assert json.loads(json.loads(requests[0].content)["messages"][1]["content"]) == model_source(expected_snapshot)
    second = client.post(f"/api/v1/news/{news.id}/analyze")
    assert second.status_code == 200
    assert second.json()["id"] == str(event_id)
    assert len(requests) == 1
    db_session.expire_all()
    event = db_session.get(Event, event_id)
    assert event.input_snapshot == expected_snapshot
    assert event.analysis_json == analysis_output.model_dump(mode="json")
    assert {(entity.name, entity.entity_type) for entity in event.entities} == {
        (entity.name, entity.entity_type) for entity in analysis_output.entities
    }
    assert len(event.entities) == len(analysis_output.entities)
    changes = list(db_session.scalars(select(EventChange).where(EventChange.event_id == event_id)))
    evidence = list(db_session.scalars(select(Evidence).where(Evidence.event_id == event_id)))
    impacts = list(db_session.scalars(select(ImpactRelation).where(ImpactRelation.event_id == event_id)))
    assert len(changes) == len(evidence) == len(impacts) == 1
    assert changes[0].description == analysis_output.changes[0].description
    assert changes[0].kind == "official_statement" and changes[0].evidence_indices == [0]
    assert evidence[0].quote == analysis_output.evidence[0].quote
    assert evidence[0].url == news.url and evidence[0].news_item_id == news.id
    assert evidence[0].position == 0 and evidence[0].verification_status == "unverified"
    assert evidence[0].source_kind == "official" and evidence[0].kind == "official_statement"
    assert impacts[0].target == analysis_output.impacts[0].target
    assert impacts[0].description == analysis_output.impacts[0].description
    assert impacts[0].direction == "positive" and impacts[0].kind == "inference"
    assert impacts[0].evidence_indices == [0] and impacts[0].target_event_id is None
    assert (
        db_session.scalar(select(func.count()).select_from(Event).where(Event.news_item_id == news.id)) == 1
    )
    assert (
        db_session.scalar(select(func.count()).select_from(Forecast).where(Forecast.event_id == event_id))
        == 0
    )
    assert (
        db_session.scalar(select(func.count()).select_from(Scenario).where(Scenario.event_id == event_id))
        == 0
    )
    detail = client.get(f"/api/v1/events/{event_id}")
    assert detail.status_code == 200 and detail.json()["news"]["id"] == str(news.id)
    response = client.get(f"/api/v1/events/{event_id}/analysis")
    assert response.status_code == 200
    analysis = response.json()
    assert analysis["analysis"] == analysis_output.model_dump(mode="json")
    assert analysis["evidence"][0]["verification_status"] == "unverified"
    assert analysis["limitations"]


@pytest.mark.parametrize(
    ("mode", "status", "code"),
    [
        ("disabled", 503, "LLM_NOT_CONFIGURED"),
        ("invalid", 502, "LLM_INVALID_OUTPUT"),
        ("truncated", 502, "LLM_INCOMPLETE"),
        ("timeout", 504, "LLM_TIMEOUT"),
        ("unauthorized", 502, "LLM_AUTH_FAILED"),
        ("fact", 502, "ANALYSIS_UNVERIFIED_FACT"),
        ("aggregator", 502, "ANALYSIS_FALSE_OFFICIAL"),
        ("quote", 502, "ANALYSIS_UNGROUNDED_EVIDENCE"),
        ("url", 502, "ANALYSIS_UNGROUNDED_EVIDENCE"),
        ("impact", 502, "ANALYSIS_CONFIRMED_IMPACT"),
        ("citation", 502, "LLM_INVALID_OUTPUT"),
    ],
)
def test_failed_analysis_creates_no_event_or_partial_graph(
    client,
    db_session,
    news,
    analysis_output,
    install_model,
    model_response,
    monkeypatch,
    settings,
    caplog,
    mode,
    status,
    code,
):
    models = (Event, Entity, EventChange, Evidence, ImpactRelation, Forecast, Scenario)
    before = {model: count_rows(db_session, model) for model in models}
    payload = analysis_output.model_dump(mode="json")
    if mode == "fact":
        payload["summary_kind"] = "fact"
    elif mode == "aggregator":
        news.source.source_kind = "publisher"
    elif mode == "quote":
        payload["evidence"][0]["quote"] = "TEST ONLY invented quote unsupported by source"
    elif mode == "url":
        payload["evidence"][0]["url"] = "https://evil.invalid/invented"
    elif mode == "impact":
        payload["impacts"][0]["kind"] = "official_statement"
    elif mode == "citation":
        payload["changes"][0]["evidence_indices"] = [999]
    db_session.flush()

    def handler(request):
        if mode == "timeout":
            raise httpx.ReadTimeout("TEST ONLY " + settings.llm_api_key.get_secret_value(), request=request)
        if mode == "unauthorized":
            return httpx.Response(401, text="TEST ONLY " + settings.llm_api_key.get_secret_value())
        if mode == "invalid":
            return completion("not JSON")
        source = json.loads(json.loads(request.content)["messages"][1]["content"])
        # Raw quote/URL fabrication is injected after conversion, at the service boundary.
        content = model_response(source, analysis_output if mode in {"quote", "url"} else payload)
        return completion(content, "length" if mode == "truncated" else "stop")

    if mode in {"quote", "url"}:
        original_analyze = OpenAICompatibleAdapter.analyze

        def analyze_with_bad_evidence(adapter, source):
            original_analyze(adapter, source)  # Retain one HTTP call and its real telemetry.
            return AnalysisOutput.model_validate(payload)

        monkeypatch.setattr(OpenAICompatibleAdapter, "analyze", analyze_with_bad_evidence)

    requests = [] if mode == "disabled" else install_model(handler)
    response = client.post(f"/api/v1/news/{news.id}/analyze")
    assert_error(response, status, code)
    assert len(requests) == (0 if mode == "disabled" else 1)
    assert "TEST_ONLY_FAKE_KEY_DO_NOT_USE" not in response.text
    assert "TEST_ONLY_FAKE_KEY_DO_NOT_USE" not in caplog.text
    assert {model: count_rows(db_session, model) for model in models} == before
    assert db_session.scalar(select(Event).where(Event.news_item_id == news.id)) is None
    detail = client.get(f"/api/v1/news/{news.id}")
    assert detail.status_code == 200 and detail.json()["event_id"] is None



def graph_response(source, analysis_output, model_response):
    payload = json.loads(model_response(source, analysis_output))
    payload["changes"].append(dict(payload["changes"][0], kind="inference", description="测试：评测工作可能调整。"))
    tool, lab = analysis_output.entities[1].name, analysis_output.entities[0].name
    payload["impacts"] = [
        {"target": tool, "description": "工具可能降低测试成本。", "kind": "inference", "direction": "positive", "evidence_indices": [0]},
        {"target": tool, "description": "新流程可能增加迁移工作。", "kind": "inference", "direction": "negative", "evidence_indices": [0]},
        {"target": lab, "description": "假如采用增加，实验室可能需要扩大支持。", "kind": "assumption", "direction": "mixed", "evidence_indices": []},
        {"target": lab, "description": "若扩大支持，发布节奏可能改变。", "kind": "inference", "direction": "unknown", "evidence_indices": []},
    ]
    payload["impact_paths"] = [
        {"change_indices": changes, "parent_indices": parents, "reasoning": reasoning, "uncertainties": ["仅为固定测试替身。"]}
        for changes, parents, reasoning in [
            ([0, 1], [], "若工具开放，可复用评测功能。"),
            ([0], [], "既有流程可能需要兼容新工具。"),
            ([], [0, 1], "只有在实际采用增加时，才可能需要扩大支持。"),
            ([], [2], "支持工时可能与发布排期竞争。"),
        ]
    ]
    return payload


def test_m2_impact_graph_round_trip(client, db_session, news, analysis_output, settings, install_model, model_response):
    def handler(request):
        source = json.loads(json.loads(request.content)["messages"][1]["content"])
        return completion(json.dumps(graph_response(source, analysis_output, model_response)))

    requests = install_model(handler)
    result = client.post(f"/api/v1/news/{news.id}/analyze")
    assert result.status_code == 200, result.text
    event = result.json()
    url = f"/api/v1/events/{event['id']}/impacts"
    settings.llm_max_calls = 0
    first = client.get(url)
    assert first.status_code == 200, first.text
    graph = first.json()
    assert graph["event_id"] == event["id"] and graph["can_build"] is False
    assert len(graph["changes"]) == 2 and len(graph["entities"]) == 2
    impacts = {item["description"]: item for item in graph["impacts"]}
    assert len(impacts) == 4
    one, two, third, fourth = [impacts[description] for description in (
        "工具可能降低测试成本。", "新流程可能增加迁移工作。", "假如采用增加，实验室可能需要扩大支持。", "若扩大支持，发布节奏可能改变。",
    )]
    assert one["level"] == two["level"] == "direct" and not one["parent_ids"]
    assert one["target_entity_id"] == two["target_entity_id"]
    assert set(one["change_ids"]) == set(third["change_ids"]) == set(fourth["change_ids"]) == {item["id"] for item in graph["changes"]}
    assert len(two["change_ids"]) == 1
    assert third["level"] == fourth["level"] == "indirect"
    assert set(third["parent_ids"]) == {one["id"], two["id"]}
    assert fourth["parent_ids"] == [third["id"]]
    assert fourth["kind"] == "inference" and fourth["evidence_ids"] == []
    assert any("上游关系" in note for note in fourth["uncertainties"])
    assert any("没有可定位" in note for note in fourth["uncertainties"])
    assert one["evidence_ids"] == [graph["evidence"][0]["id"]]
    assert graph["evidence"][0]["url"] == news.url
    assert one["analysis_version"] == "event-impact-v1" and one["created_at"]
    db_session.expire_all()
    assert client.get(url).json() == graph
    assert client.post(url).json() == graph
    assert len(requests) == 1
    assert "impact_paths" not in client.get(f"/api/v1/events/{event['id']}/analysis").json()["analysis"]


@pytest.mark.parametrize(("fault", "code"), [
    ("evidence", "LLM_INVALID_OUTPUT"),
    ("change", "IMPACT_GRAPH_INVALID_REFERENCE"),
    ("parent", "IMPACT_GRAPH_INVALID_REFERENCE"),
    ("cycle", "IMPACT_GRAPH_CYCLE"),
    ("self", "IMPACT_GRAPH_CYCLE"),
    ("duplicate", "IMPACT_GRAPH_DUPLICATE"),
    ("missing_entity", "IMPACT_GRAPH_TARGET_NOT_FOUND"),
    ("ambiguous_entity", "IMPACT_GRAPH_TARGET_NOT_FOUND"),
])
def test_m2_invalid_graph_rolls_back(client, db_session, news, analysis_output, install_model, model_response, fault, code):
    from app.models import ImpactDetail, ModelCall

    def handler(request):
        source = json.loads(json.loads(request.content)["messages"][1]["content"])
        payload = graph_response(source, analysis_output, model_response)
        if fault == "evidence":
            payload["impacts"][0]["evidence_indices"] = [19]
        elif fault == "change":
            payload["impact_paths"][0]["change_indices"] = [19]
        elif fault == "parent":
            payload["impact_paths"][0]["parent_indices"] = [19]
        elif fault == "cycle":
            payload["impact_paths"][0]["parent_indices"] = [3]
        elif fault == "self":
            payload["impact_paths"][0]["parent_indices"] = [0]
        elif fault == "duplicate":
            payload["impacts"][1] = dict(payload["impacts"][0])
        elif fault == "missing_entity":
            payload["impacts"][0]["target"] = "缺失主体（测试替身）"
        else:
            payload["entities"].append({"name": payload["impacts"][0]["target"], "entity_type": "other"})
        return completion(json.dumps(payload))

    models = (Event, Entity, EventChange, Evidence, ImpactRelation, ImpactDetail)
    before = {model: count_rows(db_session, model) for model in models}
    requests = install_model(handler)
    response = client.post(f"/api/v1/news/{news.id}/analyze")
    assert_error(response, 502, code)
    assert len(requests) == 1
    assert {model: count_rows(db_session, model) for model in models} == before
    call = db_session.scalar(select(ModelCall).where(ModelCall.news_item_id == news.id))
    assert call.status == "failed" and call.error_code == code


def test_m2_legacy_build_with_zero_budget(client, db_session, news, analysis_output, settings, install_model, model_response, monkeypatch):
    from app.models import ModelCall

    with monkeypatch.context() as patch:
        patch.setattr("app.services.analysis.save_impact_graph", lambda *args: None)
        requests = install_model(lambda request: completion(model_response(
            json.loads(json.loads(request.content)["messages"][1]["content"]), analysis_output,
        )))
        result = client.post(f"/api/v1/news/{news.id}/analyze")
    assert result.status_code == 200
    url = f"/api/v1/events/{result.json()['id']}/impacts"
    settings.llm_max_calls = 0
    assert client.get(url).json()["can_build"] is True
    before = count_rows(db_session, ModelCall)
    reply = client.post(url)
    assert reply.status_code == 200, reply.text
    graph = reply.json()
    impact = graph["impacts"][0]
    assert impact["origin"] == "shared_evidence" and impact["level"] == "direct"
    assert impact["change_ids"] == [graph["changes"][0]["id"]]
    assert impact["target_entity_id"] is None and any("未能唯一识别" in note for note in impact["uncertainties"])
    assert client.post(url).json() == graph and client.get(url).json() == graph
    assert len(requests) == 1 and count_rows(db_session, ModelCall) == before
