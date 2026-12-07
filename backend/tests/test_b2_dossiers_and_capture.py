"""Milestone B2 tests: Auto-Dossier Clustering, First-Hand Official Capture, and Multi-Source Deep Analysis."""
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select

from app.adapters.llm import OpenAICompatibleAdapter
from app.dossier_audit_models import DossierAction
from app.dossier_models import EventDossier
from app.models import Event, ModelCall, NewsItem, Source
from app.provenance_models import NewsMaterialVersion
from app.schemas import AnalysisOutput
from app.services.analysis import persist_event
from app.services.dossier_deep_analysis import DEEP_DOSSIER_ANALYSIS_VERSION, run_deep_dossier_analysis
from app.services.official_capture import (
    can_capture_official_url,
    capture_dossier_official_pages,
    capture_news_official,
)


def _seed_source(db_session, *, name, adapter_type, feed_url, website_url, source_kind):
    src = Source(
        name=name,
        adapter_type=adapter_type,
        feed_url=feed_url,
        website_url=website_url,
        source_kind=source_kind,
        usage_notes="B2 test source",
        enabled=True,
    )
    db_session.add(src)
    db_session.flush()
    return src


def test_auto_cluster_links_cross_source_url_and_topic_idempotently(client, db_session):
    now = datetime.now(timezone.utc) - timedelta(hours=2)
    s_official = _seed_source(
        db_session,
        name="OpenAI B2 Official",
        adapter_type="rss",
        feed_url="https://openai.com/news/rss.xml",
        website_url="https://openai.com",
        source_kind="official",
    )
    s_aihot = _seed_source(
        db_session,
        name="AIHOT B2 Curated",
        adapter_type="aihot",
        feed_url="https://aihot.news/api/v1/items",
        website_url="https://aihot.news",
        source_kind="aggregator",
    )
    s_media = _seed_source(
        db_session,
        name="TechWire B2 Media",
        adapter_type="rss",
        feed_url="https://techwire.example.invalid/rss",
        website_url="https://techwire.example.invalid",
        source_kind="media",
    )

    n_official = NewsItem(
        source_id=s_official.id,
        external_id=uuid4().hex,
        title="GPT-6 models demonstrate intrinsic protein-design capabilities",
        summary="OpenAI published research showing GPT-6 models achieve strong wet-lab protein-design results.",
        url="https://openai.com/index/gpt-6-protein-design",
        official_url="https://openai.com/index/gpt-6-protein-design",
        published_at=now,
        domain="ai",
    )
    n_aihot = NewsItem(
        source_id=s_aihot.id,
        external_id=uuid4().hex,
        title="OpenAI 披露 GPT-6 原生蛋白设计能力突破",
        summary="AIHOT 精选摘要：OpenAI 公布 GPT-6 在湿实验蛋白质设计基准上的最新进展与生物安全评估。",
        url="https://aihot.news/items/gpt6-protein",
        official_url="https://openai.com/index/gpt-6-protein-design/?utm_source=aihot",
        published_at=now + timedelta(minutes=30),
        domain="ai",
    )
    n_media = NewsItem(
        source_id=s_media.id,
        external_id=uuid4().hex,
        title="OpenAI GPT-6 protein-design breakthrough draws biotech scrutiny",
        summary="Independent coverage of OpenAI GPT-6 protein-design capabilities and laboratory synthesis milestones.",
        url="https://techwire.example.invalid/2026/gpt-6-protein-design",
        published_at=now + timedelta(hours=1),
        domain="ai",
    )
    n_unrelated = NewsItem(
        source_id=s_media.id,
        external_id=uuid4().hex,
        title="European Central Bank updates quarterly liquidity calendar",
        summary="Routine schedule announcement for euro area liquidity operations in upcoming quarter.",
        url="https://techwire.example.invalid/2026/ecb-calendar",
        published_at=now,
        domain="macroeconomics",
    )
    db_session.add_all([n_official, n_aihot, n_media, n_unrelated])
    db_session.commit()

    # 1. Dry run previews without persisting
    dry = client.post("/api/v1/dossiers/auto-cluster", json={"days": 7, "dry_run": True})
    assert dry.status_code == 200, dry.text
    dry_data = dry.json()
    assert dry_data["clusters_found"] == 1
    assert dry_data["dossiers_created"] == 0
    assert db_session.scalars(select(EventDossier)).all() == []

    # 2. Real run creates 1 dossier linking all 3 multi-source articles
    res = client.post("/api/v1/dossiers/auto-cluster", json={"days": 7})
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["clusters_found"] == 1
    assert data["dossiers_created"] == 1
    assert data["articles_linked"] == 3
    dossier_id = data["dossiers"][0]["dossier_id"]

    # Audit action recorded cleanly
    action = db_session.scalar(select(DossierAction).where(DossierAction.dossier_id == UUID(dossier_id)))
    assert action is not None and action.kind == "merge"
    assert action.payload.get("auto_cluster") is True

    # 3. Repeat run is completely idempotent
    res2 = client.post("/api/v1/dossiers/auto-cluster", json={"days": 7})
    assert res2.status_code == 200
    assert res2.json()["dossiers_created"] == 0
    assert res2.json()["articles_linked"] == 0

    # 4. Paginated GET /api/v1/dossiers lists and filters the dossier
    listed = client.get("/api/v1/dossiers?min_sources=2&q=GPT-6").json()
    assert listed["total"] == 1
    item = listed["items"][0]
    assert item["id"] == dossier_id
    assert item["source_count"] == 3
    assert item["captured_page_count"] == 0
    assert item["has_analysis"] is False


