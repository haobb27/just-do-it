"""P3 tests: AIHOT high-impact adapter, source curation, high-signal filtering, and catalog analysis flag."""
import json

import httpx
import pytest

from app.adapters.aihot import AIHOT_HOT_TOPICS_URL, AIHOT_ITEMS_URL, AIHOTAdapter
from app.config import Settings
from app.errors import AppError
from app.models import NewsItem, Source
from app.services.source_curation import AIHOT_SOURCE_NAME, NOISY_SOURCE_NAMES, curate_sources


def _make_mock_aihot_client():
    items_payload = {
        "schemaVersion": 1,
        "items": [
            {
                "id": "hot-1",
                "title": "Anthropic 与 OpenAI 联合声明：模型发现密码学弱点",
                "originalTitle": "Joint statement on cryptography",
                "summary": "两家公司联合披露未发布模型发现底层密码学弱点，推动行业向后量子密码迁移。",
                "reason": "两大前沿实验室罕见联合发声。",
                "source": {"name": "Anthropic Newsroom"},
                "links": {
                    "aihot": "https://aihot.news/items/hot-1",
                    "original": "https://www.anthropic.com/news/joint-statement-cryptography",
                },
                "publishedAt": "2026-12-05T00:00:00.000Z",
                "category": "industry",
                "score": 88,
                "selected": True,
            },
            {
                "id": "low-score-2",
                "title": "普通小工具更新",
                "originalTitle": "Minor tool update",
                "summary": "这是一个低于影响力阈值的次要动态，应当被自动过滤。",
                "source": {"name": "Blog"},
                "links": {"aihot": "https://aihot.news/items/low-score-2", "original": "https://example.com/minor"},
                "publishedAt": "2026-12-05T01:00:00.000Z",
                "category": "tip",
                "score": 40,
                "selected": True,
            },
        ],
    }
    hot_payload = {
        "schemaVersion": 1,
        "count": 1,
        "items": [{"rank": 1, "id": "hot-1", "sourceCount": 7}],
    }

    def handler(request: httpx.Request):
        if str(request.url).startswith(AIHOT_ITEMS_URL):
            return httpx.Response(200, content=json.dumps(items_payload).encode("utf-8"))
        if str(request.url).startswith(AIHOT_HOT_TOPICS_URL):
            return httpx.Response(200, content=json.dumps(hot_payload).encode("utf-8"))
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_aihot_adapter_filters_low_score_and_preserves_original_url():
    settings = Settings(database_url="postgresql+psycopg://u:p@127.0.0.1:5432/futurelens_test")
    adapter = AIHOTAdapter(settings, client=_make_mock_aihot_client())
    articles = adapter.fetch(AIHOT_ITEMS_URL)
    assert len(articles) == 1
    art = articles[0]
    assert art.external_id == "hot-1"
    assert art.url == "https://www.anthropic.com/news/joint-statement-cryptography"
    assert art.official_url == art.url
    assert art.content_language == "zh"
    assert "AIHOT 热点 #1（7 个信源讨论）" in art.summary
    assert "Anthropic Newsroom" in art.summary

    with pytest.raises(AppError) as err:
        adapter.fetch("https://evil.invalid/items")
    assert err.value.code == "FEED_URL_FORBIDDEN"


def test_curate_sources_and_high_signal_news_filters(client, db_session):
    # Seed one noisy source and one normal source
    noisy = Source(
        name=NOISY_SOURCE_NAMES[0], adapter_type="global_rss", feed_url="https://ec.europa.eu/eurostat/rss",
        website_url="https://ec.europa.eu/eurostat", source_kind="official", usage_notes="test", enabled=True,
    )
    gh = Source(
        name=NOISY_SOURCE_NAMES[2], adapter_type="github_releases", feed_url="https://api.github.com/repos/googleapis/python-genai/releases",
        website_url="https://github.com/googleapis/python-genai", source_kind="official", usage_notes="test", enabled=True,
    )
    good = Source(
        name="OpenAI Official Test", adapter_type="rss", feed_url="https://openai.com/news/rss.xml",
        website_url="https://openai.com", source_kind="official", usage_notes="test", enabled=True,
    )
    db_session.add_all([noisy, gh, good])
    db_session.flush()

    res = curate_sources(db_session)
    assert res["aihot_created"] is True
    assert set(res["disabled"]) == {NOISY_SOURCE_NAMES[0], NOISY_SOURCE_NAMES[2]}

    # Idempotent second call
    res2 = curate_sources(db_session)
    assert res2["aihot_created"] is False
    assert res2["disabled"] == []

    db_session.add_all([
        NewsItem(source_id=noisy.id, external_id="e1", title="MIGR_IMM1CTZ - Dataset updated", summary="MIGR dataset updated metadata for statistical catalog.", url="https://ec.europa.eu/1", domain="macroeconomics"),
        NewsItem(source_id=gh.id, external_id="g1", title="SDK v1.0.1", summary="Patch release metadata for SDK minor version update.", url="https://github.com/1", domain="ai"),
        NewsItem(source_id=good.id, external_id="o1", title="GPT-6 蛋白设计突破", summary="OpenAI 发布关于大模型内在蛋白质设计能力的重要研究进展与基准测试结果。", url="https://openai.com/1", domain="ai"),
        NewsItem(source_id=good.id, external_id="o2", title="短讯", summary="太短", url="https://openai.com/2", domain="ai"),
    ])
    db_session.commit()

    # signal=all returns all 4
    all_items = client.get("/api/v1/news?scope=all&signal=all").json()
    assert all_items["total"] == 4

    # signal=high filters out Eurostat, GitHub release, and short stub
    high_items = client.get("/api/v1/news?scope=all&signal=high").json()
    assert high_items["total"] == 1
    assert high_items["items"][0]["title"] == "GPT-6 蛋白设计突破"

    # q keyword search + domain filter
    q_items = client.get("/api/v1/news?scope=all&domain=ai&q=蛋白").json()
    assert q_items["total"] == 1
    assert q_items["items"][0]["title"] == "GPT-6 蛋白设计突破"
    assert client.get("/api/v1/news?scope=all&domain=macroeconomics&q=蛋白").json()["total"] == 0

    # AIHOT source appears in /sources
    sources = client.get("/api/v1/sources").json()
    assert any(s["name"] == AIHOT_SOURCE_NAME and s["enabled"] for s in sources)
