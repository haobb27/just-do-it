"""Milestone B1 tests: Entity Timeline, Cross-Event World Graph, and Deep Causal Node Expansion."""
import json
from datetime import datetime, timezone
from uuid import uuid4

import httpx

from app.config import Settings
from app.event_link_models import EventLink
from app.models import ModelCall, NewsItem
from app.schemas import AnalysisOutput
from app.services.analysis import persist_event
from app.services.impact_expansion import (
    EXPAND_PROMPT_VERSION,
    ExpansionModelAdapter,
    ImpactExpandRequest,
    expand_impact_node,
)


def _create_real_event(db_session, source, analysis_output, *, title, summary, url, published_at, entities, target, prior=None):
    news = NewsItem(
        source=source,
        source_id=source.id,
        external_id=uuid4().hex,
        title=title,
        summary=summary,
        url=url,
        published_at=published_at,
        domain="ai",
        is_demo=False,
    )
    db_session.add(news)
    db_session.flush()
    payload = analysis_output.model_dump(mode="json")
    payload.update(
        summary=summary,
        summary_kind="inference",
        entities=[{"name": name, "entity_type": etype} for name, etype in entities],
        evidence=[{"quote": summary, "url": url, "kind": "official_statement"}],
        changes=[{"description": summary, "kind": "inference", "evidence_indices": [0]}],
        impacts=[{
            "target": target,
            "description": f"{target} 面临直接变化。",
            "kind": "inference",
            "direction": "mixed",
            "evidence_indices": [0],
        }],
        impact_paths=[{
            "change_indices": [0],
            "parent_indices": [],
            "reasoning": f"基于 {title} 的直接传导。",
            "uncertainties": ["需观察后续执行力度。"],
        }],
    )
    snap = {
        "news_item_id": str(news.id),
        "source_id": str(source.id),
        "title": news.title,
        "summary": news.summary,
        "url": news.url,
        "source_name": source.name,
        "source_kind": "official",
        "published_at": published_at.isoformat(),
        "is_demo": False,
        **({"prior_events_context": prior} if prior else {}),
    }
    return persist_event(db_session, news, AnalysisOutput.model_validate(payload), provider=None, model_name="TEST_B1", snapshot=snap)


def test_entity_index_timeline_and_world_graph(client, db_session, source, analysis_output):
    ev1 = _create_real_event(
        db_session, source, analysis_output,
        title="OpenAI 与 Cisco 推出 Shirudo 运行时",
        summary="OpenAI 与 Cisco 推出用于保护生产系统的开源安全运行时 Shirudo。",
        url="https://example.invalid/shirudo",
        published_at=datetime(2026, 11, 10, tzinfo=timezone.utc),
        entities=[("OpenAI", "company"), ("Cisco", "company")],
        target="OpenAI",
    )
    ev2 = _create_real_event(
        db_session, source, analysis_output,
        title="OpenAI 与 Anthropic 发布密码学联合声明",
        summary="OpenAI 与 Anthropic 披露模型测试中发现的密码学弱点并支持后量子迁移。",
        url="https://example.invalid/crypto",
        published_at=datetime(2026, 12, 5, tzinfo=timezone.utc),
        entities=[("OpenAI", "company"), ("Anthropic", "company")],
        target="OpenAI",
        prior=[{"event_id": str(ev1.id), "date": "2026-11-10", "title": ev1.title, "summary": ev1.summary, "entities": ["OpenAI"], "matched_terms": ["openai"]}],
    )
    db_session.add(
        EventLink(
            source_event_id=ev1.id,
            target_event_id=ev2.id,
            relation_type="precedes",
            reasoning="安全运行时发布早于密码学声明。",
            uncertainties=["两者时间先后不代表直接因果。"],
            analysis_version="event-link-v2.1",
            source_evidence_ids=[str(ev1.evidence[0].id)],
            target_evidence_ids=[str(ev2.evidence[0].id)],
        )
    )
    db_session.commit()

    # 1. Entity index ranks OpenAI first (2 events)
    ent_list = client.get("/api/v1/entities?q=OpenAI").json()
    assert ent_list["total"] == 1
    openai_ent = ent_list["items"][0]
    assert openai_ent["name"] == "OpenAI"
    assert openai_ent["event_count"] == 2
    assert openai_ent["impact_count"] == 2

    # 2. Entity timeline returns chronological events, impacts_on_entity, and co-occurring entities
    tl = client.get(f"/api/v1/entities/{openai_ent['id']}/timeline").json()
    assert tl["entity"]["event_count"] == 2
    assert [row["event_id"] for row in tl["timeline"]] == [str(ev2.id), str(ev1.id)]
    assert len(tl["timeline"][0]["impacts_on_entity"]) == 1
    co_names = {e["name"] for e in tl["related_entities"]}
    assert {"Cisco", "Anthropic"}.issubset(co_names)

    # 404 on missing entity
    assert client.get(f"/api/v1/entities/{uuid4()}/timeline").status_code == 404

    # 3. Cross-event world graph unifies events, OpenAI hub, explicit link, and prior_context link
    wg = client.get("/api/v1/world/graph?domain=ai").json()
    assert wg["stats"]["event_count"] == 2
    assert wg["stats"]["entity_hub_count"] == 1
    assert wg["stats"]["explicit_link_count"] == 1
    assert wg["stats"]["prior_link_count"] == 1
    edge_types = {e["edge_type"] for e in wg["edges"]}
    assert {"shared_entity", "event_link", "prior_context"}.issubset(edge_types)


