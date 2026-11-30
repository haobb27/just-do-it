import hashlib
import json
from datetime import timezone
from graphlib import CycleError
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.models import Event, Scenario, ScenarioVariable, ScenarioVersion, utcnow
from app.scenario_schemas import (
    BaselineCondition,
    ScenarioBaseline,
    ScenarioCondition,
    ScenarioCreate,
    ScenarioOut,
    ScenarioSummary,
    ScenarioUpdate,
    ScenarioVersionSummary,
)
from app.services.event_links import graph_with_links
from app.services.scenario_rules import ScenarioEvaluator, evaluate_scenario


def visible_scenarios(event_id: UUID):
    return select(Scenario, ScenarioVariable).join(ScenarioVariable).where(
        Scenario.event_id == event_id,
        Scenario.status == "active",
        ScenarioVariable.event_change_id.is_not(None),
    )


def find_scenario(db: Session, event_id: UUID, scenario_id: UUID, *, lock: bool = False):
    query = visible_scenarios(event_id).where(Scenario.id == scenario_id)
    if lock:
        query = query.with_for_update(of=Scenario)
    row = db.execute(query).one_or_none()
    if row is None:
        raise AppError("SCENARIO_NOT_FOUND", "没有找到该事件的假设分支。", 404)
    return row


def summary(branch: Scenario, variable: ScenarioVariable) -> ScenarioSummary:
    return ScenarioSummary(
        id=branch.id, event_id=branch.event_id, change_id=variable.event_change_id,
        name=branch.name, revision=branch.revision,
        created_at=branch.created_at.astimezone(timezone.utc), updated_at=branch.updated_at.astimezone(timezone.utc),
    )


def present(branch: Scenario, variable: ScenarioVariable) -> ScenarioOut:
    return ScenarioOut(
        **summary(branch, variable).model_dump(), baseline_hash=branch.baseline_hash,
        baseline=branch.baseline_snapshot, original_condition=variable.original_value,
        condition=variable.modified_value, result=branch.result,
    )


def check_revision(branch: Scenario, revision: int) -> None:
    if branch.revision != revision:
        raise AppError("SCENARIO_STALE_REVISION", "这个分支已有更新。请刷新后再编辑或删除。", 409)


def append_version(db: Session, branch: Scenario, variable: ScenarioVariable, origin: str) -> None:
    graph = (branch.baseline_snapshot or {}).get("graph") or {}
    db.add(ScenarioVersion(
        scenario_id=branch.id, revision=branch.revision, scenario_name=branch.name, branch_status=branch.status,
        conditions_snapshot=[dict(change_id=str(variable.event_change_id), name=variable.name,
                                  original_value=variable.original_value, modified_value=variable.modified_value,
                                  unit=variable.unit)],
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


def save_condition(
    branch: Scenario, variable: ScenarioVariable, condition: ScenarioCondition, baseline: ScenarioBaseline,
    *, evaluate: ScenarioEvaluator = evaluate_scenario,
) -> None:
    result = evaluate(baseline.graph, variable.event_change_id, condition)
    change = next(item for item in baseline.graph.changes if item.id == variable.event_change_id)
    original = BaselineCondition(kind=condition.kind, evidence_ids=change.evidence_ids)
    variable.original_value = original.model_dump(mode="json")
    variable.modified_value = condition.model_dump(mode="json")
    variable.unit = "date" if condition.kind == "timing" else None
    branch.result = result.model_dump(mode="json")
    branch.assumptions = "按假设日期评估已保存路径。" if condition.kind == "timing" else "按所选变化是否发生评估已保存路径。"
    branch.updated_at = utcnow()


def create_scenario(db: Session, event: Event, inputs: ScenarioCreate) -> ScenarioOut:
    try:
        graph = graph_with_links(db, event)
    except CycleError as exc:
        raise AppError("SCENARIO_INVALID_GRAPH", "基线包含循环依赖。", 409) from exc
    if graph.can_build:
        raise AppError("SCENARIO_BASELINE_NOT_READY", "请先在事件详情整理影响关系，再创建假设。", 409)
    baseline = ScenarioBaseline(
        graph=graph, event_input_hash=event.input_hash,
        event_published_at=event.news.published_at, captured_at=utcnow(),
    )
    stored = baseline.model_dump(mode="json")
    version_content = {key: value for key, value in stored.items() if key != "captured_at"}
    baseline_hash = hashlib.sha256(json.dumps(version_content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    branch = Scenario(event_id=event.id, name=inputs.name, status="active", revision=1,
                      baseline_snapshot=stored, baseline_hash=baseline_hash)
    variable = ScenarioVariable(event_change_id=inputs.change_id, name="event_change")
    save_condition(branch, variable, inputs.condition, baseline)
    db.add(branch)
    db.flush()
    variable.scenario_id = branch.id
    db.add(variable)
    append_version(db, branch, variable, "created")
    return present(branch, variable)


def update_scenario(db: Session, event_id: UUID, scenario_id: UUID, inputs: ScenarioUpdate) -> ScenarioOut:
    branch, variable = find_scenario(db, event_id, scenario_id, lock=True)
    check_revision(branch, inputs.expected_revision)
    baseline = ScenarioBaseline.model_validate(branch.baseline_snapshot)
    branch.name = inputs.name
    branch.revision += 1
    save_condition(branch, variable, inputs.condition, baseline)
    append_version(db, branch, variable, "edited")
    return present(branch, variable)


def archive_scenario(db: Session, event_id: UUID, scenario_id: UUID, revision: int) -> None:
    branch, variable = find_scenario(db, event_id, scenario_id, lock=True)
    check_revision(branch, revision)
    branch.status = "archived"
    branch.revision += 1
    branch.updated_at = utcnow()
    append_version(db, branch, variable, "archived")
