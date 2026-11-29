"""Audit records and visible memberships for editorial decisions."""
from uuid import UUID

from sqlalchemy import exists, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.dossier_audit_models import DossierAction, DossierVisibility
from app.dossier_models import DossierArticle, EventDossier, NewsMatch
from app.errors import AppError


def visible_member():
    return ~exists().where(DossierVisibility.dossier_id == DossierArticle.dossier_id,
                           DossierVisibility.news_id == DossierArticle.news_id, DossierVisibility.active.is_(False))


def visible_members(db, dossier_id):
    return list(db.scalars(select(DossierArticle).where(DossierArticle.dossier_id == dossier_id, visible_member())
                           .order_by(DossierArticle.added_at, DossierArticle.news_id)))


def set_visibility(db, dossier_id, news_id, active):
    change = insert(DossierVisibility).values(dossier_id=dossier_id, news_id=news_id, active=active)
    db.execute(change.on_conflict_do_update(index_elements=["dossier_id", "news_id"], set_={"active": active}))


def actions_for(dossier_id):
    return select(DossierAction).where(or_(DossierAction.dossier_id == dossier_id,
                                           DossierAction.other_dossier_id == dossier_id)).order_by(
        DossierAction.created_at.desc(), DossierAction.id.desc(),
    )


def action_out(row):
    return dict(id=row.id, kind=row.kind, at=row.created_at, note=row.note, dossier_id=row.dossier_id,
                other_dossier_id=row.other_dossier_id, candidate_id=row.candidate_id, reverses_id=row.reverses_id)


def make_action(db, kind, note, **kwargs):
    action = DossierAction(kind=kind, note=note, **kwargs)
    db.add(action)
    db.flush()
    return action


def latest_brief(actions):
    reversed_ids = {row.reverses_id for row in actions if row.kind == "undo"}
    return next((row.payload for row in actions if row.kind == "brief" and row.id not in reversed_ids), {})


def store_brief(db, dossier_id, body):
    from app.services.dossiers import CONTENTION_LOCK, ORIGINAL_ROLES

    db.execute(CONTENTION_LOCK)
    members = {member.news_id: member for member in visible_members(db, dossier_id)}
    evidence_ids = set(body.source_ids)
    support = {members[id].origin for id in evidence_ids & members.keys() if members[id].role in ORIGINAL_ROLES}
    if not evidence_ids <= members.keys() or len(support - {None}) < 2:
        raise AppError("DOSSIER_EDITORIAL_EVIDENCE", "简报需引用档案中至少两个独立来源组。", 422)
    entry = make_action(db, "brief", body.note, dossier_id=dossier_id, payload=body.model_dump(mode="json"))
    db.commit()
    return action_out(entry)


def split_member(db, dossier_id, news_id, note):
    from app.services.dossiers import CONTENTION_LOCK, article_row, make_dossier
    from app.services.news_matching import load_articles

    db.execute(CONTENTION_LOCK)
    dossier = db.get(EventDossier, dossier_id)
    members = {row.news_id for row in visible_members(db, dossier_id)}
    if not dossier or news_id not in members or dossier.anchor_news_id == news_id:
        raise AppError("DOSSIER_SPLIT_MEMBER", "仅可拆分已入档的非锚点资讯。", 422)
    related = db.scalars(select(NewsMatch).where(NewsMatch.dossier_id == dossier_id, NewsMatch.status == "confirmed",
                                               NewsMatch.relation == "reprint")).all()
    brief = latest_brief(db.scalars(actions_for(dossier_id)).all())
    if any(news_id in (match.left_id, match.right_id) for match in related) or str(news_id) in brief.get("source_ids", []):
        raise AppError("DOSSIER_SPLIT_DEPENDENCY", "该资讯承载转载链或当前简报的证据，需先撤销相关审核。", 409)
    article, = load_articles(db, [news_id])
    separated = make_dossier(db, article)
    db.add(article_row(separated, article))
    set_visibility(db, dossier_id, news_id, False)
    entry = make_action(db, "split", note, dossier_id=dossier_id, other_dossier_id=separated.id,
                        payload={"news_id": str(news_id)})
    db.commit()
    return action_out(entry)


