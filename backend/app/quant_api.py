"""Quant Signal Radar, Empirical Calibration, Event-Driven Backtest & Paper Portfolio API routes."""
from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.errors import AppError
from app.rate_limit import check_rate_limit
from app.services.market_anchor import ASSET_CATALOG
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
    fetch_yahoo_history,
    run_quant_backtest,
)

router = APIRouter(prefix="/quant", tags=["quant"])
DB = Annotated[Session, Depends(get_db)]


@router.get("/catalog")
def quant_catalog():
    return {
        "total": len(ASSET_CATALOG),
        "items": [
            {
                "ticker": a["ticker"],
                "name_zh": a["name_zh"],
                "sector": a["sector"],
                "market": a.get("market", "us_tech"),
            }
            for a in ASSET_CATALOG
        ],
    }


@router.get("/ticker-quote")
def quant_ticker_quote(ticker: str = Query(min_length=1, max_length=16)):
    sym = ticker.strip().upper()
    hist = fetch_yahoo_history(sym, get_settings(), range_str="3mo")
    if not hist:
        raise AppError("TICKER_NOT_FOUND", f"未在 Yahoo Finance 找到代码 {sym} 的真实行情（港股请加 .HK，A股沪市加 .SS / 深市加 .SZ）。", 404)
    return {
        "ticker": hist["ticker"],
        "name_zh": hist["name_zh"],
        "sector": hist["sector"],
        "currency": hist["currency"],
        "price": hist["price"],
        "change_1d_pct": hist["change_1d_pct"],
        "change_5d_pct": hist["change_5d_pct"],
        "latest_date": hist["latest_date"],
    }


@router.get("/radar")
def quant_radar(
    db: DB,
    days: int = Query(default=30, ge=7, le=365),
    domain: str = Query(default="all", max_length=40),
    market: str = Query(default="all", max_length=30),
    signal_layer: Literal["all", "deep_inference", "news_pulse"] = Query(default="all"),
    extra_tickers: str | None = Query(default=None, max_length=240),
):
    extras = [t.strip() for t in (extra_tickers or "").split(",") if t.strip()]
    return build_quant_radar(
        db,
        get_settings(),
        days=days,
        domain=domain,
        market=market,
        signal_layer=signal_layer,
        extra_tickers=extras,
    )


@router.get("/signals")
def quant_signals(
    db: DB,
    days: int = Query(default=30, ge=7, le=365),
    domain: str = Query(default="all", max_length=40),
    ticker: str | None = Query(default=None, max_length=16),
    signal_layer: Literal["all", "deep_inference", "news_pulse"] = Query(default="all"),
    limit: int = Query(default=80, ge=1, le=250),
):
    items = collect_quant_signals(
        db,
        days=days,
        domain=domain,
        ticker=ticker,
        limit=limit,
        signal_layer=signal_layer,
    )
    return {"total": len(items), "days": days, "domain": domain, "signal_layer": signal_layer, "items": items}


@router.post("/backtest")
def quant_backtest(request: Request, db: DB, body: QuantBacktestRequest):
    check_rate_limit(request, "quant_backtest", max_requests=20, window_seconds=60)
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
def create_paper_position(request: Request, db: DB, body: OpenPaperPositionRequest):
    check_rate_limit(request, "paper_write", max_requests=20, window_seconds=60)
    return open_paper_position(db, body, get_settings())


@router.post("/paper-positions/{position_id}/close")
def close_position(position_id: UUID, request: Request, db: DB):
    check_rate_limit(request, "paper_write", max_requests=20, window_seconds=60)
    return close_paper_position(db, position_id, get_settings())


@router.delete("/paper-positions/{position_id}")
def remove_position(position_id: UUID, request: Request, db: DB):
    check_rate_limit(request, "paper_write", max_requests=20, window_seconds=60)
    return delete_paper_position(db, position_id)
