"""Quant Signal Radar, Empirical Calibration, Event-Driven Backtest & Paper Portfolio API routes."""
from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.services.paper_portfolio import (
    OpenPaperPositionRequest,
    close_paper_position,
    delete_paper_position,
    list_paper_positions,
    open_paper_position,
)
from app.services.probability_calibration import build_calibration_profile
from app.services.quant_engine import (
    QuantBacktestRequest,
    build_quant_radar,
    collect_quant_signals,
    run_quant_backtest,
)

router = APIRouter(prefix="/quant", tags=["quant"])
DB = Annotated[Session, Depends(get_db)]


@router.get("/radar")
def quant_radar(
    db: DB,
    days: int = Query(default=30, ge=7, le=365),
    domain: str = Query(default="all", max_length=40),
    market: str = Query(default="all", max_length=30),
):
    return build_quant_radar(db, get_settings(), days=days, domain=domain, market=market)


@router.get("/signals")
def quant_signals(
    db: DB,
    days: int = Query(default=30, ge=7, le=365),
    domain: str = Query(default="all", max_length=40),
    ticker: str | None = Query(default=None, max_length=16),
    limit: int = Query(default=80, ge=1, le=250),
):
    items = collect_quant_signals(db, days=days, domain=domain, ticker=ticker, limit=limit)
    return {"total": len(items), "days": days, "domain": domain, "items": items}


@router.post("/backtest")
def quant_backtest(db: DB, body: QuantBacktestRequest):
    return run_quant_backtest(db, body, get_settings())


@router.get("/calibration")
def quant_calibration(
    db: DB,
    include_market: bool = Query(default=True),
):
    return build_calibration_profile(db, get_settings(), include_market=include_market)


@router.get("/paper-positions")
def get_paper_positions(
    db: DB,
    status: str | None = Query(default=None, max_length=20),
):
    return list_paper_positions(db, get_settings(), status=status)


@router.post("/paper-positions")
def create_paper_position(db: DB, body: OpenPaperPositionRequest):
    return open_paper_position(db, body, get_settings())


@router.post("/paper-positions/{position_id}/close")
def close_position(position_id: UUID, db: DB):
    return close_paper_position(db, position_id, get_settings())


@router.delete("/paper-positions/{position_id}")
def remove_position(position_id: UUID, db: DB):
    return delete_paper_position(db, position_id)
