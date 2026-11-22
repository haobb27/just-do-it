import type { AnalysisResponse, EventOut, NewsOut, SourceOut, StatusResponse } from "@/lib/types";

// Synthetic test fixtures only. Never imported by application code.
export const source: SourceOut = {
  id: "11111111-1111-4111-8111-111111111111", name: "测试官方来源", adapter_type: "rss",
  feed_url: "https://example.com/feed", website_url: "https://example.com", source_kind: "official",
  usage_notes: "仅测试使用", enabled: true, last_fetched_at: null, last_status: null, last_error: null,
};
export const newsItem: NewsOut = {
  id: "22222222-2222-4222-8222-222222222222", source_id: source.id, source_name: source.name,
  source_kind: "official", external_id: "test", title: "测试资讯标题", summary: "测试资讯摘要",
  url: "https://example.com/news", published_at: "2026-11-20T08:00:00Z", fetched_at: "2026-11-20T09:00:00Z",
  domain: "ai", is_demo: false, event_id: null,
};
export const event: EventOut = {
  id: "33333333-3333-4333-8333-333333333333", title: "测试事件", summary: "测试事件摘要", domain: "ai",
  is_demo: false, generation_method: "llm", model_name: "test-model", provider: "test-provider",
  prompt_version: "v1", input_hash: "abc123", created_at: "2026-11-20T10:00:00Z", news: newsItem,
};
export const status: StatusResponse = {
  phase: "phase1", domains: ["ai"], llm: { configured: true, provider: "test-provider", model: "test-model" },
  demo_enabled: true, forecast_engine_enabled: false, scenario_engine_enabled: false,
};
export const analysis: AnalysisResponse = {
  event_id: event.id, is_demo: false, generation_method: "llm", model_name: "test-model", provider: "test-provider",
  prompt_version: "v1", input_hash: "abc123", created_at: event.created_at,
  analysis: {
    summary: "测试结构摘要", summary_kind: "official_statement",
    entities: [{ name: "测试实体", entity_type: "company" }],
    changes: [{ description: "原文所述变化", kind: "fact", evidence_indices: [0] }],
    evidence: [{ quote: "测试原文片段", url: "https://example.com/news", kind: "official_statement" }],
    impacts: [{ target: "测试主体", direction: "mixed", description: "测试推断", kind: "inference", evidence_indices: [0] }],
    uncertainties: ["测试材料尚不完整"],
  },
  evidence: [{ quote: "测试原文片段", url: "https://example.com/news", kind: "official_statement", source_kind: "official", verification_status: "unverified" }],
  limitations: ["仅根据测试原文整理"],
};
