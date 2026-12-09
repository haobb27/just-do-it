// Mirrors backend/app/schemas.py. No model credentials or generated fallback data.
import type { EventLink } from "./event-links";
import type { WorldEventInfo, WorldRelationInfo } from "./world";

export type KnowledgeKind = "fact" | "official_statement" | "media_report" | "inference" | "assumption";
export type DataMode = "all" | "live" | "demo";

export interface ErrorEnvelope {
  error: { code: string; message: string; request_id: string };
}

export interface SourceOut {
  id: string;
  name: string;
  adapter_type: string;
  feed_url: string;
  website_url: string;
  source_kind: string;
  usage_notes: string;
  license_url?: string | null;
  policy?: { frequency: string; translate: boolean; abstract_generation: boolean; model_analysis: boolean; public_display: string; commercial_use: string; attribution: string; fields: string[] };

  enabled: boolean;
  last_fetched_at: string | null;
  last_success_at?: string | null;
  last_error_code?: string | null;
  health?: "pending" | "success" | "rate_limited" | "network_error" | "upstream_error" | "unavailable";
  has_cached_news?: boolean;
  next_fetch_at?: string | null;
  last_status: string | null;
  last_error: string | null;
}

export interface NewsOut {
  analysis_state?: string;
  translation?: {
    status: "translated" | "pending" | "failed" | "original_zh" | "unsupported";
    source_language: string;
    source_hash: string;
    title_status?: string;
    summary_status?: string;
    title_zh: string | null;
    summary_zh: string | null;
    method: string | null;
    updated_at: string | null;
  };
  id: string;
  source_id: string;
  source_name: string;
  source_kind: string;
  external_id: string;
  title: string;
  summary: string;
  url: string;
  published_at: string | null;
  official_url?: string | null;
  license_url?: string | null;
  source_updated_at?: string | null;
  source_category?: string | null;
  verification_status?: "official_source" | "pending" | "demo";
  fetched_at: string;
  domain: string;
  is_demo: boolean;
  event_id: string | null;
  related_sources?: string[];
}

export interface NewsPage {
  items: NewsOut[];
  total: number;
  limit: number;
  offset: number;
}

export interface IngestionResult {
  source_id: string;
  source_name: string;
  status: "ok" | "error" | "cached";
  next_fetch_at?: string | null;
  inserted: number;
  skipped: number;
  error: string | null;
}

export interface IngestionResponse {
  results: IngestionResult[];
  inserted: number;
}

export interface PriorEventRef {
  event_id: string;
  date: string | null;
  title: string;
  summary: string;
  entities: string[];
  matched_terms: string[];
}

export interface EventOut {
  dossier_id?: string;
  id: string;
  title: string;
  summary: string;
  domain: string;
  is_demo: boolean;
  generation_method: string;
  model_name: string | null;
  provider: string | null;
  prompt_version: string;
  input_hash: string;
  created_at: string;
  news: NewsOut;
  world?: WorldEventInfo;
  prior_events?: PriorEventRef[];
  background_brief?: string[];
  significance_brief?: string[];
  verification_questions?: string[];
}

export interface EntityInput {
  name: string;
  entity_type: "company" | "product" | "technology" | "person" | "organization" | "other";
}

export interface Claim {
  description: string;
  kind: KnowledgeKind;
  evidence_indices: number[];
}

export interface EvidenceInput {
  quote: string;
  url: string;
  kind: KnowledgeKind;
}

export interface EvidenceOut extends EvidenceInput {
  source_kind: string;
  verification_status: "unverified" | "demo";
}

export interface ImpactInput extends Claim {
  target: string;
  direction: "positive" | "negative" | "mixed" | "unknown";
}

export interface AnalysisOutput {
  summary: string;
  summary_kind: KnowledgeKind;
  summary_evidence_indices?: number[];
  significance?: Claim[];
  background?: Claim[];
  cross_domain?: Claim[];
  verification_questions?: string[];
  entities: EntityInput[];
  changes: Claim[];
  evidence: EvidenceInput[];
  impacts: ImpactInput[];
  uncertainties: string[];
}

export interface DossierCitation {
  position: number;
  evidence_id: string;
  source_name: string;
  role: string;
  published_at: string | null;
  material_id?: string | null;
  material_version?: number | null;
  material_hash?: string | null;
  independence_group: string;
  permission?: { terms_url?: string };
}

export interface AnalysisResponse {
  dossier_id?: string | null;
  dossier_citations?: DossierCitation[];
  dossier_comparison?: Partial<Record<"common" | "conflicts", {
    explanation?: string;
    observations: { quote: string; source: string; url: string; material_id: string }[];
  }[]>>;
  event_id: string;
  is_demo: boolean;
  generation_method: string;
  provider: string | null;
  model_name: string | null;
  prompt_version: string;
  input_hash: string;
  created_at: string;
  analysis: AnalysisOutput;
  evidence: EvidenceOut[];
  limitations: string[];
}

export interface ImpactGraph {
  event_links?: EventLink[];
  event_id: string;
  event_title: string;
  is_demo: boolean;
  prompt_version: string;
  can_build: boolean;
  world?: WorldEventInfo;
  changes: { id: string; description: string; kind: KnowledgeKind; evidence_ids: string[] }[];
  entities: (EntityInput & { id: string })[];
  evidence: (EvidenceOut & { id: string; position: number })[];
  impacts: (Omit<ImpactInput, "evidence_indices"> & {
    id: string;
    target_entity_id: string | null;
    change_ids: string[];
    parent_ids: string[];
    level: "direct" | "indirect" | "unlinked";
    reasoning: string;
    evidence_ids: string[];
    uncertainties: string[];
    origin: "structured" | "shared_evidence" | "unlinked";
    analysis_version: string;
  world?: WorldRelationInfo;
    created_at: string;
  })[];
}

export interface DemoResponse {
  news_id: string;
  event_id: string;
  message: string;
}

export interface StatusResponse {
  phase: string;
  domains: string[];
  llm: { configured: boolean; zero_call_limit?: boolean; provider: string; model: string | null };
  demo_enabled: boolean;
  forecast_engine_enabled: boolean;
  scenario_engine_enabled: boolean;
}
