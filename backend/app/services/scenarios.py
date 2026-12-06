import hashlib
import json
from datetime import timezone
from graphlib import CycleError
from itertools import groupby
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.models import Event, Scenario, ScenarioVariable, ScenarioVersion, utcnow
from app.scenario_schemas import (
    BaselineCondition,
    CombinationCreate,
    CombinationUpdate,
    ConditionInput,
    SavedCondition,
    ScenarioBaseline,
    ScenarioComparison,
    ScenarioCreate,
    ScenarioOut,
    ScenarioSummary,
    ScenarioUpdate,
    ScenarioVersionSummary,
)
from app.services.event_links import graph_with_links
from app.services.impact_reviews import review_states
from app.services.scenario_rules import evaluate_conditions


def visible_scenarios(event_id: UUID):
    return select(Scenario, ScenarioVariable).join(ScenarioVariable).where(
        Scenario.event_id == event_id,
        Scenario.status == "active",
        ScenarioVariable.event_change_id.is_not(None),
    )


def find_scenario(db: Session, event_id: UUID, scenario_id: UUID, *, lock: bool = False):
    if lock:
        db.execute(select(Scenario.id).where(Scenario.event_id == event_id, Scenario.id == scenario_id)
                   .with_for_update(of=Scenario)).one_or_none()
    query = visible_scenarios(event_id).where(Scenario.id == scenario_id)
    rows = db.execute(query.order_by(ScenarioVariable.event_change_id, ScenarioVariable.name)
                      .execution_options(populate_existing=True)).all()
    if not rows:
        raise AppError("SCENARIO_NOT_FOUND", "没有找到该事件的假设分支。", 404)
    return rows[0][0], [variable for _, variable in rows]


def list_scenarios(db: Session, event_id: UUID):
    query = visible_scenarios(event_id).order_by(Scenario.created_at.desc(), Scenario.id)
    return [summary(branch, [v for _, v in rows]) for branch, rows in groupby(db.execute(query), key=lambda row: row[0])]


def summary(branch: Scenario, variables: list[ScenarioVariable]) -> ScenarioSummary:
    return ScenarioSummary(
        id=branch.id, event_id=branch.event_id, change_id=variables[0].event_change_id if len(variables) == 1 else None,
        condition_count=len(variables),
        name=branch.name, revision=branch.revision,
        created_at=branch.created_at.astimezone(timezone.utc), updated_at=branch.updated_at.astimezone(timezone.utc),
    )


def present(branch: Scenario, variables: list[ScenarioVariable]) -> ScenarioOut:
    conditions = [SavedCondition(condition_id=v.id, change_id=v.event_change_id, condition=v.modified_value,
                                 original_condition=v.original_value) for v in variables]
    conditions.sort(key=lambda c: (c.change_id, c.condition.kind))
    single = conditions[0] if len(conditions) == 1 else None
    return ScenarioOut(
        **summary(branch, variables).model_dump(), baseline_hash=branch.baseline_hash, conditions=conditions,
        baseline=branch.baseline_snapshot, original_condition=single.original_condition if single else None,
        condition=single.condition if single else None, result=branch.result,
    )


def check_revision(branch: Scenario, revision: int) -> None:
    if branch.revision != revision:
        raise AppError("SCENARIO_STALE_REVISION", "这个分支已有更新。请刷新后再编辑或删除。", 409)


def append_version(db: Session, branch: Scenario, variables: list[ScenarioVariable], origin: str) -> None:
    graph = (branch.baseline_snapshot or {}).get("graph") or {}
    db.add(ScenarioVersion(
        scenario_id=branch.id, revision=branch.revision, scenario_name=branch.name, branch_status=branch.status,
        conditions_snapshot=[dict(condition_id=str(v.id), change_id=str(v.event_change_id), name=v.name,
                                  original_value=v.original_value, modified_value=v.modified_value, unit=v.unit)
                             for v in sorted(variables, key=lambda v: (v.event_change_id, v.modified_value["kind"]))],
        baseline_snapshot=branch.baseline_snapshot, baseline_fingerprint=branch.baseline_hash,
        result_snapshot=branch.result, evidence_snapshot=graph.get("evidence"),
        rules_version=(branch.result or {}).get("engine_version"), snapshot_origin=origin,
    ))
    db.flush()


def list_versions(db: Session, scenario_id: UUID) -> list[ScenarioVersionSummary]:
    if db.get(Scenario, scenario_id) is None:
        raise AppError("SCENARIO_NOT_FOUND", "没有找到该分支。", 404)
    columns = [getattr(ScenarioVersion, key) for key in ScenarioVersionSummary.model_fields]
    rows = db.execute(select(*columns).where(ScenarioVersion.scenario_id == scenario_id)
                      .order_by(ScenarioVersion.revision.desc()))
    return [ScenarioVersionSummary.model_validate(row) for row in rows]


def get_version(db: Session, scenario_id: UUID, revision: int) -> ScenarioVersion:
    row = db.scalar(select(ScenarioVersion).where(
        ScenarioVersion.scenario_id == scenario_id, ScenarioVersion.revision == revision))
    if row is None:
        raise AppError("SCENARIO_VERSION_NOT_FOUND", "该分支没有这个历史版本。", 404)
    return row


