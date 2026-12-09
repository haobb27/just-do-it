"""Auto-recording prediction accuracy ledger & 3-4 day self-verification engine."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.config import Settings
from app.errors import AppError
from app.models import (
    Event,
    ImpactDetail,
    ImpactRelation,
    NewsItem,
    PredictionCheck,
    impact_parent_links,
    utcnow,
)
from app.services.historical_context import extract_terms
from app.services.market_anchor import (
    compute_impact_probability,
    fetch_yahoo_quote,
    map_text_to_tickers,
)
from app.services.translations import news_translations

VERIFY_SYSTEM_PROMPT = """You are a strict, honest fact-checker auditing whether a past FutureLens prediction came true 3-4 days later.
Rules:
1. Judge ONLY using the provided `subsequent_news` (published strictly AFTER the prediction) and `market_price_changes`. NEVER invent external facts.
2. Output strictly one JSON object:
   {"status": "verified_hit" | "verified_partial" | "verified_miss" | "inconclusive", "verdict_summary": "<2 concise Chinese sentences citing what actually happened>"}
3. Status definitions:
   - "verified_hit": Subsequent news and/or asset price direction clearly align with the prediction.
   - "verified_partial": Some elements unfolded as predicted, but partial, weaker, or mixed.
   - "verified_miss": Subsequent developments or asset reaction clearly contradicted the prediction.
   - "inconclusive": No clear follow-up news or decisive market move yet — keep tracking for another 3 days.
"""


class VerifyVerdictOutput(BaseModel):
    status: str = Field(pattern="^(verified_hit|verified_partial|verified_miss|inconclusive)$")
    verdict_summary: str = Field(min_length=4, max_length=600)


class RecordCheckRequest(BaseModel):
    event_id: UUID
    impact_id: UUID | None = None
    check_interval_days: int = Field(default=3, ge=1, le=14)


def _impact_depths(impacts: list[ImpactRelation], parents_by_id: dict[UUID, list[UUID]]) -> dict[UUID, int]:
    depths: dict[UUID, int] = {}
    remaining = list(impacts)
    for _ in range(8):
        if not remaining:
            break
        nxt = []
        for imp in remaining:
            parents = parents_by_id.get(imp.id) or []
            if not parents:
                depths[imp.id] = 1
            else:
                known = [depths[pid] for pid in parents if pid in depths]
                if known:
                    depths[imp.id] = min(known) + 1
                else:
                    nxt.append(imp)
        if len(nxt) == len(remaining):
            for imp in nxt:
                depths[imp.id] = 2
            break
        remaining = nxt
    return depths


def record_event_predictions(
    db: Session,
    event: Event,
    settings: Settings | None = None,
    *,
    impact_ids: list[UUID] | None = None,
    check_interval_days: int = 3,
    capture_prices: bool = False,
    max_auto: int = 3,
) -> list[PredictionCheck]:
    """Auto-record an event's predicted branches into the local accuracy verification ledger (idempotent)."""
    if event.is_demo:
        return []
    impacts = list(
        db.scalars(
            select(ImpactRelation)
            .where(ImpactRelation.event_id == event.id)
            .order_by(ImpactRelation.created_at.asc(), ImpactRelation.id)
        ).all()
    )
    if not impacts:
        return []

    imp_ids = [i.id for i in impacts]
    det_rows = list(
        db.scalars(select(ImpactDetail).where(ImpactDetail.impact_id.in_(imp_ids))).all()
    )
    details_by_id = {d.impact_id: d for d in det_rows}
    parents_by_id: dict[UUID, list[UUID]] = {}
    for child_id, parent_id in db.execute(
        select(impact_parent_links.c.impact_id, impact_parent_links.c.parent_id).where(
            impact_parent_links.c.impact_id.in_(imp_ids)
        )
    ):
        parents_by_id.setdefault(child_id, []).append(parent_id)
    depths = _impact_depths(impacts, parents_by_id)

    snap = event.input_snapshot or {}
    source_count = len(snap.get("evidence_sources") or []) or 1

    # Compute parent-to-child decayed probabilities in depth order
    ordered = sorted(impacts, key=lambda i: (depths.get(i.id, 1), i.created_at))
    probs: dict[UUID, int] = {}
    for imp in ordered:
        depth = depths.get(imp.id, 1)
        det = details_by_id.get(imp.id)
        parents = parents_by_id.get(imp.id) or []
        parent_prob = probs.get(parents[0]) if parents else None
        unc_count = len(det.uncertainties) if det and det.uncertainties else 1
        prob, _, _ = compute_impact_probability(
            depth_layer=depth,
            parent_probability=parent_prob,
            kind=imp.kind,
            direction=imp.direction,
            uncertainties_count=unc_count,
            source_count=source_count,
        )
        probs[imp.id] = prob

    chosen = [imp for imp in ordered if impact_ids is None or imp.id in impact_ids]
    if impact_ids is None:
        chosen = chosen[:max_auto]

    existing_by_imp = {
        row.impact_id: row
        for row in db.scalars(select(PredictionCheck).where(PredictionCheck.event_id == event.id)).all()
    }

    created_or_existing: list[PredictionCheck] = []
    base_time = event.created_at or utcnow()
    if base_time.tzinfo is None:
        base_time = base_time.replace(tzinfo=timezone.utc)

    for imp in chosen:
        if imp.id in existing_by_imp:
            created_or_existing.append(existing_by_imp[imp.id])
            continue

        mapped = map_text_to_tickers(event.title, event.summary, imp.target, imp.description, limit=3)
        tickers = [m["ticker"] for m in mapped]
        baseline_prices: dict = {}
        if capture_prices and tickers:
            for tk in tickers[:2]:
                q = fetch_yahoo_quote(tk, settings)
                if q:
                    baseline_prices[tk] = {
                        "price": q["price"],
                        "currency": q["currency"],
                        "name_zh": q["name_zh"],
                        "as_of": utcnow().date().isoformat(),
                    }

        rec = PredictionCheck(
            event_id=event.id,
            impact_id=imp.id,
            event_title=(event.title or "")[:280],
            target=imp.target[:150],
            prediction_text=imp.description,
            direction=imp.direction,
            depth_layer=depths.get(imp.id, 1),
            predicted_probability=probs.get(imp.id, 62),
            mapped_tickers=mapped,
            baseline_prices=baseline_prices,
            latest_prices=baseline_prices,
            check_interval_days=check_interval_days,
            next_check_at=base_time + timedelta(days=check_interval_days),
            check_count=0,
            status="tracking",
            matched_evidence=[],
            created_at=base_time,
        )
        db.add(rec)
        created_or_existing.append(rec)

    db.flush()
    return created_or_existing


