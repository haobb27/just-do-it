import os
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session, joinedload

from app.adapters.llm import get_model_adapter
from app.config import get_settings
from app.database import get_db
from app.dossier_api import router as dossier_router
from app.errors import AppError
from app.event_candidate_schemas import CandidateOut, CandidateReview
from app.event_link_schemas import EventLinkCreate, EventLinkOut
from app.forecast_api import router as forecast_router
from app.global_sources import catalog_source
from app.models import Event, ModelCall, NewsItem, Source, utcnow
from app.provenance_schemas import MaterialHistoryOut, SourceHistoryOut
from app.quant_api import router as quant_router
from app.rate_limit import check_rate_limit
from app.scenario_schemas import (
    ScenarioComparison,
    ScenarioCreate,
    ScenarioOut,
    ScenarioSummary,
    ScenarioUpdate,
    ScenarioVersionDetail,
    ScenarioVersionSummary,
)
from app.schemas import (
    AnalysisOutput,
    AnalysisResponse,
    DemoResponse,
    EventOut,
    EvidenceOut,
    ImpactGraphOut,
    IngestionRequest,
    IngestionResponse,
    NewsOut,
    NewsPage,
    SourceOut,
    StatusResponse,
)
from app.seed import seed_demo
from app.services.agent_discovery import build_agent_feed, render_llms_txt
from app.services.analysis import analyze_news
from app.services.auto_pipeline import (
    get_auto_pipeline_status,
    run_auto_pipeline_once,
    set_auto_pipeline_enabled,
)
from app.services.curated_feed import get_curated_feed, resolve_channel_domains
from app.services.daily_brief import build_daily_brief, run_morning_warmup
from app.services.dossiers import article_view
from app.services.entity_timeline import get_entity_timeline, list_entities
from app.services.event_candidates import discover_candidates, list_candidates, review_candidate
from app.services.event_links import create_event_link, graph_with_links, list_event_links
from app.services.historical_context import dedup_news_cluster
from app.services.impact_expansion import ImpactExpandRequest, expand_impact_node
from app.services.impacts import build_existing_impacts
from app.services.ingestion import ingest_source, select_sources, source_health
from app.services.llm_byok import (
    MODEL_PRESETS,
    AutoAnalyzeRequest,
    LLMConnectionTestRequest,
    LLMFetchModelsRequest,
    auto_analyze_high_signal_news,
    check_llm_connection,
    fetch_remote_models,
    resolve_request_llm_settings,
)
from app.services.llm_translate import TranslateBatchRequest, translate_news_batch
from app.services.local_worker_llm import (
    LocalWorkerConfigRequest,
    clear_local_worker_config,
    get_local_worker_status,
    save_local_worker_config,
)
from app.services.market_anchor import fetch_yahoo_quote, map_text_to_tickers
from app.services.multi_news_synthesis import MultiNewsSynthesizeRequest, synthesize_multi_news
from app.services.official_capture import capture_news_official
from app.services.page_capture import can_capture_url, capture_page
from app.services.prediction_tracker import (
    RecordCheckRequest,
    collect_evolution_lessons,
    list_prediction_checks,
    record_event_predictions,
    run_batch_prediction_verification,
    run_due_prediction_checks,
    serialize_prediction_check,
    verify_prediction_check,
)
from app.services.provenance import (
    canonical_url,
    fetch_history,
    material_from_item,
    material_history,
    observe_material,
)
from app.services.reading import has_material, page_passage
from app.services.reading_translation import translate_reading
from app.services.scenarios import (
    archive_scenario,
    compare_versions,
    create_scenario,
    find_scenario,
    get_version,
    list_scenarios,
    list_versions,
    present,
    update_scenario,
)
from app.services.team_auth import (
    TeamKeyChangePayload,
    TeamKeyPayload,
    change_team_key,
    require_team_if_configured,
    setup_team_key,
    team_status,
    verify_team_key,
)
from app.services.translations import event_texts, news_translations, text_translations
from app.services.world_graph import build_world_graph
from app.services.world_workbench import (
    Filters,
    WorkbenchOptions,
    WorkbenchPage,
    workbench_item,
    workbench_options,
    workbench_rows,
)
from app.translation_models import NewsTranslationOut, TextTranslationsOut
from app.world_schemas import DOMAINS, PILOT_DOMAINS, Domain

router = APIRouter(prefix="/api/v1")
router.include_router(forecast_router)
router.include_router(dossier_router)
router.include_router(quant_router)
DB = Annotated[Session, Depends(get_db)]


def news_out(news: NewsItem, translation: NewsTranslationOut | None = None) -> NewsOut:
    return NewsOut(
        id=news.id,
        translation=translation,
        source_id=news.source_id,
        source_name=news.source.name,
        source_kind=news.source.source_kind,
        canonical_url=canonical_url(news.official_url or news.url),
        license_url=news.source.license_url,
        external_id=news.external_id,
        title=news.title,
        summary=news.summary,
        url=news.url,
        published_at=news.published_at,
        official_url=news.official_url,
        source_updated_at=news.source_updated_at,
        source_category=news.source_category,
        verification_status="demo" if news.is_demo else ("official_source" if news.official_url else "pending"),
        fetched_at=news.fetched_at,
        domain=news.domain,
        is_demo=news.is_demo,
        event_id=news.event.id if news.event else None,
    )


