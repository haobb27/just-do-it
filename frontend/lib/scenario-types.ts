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
