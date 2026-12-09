"""v2.2 tests: Batched English-to-Chinese official news translation cache, aggregator filtering, and feed highlights."""
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx

from app.models import NewsItem, Source
from app.schemas import AnalysisOutput
from app.services.analysis import persist_event
from app.services.llm_translate import translate_news_batch


def test_translate_news_batch_caches_zh_and_excludes_aggregators(client, db_session, llm_settings):
    official = Source(
        name=f"TEST_V2 OpenAI News {uuid4().hex[:6]}",
        adapter_type="rss",
        feed_url="https://openai.com/news/rss.xml",
        website_url="https://openai.com",
        source_kind="official",
        usage_notes="v2.2 test official source",
        enabled=True,
    )
    aggregator = Source(
        name=f"TEST_V2 AIHOT Aggregator {uuid4().hex[:6]}",
        adapter_type="rss",
        feed_url="https://aggregator.invalid/rss.xml",
        website_url="https://aggregator.invalid",
        source_kind="aggregator",
        usage_notes="v2.2 test aggregator source",
        enabled=True,
    )
    db_session.add_all([official, aggregator])
    db_session.flush()

    now = datetime.now(timezone.utc)
    en_official = NewsItem(
        source=official,
        source_id=official.id,
        external_id=uuid4().hex,
        title="OpenAI releases GPT-6 protein engineering paper",
        summary="OpenAI published new benchmark results showing improved reasoning for biological design.",
        url="https://openai.com/index/gpt-6-protein-test",
        published_at=now,
        domain="ai",
        is_demo=False,
    )
    en_aggregator = NewsItem(
        source=aggregator,
        source_id=aggregator.id,
        external_id=uuid4().hex,
        title="Aggregated AI daily roundup item",
        summary="Secondhand summary from an aggregator feed.",
        url="https://aggregator.invalid/daily-roundup",
        published_at=now - timedelta(minutes=5),
        domain="ai",
        is_demo=False,
    )
    db_session.add_all([en_official, en_aggregator])
    db_session.flush()

    calls = {"count": 0, "sent_ids": []}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        body = json.loads(request.content)
        user_payload = json.loads(body["messages"][1]["content"])
        sent_ids = [item["id"] for item in user_payload["items"]]
        calls["sent_ids"].extend(sent_ids)
        translated = []
        for item in user_payload["items"]:
            if item["id"] == str(en_official.id):
                translated.append({
                    "id": item["id"],
                    "title_zh": "OpenAI 发布 GPT-6 蛋白质工程研究论文",
                    "summary_zh": "OpenAI 公布新基准测试，展示模型在生物设计中的推理提升。",
                })
            else:
                translated.append({
                    "id": item["id"],
                    "title_zh": f"译：{item['title']}",
                    "summary_zh": item["summary"],
                })
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps({"items": translated}, ensure_ascii=False)}}]},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_http:
        res1 = translate_news_batch(
            db_session,
            llm_settings,
            limit=10,
            exclude_aggregators=True,
            client=mock_http,
        )
        assert calls["count"] == 1
        assert str(en_official.id) in calls["sent_ids"]
        assert str(en_aggregator.id) not in calls["sent_ids"]
        assert res1["translated"] >= 1
        assert any(
            row["news_id"] == str(en_official.id)
            and row["title_zh"] == "OpenAI 发布 GPT-6 蛋白质工程研究论文"
            for row in res1["items"]
        )

        # Second run should be idempotent for en_official (already permanently cached)
        prev_calls = calls["count"]
        res2 = translate_news_batch(
            db_session,
            llm_settings,
            limit=10,
            exclude_aggregators=True,
            client=mock_http,
        )
        assert str(en_official.id) not in [row["news_id"] for row in res2["items"]]
        if res2["pending_found"] == 0:
            assert calls["count"] == prev_calls

    # API exclude_aggregators=true returns translated official news and hides aggregator rows
    resp = client.get(
        "/api/v1/news",
        params={"data_mode": "live", "scope": "all", "domain": "ai", "signal": "all", "exclude_aggregators": "true", "limit": 50},
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    ids = {row["id"] for row in items}
    assert str(en_official.id) in ids
    assert str(en_aggregator.id) not in ids

    official_row = next(row for row in items if row["id"] == str(en_official.id))
    assert official_row["translation"]["status"] == "translated"
    assert official_row["translation"]["title_zh"] == "OpenAI 发布 GPT-6 蛋白质工程研究论文"


def test_feed_highlights_returns_analyzed_events_with_impacts_preview(client, db_session, analysis_output):
    src = Source(
        name=f"TEST_V2 Highlight Source {uuid4().hex[:6]}",
        adapter_type="rss",
        feed_url="https://openai.com/news/rss.xml",
        website_url="https://openai.com",
        source_kind="official",
        usage_notes="v2.2 highlight test source",
        enabled=True,
    )
    db_session.add(src)
    db_session.flush()

    news = NewsItem(
        source=src,
        source_id=src.id,
        external_id=uuid4().hex,
        title="OpenAI 与云厂商扩大企业级算力合作",
        summary="OpenAI 宣布与主要云基础设施厂商扩大合作，向企业客户提供新的模型部署能力。",
        url="https://openai.com/index/cloud-partnership-test",
        published_at=datetime.now(timezone.utc),
        domain="ai",
        is_demo=False,
    )
    db_session.add(news)
    db_session.flush()

    payload = analysis_output.model_dump(mode="json")
    payload.update(
        summary=news.summary,
        summary_kind="inference",
        entities=[
            {"name": "OpenAI", "entity_type": "company"},
            {"name": "企业云服务商", "entity_type": "organization"},
        ],
        evidence=[{"quote": news.summary, "url": news.url, "kind": "official_statement"}],
        changes=[{"description": news.summary, "kind": "inference", "evidence_indices": [0]}],
        impacts=[{
            "target": "企业云服务商",
            "description": "企业级算力与托管部署需求将迎来增长。",
            "kind": "inference",
            "direction": "positive",
            "evidence_indices": [0],
        }],
        impact_paths=[{
            "change_indices": [0],
            "parent_indices": [],
            "reasoning": "云平台集成直接带动企业客户算力采购。",
            "uncertainties": ["若企业采购周期拉长则转化变慢。"],
        }],
        verification_questions=["未来 30 天内是否上线联合企业托管方案？"],
    )
    snap = {
        "news_item_id": str(news.id),
        "source_id": str(src.id),
        "title": news.title,
        "summary": news.summary,
        "url": news.url,
        "source_name": src.name,
        "source_kind": "official",
        "published_at": news.published_at.isoformat(),
        "is_demo": False,
    }
    ev = persist_event(
        db_session, news, AnalysisOutput.model_validate(payload), provider=None, model_name="TEST_V2", snapshot=snap
    )
    db_session.flush()

    resp = client.get("/api/v1/feed/highlights", params={"limit": 4})
    assert resp.status_code == 200
    data = resp.json()
    matched = [item for item in data["items"] if item["event_id"] == str(ev.id)]
    assert len(matched) == 1
    assert matched[0]["source_name"] == src.name
    assert len(matched[0]["impacts_preview"]) >= 1
    assert matched[0]["impacts_preview"][0]["target"] == "企业云服务商"
    assert matched[0]["impacts_preview"][0]["direction"] == "positive"


def test_byok_2026_presets_and_fetch_remote_models(client, settings):
    from app.services.llm_byok import LLMFetchModelsRequest, fetch_remote_models

    presets = client.get("/api/v1/llm/presets").json()["presets"]
    model_ids = {p["model"] for p in presets}
    assert {"deepseek-flash", "deepseek-v4-pro", "gemini-4-hydrogen", "gpt-6.2-sol"}.issubset(model_ids)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/models")
        assert request.headers.get("Authorization") == "Bearer sk-live-test"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "deepseek-v4-pro"},
                    {"id": "deepseek-flash"},
                    {"id": "text-embedding-3-large"},
                    {"id": "models/gemini-4-hydrogen"},
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_http:
        res = fetch_remote_models(
            settings,
            LLMFetchModelsRequest(base_url="https://api.deepseek.com/v1", api_key="sk-live-test"),
            client=mock_http,
        )
    assert res["ok"] is True
    assert "deepseek-v4-pro" in res["models"]
    assert "gemini-4-hydrogen" in res["models"]
    assert "text-embedding-3-large" not in res["models"]


