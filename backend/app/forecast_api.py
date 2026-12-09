from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.errors import AppError
from app.forecast_schemas import (
    BacktestCreate,
    BacktestOut,
    DatasetCreate,
    DatasetOut,
    DatasetSummary,
    ForecastCreate,
    ForecastOut,
    ForecastSummary,
    ForecastVersionCreate,
    OutcomeReviewCreate,
)
from app.models import Event, Forecast, ForecastBacktest, ForecastDataset, utcnow
from app.services.forecast_datasets import (
    create_dataset,
    dataset_out,
    dataset_summary,
    find_dataset,
    run_backtest,
)
from app.services.forecast_overview import build_forecast_overview
from app.services.forecast_suggester import ForecastSuggestRequest, suggest_forecast_drafts
from app.services.forecast_verification import (
    RetrospectiveCreate,
    check_forecast_outcome,
    create_retrospective,
    list_retrospectives,
)
from app.services.forecasts import (
    advance_forecast,
    create_forecast,
    find_forecast,
    forecast_summary,
    read_forecast,
    review_forecast,
    revise_forecast,
)
from app.services.impact_reviews import ReviewInput, append_review, review_detail, review_event, review_states
from app.services.llm_byok import resolve_request_llm_settings
from app.services.review_queue import build_review_queue
from app.services.scenario_forecasts import revision_context
from app.services.team_auth import require_team_if_configured
from app.services.translations import dataset_texts, text_translations
from app.translation_models import TextTranslationsOut
from app.world_schemas import DOMAINS

router = APIRouter(tags=["forecasts"])
DB = Annotated[Session, Depends(get_db)]


@router.get("/review-queue")
def get_review_queue(
    request: Request,
    db: DB,
    status: Literal["pending", "reviewed", "all"] = Query("pending"),
    domain: str | None = Query(None),
    include_demo: bool = Query(False),
):
    require_team_if_configured(request, get_settings())
    return build_review_queue(db, status_filter=status, domain=domain, include_demo=include_demo)


@router.get("/forecasts/overview")
def get_forecasts_overview(
    db: DB,
    domain: str | None = Query(None),
    status: str | None = Query(None),
    include_demo: bool = Query(False),
):
    return build_forecast_overview(db, include_demo=include_demo, domain=domain, status_filter=status)