def backfill_existing_events(db: Session, settings: Settings | None = None, *, capture_prices: bool = False) -> int:
    """Ensure all existing analyzed live events are auto-registered in prediction_checks."""
    events = list(
        db.scalars(
            select(Event)
            .where(Event.is_demo.is_(False))
            .order_by(Event.created_at.desc())
            .limit(40)
        ).all()
    )
    before = db.scalar(select(func.count()).select_from(PredictionCheck)) or 0
    for ev in events:
        record_event_predictions(db, ev, settings, check_interval_days=3, capture_prices=capture_prices, max_auto=2)
    db.commit()
    after = db.scalar(select(func.count()).select_from(PredictionCheck)) or 0
    return int(after - before)


def _find_subsequent_news(db: Session, rec: PredictionCheck, limit: int = 6) -> list[dict]:
    """Find real news published STRICTLY AFTER rec.created_at matching target/event keywords."""
    terms = extract_terms(rec.target, rec.event_title, rec.prediction_text)
    if not terms:
        return []

    cutoff = rec.created_at
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=timezone.utc)

    ts_col = func.coalesce(NewsItem.published_at, NewsItem.fetched_at)
    candidates = list(
        db.scalars(
            select(NewsItem)
            .options(joinedload(NewsItem.source))
            .where(NewsItem.is_demo.is_(False), ts_col > cutoff)
            .order_by(ts_col.desc())
            .limit(200)
        ).unique().all()
    )
    if not candidates:
        return []

    translations = news_translations(db, candidates)
    scored: list[tuple[int, NewsItem, str]] = []
    for item in candidates:
        tr = translations[item.id]
        title_display = tr.title_zh or item.title
        cand_terms = extract_terms(item.title, item.summary, tr.title_zh or "", tr.summary_zh or "")
        overlap = len(terms & cand_terms)
        target_hit = rec.target.lower() in f"{item.title} {title_display}".lower()
        score = overlap + (3 if target_hit else 0)
        if score >= 2:
            scored.append((score, item, title_display))

    scored.sort(key=lambda x: (x[0], x[1].published_at or x[1].fetched_at or cutoff), reverse=True)
    results = []
    for _, item, title_display in scored[:limit]:
        ts = item.published_at or item.fetched_at
        results.append({
            "news_id": str(item.id),
            "source": item.source.name if item.source else "来源",
            "title": title_display[:140],
            "url": item.official_url or item.url,
            "published_at": ts.isoformat() if ts else None,
        })
    return results


