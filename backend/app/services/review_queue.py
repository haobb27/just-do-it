"""Cross-event M2 impact review queue built on top of existing impact_reviews state."""
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.models import Event, ImpactDetail, ImpactRelation
from app.services.impact_reviews import review_states
from app.world_schemas import DOMAINS


def build_review_queue(
    db,
    *,
    status_filter: str = "pending",
    domain: str | None = None,
    include_demo: bool = False,
) -> dict:
    query = (
        select(Event)
        .options(joinedload(Event.news))
        .where(Event.domain.in_(DOMAINS))
        .order_by(Event.created_at.desc(), Event.id)
    )
    if not include_demo:
        query = query.where(Event.is_demo.is_(False))
    if domain:
        query = query.where(Event.domain == domain)
    events = list(db.scalars(query).unique())

    counts = {"pending": 0, "stale": 0, "supported": 0, "other_reviewed": 0, "total": 0}
    items = []
    for event in events:
        states = review_states(db, event)
        if not states:
            continue
        relations = {
            row.id: row
            for row in db.scalars(select(ImpactRelation).where(ImpactRelation.event_id == event.id))
        }
        details = {
            row.impact_id: row
            for row in db.scalars(select(ImpactDetail).where(ImpactDetail.impact_id.in_(list(relations.keys()))))
        } if relations else {}
        for impact_id, state in states.items():
            rel = relations.get(impact_id)
            if rel is None:
                continue
            detail = details.get(impact_id)
            counts["total"] += 1
            is_pending = state["status"] == "PENDING_REVIEW" or state["stale"]
            if state["stale"]:
                counts["stale"] += 1
            if is_pending:
                counts["pending"] += 1
            elif state["status"] == "SUPPORTED":
                counts["supported"] += 1
            else:
                counts["other_reviewed"] += 1

            if status_filter == "pending" and not is_pending:
                continue
            if status_filter == "reviewed" and is_pending:
                continue

            snapshot = state["snapshot"]
            path_nodes = snapshot.get("path") or []
            current_node = path_nodes[-1] if path_nodes else {}
            gaps: list[str] = []
            if state["stale"]:
                gaps.append("底层资讯或证据版本已更新，历史审核已过期，需重新核对。")
            if not current_node.get("evidence_ids"):
                gaps.append("该影响节点缺少直接原文引用，仅基于上游推导。")
            states_by_str = {str(k): v for k, v in states.items()}
            upstream_unapproved = [
                n for n in path_nodes[:-1]
                if (states_by_str.get(n["id"]) or {}).get("status") != "SUPPORTED"
                or (states_by_str.get(n["id"]) or {}).get("stale")
            ]
            if upstream_unapproved:
                gaps.append(f"存在 {len(upstream_unapproved)} 个上游影响节点尚未通过人工支持裁决。")
            raw_uncertainties = (detail.uncertainties if detail else None) or []
            uncertainties = [u for u in raw_uncertainties if isinstance(u, str) and u.strip()]
            for u in uncertainties[:2]:
                gaps.append(f"模型提示的不确定性：{u}")

            items.append({
                "event_id": str(event.id),
                "event_title": event.title,
                "event_domain": event.domain,
                "event_created_at": event.created_at.isoformat(),
                "is_demo": event.is_demo,
                "impact_id": str(impact_id),
                "target": current_node.get("target", rel.target),
                "description": current_node.get("description", rel.description),
                "level": "indirect" if current_node.get("parent_ids") else "direct",
                "reasoning": (detail.reasoning if detail else "") or current_node.get("reasoning", ""),
                "uncertainties": uncertainties,
                "status": state["status"],
                "version": state["version"],
                "stale": state["stale"],
                "eligible": state["eligible"],
                "fingerprint": state["fingerprint"],
                "evidence_gaps": gaps,
                "snapshot": snapshot,
            })

    return {"counts": counts, "items": items}
