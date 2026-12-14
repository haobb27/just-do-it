"""Entity intelligence index and chronological per-entity event/impact + live news timeline."""
from __future__ import annotations

import re
from collections import Counter
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.errors import AppError
from app.models import (
    Entity,
    Event,
    EventChange,
    ImpactDetail,
    ImpactRelation,
    NewsItem,
    Source,
    event_entities,
)
from app.services.market_anchor import ASSET_CATALOG
from app.services.translations import news_translations
from app.world_schemas import DOMAINS

# Key non-ticker global AI labs, central banks & regulatory institutions
_INSTITUTION_CATALOG: list[dict[str, str]] = [
    {"slug": "openai", "name": "OpenAI", "entity_type": "company", "domain": "ai", "pattern": r"(?i)\b(?:openai|chatgpt|gpt-4|gpt-5|gpt-6|sora|codex)\b"},
    {"slug": "anthropic", "name": "Anthropic", "entity_type": "company", "domain": "ai", "pattern": r"(?i)\b(?:anthropic|claude)\b"},
    {"slug": "deepseek", "name": "DeepSeek", "entity_type": "company", "domain": "ai", "pattern": r"(?i)\bdeepseek\b|深度求索"},
    {"slug": "xai", "name": "xAI", "entity_type": "company", "domain": "ai", "pattern": r"(?i)\b(?:xai|grok)\b"},
    {"slug": "huggingface", "name": "Hugging Face", "entity_type": "company", "domain": "ai", "pattern": r"(?i)\bhugging ?face\b"},
    {"slug": "deepmind", "name": "Google DeepMind", "entity_type": "organization", "domain": "ai", "pattern": r"(?i)\b(?:deepmind|alphafold|gemini)\b"},
    {"slug": "aws", "name": "Amazon AWS", "entity_type": "company", "domain": "ai", "pattern": r"(?i)\b(?:aws|amazon web services|bedrock|sagemaker)\b"},
    {"slug": "spacex", "name": "SpaceX", "entity_type": "company", "domain": "ai", "pattern": r"(?i)\b(?:spacex|starlink)\b"},
    {"slug": "bytedance", "name": "字节跳动 ByteDance", "entity_type": "company", "domain": "ai", "pattern": r"(?i)\b(?:bytedance|tiktok|doubao)\b|字节跳动|豆包"},
    {"slug": "huawei", "name": "华为 Huawei", "entity_type": "company", "domain": "ai", "pattern": r"(?i)\b(?:huawei|ascend|harmonyos)\b|华为|昇腾"},
    {"slug": "fed", "name": "美联储 Federal Reserve", "entity_type": "organization", "domain": "macroeconomics", "pattern": r"(?i)\b(?:federal reserve|fomc|powell|fed rate)\b|美联储"},
    {"slug": "ecb", "name": "欧洲央行 ECB", "entity_type": "organization", "domain": "macroeconomics", "pattern": r"(?i)\b(?:european central bank|ecb|lagarde)\b|欧洲央行"},
    {"slug": "bis", "name": "国际清算银行 BIS", "entity_type": "organization", "domain": "finance", "pattern": r"(?i)\b(?:bank for international settlements|basel)\b|国际清算银行|巴塞尔"},
    {"slug": "sec", "name": "美国证监会 SEC", "entity_type": "organization", "domain": "policy_regulation", "pattern": r"(?i)\b(?:sec\b|securities and exchange commission)\b|美国证监会"},
    {"slug": "eu_reg", "name": "欧盟监管机构 EU", "entity_type": "organization", "domain": "policy_regulation", "pattern": r"(?i)\b(?:european union|european commission|eu ai act|gdpr|dma)\b|欧盟"},
    {"slug": "uk_gov", "name": "英国政府 GOV.UK", "entity_type": "organization", "domain": "policy_regulation", "pattern": r"(?i)\b(?:gov\.uk|dsit|uk government|downing street)\b|英国政府"},
    {"slug": "un", "name": "联合国 UN", "entity_type": "organization", "domain": "geopolitics", "pattern": r"(?i)\b(?:united nations|un security council|unicef|who\b)\b|联合国"},
]


