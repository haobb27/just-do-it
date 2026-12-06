"""Cross-event M4 forecast overview, due verification queue, and Brier calibration metrics."""
from decimal import Decimal

from sqlalchemy import select

from app.models import Event, Forecast, utcnow
from app.services.forecasts import read_forecast
from app.world_schemas import DOMAINS

CALIBRATION_BINS = [
    ("0%–20%", Decimal("0.0"), Decimal("0.2")),
    ("20%–40%", Decimal("0.2"), Decimal("0.4")),
    ("40%–60%", Decimal("0.4"), Decimal("0.6")),
    ("60%–80%", Decimal("0.6"), Decimal("0.8")),
    ("80%–100%", Decimal("0.8"), Decimal("1.000001")),
]


def _fmt_dec(value: Decimal, places: str = "0.000001") -> str:
    return str(value.quantize(Decimal(places)))


def build_forecast_overview(
    db,
    *,
    include_demo: bool = False,
    domain: str | None = None,
    status_filter: str | None = None,
) -> dict:
    now = utcnow()
    query = (
        select(Forecast, Event)
        .join(Event, Forecast.event_id == Event.id)
        .where(Forecast.definition.is_not(None), Event.domain.in_(DOMAINS))
        .order_by(Forecast.created_at.desc(), Forecast.id)
    )
    if not include_demo:
        query = query.where(Event.is_demo.is_(False))
    if domain:
        query = query.where(Event.domain == domain)

    rows = list(db.execute(query).all())
    summary = {
        "total": 0,
        "draft": 0,
        "open": 0,
        "simulation": 0,
        "awaiting_review": 0,
        "resolved": 0,
        "undeterminable": 0,
        "scored_count": 0,
        "mean_brier_score": None,
        "baseline_50_brier_score": None,
        "occurred_count": 0,
    }
    brier_scores: list[Decimal] = []
    domain_stats: dict[str, dict] = {}
    bins = [
        {"label": label, "low": float(lo), "high": min(float(hi), 1.0), "count": 0, "pred_sum": Decimal("0"), "hit_sum": 0}
        for label, lo, hi in CALIBRATION_BINS
    ]
    due_queue = []
    items = []

    for row, event in rows:
        detail = read_forecast(db, row, now)
        status = detail.status
        latest_ver = detail.versions[-1] if detail.versions else None
        latest_rev = detail.reviews[-1] if detail.reviews else None
        outcome = latest_rev.outcome if latest_rev else None
        is_conditional = detail.definition.scenario is not None

        # Pre-window scored version (latest pre-window version with brier_score)
        scored_ver = next(
            (v for v in reversed(detail.versions) if v.is_pre_window is not False and v.brier_score is not None),
            None,
        )
        brier = Decimal(scored_ver.brier_score) if scored_ver and scored_ver.brier_score is not None else None

        summary["total"] += 1
        if status in {"draft", "pending_review"}:
            summary["draft"] += 1
        elif status in summary:
            summary[status] += 1

        dstat = domain_stats.setdefault(event.domain, {
            "domain": event.domain, "total": 0, "open": 0, "awaiting_review": 0,
            "resolved": 0, "scored_count": 0, "_scores": [],
        })
        dstat["total"] += 1
        if status == "open":
            dstat["open"] += 1
        elif status == "awaiting_review":
            dstat["awaiting_review"] += 1
        elif status == "resolved":
            dstat["resolved"] += 1

        if status == "resolved":
            if outcome == "occurred":
                summary["occurred_count"] += 1
            if brier is not None:
                brier_scores.append(brier)
                dstat["scored_count"] += 1
                dstat["_scores"].append(brier)
                prob_str = scored_ver.estimate.probability if scored_ver else None
                if prob_str is not None and outcome in {"occurred", "not_occurred"}:
                    prob = Decimal(prob_str)
                    for idx, (_, lo, hi) in enumerate(CALIBRATION_BINS):
                        if lo <= prob < hi:
                            bins[idx]["count"] += 1
                            bins[idx]["pred_sum"] += prob
                            bins[idx]["hit_sum"] += 1 if outcome == "occurred" else 0
                            break

        entry = {
            "id": str(detail.id),
            "event_id": str(event.id),
            "event_title": event.title,
            "event_domain": event.domain,
            "is_demo": event.is_demo,
            "question": detail.definition.question,
            "status": status,
            "is_conditional": is_conditional,
            "scenario_name": (detail.definition.scenario or {}).get("scenario_name") if is_conditional else None,
            "scenario_revision": (detail.definition.scenario or {}).get("revision") if is_conditional else None,
            "probability": str(detail.probability) if detail.probability is not None else None,
            "brier_score": str(brier) if brier is not None else None,
            "outcome": outcome,
            "horizon_start": detail.definition.horizon_start.isoformat(),
            "deadline": detail.definition.deadline.isoformat(),
            "source_name": detail.definition.source_name,
            "version_count": len(detail.versions),
            "latest_note": latest_ver.note if latest_ver else None,
        }
        if status == "awaiting_review":
            due_queue.append(entry)
        if not status_filter or status == status_filter or (status_filter == "draft" and status in {"draft", "pending_review"}):
            items.append(entry)

    if brier_scores:
        summary["scored_count"] = len(brier_scores)
        summary["mean_brier_score"] = _fmt_dec(sum(brier_scores) / Decimal(len(brier_scores)))
        summary["baseline_50_brier_score"] = "0.250000"

    by_domain = []
    for d in sorted(domain_stats.values(), key=lambda x: (-x["total"], x["domain"])):
        scores = d.pop("_scores")
        d["mean_brier_score"] = _fmt_dec(sum(scores) / Decimal(len(scores))) if scores else None
        by_domain.append(d)

    calibration_bins = [
        {
            "label": b["label"],
            "low": b["low"],
            "high": b["high"],
            "count": b["count"],
            "avg_predicted": _fmt_dec(b["pred_sum"] / Decimal(b["count"]), "0.0001") if b["count"] else None,
            "observed_rate": _fmt_dec(Decimal(b["hit_sum"]) / Decimal(b["count"]), "0.0001") if b["count"] else None,
        }
        for b in bins
    ]

    due_queue.sort(key=lambda x: x["deadline"])
    return {
        "summary": summary,
        "by_domain": by_domain,
        "calibration_bins": calibration_bins,
        "due_queue": due_queue,
        "items": items,
    }