def test_expand_impact_node_persists_children_audits_call_and_preserves_immutability(db_session, source, analysis_output):
    ev = _create_real_event(
        db_session, source, analysis_output,
        title="后量子密码迁移加速",
        summary="前沿模型披露 256-bit ECC 存在弱点，行业被迫加快后量子密码迁移。",
        url="https://example.invalid/pqc",
        published_at=datetime(2026, 12, 5, tzinfo=timezone.utc),
        entities=[("云厂商", "organization")],
        target="云厂商",
    )
    db_session.commit()
    original_analysis = json.dumps(ev.analysis_json, sort_keys=True, ensure_ascii=False)
    parent_impact_id = ev.impact_relations[0].id if hasattr(ev, "impact_relations") else None
    from sqlalchemy import select

    from app.models import ImpactRelation
    parent_impact_id = db_session.scalar(select(ImpactRelation.id).where(ImpactRelation.event_id == ev.id))

    mock_payload = {
        "choices": [{
            "finish_reason": "stop",
            "message": {
                "content": json.dumps({
                    "children": [
                        {
                            "target": "硬件安全模块（HSM）供应商",
                            "target_entity_type": "organization",
                            "description": "支持 NIST 后量子算法的新一代 HSM 采购需求提前释放。",
                            "direction": "positive",
                            "kind": "inference",
                            "reasoning": "云厂商提前启动 TLS/密钥迁移 + 现有 HSM 硬件不支持后量子签名 → 政企与云厂商被迫提前换代采购。",
                            "uncertainties": ["若 NIST 延长过渡宽限期则采购节奏放缓。"],
                            "evidence_indices": [0],
                            "verification_question": "2027 年 Q2 前主流 HSM 厂商财报中后量子合规订单是否同比显著增长？",
                        },
                        {
                            "target": "中小型 SaaS 研发团队",
                            "target_entity_type": "organization",
                            "description": "证书与加密库升级带来额外运维与兼容性测试成本。",
                            "direction": "negative",
                            "kind": "assumption",
                            "reasoning": "上游云厂商与浏览器收紧 ECC 策略 → 下游 SaaS 必须同步升级 TLS 与客户端 SDK → 短期研发成本上升。",
                            "uncertainties": ["若云网关自动透明代管证书切换则影响大幅减弱。"],
                            "evidence_indices": [],
                            "verification_question": "2027 年底前主流浏览器是否宣布弃用 256-bit ECC 证书？",
                        },
                    ]
                }, ensure_ascii=False),
            },
        }],
        "usage": {"prompt_tokens": 900, "completion_tokens": 380, "total_tokens": 1280},
    }

    def handler(request: httpx.Request):
        return httpx.Response(200, content=json.dumps(mock_payload).encode("utf-8"))

    settings = Settings(
        database_url="postgresql+psycopg://u:p@127.0.0.1:5432/futurelens_test",
        llm_provider="openai-compatible",
        llm_base_url="https://api.deepseek.com/v1",
        llm_api_key="test-key",
        llm_model="deepseek-chat",
        llm_max_calls=10,
    )
    adapter = ExpansionModelAdapter(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))

    res = expand_impact_node(
        db_session,
        ev,
        parent_impact_id,
        ImpactExpandRequest(focus_question="重点分析对硬件安全厂商和下游 SaaS 的二阶影响", max_children=3),
        settings,
        adapter=adapter,
        request_id="req-expand-1",
    )

    assert res["parent_impact_id"] == str(parent_impact_id)
    assert res["created_count"] == 2
    assert len(res["graph"].impacts) == 3

    # Verify child nodes link to parent_impact_id, inherit root change_id, and carry EXPAND_PROMPT_VERSION
    children = [imp for imp in res["graph"].impacts if parent_impact_id in imp.parent_ids]
    assert len(children) == 2
    assert all(c.level == "indirect" for c in children)
    assert all(c.analysis_version == EXPAND_PROMPT_VERSION for c in children)
    assert all(len(c.change_ids) == 1 for c in children)

    # Original event analysis_json remains strictly immutable
    db_session.refresh(ev)
    assert json.dumps(ev.analysis_json, sort_keys=True, ensure_ascii=False) == original_analysis

    # Audit row recorded in model_calls with token usage
    call = db_session.scalar(select(ModelCall).where(ModelCall.request_id == "req-expand-1"))
    assert call is not None
    assert call.status == "succeeded"
    assert call.usage["total_tokens"] == 1280
    assert call.diagnostic.get("purpose") == f"impact_expand:{parent_impact_id}"

    # Repeat call with identical children is deduplicated (0 duplicates inserted)
    res2 = expand_impact_node(
        db_session, ev, parent_impact_id, ImpactExpandRequest(max_children=3), settings, adapter=adapter, request_id="req-expand-2"
    )
    assert res2["created_count"] == 0
    assert len(res2["graph"].impacts) == 3