def _build_catalog_entries() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()
    for inst in _INSTITUTION_CATALOG:
        entries.append({
            **inst,
            "regex": re.compile(inst["pattern"]),
        })
        seen_slugs.add(inst["slug"])

    for asset in ASSET_CATALOG:
        # Skip broad ETFs/indices/commodities so Entities focuses on real companies & institutions
        market = asset.get("market", "")
        tk = asset["ticker"]
        if tk in {"QQQ", "SPY", "SMH", "SOXX", "IGV", "KWEB", "ASHR", "FXI", "HSTECH.HK", "TLT", "UUP", "GLD", "SLV", "USO", "UNG", "COPX", "ICLN", "XLE", "XBI", "ITA", "BTC-USD", "ETH-USD"}:
            continue
        slug = re.sub(r"[^a-z0-9]+", "_", tk.lower()).strip("_")
        if not slug or slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        dom = "ai" if market in {"us_tech", "china_hk"} else ("energy_climate" if market == "energy_geo" else "finance")
        entries.append({
            "slug": slug,
            "name": f"{asset['name_zh']} ({tk})",
            "short_name": asset["name_zh"],
            "ticker": tk,
            "entity_type": "company",
            "domain": dom,
            "regex": re.compile(asset["pattern"]),
        })
    return entries


_CATALOG_ENTRIES: list[dict[str, Any]] = _build_catalog_entries()
_CATALOG_BY_SLUG: dict[str, dict[str, Any]] = {e["slug"]: e for e in _CATALOG_ENTRIES}


def _norm_key(name: str) -> str:
    base = re.sub(r"\([^)]*\)", "", name or "")
    return re.sub(r"[\s·\-_]+", "", base).casefold()


def _load_recent_live_news(db: Session, *, limit: int = 500) -> list[NewsItem]:
    ts_col = func.coalesce(NewsItem.published_at, NewsItem.fetched_at)
    return list(
        db.scalars(
            select(NewsItem)
            .join(Source, NewsItem.source_id == Source.id)
            .options(joinedload(NewsItem.source), joinedload(NewsItem.event))
            .where(
                NewsItem.is_demo.is_(False),
                Source.source_kind != "aggregator",
                ~Source.adapter_type.in_(("github_releases", "gdelt_doc")),
                ~Source.name.like("Eurostat%"),
            )
            .order_by(ts_col.desc(), NewsItem.id)
            .limit(limit)
        ).unique().all()
    )