def test_auto_pipeline_status_and_multi_news_synthesis(client, db_session, llm_settings, analysis_output):
    from app.adapters.telemetry import CallTelemetry
    from app.services.multi_news_synthesis import MultiNewsSynthesizeRequest, synthesize_multi_news

    # 1. Auto-pipeline status & toggle API
    st = client.get("/api/v1/pipeline/auto")
    assert st.status_code == 200
    assert "enabled" in st.json()

    tog = client.post("/api/v1/pipeline/auto/toggle", params={"enabled": "false"})
    assert tog.status_code == 200
    assert tog.json()["enabled"] is False

    # 2. Multi-news 3D convergence synthesis creates fused EventDossier + Event & reuses idempotently
    s1 = Source(
        name=f"TEST_SYNTH OpenAI {uuid4().hex[:6]}",
        adapter_type="rss",
        feed_url="https://openai.com/news/rss.xml",
        website_url="https://openai.com",
        source_kind="official",
        usage_notes="synth test 1",
        enabled=True,
    )
    s2 = Source(
        name=f"TEST_SYNTH NVIDIA {uuid4().hex[:6]}",
        adapter_type="rss",
        feed_url="https://blogs.nvidia.com/feed/",
        website_url="https://blogs.nvidia.com",
        source_kind="official",
        usage_notes="synth test 2",
        enabled=True,
    )
    db_session.add_all([s1, s2])
    db_session.flush()

    n1 = NewsItem(
        source=s1,
        source_id=s1.id,
        external_id=uuid4().hex,
        title="OpenAI expands enterprise cloud deployment",
        summary="OpenAI announced expanded cloud deployment partnerships for enterprise inference.",
        url="https://openai.com/index/cloud-expand-synth",
        published_at=datetime.now(timezone.utc),
        domain="ai",
        is_demo=False,
    )
    n2 = NewsItem(
        source=s2,
        source_id=s2.id,
        external_id=uuid4().hex,
        title="NVIDIA unveils next-gen rack-scale networking",
        summary="NVIDIA detailed new high-bandwidth networking linking server racks into one compute fabric.",
        url="https://blogs.nvidia.com/blog/rack-scale-synth",
        published_at=datetime.now(timezone.utc),
        domain="ai",
        is_demo=False,
    )
    db_session.add_all([n1, n2])
    db_session.flush()

    class StubSynthAdapter:
        def __init__(self):
            self.telemetry = CallTelemetry(stage="complete")

        def analyze(self, snapshot):
            assert len(snapshot["evidence_sources"]) == 2
            payload = analysis_output.model_dump(mode="json")
            payload.update(
                summary="OpenAI 扩大企业云部署与 NVIDIA 机柜级互联同步推进，共同抬升企业级集群算力需求。",
                summary_kind="inference",
                entities=[
                    {"name": "OpenAI", "entity_type": "company"},
                    {"name": "NVIDIA", "entity_type": "company"},
                    {"name": "企业云算力厂商", "entity_type": "organization"},
                ],
                evidence=[
                    {"quote": n1.summary, "url": n1.url, "kind": "official_statement"},
                    {"quote": n2.summary, "url": n2.url, "kind": "official_statement"},
                ],
                changes=[
                    {"description": "两家头部厂商在云部署与底层互联侧同时加码。", "kind": "inference", "evidence_indices": [0, 1]}
                ],
                impacts=[{
                    "target": "企业云算力厂商",
                    "description": "大型企业私有集群与高带宽网络升级节奏加快。",
                    "kind": "inference",
                    "direction": "positive",
                    "evidence_indices": [0, 1],
                }],
                impact_paths=[{
                    "change_indices": [0],
                    "parent_indices": [],
                    "reasoning": "应用侧扩张叠加硬件互联升级，直接带动数据中心采购。",
                    "uncertainties": ["若企业预算收紧则交付节奏放缓。"],
                }],
            )
            return AnalysisOutput.model_validate(payload)

    res1 = synthesize_multi_news(
        db_session,
        MultiNewsSynthesizeRequest(news_ids=[n1.id, n2.id], focus_question="对企业云算力有什么交叉影响？"),
        llm_settings,
        adapter=StubSynthAdapter(),
    )
    assert res1["reused"] is False
    assert res1["source_count"] == 2
    assert res1["title"].startswith("合流：")

    # Second identical call reuses cached fused event without calling adapter again
    res2 = synthesize_multi_news(
        db_session,
        MultiNewsSynthesizeRequest(news_ids=[n2.id, n1.id], focus_question="对企业云算力有什么交叉影响？"),
        llm_settings,
        adapter=StubSynthAdapter(),
    )
    assert res2["reused"] is True
    assert res2["event_id"] == res1["event_id"]