def undo_action(db, action_id, note):
    from app.services.dossiers import CONTENTION_LOCK

    db.execute(CONTENTION_LOCK)
    action = db.get(DossierAction, action_id)
    if not action or action.kind not in {"merge", "split", "review", "brief"}:
        raise AppError("DOSSIER_UNDO_ACTION", "未找到可撤销的归档、拆分或审核。", 404)
    for dossier in (action.dossier_id, action.other_dossier_id):
        if dossier:
            rows = list(db.scalars(actions_for(dossier)))
            reversed_ids = {row.reverses_id for row in rows if row.kind == "undo"}
            latest = next((row for row in rows if row.kind != "undo" and row.id not in reversed_ids), None)
            if latest is None or latest.id != action.id:
                raise AppError("DOSSIER_UNDO_LATEST", "请先处理该档案之后的审核或拆分。", 409)
    if action.candidate_id:
        matching = db.scalars(select(DossierAction).where(DossierAction.candidate_id == action.candidate_id)
                              .order_by(DossierAction.created_at.desc(), DossierAction.id.desc())).all()
        reversed_matches = {row.reverses_id for row in matching if row.kind == "undo"}
        active = next((row for row in matching if row.kind != "undo" and row.id not in reversed_matches), None)
        if not active or active.id != action_id:
            raise AppError("DOSSIER_UNDO_LATEST", "该资讯配对有更新的审核记录。", 409)
    if db.scalar(select(DossierAction).where(DossierAction.reverses_id == action_id)):
        raise AppError("DOSSIER_UNDO_LATEST", "该记录已撤销。", 409)
    if action.kind == "split":
        news_id = UUID(action.payload["news_id"])
        set_visibility(db, action.dossier_id, news_id, True)
        set_visibility(db, action.other_dossier_id, news_id, False)
    if action.candidate_id:
        match = db.get(NewsMatch, action.candidate_id)
        previous = action.payload["previous_match"]
        match.status, match.review_note, match.reviewed_at = previous["status"], None, None
        match.dossier_id, match.relation, match.signals = None, previous["relation"], previous["signals"]
    if action.kind == "merge":
        for previous in action.payload["previous_members"]:
            news_id = UUID(previous["news_id"])
            member = db.get(DossierArticle, (action.dossier_id, news_id))
            set_visibility(db, action.dossier_id, news_id, previous["active"])
            if previous["role"] is not None:
                member.role, member.origin = previous["role"], previous["origin"]
        dossier = db.get(EventDossier, action.dossier_id)
        original_times = [row.snapshot["fetched_at"] for row in visible_members(db, dossier.id)]
        if original_times:
            from datetime import datetime
            dossier.first_seen_at = min(datetime.fromisoformat(value) for value in original_times)
    item = make_action(db, "undo", note, dossier_id=action.dossier_id, other_dossier_id=action.other_dossier_id,
                       candidate_id=action.candidate_id, reverses_id=action.id, payload={"reversed_kind": action.kind})
    db.commit()
    return action_out(item)


def m1_preview(db, dossier_id):
    from app.services.dossiers import detail

    dossier = detail(db, dossier_id)
    references = [dict(
        news_id=row["news_id"], material_id=row["material_id"], title=row["title"],
        url=row["url"], source=row["source"], role=row["role"], published_at=row["published_at"],
        publication_precision=row.get("publication_precision"), evidence_kind="title_reference",
    ) for row in dossier["sources"]]
    return dict(dossier_id=dossier["id"], existing_event_id=dossier["existing_event_id"],
                ready_for_evidence=all(row["material_id"] and row["published_at"] for row in references)
                and dossier["independent_origins"] >= 2,
                independent_origins=dossier["independent_origins"], references=references,
                existing_m1_evidence=dossier["historical_evidence"])