def _call_verify_llm(
    settings: Settings,
    payload: dict,
    *,
    client: httpx.Client | None = None,
) -> VerifyVerdictOutput:
    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    parsed = urlsplit(url)
    if (
        parsed.username
        or parsed.password
        or not parsed.hostname
        or (
            parsed.scheme != "https"
            and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"})
        )
    ):
        raise AppError("LLM_CONFIG_INVALID", "模型 API 地址配置无效。", 503)

    headers = {}
    if settings.llm_api_key.get_secret_value():
        headers["Authorization"] = f"Bearer {settings.llm_api_key.get_secret_value()}"
    body = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": VERIFY_SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        "temperature": 0,
        "max_tokens": min(settings.llm_max_tokens, 2400),
        "response_format": {"type": "json_object"},
    }
    if client is not None:
        resp = client.post(url, headers=headers, json=body)
    else:
        proxy = str(settings.outbound_proxy) if settings.outbound_proxy and settings.llm_provider != "local-llama" else None
        with httpx.Client(
            timeout=httpx.Timeout(min(settings.llm_timeout_seconds, 40.0)),
            follow_redirects=False,
            trust_env=False,
            proxy=proxy,
        ) as http:
            resp = http.post(url, headers=headers, json=body)
    resp.raise_for_status()
    raw = json.loads(resp.content)
    content = raw["choices"][0]["message"]["content"]
    return VerifyVerdictOutput.model_validate_json(content)


def verify_prediction_check(
    db: Session,
    rec: PredictionCheck,
    settings: Settings,
    *,
    fetch_prices: bool = True,
    llm_client: httpx.Client | None = None,
    quote_client: httpx.Client | None = None,
) -> dict:
    """Verify one prediction strictly using post-prediction real news + real market price moves."""
    now = utcnow()
    subsequent = _find_subsequent_news(db, rec, limit=6)

    latest_prices: dict = dict(rec.latest_prices or {})
    if fetch_prices and rec.mapped_tickers:
        for entry in rec.mapped_tickers[:3]:
            tk = entry.get("ticker") if isinstance(entry, dict) else str(entry)
            if not tk:
                continue
            quote = fetch_yahoo_quote(tk, settings, client=quote_client)
            if not quote:
                continue
            base_info = (rec.baseline_prices or {}).get(tk)
            base_price = base_info.get("price") if isinstance(base_info, dict) else None
            since_pct = (
                round(((quote["price"] - base_price) / base_price) * 100.0, 2)
                if base_price and base_price > 0
                else quote["change_5d_pct"]
            )
            latest_prices[tk] = {
                "price": quote["price"],
                "currency": quote["currency"],
                "name_zh": quote["name_zh"],
                "change_1d_pct": quote["change_1d_pct"],
                "change_since_pred_pct": since_pct,
                "as_of": now.date().isoformat(),
            }

    # Honest verification: if zero subsequent news AND zero price moves, do not hallucinate!
    if not subsequent and not latest_prices:
        rec.status = "inconclusive"
        rec.verdict_summary = f"自预测记录以来暂未检索到明确后续新闻或资产行情变化，系统将在 {rec.check_interval_days} 天后自动再次核验。"
    elif settings.llm_configured:
        payload = {
            "prediction": {
                "event_title": rec.event_title,
                "target": rec.target,
                "direction": rec.direction,
                "predicted_probability_pct": rec.predicted_probability,
                "prediction_text": rec.prediction_text,
                "recorded_at": rec.created_at.isoformat() if rec.created_at else None,
            },
            "subsequent_news": subsequent,
            "market_price_changes": latest_prices,
        }
        try:
            verdict = _call_verify_llm(settings, payload, client=llm_client)
            rec.status = verdict.status
            rec.verdict_summary = verdict.verdict_summary
        except Exception:
            rec.status = "inconclusive"
            rec.verdict_summary = f"已搜集到 {len(subsequent)} 条后续报道与最新行情，本次模型核验暂未完成，将在 {rec.check_interval_days} 天后重试。"
    else:
        # Deterministic price-only fallback when LLM is not configured
        deltas = [
            v.get("change_since_pred_pct")
            for v in latest_prices.values()
            if isinstance(v, dict) and isinstance(v.get("change_since_pred_pct"), (int, float))
        ]
        if deltas:
            avg_d = round(sum(deltas) / len(deltas), 2)
            if rec.direction == "positive" and avg_d >= 1.5:
                rec.status = "verified_hit"
                rec.verdict_summary = f"关联标的同期平均上涨 {avg_d:+.2f}%，市场走势与利好预测方向一致。"
            elif rec.direction == "negative" and avg_d <= -1.5:
                rec.status = "verified_hit"
                rec.verdict_summary = f"关联标的同期平均下跌 {avg_d:+.2f}%，市场走势与承压预测方向一致。"
            elif abs(avg_d) >= 2.0 and rec.direction in ("positive", "negative"):
                rec.status = "verified_miss"
                rec.verdict_summary = f"关联标的同期平均变动 {avg_d:+.2f}%，与原预测方向偏离。"
            else:
                rec.status = "inconclusive"
                rec.verdict_summary = f"关联标的变动 {avg_d:+.2f}% 且暂未配置模型综合研判后续报道，{rec.check_interval_days} 天后再复查。"
        else:
            rec.status = "inconclusive"
            rec.verdict_summary = f"已检索到 {len(subsequent)} 条后续报道，配置模型后可自动给出语义准确度判定。"

    rec.latest_prices = latest_prices
    rec.matched_evidence = subsequent
    rec.last_checked_at = now
    rec.check_count = (rec.check_count or 0) + 1
    # Keep re-verifying every 3-4 days while still tracking/inconclusive (up to 4 check cycles)
    rec.next_check_at = now + timedelta(days=rec.check_interval_days)
    db.commit()
    return serialize_prediction_check(rec, now)