def event_out(event: Event, translation: NewsTranslationOut | None = None) -> EventOut:
    analysis = event.analysis_json if isinstance(event.analysis_json, dict) else {}
    snap = event.input_snapshot if isinstance(event.input_snapshot, dict) else {}
    bg = [c.get("description", "") for c in (analysis.get("background") or []) if isinstance(c, dict) and c.get("description")]
    sig = [c.get("description", "") for c in (analysis.get("significance") or []) if isinstance(c, dict) and c.get("description")]
    vqs = [q for q in (analysis.get("verification_questions") or []) if isinstance(q, str) and q.strip()]
    prior = [p for p in (snap.get("prior_events_context") or []) if isinstance(p, dict)]
    return EventOut(
        id=event.id,
        dossier_id=event.analysis_dossier_id,
        title=event.title,
        summary=event.summary,
        domain=event.domain,
        is_demo=event.is_demo,
        generation_method=event.generation_method,
        model_name=event.model_name,
        provider=event.provider,
        prompt_version=event.prompt_version,
        input_hash=event.input_hash,
        created_at=event.created_at,
        news=news_out(event.news, translation),
        world=event.world,
        prior_events=prior,
        background_brief=bg,
        significance_brief=sig,
        verification_questions=vqs,
    )


def find_news(db: Session, news_id: UUID) -> NewsItem:
    news = db.scalar(
        select(NewsItem)
        .options(joinedload(NewsItem.source), joinedload(NewsItem.event))
        .where(NewsItem.id == news_id, NewsItem.domain.in_(DOMAINS))
    )
    if not news:
        raise AppError("NEWS_NOT_FOUND", "没有找到这条资讯。", 404)
    return news


def find_event(db: Session, event_id: UUID) -> Event:
    event = db.scalar(
        select(Event)
        .options(joinedload(Event.news).joinedload(NewsItem.source))
        .where(Event.id == event_id, Event.domain.in_(DOMAINS))
    )
    if not event:
        raise AppError("EVENT_NOT_FOUND", "没有找到这个事件。", 404)
    return event


@router.get("/status", response_model=StatusResponse)
def status():
    settings = get_settings()
    return StatusResponse(
        phase="V2.6 B3 · 可验证预测闭环与多模型 BYOK",
        revision=os.environ.get("FUTURELENS_REVISION"),
        scenario_engine_enabled=True,
        forecast_engine_enabled=True,
        domains=list(DOMAINS),
        llm={
            "configured": settings.llm_configured,
            "zero_call_limit": settings.llm_max_calls == 0,
            "provider": settings.llm_provider,
            "model": settings.llm_model or None,
        },
        demo_enabled=settings.allow_demo,
    )


@router.get("/sources", response_model=list[SourceOut])
def sources(db: DB):
    saved_news = select(NewsItem.id).where(NewsItem.source_id == Source.id, NewsItem.is_demo.is_(False)).exists()
    return [source_health(source, has_news) for source, has_news in db.execute(
        select(Source, saved_news).order_by(Source.name)
    )]


@router.get("/sources/{source_id}/fetch-history", response_model=SourceHistoryOut)
def source_fetch_history(source_id: UUID, db: DB, limit: int = Query(10, ge=1, le=100), offset: int = Query(0, ge=0)):
    source = db.get(Source, source_id)
    if source is None:
        raise AppError("SOURCE_NOT_FOUND", "未找到此资讯源。", 404)
    return fetch_history(db, source, limit, offset)


@router.post("/ingestions", response_model=IngestionResponse)
def ingest(request: Request, body: IngestionRequest, db: DB):
    settings = get_settings()
    require_team_if_configured(request, settings)
    check_rate_limit(request, "ingestions", max_requests=4, window_seconds=60)
    results = [ingest_source(db, source, settings) for source in select_sources(db, body.source_ids)]
    return IngestionResponse(results=results, inserted=sum(result.inserted for result in results))


