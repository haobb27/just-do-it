"""Quantitative Event-Driven Signal Radar & Zero-Look-Ahead Paper Backtest Engine."""
from __future__ import annotations

import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.config import Settings
from app.models import Event, NewsItem, PredictionCheck, Source, utcnow
from app.services.curated_feed import resolve_channel_domains
from app.services.market_anchor import ASSET_CATALOG, map_text_to_tickers
from app.services.prediction_tracker import record_event_predictions
from app.services.translations import news_translations

_HISTORY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_HISTORY_TTL_SECONDS = 900.0  # 15 minutes
_CORE_RADAR_TICKERS = (
    "NVDA",
    "MSFT",
    "GOOGL",
    "ASML",
    "QQQ",
    "9988.HK",
    "0700.HK",
    "KWEB",
    "ASHR",
    "SPY",
    "TLT",
    "UUP",
    "GLD",
    "USO",
)
_ASSET_BY_TICKER = {item["ticker"]: item for item in ASSET_CATALOG}


class QuantBacktestRequest(BaseModel):
    days: int = Field(default=90, ge=7, le=365)
    domain: str = Field(default="all", max_length=40)
    min_probability: int = Field(default=50, ge=0, le=95)
    max_depth: int = Field(default=3, ge=1, le=3)
    holding_days: int = Field(default=3, ge=1, le=20)
    allow_short: bool = Field(default=True)
    fee_bps: float = Field(default=10.0, ge=0.0, le=100.0)
    ticker: str | None = Field(default=None, max_length=16)
    signal_layer: Literal["all", "deep_inference", "news_pulse"] = "all"


_BULLISH_PULSE_RE = re.compile(
    r"(?i)\b(?:beat\w*|surg\w*|rall\w*|record|breakthrough|launch\w*|unveil\w*|releas\w*|"
    r"approv\w*|deal|partnership|acquir\w*|invest\w*|fund\w*|rais\w*|growth|expand\w*|"
    r"rate cut|stimulus|upgrade\w*|open[- ]source|strong|boost\w*|accelerat\w*|win\w*|order\w*)\b|"
    r"(?:突破|大涨|飙升|创新高|发布|推出|获批|达成合作|合作|融资|增持|降息|刺激|超预期|扩张|利好|签约|开源|强劲|加速|订单)"
)
_BEARISH_PULSE_RE = re.compile(
    r"(?i)\b(?:ban\w*|sanction\w*|tariff\w*|lawsuit|sue\w*|indict\w*|fine\w*|probe|antitrust|"
    r"restrict\w*|block\w*|curb\w*|drop\w*|plung\w*|slump\w*|layoff\w*|cut jobs|recall\w*|"
    r"hack\w*|breach|delay\w*|warn\w*|deficit|recession|rate hike|war|strike|attack\w*|shortage|cancel\w*)\b|"
    r"(?:禁令|禁止|制裁|关税|起诉|诉讼|罚款|调查|反垄断|限制|封杀|下滑|暴跌|大跌|裁员|召回|漏洞|泄露|延期|推迟|警告|衰退|加息|袭击|冲突|利空|承压|短缺|取消)"
)


def _infer_news_pulse_signal(text: str, source_kind: str) -> tuple[str, str, int, float]:
    """Deterministic zero-LLM directional pulse from raw news headline/summary."""
    pos_hits = len(set(m.group(0).lower() for m in _BULLISH_PULSE_RE.finditer(text)))
    neg_hits = len(set(m.group(0).lower() for m in _BEARISH_PULSE_RE.finditer(text)))
    tier_bonus = 3 if source_kind == "official" else 0
    if pos_hits > neg_hits:
        margin = pos_hits - neg_hits
        prob = min(68, 54 + margin * 4 + tier_bonus)
        return "long", "positive", prob, round(prob * 0.72, 1)
    if neg_hits > pos_hits:
        margin = neg_hits - pos_hits
        prob = min(68, 54 + margin * 4 + tier_bonus)
        return "short", "negative", prob, round(-prob * 0.72, 1)
    return "neutral", "mixed", 50, 0.0


