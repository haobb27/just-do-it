"""AI-Agent Discovery (/llms.txt) & Token-Efficient Structured JSON Feed (/api/v1/agent/feed)."""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings
from app.models import utcnow
from app.services.curated_feed import get_curated_feed
from app.services.quant_engine import build_quant_radar

_BJ_TZ = timezone(timedelta(hours=8))


def build_agent_feed(
    db: Session,
    settings: Settings | None = None,
    *,
    domain: str = "all",
    limit: int = 15,
    include_market: bool = True,
) -> dict[str, Any]:
    """Return a compact, structured JSON digest optimized for AI agents and external quant scripts."""
    now = utcnow()
    bj_date = now.astimezone(_BJ_TZ).date().isoformat()
    curated = get_curated_feed(db, target_date=bj_date, domain=domain, limit=limit)
    rows = curated.get("rows") or []

    items = []
    for row in rows:
        score, news_obj, tr, tag, note, dossier_id, dossier_cnt, _ = row
        items.append(
            {
                "news_id": str(news_obj.id),
                "event_id": str(news_obj.event.id) if news_obj.event else None,
                "dossier_id": dossier_id,
                "domain": news_obj.domain or "ai",
                "tag": tag,
                "score": score,
                "source": news_obj.source.name if news_obj.source else "unknown",
                "title": news_obj.title,
                "title_zh": tr.title_zh if tr else None,
                "summary": (tr.summary_zh if tr and tr.summary_zh else news_obj.summary or "")[:360],
                "url": news_obj.official_url or news_obj.url,
                "published_at": news_obj.published_at.isoformat() if news_obj.published_at else None,
                "corroborating_sources": dossier_cnt,
            }
        )

    signals = []
    if include_market:
        try:
            radar = build_quant_radar(db, settings, days=30, domain=domain, market="all")
            signals = [
                {
                    "ticker": a["ticker"],
                    "name_zh": a["name_zh"],
                    "sector": a["sector"],
                    "price": a["price"],
                    "currency": a["currency"],
                    "change_1d_pct": a["change_1d_pct"],
                    "net_score": a["net_score"],
                    "stance": a["stance"],
                    "signal_count": a["signal_count"],
                }
                for a in radar["assets"]
                if a["signal_count"] > 0
            ][:10]
        except Exception:
            signals = []

    return {
        "schema": "futurelens.agent_feed.v1",
        "as_of": now.isoformat(),
        "date": bj_date,
        "domain": domain,
        "channel_counts": curated.get("channel_counts") or {},
        "curated_items": items,
        "quant_signals": signals,
        "endpoints": {
            "llms_txt": "/llms.txt",
            "daily_brief": "/api/v1/brief/today",
            "curated_feed": "/api/v1/feed/curated",
            "quant_radar": "/api/v1/quant/radar",
            "quant_signals": "/api/v1/quant/signals",
            "quant_backtest": "/api/v1/quant/backtest",
            "quant_calibration": "/api/v1/quant/calibration",
            "accuracy_checks": "/api/v1/accuracy/checks",
            "evolution_lessons": "/api/v1/accuracy/lessons",
        },
    }


def render_llms_txt(
    db: Session,
    settings: Settings | None = None,
    *,
    base_url: str = "",
) -> str:
    """Render standard llms.txt Markdown guide + live global intelligence snapshot for AI agents."""
    digest = build_agent_feed(db, settings, domain="all", limit=10, include_market=True)
    prefix = base_url.rstrip("/")

    lines = [
        "# FutureLens (未来透镜)",
        "",
        "> Open-source global multi-domain intelligence, 3D causal future-direction graph, empirical probability self-calibration, and zero-look-ahead event-driven quant research platform.",
        "",
        "## Quick Read-Only Endpoints (JSON, No Auth Required in Public Mode)",
        f"- Agent Compact Digest: `{prefix}/api/v1/agent/feed?limit=15&domain=all`",
        f"- Morning Decision Brief: `{prefix}/api/v1/brief/today`",
        f"- Daily Curated Global News: `{prefix}/api/v1/feed/curated?domain=all&limit=20`",
        f"- 28-Asset Cross-Market Quant Signal Radar: `{prefix}/api/v1/quant/radar?days=30&market=all`",
        f"- Raw Event-to-Asset Signals: `{prefix}/api/v1/quant/signals?days=30&limit=80`",
        f"- Zero-Look-Ahead Event Backtest (POST): `{prefix}/api/v1/quant/backtest`",
        f"- Empirical Bayes Probability Calibration: `{prefix}/api/v1/quant/calibration`",
        f"- 3-4 Day Prediction Accuracy Ledger: `{prefix}/api/v1/accuracy/checks`",
        f"- Verified Self-Evolution Lessons: `{prefix}/api/v1/accuracy/lessons`",
        f"- OpenAPI Schema: `{prefix}/openapi.json`",
        "",
        "## Visitor BYOK (Bring Your Own Key)",
        "This public deployment never exposes or spends the host owner's LLM API key (`LLM_PROVIDER=disabled`).",
        "To trigger new AI analysis, translation, or batch verification via API, pass your own OpenAI-compatible credentials in request headers:",
        "- `X-LLM-Base-URL`: e.g. `https://api.deepseek.com/v1`",
        "- `X-LLM-API-Key`: your own API key",
        "- `X-LLM-Model`: e.g. `deepseek-flash`",
        "",
        f"## Live Snapshot ({digest['date']}, Beijing Time)",
    ]

    if digest["quant_signals"]:
        lines.append("")
        lines.append("### Active Cross-Market Quant Signals")
        for s in digest["quant_signals"][:8]:
            price_str = f"{s['currency']} {s['price']}" if s["price"] is not None else "n/a"
            lines.append(
                f"- **{s['ticker']} ({s['name_zh']})** | Stance: `{s['stance']}` | Net Score: `{s['net_score']:+.1f}` | Price: `{price_str}` | Signals: {s['signal_count']}"
            )

    if digest["curated_items"]:
        lines.append("")
        lines.append("### Today's Top Curated Global Stories")
        for item in digest["curated_items"][:10]:
            title = item["title_zh"] or item["title"]
            ev_note = f" | Event ID: `{item['event_id']}`" if item["event_id"] else ""
            lines.append(f"- [{title}]({item['url']}) — *{item['source']}* (`{item['domain']}`{ev_note})")

    lines.append("")
    return "\n".join(lines)
