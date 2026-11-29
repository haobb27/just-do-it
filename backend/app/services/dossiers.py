"""Transactions for scanning, reviewing, and reading event dossiers."""
import re
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import or_, select, text
from sqlalchemy.dialects.postgresql import insert

from app.dossier_models import DossierArticle, EventDossier, NewsMatch
from app.errors import AppError
from app.models import Evidence, utcnow
from app.services.dossier_audit import (
    action_out,
    actions_for,
    latest_brief,
    make_action,
    set_visibility,
    visible_member,
    visible_members,
)
from app.services.dossier_facts import compare, facts
from app.services.news_matching import discover_pairs, host, load_articles
from app.services.translations import HAN, news_translations

ORIGINAL_ROLES = {"official_original", "independent_media", "independent_research"}
EDITOR_ROLE_KINDS = {"media", "publisher"}
CONTENTION_LOCK = text("SELECT pg_advisory_xact_lock(710027)")


def date_only(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def basic_role(article):
    data = article.snapshot
    origin = data["source_host"] or None
    if data["direct"]:
        return "official_original", origin
    if data["kind"] == "research" and origin == host(data["url"]):
        return "independent_research", origin
    if data["kind"] == "community":
        return "community_discussion", None
    return "unverified", None


def article_row(dossier, article, candidate=None, role_origin=None):
    role, origin = role_origin or basic_role(article)
    snapshot = dict(article.snapshot, facts=list(facts(article.snapshot)))
    return DossierArticle(
        dossier_id=dossier.id, news_id=article.news.id, candidate_id=candidate.id if candidate else None,
        role=role, origin=origin, snapshot=snapshot, added_at=utcnow(),
    )


IDENTIFIER = re.compile(r"(?<![A-Za-z0-9])[A-Z]{3,}(?:-\d+(?:\.\d+)*)?(?![A-Za-z0-9])")


def grounded_zh(text, candidate):
    if HAN.search(text):
        return text
    if candidate and HAN.search(candidate) and set(IDENTIFIER.findall(text)) <= set(IDENTIFIER.findall(candidate)):
        return candidate
    return None


def archive_text(db, news, snapshot):
    translation = news_translations(db, [news])[news.id]
    title, summary = snapshot["title"], snapshot["summary"]
    title_zh = grounded_zh(title, translation.title_zh if title == news.title else None)
    summary_zh = grounded_zh(summary, translation.summary_zh if summary == news.summary else None)
    return title_zh or title, summary_zh


def make_dossier(db, anchor, existing_event=None):
    news = anchor.news
    title, summary = archive_text(db, news, anchor.snapshot)
    world = (existing_event.world or {}) if existing_event else {}
    dossier = EventDossier(
        existing_event_id=existing_event.id if existing_event else None, anchor_news_id=news.id,
        title=title, summary_zh=summary, category=existing_event.domain if existing_event else news.domain,
        entities=[e.name for e in existing_event.entities] if existing_event else [],
        occurred_at=date_only(world.get("occurred_on")), first_seen_at=news.fetched_at,
    )
    db.add(dossier)
    db.flush()
    return dossier


def scan(db, ids=None):
    db.execute(CONTENTION_LOCK)
    articles = load_articles(db, ids)
    if len(articles) > 1500:
        raise AppError("DOSSIER_SCAN_LIMIT", "本次候选扫描上限为 1500 条资讯。", 422)
    saved = {row.existing_event_id for row in db.scalars(select(EventDossier).where(
        EventDossier.existing_event_id.is_not(None),
    ))}
    archived = 0
    for article in articles:
        event = article.news.event
        if event and not event.is_demo and event.id not in saved:
            dossier = make_dossier(db, article, event)
            db.add(article_row(dossier, article))
            saved.add(event.id)
            archived += 1
    counts = {}
    new = 0
    active = set()
    for left, right, (relation, score, signals) in discover_pairs(db, articles):
        active.add((left, right))
        counts[relation] = counts.get(relation, 0) + 1
        command = insert(NewsMatch).values(left_id=left, right_id=right, relation=relation, score=score, signals=signals)
        row = db.scalar(command.on_conflict_do_nothing(constraint="uq_news_matches_pair").returning(NewsMatch.id))
        if row is not None:
            new += 1
        else:
            old = db.scalar(select(NewsMatch).where(NewsMatch.left_id == left, NewsMatch.right_id == right))
            if old.status == "pending":
                if hold := old.signals.get("editorial_hold"):
                    signals = dict(signals, editorial_hold=hold)
                if old.signals != signals:
                    old.relation, old.score, old.signals = relation, score, signals
    scanned_ids = [article.news.id for article in articles]
    retired = 0
    for match in db.scalars(select(NewsMatch).where(NewsMatch.status == "pending",
                           NewsMatch.left_id.in_(scanned_ids), NewsMatch.right_id.in_(scanned_ids))):
        if (match.left_id, match.right_id) not in active and not (match.signals.get("no_longer_matches") or match.signals.get("editorial_hold")):
            match.signals = dict(match.signals, no_longer_matches=True)
            retired += 1
    db.commit()
    return dict(retired=retired, scanned=len(articles), candidates=counts, inserted=new, reused=sum(counts.values()) - new,
                existing_events_indexed=archived)


def match_out(match):
    signals = dict(heading_terms=[], summary_terms=[], publication_gap_days=None, explicit_citation=False)
    signals.update(match.signals)
    return dict(id=str(match.id), relation=match.relation, score=match.score, status=match.status,
                review_note=match.review_note, reviewed_at=match.reviewed_at,
                dossier_id=match.dossier_id, **signals,
                left_id=str(match.left_id), right_id=str(match.right_id))


def article_view(db, news_id):
    dossiers = db.scalars(select(EventDossier).join(DossierArticle).where(DossierArticle.news_id == news_id, visible_member())
                          .order_by(EventDossier.created_at, EventDossier.id)).all()
    matches = db.scalars(select(NewsMatch).where(or_(NewsMatch.left_id == news_id, NewsMatch.right_id == news_id),
                         NewsMatch.signals["no_longer_matches"].as_boolean().is_not(True))
                         .order_by((NewsMatch.status == "pending").desc(), NewsMatch.score.desc(), NewsMatch.id).limit(30)).all()
    ids = {id for match in matches for id in (match.left_id, match.right_id)}
    memberships = db.execute(select(DossierArticle.news_id, EventDossier).join(EventDossier)
                             .where(DossierArticle.news_id.in_(ids), visible_member())).all() if ids else []
    return dict(dossiers=[dict(id=d.id, title=d.title, summary_zh=d.summary_zh, category=d.category,
                               existed=d.existing_event_id is not None) for d in dossiers],
                candidates=[dict(match_out(m), targets=[dict(id=a.id, title=a.title) for a in
                                 {d.id: d for news_id, d in memberships if news_id in (m.left_id, m.right_id)}.values()])
                            for m in matches])


def lineage_root(news_id, parents):
    seen = {news_id}
    while news_id in parents:
        news_id = parents[news_id]
        if news_id in seen:
            return None
        seen.add(news_id)
    return news_id


def detail(db, dossier_id):
    dossier = db.get(EventDossier, dossier_id)
    if dossier is None:
        raise AppError("DOSSIER_NOT_FOUND", "未找到事件档案。", 404)
    articles = visible_members(db, dossier_id)
    if not articles:
        raise AppError("DOSSIER_NOT_FOUND", "档案已撤回。", 404)
    actions = list(db.scalars(actions_for(dossier_id)))
    brief = latest_brief(actions)
    history = db.scalars(select(NewsMatch).where(NewsMatch.dossier_id == dossier.id)
                         .order_by(NewsMatch.reviewed_at, NewsMatch.id)).all()
    parents = {UUID(m.signals["reprint_replica_id"]): UUID(m.signals["reprint_original_id"]) for m in history
               if "reprint_replica_id" in m.signals}
    roots = {article.news_id: article.origin for article in articles if article.role in ORIGINAL_ROLES}
    observations = compare(articles)
    historical = db.scalars(select(Evidence).where(Evidence.event_id == dossier.existing_event_id)
                            .order_by(Evidence.position)).all() if dossier.existing_event_id else []
    lineage = set(roots.values()) - {None}
    extracted_entities = sorted({claim["value"] for claim in observations["observations"]
                                 if claim["metric"] == "reported_actor"})
    occurrence_dates = {claim["value"] for group in observations["common"] if group["metric"] == "occurrence_date"
                        for claim in group["observations"]}
    occurrence = dossier.occurred_at or (date_only(next(iter(occurrence_dates))) if len(occurrence_dates) == 1 else None)
    supports = [dict(
        **article.snapshot, news_id=article.news_id, role=article.role,
        independence_group=roots.get(lineage_root(article.news_id, parents)),
        added_at=article.added_at, review_id=article.candidate_id, reprint_of_id=parents.get(article.news_id),
    ) for article in sorted(articles, key=lambda row: (
        row.snapshot["published_at"] is None,
        datetime.fromisoformat(row.snapshot["published_at"] or row.snapshot["fetched_at"]), str(row.news_id),
    ))]
    anchor_source = next((row for row in articles if row.news_id == dossier.anchor_news_id), None)
    return dict(id=dossier.id, title=brief.get("title_zh") or dossier.title,
                summary_zh=brief.get("summary_zh") or dossier.summary_zh, category=dossier.category,
                editorial_brief=brief or None, audit=[action_out(a) for a in actions],
                original_title=anchor_source.snapshot["title"] if anchor_source else None,
                occurred_at=date_only(brief.get("occurred_on")) or occurrence, first_seen_at=dossier.first_seen_at,
                entities=brief.get("entities") or dossier.entities or extracted_entities,
                existing_event_id=dossier.existing_event_id, sources=supports, **observations,
                historical_evidence=[dict(id=e.id, quote=e.quote, url=e.url, status=e.verification_status,
                                          kind=e.kind) for e in historical],
                independent_origins=len(lineage),
                confidence="disputed" if observations["conflicts"] else "multiple_origins" if len(lineage) >= 2 else "limited",
                history=[dict(at=m.reviewed_at, note=m.review_note, left_id=m.left_id, right_id=m.right_id) for m in history])


def review(db, match_id, decision, note, dossier_id=None, verified_media=(), editorial_relation=None):
    db.execute(CONTENTION_LOCK)
    match = db.get(NewsMatch, match_id)
    if match is None:
        raise AppError("NEWS_MATCH_NOT_FOUND", "未找到关联候选。", 404)
    if match.signals.get("no_longer_matches") and editorial_relation is None:
        raise AppError("NEWS_MATCH_STALE", "候选已失效，请核对最新扫描结果。", 409)
    if match.status != "pending":
        raise AppError("NEWS_MATCH_REVIEWED", "该候选已审核。", 409)
    previous = dict(status=match.status, relation=match.relation, signals=match.signals)
    previous_members = []
    if editorial_relation:
        if editorial_relation == "same_event" and match.signals.get("verified_reprint_signal"):
            raise AppError("NEWS_MATCH_REPRINT_LINEAGE", "已追溯到相同原始出处，不能将转载审核成独立报道。", 409)
        match.signals = dict(match.signals, machine_relation=match.signals.get("machine_relation",
                             match.relation), editorial_relation=editorial_relation, no_longer_matches=False)
        match.relation = editorial_relation
    if decision == "reject":
        match.status = "rejected"
    else:
        if match.relation not in {"same_event", "reprint"}:
            raise AppError("NEWS_MATCH_NOT_EQUIVALENT", "仅同事件或转载候选可归入同一档案。", 409)
        left, right = load_articles(db, [match.left_id, match.right_id])
        if (left.snapshot != match.signals["left"] or right.snapshot != match.signals["right"]):
            raise AppError("NEWS_MATCH_STALE", "来源资料已更新，请重新扫描并核对候选。", 409)
        articles = {a.news.id: a for a in (left, right)}
        anchors = db.scalars(select(EventDossier).join(DossierArticle).where(
            EventDossier.anchor_news_id.in_(articles), EventDossier.anchor_news_id == DossierArticle.news_id,
            visible_member(),
        )).all()
        dossier = db.get(EventDossier, dossier_id) if dossier_id else (anchors[0] if len(anchors) == 1 else None)
        current_members = {member.news_id for member in visible_members(db, dossier.id)} if dossier else set()
        if dossier_id and (not dossier or not current_members & articles.keys()):
            raise AppError("NEWS_MATCH_ANCHOR_REQUIRED", "候选必须包含一条已在目标档案中的资讯。", 409)
        if not dossier and len(anchors) > 1:
            raise AppError("NEWS_MATCH_AMBIGUOUS", "两条资讯各有档案，请明确选择目标档案。", 409)
        roles = {id: basic_role(article) for id, article in articles.items()}
        if not set(verified_media) <= articles.keys() or verified_media and match.relation == "reprint":
            raise AppError("NEWS_MATCH_MEDIA_ROLE", "转载及候选之外的资讯不能计为独立媒体。", 422)
        for id in verified_media:
            entry = articles[id].snapshot
            if entry["kind"] not in EDITOR_ROLE_KINDS or not entry["source_host"] or entry["source_host"] != host(entry["url"]):
                raise AppError("NEWS_MATCH_MEDIA_ROLE", "媒体独立性要求同一出版渠道和审核依据。", 422)
            roles[id] = "independent_media", entry["source_host"]
        if match.relation == "reprint":
            original, replica = sorted((left, right), key=lambda a: (
                not a.snapshot["direct"],
                a.url is None or a.url != (right.parent if a is left else left.parent),
                a.news.published_at or a.news.fetched_at, a.news.id,
            ))
            prior = db.get(DossierArticle, (dossier.id, original.news.id)) if dossier else None
            primary_role, primary_origin = (prior.role, prior.origin) if prior else roles[original.news.id]
            roles[replica.news.id] = ("official_reprint" if primary_role in {"official_original", "official_reprint"} else "media_reprint", primary_origin)
            if primary_origin is None and primary_role == "unverified" and not (
                original.snapshot["kind"] in EDITOR_ROLE_KINDS and original.url == replica.parent
            ):
                roles[replica.news.id] = ("unverified", None)
        anchor = min(articles.values(), key=lambda a: (not a.snapshot["direct"], a.news.fetched_at, a.news.id))
        if not dossier:
            dossier = make_dossier(db, anchor)
        if match.relation == "reprint":
            prior_matches = db.scalars(select(NewsMatch).where(NewsMatch.dossier_id == dossier.id,
                                      NewsMatch.relation == "reprint")).all()
            parents = {UUID(m.signals["reprint_replica_id"]): UUID(m.signals["reprint_original_id"])
                       for m in prior_matches if "reprint_replica_id" in m.signals}
            parent = parents.get(replica.news.id)
            parents[replica.news.id] = original.news.id
            if (parent and parent != original.news.id) or lineage_root(replica.news.id, parents) is None:
                raise AppError("NEWS_MATCH_REPRINT_LINEAGE", "转载链有冲突，请核对原始出处。", 409)
            match.signals = dict(match.signals, reprint_original_id=str(original.news.id), reprint_replica_id=str(replica.news.id))
        for id, article in articles.items():
            member = db.get(DossierArticle, (dossier.id, id))
            previous_members.append(dict(news_id=str(id), active=id in current_members,
                                         role=member.role if member else None, origin=member.origin if member else None))
            if not member:
                db.add(article_row(dossier, article, match, roles[id]))
            elif match.relation == "reprint" and id == replica.news.id:
                member.role, member.origin = roles[id]
            if member and id not in current_members:
                member.role, member.origin = roles[id]
                set_visibility(db, dossier.id, id, True)
            dossier.first_seen_at = min(dossier.first_seen_at, article.news.fetched_at)
        match.dossier_id, match.status = dossier.id, "confirmed"
    match.review_note, match.reviewed_at = note, utcnow()
    action = make_action(db, "review" if decision == "reject" else "merge", note,
                         dossier_id=match.dossier_id, candidate_id=match.id,
                         payload=dict(previous_match=previous, previous_members=previous_members, decision=decision))
    db.commit()
    return dict(match_out(match), action_id=action.id)
