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

