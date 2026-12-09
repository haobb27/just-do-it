"""Forward-looking Paper Portfolio Tracker backed by live Yahoo Finance mark-to-market pricing."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import AppError
from app.models import Event, PaperPosition, utcnow
from app.services.market_anchor import ASSET_CATALOG, fetch_yahoo_quote

_ASSET_BY_TICKER = {a["ticker"]: a for a in ASSET_CATALOG}


class OpenPaperPositionRequest(BaseModel):
    ticker: str = Field(min_length=1, max_length=20)
    side: Literal["long", "short"] = "long"
    notional_usd: float = Field(default=10000.0, gt=0, le=10000000.0)
    event_id: UUID | None = None
    event_title: str | None = Field(default=None, max_length=280)
    predicted_probability: int = Field(default=65, ge=5, le=92)
    target_hold_days: int = Field(default=3, ge=1, le=30)
    notes: str | None = Field(default=None, max_length=500)


def _compute_pnl(side: str, entry_price: float, ref_price: float, notional: float) -> tuple[float, float]:
    if entry_price <= 0 or ref_price <= 0:
        return 0.0, 0.0
    raw = ((ref_price - entry_price) / entry_price) * 100.0
    pnl_pct = round(raw if side == "long" else -raw, 2)
    pnl_usd = round(notional * (pnl_pct / 100.0), 2)
    return pnl_pct, pnl_usd


def serialize_paper_position(
    pos: PaperPosition,
    *,
    live_quote: dict[str, Any] | None = None,
) -> dict[str, Any]:
    entry = float(pos.entry_price)
    notional = float(pos.notional_usd)
    exit_p = float(pos.exit_price) if pos.exit_price is not None else None
    current_p = float(live_quote["price"]) if live_quote and live_quote.get("price") else (exit_p or entry)

    ref_price = exit_p if pos.status == "closed" and exit_p is not None else current_p
    pnl_pct, pnl_usd = _compute_pnl(pos.side, entry, ref_price, notional)

    return {
        "id": str(pos.id),
        "event_id": str(pos.event_id) if pos.event_id else None,
        "event_title": pos.event_title or "",
        "ticker": pos.ticker,
        "name_zh": pos.name_zh or pos.ticker,
        "sector": pos.sector or "全球资产",
        "currency": pos.currency or "USD",
        "side": pos.side,
        "notional_usd": round(notional, 2),
        "predicted_probability": pos.predicted_probability,
        "target_hold_days": pos.target_hold_days,
        "entry_price": round(entry, 2),
        "current_price": round(current_p, 2),
        "exit_price": round(exit_p, 2) if exit_p is not None else None,
        "pnl_pct": pnl_pct,
        "pnl_usd": pnl_usd,
        "status": pos.status,
        "notes": pos.notes,
        "created_at": pos.created_at.isoformat() if pos.created_at else None,
        "closed_at": pos.closed_at.isoformat() if pos.closed_at else None,
    }


def open_paper_position(
    db: Session,
    body: OpenPaperPositionRequest,
    settings: Settings | None = None,
    *,
    quote_client: httpx.Client | None = None,
) -> dict[str, Any]:
    sym = body.ticker.strip().upper()
    quote = fetch_yahoo_quote(sym, settings, client=quote_client)
    if not quote or not quote.get("price"):
        raise AppError("MARKET_QUOTE_UNAVAILABLE", f"暂时无法获取 {sym} 的实时行情，无法按真实市价开仓。", 502)

    ev_title = (body.event_title or "").strip()
    ev_id = body.event_id
    if ev_id is not None:
        ev = db.get(Event, ev_id)
        if ev is None:
            ev_id = None
        elif not ev_title:
            ev_title = ev.title

    info = _ASSET_BY_TICKER.get(sym)
    pos = PaperPosition(
        event_id=ev_id,
        event_title=ev_title[:280],
        ticker=sym,
        name_zh=quote.get("name_zh") or (info["name_zh"] if info else sym),
        sector=quote.get("sector") or (info["sector"] if info else "全球资产"),
        currency=quote.get("currency") or "USD",
        side=body.side,
        notional_usd=Decimal(f"{body.notional_usd:.2f}"),
        predicted_probability=body.predicted_probability,
        target_hold_days=body.target_hold_days,
        entry_price=Decimal(f"{float(quote['price']):.4f}"),
        status="open",
        notes=(body.notes or "").strip() or None,
    )
    db.add(pos)
    db.commit()
    db.refresh(pos)
    return serialize_paper_position(pos, live_quote=quote)


def list_paper_positions(
    db: Session,
    settings: Settings | None = None,
    *,
    status: str | None = None,
    quote_client: httpx.Client | None = None,
) -> dict[str, Any]:
    rows = list(db.scalars(select(PaperPosition).order_by(PaperPosition.created_at.desc()).limit(100)).all())

    open_tickers = list({r.ticker for r in rows if r.status == "open"})
    quotes: dict[str, dict[str, Any]] = {}
    for tk in open_tickers:
        q = fetch_yahoo_quote(tk, settings, client=quote_client)
        if q:
            quotes[tk] = q

    all_serialized = [serialize_paper_position(r, live_quote=quotes.get(r.ticker)) for r in rows]
    open_items = [x for x in all_serialized if x["status"] == "open"]
    closed_items = [x for x in all_serialized if x["status"] == "closed"]

    unrealized_usd = round(sum(x["pnl_usd"] for x in open_items), 2)
    realized_usd = round(sum(x["pnl_usd"] for x in closed_items), 2)
    total_pnl_usd = round(unrealized_usd + realized_usd, 2)
    active_notional = round(sum(x["notional_usd"] for x in open_items), 2)
    closed_wins = sum(1 for x in closed_items if x["pnl_pct"] > 0)
    win_rate = round((closed_wins / len(closed_items)) * 100.0, 1) if closed_items else None

    filtered = [x for x in all_serialized if not status or status == "all" or x["status"] == status]
    return {
        "as_of": utcnow().isoformat(),
        "summary": {
            "total_positions": len(all_serialized),
            "open_count": len(open_items),
            "closed_count": len(closed_items),
            "active_notional_usd": active_notional,
            "unrealized_pnl_usd": unrealized_usd,
            "realized_pnl_usd": realized_usd,
            "total_pnl_usd": total_pnl_usd,
            "closed_win_rate_pct": win_rate,
        },
        "items": filtered,
    }


def close_paper_position(
    db: Session,
    position_id: UUID,
    settings: Settings | None = None,
    *,
    quote_client: httpx.Client | None = None,
) -> dict[str, Any]:
    pos = db.get(PaperPosition, position_id)
    if pos is None:
        raise AppError("PAPER_POSITION_NOT_FOUND", "没有找到这条模拟持仓记录。", 404)
    if pos.status == "closed":
        return serialize_paper_position(pos)

    quote = fetch_yahoo_quote(pos.ticker, settings, client=quote_client)
    exit_price = float(quote["price"]) if quote and quote.get("price") else float(pos.entry_price)
    pos.exit_price = Decimal(f"{exit_price:.4f}")
    pos.closed_at = utcnow()
    pos.status = "closed"
    db.commit()
    db.refresh(pos)
    return serialize_paper_position(pos, live_quote=quote)


def delete_paper_position(db: Session, position_id: UUID) -> dict[str, Any]:
    pos = db.get(PaperPosition, position_id)
    if pos is None:
        raise AppError("PAPER_POSITION_NOT_FOUND", "没有找到这条模拟持仓记录。", 404)
    db.delete(pos)
    db.commit()
    return {"deleted": True, "id": str(position_id)}
