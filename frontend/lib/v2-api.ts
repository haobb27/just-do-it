/** FutureLens v2.0 API client covering B1 (entities/expansion/world graph), B2 (dossiers/capture/deep analysis), B3 (forecast drafts/check/retrospectives) & BYOK. */
import { request } from "./api";
import type { ImpactGraph, NewsOut } from "./types";

export interface DossierSourcePreview {
  news_id: string;
  source: string;
  role: string;
  origin: string | null;
  url: string;
  published_at: string | null;
  has_page_excerpt: boolean;
}

export interface DossierListItem {
  id: string;
  title: string;
  summary_zh: string | null;
  category: string;
  entities: string[];
  occurred_at: string | null;
  first_seen_at: string | null;
  source_count: number;
  independent_origins: number;
  captured_page_count: number;
  existing_event_id: string | null;
  latest_analysis_event_id: string | null;
  has_analysis: boolean;
  sources_preview: DossierSourcePreview[];
}

export interface DossierListResponse {
  total: number;
  limit: number;
  offset: number;
  items: DossierListItem[];
}

export interface AutoClusterResponse {
  scanned: number;
  clusters_found: number;
  dossiers_created: number;
  dossiers_updated: number;
  articles_linked: number;
  dry_run: boolean;
  dossiers: Array<{
    dossier_id: string | null;
    title: string;
    category: string;
    source_count: number;
    signals: string[];
  }>;
}

export interface CaptureOfficialResponse {
  dossier_id?: string;
  total_members?: number;
  captured: number | boolean;
  cached?: number;
  unsupported?: number;
  failed?: number;
  status?: string;
  excerpt_length?: number;
}

export interface DeepDossierAnalyzeResponse {
  dossier_id: string;
  event_id: string;
  reused: boolean;
  source_count: number;
  captured_pages: number;
  prior_events_count: number;
}

export interface ExpandImpactResponse {
  parent_impact_id: string;
  created_count: number;
  created: Array<{
    impact_id: string;
    target: string;
    target_entity_type: string;
    description: string;
    direction: string;
    kind: string;
    reasoning: string;
    uncertainties: string[];
    verification_question: string;
  }>;
  graph: ImpactGraph;
}

export interface EntityListItem {
  id: string;
  name: string;
  entity_type: string;
  domain: string;
  event_count: number;
  impact_count: number;
  latest_event_at: string | null;
}

export interface EntityListResponse {
  total: number;
  limit: number;
  offset: number;
  items: EntityListItem[];
}

export interface EntityTimelineResponse {
  entity: EntityListItem;
  timeline: Array<{
    event_id: string;
    title: string;
    summary: string;
    domain: string;
    date?: string | null;
    published_at?: string | null;
    source_name: string | null;
    source_url: string | null;
    changes: Array<{ id?: string; description: string; kind: string }>;
    impacts_on_entity: Array<{
      id?: string;
      impact_id?: string;
      description: string;
      direction: string;
      kind: string;
      reasoning: string | null;
    }>;
  }>;
  related_entities: Array<{
    id: string;
    name: string;
    entity_type: string;
    co_occurrences: number;
  }>;
}

export interface ModelPreset {
  id: string;
  label: string;
  provider_name: string;
  base_url: string;
  model: string;
  requires_api_key: boolean;
  recommended_for: string;
}

export interface LlmPresetsResponse {
  server_default: {
    configured: boolean;
    provider: string;
    model: string | null;
  };
  byok_headers: string[];
  presets: ModelPreset[];
}

export interface ConnectionTestResponse {
  ok: boolean;
  model: string;
  base_url: string;
  latency_ms: number;
  error_code?: string;
  detail: string;
}

export interface AutoAnalyzeResponse {
  dry_run: boolean;
  model: string | null;
  byok?: boolean;
  selected: number;
  analyzed: number;
  failed: number;
  candidates?: Array<{
    news_id: string;
    source: string;
    domain: string;
    title: string;
    published_at: string | null;
  }>;
  results: Array<{
    news_id: string;
    title: string;
    status: "succeeded" | "failed";
    event_id?: string;
    error_code?: string;
    detail?: string;
  }>;
}