def collect_news_pulse_signals(
    db: Session,
    *,
    days: int = 90,
    domain: str = "all",
    ticker: str | None = None,
    limit: int = 220,
) -> list[dict[str, Any]]:
    """Zero-LLM real-time quant pulse signals derived directly from recent global news items."""
    cutoff = utcnow() - timedelta(days=days)
    allowed_domains = set(resolve_channel_domains(domain)) if domain and domain != "all" else None
    filter_tk = ticker.strip().upper() if ticker and ticker.strip() else None

    ts_col = func.coalesce(NewsItem.published_at, NewsItem.fetched_at)
    query = (
        select(NewsItem)
        .join(Source, NewsItem.source_id == Source.id)
        .options(joinedload(NewsItem.source), joinedload(NewsItem.event))
        .where(
            NewsItem.is_demo.is_(False),
            ts_col >= cutoff,
            Source.source_kind != "aggregator",
            ~Source.adapter_type.in_(("github_releases", "gdelt_doc")),
            ~Source.name.like("Eurostat%"),
        )
        .order_by(ts_col.desc(), NewsItem.id)
        .limit(320)
    )
    items = list(db.scalars(query).unique().all())
    if not items:
        return []

    tr_map = news_translations(db, items)
    signals: list[dict[str, Any]] = []

    for item in items:
        dom = item.domain or "ai"
        if allowed_domains is not None and dom not in allowed_domains:
            continue
        tr = tr_map.get(item.id)
        title_zh = (tr.title_zh if tr and tr.title_zh else "") or ""
        summary_zh = (tr.summary_zh if tr and tr.summary_zh else "") or ""
        display_title = title_zh or (item.title or "")
        combined_text = " ".join(p for p in (item.title or "", item.summary or "", title_zh, summary_zh) if p)
        if len(combined_text.strip()) < 12:
            continue

        mapped = map_text_to_tickers(item.title or "", item.summary or "", title_zh, summary_zh, domain=dom, limit=3)
        if not mapped:
            continue

        src_kind = item.source.source_kind if item.source else "media"
        src_name = item.source.name if item.source else "全球信源"
        side, direction, prob, conviction = _infer_news_pulse_signal(combined_text, src_kind)

        sig_dt = item.published_at or item.fetched_at or utcnow()
        if sig_dt.tzinfo is None:
            sig_dt = sig_dt.replace(tzinfo=timezone.utc)
        sig_date = sig_dt.date().isoformat()

        for entry in mapped[:3]:
            tk = (entry.get("ticker") if isinstance(entry, dict) else str(entry)).strip().upper()
            if not tk:
                continue
            if filter_tk and tk != filter_tk:
                continue
            info = _ASSET_BY_TICKER.get(tk)
            signals.append(
                {
                    "check_id": f"pulse:{item.id}:{tk}",
                    "event_id": str(item.event.id) if item.event else f"news:{item.id}",
                    "news_id": str(item.id),
                    "signal_layer": "news_pulse",
                    "source_name": src_name,
                    "event_title": display_title[:180],
                    "domain": dom,
                    "target": (entry.get("name_zh") if isinstance(entry, dict) else None) or (info["name_zh"] if info else tk),
                    "prediction_text": (summary_zh or item.summary or display_title)[:220],
                    "ticker": tk,
                    "name_zh": (entry.get("name_zh") if isinstance(entry, dict) else None)
                    or (info["name_zh"] if info else tk),
                    "sector": (entry.get("sector") if isinstance(entry, dict) else None)
                    or (info["sector"] if info else "全球资产"),
                    "direction": direction,
                    "side": side,
                    "depth_layer": 1,
                    "predicted_probability": prob,
                    "conviction_score": conviction,
                    "verification_status": "pulse_live",
                    "signal_at": sig_dt.isoformat(),
                    "signal_date": sig_date,
                }
            )
            if len(signals) >= limit:
                return signals
    return signals


