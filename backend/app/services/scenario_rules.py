from graphlib import CycleError, TopologicalSorter
from uuid import UUID

from app.errors import AppError
from app.scenario_schemas import (
    ConditionInput,
    ScenarioCondition,
    ScenarioDifference,
    ScenarioEventLinkDifference,
    ScenarioImpactDifference,
)
from app.schemas import ImpactGraphOut

VERSION = "scenario-path-eligibility-v2"


def evaluate_scenario(graph: ImpactGraphOut, change_id: UUID, condition: ScenarioCondition) -> ScenarioDifference:
    return evaluate_conditions(graph, [ConditionInput(change_id=change_id, condition=condition)])


def evaluate_conditions(graph: ImpactGraphOut, conditions: list[ConditionInput]) -> ScenarioDifference:
    """Evaluate the whole override set in one traversal of the frozen graph."""
    valid_changes = {item.id for item in graph.changes}
    if not conditions:
        raise AppError("SCENARIO_INVALID_CONDITION", "请至少提供一个完整条件。", 422)
    closed, dated = set(), set()
    seen = {}
    for entry in conditions:
        uid, cond = entry.change_id, entry.condition
        if uid not in valid_changes:
            raise AppError("SCENARIO_CHANGE_NOT_FOUND", "所选变化不属于该冻结基线。", 422)
        key = (uid, cond.kind)
        if key in seen:
            if seen[key] == cond:
                raise AppError("SCENARIO_DUPLICATE_CONDITION", "同一变化的相同条件重复。", 422)
            raise AppError("SCENARIO_CONDITION_CONFLICT", "同一变化有互不相容的条件值。", 422)
        seen[key] = cond
        if cond.kind == "timing":
            dated.add(uid)
        elif not cond.occurs:
            closed.add(uid)
    if closed & dated:
        raise AppError("SCENARIO_CONDITION_CONFLICT", "未发生的变化不能同时指定发生日期。", 422)
    modified = closed | dated
    selected = {entry.change_id for entry in conditions}

    evidence = {row.id for row in graph.evidence if row.quote.strip() and row.url}
    impacts = {item.id: item for item in graph.impacts}
    parent_map = {item.id: set(item.parent_ids) for item in graph.impacts}
    if len(impacts) != len(graph.impacts) or any(
        parents - impacts.keys() for parents in parent_map.values()
    ) or any(set(item.change_ids) - valid_changes for item in graph.impacts):
        raise AppError("SCENARIO_INVALID_GRAPH", "基线包含重复关系或无效引用。", 409)
    try:
        layers = list(TopologicalSorter(parent_map).static_order())
    except CycleError as exc:
        raise AppError("SCENARIO_INVALID_GRAPH", "基线包含循环依赖。", 409) from exc

    results: dict[UUID, ScenarioImpactDifference] = {}
    counts = dict.fromkeys(("unchanged", "added", "removed", "recalculated", "unresolved"), 0)
    affected_roots: dict[UUID, set[UUID]] = {}
    for item_id in layers:
        item = impacts[item_id]
        roots = list(dict.fromkeys(item.change_ids))
        parents = list(dict.fromkeys(item.parent_ids))
        touched = modified.intersection(roots)
        for parent in parents:
            touched.update(affected_roots[parent])
        affected_roots[item_id] = touched
        removed_parents = [parent for parent in parents if results[parent].disposition == "removed"]
        direct_roots = [root for root in roots if root not in closed]

        if not roots or not item.evidence_ids or not evidence.issuperset(item.evidence_ids):
            disposition, reason = "unresolved", "基线缺少变化起点或引用证据，无法确定传播。"
        elif any(results[parent].disposition == "unresolved" for parent in parents):
            disposition, reason = "unresolved", "上游仍有无法确定的传播环节。"
        elif not touched:
            disposition, reason = "unchanged", "此关系的起点和上游路径均未被所选条件改变。"
        elif touched & dated:
            disposition, reason = "unresolved", "已保存假设日期，基线缺少变化日期及传播时延，无法计算影响时间。"
        elif item.origin != "structured":
            disposition, reason = "unresolved", "基线以共同引用定位关联。已重算剩余起点，实际依赖仍需核实。"
        elif not direct_roots and len(removed_parents) == len(parents):
            disposition, reason = "removed", "该路径的全部已记录起点均被关闭，上游路径也已失效。"
        elif len(touched | selected.intersection(roots)) > 1:
            disposition, reason = "unresolved", "组合条件只关闭了部分支撑；基线没有说明其他起点或上游是否足以维持这条路径。"
        else:
            disposition, reason = "recalculated", "已重算剩余起点和上游路径；其他条件能否维持此影响仍待核实。"

        results[item_id] = ScenarioImpactDifference(
            impact_id=item.id, disposition=disposition, change_ids=roots, active_change_ids=direct_roots,
            affected_change_ids=sorted(touched), parent_ids=parents, removed_parent_ids=removed_parents,
            evidence_ids=list(dict.fromkeys(item.evidence_ids)), basis=reason,
            uncertainties=item.uncertainties,
        )
        counts[disposition] += 1

    event_links = []
    for link in graph.event_links:
        disposition, basis = "unchanged", "保存的主体或时间事实保持原样，未发现所选条件影响此关联。"
        if link.relation_type == "possible_influence" and modified:
            if link.source.id == graph.event_id and link.supporting_impact_id in results:
                support = results[link.supporting_impact_id]
                disposition, basis = support.disposition, support.basis
            elif link.target.id == graph.event_id and link.target_change_id in modified:
                disposition, basis = "unresolved", "目标变化被改动。历史材料无法倒推来源路径是否仍会影响目标。"
        event_links.append(ScenarioEventLinkDifference(link_id=link.id, disposition=disposition, basis=basis))

    limited = bool(counts["unresolved"] or counts["recalculated"] or not graph.impacts
                   or any(link.disposition in {"unresolved", "recalculated"} for link in event_links))
    return ScenarioDifference(
        engine_version=VERSION, status="limited" if limited else "computed",
        counts=counts, changes=[results[item.id] for item in graph.impacts], event_links=event_links,
    )
