"""Empirical Bayes Probability Self-Calibration Engine.

Closes the feedback loop between:
  1) 3-4 day PredictionCheck real-world verification verdicts, and
  2) Zero-look-ahead Yahoo Finance event-driven market direction outcomes
to smoothly calibrate 3D causal branch probabilities without ever overfitting small samples.
"""
from __future__ import annotations

import time
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Event, PredictionCheck, utcnow
from app.services.quant_engine import QuantBacktestRequest, run_quant_backtest

_CALIBRATION_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CALIBRATION_TTL_SECONDS = 300.0
PRIOR_WEIGHT = 12.0  # Empirical Bayes shrinkage prior strength
MIN_ACTIVE_SAMPLES = 5

DOMAIN_GROUP_MAP = {
    "ai": "ai",
    "technology_policy": "ai",
    "macroeconomics": "macro",
    "finance": "macro",
    "geopolitics": "geopolitics",
    "international_politics": "geopolitics",
    "policy_regulation": "geopolitics",
    "energy_climate": "energy_climate",
}

DOMAIN_LABELS = {
    "ai": "AI 与前沿科技",
    "macro": "宏观与金融",
    "geopolitics": "国际与政策",
    "energy_climate": "能源与气候",
}


def _compute_bucket_calibration(
    key: str,
    label: str,
    observations: list[tuple[float, float]],
) -> dict[str, Any]:
    """Compute Empirical Bayes shrinkage multiplier for a list of (predicted_prob_0_1, outcome_0_1) pairs."""
    n = len(observations)
    if n == 0:
        return {
            "key": key,
            "label": label,
            "sample_count": 0,
            "raw_avg_predicted_pct": None,
            "empirical_hit_rate_pct": None,
            "calibration_gap_pct": None,
            "multiplier": 1.0,
            "status": "collecting",
            "verdict_zh": "样本积累中（满 5 条真实检验自动开启校准）",
        }

    avg_pred = sum(p for p, _ in observations) / n
    actual_rate = sum(y for _, y in observations) / n
    gap_pct = round((actual_rate - avg_pred) * 100.0, 1)

    if n < MIN_ACTIVE_SAMPLES or avg_pred <= 0.05:
        multiplier = 1.0
        status = "collecting"
        verdict = f"已收集 {n}/{MIN_ACTIVE_SAMPLES} 条真实检验，满 {MIN_ACTIVE_SAMPLES} 条后自动校准"
    else:
        raw_ratio = actual_rate / avg_pred
        shrunk = (PRIOR_WEIGHT * 1.0 + n * raw_ratio) / (PRIOR_WEIGHT + n)
        multiplier = round(max(0.78, min(1.15, shrunk)), 3)
        status = "active"
        if multiplier <= 0.97:
            verdict = f"历史偏乐观（偏差 {gap_pct:+.1f}%），自动平滑下调至 ×{multiplier:.2f}"
        elif multiplier >= 1.03:
            verdict = f"历史偏保守（偏差 {gap_pct:+.1f}%），自动平滑上调至 ×{multiplier:.2f}"
        else:
            verdict = f"概率与真实命中率基本对齐（偏差 {gap_pct:+.1f}%），保持 ×{multiplier:.2f}"

    return {
        "key": key,
        "label": label,
        "sample_count": n,
        "raw_avg_predicted_pct": round(avg_pred * 100.0, 1),
        "empirical_hit_rate_pct": round(actual_rate * 100.0, 1),
        "calibration_gap_pct": gap_pct,
        "multiplier": multiplier,
        "status": status,
        "verdict_zh": verdict,
    }