@router.get("/news", response_model=NewsPage)
def news_list(
    db: DB,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    source_id: UUID | None = None,
    data_mode: Literal["all", "live", "demo"] = "all",
    scope: Literal["ai", "all"] = "ai",
    domain: str | None = None,
    q: str | None = None,
    signal: Literal["all", "high"] = "all",
    dedup: bool = False,
    exclude_aggregators: bool = False,
    source_kind: Literal["official", "publisher", "research", "community", "index"] | None = None,
    order: Literal["recent", "published"] = "recent",
):
    conditions = [NewsItem.domain == "ai"] if scope == "ai" else []
    if domain and domain != "all":
        resolved = resolve_channel_domains(domain)
        if resolved:
            conditions.append(NewsItem.domain.in_(resolved))
    if exclude_aggregators:
        conditions.append(~NewsItem.source.has(Source.source_kind == "aggregator"))
    if q and q.strip():
        from app.translation_models import TranslationCache

        pattern = f"%{q.strip()}%"
        translated_match = (
            select(TranslationCache.news_id)
            .where(
                TranslationCache.news_id == NewsItem.id,
                TranslationCache.status == "translated",
                or_(
                    TranslationCache.content["title_zh"].as_string().ilike(pattern),
                    TranslationCache.content["summary_zh"].as_string().ilike(pattern),
                ),
            )
            .exists()
        )
        conditions.append(or_(NewsItem.title.ilike(pattern), NewsItem.summary.ilike(pattern), translated_match))
    if signal == "high":
        conditions.append(~NewsItem.source.has(Source.adapter_type.in_(("github_releases", "gdelt_doc"))))
        conditions.append(~NewsItem.source.has(Source.name.like("Eurostat%")))
        conditions.append(or_(NewsItem.event.has(), func.length(NewsItem.summary) >= 30))
    if source_kind == "index":
        conditions.append(NewsItem.source.has(Source.source_kind.in_(("index", "aggregator"))))
    elif source_kind == "publisher":
        conditions.append(NewsItem.source.has(Source.source_kind.in_(("publisher", "media", "repost"))))
    elif source_kind:
        conditions.append(NewsItem.source.has(Source.source_kind == source_kind))
    date_order = (NewsItem.published_at.desc().nulls_last() if order == "published"
                  else func.coalesce(NewsItem.published_at, NewsItem.fetched_at).desc())
    if source_id:
        conditions.append(NewsItem.source_id == source_id)
    if data_mode != "all":
        conditions.append(NewsItem.is_demo.is_(data_mode == "demo"))
    if dedup:
        pool = db.scalars(
            select(NewsItem)
            .options(joinedload(NewsItem.source), joinedload(NewsItem.event))
            .where(*conditions)
            .order_by(date_order, NewsItem.fetched_at.desc(), NewsItem.id)
            .limit(400)
        ).all()
        clustered = dedup_news_cluster(pool)
        total = len(clustered)
        page_clusters = clustered[offset : offset + limit]
        items = [rep for rep, _ in page_clusters]
        related_map = {rep.id: merged for rep, merged in page_clusters}
    else:
        total = db.scalar(select(func.count()).select_from(NewsItem).where(*conditions))
        items = db.scalars(
            select(NewsItem)
            .options(joinedload(NewsItem.source), joinedload(NewsItem.event))
            .where(*conditions)
            .order_by(
                date_order,
                NewsItem.fetched_at.desc(),
                NewsItem.id,
            )
            .offset(offset)
            .limit(limit)
        ).all()
        related_map = {}
    translations = news_translations(db, items)
    latest = {row.news_item_id: row for row in db.scalars(select(ModelCall)
              .where(ModelCall.news_item_id.in_([item.id for item in items]))
              .distinct(ModelCall.news_item_id).order_by(ModelCall.news_item_id, ModelCall.started_at.desc()))}
    result = []
    for item in items:
        out = news_out(item, translations[item.id])
        merged = related_map.get(item.id)
        if merged:
            out.related_sources = merged
        call = latest.get(item.id)
        if item.event:
            out.analysis_state = "分析完成"
        elif call and call.status == "running":
            out.analysis_state = "正在分析"
        elif call:
            code = call.error_code or ""
            if code == "LLM_QUOTA_EXHAUSTED":
                out.analysis_state = "模型额度不足"
            elif code in {"LLM_NOT_CONFIGURED", "LLM_NETWORK_ERROR", "LLM_AUTH_FAILED"}:
                out.analysis_state = "模型服务未连接"
            elif code.startswith(("ANALYSIS_UN", "ANALYSIS_FALSE", "ANALYSIS_CONFIRMED", "IMPACT_")) or (
                "evidence" in (call.diagnostic.get("validation") or {}).get("failure_type", "")
            ):
                out.analysis_state = "证据校验失败"
            else:
                out.analysis_state = "分析失败"
        else:
            out.analysis_state = "尚未分析"
        result.append(out)
    return NewsPage(items=result, total=total, limit=limit, offset=offset)


@router.get("/news/{news_id}", response_model=NewsOut)
def news_detail(news_id: UUID, db: DB):
    news = find_news(db, news_id)
    return news_out(news, news_translations(db, [news])[news.id])


@router.get("/news/{news_id}/reading")
def reading(news_id: UUID, db: DB):
    news = find_news(db, news_id)
    passage = page_passage(db, news)
    excerpts = passage.get("page_excerpt", "").splitlines()
    translations = text_translations(db, excerpts)
    latest = db.scalar(select(ModelCall).where(
        ModelCall.news_item_id == news.id,
        ~func.coalesce(ModelCall.diagnostic["purpose"].as_string(), "").startswith("dossier_analysis:"),
    )
                       .order_by(ModelCall.started_at.desc()).limit(1))
    settings = get_settings()
    total = db.scalar(select(func.count()).select_from(ModelCall))
    material_ok = has_material(news.summary, passage.get("page_excerpt", ""))
    policy = catalog_source(news.source)
    metadata_only = policy is not None and not settings.catalog_analysis_enabled
    if news.event:
        state = "completed"
    elif latest and latest.status == "running":
        state = "running"
    elif not material_ok:
        state = "insufficient"
    elif latest and latest.status in ("failed", "interrupted"):
        state = "failed"
    else:
        state = "new"
    return {
        "news": news_out(news, news_translations(db, [news])[news.id]),
        "started_at": latest.started_at if state == "running" and latest else None,
        "state": state, "can_analyze": bool(not news.is_demo and not news.event and material_ok
            and not metadata_only and settings.llm_configured and total < settings.llm_max_calls and state != "running"),
        "metadata_only": metadata_only,
        "event_dossiers": article_view(db, news.id),
        "provider": settings.llm_provider, "model": settings.llm_model,
        "configured": settings.llm_configured, "limit_reached": total >= settings.llm_max_calls,
        "translation_enabled": bool(settings.local_translation_dir and (not policy or policy.translate)),
        "editorial": (news.event.analysis_json.get("significance") or news.event.analysis_json.get("cross_domain") or news.event.analysis_json.get("impacts") or [])[:2]
            if news.event else [],
        "entities": [entity.name for entity in news.event.entities] if news.event else [],
        "error_code": latest.error_code if latest and state == "failed" else None,
        "validation_failure": (latest.diagnostic.get("validation") or {}).get("failure_type") if latest and state == "failed" else None,
        "failure_stage": latest.stage if latest and state == "failed" else None,
        "excerpts": [{"original": value, "zh": translations.translated.get(value)} for value in excerpts],
        "page_version": passage.get("page_version"), "page_observed_at": passage.get("page_observed_at"),
    }


