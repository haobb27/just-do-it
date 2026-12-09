import hashlib
import json
import logging
import time
from contextlib import contextmanager
from typing import Literal
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.adapters.llm import PROMPT_VERSION, ModelAdapter
from app.config import Settings
from app.errors import AppError
from app.evidence import dossier_citations, evidence_candidates, validate_official_support, validation_failure
from app.models import Entity, Event, EventChange, Evidence, ImpactRelation, ModelCall, NewsItem, utcnow
from app.schemas import AnalysisOutput, KnowledgeKind
from app.services.event_candidates import discover_candidates
from app.services.historical_context import recall_prior_events
from app.services.impacts import save_impact_graph
from app.services.provenance import identity_kind, material_from_item
from app.services.reading import has_material, page_passage
from app.world_schemas import WorldEventInfo


def source_snapshot(news: NewsItem) -> dict:
    kind = identity_kind(news.source)
    if kind == "official" and news.source.website_url and material_from_item(news).publisher is None:
        kind = "publisher"
    return {
        "news_item_id": str(news.id),
        "source_id": str(news.source_id or news.source.id),
        "title": news.title,
        "summary": news.summary,
        "url": news.url,
        "source_name": news.source.name,
        "source_kind": kind,
        "published_at": news.published_at.isoformat() if news.published_at else None,
        "is_demo": news.is_demo,
    }


def validate_grounding(output: AnalysisOutput, source: dict) -> None:
    kinds = [("summary_kind", output.summary_kind)]
    for collection in ("evidence", "changes", "impacts", "background", "cross_domain", "significance"):
        kinds.extend((f"{collection}[{index}].kind", entry.kind) for index, entry in enumerate(getattr(output, collection)))
    for path, kind in kinds:
        if kind == KnowledgeKind.FACT:
            raise validation_failure(source, path, "unverified_fact", "single_source_not_verified", code="ANALYSIS_UNVERIFIED_FACT")
    for path, kind in kinds:
        if source["source_kind"] not in {"official", "multiple"} and kind == KnowledgeKind.OFFICIAL_STATEMENT:
            raise validation_failure(source, path, "nonofficial_source", "official_source_required", code="ANALYSIS_FALSE_OFFICIAL")
    candidates = evidence_candidates(source)
    for index, evidence in (enumerate(output.evidence) if "evidence_sources" not in source else ()):
        evidence_id = next((item["evidence_id"] for item in candidates if item["text"] == evidence.quote), None)
        if str(evidence.url) != source["url"]:
            raise validation_failure(source, f"evidence[{index}].url", "url_mismatch", "exact_source_url", evidence_id=evidence_id)
        if not any(evidence.quote in source.get(field, "") for field in ("title", "summary", "page_excerpt")):
            raise validation_failure(source, f"evidence[{index}].quote", "quote_not_found", "exact_title_or_summary_substring", evidence_id=evidence_id)
    for index, impact in enumerate([*output.impacts, *output.cross_domain, *output.significance]):
        if impact.kind not in {KnowledgeKind.INFERENCE, KnowledgeKind.ASSUMPTION}:
            raise validation_failure(source, f"impacts[{index}].kind", "confirmed_impact", "impact_must_be_uncertain", code="ANALYSIS_CONFIRMED_IMPACT")
    validate_official_support(output, source, candidates)


