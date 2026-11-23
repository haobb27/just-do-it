from graphlib import CycleError, TopologicalSorter
from typing import Protocol
from uuid import UUID

from app.errors import AppError
from app.scenario_schemas import (
    ScenarioCondition,
    ScenarioDifference,
    ScenarioEventLinkDifference,
    ScenarioImpactDifference,
)
from app.schemas import ImpactGraphOut

VERSION = "scenario-path-eligibility-v1"


class ScenarioEvaluator(Protocol):
    def __call__(self, graph: ImpactGraphOut, change_id: UUID, condition: ScenarioCondition) -> ScenarioDifference: ...


def evaluate_scenario(graph: ImpactGraphOut, change_id: UUID, condition: ScenarioCondition) -> ScenarioDifference:
    """Evaluate the eligibility of saved paths under one condition override."""
    valid_changes = {item.id for item in graph.changes}
    if change_id not in valid_changes:
        raise AppError("SCENARIO_CHANGE_NOT_FOUND", "请选择本事件中的关键变化。", 422)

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
    suppress = condition.kind == "occurrence" and condition.occurs is False
    keep = condition.kind == "occurrence" and condition.occurs is True
    for item_id in layers:
        item = impacts[item_id]
        roots = list(dict.fromkeys(item.change_ids))
        parents = list(dict.fromkeys(item.parent_ids))
        affected = change_id in roots or any(results[parent].disposition != "unchanged" for parent in parents)
        removed_parents = [parent for parent in parents if results[parent].disposition == "removed"]
        direct_roots = [root for root in roots if root != change_id or not suppress]

        if keep:
            disposition, reason = "unchanged", "此变化仍纳入假设，沿用基线路径。"
        elif not roots:
            disposition, reason = "unresolved", "原关系缺少变化起点，无法确认它是否受到该条件影响。"
        elif not affected:
            disposition, reason = "unchanged", "此关系的起点和上游路径均未被所选条件改变。"
        elif condition.kind == "timing":
            disposition, reason = "unresolved", "已保存假设日期，基线缺少变化日期及传播时延，无法计算影响时间。"
        elif item.origin != "structured":
            disposition, reason = "unresolved", "基线以共同引用定位关联。已重算剩余起点，实际依赖仍需核实。"
        elif not direct_roots and len(removed_parents) == len(parents):
            disposition, reason = "removed", "该路径的全部已记录起点均被关闭，上游路径也已失效。"
        else:
            disposition, reason = "recalculated", "已重算剩余起点和上游路径；其他条件能否维持此影响仍待核实。"

        results[item_id] = ScenarioImpactDifference(
            impact_id=item.id, disposition=disposition, change_ids=roots, active_change_ids=direct_roots,
            parent_ids=parents, removed_parent_ids=removed_parents,
            evidence_ids=list(dict.fromkeys(item.evidence_ids)), basis=reason,
            uncertainties=item.uncertainties,
        )
        counts[disposition] += 1

    event_links = []
    for link in graph.event_links:
        disposition, basis = "unchanged", "保存的主体或时间事实保持原样，未发现所选条件影响此关联。"
        if link.relation_type == "possible_influence" and not keep:
            if link.source.id == graph.event_id and link.supporting_impact_id in results:
                support = results[link.supporting_impact_id]
                disposition, basis = support.disposition, support.basis
            elif link.target.id == graph.event_id and link.target_change_id == change_id:
                disposition, basis = "unresolved", "目标变化被改动。历史材料无法倒推来源路径是否仍会影响目标。"
        event_links.append(ScenarioEventLinkDifference(link_id=link.id, disposition=disposition, basis=basis))

    limited = bool(counts["unresolved"] or counts["recalculated"] or not graph.impacts
                   or any(link.disposition in {"unresolved", "recalculated"} for link in event_links))
    return ScenarioDifference(
        engine_version=VERSION, status="limited" if limited else "computed",
        counts=counts, changes=[results[item.id] for item in graph.impacts], event_links=event_links,
    )
