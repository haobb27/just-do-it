from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.dossier_models import NewsMatch
from app.errors import AppError
from app.rate_limit import check_rate_limit
from app.services.auto_dossier import auto_cluster_dossiers, list_dossiers
from app.services.dossier_analysis import run as run_analysis
from app.services.dossier_analysis import status as analysis_status
from app.services.dossier_audit import m1_preview, make_action, split_member, store_brief, undo_action
from app.services.dossier_deep_analysis import run_deep_dossier_analysis
from app.services.dossiers import CONTENTION_LOCK, detail, match_out, review, scan
from app.services.llm_byok import resolve_request_llm_settings
from app.services.news_matching import links_evidence, load_articles
from app.services.official_capture import capture_dossier_official_pages
from app.services.team_auth import require_team_if_configured

router = APIRouter()
DB = Annotated[Session, Depends(get_db)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=1000)]


class DecisionNote(BaseModel):
    note: Note


class Review(DecisionNote):
    decision: Literal["confirm", "reject"]
    dossier_id: UUID | None = None
    verified_media: list[UUID] = Field(default_factory=list, max_length=2)


class EditorialReview(DecisionNote):
    left_id: UUID
    right_id: UUID
    relation: Literal["same_event", "reprint", "different", "uncertain"]
    dossier_id: UUID | None = None
    verified_media: list[UUID] = Field(default_factory=list, max_length=2)


class Brief(DecisionNote):
    title_zh: str = Field(min_length=2, max_length=200)
    summary_zh: str = Field(min_length=8, max_length=700)
    occurred_on: date | None = None
    entities: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]] = Field(
        min_length=1, max_length=8,
    )
    source_ids: list[UUID] = Field(min_length=2, max_length=8)
    common_fact: str = Field(min_length=6, max_length=400)
    differences: str = Field(default="", max_length=700)


class DossierAnalysisResult(BaseModel):
    event_id: UUID
    reused: bool


class AutoClusterRequest(BaseModel):
    days: int = Field(default=14, ge=1, le=90)
    domain: str | None = None
    min_cluster_size: int = Field(default=2, ge=2, le=10)
    limit: int = Field(default=400, ge=2, le=1000)
    dry_run: bool = False


class OfficialCaptureRequest(BaseModel):
    force: bool = False
    max_items: int = Field(default=8, ge=1, le=20)


class DeepDossierAnalyzeRequest(BaseModel):
    capture_official: bool = False