def persist_event(
    db: Session,
    news: NewsItem,
    output: AnalysisOutput,
    *,
    provider: str | None,
    model_name: str | None,
    demo: bool = False,
    generation_method: Literal["curated_official"] | None = None,
    world: WorldEventInfo | None = None,
    snapshot: dict | None = None,
    dossier_id: UUID | None = None,
    analysis_key: str | None = None,
    title_override: str | None = None,
) -> Event:
    snapshot = snapshot if snapshot is not None else source_snapshot(news)
    validate_grounding(output, snapshot)
    citations = dossier_citations(output, snapshot) if dossier_id else []
    evidence_metadata = [
        dict(position=index, **{key: value for key, value in citation.items()
                               if key not in {"text", "is_fragment", "start", "end"}})
        for index, citation in enumerate(citations)
    ]
    event = Event(
        news_item_id=news.id,
        analysis_dossier_id=dossier_id,
        analysis_key=analysis_key,
        title=(title_override[:200] if title_override else (output.summary[:200] if dossier_id else news.title)),
        summary=output.summary,
        domain=news.domain,
        is_demo=demo,
        generation_method=generation_method or ("demo_fixture" if demo else "model"),
        provider=provider,
        model_name=model_name,
        prompt_version=snapshot.get("analysis_version", PROMPT_VERSION),
        input_hash=hashlib.sha256(
            json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest(),
        input_snapshot=dict(snapshot, citation_metadata=evidence_metadata) if dossier_id else snapshot,
        analysis_json=output.model_dump(mode="json"),
        world=world.model_dump(mode="json") if world else None,
    )
    db.add(event)
    db.flush()
    for item in output.entities:
        statement = (
            insert(Entity)
            .values(name=item.name, entity_type=item.entity_type, domain=news.domain)
            .on_conflict_do_nothing(constraint="uq_entity_identity")
        )
        db.execute(statement)
        entity = db.scalar(
            select(Entity).where(
                Entity.name == item.name, Entity.entity_type == item.entity_type, Entity.domain == news.domain
            )
        )
        if entity not in event.entities:
            event.entities.append(entity)
    changes = [EventChange(event_id=event.id, **change.model_dump(mode="json")) for change in output.changes]
    db.add_all(changes)
    for position, evidence in enumerate(output.evidence):
        db.add(
            Evidence(
                event_id=event.id,
                news_item_id=UUID(citations[position]["news_item_id"]) if dossier_id else news.id,
                position=position,
                **evidence.model_dump(mode="json"),
                source_kind=citations[position]["source_kind"] if dossier_id else snapshot["source_kind"],
                verification_status="demo" if demo else "unverified",
            )
        )
    impacts = [ImpactRelation(event_id=event.id, **impact.model_dump(mode="json")) for impact in output.impacts]
    db.add_all(impacts)
    db.flush()
    save_impact_graph(db, event, changes, impacts, output.impact_paths, output.uncertainties)
    discover_candidates(db, event)
    return event


logger = logging.getLogger("futurelens")


def finish_call(call: ModelCall, adapter: ModelAdapter, started: float, status: str, error_code=None):
    call.status = status
    call.finished_at = utcnow()
    call.duration_ms = round((time.perf_counter() - started) * 1000)
    call.stage = adapter.telemetry.stage
    call.error_code = error_code
    call.usage = dict(adapter.telemetry.usage)
    call.diagnostic = {**call.diagnostic, **adapter.telemetry.diagnostic}


def log_call(call: ModelCall):
    logger.info(json.dumps({
        "event": "model_call_finished", "call_id": str(call.id), "request_id": call.request_id,
        "provider": call.provider, "model": call.model_name, "status": call.status,
        "started_at": call.started_at.isoformat(), "finished_at": call.finished_at.isoformat(),
        "duration_ms": call.duration_ms, "stage": call.stage, "error_code": call.error_code,
        "usage": call.usage, "diagnostic": call.diagnostic,
    }))


def lock_analysis(db, news_id):
    lock_id = int.from_bytes(hashlib.sha256(str(news_id).encode()).digest()[:8], signed=True)
    if not db.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": lock_id}):
        raise AppError("ANALYSIS_IN_PROGRESS", "已有分析正在运行，请稍后查看。", 409)


@contextmanager
def audited_model_call(
    db: Session, news: NewsItem, adapter: ModelAdapter, settings: Settings,
    *, request_id: str | None = None, purpose: str | None = None,
):
    if news.is_demo:
        raise AppError(
            "DEMO_ANALYSIS_FORBIDDEN", "演示资料只能查看明确标记的自编示例，不会发送给模型生成真实分析。", 409
        )
    lock_analysis(db, news.id)
    running = db.scalar(select(ModelCall.id).where(
        ModelCall.news_item_id == news.id, ModelCall.status == "running"
    ))
    if running:
        raise AppError("ANALYSIS_IN_PROGRESS", "这条资讯存在进行中或未确认结束的调用，请先核查调用记录。", 409)
    db.execute(text("SELECT pg_advisory_xact_lock(20901, 1)"))
    attempts = db.scalar(select(func.count()).select_from(ModelCall))
    if attempts >= settings.llm_max_calls:
        raise AppError(
            "LLM_CALL_LIMIT_REACHED", "已达到本地累计调用次数上限；这不是供应商账单额度，请由维护者确认后调整。", 429
        )
    call = ModelCall(
        news_item_id=news.id, request_id=request_id, provider=settings.llm_provider,
        model_name=settings.llm_model, status="running",
        diagnostic={"purpose": purpose} if purpose else {},
    )
    db.add(call)
    db.flush()
    call_id = call.id
    # Commit the reservation before remote work so failures/restarts cannot refund the local limit.
    db.commit()
    started = time.perf_counter()
    logger.info(json.dumps({
        "event": "model_call_started", "call_id": str(call_id), "request_id": request_id,
        "provider": call.provider, "model": call.model_name, "started_at": call.started_at.isoformat(),
    }))
    try:
        yield call
        finish_call(call, adapter, started, "succeeded")
        db.commit()
    except Exception as exc:
        db.rollback()
        if not adapter.telemetry.diagnostic.get("exceptions") or getattr(exc, "validation_diagnostic", None) is not None:
            adapter.telemetry.capture_error(exc)
        error_code = (exc.code if isinstance(exc, AppError) else "ANALYSIS_SAVE_FAILED"
                      if isinstance(exc, SQLAlchemyError) else "ANALYSIS_INTERNAL_ERROR")
        try:
            call = db.get(ModelCall, call_id)
            finish_call(call, adapter, started, "failed", error_code)
            db.commit()
            log_call(call)
        except Exception:
            db.rollback()
            logger.error(json.dumps({
                "event": "model_call_audit_write_failed", "call_id": str(call_id), "request_id": request_id,
                "stage": adapter.telemetry.stage, "usage": adapter.telemetry.usage,
                "diagnostic": adapter.telemetry.diagnostic,
            }))
        if error_code == "ANALYSIS_SAVE_FAILED":
            raise AppError(error_code, "分析结果保存失败，请先刷新核对数据库状态。", 503) from exc
        raise
    log_call(call)


def analyze_news(
    db: Session, news: NewsItem, adapter: ModelAdapter, settings: Settings, *, request_id: str | None = None
) -> Event:
    if news.is_demo:
        raise AppError(
            "DEMO_ANALYSIS_FORBIDDEN", "演示资料只能查看明确标记的自编示例，不会发送给模型生成真实分析。", 409
        )
    lock_id = int.from_bytes(hashlib.sha256(str(news.id).encode()).digest()[:8], signed=True)
    if not db.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": lock_id}):
        raise AppError("ANALYSIS_IN_PROGRESS", "这条资讯正在分析，请稍后查看。", 409)
    existing = db.scalar(select(Event).where(Event.news_item_id == news.id, Event.analysis_dossier_id.is_(None)))
    if existing:
        return existing
    snapshot = {**source_snapshot(news), **page_passage(db, news)}
    prior_context = recall_prior_events(db, news)
    if prior_context:
        snapshot["prior_events_context"] = prior_context
    from app.services.prediction_tracker import collect_evolution_lessons

    lessons = collect_evolution_lessons(db, domain=news.domain, limit=5)["prompt_rules"]
    if lessons:
        snapshot["calibration_lessons"] = lessons
    if not has_material(news.summary, snapshot.get("page_excerpt", "")):
        raise AppError("INSUFFICIENT_MATERIAL", "资料不足，请先补充发布方摘要或采集可用的官方网页摘录。", 422)
    with audited_model_call(db, news, adapter, settings, request_id=request_id):
        output = adapter.analyze(snapshot)
        adapter.telemetry.stage = "grounding_and_persistence"
        event = persist_event(db, news, output, provider=settings.llm_provider, model_name=settings.llm_model, snapshot=snapshot)
    db.refresh(event)
    return event


def probe_sdk(
    db: Session, news: NewsItem, adapter: ModelAdapter, settings: Settings, *, request_id: str
) -> str:
    from app.adapters.qoder import QoderSDKAdapter

    if settings.llm_provider != "qoder-sdk" or not isinstance(adapter, QoderSDKAdapter):
        raise AppError("SDK_PROBE_PROVIDER_INVALID", "诊断仅允许当前 Qoder SDK 适配器。", 409)
    with audited_model_call(db, news, adapter, settings, request_id=request_id, purpose="sdk_probe"):
        response = adapter.probe()
    return response