@router.get("/forecasts/retrospectives")
def get_forecast_retrospectives(
    db: DB,
    forecast_id: UUID | None = Query(None),
    error_category: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    return list_retrospectives(
        db, forecast_id=forecast_id, error_category=error_category, limit=limit, offset=offset
    )


@router.post("/forecasts/{forecast_id}/check-outcome")
def post_check_forecast_outcome(forecast_id: UUID, db: DB):
    return check_forecast_outcome(db, forecast_id)


@router.post("/forecasts/{forecast_id}/retrospectives", status_code=201)
def post_forecast_retrospective(forecast_id: UUID, body: RetrospectiveCreate, request: Request, db: DB):
    require_team_if_configured(request, get_settings())
    result = create_retrospective(db, forecast_id, body)
    db.commit()
    return result


@router.post("/events/{event_id}/forecast-drafts/suggest")
def post_suggest_forecast_drafts(
    event_id: UUID,
    request: Request,
    db: DB,
    body: ForecastSuggestRequest | None = None,
):
    req = body or ForecastSuggestRequest()
    settings, _ = resolve_request_llm_settings(get_settings(), request)
    return suggest_forecast_drafts(
        db,
        forecast_event(db, event_id),
        req,
        settings,
        request_id=request.state.request_id,
    )


@router.get("/events/{event_id}/impact-reviews")
def impact_reviews(event_id: UUID, db: DB):
    return {str(uid): {k: state[k] for k in ("status", "version", "stale", "eligible")}
            for uid, state in review_states(db, review_event(db, event_id)).items()}


@router.get("/events/{event_id}/impacts/{impact_id}/reviews")
def impact_history(event_id: UUID, impact_id: UUID, db: DB):
    return review_detail(db, review_event(db, event_id), impact_id)


@router.post("/events/{event_id}/impacts/{impact_id}/reviews", status_code=201)
def decide_impact(event_id: UUID, impact_id: UUID, body: ReviewInput, request: Request, db: DB):
    require_team_if_configured(request, get_settings())
    result = append_review(db, event_id, impact_id, body)
    db.commit()
    return result


def forecast_event(db: Session, event_id: UUID):
    event = db.get(Event, event_id)
    if event is None or event.domain not in DOMAINS:
        raise AppError("EVENT_NOT_FOUND", "没有找到这个事件。", 404)
    return event


@router.get("/events/{event_id}/scenarios/{scenario_id}/forecast-context")
def scenario_forecast_context(event_id: UUID, scenario_id: UUID, db: DB, revision: int | None = Query(None, ge=1)):
    return revision_context(db, forecast_event(db, event_id), scenario_id, revision)


@router.get("/forecast-datasets", response_model=list[DatasetSummary])
def list_datasets(db: DB, is_demo: bool | None = None):
    query = select(ForecastDataset).order_by(ForecastDataset.created_at.desc(), ForecastDataset.id)
    if is_demo is not None:
        query = query.where(ForecastDataset.is_demo == is_demo)
    return [dataset_summary(item) for item in db.scalars(query)]


@router.post("/forecast-datasets", response_model=DatasetOut, status_code=201)
def register_dataset(body: DatasetCreate, db: DB):
    result = create_dataset(db, body)
    db.commit()
    return result


@router.get("/forecast-datasets/{dataset_id}", response_model=DatasetOut)
def get_dataset(dataset_id: UUID, db: DB):
    return dataset_out(find_dataset(db, dataset_id))


@router.get("/forecast-datasets/{dataset_id}/translations", response_model=TextTranslationsOut)
def dataset_translations(dataset_id: UUID, db: DB):
    return text_translations(db, dataset_texts(db, find_dataset(db, dataset_id)))


@router.post("/forecast-datasets/{dataset_id}/backtests", response_model=BacktestOut, status_code=201)
def start_backtest(dataset_id: UUID, body: BacktestCreate, db: DB):
    result = run_backtest(db, find_dataset(db, dataset_id), body.cutoff)
    db.commit()
    return result


@router.get("/forecast-datasets/{dataset_id}/backtests", response_model=list[BacktestOut])
def list_backtests(dataset_id: UUID, db: DB, limit: int = Query(5, ge=1, le=20)):
    find_dataset(db, dataset_id)
    query = select(ForecastBacktest).where(ForecastBacktest.dataset_id == dataset_id).order_by(ForecastBacktest.created_at.desc()).limit(limit)
    return [BacktestOut.model_validate(item.data) for item in db.scalars(query)]


@router.get("/events/{event_id}/forecasts", response_model=list[ForecastSummary])
def list_forecasts(event_id: UUID, db: DB):
    forecast_event(db, event_id)
    query = select(Forecast).where(Forecast.event_id == event_id, Forecast.definition.is_not(None)).order_by(Forecast.created_at.desc(), Forecast.id)
    now = utcnow()
    return [forecast_summary(item, now) for item in db.scalars(query)]


@router.post("/events/{event_id}/forecasts", response_model=ForecastOut, status_code=201)
def post_forecast(event_id: UUID, body: ForecastCreate, db: DB):
    result = create_forecast(db, forecast_event(db, event_id), body)
    db.commit()
    return result


@router.get("/events/{event_id}/forecasts/{forecast_id}", response_model=ForecastOut)
def get_forecast(event_id: UUID, forecast_id: UUID, db: DB):
    forecast_event(db, event_id)
    return read_forecast(db, find_forecast(db, event_id, forecast_id), utcnow())


@router.post("/events/{event_id}/forecasts/{forecast_id}/workflow/{action}", response_model=ForecastOut)
def transition_forecast(event_id: UUID, forecast_id: UUID, action: Literal["submit", "publish"], db: DB):
    result = advance_forecast(db, find_forecast(db, event_id, forecast_id, lock=True), action)
    db.commit()
    return result


@router.post("/events/{event_id}/forecasts/{forecast_id}/versions", response_model=ForecastOut, status_code=201)
def post_version(event_id: UUID, forecast_id: UUID, body: ForecastVersionCreate, db: DB):
    forecast_event(db, event_id)
    result = revise_forecast(db, find_forecast(db, event_id, forecast_id, lock=True), body)
    db.commit()
    return result


@router.post("/events/{event_id}/forecasts/{forecast_id}/reviews", response_model=ForecastOut, status_code=201)
def post_review(event_id: UUID, forecast_id: UUID, body: OutcomeReviewCreate, request: Request, db: DB):
    require_team_if_configured(request, get_settings())
    forecast_event(db, event_id)
    result = review_forecast(db, find_forecast(db, event_id, forecast_id, lock=True), body)
    db.commit()
    return result