def build_calibration_profile(
    db: Session,
    settings: Settings | None = None,
    *,
    include_market: bool = True,
    client: httpx.Client | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Compute live Empirical Bayes calibration multipliers from verified checks + evaluated market trades."""
    cache_key = f"cal:{'mkt' if include_market else 'db'}"
    now_mono = time.monotonic()
    if use_cache and client is None and cache_key in _CALIBRATION_CACHE:
        ts, cached = _CALIBRATION_CACHE[cache_key]
        if now_mono - ts < _CALIBRATION_TTL_SECONDS:
            return dict(cached)

    # 1. Explicit 3-4 day PredictionCheck verdicts (highest ground-truth priority)
    decided_rows = list(
        db.execute(
            select(PredictionCheck, Event.domain)
            .join(Event, Event.id == PredictionCheck.event_id)
            .where(
                Event.is_demo.is_(False),
                PredictionCheck.status.in_(("verified_hit", "verified_partial", "verified_miss")),
            )
            .order_by(PredictionCheck.created_at.desc())
            .limit(200)
        ).all()
    )

    observations: list[dict[str, Any]] = []
    seen_check_ids: set[str] = set()

    for rec, ev_domain in decided_rows:
        score = 1.0 if rec.status == "verified_hit" else (0.5 if rec.status == "verified_partial" else 0.0)
        dom_group = DOMAIN_GROUP_MAP.get(ev_domain or "ai", "ai")
        observations.append(
            {
                "source": "prediction_check",
                "domain": dom_group,
                "depth_layer": max(1, min(3, int(rec.depth_layer or 1))),
                "pred": max(0.05, min(0.92, float(rec.predicted_probability or 60) / 100.0)),
                "outcome": score,
            }
        )
        seen_check_ids.add(str(rec.id))

    # 2. Real Yahoo Finance market-settled/open event trades (adds objective price-action feedback!)
    market_obs_count = 0
    if include_market:
        try:
            bt = run_quant_backtest(
                db,
                QuantBacktestRequest(
                    days=180,
                    domain="all",
                    min_probability=0,
                    max_depth=3,
                    holding_days=3,
                    allow_short=True,
                    fee_bps=10.0,
                ),
                settings,
                client=client,
            )
            for tr in bt["trades"]:
                if tr["status"] not in ("settled", "open") or tr["net_return_pct"] is None:
                    continue
                if tr["check_id"] in seen_check_ids:
                    continue
                outcome = 1.0 if tr["net_return_pct"] > 0 else 0.0
                dom_group = DOMAIN_GROUP_MAP.get(tr["domain"] or "ai", "ai")
                observations.append(
                    {
                        "source": "market_backtest",
                        "domain": dom_group,
                        "depth_layer": max(1, min(3, int(tr["depth_layer"] or 1))),
                        "pred": max(0.05, min(0.92, float(tr["predicted_probability"] or 60) / 100.0)),
                        "outcome": outcome,
                    }
                )
                market_obs_count += 1
        except Exception:
            pass

    all_pairs = [(o["pred"], o["outcome"]) for o in observations]
    overall = _compute_bucket_calibration("global", "全局综合校准", all_pairs)

    by_domain: list[dict[str, Any]] = []
    for dom_key, dom_label in DOMAIN_LABELS.items():
        dom_pairs = [(o["pred"], o["outcome"]) for o in observations if o["domain"] == dom_key]
        by_domain.append(_compute_bucket_calibration(dom_key, dom_label, dom_pairs))

    by_depth: list[dict[str, Any]] = []
    for depth_idx, depth_label in ((1, "第 1 层 · 直接影响"), (2, "第 2 层 · 二级传导"), (3, "第 3 层 · 远期外溢")):
        dep_pairs = [(o["pred"], o["outcome"]) for o in observations if o["depth_layer"] == depth_idx]
        by_depth.append(_compute_bucket_calibration(f"L{depth_idx}", depth_label, dep_pairs))

    profile = {
        "as_of": utcnow().isoformat(),
        "prior_weight": int(PRIOR_WEIGHT),
        "min_active_samples": MIN_ACTIVE_SAMPLES,
        "sources_breakdown": {
            "prediction_checks": len(decided_rows),
            "market_trades": market_obs_count,
            "total_observations": len(observations),
        },
        "overall": overall,
        "by_domain": by_domain,
        "by_depth": by_depth,
    }
    if use_cache and client is None:
        _CALIBRATION_CACHE[cache_key] = (now_mono, profile)
    return profile


def get_domain_calibration_multiplier(
    db: Session,
    domain: str | None = None,
    settings: Settings | None = None,
) -> tuple[float, int]:
    """Fast lookup returning (multiplier, sample_count) for a given domain with fallback to global."""
    profile = build_calibration_profile(db, settings, include_market=True, use_cache=True)
    dom_group = DOMAIN_GROUP_MAP.get(domain or "ai", "ai")
    for entry in profile["by_domain"]:
        if entry["key"] == dom_group and entry["status"] == "active":
            return float(entry["multiplier"]), int(entry["sample_count"])
    overall = profile["overall"]
    if overall["status"] == "active":
        return float(overall["multiplier"]), int(overall["sample_count"])
    return 1.0, int(overall["sample_count"])
