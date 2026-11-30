import type { ImpactGraph } from "./types";

export type ScenarioCondition = { kind: "occurrence"; occurs: boolean } | { kind: "timing"; effective_on: string };
export type Disposition = "unchanged" | "added" | "removed" | "recalculated" | "unresolved";

export interface ScenarioSummary {
  id: string;
  event_id: string;
  change_id: string | null;
  name: string;
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface ScenarioDifference {
  impact_id: string;
  disposition: Disposition;
  change_ids: string[];
  active_change_ids: string[];
  parent_ids: string[];
  removed_parent_ids: string[];
  evidence_ids: string[];
  basis: string;
  uncertainties: string[];
}

export interface Scenario extends ScenarioSummary {
  baseline_hash: string;
  baseline: { graph: ImpactGraph; event_input_hash: string; event_published_at: string | null; captured_at: string };
  original_condition: { kind: ScenarioCondition["kind"]; recorded_in_analysis: true; effective_on: string | null; evidence_ids: string[] } | null;
  condition: ScenarioCondition | null;
  conditions?: { condition_id: string; change_id: string; condition: ScenarioCondition }[];
  result: { engine_version: string; status: "computed" | "limited"; event_links?: { link_id: string; disposition: Disposition; basis: string }[]; changes: ScenarioDifference[]; counts: Record<Disposition, number> };
}

export interface ConditionInput {
  condition_id?: string;
  change_id: string;
  condition: ScenarioCondition;
}

export interface VersionSummary {
  version_id: string;
  scenario_id: string;
  revision: number;
  scenario_name: string;
  branch_status: string;
  baseline_fingerprint: string | null;
  rules_version: string | null;
  snapshot_origin: string;
  created_at: string;
}

export interface ScenarioVersion extends VersionSummary {
  conditions_snapshot: { condition_id?: string; change_id: string; modified_value: ScenarioCondition }[];
  baseline_snapshot: Scenario["baseline"] | null;
  result_snapshot: Scenario["result"] | null;
  evidence_snapshot: ImpactGraph["evidence"] | null;
}

export interface VersionComparison {
  comparable: boolean;
  same_baseline: boolean;
  same_rules: boolean;
  left_version_id: string;
  right_version_id: string;
  paths: { impact_id: string; left: ScenarioDifference | null; right: ScenarioDifference | null }[];
}

export function conditionLabel(condition: ScenarioCondition) {
  if (condition.kind === "timing") return "假设发生日期 " + (condition.effective_on || "待指定");
  return condition.occurs ? "假设该变化仍发生" : "假设该变化未发生";
}
