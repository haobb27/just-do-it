"""P4 tests: historical context recall (no future leakage), news dedup clustering, and event reasoning brief."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.models import NewsItem, Source
from app.schemas import AnalysisOutput
from app.services.analysis import persist_event
from app.services.historical_context import recall_prior_events


def test_recall_prior_events_enforces_time_order(db_session, source, analysis_output):
    t1 = datetime(2026, 1, 10, tzinfo=timezone.utc)
    t2 = datetime(2026, 2, 10, tzinfo=timezone.utc)
    t3 = datetime(2026, 3, 10, tzinfo=timezone.utc)

    past_news = NewsItem(
        source=source, source_id=source.id, external_id=uuid4().hex,
        title="Anthropic launches Claude 4 safety protocol",
        summary="Anthropic announced an updated cryptographic safety benchmark for Claude models.",
        url="https://example.invalid/anthropic-past", published_at=t1, domain="ai",
    )
    future_news = NewsItem(
        source=source, source_id=source.id, external_id=uuid4().hex,
        title="Anthropic releases Claude 5 future preview",
        summary="Anthropic future announcement after the target article.",
        url="https://example.invalid/anthropic-future", published_at=t3, domain="ai",
    )
    target_news = NewsItem(
        source=source, source_id=source.id, external_id=uuid4().hex,
        title="Anthropic and OpenAI joint statement on cryptography",
        summary="Anthropic and OpenAI disclosed cryptographic findings during model testing.",
        url="https://example.invalid/anthropic-target", published_at=t2, domain="ai",
    )
    db_session.add_all([past_news, future_news, target_news])
    db_session.flush()

    for item in (past_news, future_news):
        payload = analysis_output.model_dump(mode="json")
        payload.update(
            summary=item.summary,
            summary_kind="inference",
            evidence=[{"quote": item.summary, "url": item.url, "kind": "official_statement"}],
            changes=[{"description": item.summary, "kind": "inference", "evidence_indices": [0]}],
            entities=[{"name": "Anthropic", "entity_type": "company"}],
            impacts=[{"target": "Anthropic", "description": "影响测试", "kind": "inference", "direction": "mixed", "evidence_indices": [0]}],
        )
        persist_event(db_session, item, AnalysisOutput.model_validate(payload), provider=None, model_name="TEST_P4")
    db_session.commit()

    recalled = recall_prior_events(db_session, target_news)
    titles = [r["title"] for r in recalled]
    assert "Anthropic launches Claude 4 safety protocol" in titles
    assert "Anthropic releases Claude 5 future preview" not in titles


def test_news_dedup_clusters_duplicate_url_and_title(client, db_session):
    s1 = Source(name="AIHOT 精选", adapter_type="aihot", feed_url="https://aihot.news/api/v1/items", website_url="https://aihot.news", source_kind="aggregator", usage_notes="test", enabled=True)
    s2 = Source(name="OpenAI Official", adapter_type="rss", feed_url="https://openai.com/news/rss.xml", website_url="https://openai.com", source_kind="official", usage_notes="test", enabled=True)
    db_session.add_all([s1, s2])
    db_session.flush()

    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    n1 = NewsItem(
        source_id=s1.id, external_id="a1", title="OpenAI 与 Anthropic 联合披露模型发现密码学弱点",
        summary="AIHOT 中文精选摘要，内容详尽，覆盖两大前沿实验室在密码学安全方面的联合声明与影响。",
        url="https://www.anthropic.com/news/joint-statement-cryptography", published_at=now, domain="ai",
    )
    n2 = NewsItem(
        source_id=s2.id, external_id="o1", title="Joint statement on cryptography from OpenAI and Anthropic",
        summary="Official short summary from Anthropic and OpenAI about cryptography.",
        url="https://anthropic.com/news/joint-statement-cryptography/", published_at=now - timedelta(hours=2), domain="ai",
    )
    db_session.add_all([n1, n2])
    db_session.commit()

    raw = client.get("/api/v1/news?scope=all&dedup=false").json()
    assert raw["total"] == 2

    deduped = client.get("/api/v1/news?scope=all&dedup=true").json()
    assert deduped["total"] == 1
    assert deduped["items"][0]["id"] == str(n1.id)
    assert deduped["items"][0]["related_sources"] == ["OpenAI Official"]


def test_event_out_includes_reasoning_brief_and_prior_events(client, db_session, news, analysis_output):
    payload = analysis_output.model_dump(mode="json")
    payload.update(
        background=[{"description": "此前公司已在评测生态持续投入。", "kind": "inference", "evidence_indices": [0]}],
        significance=[{"description": "通过开放工具争夺开发者标准制定权。", "kind": "inference", "evidence_indices": [0]}],
        verification_questions=["未来 60 天内第三方评测采用率是否超过 20%？"],
    )
    out = AnalysisOutput.model_validate(payload)
    snap = {
        "news_item_id": str(news.id), "source_id": str(news.source_id), "title": news.title,
        "summary": news.summary, "url": news.url, "source_name": news.source.name,
        "source_kind": "official", "published_at": None, "is_demo": False,
        "prior_events_context": [{"event_id": str(uuid4()), "date": "2026-01-01", "title": "早期评测基准发布", "summary": "历史背景", "entities": ["示例实验室"], "matched_terms": ["示例实验室"]}],
    }
    ev = persist_event(db_session, news, out, provider=None, model_name="TEST_P4_BRIEF", snapshot=snap)
    db_session.commit()

    body = client.get(f"/api/v1/events/{ev.id}").json()
    assert body["background_brief"] == ["此前公司已在评测生态持续投入。"]
    assert body["significance_brief"] == ["通过开放工具争夺开发者标准制定权。"]
    assert body["verification_questions"] == ["未来 60 天内第三方评测采用率是否超过 20%？"]
    assert len(body["prior_events"]) == 1
    assert body["prior_events"][0]["title"] == "早期评测基准发布"


def test_event_analysis_accepts_deep_dossier_citations_without_permission(client, db_session, news, analysis_output):
    """Regression: deep dossier & multi-news synthesis citations omit license permission/material_version."""
    snap = {
        "news_item_id": str(news.id),
        "source_id": str(news.source_id),
        "title": news.title,
        "summary": news.summary,
        "url": news.url,
        "source_name": news.source.name,
        "source_kind": "official",
        "published_at": None,
        "is_demo": False,
        "citation_metadata": [
            {
                "position": 0,
                "evidence_id": "ev-" + "a" * 64,
                "field": "summary",
                "news_item_id": str(news.id),
                "source_name": news.source.name,
                "source_kind": "official",
                "role": "official_original",
                "url": news.url,
                "published_at": None,
                "independence_group": "example.invalid",
            }
        ],
    }
    ev = persist_event(db_session, news, analysis_output, provider=None, model_name="TEST_CITATIONS", snapshot=snap)
    db_session.commit()

    resp = client.get(f"/api/v1/events/{ev.id}/analysis")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["dossier_citations"]) == 1
    assert body["dossier_citations"][0]["permission"] == {}
    assert body["dossier_citations"][0]["material_version"] is None