def list_entities(
    db: Session,
    *,
    q: str | None = None,
    entity_type: str | None = None,
    domain: str | None = None,
    include_demo: bool = False,
    limit: int = 80,
    offset: int = 0,
) -> dict:
    event_filter = [Event.domain.in_(DOMAINS)]
    if not include_demo:
        event_filter.append(Event.is_demo.is_(False))
    if domain:
        event_filter.append(Event.domain == domain)

    base = (
        select(
            Entity.id,
            Entity.name,
            Entity.entity_type,
            Entity.domain,
            func.count(func.distinct(Event.id)).label("event_count"),
            func.max(Event.created_at).label("latest_event_at"),
        )
        .join(event_entities, event_entities.c.entity_id == Entity.id)
        .join(Event, Event.id == event_entities.c.event_id)
        .where(*event_filter)
        .group_by(Entity.id)
    )
    rows = db.execute(base).all()

    entity_ids = [row.id for row in rows]
    impact_counts: dict[UUID, int] = {}
    if entity_ids:
        imp_rows = db.execute(
            select(ImpactDetail.target_entity_id, func.count(ImpactDetail.impact_id))
            .join(ImpactRelation, ImpactRelation.id == ImpactDetail.impact_id)
            .join(Event, Event.id == ImpactRelation.event_id)
            .where(ImpactDetail.target_entity_id.in_(entity_ids), *event_filter)
            .group_by(ImpactDetail.target_entity_id)
        ).all()
        impact_counts = {eid: cnt for eid, cnt in imp_rows}

    # Build combined index keyed by normalized name so LLM-extracted entities merge with live news mentions
    merged: dict[str, dict[str, Any]] = {}
    db_patterns: list[tuple[str, re.Pattern[str]]] = []

    for row in rows:
        nk = _norm_key(row.name)
        merged[nk] = {
            "id": str(row.id),
            "name": row.name,
            "entity_type": row.entity_type,
            "domain": row.domain,
            "event_count": int(row.event_count),
            "impact_count": int(impact_counts.get(row.id, 0)),
            "latest_event_at": row.latest_event_at,
            "_news_hits": 0,
        }
        if len(row.name.strip()) >= 3:
            db_patterns.append((nk, re.compile(re.escape(row.name.strip()), re.I)))

    # Enrich with real live news mentions across our curated Company & Institution directory
    news_items = _load_recent_live_news(db, limit=500)
    tr_map = news_translations(db, news_items) if news_items else {}

    for item in news_items:
        tr = tr_map.get(item.id)
        text = " ".join(
            p for p in (
                item.title or "",
                item.summary or "",
                (tr.title_zh if tr and tr.title_zh else ""),
                (tr.summary_zh if tr and tr.summary_zh else ""),
            )
            if p
        )
        if not text:
            continue
        item_ts = item.published_at or item.fetched_at

        matched_keys: set[str] = set()
        for entry in _CATALOG_ENTRIES:
            if entry["regex"].search(text):
                nk = _norm_key(entry["name"])
                # Also merge into existing DB entity matching short_name or ticker
                alt_nk = _norm_key(entry.get("short_name", ""))
                target_nk = nk if nk in merged else (alt_nk if alt_nk and alt_nk in merged else nk)
                if target_nk in matched_keys:
                    continue
                matched_keys.add(target_nk)
                if target_nk in merged:
                    rec = merged[target_nk]
                    rec["_news_hits"] += 1
                    if item_ts and (rec["latest_event_at"] is None or item_ts > rec["latest_event_at"]):
                        rec["latest_event_at"] = item_ts
                else:
                    merged[target_nk] = {
                        "id": f"catalog:{entry['slug']}",
                        "name": entry["name"],
                        "entity_type": entry["entity_type"],
                        "domain": entry["domain"],
                        "event_count": 0,
                        "impact_count": 0,
                        "latest_event_at": item_ts,
                        "_news_hits": 1,
                    }

        for nk, pat in db_patterns:
            if nk in matched_keys:
                continue
            if pat.search(text):
                matched_keys.add(nk)
                rec = merged[nk]
                rec["_news_hits"] += 1
                if item_ts and (rec["latest_event_at"] is None or item_ts > rec["latest_event_at"]):
                    rec["latest_event_at"] = item_ts

    # Finalize counts and apply optional filters
    needle = q.strip().casefold() if q and q.strip() else None
    all_items: list[dict[str, Any]] = []
    for rec in merged.values():
        combined_count = max(rec["event_count"], rec["_news_hits"])
        if combined_count <= 0:
            continue
        if entity_type and rec["entity_type"] != entity_type:
            continue
        if domain and rec["domain"] != domain:
            continue
        if needle and needle not in rec["name"].casefold():
            continue
        ts = rec["latest_event_at"]
        all_items.append({
            "id": rec["id"],
            "name": rec["name"],
            "entity_type": rec["entity_type"],
            "domain": rec["domain"],
            "event_count": combined_count,
            "impact_count": rec["impact_count"],
            "latest_event_at": ts.isoformat() if ts else None,
        })

    all_items.sort(
        key=lambda x: (x["event_count"], x["impact_count"], x["latest_event_at"] or "", x["name"]),
        reverse=True,
    )
    total = len(all_items)
    return {"items": all_items[offset : offset + limit], "total": total, "limit": limit, "offset": offset}