def fetch_yahoo_history(
    ticker: str,
    settings: Settings | None = None,
    *,
    range_str: str = "3mo",
    client: httpx.Client | None = None,
) -> dict[str, Any] | None:
    """Fetch real daily OHLC close history from Yahoo Finance public chart API (15-min cached)."""
    sym = ticker.strip().upper()
    if not re.match(r"^[A-Z0-9.\-^=]{1,14}$", sym):
        return None

    cache_key = f"{sym}:{range_str}"
    now_mono = time.monotonic()
    if client is None and cache_key in _HISTORY_CACHE:
        ts, cached = _HISTORY_CACHE[cache_key]
        if now_mono - ts < _HISTORY_TTL_SECONDS:
            return dict(cached)

    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range={range_str}&interval=1d"
    headers = {"User-Agent": "Mozilla/5.0 (FutureLens Quant Engine)"}
    try:
        if client is not None:
            resp = client.get(url, headers=headers)
        else:
            proxy = str(settings.outbound_proxy) if settings and settings.outbound_proxy else None
            with httpx.Client(
                timeout=httpx.Timeout(10.0),
                follow_redirects=False,
                trust_env=False,
                proxy=proxy,
            ) as http:
                resp = http.get(url, headers=headers)
        if resp.status_code != 200:
            return None
        payload = json.loads(resp.content)
        result = (payload.get("chart") or {}).get("result") or []
        if not result:
            return None
        node = result[0]
        meta = node.get("meta") or {}
        timestamps = node.get("timestamp") or []
        closes_raw = (((node.get("indicators") or {}).get("quote") or [{}])[0]).get("close") or []

        by_date: dict[str, float] = {}
        for ts_val, close_val in zip(timestamps, closes_raw, strict=False):
            if not isinstance(ts_val, (int, float)) or not isinstance(close_val, (int, float)):
                continue
            if not math.isfinite(close_val) or close_val <= 0:
                continue
            d_str = datetime.fromtimestamp(ts_val, tz=timezone.utc).date().isoformat()
            by_date[d_str] = round(float(close_val), 4)

        bars = [{"date": d, "close": c} for d, c in sorted(by_date.items())]
        if not bars:
            return None

        price = float(meta.get("regularMarketPrice") or bars[-1]["close"])
        if not math.isfinite(price) or price <= 0:
            price = bars[-1]["close"]

        prev_1d = bars[-2]["close"] if len(bars) >= 2 else float(meta.get("chartPreviousClose") or price)
        prev_5d = bars[-6]["close"] if len(bars) >= 6 else bars[0]["close"]
        prev_20d = bars[-21]["close"] if len(bars) >= 21 else bars[0]["close"]

        change_1d = round(((price - prev_1d) / prev_1d) * 100.0, 2) if prev_1d > 0 else 0.0
        change_5d = round(((price - prev_5d) / prev_5d) * 100.0, 2) if prev_5d > 0 else 0.0
        change_20d = round(((price - prev_20d) / prev_20d) * 100.0, 2) if prev_20d > 0 else 0.0

        info = _ASSET_BY_TICKER.get(sym)
        series = {
            "ticker": sym,
            "name_zh": info["name_zh"] if info else sym,
            "sector": info["sector"] if info else "全球资产",
            "currency": meta.get("currency") or "USD",
            "price": round(price, 2),
            "change_1d_pct": change_1d,
            "change_5d_pct": change_5d,
            "change_20d_pct": change_20d,
            "bars": bars,
            "sparkline": [round(b["close"], 2) for b in bars[-25:]],
            "latest_date": bars[-1]["date"],
        }
        if client is None:
            _HISTORY_CACHE[cache_key] = (now_mono, series)
        return series
    except Exception:
        return None


def _fetch_histories_map(
    tickers: list[str],
    settings: Settings | None = None,
    *,
    range_str: str = "3mo",
    client: httpx.Client | None = None,
) -> dict[str, dict[str, Any]]:
    unique = []
    seen = set()
    for tk in tickers:
        sym = tk.strip().upper()
        if sym and sym not in seen:
            seen.add(sym)
            unique.append(sym)
    if not unique:
        return {}

    if client is not None or len(unique) <= 2:
        out: dict[str, dict[str, Any]] = {}
        for sym in unique:
            res = fetch_yahoo_history(sym, settings, range_str=range_str, client=client)
            if res:
                out[sym] = res
        return out

    out = {}
    with ThreadPoolExecutor(max_workers=min(6, len(unique))) as pool:
        futures = {
            sym: pool.submit(fetch_yahoo_history, sym, settings, range_str=range_str)
            for sym in unique
        }
        for sym, fut in futures.items():
            try:
                res = fut.result(timeout=12)
                if res:
                    out[sym] = res
            except Exception:
                continue
    return out


def _ensure_recent_events_tracked(db: Session) -> None:
    """Ensure every live analyzed event has PredictionCheck rows without performing network I/O."""
    existing_event_ids = set(db.scalars(select(PredictionCheck.event_id).distinct()).all())
    untracked = list(
        db.scalars(
            select(Event)
            .where(Event.is_demo.is_(False))
            .order_by(Event.created_at.desc())
            .limit(40)
        ).all()
    )
    created_any = False
    for ev in untracked:
        if ev.id not in existing_event_ids:
            recs = record_event_predictions(db, ev, None, check_interval_days=3, capture_prices=False, max_auto=3)
            if recs:
                created_any = True
    if created_any:
        db.commit()