def test_official_capture_follows_official_url_caches_and_rejects_disallowed_hosts(client, db_session, settings):
    # SSRF and allowlist checks
    assert can_capture_official_url("https://www.anthropic.com/news/joint-statement-cryptography") is True
    assert can_capture_official_url("https://openai.com/index/shirudo") is True
    assert can_capture_official_url("http://127.0.0.1/admin") is False
    assert can_capture_official_url("https://evil.example.invalid/news/fake") is False
    assert can_capture_official_url("https://github.com/random-user/private-repo") is False
    assert can_capture_official_url("https://github.com/org/repo/releases/tag/v1.0.0") is True

    s_aihot = _seed_source(
        db_session,
        name="AIHOT Capture Test",
        adapter_type="aihot",
        feed_url="https://aihot.news/api/v1/items",
        website_url="https://aihot.news",
        source_kind="aggregator",
    )
    s_media = _seed_source(
        db_session,
        name="Disallowed Media Host",
        adapter_type="rss",
        feed_url="https://media.example.invalid/rss",
        website_url="https://media.example.invalid",
        source_kind="media",
    )
    now = datetime.now(timezone.utc)
    n_aihot = NewsItem(
        source_id=s_aihot.id,
        external_id=uuid4().hex,
        title="Anthropic 与 OpenAI 联合密码学声明",
        summary="AIHOT 摘要：Anthropic 官网发布与 OpenAI 的联合声明，讨论前沿模型密码学评估。",
        url="https://aihot.news/items/anth-crypto",
        official_url="https://www.anthropic.com/news/joint-statement-cryptography?utm_medium=rss",
        published_at=now,
        domain="ai",
    )
    n_media = NewsItem(
        source_id=s_media.id,
        external_id=uuid4().hex,
        title="Anthropic and OpenAI issue joint statement on cryptography",
        summary="Media coverage of the joint statement on cryptography published by Anthropic and OpenAI.",
        url="https://media.example.invalid/anthropic-cryptography",
        official_url="https://www.anthropic.com/news/joint-statement-cryptography",
        published_at=now,
        domain="ai",
    )
    n_unsupported = NewsItem(
        source_id=s_media.id,
        external_id=uuid4().hex,
        title="Unallowlisted blog post",
        summary="A blog post hosted on an unallowlisted domain.",
        url="https://random-blog.example.invalid/post-1",
        published_at=now,
        domain="ai",
    )
    db_session.add_all([n_aihot, n_media, n_unsupported])
    db_session.commit()

    http_calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        http_calls.append(str(request.url))
        html = """<!doctype html>
        <html lang="en">
        <head>
          <title>Joint statement on cryptography</title>
          <meta property="article:published_time" content="2026-12-05T10:00:00Z" />
          <meta name="description" content="Official joint statement from Anthropic and OpenAI." />
        </head>
        <body>
          <main><article>
            <h1>Joint statement on cryptography and post-quantum readiness</h1>
            <p>Anthropic and OpenAI today released a joint evaluation on elliptic curve security and post-quantum migration timelines.</p>
            <p>Both laboratories committed to sharing coordinated disclosure benchmarks with NIST and cloud infrastructure operators.</p>
          </article></main>
        </body>
        </html>"""
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=html.encode("utf-8"))

    mock_client = httpx.Client(transport=httpx.MockTransport(handler))

    # 1. Capture follows official_url (stripping utm_*), persists page NewsMaterialVersion
    first = capture_news_official(db_session, n_aihot, settings, client=mock_client)
    assert first["captured"] is True
    assert first["status"] == "page_observed"
    assert first["target_url"] == "https://www.anthropic.com/news/joint-statement-cryptography"
    assert first["excerpt_length"] > 100
    assert len(http_calls) == 1

    mv = db_session.scalar(
        select(NewsMaterialVersion).where(
            NewsMaterialVersion.news_id == n_aihot.id,
            NewsMaterialVersion.capture_kind == "page",
        )
    )
    assert mv is not None
    assert mv.payload["material"]["official_link_status"] == "publisher_page_observed"
    assert "post-quantum migration" in mv.payload["material"]["body_excerpt"]

    # 2. Second call uses cache (zero extra HTTP)
    cached = capture_news_official(db_session, n_aihot, settings, client=mock_client)
    assert cached["status"] == "cached"
    assert cached["captured"] is False
    assert len(http_calls) == 1

    # 3. Disallowed host returns unsupported cleanly without HTTP
    bad = capture_news_official(db_session, n_unsupported, settings, client=mock_client)
    assert bad["status"] == "unsupported"
    assert len(http_calls) == 1

    # 4. Cluster into dossier and run batch capture_dossier_official_pages
    cluster_res = client.post("/api/v1/dossiers/auto-cluster", json={"days": 7}).json()
    dossier_id = UUID(cluster_res["dossiers"][0]["dossier_id"])
    batch = capture_dossier_official_pages(db_session, dossier_id, settings, client=mock_client)
    assert batch["cached"] == 1
    assert batch["captured"] == 1
    assert len(http_calls) == 2

    listed = client.get("/api/v1/dossiers").json()
    assert listed["items"][0]["captured_page_count"] == 2


