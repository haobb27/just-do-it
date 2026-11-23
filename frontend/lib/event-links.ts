import type { EventDomain } from "./world";

export const relationNames = {
  shared_subject: "共享主体",
  precedes: "时间先后",
  possible_influence: "可能影响",
} as const;

export interface LinkEndpoint {
  id: string;
  title: string;
  domains: EventDomain[];
  published_on: string | null;
  evidence: { id: string; position: number; quote: string; url: string; kind: string; verification_status: string }[];
}

export interface EventLink {
  id: string;
  relation_type: keyof typeof relationNames;
  source: LinkEndpoint;
  target: LinkEndpoint;
  shared_entity_id: string | null;
  shared_entity_name: string | null;
  supporting_impact_id: string | null;
  target_change_id: string | null;
  reasoning: string;
  uncertainties: string[];
  verification_status: "metadata_checked" | "inference" | "test_case";
  created_at: string;
  analysis_version: string;
}