def collect_quant_signals(
    db: Session,
    *,
    days: int = 90,
    domain: str = "all",
    ticker: str | None = None,
    limit: int = 200,
    signal_layer: str = "all",
) -> list[dict[str, Any]]:
    """Collect dual-layer quant signals: deep 3D causal inference (`deep_inference`) + real-time news pulse (`news_pulse`)."""
    deep_signals: list[dict[str, Any]] = []
    pulse_signals: list[dict[str, Any]] = []

    if signal_layer in ("all", "deep_inference"):
        _ensure_recent_events_tracked(db)
        cutoff = utcnow() - timedelta(days=days)
        allowed_domains = set(resolve_channel_domains(domain)) if domain and domain != "all" else None
        filter_tk = ticker.strip().upper() if ticker and ticker.strip() else None

        rows = list(
            db.execute(
                select(PredictionCheck, Event.domain, Event.news_item_id)
                .join(Event, Event.id == PredictionCheck.event_id)
                .where(Event.is_demo.is_(False), PredictionCheck.created_at >= cutoff)
                .order_by(PredictionCheck.created_at.desc())
                .limit(300)
            ).all()
        )

        for rec, ev_domain, ev_news_id in rows:
            dom = ev_domain or "ai"
            if allowed_domains is not None and dom not in allowed_domains:
                continue

            mapped = list(rec.mapped_tickers or [])
            if not mapped:
                mapped = map_text_to_tickers(rec.event_title, rec.target, rec.prediction_text, domain=dom, limit=2)
            if not mapped:
                continue

            side = "long" if rec.direction == "positive" else ("short" if rec.direction == "negative" else "neutral")
            sign = 1 if side == "long" else (-1 if side == "short" else 0)
            depth = max(1, int(rec.depth_layer or 1))
            depth_weight = 1.0 if depth == 1 else (0.72 if depth == 2 else 0.50)
            prob = int(rec.predicted_probability or 55)
            conviction = round(sign * prob * depth_weight, 1)

            sig_dt = rec.created_at or utcnow()
            if sig_dt.tzinfo is None:
                sig_dt = sig_dt.replace(tzinfo=timezone.utc)
            sig_date = sig_dt.date().isoformat()

            for entry in mapped[:3]:
                tk = (entry.get("ticker") if isinstance(entry, dict) else str(entry)).strip().upper()
                if not tk:
                    continue
                if filter_tk and tk != filter_tk:
                    continue
                info = _ASSET_BY_TICKER.get(tk)
                deep_signals.append(
                    {
                        "check_id": str(rec.id),
                        "event_id": str(rec.event_id),
                        "news_id": str(ev_news_id) if ev_news_id else None,
                        "signal_layer": "deep_inference",
                        "source_name": "3D 因果推演",
                        "event_title": rec.event_title,
                        "domain": dom,
                        "target": rec.target,
                        "prediction_text": rec.prediction_text,
                        "ticker": tk,
                        "name_zh": (entry.get("name_zh") if isinstance(entry, dict) else None)
                        or (info["name_zh"] if info else tk),
                        "sector": (entry.get("sector") if isinstance(entry, dict) else None)
                        or (info["sector"] if info else "全球资产"),
                        "direction": rec.direction,
                        "side": side,
                        "depth_layer": depth,
                        "predicted_probability": prob,
                        "conviction_score": conviction,
                        "verification_status": rec.status,
                        "signal_at": sig_dt.isoformat(),
                        "signal_date": sig_date,
                    }
                )
                if len(deep_signals) >= limit:
                    break
            if len(deep_signals) >= limit:
                break

    if signal_layer in ("all", "news_pulse"):
        pulse_limit = limit if signal_layer == "news_pulse" else max(limit, 240)
        pulse_signals = collect_news_pulse_signals(
            db,
            days=days,
            domain=domain,
            ticker=ticker,
            limit=pulse_limit,
        )

    if signal_layer == "deep_inference":
        return deep_signals[:limit]
    if signal_layer == "news_pulse":
        return pulse_signals[:limit]

    combined = deep_signals + pulse_signals
    combined.sort(
        key=lambda s: (s["signal_at"], 1 if s["signal_layer"] == "deep_inference" else 0, abs(s["conviction_score"])),
        reverse=True,
    )
    return combined[: max(limit, len(deep_signals) + min(len(pulse_signals), limit))]