def run_due_prediction_checks(db: Session, settings: Settings, *, limit: int = 6) -> dict:
    """Automatically verify predictions whose 3-4 day check window has arrived."""
    now = utcnow()
    due_rows = list(
        db.scalars(
            select(PredictionCheck)
            .where(
                PredictionCheck.status.in_(("tracking", "inconclusive")),
                PredictionCheck.next_check_at <= now,
                PredictionCheck.check_count < 4,
            )
            .order_by(PredictionCheck.next_check_at.asc())
            .limit(limit)
        ).all()
    )
    checked = 0
    for rec in due_rows:
        try:
            verify_prediction_check(db, rec, settings, fetch_prices=True)
            checked += 1
        except Exception:
            continue
    return {"due_found": len(due_rows), "checked": checked}


def run_batch_prediction_verification(
    db: Session,
    settings: Settings,
    *,
    limit: int = 5,
    include_undue: bool = True,
    llm_client: httpx.Client | None = None,
    quote_client: httpx.Client | None = None,
) -> dict:
    """User-triggered BYOK batch verification for pending/inconclusive predictions (oldest first)."""
    now = utcnow()
    query = select(PredictionCheck).where(PredictionCheck.status.in_(("tracking", "inconclusive")))
    if not include_undue:
        query = query.where(PredictionCheck.next_check_at <= now)
    candidates = list(
        db.scalars(
            query.order_by(PredictionCheck.check_count.asc(), PredictionCheck.created_at.asc()).limit(limit)
        ).all()
    )
    results = []
    for rec in candidates:
        try:
            item = verify_prediction_check(
                db,
                rec,
                settings,
                fetch_prices=True,
                llm_client=llm_client,
                quote_client=quote_client,
            )
            results.append(item)
        except Exception:
            continue
    decided = sum(1 for r in results if r["status"] in ("verified_hit", "verified_partial", "verified_miss"))
    return {
        "attempted": len(candidates),
        "verified": len(results),
        "decided": decided,
        "items": results,
    }


def collect_evolution_lessons(db: Session, *, domain: str | None = None, limit: int = 6) -> dict:
    """Extract verified historical lessons from PredictionCheck verdicts & ForecastRetrospective for prompt feedback."""
    from app.models import ForecastRetrospective

    lessons: list[dict] = []

    # 1. Verified PredictionCheck verdicts (prioritize misses & partial hits so model corrects blind spots)
    rows = list(
        db.execute(
            select(PredictionCheck, Event.domain)
            .join(Event, Event.id == PredictionCheck.event_id)
            .where(
                Event.is_demo.is_(False),
                PredictionCheck.status.in_(("verified_miss", "verified_partial", "verified_hit")),
                PredictionCheck.verdict_summary.is_not(None),
            )
            .order_by(PredictionCheck.last_checked_at.desc().nullslast(), PredictionCheck.created_at.desc())
            .limit(40)
        ).all()
    )
    # Prioritize misses/partials first, and same-domain matches first
    priority_map = {"verified_miss": 0, "verified_partial": 1, "verified_hit": 2}
    rows.sort(
        key=lambda pair: (
            0 if (domain and pair[1] == domain) else 1,
            priority_map.get(pair[0].status, 3),
        )
    )
    for rec, ev_dom in rows:
        if len(lessons) >= limit:
            break
        tag = "偏差警示" if rec.status == "verified_miss" else ("部分兑现" if rec.status == "verified_partial" else "有效规律")
        lessons.append(
            {
                "id": str(rec.id),
                "source": "auto_verify",
                "tag": tag,
                "status": rec.status,
                "domain": ev_dom or "ai",
                "target": rec.target,
                "rule": f"【{tag} · {rec.target}】原判({rec.predicted_probability}%)：{rec.verdict_summary}",
                "updated_at": (rec.last_checked_at or rec.created_at).isoformat() if (rec.last_checked_at or rec.created_at) else None,
            }
        )

    # 2. Explicit manual retrospectives if available
    if len(lessons) < limit:
        retros = list(
            db.scalars(
                select(ForecastRetrospective).order_by(ForecastRetrospective.created_at.desc()).limit(limit - len(lessons))
            ).all()
        )
        for ret in retros:
            if not (ret.lesson_learned or "").strip():
                continue
            lessons.append(
                {
                    "id": str(ret.id),
                    "source": "retrospective",
                    "tag": "人工复盘",
                    "status": ret.error_category,
                    "domain": "all",
                    "target": ret.error_category,
                    "rule": f"【人工复盘】{ret.lesson_learned.strip()}",
                    "updated_at": ret.created_at.isoformat() if ret.created_at else None,
                }
            )

    return {
        "total": len(lessons),
        "lessons": lessons,
        "prompt_rules": [item["rule"] for item in lessons[:5]],
    }