def get_entity_timeline(db: Session, entity_id: UUID | str, *, include_demo: bool = False) -> dict:
    entity_id_str = str(entity_id).strip()
    is_catalog = entity_id_str.startswith("catalog:")

    entity: Entity | None = None
    catalog_entry: dict[str, Any] | None = None
    match_regex: re.Pattern[str] | None = None

    if is_catalog:
        slug = entity_id_str.split(":", 1)[1]
        catalog_entry = _CATALOG_BY_SLUG.get(slug)
        if catalog_entry is None:
            raise AppError("ENTITY_NOT_FOUND", "没有找到该实体档案。", 404)
        match_regex = catalog_entry["regex"]
        ent_name = catalog_entry["name"]
        ent_type = catalog_entry["entity_type"]
        ent_domain = catalog_entry["domain"]
    else:
        try:
            uid = entity_id if isinstance(entity_id, UUID) else UUID(entity_id_str)
        except ValueError as exc:
            raise AppError("ENTITY_NOT_FOUND", "没有找到该实体档案。", 404) from exc
        entity = db.get(Entity, uid)
        if entity is None:
            raise AppError("ENTITY_NOT_FOUND", "没有找到该实体档案。", 404)
        ent_name = entity.name
        ent_type = entity.entity_type
        ent_domain = entity.domain
        # Check if this DB entity corresponds to a richer catalog regex
        nk = _norm_key(entity.name)
        for ce in _CATALOG_ENTRIES:
            if _norm_key(ce["name"]) == nk or (ce.get("short_name") and _norm_key(ce["short_name"]) == nk):
                match_regex = ce["regex"]
                break
        if match_regex is None and len(entity.name.strip()) >= 2:
            match_regex = re.compile(re.escape(entity.name.strip()), re.I)

    events: list[Event] = []
    if entity is not None:
        from_links = select(event_entities.c.event_id).where(event_entities.c.entity_id == entity.id)
        from_impacts = (
            select(ImpactRelation.event_id)
            .join(ImpactDetail, ImpactDetail.impact_id == ImpactRelation.id)
            .where(ImpactDetail.target_entity_id == entity.id)
        )
        conditions = [Event.id.in_(from_links.union(from_impacts)), Event.domain.in_(DOMAINS)]
        if not include_demo:
            conditions.append(Event.is_demo.is_(False))
        events = list(
            db.scalars(
                select(Event)
                .options(joinedload(Event.entities), joinedload(Event.news).joinedload(NewsItem.source))
                .where(*conditions)
            ).unique()
        )

    event_ids = [ev.id for ev in events]
    covered_news_ids: set[UUID] = {ev.news_item_id for ev in events if ev.news_item_id}
    changes_by_event: dict[UUID, list[dict]] = {}
    impacts_by_event: dict[UUID, list[dict]] = {}
    if event_ids and entity is not None:
        for ch in db.scalars(
            select(EventChange).where(EventChange.event_id.in_(event_ids)).order_by(EventChange.created_at)
        ):
            changes_by_event.setdefault(ch.event_id, []).append({
                "id": str(ch.id),
                "description": ch.description,
                "kind": ch.kind,
            })
        for rel, det in db.execute(
            select(ImpactRelation, ImpactDetail)
            .join(ImpactDetail, ImpactDetail.impact_id == ImpactRelation.id)
            .where(ImpactRelation.event_id.in_(event_ids), ImpactDetail.target_entity_id == entity.id)
            .order_by(ImpactRelation.created_at)
        ):
            impacts_by_event.setdefault(rel.event_id, []).append({
                "id": str(rel.id),
                "description": rel.description,
                "direction": rel.direction,
                "kind": rel.kind,
                "reasoning": det.reasoning,
                "uncertainties": det.uncertainties or [],
            })

    co_counts: Counter[tuple[str, str, str]] = Counter()
    timeline: list[dict[str, Any]] = []
    total_impacts = 0

    for ev in events:
        co_entities = []
        for other in ev.entities:
            if entity is None or other.id != entity.id:
                co_counts[(str(other.id), other.name, other.entity_type)] += 1
                co_entities.append({"id": str(other.id), "name": other.name, "entity_type": other.entity_type})
        ev_impacts = impacts_by_event.get(ev.id, [])
        total_impacts += len(ev_impacts)
        ev_date = (ev.news.published_at if ev.news and ev.news.published_at else ev.created_at)
        timeline.append({
            "event_id": str(ev.id),
            "news_id": str(ev.news_item_id) if ev.news_item_id else None,
            "has_analysis": True,
            "date": ev_date.strftime("%Y-%m-%d") if ev_date else None,
            "published_at": ev.news.published_at.isoformat() if ev.news and ev.news.published_at else None,
            "title": ev.title,
            "summary": ev.summary,
            "domain": ev.domain,
            "source_name": ev.news.source.name if ev.news and ev.news.source else None,
            "url": ev.news.url if ev.news else None,
            "changes": changes_by_event.get(ev.id, []),
            "impacts_on_entity": ev_impacts,
            "co_entities": co_entities,
            "_sort_ts": ev_date.isoformat() if ev_date else "",
        })

    # Also pull all matching real live news items so every company/institution has a rich timeline even before LLM analysis!
    if match_regex is not None:
        recent_news = _load_recent_live_news(db, limit=500)
        tr_map = news_translations(db, recent_news) if recent_news else {}
        self_slug = catalog_entry["slug"] if catalog_entry else None

        for item in recent_news:
            if item.id in covered_news_ids:
                continue
            tr = tr_map.get(item.id)
            title_zh = (tr.title_zh if tr and tr.title_zh else "") or ""
            summary_zh = (tr.summary_zh if tr and tr.summary_zh else "") or ""
            combined = " ".join(p for p in (item.title or "", item.summary or "", title_zh, summary_zh) if p)
            if not combined or not match_regex.search(combined):
                continue

            # Detect co-occurring catalog entities for related_entities discovery
            co_entities = []
            for other in _CATALOG_ENTRIES:
                if other["slug"] == self_slug or _norm_key(other["name"]) == _norm_key(ent_name):
                    continue
                if other["regex"].search(combined):
                    oid = f"catalog:{other['slug']}"
                    co_counts[(oid, other["name"], other["entity_type"])] += 1
                    co_entities.append({"id": oid, "name": other["name"], "entity_type": other["entity_type"]})
                    if len(co_entities) >= 6:
                        break

            item_dt = item.published_at or item.fetched_at
            linked_event_id = str(item.event.id) if item.event else f"news:{item.id}"
            timeline.append({
                "event_id": linked_event_id,
                "news_id": str(item.id),
                "has_analysis": item.event is not None,
                "date": item_dt.strftime("%Y-%m-%d") if item_dt else None,
                "published_at": item.published_at.isoformat() if item.published_at else None,
                "title": title_zh or item.title,
                "summary": summary_zh or item.summary or "",
                "domain": item.domain,
                "source_name": item.source.name if item.source else None,
                "url": item.url,
                "changes": [],
                "impacts_on_entity": [],
                "co_entities": co_entities,
                "_sort_ts": item_dt.isoformat() if item_dt else "",
            })

    timeline.sort(key=lambda row: (row.get("_sort_ts") or "", 1 if row.get("has_analysis") else 0), reverse=True)
    for row in timeline:
        row.pop("_sort_ts", None)

    related_entities = [
        {
            "id": eid,
            "name": name,
            "entity_type": etype,
            "shared_events": count,
            "co_occurrences": count,
        }
        for (eid, name, etype), count in co_counts.most_common(12)
    ]

    return {
        "entity": {
            "id": entity_id_str,
            "name": ent_name,
            "entity_type": ent_type,
            "domain": ent_domain,
            "event_count": len(timeline),
            "impact_count": total_impacts,
        },
        "related_entities": related_entities,
        "timeline": timeline[:60],
    }