export interface ForecastSuggestionResponse {
  event_id: string;
  version: string;
  suggestions_count: number;
  saved_count: number;
  suggestions: Array<{
    impact_id: string;
    impact_target: string;
    source_id: string;
    source_name: string;
    source_website: string;
    rule: { metric: string; unit: string; threshold: string; window_days: number };
    rationale: string;
    falsification_note: string;
    draft_id: string | null;
    saved: boolean;
  }>;
}

export interface CheckOutcomeResponse {
  forecast_id: string;
  event_id: string;
  status: string;
  is_due: boolean;
  horizon_start: string;
  deadline: string;
  source_name: string;
  source_website: string;
  rule: { metric: string; unit: string; threshold: string; window_days: number };
  window_total_items: number;
  matched_count: number;
  matched_official_items: Array<{
    news_id: string;
    title: string;
    url: string;
    published_at: string;
    matched_terms: string[];
    relevance_score: number;
    excerpt: string;
  }>;
  suggested_outcome: string;
  suggested_value: string;
  suggested_rationale: string;
  suggested_review_payload: {
    expected_review: number;
    reviewer: string;
    rationale: string;
    reports: Array<{
      report_url: string;
      excerpt: string;
      period_start: string;
      period_end: string;
      available_at: string;
      value: string;
    }>;
    replace_previous: boolean;
    unavailable: boolean;
  };
}

export interface RetrospectiveItem {
  id: string;
  forecast_id: string;
  event_id: string | null;
  event_title: string | null;
  proposition: string | null;
  outcome: string;
  brier_score: number | null;
  error_category: string;
  reviewer: string;
  root_cause: string;
  lesson_learned: string;
  created_at: string | null;
}

export interface RetrospectivesResponse {
  total: number;
  summary: {
    avg_brier_score: number | null;
    scored_count: number;
    by_error_category: Record<string, number>;
  };
  items: RetrospectiveItem[];
}

export interface ForecastOverviewItem {
  id: string;
  event_id: string;
  event_title: string;
  domain: string;
  proposition: string;
  status: string;
  probability: number | null;
  brier_score: number | null;
  outcome: string | null;
  horizon_start: string;
  horizon_end: string;
  source_name: string | null;
}

export interface ForecastOverviewResponse {
  summary: {
    total: number;
    open: number;
    awaiting_review: number;
    resolved: number;
    draft: number;
    avg_brier: number | null;
    scored_count: number;
  };
  items: ForecastOverviewItem[];
}

export interface FeedHighlightItem {
  event_id: string;
  news_id: string;
  dossier_id: string | null;
  title: string;
  summary: string;
  source_name: string;
  source_count: number;
  prior_count: number;
  created_at: string | null;
  impacts_preview: Array<{
    impact_id: string;
    target: string;
    direction: string;
    description: string;
  }>;
}

export interface TranslateBatchResponse {
  scanned: number;
  pending_found: number;
  translated: number;
  model: string | null;
  items: Array<{ news_id: string; source: string; title_zh: string }>;
}

export interface FetchModelsResponse {
  ok: boolean;
  models: string[];
  total: number;
  detail: string;
}

export interface AutoPipelineStatusResponse {
  enabled: boolean;
  configured_interval_minutes: number;
  running: boolean;
  last_run_at: string | null;
  next_run_at: string | null;
  last_result: {
    sources_scanned: number;
    sources_ok: number;
    sources_failed: number;
    inserted: number;
    translated: number;
    dossiers_created: number;
    finished_at: string;
  } | null;
  last_error: string | null;
}

export interface SynthesizeMultiNewsResponse {
  dossier_id: string | null;
  event_id: string;
  title: string;
  reused: boolean;
  source_count: number;
  prior_events_count: number;
}