def serialize_prediction_check(rec: PredictionCheck, now: datetime | None = None) -> dict:
    cur = now or utcnow()
    nxt = rec.next_check_at
    if nxt and nxt.tzinfo is None:
        nxt = nxt.replace(tzinfo=timezone.utc)
    days_left = max(0, int((nxt - cur).total_seconds() // 86400)) if nxt else 0
    is_due = bool(nxt and nxt <= cur and rec.status in ("tracking", "inconclusive"))
    return {
        "id": str(rec.id),
        "event_id": str(rec.event_id),
        "impact_id": str(rec.impact_id) if rec.impact_id else None,
        "event_title": rec.event_title,
        "target": rec.target,
        "prediction_text": rec.prediction_text,
        "direction": rec.direction,
        "depth_layer": rec.depth_layer,
        "predicted_probability": rec.predicted_probability,
        "mapped_tickers": rec.mapped_tickers or [],
        "baseline_prices": rec.baseline_prices or {},
        "latest_prices": rec.latest_prices or {},
        "check_interval_days": rec.check_interval_days,
        "next_check_at": rec.next_check_at.isoformat() if rec.next_check_at else None,
        "last_checked_at": rec.last_checked_at.isoformat() if rec.last_checked_at else None,
        "check_count": rec.check_count,
        "status": rec.status,
        "verdict_summary": rec.verdict_summary,
        "matched_evidence": rec.matched_evidence or [],
        "days_until_check": days_left,
        "is_due": is_due,
        "created_at": rec.created_at.isoformat() if rec.created_at else None,
    }


def list_prediction_checks(db: Session, *, status: str | None = None, limit: int = 60) -> dict:
    now = utcnow()
    all_rows = list(
        db.scalars(select(PredictionCheck).order_by(PredictionCheck.created_at.desc()).limit(200)).all()
    )
    hit = sum(1 for r in all_rows if r.status == "verified_hit")
    partial = sum(1 for r in all_rows if r.status == "verified_partial")
    miss = sum(1 for r in all_rows if r.status == "verified_miss")
    inconclusive = sum(1 for r in all_rows if r.status == "inconclusive")
    tracking = sum(1 for r in all_rows if r.status == "tracking")
    decided = hit + partial + miss
    accuracy_pct = round(((hit + 0.5 * partial) / decided) * 100.0, 1) if decided > 0 else None
    avg_prob = round(sum(r.predicted_probability for r in all_rows) / len(all_rows), 1) if all_rows else None
    due_now = sum(
        1
        for r in all_rows
        if r.status in ("tracking", "inconclusive")
        and r.next_check_at
        and (r.next_check_at if r.next_check_at.tzinfo else r.next_check_at.replace(tzinfo=timezone.utc)) <= now
    )

    filtered = [r for r in all_rows if not status or status == "all" or r.status == status][:limit]
    return {
        "summary": {
            "total": len(all_rows),
            "tracking": tracking,
            "verified_total": decided,
            "hit_count": hit,
            "partial_count": partial,
            "miss_count": miss,
            "inconclusive_count": inconclusive,
            "due_now_count": due_now,
            "accuracy_pct": accuracy_pct,
            "avg_predicted_probability": avg_prob,
        },
        "items": [serialize_prediction_check(r, now) for r in filtered],
    }
