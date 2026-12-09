"""Quant Signal Radar & Event-Driven Paper Backtest API routes."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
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
):
    return build_quant_radar(db, get_settings(), days=days, domain=domain)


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