@router.post("/news/{news_id}/reading/translate")
def translate_news_reading(news_id: UUID, db: DB):
    translate_reading(db, find_news(db, news_id), get_settings().local_translation_dir)
    return reading(news_id, db)


def provenance_item(db: Session, news_id: UUID) -> NewsItem:
    news = db.get(NewsItem, news_id)
    if news is None:
        raise AppError("NEWS_NOT_FOUND", "没有找到这条资讯。", 404)
    return news


@router.get("/news/{news_id}/provenance", response_model=MaterialHistoryOut)
def news_provenance(news_id: UUID, db: DB, limit: int = Query(10, ge=1, le=100), offset: int = Query(0, ge=0)):
    news = provenance_item(db, news_id)
    return material_history(db, news, not news.is_demo and catalog_source(news.source) is None and can_capture_url(news.url), limit, offset)


@router.post("/news/{news_id}/provenance/capture", response_model=MaterialHistoryOut)
def capture_news_provenance(news_id: UUID, db: DB):
    news = provenance_item(db, news_id)
    if news.is_demo or catalog_source(news.source) or not can_capture_url(news.url):
        raise AppError("PAGE_CAPTURE_UNSUPPORTED", "这条资讯的链接暂不支持采集原始网页。", 422)
    settings = get_settings()
    db.execute(text("SELECT pg_advisory_xact_lock(710026, hashtext(:news))"), {"news": str(news_id)})
    captured = capture_page(material_from_item(news), settings.feed_timeout_seconds,
                            str(settings.outbound_proxy) if settings.outbound_proxy else None)
    db.execute(text("SELECT pg_advisory_xact_lock(710025)"))
    observe_material(db, news, "page", captured, utcnow())
    result = material_history(db, news, True, 10, 0)
    db.commit()
    return result


@router.post("/news/{news_id}/capture-official")
def capture_news_official_endpoint(news_id: UUID, db: DB, force: bool = False):
    news = find_news(db, news_id)
    return capture_news_official(db, news, get_settings(), force=force)


@router.get("/team/status")
def get_team_status(request: Request):
    return team_status(request, get_settings())


@router.post("/team/setup")
def post_team_setup(body: TeamKeyPayload, request: Request):
    return setup_team_key(request, get_settings(), body)


@router.post("/team/verify")
def post_team_verify(body: TeamKeyPayload):
    return verify_team_key(get_settings(), body)


@router.post("/team/change-key")
def post_team_change_key(body: TeamKeyChangePayload):
    return change_team_key(get_settings(), body)


@router.get("/llm/presets")
def llm_presets():
    settings = get_settings()
    return {
        "server_default": {
            "configured": settings.llm_configured,
            "provider": settings.llm_provider,
            "model": settings.llm_model or None,
        },
        "byok_headers": ["X-LLM-Base-URL", "X-LLM-API-Key", "X-LLM-Model"],
        "presets": MODEL_PRESETS,
    }


@router.post("/llm/test-connection")
def llm_test_connection(request: Request, body: LLMConnectionTestRequest):
    check_rate_limit(request, "llm_test", max_requests=15, window_seconds=60)
    return check_llm_connection(get_settings(), body)


@router.post("/llm/fetch-models")
def llm_fetch_models(request: Request, body: LLMFetchModelsRequest):
    check_rate_limit(request, "llm_models", max_requests=15, window_seconds=60)
    return fetch_remote_models(get_settings(), body)


@router.post("/news/translate-batch")
def translate_news_batch_endpoint(request: Request, db: DB, body: TranslateBatchRequest | None = None):
    check_rate_limit(request, "translate_batch", max_requests=8, window_seconds=60)
    req = body or TranslateBatchRequest()
    settings, _ = resolve_request_llm_settings(get_settings(), request)
    return translate_news_batch(
        db,
        settings,
        limit=req.limit,
        exclude_aggregators=req.exclude_aggregators,
        news_ids=req.news_ids,
    )


@router.get("/pipeline/auto")
def auto_pipeline_status():
    return get_auto_pipeline_status(get_settings())


@router.post("/pipeline/auto/run")
def auto_pipeline_run_now(request: Request, db: DB):
    base = get_settings()
    require_team_if_configured(request, base)
    check_rate_limit(request, "pipeline_run", max_requests=2, window_seconds=60)
    settings, _ = resolve_request_llm_settings(base, request)
    return run_auto_pipeline_once(db, settings, translate_limit=20)


@router.post("/pipeline/auto/toggle")
def auto_pipeline_toggle(request: Request, enabled: bool = Query(...)):
    settings = get_settings()
    require_team_if_configured(request, settings)
    return set_auto_pipeline_enabled(enabled, settings)