def _aggregate_layer_score(sigs: list[dict[str, Any]]) -> tuple[float, str, int]:
    """Compute (net_score, stance, count) for a deduplicated list of signals."""
    if not sigs:
        return 0.0, "neutral", 0
    bullish = [s for s in sigs if s["side"] == "long"]
    bearish = [s for s in sigs if s["side"] == "short"]
    directional = bullish + bearish
    if directional:
        raw_sum = sum(s["conviction_score"] for s in directional)
        net = round(max(-100.0, min(100.0, raw_sum / math.sqrt(len(directional)))), 1)
    else:
        net = 0.0
    if net >= 18.0:
        stance = "bullish"
    elif net <= -18.0:
        stance = "bearish"
    elif bullish and bearish:
        stance = "contested"
    else:
        stance = "neutral"
    return net, stance, len(sigs)


def build_quant_radar(
    db: Session,
    settings: Settings | None = None,
    *,
    days: int = 30,
    domain: str = "all",
    market: str = "all",
    signal_layer: str = "all",
    extra_tickers: list[str] | None = None,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Aggregate dual-layer signals per global asset and enrich with live Yahoo Finance prices + 25D sparklines."""
    signals = collect_quant_signals(db, days=days, domain=domain, limit=300, signal_layer=signal_layer)

    grouped: dict[str, list[dict[str, Any]]] = {}
    for sig in signals:
        grouped.setdefault(sig["ticker"], []).append(sig)

    custom_set: set[str] = set()
    tickers_to_fetch: list[str] = []
    for raw_tk in (extra_tickers or [])[:20]:
        sym = raw_tk.strip().upper()
        if sym and re.match(r"^[A-Z0-9.\-^=]{1,14}$", sym):
            custom_set.add(sym)
            if sym not in tickers_to_fetch:
                tickers_to_fetch.append(sym)

    for tk in grouped.keys():
        if tk not in tickers_to_fetch:
            tickers_to_fetch.append(tk)

    if domain in ("", "all"):
        for core in _CORE_RADAR_TICKERS:
            if core not in tickers_to_fetch:
                tickers_to_fetch.append(core)
        if market and market != "all":
            for item in ASSET_CATALOG:
                if item.get("market") == market and item["ticker"] not in tickers_to_fetch:
                    tickers_to_fetch.append(item["ticker"])

    if market and market != "all":
        tickers_to_fetch = [
            tk
            for tk in tickers_to_fetch
            if tk in custom_set or (_ASSET_BY_TICKER.get(tk) or {}).get("market") == market
        ]

    # Cap concurrent Yahoo fetches per request so radar stays snappy
    tickers_to_fetch = tickers_to_fetch[:36]
    histories = _fetch_histories_map(tickers_to_fetch, settings, range_str="3mo", client=client)

    assets_out: list[dict[str, Any]] = []
    for tk in tickers_to_fetch:
        sigs = grouped.get(tk, [])
        hist = histories.get(tk)
        info = _ASSET_BY_TICKER.get(tk)

        # Deduplicate per (signal_layer, event_id) so deep 3D inference and real-time news pulse remain distinct tracks
        by_key: dict[tuple[str, str], dict[str, Any]] = {}
        for s in sigs:
            dedup_key = (s.get("signal_layer", "deep_inference"), s["event_id"])
            prev = by_key.get(dedup_key)
            if prev is None or abs(s["conviction_score"]) > abs(prev["conviction_score"]):
                by_key[dedup_key] = s
        dedup_sigs = list(by_key.values())

        deep_sigs = [s for s in dedup_sigs if s.get("signal_layer") == "deep_inference"]
        pulse_sigs = [s for s in dedup_sigs if s.get("signal_layer") == "news_pulse"]

        deep_net_score, deep_stance, deep_count = _aggregate_layer_score(deep_sigs)
        pulse_net_score, pulse_stance, pulse_count = _aggregate_layer_score(pulse_sigs)

        bullish = [s for s in dedup_sigs if s["side"] == "long"]
        bearish = [s for s in dedup_sigs if s["side"] == "short"]
        neutral = [s for s in dedup_sigs if s["side"] == "neutral"]
        net_score, stance, _ = _aggregate_layer_score(dedup_sigs)

        avg_prob = (
            round(sum(s["predicted_probability"] for s in dedup_sigs) / len(dedup_sigs), 1)
            if dedup_sigs
            else None
        )

        # Keep up to 3 deep + 3 news pulse signals so both layers are clearly visible on each card
        top_deep = sorted(deep_sigs, key=lambda x: (x["signal_at"], abs(x["conviction_score"])), reverse=True)[:3]
        top_pulse = sorted(pulse_sigs, key=lambda x: (x["signal_at"], abs(x["conviction_score"])), reverse=True)[:3]
        top_mixed = top_deep + top_pulse

        assets_out.append(
            {
                "ticker": tk,
                "name_zh": (hist["name_zh"] if hist else None) or (info["name_zh"] if info else tk),
                "sector": (hist["sector"] if hist else None) or (info["sector"] if info else "自选标的"),
                "market": (info.get("market") if info else None) or "custom",
                "is_custom": tk in custom_set,
                "price": hist["price"] if hist else None,
                "currency": hist["currency"] if hist else "USD",
                "change_1d_pct": hist["change_1d_pct"] if hist else None,
                "change_5d_pct": hist["change_5d_pct"] if hist else None,
                "change_20d_pct": hist["change_20d_pct"] if hist else None,
                "sparkline": hist["sparkline"] if hist else [],
                "latest_bar_date": hist["latest_date"] if hist else None,
                "net_score": net_score,
                "stance": stance,
                "signal_count": len(dedup_sigs),
                "deep_signal_count": deep_count,
                "deep_net_score": deep_net_score,
                "deep_stance": deep_stance,
                "pulse_signal_count": pulse_count,
                "pulse_net_score": pulse_net_score,
                "pulse_stance": pulse_stance,
                "bullish_count": len(bullish),
                "bearish_count": len(bearish),
                "neutral_count": len(neutral),
                "avg_probability": avg_prob,
                "top_signals": [
                    {
                        "event_id": s["event_id"],
                        "news_id": s.get("news_id"),
                        "signal_layer": s.get("signal_layer", "deep_inference"),
                        "source_name": s.get("source_name") or "",
                        "event_title": s["event_title"],
                        "target": s["target"],
                        "direction": s["direction"],
                        "side": s["side"],
                        "predicted_probability": s["predicted_probability"],
                        "depth_layer": s["depth_layer"],
                        "conviction_score": s["conviction_score"],
                        "signal_date": s["signal_date"],
                    }
                    for s in top_mixed
                ],
            }
        )

    assets_out.sort(
        key=lambda a: (
            1 if a.get("is_custom") else 0,
            1 if a["deep_signal_count"] > 0 else 0,
            1 if a["signal_count"] > 0 else 0,
            abs(a["net_score"]),
            a["signal_count"],
        ),
        reverse=True,
    )

    bullish_assets = sum(1 for a in assets_out if a["stance"] == "bullish")
    bearish_assets = sum(1 for a in assets_out if a["stance"] == "bearish")
    contested_assets = sum(1 for a in assets_out if a["stance"] == "contested")
    deep_total = sum(1 for s in signals if s.get("signal_layer") == "deep_inference")
    pulse_total = sum(1 for s in signals if s.get("signal_layer") == "news_pulse")

    return {
        "as_of": utcnow().isoformat(),
        "days": days,
        "domain": domain,
        "signal_layer": signal_layer,
        "summary": {
            "tracked_assets": len(assets_out),
            "active_signal_assets": sum(1 for a in assets_out if a["signal_count"] > 0),
            "total_signals": len(signals),
            "deep_signals_total": deep_total,
            "pulse_signals_total": pulse_total,
            "bullish_assets": bullish_assets,
            "bearish_assets": bearish_assets,
            "contested_assets": contested_assets,
        },
        "assets": assets_out,
    }


def _find_entry_bar_index(bars: list[dict[str, Any]], signal_date: str) -> int | None:
    """Strict zero-look-ahead: return index of the first real trading bar on or AFTER signal_date."""
    for idx, bar in enumerate(bars):
        if bar["date"] >= signal_date:
            return idx
    return None


def _window_return(bars: list[dict[str, Any]], entry_date: str, exit_date: str) -> float | None:
    """Compute benchmark return strictly between entry_date and exit_date using real close bars."""
    if not bars:
        return None
    start_idx = _find_entry_bar_index(bars, entry_date)
    if start_idx is None:
        return None
    end_idx = None
    for idx in range(start_idx, len(bars)):
        if bars[idx]["date"] <= exit_date:
            end_idx = idx
        else:
            break
    if end_idx is None or end_idx <= start_idx:
        return 0.0
    p0 = bars[start_idx]["close"]
    p1 = bars[end_idx]["close"]
    if p0 <= 0:
        return None
    return round(((p1 - p0) / p0) * 100.0, 2)


def run_quant_backtest(
    db: Session,
    req: QuantBacktestRequest,
    settings: Settings | None = None,
    *,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Zero-look-ahead event-driven paper backtest against real Yahoo Finance daily close bars."""
    raw_signals = collect_quant_signals(
        db,
        days=req.days,
        domain=req.domain,
        ticker=req.ticker,
        limit=300,
        signal_layer=req.signal_layer,
    )

    # Filter by probability, depth, direction, and deduplicate (signal_layer, event_id, ticker) by max conviction
    dedup: dict[tuple[str, str, str], dict[str, Any]] = {}
    for sig in raw_signals:
        if sig["predicted_probability"] < req.min_probability:
            continue
        if sig["depth_layer"] > req.max_depth:
            continue
        if sig["side"] == "neutral":
            continue
        if sig["side"] == "short" and not req.allow_short:
            continue
        key = (sig.get("signal_layer", "deep_inference"), sig["event_id"], sig["ticker"])
        prev = dedup.get(key)
        if prev is None or abs(sig["conviction_score"]) > abs(prev["conviction_score"]):
            dedup[key] = sig

    eligible = sorted(dedup.values(), key=lambda s: (s["signal_at"], s["ticker"]))
    range_str = "6mo" if req.days > 80 else "3mo"
    tickers_needed = list({s["ticker"] for s in eligible} | {"SPY"})
    histories = _fetch_histories_map(tickers_needed, settings, range_str=range_str, client=client)
    spy_bars = (histories.get("SPY") or {}).get("bars") or []

    fee_pct = round(req.fee_bps / 100.0, 4)
    trades: list[dict[str, Any]] = []

    for sig in eligible:
        hist = histories.get(sig["ticker"])
        bars = hist["bars"] if hist else []
        entry_idx = _find_entry_bar_index(bars, sig["signal_date"]) if bars else None

        if entry_idx is None:
            trades.append(
                {
                    **sig,
                    "status": "pending_market",
                    "entry_date": None,
                    "entry_price": None,
                    "exit_date": None,
                    "exit_price": None,
                    "holding_bars": 0,
                    "asset_return_pct": None,
                    "raw_return_pct": None,
                    "fee_pct": fee_pct,
                    "net_return_pct": None,
                    "benchmark_pct": None,
                    "alpha_pct": None,
                }
            )
            continue

        if entry_idx >= len(bars) - 1:
            # Entered on the very latest bar available — no exit close bar has printed yet
            trades.append(
                {
                    **sig,
                    "status": "pending_market",
                    "entry_date": bars[entry_idx]["date"],
                    "entry_price": round(bars[entry_idx]["close"], 2),
                    "exit_date": None,
                    "exit_price": None,
                    "holding_bars": 0,
                    "asset_return_pct": None,
                    "raw_return_pct": None,
                    "fee_pct": fee_pct,
                    "net_return_pct": None,
                    "benchmark_pct": None,
                    "alpha_pct": None,
                }
            )
            continue

        target_exit = entry_idx + req.holding_days
        if target_exit < len(bars):
            exit_idx = target_exit
            status = "settled"
        else:
            exit_idx = len(bars) - 1
            status = "open"

        entry_bar = bars[entry_idx]
        exit_bar = bars[exit_idx]
        entry_price = entry_bar["close"]
        exit_price = exit_bar["close"]
        asset_ret = round(((exit_price - entry_price) / entry_price) * 100.0, 2)
        raw_ret = asset_ret if sig["side"] == "long" else round(-asset_ret, 2)
        net_ret = round(raw_ret - fee_pct, 2)
        bench_ret = _window_return(spy_bars, entry_bar["date"], exit_bar["date"])
        if bench_ret is None:
            bench_ret = 0.0
        alpha = round(net_ret - bench_ret, 2)

        trades.append(
            {
                **sig,
                "status": status,
                "entry_date": entry_bar["date"],
                "entry_price": round(entry_price, 2),
                "exit_date": exit_bar["date"],
                "exit_price": round(exit_price, 2),
                "holding_bars": exit_idx - entry_idx,
                "asset_return_pct": asset_ret,
                "raw_return_pct": raw_ret,
                "fee_pct": fee_pct,
                "net_return_pct": net_ret,
                "benchmark_pct": bench_ret,
                "alpha_pct": alpha,
            }
        )

    evaluated = [t for t in trades if t["status"] in ("settled", "open") and t["net_return_pct"] is not None]
    settled_count = sum(1 for t in trades if t["status"] == "settled")
    open_count = sum(1 for t in trades if t["status"] == "open")
    pending_count = sum(1 for t in trades if t["status"] == "pending_market")

    # Build chronological equal-weight daily-grouped equity curve starting at NAV 100.0
    by_exit_date: dict[str, list[dict[str, Any]]] = {}
    for tr in evaluated:
        by_exit_date.setdefault(tr["exit_date"], []).append(tr)

    nav = 100.0
    bench_nav = 100.0
    peak_nav = 100.0
    max_dd = 0.0
    equity_curve: list[dict[str, Any]] = []

    if by_exit_date:
        first_entry = min(t["entry_date"] for t in evaluated if t["entry_date"])
        equity_curve.append(
            {"date": first_entry, "strategy_nav": 100.0, "benchmark_nav": 100.0, "trade_count": 0}
        )

    for exit_d in sorted(by_exit_date.keys()):
        day_trades = by_exit_date[exit_d]
        day_ret = sum(t["net_return_pct"] for t in day_trades) / len(day_trades)
        day_bench = sum((t["benchmark_pct"] or 0.0) for t in day_trades) / len(day_trades)
        nav = round(nav * (1.0 + day_ret / 100.0), 2)
        bench_nav = round(bench_nav * (1.0 + day_bench / 100.0), 2)
        if nav > peak_nav:
            peak_nav = nav
        dd = round(((nav - peak_nav) / peak_nav) * 100.0, 2) if peak_nav > 0 else 0.0
        if dd < max_dd:
            max_dd = dd
        equity_curve.append(
            {
                "date": exit_d,
                "strategy_nav": nav,
                "benchmark_nav": bench_nav,
                "trade_count": len(day_trades),
            }
        )

    wins = [t for t in evaluated if t["net_return_pct"] > 0]
    losses = [t for t in evaluated if t["net_return_pct"] < 0]
    win_rate = round((len(wins) / len(evaluated)) * 100.0, 1) if evaluated else None
    avg_ret = round(sum(t["net_return_pct"] for t in evaluated) / len(evaluated), 2) if evaluated else None
    gross_profit = sum(t["net_return_pct"] for t in wins)
    gross_loss = abs(sum(t["net_return_pct"] for t in losses))
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else (round(gross_profit, 2) if gross_profit > 0 else None)

    cum_ret = round(nav - 100.0, 2) if evaluated else None
    bench_cum_ret = round(bench_nav - 100.0, 2) if evaluated else None
    alpha_cum = round(cum_ret - bench_cum_ret, 2) if (cum_ret is not None and bench_cum_ret is not None) else None

    # Probability Calibration Buckets: test whether higher predicted probability actually outperforms!
    bucket_defs = [
        ("高把握度 (70%+)", 70, 100),
        ("中等把握度 (60–69%)", 60, 69),
        ("观察区间 (<60%)", 0, 59),
    ]
    calibration_buckets: list[dict[str, Any]] = []
    for label, lo, hi in bucket_defs:
        in_bucket = [t for t in evaluated if lo <= t["predicted_probability"] <= hi]
        b_wins = sum(1 for t in in_bucket if t["net_return_pct"] > 0)
        calibration_buckets.append(
            {
                "label": label,
                "min_prob": lo,
                "max_prob": hi,
                "trade_count": len(in_bucket),
                "win_rate_pct": round((b_wins / len(in_bucket)) * 100.0, 1) if in_bucket else None,
                "avg_return_pct": round(sum(t["net_return_pct"] for t in in_bucket) / len(in_bucket), 2)
                if in_bucket
                else None,
            }
        )

    # Sort trades newest first for display ledger
    trades.sort(key=lambda t: (t["signal_at"], t["ticker"]), reverse=True)

    return {
        "as_of": utcnow().isoformat(),
        "params": req.model_dump(),
        "summary": {
            "total_signals": len(trades),
            "evaluated_trades": len(evaluated),
            "settled_trades": settled_count,
            "open_trades": open_count,
            "pending_trades": pending_count,
            "win_rate_pct": win_rate,
            "cumulative_return_pct": cum_ret,
            "benchmark_return_pct": bench_cum_ret,
            "alpha_pct": alpha_cum,
            "max_drawdown_pct": max_dd if evaluated else None,
            "avg_trade_return_pct": avg_ret,
            "profit_factor": profit_factor,
        },
        "calibration_buckets": calibration_buckets,
        "equity_curve": equity_curve,
        "trades": trades,
    }
