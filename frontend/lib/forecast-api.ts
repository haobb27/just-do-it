import type { EventLink } from "./event-links";
import { request } from "./api";
import type { ScenarioCondition, ScenarioVersion } from "./scenario-types";

export interface ForecastRule { metric: string; unit: string; threshold: string; window_days: number }
export type OfficialReport = { report_url: string; excerpt: string; period_start: string; period_end: string; available_at: string; value: string };
export type HistoricalCase = OfficialReport & { case_id: string; role: "reference" | "holdout" };
export type ForecastStatus = "draft" | "pending_review" | "simulation" | "open" | "awaiting_review" | "resolved" | "undeterminable";
export type ReviewOutcome = "occurred" | "not_occurred" | "uncertain" | "undeterminable";

export interface ArchiveProvenance {
  version: string;
  protocol: string;
  publisher_url: string;
  source_url: string;
  collected_at: string;
  release_count: number;
  reference_count: number;
  holdout_count: number;
  availability_rule: string;
}

export interface ArchiveRelease {
  id: number;
  tag_name: string;
  published_at: string;
  html_url: string;
  url: string;
}

export interface Dataset {
  id: string; name: string; source_id: string; source_name: string; is_demo: boolean; rule: ForecastRule; created_at: string;
  archive?: ArchiveProvenance | null;
}

export interface DatasetDetails extends Dataset { cases: HistoricalCase[]; archive_releases?: ArchiveRelease[] }

export interface ForecastDefinition {
  admission?: {kind: string; paths: {impact_id: string; versions: Record<string, number>; snapshot: {evidence: {id: string; source: string; url: string; quote: string}[]}}[]} | null;
  event_links?: EventLink[];
  world?: {
    domains: string[];
    supporting_impact_ids: string[];
    related_events: { event_id: string; title: string; published_on: string; url: string; evidence_ids: string[] }[];
  };
  event_id: string; impact_id: string; source_id: string; source_name: string; source_website: string; is_demo: boolean;
  rule: ForecastRule; question: string; horizon_start: string; deadline: string; evidence_ids: string[];
  scenario: ({ scenario_id: string; revision: number; baseline_hash: string; version_id?: string; scenario_name?: string } & (
    { change_id: string; condition: ScenarioCondition } |
    { conditions: { condition_id: string; change_id: string; condition: ScenarioCondition }[] }
  )) | null;
}

export interface Estimate {
  status: "estimated" | "insufficient_evidence"; probability: string | null; method: string; model_version: string; reason: string;
  sample_count: number; positive_count: number; sample_case_ids: string[]; observed_from: string | null; observed_until: string | null;
  available_from: string | null; available_until: string | null;
}

export interface ForecastVersion {
  is_pre_window?: boolean;
  version: number; created_at: string; data_cutoff: string; dataset_id: string | null; estimate: Estimate; note: string; brier_score: string | null;
}

export interface ForecastSummary { id: string; definition: ForecastDefinition; probability: string | null; status: ForecastStatus }

export interface Review {
  id: string; sequence: number; reviewed_at: string; reviewer: string; rationale: string; outcome: ReviewOutcome; reports: OfficialReport[];
  replaced_previous: boolean;
}

export interface Forecast extends ForecastSummary { versions: ForecastVersion[]; reviews: Review[]; revisions_open?: boolean }

export interface Backtest {
  id: string; dataset_id: string; cutoff: string; created_at: string; model_version: string; is_demo: boolean; scored_count: number; mean_brier_score: string | null;
  dataset_version?: string | null;
  excluded_not_public: number; interpretation: string;
  baseline?: { method: "fixed_50_percent"; probability: string; scored_count: number; mean_brier_score: string | null };
  rows: { case_id: string; as_of: string; outcome_available_at: string; outcome: boolean; estimate: Estimate; brier_score: string | null }[];
}

export interface ScenarioForecastPathState {
  status: string;
  review_version: number;
  stale: boolean;
  eligible: boolean;
  reasons: string[];
}

export interface ScenarioForecastContext {
  version: ScenarioVersion;
  current_revision: number;
  paths: Record<string, ScenarioForecastPathState>;
}

export interface ForecastCreate { intent?: "draft" | "pending_review" | "publish"; event_link_ids?: string[]; impact_id: string; scenario_id: string | null; scenario_revision?: number | null; source_id: string; rule: ForecastRule; dataset_id: string | null }

export function probabilityText(probability: string | null) {
  return probability === null ? "证据不足，暂无概率" : `${Number((100 * Number(probability)).toFixed(3))}%`;
}

const path = (event: string) => `/events/${encodeURIComponent(event)}/forecasts`;
const detail = (event: string, id: string) => `${path(event)}/${encodeURIComponent(id)}`;
const backtests = (id: string) => `/forecast-datasets/${encodeURIComponent(id)}/backtests`;

function jsonPost(body: unknown, signal?: AbortSignal) {
  return { method: "POST", body: JSON.stringify(body), signal };
}

export const forecastApi = {
  scenarioContext: (event: string, scenarioId: string, revision?: number, signal?: AbortSignal) => {
    const query = revision !== undefined ? `?revision=${revision}` : "";
    return request<ScenarioForecastContext>(`/events/${encodeURIComponent(event)}/scenarios/${encodeURIComponent(scenarioId)}/forecast-context${query}`, { signal });
  },
  advance: (event: string, id: string, action: "submit" | "publish", signal?: AbortSignal) =>
    request<Forecast>(`${detail(event, id)}/workflow/${action}`, {method: "POST", signal}),
  list: (event: string, signal?: AbortSignal) => request<ForecastSummary[]>(path(event), { signal }),
  get: (event: string, id: string, signal?: AbortSignal) => request<Forecast>(detail(event, id), { signal }),
  create: (event: string, body: ForecastCreate, signal?: AbortSignal) => request<Forecast>(path(event), jsonPost(body, signal)),
  revise: (event: string, id: string, body: { expected_version: number; dataset_id: string | null; note: string }, signal?: AbortSignal) =>
    request<Forecast>(`${detail(event, id)}/versions`, jsonPost(body, signal)),
  review: (event: string, id: string, body: { expected_review: number; reviewer: string; rationale: string; reports: OfficialReport[]; replace_previous: boolean; unavailable: boolean }, signal?: AbortSignal) =>
    request<Forecast>(`${detail(event, id)}/reviews`, jsonPost(body, signal)),
  datasets: (demo: boolean, signal?: AbortSignal) => request<Dataset[]>(`/forecast-datasets?is_demo=${demo}`, { signal }),
  dataset: (id: string, signal?: AbortSignal) => request<DatasetDetails>(`/forecast-datasets/${encodeURIComponent(id)}`, { signal }),
  register: (body: unknown, signal?: AbortSignal) => request<Dataset>("/forecast-datasets", jsonPost(body, signal)),
  backtests: (id: string, signal?: AbortSignal) => request<Backtest[]>(backtests(id), { signal }),
  runBacktest: (id: string, cutoff: string, signal?: AbortSignal) => request<Backtest>(backtests(id), jsonPost({ cutoff }, signal)),
};