def test_deep_dossier_analysis_synthesizes_multi_source_and_prior_context_with_audit(
    client, db_session, analysis_output, llm_settings
):
    s_official = _seed_source(
        db_session,
        name="OpenAI Deep B2",
        adapter_type="rss",
        feed_url="https://openai.com/news/rss.xml",
        website_url="https://openai.com",
        source_kind="official",
    )
    s_media = _seed_source(
        db_session,
        name="GlobalTech Deep B2",
        adapter_type="rss",
        feed_url="https://globaltech.example.invalid/rss",
        website_url="https://globaltech.example.invalid",
        source_kind="media",
    )

    # Seed one strictly earlier historical Event on OpenAI to verify prior_events_context recall
    prior_news = NewsItem(
        source_id=s_official.id,
        external_id=uuid4().hex,
        title="OpenAI expands enterprise security runtime Shirudo",
        summary="OpenAI launched Shirudo runtime to harden production model deployments across enterprise clouds.",
        url="https://openai.com/index/shirudo-runtime",
        published_at=datetime.now(timezone.utc) - timedelta(days=20),
        domain="ai",
    )
    db_session.add(prior_news)
    db_session.flush()
    prior_payload = analysis_output.model_dump(mode="json")
    prior_payload.update(
        summary=prior_news.summary,
        summary_kind="inference",
        entities=[{"name": "OpenAI", "entity_type": "company"}],
        evidence=[{"quote": prior_news.summary, "url": prior_news.url, "kind": "official_statement"}],
        changes=[{"description": prior_news.summary, "kind": "inference", "evidence_indices": [0]}],
        impacts=[{
            "target": "OpenAI",
            "description": "企业安全能力增强。",
            "kind": "inference",
            "direction": "positive",
            "evidence_indices": [0],
        }],
        impact_paths=[{
            "change_indices": [0],
            "parent_indices": [],
            "reasoning": "推出安全运行时提升企业采纳率。",
            "uncertainties": ["需验证实际部署率。"],
        }],
    )
    persist_event(
        db_session,
        prior_news,
        AnalysisOutput.model_validate(prior_payload),
        provider=None,
        model_name="TEST_PRIOR",
        snapshot={
            "news_item_id": str(prior_news.id),
            "source_id": str(s_official.id),
            "title": prior_news.title,
            "summary": prior_news.summary,
            "url": prior_news.url,
            "source_name": s_official.name,
            "source_kind": "official",
            "published_at": prior_news.published_at.isoformat(),
            "is_demo": False,
        },
    )

    now = datetime.now(timezone.utc) - timedelta(hours=3)
    n1 = NewsItem(
        source_id=s_official.id,
        external_id=uuid4().hex,
        title="OpenAI announces US$10 billion investment in Stargate-2 compute cluster",
        summary="OpenAI announced a US$10 billion investment in Stargate-2 training clusters with optical interconnects.",
        url="https://openai.com/index/stargate-2-expansion",
        official_url="https://openai.com/index/stargate-2-expansion",
        published_at=now,
        domain="ai",
    )
    n2 = NewsItem(
        source_id=s_media.id,
        external_id=uuid4().hex,
        title="OpenAI Stargate-2 compute cluster investment estimated at US$12 billion",
        summary="Industry sources report OpenAI Stargate-2 compute cluster investment reaches US$12 billion including power infrastructure.",
        url="https://globaltech.example.invalid/stargate-2-cluster",
        published_at=now + timedelta(hours=1),
        domain="ai",
    )
    db_session.add_all([n1, n2])
    db_session.commit()

    # Cluster into a 2-source dossier
    clustered = client.post("/api/v1/dossiers/auto-cluster", json={"days": 7}).json()
    assert clustered["clusters_found"] == 1
    dossier_id = UUID(clustered["dossiers"][0]["dossier_id"])

    # Mock LLM transport: verifies multi-source prompt + prior_events_context + comparison + dual-origin citations
    seen_requests = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_requests.append(body)
        sys_prompt = body["messages"][0]["content"]
        user_payload = json.loads(body["messages"][1]["content"])
        assert "MULTI-SOURCE DOSSIER RULES" in sys_prompt
        assert len(user_payload["evidence_sources"]) == 2
        assert len(user_payload.get("prior_events_context") or []) >= 1
        assert len((user_payload.get("comparison") or {}).get("conflicts") or []) >= 1

        # Pick 1 candidate from each distinct independence_group
        by_group = {}
        for cand in user_payload["evidence_candidates"]:
            by_group.setdefault(cand["independence_group"], cand["evidence_id"])
        assert len(by_group) == 2
        ev_ids = list(by_group.values())

        output = {
            "summary": "OpenAI 宣布扩建 Stargate-2 算力集群，官方口径为 100 亿美元而外部媒体估算含电力基建达 120 亿美元。",
            "summary_kind": "inference",
            "summary_evidence_indices": [0, 1],
            "background": [
                {
                    "description": "OpenAI 此前已推出 Shirudo 安全运行时以拓展企业部署，对大规模稳定算力的需求持续攀升。",
                    "kind": "inference",
                    "evidence_indices": [0],
                }
            ],
            "significance": [
                {
                    "description": "本次集群扩张并引入光互连，意在突破下一代前沿模型训练的通信与能耗瓶颈。",
                    "kind": "inference",
                    "evidence_indices": [0, 1],
                }
            ],
            "entities": [
                {"name": "OpenAI", "entity_type": "company"},
                {"name": "光互连芯片与模块供应商", "entity_type": "organization"},
            ],
            "changes": [
                {
                    "description": "OpenAI 启动 Stargate-2 集群扩容，官方披露规模 100 亿美元，媒体估算含电力基建约 120 亿美元。",
                    "kind": "inference",
                    "evidence_indices": [0, 1],
                }
            ],
            "evidence": [{"evidence_id": eid} for eid in ev_ids],
            "impacts": [
                {
                    "target": "光互连芯片与模块供应商",
                    "description": "数据中心级高速光模块与交换机采购订单有望提前释放。",
                    "kind": "inference",
                    "direction": "positive",
                    "evidence_indices": [0],
                }
            ],
            "impact_paths": [
                {
                    "change_indices": [0],
                    "parent_indices": [],
                    "reasoning": "Stargate-2 明确引入光互连 + 百亿美元级资本开支 → 集群内高速互联需求激增 → 上游光模块供应商订单可见度提升。",
                    "uncertainties": ["若电力审批延期或资本开支分多期削减，拉货节奏将推迟。"],
                }
            ],
            "cross_domain": [],
            "uncertainties": ["官方 100 亿美元与媒体 120 亿美元口径差异尚未获得最终财务披露确认。"],
            "verification_questions": ["未来 60 天内 OpenAI 是否披露 Stargate-2 电力合作伙伴与首批机柜交付时间表？"],
        }
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(output, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 1600, "completion_tokens": 520, "total_tokens": 2120},
            },
        )

    adapter = OpenAICompatibleAdapter(llm_settings, client=httpx.Client(transport=httpx.MockTransport(llm_handler)))
    first = run_deep_dossier_analysis(
        db_session,
        dossier_id,
        llm_settings,
        request_id="req-b2-deep-1",
        adapter=adapter,
    )
    assert first["reused"] is False
    assert first["source_count"] == 2
    assert first["prior_events_count"] >= 1
    assert len(seen_requests) == 1

    ev = db_session.get(Event, UUID(first["event_id"]))
    assert ev is not None
    assert ev.analysis_dossier_id == dossier_id
    assert ev.prompt_version == DEEP_DOSSIER_ANALYSIS_VERSION
    assert {e.news_item_id for e in ev.evidence} == {n1.id, n2.id}

    # Audit row recorded
    call = db_session.scalar(select(ModelCall).where(ModelCall.request_id == "req-b2-deep-1"))
    assert call is not None and call.status == "succeeded"
    assert call.usage["total_tokens"] == 2120

    # Repeat call reuses existing event with 0 extra LLM calls
    second = run_deep_dossier_analysis(
        db_session,
        dossier_id,
        llm_settings,
        request_id="req-b2-deep-2",
        adapter=adapter,
    )
    assert second["reused"] is True
    assert second["event_id"] == first["event_id"]
    assert len(seen_requests) == 1

    # Dossier list reflects completed multi-source analysis
    listed = client.get("/api/v1/dossiers?has_analysis=true").json()
    assert listed["total"] == 1
    assert listed["items"][0]["latest_analysis_event_id"] == first["event_id"]
