import type {
  AnalysisResponse, DataMode, DemoResponse, ErrorEnvelope, EventOut,
  ImpactGraph, IngestionResponse, NewsPage, SourceOut, StatusResponse,
} from "./types";

import type { Scenario, ScenarioCondition, ScenarioSummary, ConditionInput, VersionSummary, ScenarioVersion, VersionComparison } from "./scenario-types";
import { getByokHeaders } from "./byok";
import { getTeamHeaders } from "./team-auth";

const API_ROOT = "/api/v1";

export class ApiError extends Error {
  constructor(
    public readonly code: string,
    message: string,
    public readonly status = 0,
    public readonly requestId: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function isErrorEnvelope(value: unknown): value is ErrorEnvelope {
  if (typeof value !== "object" || value === null || !("error" in value)) return false;
  const error = value.error;
  return typeof error === "object" && error !== null &&
    "code" in error && typeof error.code === "string" &&
    "message" in error && typeof error.message === "string" &&
    "request_id" in error && typeof error.request_id === "string";
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const deadline = AbortSignal.timeout(185_000);
  const signal = init.signal ? AbortSignal.any([init.signal, deadline]) : deadline;
  try {
    const response = await fetch(`${API_ROOT}${path}`, {
      ...init,
      signal,
      cache: "no-store",
      headers: {
        Accept: "application/json",
        ...(init.body ? { "Content-Type": "application/json" } : {}),
        ...getByokHeaders(),
        ...getTeamHeaders(),
        ...(init.headers as Record<string, string> | undefined),
      },
    });
    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      throw new ApiError(
        response.ok ? "INVALID_RESPONSE" : "HTTP_ERROR",
        response.ok ? "服务返回了无法读取的数据，请重试。" : `服务请求失败（HTTP ${response.status}），请重试。`,
        response.status,
        response.headers.get("x-request-id"),
      );
    }
    if (!response.ok) {
      if (isErrorEnvelope(payload)) {
        throw new ApiError(payload.error.code, payload.error.message, response.status, payload.error.request_id);
      }
      throw new ApiError("HTTP_ERROR", `服务请求失败（HTTP ${response.status}），请重试。`, response.status);
    }
    return payload as T;
  } catch (error) {
    if (init.signal?.aborted) throw error;
    if (deadline.aborted) throw new ApiError("TIMEOUT", "请求超时。请刷新确认当前结果，再决定是否重试。后台操作可能仍在进行。");
    if (error instanceof ApiError) throw error;
    throw new ApiError("NETWORK_ERROR", "无法连接服务，请检查网络及后端服务后重试。");
  }
}

export interface NewsQuery {
  data_mode?: DataMode;
  source_id?: string;
  source_kind?: string;
  scope?: "all";
  domain?: string;
  q?: string;
  signal?: "all" | "high";
  dedup?: boolean;
  exclude_aggregators?: boolean;
  order?: "published";
  limit?: number;
  offset?: number;
}

export const api = {
  worldEvents: (domain: string, offset: number, signal?: AbortSignal) =>
    request<EventOut[]>(`/world/events?offset=${offset}${domain ? `&domain=${encodeURIComponent(domain)}` : ""}`, { signal }),
  sources: (signal?: AbortSignal) => request<SourceOut[]>("/sources", { signal }),
  status: (signal?: AbortSignal) => request<StatusResponse>("/status", { signal }),
  news: (query: NewsQuery = {}, signal?: AbortSignal) => {
    const params = new URLSearchParams({
      data_mode: query.data_mode ?? "all",
      limit: String(query.limit ?? 20),
      offset: String(query.offset ?? 0),
    });
    if (query.scope) params.set("scope", query.scope);
    if (query.domain) params.set("domain", query.domain);
    if (query.q) params.set("q", query.q);
    if (query.signal) params.set("signal", query.signal);
    if (query.dedup) params.set("dedup", "true");
    if (query.exclude_aggregators) params.set("exclude_aggregators", "true");
    if (query.order) params.set("order", query.order);
    if (query.source_kind) params.set("source_kind", query.source_kind);
    if (query.source_id) params.set("source_id", query.source_id);
    return request<NewsPage>(`/news?${params}`, { signal });
  },
  ingest: (sourceIds?: string[], signal?: AbortSignal) => request<IngestionResponse>("/ingestions", {
    method: "POST", body: JSON.stringify(sourceIds?.length ? { source_ids: sourceIds } : {}), signal,
  }),
  demo: (signal?: AbortSignal) => request<DemoResponse>("/demo", { method: "POST", body: "{}", signal }),
  analyze: (id: string, signal?: AbortSignal) => request<EventOut>(`/news/${encodeURIComponent(id)}/analyze`, { method: "POST", signal }),
  event: (id: string, signal?: AbortSignal) => request<EventOut>(`/events/${encodeURIComponent(id)}`, { signal }),
  impacts: (id: string, signal?: AbortSignal) => request<ImpactGraph>(`/events/${encodeURIComponent(id)}/impacts`, { signal }),
  buildImpacts: (id: string, signal?: AbortSignal) => request<ImpactGraph>(`/events/${encodeURIComponent(id)}/impacts`, { method: "POST", signal }),
  scenarios: (id: string, signal?: AbortSignal) => request<ScenarioSummary[]>(`/events/${encodeURIComponent(id)}/scenarios`, { signal }),
  scenario: (id: string, branch: string, signal?: AbortSignal) => request<Scenario>(`/events/${encodeURIComponent(id)}/scenarios/${encodeURIComponent(branch)}`, { signal }),
  createScenario: (id: string, input: { name: string; change_id: string; condition: ScenarioCondition } | { name: string; conditions: ConditionInput[] }, signal?: AbortSignal) => request<Scenario>(`/events/${encodeURIComponent(id)}/scenarios`, { method: "POST", body: JSON.stringify(input), signal }),
  updateScenario: (id: string, branch: string, input: { name: string; condition: ScenarioCondition; revision: number } | { name: string; conditions: ConditionInput[]; expected_revision: number }, signal?: AbortSignal) => request<Scenario>(`/events/${encodeURIComponent(id)}/scenarios/${encodeURIComponent(branch)}`, { method: "PATCH", body: JSON.stringify(input), signal }),
  scenarioVersions: (id: string, signal?: AbortSignal) => request<VersionSummary[]>(`/scenarios/${encodeURIComponent(id)}/versions`, { signal }),
  scenarioVersion: (id: string, rev: number, signal?: AbortSignal) => request<ScenarioVersion>(`/scenarios/${encodeURIComponent(id)}/versions/${rev}`, { signal }),
  compareScenarios: (eventId: string, left: VersionSummary, right: VersionSummary, signal?: AbortSignal) => {
    const params = new URLSearchParams({ left_id: left.scenario_id, left_revision: String(left.revision), right_id: right.scenario_id, right_revision: String(right.revision) });
    return request<VersionComparison>(`/events/${encodeURIComponent(eventId)}/scenarios/compare?${params}`, { signal });
  },
  archiveScenario: (id: string, branch: string, revision: number, signal?: AbortSignal) => request<{ archived: boolean }>(`/events/${encodeURIComponent(id)}/scenarios/${encodeURIComponent(branch)}?revision=${revision}`, { method: "DELETE", signal }),
  analysis: (id: string, signal?: AbortSignal) => request<AnalysisResponse>(`/events/${encodeURIComponent(id)}/analysis`, { signal }),
};

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "LLM_NOT_CONFIGURED") return "模型尚未配置，当前不能分析资讯。请由服务管理员配置后端模型后重试；系统不会使用演示结果替代。";
    if (error.code === "DEMO_ANALYSIS_FORBIDDEN") return "演示资讯不能调用模型分析。请查看已关联的自编演示事件；演示内容不是真实模型输出。";
    if (error.code === "SCENARIO_NOT_FOUND") return error.message;
    if (error.status === 404) return "未找到这条资讯、事件或分析，可能已被移除。可以重试，或返回资讯仪表盘。";
    return error.message;
  }
  return "请求未完成，请重试。";
}