@router.post("/predict/synthesize")
def predict_synthesize_multi_news(body: MultiNewsSynthesizeRequest, request: Request, db: DB):
    check_rate_limit(request, "llm_analyze", max_requests=8, window_seconds=60)
    settings, _ = resolve_request_llm_settings(get_settings(), request)
    res = synthesize_multi_news(db, body, settings, request_id=request.state.request_id)
    ev = db.get(Event, UUID(res["event_id"]))
    if ev is not None:
        record_event_predictions(db, ev, settings, check_interval_days=3, capture_prices=False, max_auto=3)
        db.commit()
    return res


@router.get("/market/quotes")
def market_quotes(tickers: str = Query(..., min_length=1, max_length=120)):
    settings = get_settings()
    symbols = [t.strip().upper() for t in tickers.split(",") if t.strip()][:8]
    quotes = []
    for sym in symbols:
        q = fetch_yahoo_quote(sym, settings)
        if q:
            quotes.append(q)
    return {"quotes": quotes}


@router.get("/events/{event_id}/market-context")
def event_market_context(event_id: UUID, db: DB):
    event = find_event(db, event_id)
    settings = get_settings()
    mapped = map_text_to_tickers(event.title, event.summary, domain=event.domain, limit=4)
    quotes = []
    for item in mapped:
        q = fetch_yahoo_quote(item["ticker"], settings)
        quotes.append(q or {**item, "price": None, "currency": "USD", "change_1d_pct": None, "change_5d_pct": None})
    return {"event_id": str(event.id), "assets": quotes}


@router.get("/accuracy/checks")
def accuracy_checks_list(db: DB, status: str | None = None, limit: int = Query(60, ge=1, le=200)):
    return list_prediction_checks(db, status=status, limit=limit)


@router.post("/accuracy/checks/record", status_code=201)
def accuracy_checks_record(body: RecordCheckRequest, db: DB):
    event = find_event(db, body.event_id)
    recs = record_event_predictions(
        db,
        event,
        get_settings(),
        impact_ids=[body.impact_id] if body.impact_id else None,
        check_interval_days=body.check_interval_days,
        capture_prices=True,
        max_auto=3,
    )
    db.commit()
    return {"recorded": len(recs), "items": [serialize_prediction_check(r) for r in recs]}


@router.post("/accuracy/checks/{check_id}/verify")
def accuracy_check_verify_now(check_id: UUID, request: Request, db: DB):
    from app.models import PredictionCheck

    rec = db.get(PredictionCheck, check_id)
    if rec is None:
        raise AppError("CHECK_NOT_FOUND", "未找到该条准确度追踪记录。", 404)
    settings, _ = resolve_request_llm_settings(get_settings(), request)
    return verify_prediction_check(db, rec, settings, fetch_prices=True)


@router.post("/accuracy/checks/run-due")
def accuracy_checks_run_due(request: Request, db: DB):
    settings, _ = resolve_request_llm_settings(get_settings(), request)
    return run_due_prediction_checks(db, settings, limit=8)


@router.post("/accuracy/checks/verify-batch")
def accuracy_checks_verify_batch(
    request: Request,
    db: DB,
    limit: int = Query(default=5, ge=1, le=12),
    include_undue: bool = Query(default=True),
):
    settings, _ = resolve_request_llm_settings(get_settings(), request)
    return run_batch_prediction_verification(db, settings, limit=limit, include_undue=include_undue)


@router.get("/accuracy/lessons")
def accuracy_evolution_lessons(db: DB, domain: str | None = None, limit: int = Query(default=8, ge=1, le=20)):
    return collect_evolution_lessons(db, domain=domain, limit=limit)


@router.get("/brief/today")
def brief_today(db: DB):
    return build_daily_brief(db, get_settings())


@router.get("/agent/feed")
def agent_feed(
    db: DB,
    domain: str = Query(default="all", max_length=40),
    limit: int = Query(default=15, ge=1, le=40),
    include_market: bool = Query(default=True),
):
    return build_agent_feed(db, get_settings(), domain=domain, limit=limit, include_market=include_market)


@router.get("/llms.txt", response_class=PlainTextResponse)
def llms_txt(db: DB, base_url: str = Query(default="", max_length=200)):
    return PlainTextResponse(
        render_llms_txt(db, get_settings(), base_url=base_url),
        media_type="text/markdown; charset=utf-8",
    )


@router.post("/brief/warmup")
def brief_warmup(
    request: Request,
    db: DB,
    translate_limit: int = Query(default=10, ge=0, le=25),
    analyze_limit: int = Query(default=1, ge=0, le=3),
):
    check_rate_limit(request, "brief_warmup", max_requests=4, window_seconds=60)
    settings, _ = resolve_request_llm_settings(get_settings(), request)
    return run_morning_warmup(
        db,
        settings,
        translate_limit=translate_limit,
        analyze_limit=analyze_limit,
        request_id=request.state.request_id,
    )


@router.get("/llm/local-worker")
def llm_local_worker_status():
    return get_local_worker_status()


@router.post("/llm/local-worker")
def llm_local_worker_save(body: LocalWorkerConfigRequest):
    return save_local_worker_config(body)


@router.delete("/llm/local-worker")
def llm_local_worker_clear():
    return clear_local_worker_config()