def test_curated_feed_ranks_high_impact_and_filters_fluff(client, db_session):
    src = Source(
        name=f"TEST_CURATED TechCrunch {uuid4().hex[:6]}",
        adapter_type="rss",
        feed_url="https://techcrunch.com/category/artificial-intelligence/feed/",
        website_url="https://techcrunch.com",
        source_kind="media",
        usage_notes="curated test source",
        enabled=True,
    )
    db_session.add(src)
    db_session.flush()

    now = datetime.now(timezone.utc)
    high_impact = NewsItem(
        source=src,
        source_id=src.id,
        external_id=uuid4().hex,
        title="Microsoft calls for new AI legislation as autonomous agents expand",
        summary="Microsoft published an AI safety policy blueprint urging Congress to regulate autonomous AI agents and chip export security.",
        url="https://techcrunch.com/2026/12/09/ms-ai-law-test",
        published_at=now,
        domain="ai",
        is_demo=False,
    )
    fluff = NewsItem(
        source=src,
        source_id=src.id,
        external_id=uuid4().hex,
        title="Fun fact: how a small startup built a quick tutorial webinar",
        summary="A light fun fact case study walkthrough showing best practices for a small startup workshop.",
        url="https://techcrunch.com/2026/12/09/fun-fact-tutorial-test",
        published_at=now,
        domain="ai",
        is_demo=False,
    )
    old_item = NewsItem(
        source=src,
        source_id=src.id,
        external_id=uuid4().hex,
        title="Old AI policy update from three days ago",
        summary="This important AI regulation news happened three days earlier and must not appear in today's daily curated feed.",
        url="https://techcrunch.com/2026/12/06/old-policy-test",
        published_at=now - timedelta(days=3),
        domain="ai",
        is_demo=False,
    )
    db_session.add_all([high_impact, fluff, old_item])
    db_session.flush()

    resp = client.get("/api/v1/feed/curated", params={"domain": "ai", "limit": 20})
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_today"] is True
    assert data["selected_date"] in data["available_dates"]
    ids = [item["news"]["id"] for item in data["items"]]
    assert str(high_impact.id) in ids
    assert str(fluff.id) not in ids
    assert str(old_item.id) not in ids
    matched = next(item for item in data["items"] if item["news"]["id"] == str(high_impact.id))
    assert matched["importance_score"] >= 50
    assert matched["reason_tag"]
    assert matched["reason_note"]