export interface CuratedFeedItem {
  importance_score: number;
  reason_tag: string;
  reason_note: string;
  dossier_id: string | null;
  dossier_source_count: number;
  news: NewsOut;
}

export interface CuratedFeedResponse {
  selected_date: string;
  is_today: boolean;
  available_dates: string[];
  channel_counts?: Record<string, number>;
  total_scanned: number;
  total_selected: number;
  items: CuratedFeedItem[];
}

export interface MarketQuote {
  ticker: string;
  name_zh: string;
  sector: string;
  price: number | null;
  currency: string;
  change_1d_pct: number | null;
  change_5d_pct: number | null;
}

export interface PredictionCheckItem {
  id: string;
  event_id: string;
  impact_id: string | null;
  event_title: string;
  target: string;
  prediction_text: string;
  direction: string;
  depth_layer: number;
  predicted_probability: number;
  mapped_tickers: Array<{ ticker: string; name_zh: string; sector: string }>;
  baseline_prices: Record<string, { price?: number; currency?: string; name_zh?: string; as_of?: string }>;
  latest_prices: Record<
    string,
    { price?: number; currency?: string; name_zh?: string; change_1d_pct?: number; change_since_pred_pct?: number; as_of?: string }
  >;
  check_interval_days: number;
  next_check_at: string | null;
  last_checked_at: string | null;
  check_count: number;
  status: "tracking" | "verified_hit" | "verified_partial" | "verified_miss" | "inconclusive";
  verdict_summary: string | null;
  matched_evidence: Array<{ news_id: string; source: string; title: string; url: string; published_at: string | null }>;
  days_until_check: number;
  is_due: boolean;
  created_at: string | null;
}

export interface AccuracyChecksResponse {
  summary: {
    total: number;
    tracking: number;
    verified_total: number;
    hit_count: number;
    partial_count: number;
    miss_count: number;
    inconclusive_count: number;
    due_now_count: number;
    accuracy_pct: number | null;
    avg_predicted_probability: number | null;
  };
  items: PredictionCheckItem[];
}