def _crisp_headline(raw_title: str, news_title_zh: str | None, dossier_title: str | None) -> str:
    import re

    for candidate in (dossier_title, news_title_zh, raw_title):
        if candidate:
            cleaned = " ".join(candidate.split()).strip()
            if 4 <= len(cleaned) <= 44:
                return cleaned
    base = " ".join((dossier_title or news_title_zh or raw_title or "").split()).strip()
    # Strip verbose leading date clauses such as "2026年12月2日，"
    base = re.sub(r"^\d{4}年\d{1,2}月\d{1,2}日[，,：:\s]*", "", base)
    # Prefer the first concise clause before period/semicolon if still long
    for sep in ("。", "；", ";", "，"):
        if sep in base and 12 <= base.index(sep) <= 38:
            return base[: base.index(sep)]
    return base if len(base) <= 38 else base[:37] + "…"


@router.get("/feed/curated")
def feed_curated(
    db: DB,
    domain: str | None = "all",
    exclude_aggregators: bool = True,
    q: str | None = None,
    date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    limit: int = Query(14, ge=4, le=40),
):
    data = get_curated_feed(
        db,
        domain=domain,
        exclude_aggregators=exclude_aggregators,
        q=q,
        target_date=date,
        limit=limit,
    )
    items = []
    for score, item, tr, tag, note, d_id, d_cnt, merged in data["rows"]:
        out = news_out(item, tr)
        if merged:
            out.related_sources = merged
        out.analysis_state = "分析完成" if item.event else "尚未分析"
        items.append({
            "importance_score": score,
            "reason_tag": tag,
            "reason_note": note,
            "dossier_id": d_id,
            "dossier_source_count": d_cnt,
            "news": out.model_dump(mode="json"),
        })
    return {
        "selected_date": data["selected_date"],
        "is_today": data["is_today"],
        "available_dates": data["available_dates"],
        "channel_counts": data["channel_counts"],
        "total_scanned": data["total_scanned"],
        "total_selected": len(items),
        "items": items,
    }


@router.get("/feed/highlights")
def feed_highlights(db: DB, limit: int = Query(4, ge=1, le=8)):
    from app.dossier_models import EventDossier
    from app.models import ImpactRelation

    events = list(
        db.scalars(
            select(Event)
            .options(joinedload(Event.news).joinedload(NewsItem.source))
            .where(Event.is_demo.is_(False))
            .order_by(Event.analysis_dossier_id.is_(None).asc(), Event.created_at.desc(), Event.id)
            .limit(limit)
        ).unique().all()
    )
    if not events:
        return {"items": []}

    ev_ids = [ev.id for ev in events]
    dossier_ids = [ev.analysis_dossier_id for ev in events if ev.analysis_dossier_id]
    dossier_titles: dict[UUID, str] = {}
    if dossier_ids:
        for d in db.scalars(select(EventDossier).where(EventDossier.id.in_(dossier_ids))):
            dossier_titles[d.id] = d.title

    impacts_by_event: dict[UUID, list[dict]] = {eid: [] for eid in ev_ids}
    for imp in db.scalars(
        select(ImpactRelation)
        .where(ImpactRelation.event_id.in_(ev_ids))
        .order_by(ImpactRelation.created_at.asc(), ImpactRelation.id)
    ):
        if len(impacts_by_event[imp.event_id]) < 4:
            impacts_by_event[imp.event_id].append({
                "impact_id": str(imp.id),
                "target": imp.target,
                "direction": imp.direction,
                "description": imp.description,
            })

    translations = news_translations(db, [ev.news for ev in events if ev.news])
    items = []
    for ev in events:
        tr = translations.get(ev.news_item_id)
        snap = ev.input_snapshot or {}
        src_count = len(snap.get("evidence_sources") or []) or 1
        prior_count = len(snap.get("prior_events_context") or [])
        d_title = dossier_titles.get(ev.analysis_dossier_id) if ev.analysis_dossier_id else None
        crisp_title = _crisp_headline(ev.title, tr.title_zh if tr else None, d_title)
        items.append({
            "event_id": str(ev.id),
            "news_id": str(ev.news_item_id),
            "dossier_id": str(ev.analysis_dossier_id) if ev.analysis_dossier_id else None,
            "title": crisp_title,
            "summary": ev.summary[:220],
            "source_name": ev.news.source.name if ev.news and ev.news.source else "官方来源",
            "source_count": src_count,
            "prior_count": prior_count,
            "created_at": ev.created_at.isoformat() if ev.created_at else None,
            "impacts_preview": impacts_by_event.get(ev.id, []),
        })
    return {"items": items}


@router.post("/news/auto-analyze")
def auto_analyze_news(request: Request, db: DB, body: AutoAnalyzeRequest | None = None):
    check_rate_limit(request, "llm_analyze", max_requests=8, window_seconds=60)
    req = body or AutoAnalyzeRequest()
    settings, is_byok = resolve_request_llm_settings(get_settings(), request)
    result = auto_analyze_high_signal_news(
        db,
        settings,
        max_items=req.max_items,
        domain=req.domain,
        min_summary_chars=req.min_summary_chars,
        dry_run=req.dry_run,
        request_id=request.state.request_id,
    )
    result["byok"] = is_byok
    return result


