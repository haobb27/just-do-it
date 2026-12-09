"""Deterministic, transparent high-value curation engine for FutureLens ('精选 · 值得关注')."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.dossier_models import DossierArticle, EventDossier
from app.errors import AppError
from app.models import NewsItem, Source
from app.services.historical_context import dedup_news_cluster
from app.services.translations import news_translations

BEIJING_TZ = timezone(timedelta(hours=8))

CHANNEL_DOMAINS: dict[str, tuple[str, ...]] = {
    "ai": ("ai", "technology_policy"),
    "macro": ("macroeconomics", "finance"),
    "macroeconomics": ("macroeconomics", "finance"),
    "finance": ("finance", "macroeconomics"),
    "geopolitics": ("geopolitics", "international_politics", "policy_regulation"),
    "international_politics": ("geopolitics", "international_politics", "policy_regulation"),
    "policy_regulation": ("geopolitics", "international_politics", "policy_regulation"),
    "energy_climate": ("energy_climate",),
}

DOMAIN_TO_CHANNEL: dict[str, str] = {
    "ai": "ai",
    "technology_policy": "ai",
    "macroeconomics": "macro",
    "finance": "macro",
    "geopolitics": "geopolitics",
    "international_politics": "geopolitics",
    "policy_regulation": "geopolitics",
    "energy_climate": "energy_climate",
}


def resolve_channel_domains(domain: str | None) -> tuple[str, ...] | None:
    if not domain or domain == "all":
        return None
    return CHANNEL_DOMAINS.get(domain, (domain,))


TIER1_OFFICIAL_SOURCES = {
    "OpenAI News",
    "Google AI Blog",
    "Google DeepMind Blog",
    "NVIDIA Blog",
    "GOV.UK AI / DSIT",
    "美国联邦储备委员会 · 新闻稿",
    "欧洲中央银行 · 新闻公告",
    "BIS 国际清算银行",
    "UN News 联合国新闻",
    "Financial Times",
    "BBC World News",
}

FLUFF_RE = re.compile(
    r"(?i)\b(?:fun fact|how to|how [a-z0-9 &.-]{2,32} (?:built|builds|uses|accelerated|modernizes|transforms)|"
    r"tutorial|workshop|webinar|case study|customer story|using [a-z0-9 .-]{2,28} on amazon|"
    r"behind the scenes|meet the|podcast|episode|q&a|interview with|walkthrough|"
    r"step-by-step|best practices|reimagines|uses codex|powered by|coach for small|"
    r"bring dashboards|data lineage)\b|"
    r"(?:有趣的事实|教你|好同事|随产品变化|网络安全教练|两天完成|重新思考其|客户案例|实操指南|教程|"
    r"如何借助|如何构建|使用\s*\S+\s*在\s*Amazon|将仪表板|数据血缘)"
)

POLICY_SAFETY_RE = re.compile(
    r"(?i)\b(?:law|legislat\w*|regulat\w*|policy|ban\w*|block\w*|export|tariff|"
    r"sanction\w*|indict\w*|charged|smuggl\w*|cryptograph\w*|post-quantum|pqc|"
    r"antitrust|copyright|cybersecurity|safety|alignment|govern\w*|"
    r"fed\b|federal reserve|ecb\b|central bank|interest rate|rate cut|inflation|basel|"
    r"treaty|diplomat\w*|border|hormuz|ceasefire|strike|nato|un\b|white house|congress)\b|"
    r"(?:禁令|禁止|立法|法律|监管|管制|出口|关税|指控|转运|安全|密码|后量子|对齐|治理|白皮书|合规|"
    r"美联储|央行|利率|降息|通胀|制裁|外交|霍尔木兹|停火|袭击|白宫|国会|巴塞尔)"
)

LAUNCH_TECH_RE = re.compile(
    r"(?i)\b(?:release\w*|launch\w*|unveil\w*|introduc\w*|announc\w*|breakthrough|"
    r"open[- ]source|open[- ]weight|benchmark|gpt-\d|claude|gemini|deepseek|llama|"
    r"nano banana|chronos|minimax|quantum|world model|agentic|reasoning|embedding|"
    r"chiplet|semiconductor|ev[- ]charg|solar|nuclear|battery|fusion|robotaxi)\b|"
    r"(?:发布|推出|开源|突破|基准|评测|新模型|智能体|量子|世界模型|芯片|架构|嵌入模型|"
    r"半导体|电网|核电|新能源|储能|自动驾驶|化石燃料)"
)

CAPITAL_INFRA_RE = re.compile(
    r"(?i)\b(?:billion|million|funding|raise\w*|acquir\w*|merger|partnership|"
    r"expand\w*|data ?center|grid|gpu|compute|infrastructure|ipo|layoff\w*|nvidia|aws|bedrock|"
    r"oil|gas|energy|market|stock|bitcoin|crypto|bank|recession|gdp|trade|deficit|bond)\b|"
    r"(?:融资|收购|合并|合作|数据中心|电网|算力|基础设施|裁员|上市|英伟达|芯片|集群|"
    r"石油|天然气|能源|股市|比特币|银行|衰退|贸易|债市|经济)"
)


def _age_hours(dt: datetime | None, now: datetime) -> float:
    if dt is None:
        return 120.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(0.0, (now - dt).total_seconds() / 3600.0)


def score_news_item(
    item: NewsItem,
    *,
    title_zh: str | None,
    summary_zh: str | None,
    dossier_source_count: int,
    now: datetime,
) -> tuple[int, str, str]:
    """Return (importance_score 0..99, reason_tag, reason_note)."""
    combined = " ".join(
        part for part in (item.title, item.summary, title_zh or "", summary_zh or "") if part
    )
    src_name = item.source.name if item.source else "来源"
    src_kind = item.source.source_kind if item.source else "media"

    raw = 20
    reasons: list[str] = []
    primary_tag = "重点关注"

    is_fluff = bool(FLUFF_RE.search(combined))
    policy_hit = bool(POLICY_SAFETY_RE.search(combined))
    launch_hit = bool(LAUNCH_TECH_RE.search(combined))
    capital_hit = bool(CAPITAL_INFRA_RE.search(combined))

    has_event = item.event is not None
    if has_event:
        raw += 18
        reasons.append("已梳理未来走向")

    if dossier_source_count >= 2:
        raw += min(26, 12 + dossier_source_count * 2)
        reasons.append(f"{dossier_source_count} 家来源同时报道")
        primary_tag = "多方都在报"

    if src_name in TIER1_OFFICIAL_SOURCES:
        raw += 15
        reasons.append(f"{src_name} 官方一手")
        if primary_tag == "重点关注":
            primary_tag = "官方一手动态"
    elif src_kind == "official" and "AWS" not in src_name:
        raw += 9
        reasons.append(f"{src_name} 官方发布")

    if policy_hit:
        raw += 16
        reasons.append("涉及监管、安全或行业边界变化")
        if primary_tag != "多方都在报":
            primary_tag = "监管与安全动向"
    if launch_hit:
        raw += 13
        reasons.append("涉及重要模型、产品或技术突破")
        if primary_tag in ("重点关注", "官方一手动态"):
            primary_tag = "重磅技术发布"
    if capital_hit:
        raw += 9
        reasons.append("涉及算力、资本或关键合作布局")
        if primary_tag in ("重点关注", "官方一手动态"):
            primary_tag = "算力与产业动向"

    if is_fluff and not has_event:
        raw -= 46

    if len((item.summary or "").strip()) < 35 and not has_event and dossier_source_count < 2:
        raw -= 14

    # Freshness boost
    age_h = _age_hours(item.published_at or item.fetched_at, now)
    if age_h <= 24:
        raw += 9
    elif age_h <= 72:
        raw += 5
    elif age_h <= 168:
        raw += 2

    display_score = max(10, min(97, raw))

    if not reasons:
        reasons.append(f"来自 {src_name} 的近期核心动态")
    reason_note = " · ".join(reasons[:2])
    return display_score, primary_tag, reason_note


def get_curated_feed(
    db: Session,
    *,
    domain: str | None = "all",
    exclude_aggregators: bool = True,
    q: str | None = None,
    target_date: str | None = None,
    limit: int = 14,
    min_score: int = 50,
    max_per_source: int = 3,
) -> dict:
    """Select the highest-value, source-diverse curated news items strictly for one Beijing calendar day."""
    from sqlalchemy import or_

    from app.translation_models import TranslationCache

    now_utc = datetime.now(timezone.utc)
    today_bj = now_utc.astimezone(BEIJING_TZ).date()
    if target_date:
        try:
            chosen_day = date.fromisoformat(target_date)
        except ValueError as exc:
            raise AppError("INVALID_DATE", "日期格式应为 YYYY-MM-DD。", 422) from exc
    else:
        chosen_day = today_bj

    day_start_bj = datetime(chosen_day.year, chosen_day.month, chosen_day.day, tzinfo=BEIJING_TZ)
    day_end_bj = day_start_bj + timedelta(days=1)
    day_start_utc = day_start_bj.astimezone(timezone.utc)
    day_end_utc = day_end_bj.astimezone(timezone.utc)
    selected_date_str = chosen_day.isoformat()
    is_today = chosen_day == today_bj

    base_conditions = [
        NewsItem.is_demo.is_(False),
        ~NewsItem.source.has(Source.adapter_type.in_(("github_releases", "gdelt_doc"))),
        ~NewsItem.source.has(Source.name.like("Eurostat%")),
        or_(NewsItem.event.has(), func.length(NewsItem.summary) >= 25),
    ]
    if exclude_aggregators:
        base_conditions.append(~NewsItem.source.has(Source.source_kind == "aggregator"))

    # Compute live today's counts per global channel for the left navigation rail
    ts_col = func.coalesce(NewsItem.published_at, NewsItem.fetched_at)
    channel_counts: dict[str, int] = {"all": 0, "ai": 0, "macro": 0, "geopolitics": 0, "energy_climate": 0}
    day_domains = db.scalars(
        select(NewsItem.domain).where(*base_conditions, ts_col >= day_start_utc, ts_col < day_end_utc)
    ).all()
    for dom in day_domains:
        channel_counts["all"] += 1
        ch = DOMAIN_TO_CHANNEL.get(dom)
        if ch:
            channel_counts[ch] = channel_counts.get(ch, 0) + 1

    resolved_domains = resolve_channel_domains(domain)
    if resolved_domains:
        base_conditions.append(NewsItem.domain.in_(resolved_domains))

    # Collect recent available Beijing dates (up to 10 days) so users can browse previous daily digests
    recent_ts = db.scalars(
        select(func.coalesce(NewsItem.published_at, NewsItem.fetched_at))
        .where(*base_conditions)
        .order_by(func.coalesce(NewsItem.published_at, NewsItem.fetched_at).desc())
        .limit(400)
    ).all()
    available_set: list[str] = [today_bj.isoformat()]
    for ts in recent_ts:
        if ts is None:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        ds = ts.astimezone(BEIJING_TZ).date().isoformat()
        if ds not in available_set:
            available_set.append(ds)
        if len(available_set) >= 10:
            break
    available_dates = sorted(set(available_set), reverse=True)[:10]

    conditions = [
        *base_conditions,
        ts_col >= day_start_utc,
        ts_col < day_end_utc,
    ]
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        translated_match = (
            select(TranslationCache.news_id)
            .where(
                TranslationCache.news_id == NewsItem.id,
                TranslationCache.status == "translated",
                or_(
                    TranslationCache.content["title_zh"].as_string().ilike(pattern),
                    TranslationCache.content["summary_zh"].as_string().ilike(pattern),
                ),
            )
            .exists()
        )
        conditions.append(or_(NewsItem.title.ilike(pattern), NewsItem.summary.ilike(pattern), translated_match))

    pool = list(
        db.scalars(
            select(NewsItem)
            .options(joinedload(NewsItem.source), joinedload(NewsItem.event))
            .where(*conditions)
            .order_by(ts_col.desc(), NewsItem.id)
            .limit(200)
        ).unique().all()
    )
    if not pool:
        return {
            "selected_date": selected_date_str,
            "is_today": is_today,
            "available_dates": available_dates,
            "channel_counts": channel_counts,
            "total_scanned": 0,
            "total_selected": 0,
            "rows": [],
        }

    # Deduplicate near-identical clusters before scoring
    deduped_clusters = dedup_news_cluster(pool)
    reps = [rep for rep, _ in deduped_clusters]
    related_map = {rep.id: merged for rep, merged in deduped_clusters}
    rep_ids = [r.id for r in reps]

    # Map each news item to its largest multi-source EventDossier count
    dossier_counts: dict[UUID, tuple[UUID, int]] = {}
    dossier_sizes = dict(
        db.execute(
            select(DossierArticle.dossier_id, func.count(DossierArticle.news_id))
            .group_by(DossierArticle.dossier_id)
        ).all()
    )
    for link_news_id, link_dossier_id in db.execute(
        select(DossierArticle.news_id, DossierArticle.dossier_id)
        .join(EventDossier, EventDossier.id == DossierArticle.dossier_id)
        .where(DossierArticle.news_id.in_(rep_ids))
    ):
        cnt = int(dossier_sizes.get(link_dossier_id, 1))
        prev = dossier_counts.get(link_news_id)
        if prev is None or cnt > prev[1]:
            dossier_counts[link_news_id] = (link_dossier_id, cnt)

    translations = news_translations(db, reps)
    now = datetime.now(timezone.utc)

    scored_rows = []
    for item in reps:
        tr = translations[item.id]
        d_info = dossier_counts.get(item.id)
        d_id = str(d_info[0]) if d_info else None
        d_cnt = d_info[1] if d_info else (1 + len(related_map.get(item.id, [])))
        score, tag, note = score_news_item(
            item,
            title_zh=tr.title_zh,
            summary_zh=tr.summary_zh,
            dossier_source_count=d_cnt,
            now=now,
        )
        scored_rows.append((score, item, tr, tag, note, d_id, d_cnt, related_map.get(item.id, [])))

    # Sort primarily by importance score, preferring Tier-1 official source on ties, then recency
    scored_rows.sort(
        key=lambda row: (
            row[0],
            1 if (row[1].source and row[1].source.name in TIER1_OFFICIAL_SOURCES) else 0,
            (row[1].published_at or row[1].fetched_at or datetime.min.replace(tzinfo=timezone.utc)),
        ),
        reverse=True,
    )

    # First pass: deduplicate by dossier_id (1 best representative per multi-source event) + source diversity cap
    selected = []
    seen_dossiers: set[str] = set()
    per_source: dict[str, int] = {}
    overflow = []
    for row in scored_rows:
        score, item, _tr, _tag, _note, d_id = row[0], row[1], row[2], row[3], row[4], row[5]
        if d_id and d_id in seen_dossiers:
            continue
        if score < min_score:
            overflow.append(row)
            continue
        sname = item.source.name if item.source else "other"
        if per_source.get(sname, 0) >= max_per_source:
            overflow.append(row)
            continue
        if d_id:
            seen_dossiers.add(d_id)
        per_source[sname] = per_source.get(sname, 0) + 1
        selected.append(row)
        if len(selected) >= limit:
            break

    # If strict threshold yielded very few items (e.g. narrow search query), backfill moderate items only (never fluff < 38)
    if len(selected) < min(6, limit) and overflow:
        for row in overflow:
            d_id = row[5]
            if d_id and d_id in seen_dossiers:
                continue
            if row[0] < 38:
                break
            if d_id:
                seen_dossiers.add(d_id)
            selected.append(row)
            if len(selected) >= min(limit, 12):
                break

    return {
        "selected_date": selected_date_str,
        "is_today": is_today,
        "available_dates": available_dates,
        "channel_counts": channel_counts,
        "total_scanned": len(reps),
        "total_selected": len(selected),
        "rows": selected,
    }