export const v2Api = {
  feedCurated: (
    params: { domain?: string; exclude_aggregators?: boolean; q?: string; date?: string; limit?: number } = {},
    signal?: AbortSignal,
  ) => {
    const sp = new URLSearchParams();
    if (params.domain) sp.set("domain", params.domain);
    if (params.exclude_aggregators !== undefined) sp.set("exclude_aggregators", String(params.exclude_aggregators));
    if (params.q) sp.set("q", params.q);
    if (params.date) sp.set("date", params.date);
    if (params.limit) sp.set("limit", String(params.limit));
    return request<CuratedFeedResponse>(`/feed/curated${sp.toString() ? `?${sp}` : ""}`, { signal });
  },
  feedHighlights: (limit = 3, signal?: AbortSignal) =>
    request<{ items: FeedHighlightItem[] }>(`/feed/highlights?limit=${limit}`, { signal }),
  translateBatch: (body: { limit?: number; exclude_aggregators?: boolean; news_ids?: string[] } = {}) =>
    request<TranslateBatchResponse>("/news/translate-batch", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  teamStatus: (signal?: AbortSignal) =>
    request<{ configured: boolean; unlocked: boolean }>("/team/status", { signal }),
  teamSetup: (key: string) =>
    request<{ configured: boolean; unlocked: boolean }>("/team/setup", {
      method: "POST",
      body: JSON.stringify({ key }),
    }),
  teamVerify: (key: string) =>
    request<{ configured: boolean; unlocked: boolean }>("/team/verify", {
      method: "POST",
      body: JSON.stringify({ key }),
    }),
  teamChangeKey: (old_key: string, new_key: string) =>
    request<{ configured: boolean; unlocked: boolean; changed: boolean }>("/team/change-key", {
      method: "POST",
      body: JSON.stringify({ old_key, new_key }),
    }),
  newsReading: (newsId: string, signal?: AbortSignal) =>
    request<{
      news: import("./types").NewsOut;
      state: string;
      excerpts: Array<{ original: string; zh: string | null }>;
      event_dossiers?: {
        dossiers: Array<{ id: string; title: string; summary_zh: string | null; category: string; existed: boolean }>;
      };
    }>(`/news/${encodeURIComponent(newsId)}/reading`, { signal }),
  dossierDetail: (dossierId: string, signal?: AbortSignal) =>
    request<{
      id: string;
      title: string;
      summary_zh: string | null;
      sources: Array<{
        news_id: string;
        title: string;
        summary: string;
        source: string;
        url: string;
        published_at: string | null;
        fetched_at: string;
      }>;
    }>(`/dossiers/${encodeURIComponent(dossierId)}`, { signal }),
  dossiers: (params: { min_sources?: number; q?: string; has_analysis?: boolean; limit?: number } = {}, signal?: AbortSignal) => {
    const sp = new URLSearchParams();
    if (params.min_sources) sp.set("min_sources", String(params.min_sources));
    if (params.q) sp.set("q", params.q);
    if (params.has_analysis !== undefined) sp.set("has_analysis", String(params.has_analysis));
    if (params.limit) sp.set("limit", String(params.limit));
    return request<DossierListResponse>(`/dossiers${sp.toString() ? `?${sp}` : ""}`, { signal });
  },
  autoCluster: (body: { days?: number; dry_run?: boolean } = {}) =>
    request<AutoClusterResponse>("/dossiers/auto-cluster", { method: "POST", body: JSON.stringify(body) }),
  captureDossierOfficial: (dossierId: string, force = false) =>
    request<CaptureOfficialResponse>(`/dossiers/${encodeURIComponent(dossierId)}/capture-official`, {
      method: "POST",
      body: JSON.stringify({ force }),
    }),
  captureNewsOfficial: (newsId: string, force = false) =>
    request<CaptureOfficialResponse>(`/news/${encodeURIComponent(newsId)}/capture-official?force=${force}`, {
      method: "POST",
    }),
  deepAnalyzeDossier: (dossierId: string, captureOfficial = true) =>
    request<DeepDossierAnalyzeResponse>(`/dossiers/${encodeURIComponent(dossierId)}/deep-analyze`, {
      method: "POST",
      body: JSON.stringify({ capture_official: captureOfficial }),
    }),
  expandImpact: (eventId: string, impactId: string, body: { focus_question?: string; max_children?: number }) =>
    request<ExpandImpactResponse>(`/events/${encodeURIComponent(eventId)}/impacts/${encodeURIComponent(impactId)}/expand`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  entities: (params: { q?: string; entity_type?: string; limit?: number } = {}, signal?: AbortSignal) => {
    const sp = new URLSearchParams();
    if (params.q) sp.set("q", params.q);
    if (params.entity_type) sp.set("entity_type", params.entity_type);
    if (params.limit) sp.set("limit", String(params.limit));
    return request<EntityListResponse>(`/entities${sp.toString() ? `?${sp}` : ""}`, { signal });
  },
  entityTimeline: (entityId: string, signal?: AbortSignal) =>
    request<EntityTimelineResponse>(`/entities/${encodeURIComponent(entityId)}/timeline`, { signal }),
  llmPresets: (signal?: AbortSignal) => request<LlmPresetsResponse>("/llm/presets", { signal }),
  testLlmConnection: (body: { base_url: string; model: string; api_key: string }) =>
    request<ConnectionTestResponse>("/llm/test-connection", { method: "POST", body: JSON.stringify(body) }),
  fetchLlmModels: (body: { base_url: string; api_key: string }) =>
    request<FetchModelsResponse>("/llm/fetch-models", { method: "POST", body: JSON.stringify(body) }),
  autoPipelineStatus: (signal?: AbortSignal) =>
    request<AutoPipelineStatusResponse>("/pipeline/auto", { signal }),
  runAutoPipelineNow: () =>
    request<Record<string, unknown>>("/pipeline/auto/run", { method: "POST" }),
  toggleAutoPipeline: (enabled: boolean) =>
    request<AutoPipelineStatusResponse>(`/pipeline/auto/toggle?enabled=${enabled}`, { method: "POST" }),
  synthesizeMultiNews: (body: { news_ids: string[]; custom_title?: string; focus_question?: string }) =>
    request<SynthesizeMultiNewsResponse>("/predict/synthesize", { method: "POST", body: JSON.stringify(body) }),
  eventMarketContext: (eventId: string, signal?: AbortSignal) =>
    request<{ event_id: string; assets: MarketQuote[] }>(`/events/${encodeURIComponent(eventId)}/market-context`, { signal }),
  accuracyChecks: (status?: string, signal?: AbortSignal) =>
    request<AccuracyChecksResponse>(`/accuracy/checks${status && status !== "all" ? `?status=${encodeURIComponent(status)}` : ""}`, { signal }),
  recordAccuracyCheck: (body: { event_id: string; impact_id?: string; check_interval_days?: number }) =>
    request<{ recorded: number; items: PredictionCheckItem[] }>("/accuracy/checks/record", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  verifyAccuracyCheckNow: (checkId: string) =>
    request<PredictionCheckItem>(`/accuracy/checks/${encodeURIComponent(checkId)}/verify`, { method: "POST" }),
  runDueAccuracyChecks: () =>
    request<{ due_found: number; checked: number }>("/accuracy/checks/run-due", { method: "POST" }),
  autoAnalyzeNews: (body: { max_items?: number; domain?: string; dry_run?: boolean } = {}) =>
    request<AutoAnalyzeResponse>("/news/auto-analyze", { method: "POST", body: JSON.stringify(body) }),
  suggestForecastDrafts: (eventId: string, body: { max_suggestions?: number; save_as_drafts?: boolean } = {}) =>
    request<ForecastSuggestionResponse>(`/events/${encodeURIComponent(eventId)}/forecast-drafts/suggest`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  forecastsOverview: (params: { status?: string; domain?: string } = {}, signal?: AbortSignal) => {
    const sp = new URLSearchParams();
    if (params.status) sp.set("status", params.status);
    if (params.domain) sp.set("domain", params.domain);
    return request<ForecastOverviewResponse>(`/forecasts/overview${sp.toString() ? `?${sp}` : ""}`, { signal });
  },
  checkForecastOutcome: (forecastId: string) =>
    request<CheckOutcomeResponse>(`/forecasts/${encodeURIComponent(forecastId)}/check-outcome`, { method: "POST" }),
  retrospectives: (forecastId?: string, signal?: AbortSignal) =>
    request<RetrospectivesResponse>(
      `/forecasts/retrospectives${forecastId ? `?forecast_id=${encodeURIComponent(forecastId)}` : ""}`,
      { signal },
    ),
  createRetrospective: (
    forecastId: string,
    body: { reviewer: string; error_category: string; root_cause: string; lesson_learned: string },
  ) =>
    request<RetrospectiveItem>(`/forecasts/${encodeURIComponent(forecastId)}/retrospectives`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  submitOutcomeReview: (
    eventId: string,
    forecastId: string,
    body: CheckOutcomeResponse["suggested_review_payload"],
  ) =>
    request(`/events/${encodeURIComponent(eventId)}/forecasts/${encodeURIComponent(forecastId)}/reviews`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  quantRadar: (
    params: {
      days?: number;
      domain?: string;
      market?: string;
      signal_layer?: "all" | "deep_inference" | "news_pulse";
      extra_tickers?: string[];
    } = {},
    signal?: AbortSignal,
  ) => {
    const sp = new URLSearchParams();
    if (params.days) sp.set("days", String(params.days));
    if (params.domain) sp.set("domain", params.domain);
    if (params.market) sp.set("market", params.market);
    if (params.signal_layer) sp.set("signal_layer", params.signal_layer);
    if (params.extra_tickers && params.extra_tickers.length > 0) {
      sp.set("extra_tickers", params.extra_tickers.join(","));
    }
    return request<QuantRadarResponse>(`/quant/radar${sp.toString() ? `?${sp}` : ""}`, { signal });
  },
  quantCatalog: (signal?: AbortSignal) =>
    request<{ total: number; items: Array<{ ticker: string; name_zh: string; sector: string; market: string }> }>(
      "/quant/catalog",
      { signal },
    ),
  quantTickerQuote: (ticker: string, signal?: AbortSignal) =>
    request<{
      ticker: string;
      name_zh: string;
      sector: string;
      currency: string;
      price: number;
      change_1d_pct: number;
      change_5d_pct: number;
      latest_date: string;
    }>(`/quant/ticker-quote?ticker=${encodeURIComponent(ticker)}`, { signal }),
  quantSignals: (params: { days?: number; domain?: string; ticker?: string; limit?: number } = {}, signal?: AbortSignal) => {
    const sp = new URLSearchParams();
    if (params.days) sp.set("days", String(params.days));
    if (params.domain) sp.set("domain", params.domain);
    if (params.ticker) sp.set("ticker", params.ticker);
    if (params.limit) sp.set("limit", String(params.limit));
    return request<{ total: number; days: number; domain: string; items: QuantSignalItem[] }>(
      `/quant/signals${sp.toString() ? `?${sp}` : ""}`,
      { signal },
    );
  },
  quantBacktest: (body: QuantBacktestParams, signal?: AbortSignal) =>
    request<QuantBacktestResponse>("/quant/backtest", {
      method: "POST",
      body: JSON.stringify(body),
      signal,
    }),
  quantCalibration: (includeMarket = true, signal?: AbortSignal) =>
    request<QuantCalibrationProfile>(`/quant/calibration?include_market=${includeMarket}`, { signal }),
  paperPositions: (status?: string, signal?: AbortSignal) =>
    request<PaperPositionsResponse>(
      `/quant/paper-positions${status && status !== "all" ? `?status=${encodeURIComponent(status)}` : ""}`,
      { signal },
    ),
  openPaperPosition: (body: OpenPaperPositionBody) =>
    request<PaperPositionItem>("/quant/paper-positions", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  closePaperPosition: (positionId: string) =>
    request<PaperPositionItem>(`/quant/paper-positions/${encodeURIComponent(positionId)}/close`, {
      method: "POST",
    }),
  deletePaperPosition: (positionId: string) =>
    request<{ deleted: boolean; id: string }>(`/quant/paper-positions/${encodeURIComponent(positionId)}`, {
      method: "DELETE",
    }),
  verifyAccuracyChecksBatch: (limit = 5, includeUndue = true) =>
    request<{ attempted: number; verified: number; decided: number; items: PredictionCheckItem[] }>(
      `/accuracy/checks/verify-batch?limit=${limit}&include_undue=${includeUndue}`,
      { method: "POST" },
    ),
  accuracyLessons: (domain?: string, limit = 8, signal?: AbortSignal) => {
    const sp = new URLSearchParams({ limit: String(limit) });
    if (domain) sp.set("domain", domain);
    return request<EvolutionLessonsResponse>(`/accuracy/lessons?${sp}`, { signal });
  },
  dailyBrief: (signal?: AbortSignal) => request<DailyBriefResponse>("/brief/today", { signal }),
  morningWarmup: (translateLimit = 10, analyzeLimit = 1) =>
    request<{ llm_configured: boolean; translated: number; analyzed: number; checks_verified: number; warnings?: string[] }>(
      `/brief/warmup?translate_limit=${translateLimit}&analyze_limit=${analyzeLimit}`,
      { method: "POST" },
    ),
  localWorkerStatus: (signal?: AbortSignal) => request<LocalWorkerStatus>("/llm/local-worker", { signal }),
  saveLocalWorker: (body: {
    enabled: boolean;
    base_url: string;
    api_key: string;
    model: string;
    auto_translate?: boolean;
    auto_analyze_top?: boolean;
  }) => request<LocalWorkerStatus>("/llm/local-worker", { method: "POST", body: JSON.stringify(body) }),
  clearLocalWorker: () => request<LocalWorkerStatus>("/llm/local-worker", { method: "DELETE" }),
};

export interface QuantSignalItem {
  check_id: string;
  event_id: string;
  news_id?: string | null;
  signal_layer?: "deep_inference" | "news_pulse";
  source_name?: string;
  event_title: string;
  domain: string;
  target: string;
  prediction_text: string;
  ticker: string;
  name_zh: string;
  sector: string;
  direction: string;
  side: "long" | "short" | "neutral";
  depth_layer: number;
  predicted_probability: number;
  conviction_score: number;
  verification_status: string;
  signal_at: string;
  signal_date: string;
}

export interface QuantRadarAsset {
  ticker: string;
  name_zh: string;
  sector: string;
  market?: string;
  is_custom?: boolean;
  price: number | null;
  currency: string;
  change_1d_pct: number | null;
  change_5d_pct: number | null;
  change_20d_pct: number | null;
  sparkline: number[];
  latest_bar_date: string | null;
  net_score: number;
  stance: "bullish" | "bearish" | "contested" | "neutral";
  signal_count: number;
  deep_signal_count?: number;
  deep_net_score?: number;
  deep_stance?: "bullish" | "bearish" | "contested" | "neutral";
  pulse_signal_count?: number;
  pulse_net_score?: number;
  pulse_stance?: "bullish" | "bearish" | "contested" | "neutral";
  bullish_count: number;
  bearish_count: number;
  neutral_count: number;
  avg_probability: number | null;
  top_signals: Array<{
    event_id: string;
    news_id?: string | null;
    signal_layer?: "deep_inference" | "news_pulse";
    source_name?: string;
    event_title: string;
    target: string;
    direction: string;
    side: "long" | "short" | "neutral";
    predicted_probability: number;
    depth_layer: number;
    conviction_score: number;
    signal_date: string;
  }>;
}

export interface QuantRadarResponse {
  as_of: string;
  days: number;
  domain: string;
  signal_layer?: "all" | "deep_inference" | "news_pulse";
  summary: {
    tracked_assets: number;
    active_signal_assets: number;
    total_signals: number;
    deep_signals_total?: number;
    pulse_signals_total?: number;
    bullish_assets: number;
    bearish_assets: number;
    contested_assets: number;
  };
  assets: QuantRadarAsset[];
}

export interface QuantBacktestParams {
  days: number;
  domain: string;
  min_probability: number;
  max_depth: number;
  holding_days: number;
  allow_short: boolean;
  fee_bps: number;
  ticker?: string | null;
  signal_layer?: "all" | "deep_inference" | "news_pulse";
}

export interface QuantTradeRow extends QuantSignalItem {
  status: "settled" | "open" | "pending_market";
  entry_date: string | null;
  entry_price: number | null;
  exit_date: string | null;
  exit_price: number | null;
  holding_bars: number;
  asset_return_pct: number | null;
  raw_return_pct: number | null;
  fee_pct: number;
  net_return_pct: number | null;
  benchmark_pct: number | null;
  alpha_pct: number | null;
}

export interface QuantBacktestResponse {
  as_of: string;
  params: QuantBacktestParams;
  summary: {
    total_signals: number;
    evaluated_trades: number;
    settled_trades: number;
    open_trades: number;
    pending_trades: number;
    win_rate_pct: number | null;
    cumulative_return_pct: number | null;
    benchmark_return_pct: number | null;
    alpha_pct: number | null;
    max_drawdown_pct: number | null;
    avg_trade_return_pct: number | null;
    profit_factor: number | null;
  };
  calibration_buckets: Array<{
    label: string;
    min_prob: number;
    max_prob: number;
    trade_count: number;
    win_rate_pct: number | null;
    avg_return_pct: number | null;
  }>;
  equity_curve: Array<{
    date: string;
    strategy_nav: number;
    benchmark_nav: number;
    trade_count: number;
  }>;
  trades: QuantTradeRow[];
}

export interface CalibrationBucketStat {
  key: string;
  label: string;
  sample_count: number;
  raw_avg_predicted_pct: number | null;
  empirical_hit_rate_pct: number | null;
  calibration_gap_pct: number | null;
  multiplier: number;
  status: "active" | "collecting";
  verdict_zh: string;
}

export interface QuantCalibrationProfile {
  as_of: string;
  prior_weight: number;
  min_active_samples: number;
  sources_breakdown: {
    prediction_checks: number;
    market_trades: number;
    total_observations: number;
  };
  overall: CalibrationBucketStat;
  by_domain: CalibrationBucketStat[];
  by_depth: CalibrationBucketStat[];
}

export interface OpenPaperPositionBody {
  ticker: string;
  side: "long" | "short";
  notional_usd?: number;
  event_id?: string | null;
  event_title?: string | null;
  predicted_probability?: number;
  target_hold_days?: number;
  notes?: string | null;
}

export interface PaperPositionItem {
  id: string;
  event_id: string | null;
  event_title: string;
  ticker: string;
  name_zh: string;
  sector: string;
  currency: string;
  side: "long" | "short";
  notional_usd: number;
  predicted_probability: number;
  target_hold_days: number;
  entry_price: number;
  current_price: number;
  exit_price: number | null;
  pnl_pct: number;
  pnl_usd: number;
  status: "open" | "closed";
  notes: string | null;
  created_at: string | null;
  closed_at: string | null;
}

export interface PaperPositionsResponse {
  as_of: string;
  summary: {
    total_positions: number;
    open_count: number;
    closed_count: number;
    active_notional_usd: number;
    unrealized_pnl_usd: number;
    realized_pnl_usd: number;
    total_pnl_usd: number;
    closed_win_rate_pct: number | null;
  };
  items: PaperPositionItem[];
}

export interface EvolutionLessonItem {
  id: string;
  source: string;
  tag: string;
  status: string;
  domain: string;
  target: string;
  rule: string;
  updated_at: string | null;
}

export interface EvolutionLessonsResponse {
  total: number;
  lessons: EvolutionLessonItem[];
  prompt_rules: string[];
}

export interface LocalWorkerStatus {
  configured: boolean;
  enabled: boolean;
  base_url: string;
  model: string;
  key_masked: string;
  auto_translate: boolean;
  auto_analyze_top: boolean;
}

export interface DailyBriefResponse {
  as_of: string;
  date: string;
  feed: {
    curated_total: number;
    untranslated_count: number;
    analyzed_today_count: number;
    channel_counts: Record<string, number>;
  };
  top_events: Array<{
    event_id: string;
    news_id: string;
    title: string;
    domain: string;
    source_name: string;
    impact_count: number;
    tickers: string[];
    created_at: string | null;
  }>;
  top_signals: Array<{
    ticker: string;
    name_zh: string;
    sector: string;
    price: number | null;
    currency: string;
    change_1d_pct: number | null;
    net_score: number;
    stance: "bullish" | "bearish" | "contested" | "neutral";
    signal_count: number;
  }>;
  portfolio: PaperPositionsResponse["summary"];
  accuracy: AccuracyChecksResponse["summary"] & {
    calibration_multiplier: number;
    calibration_samples: number;
    calibration_status: "active" | "collecting";
    lessons_count: number;
  };
  worker: LocalWorkerStatus;
}