@router.get("/dossiers")
def get_dossiers(
    db: DB,
    category: str | None = None,
    q: str | None = None,
    min_sources: int = Query(1, ge=1, le=20),
    has_analysis: bool | None = None,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    return list_dossiers(
        db,
        category=category,
        q=q,
        min_sources=min_sources,
        has_analysis=has_analysis,
        limit=limit,
        offset=offset,
    )


@router.post("/dossiers/auto-cluster")
def auto_cluster(request: Request, db: DB, body: AutoClusterRequest | None = None):
    check_rate_limit(request, "dossier_cluster", max_requests=6, window_seconds=60)
    req = body or AutoClusterRequest()
    return auto_cluster_dossiers(
        db,
        days=req.days,
        domain=req.domain,
        min_cluster_size=req.min_cluster_size,
        limit=req.limit,
        dry_run=req.dry_run,
    )


@router.get("/dossiers/{dossier_id}")
def dossier_detail(dossier_id: UUID, db: DB):
    return detail(db, dossier_id)


@router.post("/dossiers/{dossier_id}/capture-official")
def capture_dossier_official(dossier_id: UUID, request: Request, db: DB, body: OfficialCaptureRequest | None = None):
    check_rate_limit(request, "capture_official", max_requests=6, window_seconds=60)
    req = body or OfficialCaptureRequest()
    return capture_dossier_official_pages(
        db,
        dossier_id,
        get_settings(),
        force=req.force,
        max_items=req.max_items,
    )


@router.post("/dossiers/{dossier_id}/deep-analyze")
def deep_analyze_dossier(
    dossier_id: UUID,
    request: Request,
    db: DB,
    body: DeepDossierAnalyzeRequest | None = None,
):
    check_rate_limit(request, "llm_analyze", max_requests=8, window_seconds=60)
    req = body or DeepDossierAnalyzeRequest()
    settings, _ = resolve_request_llm_settings(get_settings(), request)
    return run_deep_dossier_analysis(
        db,
        dossier_id,
        settings,
        request_id=request.state.request_id,
        capture_official=req.capture_official,
    )


@router.get("/dossiers/{dossier_id}/analysis")
def get_dossier_analysis(dossier_id: UUID, db: DB):
    return analysis_status(db, dossier_id, get_settings())


@router.post("/dossiers/{dossier_id}/analysis", response_model=DossierAnalysisResult)
def analyze_dossier(dossier_id: UUID, db: DB, request: Request):
    return run_analysis(db, dossier_id, get_settings(), request.state.request_id)


@router.get("/dossiers/{dossier_id}/m1-evidence")
def dossier_m1_evidence(dossier_id: UUID, db: DB):
    return m1_preview(db, dossier_id)


@router.post("/dossiers/scan")
def scan_dossiers(request: Request, db: DB):
    check_rate_limit(request, "dossier_cluster", max_requests=6, window_seconds=60)
    return scan(db)


@router.post("/dossiers/candidates/{candidate_id}/review")
def review_news(candidate_id: UUID, request: Request, body: Review, db: DB):
    require_team_if_configured(request, get_settings())
    return review(db, candidate_id, body.decision, body.note, body.dossier_id, body.verified_media)


@router.post("/dossiers/editorial/review")
def review_editorial(request: Request, body: EditorialReview, db: DB):
    require_team_if_configured(request, get_settings())
    db.execute(CONTENTION_LOCK)
    left_id, right_id = sorted((body.left_id, body.right_id))
    articles = load_articles(db, [left_id, right_id])
    if len(articles) != 2:
        raise AppError("EDITORIAL_PAIR", "请选择两篇不同的真实资讯。", 422)
    left, right = articles
    pending = db.scalar(select(NewsMatch).where(NewsMatch.left_id == left_id, NewsMatch.right_id == right_id))
    if pending and pending.status != "pending":
        raise AppError("NEWS_MATCH_REVIEWED", "该候选已审核。", 409)
    strong_reprint, _ = links_evidence(left, right, set())
    # A manual nomination never overwrites the machine label in the audit.
    if pending is None:
        pending = NewsMatch(left_id=left_id, right_id=right_id, relation="related_event", score=0,
                            signals=dict(left=left.snapshot, right=right.snapshot, machine_relation=None,
                                         verified_reprint_signal=strong_reprint))
        db.add(pending)
        db.flush()
    elif pending.signals.get("left") != left.snapshot or pending.signals.get("right") != right.snapshot:
        raise AppError("NEWS_MATCH_STALE", "已有配对依赖早期版本，请先重新扫描。", 409)
    if body.relation == "uncertain":
        # A hold is intentionally not a confirmation and leaves the item reviewable.
        if pending.signals.get("editorial_hold") == body.note:
            return match_out(pending)
        prior = dict(status=pending.status, relation=pending.relation, signals=pending.signals)
        pending.signals = dict(pending.signals, editorial_hold=body.note)
        action = make_action(db, "review", body.note, candidate_id=pending.id,
                             payload=dict(previous_match=prior, decision="hold"))
        db.commit()
        return dict(match_out(pending), action_id=action.id)
    if body.relation == "different":
        return review(db, pending.id, "reject", body.note)
    return review(db, pending.id, "confirm", body.note, body.dossier_id, body.verified_media, body.relation)


@router.post("/dossiers/{dossier_id}/brief")
def dossier_brief(dossier_id: UUID, request: Request, body: Brief, db: DB):
    require_team_if_configured(request, get_settings())
    return store_brief(db, dossier_id, body)


@router.post("/dossiers/{dossier_id}/sources/{news_id}/split")
def dossier_split(dossier_id: UUID, news_id: UUID, request: Request, body: DecisionNote, db: DB):
    require_team_if_configured(request, get_settings())
    return split_member(db, dossier_id, news_id, body.note)


@router.post("/dossiers/actions/{action_id}/undo")
def dossier_undo(action_id: UUID, request: Request, body: DecisionNote, db: DB):
    require_team_if_configured(request, get_settings())
    return undo_action(db, action_id, body.note)
