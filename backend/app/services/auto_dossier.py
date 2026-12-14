"""Automatic multi-source event dossier clustering and paginated dossier listing."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.dossier_models import DossierArticle, EventDossier, NewsMatch
from app.models import Event, NewsItem, utcnow
from app.provenance_models import NewsDuplicate, NewsMaterialVersion
from app.services.dossier_audit import make_action, visible_member, visible_members
from app.services.dossiers import CONTENTION_LOCK, ORIGINAL_ROLES, article_row, basic_role, make_dossier
from app.services.historical_context import extract_terms
from app.services.news_matching import Article, host, load_articles
from app.services.provenance import canonical_url, material_from_item, observe_material
from app.services.translations import news_translations

DISTINCTIVE_TOKEN = re.compile(r"\b(?:[a-z]{2,}-\d+(?:\.\d+)*|[a-z]+\d+(?:\.\d+)+)\b", re.I)


def _article_canonical_urls(article: Article) -> set[str]:
    urls = set()
    for raw in (article.url, article.parent, article.news.url, article.news.official_url):
        if raw:
            norm = canonical_url(raw)
            if norm:
                urls.add(norm)
    return urls


def _article_time(article: Article):
    return article.news.published_at or article.news.fetched_at


def _pair_cluster_signal(left: Article, right: Article, known_pairs: set[tuple[UUID, UUID]]) -> tuple[bool, str | None]:
    """Decide whether two articles from different sources belong to the same event dossier."""
    if left.news.source_id == right.news.source_id:
        return False, None

    pair_key = (left.news.id, right.news.id) if left.news.id < right.news.id else (right.news.id, left.news.id)
    if pair_key in known_pairs:
        return True, "known_duplicate_or_match"

    # 1. Exact canonical URL or official_url match (e.g., AIHOT official_url == OpenAI RSS url)
    left_urls = _article_canonical_urls(left)
    right_urls = _article_canonical_urls(right)
    if left_urls & right_urls:
        return True, "same_canonical_url"

    # 2. Temporal window check (must be within 7 days for lexical/entity clustering)
    ta, tb = _article_time(left), _article_time(right)
    if ta and tb:
        gap_days = abs((ta - tb).total_seconds()) / 86400.0
        if gap_days > 7.0:
            return False, None
    else:
        gap_days = 0.0

    lt = extract_terms(left.snapshot["title"])
    rt = extract_terms(right.snapshot["title"])
    if not lt or not rt:
        return False, None

    title_shared = lt & rt
    title_union = lt | rt
    jaccard = len(title_shared) / max(1, len(title_union))

    if len(title_shared) >= 3 and jaccard >= 0.40:
        return True, "high_title_overlap"

    lb = extract_terms(left.snapshot["title"], left.snapshot["summary"])
    rb = extract_terms(right.snapshot["title"], right.snapshot["summary"])
    all_shared = lb & rb

    if gap_days <= 5.0 and len(title_shared) >= 2 and len(all_shared) >= 4:
        return True, "cross_source_topic_overlap"

    # Distinctive versioned/product tokens (e.g. gpt-6, claude-4, deepseek-v3) in BOTH titles + another shared title term
    ld = {m.group(0).lower() for m in DISTINCTIVE_TOKEN.finditer(left.snapshot["title"])}
    rd = {m.group(0).lower() for m in DISTINCTIVE_TOKEN.finditer(right.snapshot["title"])}
    if gap_days <= 5.0 and (ld & rd) and len(title_shared) >= 2:
        return True, "distinctive_product_overlap"

    return False, None


def _pick_anchor(articles: list[Article]) -> Article:
    def rank(a: Article):
        is_direct_official = 0 if a.snapshot["direct"] else 1
        has_event = 0 if (a.news.event is not None and not a.news.event.is_demo) else 1
        has_zh = 0 if any("\u4e00" <= ch <= "\u9fff" for ch in (a.snapshot["title"] or "")) else 1
        summary_neg = -len(a.snapshot.get("summary") or "")
        ts = _article_time(a)
        return (is_direct_official, has_event, has_zh, summary_neg, ts, str(a.news.id))

    return min(articles, key=rank)


def _assign_role(article: Article, official_urls: dict[str, str]) -> tuple[str, str | None]:
    role, origin = basic_role(article)
    if role != "unverified":
        return role, origin
    kind = article.snapshot["kind"]
    src_host = article.snapshot["source_host"] or host(article.snapshot["url"]) or None
    # Check if this article's canonical/official URL points directly to an official member in the same cluster
    for u in _article_canonical_urls(article):
        if u in official_urls:
            return "official_reprint", official_urls[u]
    if kind in {"media", "publisher"} and src_host:
        return "independent_media", src_host
    if kind in {"aggregator", "index", "repost"}:
        return "media_reprint", src_host or article.snapshot["source"]
    return role, origin


def auto_cluster_dossiers(
    db: Session,
    *,
    days: int = 14,
    domain: str | None = None,
    min_cluster_size: int = 2,
    limit: int = 400,
    dry_run: bool = False,
) -> dict:
    """Automatically cluster multi-source recent news items into EventDossiers."""
    if not dry_run:
        db.execute(CONTENTION_LOCK)

    cutoff = utcnow() - timedelta(days=days)
    query = (
        select(NewsItem)
        .options(joinedload(NewsItem.source), joinedload(NewsItem.event))
        .where(
            NewsItem.is_demo.is_(False),
            func.coalesce(NewsItem.published_at, NewsItem.fetched_at) >= cutoff,
        )
        .order_by(func.coalesce(NewsItem.published_at, NewsItem.fetched_at).desc(), NewsItem.id)
        .limit(limit)
    )
    if domain:
        query = query.where(NewsItem.domain == domain)
    news_rows = list(db.scalars(query).unique().all())
    if len(news_rows) < min_cluster_size:
        return {
            "scanned": len(news_rows),
            "clusters_found": 0,
            "dossiers_created": 0,
            "dossiers_updated": 0,
            "articles_linked": 0,
            "dry_run": dry_run,
            "dossiers": [],
        }

    news_ids = [n.id for n in news_rows]
    articles = load_articles(db, news_ids)

    # Preload known duplicate/match links among scanned articles
    known_pairs: set[tuple[UUID, UUID]] = set()
    for dup in db.scalars(
        select(NewsDuplicate).where(NewsDuplicate.left_id.in_(news_ids), NewsDuplicate.right_id.in_(news_ids))
    ):
        known_pairs.add((dup.left_id, dup.right_id) if dup.left_id < dup.right_id else (dup.right_id, dup.left_id))
    for m in db.scalars(
        select(NewsMatch).where(
            NewsMatch.left_id.in_(news_ids),
            NewsMatch.right_id.in_(news_ids),
            NewsMatch.status == "confirmed",
            NewsMatch.relation.in_(("same_event", "reprint")),
        )
    ):
        known_pairs.add((m.left_id, m.right_id) if m.left_id < m.right_id else (m.right_id, m.left_id))

    # Union-Find clustering
    uf_parent: dict[UUID, UUID] = {a.news.id: a.news.id for a in articles}
    pair_reasons: dict[tuple[UUID, UUID], str] = {}

    def find(x: UUID) -> UUID:
        while uf_parent[x] != x:
            uf_parent[x] = uf_parent[uf_parent[x]]
            x = uf_parent[x]
        return x

    def union(a_id: UUID, b_id: UUID) -> None:
        ra, rb = find(a_id), find(b_id)
        if ra != rb:
            uf_parent[rb] = ra

    for i in range(len(articles)):
        left = articles[i]
        for j in range(i + 1, len(articles)):
            right = articles[j]
            matched, reason = _pair_cluster_signal(left, right, known_pairs)
            if matched and reason:
                union(left.news.id, right.news.id)
                key = (left.news.id, right.news.id) if left.news.id < right.news.id else (right.news.id, left.news.id)
                pair_reasons[key] = reason

    groups: dict[UUID, list[Article]] = defaultdict(list)
    for a in articles:
        groups[find(a.news.id)].append(a)

    # Keep only multi-source clusters meeting min_cluster_size
    clusters = [
        group
        for group in groups.values()
        if len(group) >= min_cluster_size and len({a.news.source_id for a in group}) >= 2
    ]
    clusters.sort(key=lambda g: (len(g), max(_article_time(a) for a in g)), reverse=True)

    dossiers_created = 0
    dossiers_updated = 0
    articles_linked = 0
    dossier_summaries = []

    for cluster in clusters:
        cluster_ids = [a.news.id for a in cluster]
        cluster_reasons = sorted(
            {
                reason
                for (lid, rid), reason in pair_reasons.items()
                if lid in cluster_ids and rid in cluster_ids
            }
        )
        anchor = _pick_anchor(cluster)

        if dry_run:
            dossier_summaries.append({
                "dossier_id": None,
                "title": anchor.snapshot["title"],
                "category": anchor.news.domain,
                "source_count": len(cluster),
                "signals": cluster_reasons,
                "sources": [
                    {"news_id": str(a.news.id), "source": a.snapshot["source"], "title": a.snapshot["title"]}
                    for a in cluster
                ],
            })
            continue

        # Ensure every clustered article has a feed NewsMaterialVersion recorded
        needs_reload = False
        now = utcnow()
        for a in cluster:
            if not a.snapshot.get("material_id"):
                observe_material(db, a.news, "feed", material_from_item(a.news), now)
                needs_reload = True
        if needs_reload:
            reloaded = {a.news.id: a for a in load_articles(db, cluster_ids)}
            cluster = [reloaded[nid] for nid in cluster_ids]
            anchor = _pick_anchor(cluster)

        # Check if any member already belongs to an active EventDossier
        existing_links = db.execute(
            select(DossierArticle.dossier_id, DossierArticle.news_id)
            .where(DossierArticle.news_id.in_(cluster_ids), visible_member())
        ).all()

        dossier = None
        if existing_links:
            counts: dict[UUID, int] = defaultdict(int)
            for did, _ in existing_links:
                counts[did] += 1
            target_dossier_id = max(counts.items(), key=lambda kv: kv[1])[0]
            dossier = db.get(EventDossier, target_dossier_id)

        created_new = False
        if dossier is None:
            existing_event = None
            if anchor.news.event is not None and not anchor.news.event.is_demo:
                already_linked = db.scalar(
                    select(EventDossier.id).where(EventDossier.existing_event_id == anchor.news.event.id)
                )
                if already_linked is None:
                    existing_event = anchor.news.event
            dossier = make_dossier(db, anchor, existing_event)
            created_new = True
            dossiers_created += 1

        # Map canonical URLs of official members in cluster so aggregators pointing to them get official_reprint
        official_urls: dict[str, str] = {}
        for a in cluster:
            if a.snapshot["direct"] and a.snapshot["source_host"]:
                for u in _article_canonical_urls(a):
                    official_urls[u] = a.snapshot["source_host"]

        existing_member_ids = {m.news_id for m in visible_members(db, dossier.id)}
        added_ids: list[str] = []
        for a in cluster:
            if a.news.id in existing_member_ids:
                continue
            existing_row = db.get(DossierArticle, (dossier.id, a.news.id))
            role_origin = _assign_role(a, official_urls)
            if existing_row is None:
                db.add(article_row(dossier, a, candidate=None, role_origin=role_origin))
                added_ids.append(str(a.news.id))
                articles_linked += 1
            dossier.first_seen_at = min(dossier.first_seen_at, a.news.fetched_at)

        if added_ids:
            if not created_new:
                dossiers_updated += 1
            if not dossier.entities:
                ent_names = []
                for a in cluster:
                    if a.news.event and not a.news.event.is_demo:
                        for e in a.news.event.entities:
                            if e.name not in ent_names:
                                ent_names.append(e.name)
                if ent_names:
                    dossier.entities = ent_names[:8]
            make_action(
                db,
                "merge",
                f"自动多源事件聚类归档（信号：{', '.join(cluster_reasons) or 'multi_source'}）",
                dossier_id=dossier.id,
                payload={
                    "auto_cluster": True,
                    "signals": cluster_reasons,
                    "added_news_ids": added_ids,
                },
            )

        dossier_summaries.append({
            "dossier_id": str(dossier.id),
            "title": dossier.title,
            "category": dossier.category,
            "created": created_new,
            "added_count": len(added_ids),
            "source_count": len(existing_member_ids) + len(added_ids),
            "signals": cluster_reasons,
        })

    if not dry_run:
        db.commit()

    return {
        "scanned": len(articles),
        "clusters_found": len(clusters),
        "dossiers_created": dossiers_created,
        "dossiers_updated": dossiers_updated,
        "articles_linked": articles_linked,
        "dry_run": dry_run,
        "dossiers": dossier_summaries,
    }


def list_dossiers(
    db: Session,
    *,
    category: str | None = None,
    q: str | None = None,
    min_sources: int = 1,
    has_analysis: bool | None = None,
    limit: int = 30,
    offset: int = 0,
) -> dict:
    """List visible EventDossiers with source counts, page-capture coverage, and analysis status."""
    dossiers = list(
        db.scalars(select(EventDossier).order_by(EventDossier.first_seen_at.desc(), EventDossier.id)).all()
    )
    if not dossiers:
        return {"total": 0, "limit": limit, "offset": offset, "items": []}

    dossier_ids = [d.id for d in dossiers]
    members_by_dossier: dict[UUID, list[DossierArticle]] = defaultdict(list)
    all_news_ids: set[UUID] = set()
    for m in db.scalars(
        select(DossierArticle)
        .where(DossierArticle.dossier_id.in_(dossier_ids), visible_member())
        .order_by(DossierArticle.added_at, DossierArticle.news_id)
    ):
        members_by_dossier[m.dossier_id].append(m)
        all_news_ids.add(m.news_id)

    # Latest multi-source analysis event per dossier
    analysis_events: dict[UUID, Event] = {}
    for ev in db.scalars(
        select(Event)
        .where(Event.analysis_dossier_id.in_(dossier_ids))
        .order_by(Event.created_at.desc(), Event.id)
    ):
        if ev.analysis_dossier_id and ev.analysis_dossier_id not in analysis_events:
            analysis_events[ev.analysis_dossier_id] = ev

    # Observed first-hand page captures per news_id
    observed_pages: set[UUID] = set()
    if all_news_ids:
        for row in db.scalars(
            select(NewsMaterialVersion)
            .where(
                NewsMaterialVersion.news_id.in_(all_news_ids),
                NewsMaterialVersion.capture_kind == "page",
            )
            .order_by(NewsMaterialVersion.sequence.desc())
        ):
            mat = (row.payload or {}).get("material") or {}
            if mat.get("status") == "page_observed" and mat.get("body_excerpt"):
                observed_pages.add(row.news_id)

    # Load cached Chinese translations for dossier anchor/member news so titles reflect translations immediately
    translations_by_news: dict[UUID, object] = {}
    if all_news_ids:
        news_objs = list(
            db.scalars(
                select(NewsItem)
                .options(joinedload(NewsItem.source))
                .where(NewsItem.id.in_(all_news_ids))
            ).unique().all()
        )
        translations_by_news = news_translations(db, news_objs)

    def _has_zh(text: str | None) -> bool:
        return bool(text and any("\u4e00" <= ch <= "\u9fff" for ch in text))

    needle = q.strip().casefold() if q and q.strip() else None
    items = []
    for d in dossiers:
        members = members_by_dossier.get(d.id, [])
        if not members:
            continue
        if len(members) < min_sources:
            continue
        if category and d.category != category:
            continue
        latest_ev = analysis_events.get(d.id)
        effective_event_id = latest_ev.id if latest_ev else d.existing_event_id
        if has_analysis is True and effective_event_id is None:
            continue
        if has_analysis is False and effective_event_id is not None:
            continue

        # Prefer Chinese translation from anchor news (or any translated member) when dossier.title is still English
        display_title = d.title or ""
        display_summary = d.summary_zh
        if not _has_zh(display_title):
            candidate_ids = ([d.anchor_news_id] if d.anchor_news_id else []) + [m.news_id for m in members]
            for cid in candidate_ids:
                tr = translations_by_news.get(cid)
                if tr is not None and getattr(tr, "title_zh", None):
                    display_title = tr.title_zh
                    if not _has_zh(display_summary) and getattr(tr, "summary_zh", None):
                        display_summary = tr.summary_zh
                    break

        if needle:
            haystack = " ".join([d.title or "", display_title, display_summary or "", *(d.entities or [])]).casefold()
            if needle not in haystack:
                continue

        independent_origins = len({m.origin for m in members if m.role in ORIGINAL_ROLES and m.origin})
        captured_count = sum(1 for m in members if m.news_id in observed_pages)
        items.append({
            "id": str(d.id),
            "title": display_title,
            "summary_zh": display_summary,
            "category": d.category,
            "entities": d.entities or [],
            "occurred_at": d.occurred_at.isoformat() if d.occurred_at else None,
            "first_seen_at": d.first_seen_at.isoformat() if d.first_seen_at else None,
            "source_count": len(members),
            "independent_origins": independent_origins,
            "captured_page_count": captured_count,
            "existing_event_id": str(d.existing_event_id) if d.existing_event_id else None,
            "latest_analysis_event_id": str(latest_ev.id) if latest_ev else None,
            "has_analysis": effective_event_id is not None,
            "sources_preview": [
                {
                    "news_id": str(m.news_id),
                    "source": m.snapshot.get("source"),
                    "role": m.role,
                    "origin": m.origin,
                    "url": m.snapshot.get("url"),
                    "published_at": m.snapshot.get("published_at"),
                    "has_page_excerpt": m.news_id in observed_pages,
                }
                for m in members[:6]
            ],
        })

    items.sort(key=lambda row: (row["source_count"], row["first_seen_at"] or ""), reverse=True)
    total = len(items)
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items[offset : offset + limit],
    }