@router.post("/news/{news_id}/analyze", response_model=EventOut)
def analyze(news_id: UUID, request: Request, db: DB):
    check_rate_limit(request, "llm_analyze", max_requests=8, window_seconds=60)
    settings, _ = resolve_request_llm_settings(get_settings(), request)
    article = find_news(db, news_id)
    if catalog_source(article.source) and not settings.catalog_analysis_enabled and not article.event:
        raise AppError("SOURCE_ANALYSIS_NOT_ENABLED", "首批来源仅开启采集及获准的离线翻译，尚未开放生成式分析。", 409)
    event = analyze_news(
        db, article, get_model_adapter(settings), settings, request_id=request.state.request_id
    )
    record_event_predictions(db, event, settings, check_interval_days=3, capture_prices=False, max_auto=3)
    db.commit()
    db.expire(event.news, ["event"])
    return event_out(event, news_translations(db, [event.news])[event.news_item_id])


@router.get("/world/events", response_model=list[EventOut])
def list_world_events(db: DB, domain: Domain | None = None, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    query = select(Event).options(joinedload(Event.news).joinedload(NewsItem.source)).where(Event.domain.in_(PILOT_DOMAINS))
    if domain is not None:
        query = query.where(Event.world["domains"].contains([domain]))
    events = db.scalars(query.order_by(Event.world["published_on"].as_string().desc(), Event.id).limit(limit).offset(offset)).all()
    translations = news_translations(db, (event.news for event in events))
    return [event_out(event, translations[event.news_item_id]) for event in events]


@router.get("/world/workbench", response_model=WorkbenchPage)
def world_workbench(db: DB, filters: Annotated[Filters, Query()]):
    rows, total = workbench_rows(db, filters)
    translations = news_translations(db, (event.news for event, _, _ in rows))
    items = [workbench_item(event_out(event, translations[event.news_item_id]), event, count, statuses)
             for event, count, statuses in rows]
    return WorkbenchPage(items=items, total=total, limit=filters.limit, offset=filters.offset)


@router.get("/world/workbench/options", response_model=WorkbenchOptions)
def world_workbench_options(db: DB):
    return workbench_options(db)


@router.get("/world/graph")
def world_graph(
    db: DB,
    domain: str | None = None,
    entity_id: UUID | None = None,
    include_demo: bool = False,
    limit_events: int = Query(30, ge=1, le=100),
):
    return build_world_graph(
        db, domain=domain, entity_id=entity_id, include_demo=include_demo, limit_events=limit_events
    )


@router.get("/entities")
def entities_index(
    db: DB,
    q: str | None = None,
    entity_type: str | None = None,
    domain: str | None = None,
    include_demo: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    return list_entities(
        db, q=q, entity_type=entity_type, domain=domain, include_demo=include_demo, limit=limit, offset=offset
    )


@router.get("/entities/{entity_id}/timeline")
def entity_timeline(entity_id: UUID, db: DB, include_demo: bool = False):
    return get_entity_timeline(db, entity_id, include_demo=include_demo)


@router.post("/events/{event_id}/impacts/{impact_id}/expand", status_code=201)
def expand_impact(event_id: UUID, impact_id: UUID, body: ImpactExpandRequest, request: Request, db: DB):
    check_rate_limit(request, "llm_analyze", max_requests=8, window_seconds=60)
    settings, _ = resolve_request_llm_settings(get_settings(), request)
    event = find_event(db, event_id)
    res = expand_impact_node(
        db, event, impact_id, body, settings, request_id=request.state.request_id
    )
    created_ids = [UUID(c["impact_id"]) for c in res.get("created") or [] if c.get("impact_id")]
    if created_ids:
        record_event_predictions(db, event, settings, impact_ids=created_ids, check_interval_days=3, capture_prices=False)
        db.commit()
    return res


@router.get("/events/{event_id}", response_model=EventOut)
def event_detail(event_id: UUID, db: DB):
    event = find_event(db, event_id)
    return event_out(event, news_translations(db, [event.news])[event.news_item_id])


@router.get("/events/{event_id}/translations", response_model=TextTranslationsOut)
def event_translations(event_id: UUID, db: DB):
    return text_translations(db, event_texts(db, find_event(db, event_id)))


def localize_candidate_titles(db: Session, candidates: list[CandidateOut]) -> None:
    ids = {side.id for candidate in candidates for side in (candidate.source, candidate.target)}
    if ids:
        news = dict(db.execute(select(Event.id, NewsItem).join(NewsItem, Event.news_item_id == NewsItem.id)
                               .where(Event.id.in_(ids))).all())
        translations = news_translations(db, news.values())
        for candidate in candidates:
            source, target = news[candidate.source.id], news[candidate.target.id]
            if source.title == candidate.source.title:
                candidate.source_title_zh = translations[source.id].title_zh
            if target.title == candidate.target.title:
                candidate.target_title_zh = translations[target.id].title_zh


@router.get("/events/{event_id}/link-candidates", response_model=list[CandidateOut])
def event_candidates(event_id: UUID, db: DB, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    candidates = list_candidates(db, find_event(db, event_id), limit, offset)
    localize_candidate_titles(db, candidates)
    return candidates


@router.post("/events/{event_id}/link-candidates/discover")
def discover_event_candidates(event_id: UUID, db: DB):
    discover_candidates(db, find_event(db, event_id))
    db.commit()
    return {"completed": True}


@router.post("/events/{event_id}/link-candidates/{candidate_id}/review", response_model=CandidateOut)
def post_candidate_review(event_id: UUID, candidate_id: UUID, body: CandidateReview, db: DB):
    result = review_candidate(db, find_event(db, event_id), candidate_id, body)
    localize_candidate_titles(db, [result])
    db.commit()
    return result


@router.get("/events/{event_id}/links", response_model=list[EventLinkOut])
def event_links(event_id: UUID, db: DB):
    return list_event_links(db, find_event(db, event_id))


@router.post("/events/{event_id}/links", response_model=EventLinkOut, status_code=201, responses={200: {"model": EventLinkOut}})
def post_event_link(event_id: UUID, body: EventLinkCreate, db: DB, response: Response):
    link, created = create_event_link(db, find_event(db, event_id), body)
    db.commit()
    if not created:
        response.status_code = 200
    return link


@router.get("/events/{event_id}/impacts", response_model=ImpactGraphOut)
def event_impacts(event_id: UUID, db: DB):
    return graph_with_links(db, find_event(db, event_id))


@router.post("/events/{event_id}/impacts", response_model=ImpactGraphOut)
def build_event_impacts(event_id: UUID, db: DB):
    event = find_event(db, event_id)
    build_existing_impacts(db, event)
    graph = graph_with_links(db, event)
    db.commit()
    return graph


@router.get("/events/{event_id}/scenarios", response_model=list[ScenarioSummary])
def list_event_scenarios(event_id: UUID, db: DB):
    event = find_event(db, event_id)
    return list_scenarios(db, event.id)


@router.get("/events/{event_id}/scenarios/compare", response_model=ScenarioComparison)
def compare_event_scenarios(event_id: UUID, left_id: UUID, left_revision: int, right_id: UUID, right_revision: int, db: DB):
    return compare_versions(db, event_id, left_id, left_revision, right_id, right_revision)


@router.get("/scenarios/{scenario_id}/versions", response_model=list[ScenarioVersionSummary])
def scenario_version_history(scenario_id: UUID, db: DB):
    return list_versions(db, scenario_id)


@router.get("/scenarios/{scenario_id}/versions/{revision}", response_model=ScenarioVersionDetail)
def scenario_version_detail(scenario_id: UUID, revision: int, db: DB):
    return get_version(db, scenario_id, revision)


@router.post("/events/{event_id}/scenarios", response_model=ScenarioOut, status_code=201)
def create_event_scenario(event_id: UUID, inputs: ScenarioCreate, db: DB):
    result = create_scenario(db, find_event(db, event_id), inputs)
    db.commit()
    return result


@router.get("/events/{event_id}/scenarios/{scenario_id}", response_model=ScenarioOut)
def get_event_scenario(event_id: UUID, scenario_id: UUID, db: DB):
    event = find_event(db, event_id)
    return present(*find_scenario(db, event.id, scenario_id))


@router.patch("/events/{event_id}/scenarios/{scenario_id}", response_model=ScenarioOut)
def edit_event_scenario(event_id: UUID, scenario_id: UUID, inputs: ScenarioUpdate, db: DB):
    event = find_event(db, event_id)
    result = update_scenario(db, event.id, scenario_id, inputs)
    db.commit()
    return result


@router.delete("/events/{event_id}/scenarios/{scenario_id}")
def delete_event_scenario(event_id: UUID, scenario_id: UUID, db: DB, revision: int = Query(ge=1)):
    event = find_event(db, event_id)
    archive_scenario(db, event.id, scenario_id, revision)
    db.commit()
    return {"archived": True}


@router.get("/events/{event_id}/analysis", response_model=AnalysisResponse)
def analysis_detail(event_id: UUID, db: DB):
    event = find_event(db, event_id)
    return AnalysisResponse(
        event_id=event.id,
        is_demo=event.is_demo,
        generation_method=event.generation_method,
        provider=event.provider,
        model_name=event.model_name,
        prompt_version=event.prompt_version,
        input_hash=event.input_hash,
        created_at=event.created_at,
        analysis=AnalysisOutput.model_validate(event.analysis_json),
        dossier_id=event.analysis_dossier_id,
        dossier_citations=event.input_snapshot.get("citation_metadata", []),
        dossier_comparison=event.input_snapshot.get("comparison", {}),
        evidence=[
            EvidenceOut(
                quote=item.quote,
                url=item.url,
                kind=item.kind,
                source_kind=item.source_kind,
                verification_status=item.verification_status,
            )
            for item in event.evidence
        ],
        limitations=[
            "使用审核通过且具有明确许可的多来源历史材料版本。已确认来源身份与原文，主张仍需独立核验。" if event.analysis_dossier_id else
            "人工录入的官方原文摘录已定位，关系是有边界的推断。" if event.world else ("分析使用了保存的发布方网页摘录。" if event.input_snapshot.get("page_version") else "仅分析标题与有限摘要，未核实原文全文。"),
            "官方声明不等于独立核实的事实；引用匹配仅验证出处，不验证主张真伪。",
            "潜在影响不是预测结果，不构成投资建议。",
        ],
    )


@router.post("/demo", response_model=DemoResponse)
def demo(request: Request, db: DB):
    settings = get_settings()
    if os.environ.get("FUTURELENS_PUBLIC_OPEN") == "1" or not settings.allow_demo:
        raise AppError("DEMO_DISABLED", "公网环境下未开放写入演示资料。", 403)
    require_team_if_configured(request, settings)
    event = seed_demo(db)
    return DemoResponse(
        news_id=event.news_item_id, event_id=event.id, message="已加载自编演示资料：非实时资讯、非模型输出。"
    )
