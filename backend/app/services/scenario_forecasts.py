"""Read a saved M3 revision and qualify its paths against individual M2 decisions."""
from uuid import UUID

from sqlalchemy import select

from app.errors import AppError
from app.models import Scenario
from app.scenario_schemas import ScenarioVersionDetail
from app.services.impact_reviews import review_states
from app.services.scenarios import get_version


def revision_context(db, event, scenario_id, revision, *, lock=False):
    query = select(Scenario).where(Scenario.id == scenario_id, Scenario.event_id == event.id)
    if lock:
        query = query.with_for_update()
    branch = db.scalar(query.execution_options(populate_existing=True))
    if branch is None:
        raise AppError("SCENARIO_NOT_FOUND", "本事件没有所选分支。", 404)
    saved = get_version(db, scenario_id, branch.revision if revision is None else revision)
    version = ScenarioVersionDetail.model_validate(saved)
    states = review_states(db, event)
    frozen = version.baseline_snapshot or {}
    fingerprints = frozen.get("review_fingerprints") or {}
    paths = {}
    for row in (version.result_snapshot or {}).get("changes", []):
        uid = row["impact_id"]
        state = states.get(UUID(uid))
        reasons = []
        if branch.revision != version.revision or branch.status != "active":
            reasons.append("所选为历史或归档修订，可保存草稿。发布须使用当前有效修订。")
        if row["disposition"] != "unchanged":
            reasons.append("此路径在情景中已失效、依据不足或仍需重算。")
        if not state or not state["eligible"]:
            reasons.append("此路径或上游缺少针对当前证据的人工支持裁决。")
        if state and state["stale"]:
            reasons.append("证据已变化，旧审核需要重新确认。")
        if not fingerprints.get(uid):
            reasons.append("旧基线未保存该路径的资料版本指纹；需从当前资料建立新分支后核验。")
        elif not state or fingerprints[uid] != state["fingerprint"]:
            reasons.append("冻结路径与当前证据版本不一致。")
        paths[uid] = {
            "status": state["status"] if state else "PENDING_REVIEW",
            "review_version": state["version"] if state else 0,
            "stale": bool(state and state["stale"]), "eligible": not reasons, "reasons": reasons,
            "snapshot": state["snapshot"] if state else None, "fingerprint": state["fingerprint"] if state else None,
        }
    return {"version": version, "current_revision": branch.revision, "paths": paths}


def frozen_reference(context, impact_id):
    v = context["version"]
    if not v.baseline_snapshot or not v.result_snapshot or not v.conditions_snapshot:
        raise AppError("insufficient_evidence", "该修订缺少冻结条件、基线或结果。", 422)
    conditions = [
        {
            "condition_id": c.get("condition_id"),
            "change_id": c["change_id"],
            "condition": c["modified_value"],
            "original_condition": c.get("original_value"),
        }
        for c in v.conditions_snapshot
    ]
    row = next((p for p in v.result_snapshot["changes"] if p["impact_id"] == str(impact_id)), None)
    if row is None:
        raise AppError("FORECAST_IMPACT_NOT_FOUND", "此版本没有这条推演路径。", 422)
    state = context["paths"][str(impact_id)]
    result = dict(scenario_id=str(v.scenario_id), revision=v.revision, version_id=str(v.version_id),
                  scenario_name=v.scenario_name, baseline_hash=v.baseline_fingerprint, rules_version=v.rules_version,
                  baseline_snapshot=v.baseline_snapshot, conditions=conditions, path_result=row,
                  evidence_snapshot=v.evidence_snapshot, review_at_creation=state)
    if len(conditions) == 1:
        result.update(change_id=conditions[0]["change_id"], condition=conditions[0]["condition"])
    return result