def compare_versions(db: Session, event_id: UUID, left_id: UUID, left_revision: int,
                     right_id: UUID, right_revision: int) -> ScenarioComparison:
    sides = []
    for branch_id, revision in ((left_id, left_revision), (right_id, right_revision)):
        row = db.scalar(select(ScenarioVersion).join(Scenario).where(
            Scenario.event_id == event_id, ScenarioVersion.scenario_id == branch_id, ScenarioVersion.revision == revision))
        if row is None:
            raise AppError("SCENARIO_VERSION_NOT_FOUND", "本事件没有所选分支版本。", 404)
        sides.append(row)
    left, right = sides
    left_paths, right_paths = [{p["impact_id"]: p for p in (v.result_snapshot or {}).get("changes", [])} for v in sides]
    same_base = bool(left.baseline_fingerprint and left.baseline_fingerprint == right.baseline_fingerprint)
    same_rules = bool(left.rules_version and left.rules_version == right.rules_version)
    return ScenarioComparison(
        left_version_id=left.version_id, right_version_id=right.version_id, same_baseline=same_base,
        same_rules=same_rules, comparable=same_base and same_rules and all(v.result_snapshot for v in sides),
        left_conditions=left.conditions_snapshot, right_conditions=right.conditions_snapshot,
        left_event_links=(left.result_snapshot or {}).get("event_links", []),
        right_event_links=(right.result_snapshot or {}).get("event_links", []),
        paths=[dict(impact_id=i, left=left_paths.get(i), right=right_paths.get(i))
               for i in sorted(left_paths.keys() | right_paths.keys())],
    )


def save_conditions(db: Session, branch: Scenario, existing: list[ScenarioVariable], conditions: list[ConditionInput],
                    baseline: ScenarioBaseline, name: str, origin: str) -> ScenarioOut:
    result = evaluate_conditions(baseline.graph, conditions)
    changes = {item.id: item for item in baseline.graph.changes}
    by_id = {v.id: v for v in existing}
    by_key = {(v.event_change_id, v.modified_value["kind"]): v for v in existing}
    explicit_ids = [c.condition_id for c in conditions if c.condition_id is not None]
    claimed = set(explicit_ids)
    if len(explicit_ids) != len(claimed) or claimed - by_id.keys():
        raise AppError("SCENARIO_CONDITION_ID_INVALID", "条件编号重复或不属于此分支。", 422)
    db.add(branch)
    branch.name = name
    if origin == "edited":
        branch.revision += 1
    retained = []
    for entry in conditions:
        cond = entry.condition
        variable = by_id.get(entry.condition_id)
        if variable is None:
            prior = by_key.get((entry.change_id, cond.kind))
            if prior is not None and prior.id not in claimed:
                variable = prior
            else:
                uid = uuid4()
                variable = ScenarioVariable(id=uid, scenario_id=branch.id, name=str(uid))
                db.add(variable)
        variable.event_change_id = entry.change_id
        original = BaselineCondition(kind=cond.kind, evidence_ids=changes[entry.change_id].evidence_ids)
        variable.original_value = original.model_dump(mode="json")
        variable.modified_value = cond.model_dump(mode="json")
        variable.unit = "date" if cond.kind == "timing" else None
        retained.append(variable)
    for variable in set(existing) - set(retained):
        db.delete(variable)
    branch.result = result.model_dump(mode="json")
    branch.assumptions = "从同一冻结基线联合评估全部条件。"
    branch.updated_at = utcnow()
    append_version(db, branch, retained, origin)
    return present(branch, retained)


def create_scenario(db: Session, event: Event, inputs: ScenarioCreate) -> ScenarioOut:
    try:
        graph = graph_with_links(db, event)
    except CycleError as exc:
        raise AppError("SCENARIO_INVALID_GRAPH", "基线包含循环依赖。", 409) from exc
    if graph.can_build:
        raise AppError("SCENARIO_BASELINE_NOT_READY", "请先在事件详情整理影响关系，再创建假设。", 409)
    baseline = ScenarioBaseline(
        review_fingerprints={str(uid): state["fingerprint"] for uid, state in review_states(db, event).items()},
        graph=graph, event_input_hash=event.input_hash,
        event_published_at=event.news.published_at, captured_at=utcnow(),
    )
    stored = baseline.model_dump(mode="json")
    version_content = {key: value for key, value in stored.items() if key != "captured_at"}
    baseline_hash = hashlib.sha256(json.dumps(version_content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    branch = Scenario(event_id=event.id, name=inputs.name, status="active", revision=1,
                      baseline_snapshot=stored, baseline_hash=baseline_hash)
    conditions = inputs.conditions if isinstance(inputs, CombinationCreate) else [
        ConditionInput(change_id=inputs.change_id, condition=inputs.condition)]
    branch.id = uuid4()
    return save_conditions(db, branch, [], conditions, baseline, inputs.name, "created")


def update_scenario(db: Session, event_id: UUID, scenario_id: UUID, inputs: ScenarioUpdate) -> ScenarioOut:
    branch, variables = find_scenario(db, event_id, scenario_id, lock=True)
    check_revision(branch, inputs.expected_revision)
    if isinstance(inputs, CombinationUpdate):
        conditions = inputs.conditions
    elif len(variables) == 1:
        var = variables[0]
        conditions = [ConditionInput(change_id=var.event_change_id, condition_id=var.id, condition=inputs.condition)]
    else:
        raise AppError("SCENARIO_REQUIRES_CONDITIONS", "编辑多条件分支须提交完整 conditions 数组。", 422)
    baseline = ScenarioBaseline.model_validate(branch.baseline_snapshot)
    return save_conditions(db, branch, variables, conditions, baseline, inputs.name, "edited")


def archive_scenario(db: Session, event_id: UUID, scenario_id: UUID, revision: int) -> None:
    branch, variables = find_scenario(db, event_id, scenario_id, lock=True)
    check_revision(branch, revision)
    branch.status = "archived"
    branch.revision += 1
    branch.updated_at = utcnow()
    append_version(db, branch, variables, "archived")
