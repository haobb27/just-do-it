import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ByokModal from "@/components/byok-modal";
import EntitiesStudio from "@/components/entities-studio";
import IntelligenceFeed from "@/components/intelligence-feed";
import NewsArticleDetail from "@/components/news-article-detail";
import PredictStudio from "@/components/predict-studio";
import { api } from "@/lib/api";
import { clearByokConfig, getByokHeaders } from "@/lib/byok";
import { forecastApi } from "@/lib/forecast-api";
import { v2Api } from "@/lib/v2-api";
import type { ImpactGraph } from "@/lib/types";
import { analysis, event, newsItem } from "./fixtures";

const mockGraph: ImpactGraph = {
  event_id: event.id,
  event_title: event.title,
  is_demo: false,
  prompt_version: "event-analysis-v3.0-causal",
  can_build: false,
  changes: [{ id: "chg-1", description: "原文所述变化", kind: "inference", evidence_ids: ["ev-1"] }],
  entities: [{ id: "ent-1", name: "测试实体", entity_type: "company" }],
  evidence: [{ id: "ev-1", position: 0, quote: "测试原文片段", url: "https://example.com/news", kind: "official_statement", source_kind: "official", verification_status: "unverified" }],
  impacts: [{
    id: "imp-1",
    target: "测试主体",
    target_entity_id: "ent-1",
    description: "测试推断",
    kind: "inference",
    direction: "positive",
    change_ids: ["chg-1"],
    parent_ids: [],
    level: "direct",
    reasoning: "基于背景与变化的直接传导。",
    evidence_ids: ["ev-1"],
    uncertainties: ["若条件反转则失效"],
    origin: "structured",
    analysis_version: "event-analysis-v3.0-causal",
    created_at: event.created_at,
  }],
};

const { push, replace } = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace }),
  useSearchParams: () => new URLSearchParams(`eventId=${event.id}`),
  usePathname: () => "/",
}));

beforeEach(() => {
  push.mockReset();
  replace.mockReset();
  clearByokConfig();
});

describe("FutureLens v2.0 frontend redesign", () => {
  it("renders IntelligenceFeed with FutureLens highlights hero, watchlist radar, and multi-news fusion", async () => {
    vi.spyOn(v2Api, "entities").mockResolvedValue({ total: 0, limit: 10, offset: 0, items: [] });
    vi.spyOn(v2Api, "autoPipelineStatus").mockResolvedValue({
      enabled: true,
      configured_interval_minutes: 30,
      running: false,
      last_run_at: null,
      next_run_at: null,
      last_result: null,
      last_error: null,
    });
    vi.spyOn(v2Api, "feedHighlights").mockResolvedValue({
      items: [{
        event_id: event.id,
        news_id: newsItem.id,
        dossier_id: "dos-1",
        title: "九巨头联署后量子密码迁移声明",
        summary: "跨源印证摘要",
        source_name: "OpenAI News",
        source_count: 3,
        prior_count: 1,
        created_at: event.created_at,
        impacts_preview: [{
          impact_id: "imp-1",
          target: "云基础设施厂商",
          direction: "positive",
          description: "加速密码学升级需求",
        }],
      }],
    });
    vi.spyOn(v2Api, "feedCurated").mockResolvedValue({
      selected_date: "2026-12-09",
      is_today: true,
      available_dates: ["2026-12-09", "2026-12-08"],
      total_scanned: 45,
      total_selected: 1,
      items: [{
        importance_score: 88,
        reason_tag: "多方都在报",
        reason_note: "3 家来源同时报道 · 涉及监管、安全或行业边界变化",
        dossier_id: "dos-1",
        dossier_source_count: 3,
        news: { ...newsItem, event_id: event.id, related_sources: ["TechCrunch"] },
      }],
    });
    vi.spyOn(api, "news").mockResolvedValue({
      items: [{ ...newsItem, event_id: event.id, related_sources: ["TechCrunch"] }],
      total: 1,
      limit: 24,
      offset: 0,
    });
    vi.spyOn(v2Api, "dossiers").mockResolvedValue({
      total: 1,
      limit: 6,
      offset: 0,
      items: [{
        id: "dos-1",
        title: "九巨头联署后量子密码迁移声明",
        summary_zh: "跨源印证",
        category: "ai",
        entities: ["OpenAI", "Anthropic"],
        occurred_at: null,
        first_seen_at: "2026-12-06T00:00:00Z",
        source_count: 3,
        independent_origins: 2,
        captured_page_count: 3,
        existing_event_id: null,
        latest_analysis_event_id: event.id,
        has_analysis: true,
        sources_preview: [],
      }],
    });

    render(<IntelligenceFeed />);
    expect(await screen.findByRole("heading", { name: "今日精选" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /今天 · 12月9日/ })).toBeInTheDocument();
    expect(await screen.findByText(/关键走向聚焦/)).toBeInTheDocument();
    expect(await screen.findByText("云基础设施厂商")).toBeInTheDocument();
    expect(await screen.findByText(newsItem.title)).toBeInTheDocument();
    expect(screen.getByText("多方都在报")).toBeInTheDocument();
    expect(screen.getByText(/值得看：/)).toBeInTheDocument();
    expect(screen.getByText("★ 我的关注雷达")).toBeInTheDocument();
    expect(screen.getByText(`来自 ${newsItem.source_name}`)).toBeInTheDocument();
    expect(screen.getByText(/3 家报道/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "查看未来走向 →" })).toHaveAttribute("href", `/predict?eventId=${event.id}`);
    expect(screen.getByRole("link", { name: newsItem.title })).toHaveAttribute("href", `/news/${newsItem.id}`);

    // Click "+ 合流" to open multi-news convergence tray
    fireEvent.click(screen.getByRole("button", { name: "+ 合流" }));
    expect(screen.getByLabelText("多条新闻合流推演托盘")).toBeInTheDocument();
  });

  it("renders NewsArticleDetail with Chinese translation toggle, source, original link, and impact preview", async () => {
    const translatedNews = {
      ...newsItem,
      event_id: event.id,
      title: "OpenAI launches GPT-6 research preview",
      summary: "Official English summary of GPT-6 preview.",
      translation: {
        status: "translated" as const,
        source_language: "en",
        source_hash: "hash-test-1",
        title_zh: "OpenAI 发布 GPT-6 研究预览版",
        summary_zh: "官方正式公布 GPT-6 研究预览版核心进展。",
        method: "llm:deepseek-chat",
        updated_at: event.created_at,
      },
    };
    vi.spyOn(v2Api, "newsReading").mockResolvedValue({
      news: translatedNews,
      state: "completed",
      excerpts: [],
      event_dossiers: { dossiers: [] },
    });
    vi.spyOn(api, "impacts").mockResolvedValue(mockGraph);
    vi.spyOn(api, "news").mockResolvedValue({
      items: [{ ...newsItem, id: "other-1", title: "关联后续报道测试标题" }],
      total: 1,
      limit: 8,
      offset: 0,
    });

    render(<NewsArticleDetail id={translatedNews.id} />);
    expect(await screen.findByText("OpenAI 发布 GPT-6 研究预览版")).toBeInTheDocument();
    expect(screen.getByText("简要导读")).toBeInTheDocument();
    expect(screen.getByText("中文译文")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "阅读原文 ↗" })).toHaveAttribute("href", translatedNews.url);
    expect(await screen.findByText("关联后续报道测试标题")).toBeInTheDocument();
    expect(await screen.findByText("这件事可能影响谁")).toBeInTheDocument();
    expect(screen.getByText("测试主体")).toBeInTheDocument();

    // Toggle back to English original
    fireEvent.click(screen.getByRole("button", { name: "对照英文原文" }));
    expect(screen.getByText("OpenAI launches GPT-6 research preview")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "切回中文译文" })).toBeInTheDocument();
  });

  it("renders PredictStudio with 3D canvas, built-in news switcher, and B3 forecast draft trigger", async () => {
    vi.spyOn(v2Api, "feedCurated").mockResolvedValue({
      selected_date: "2026-12-09",
      is_today: true,
      available_dates: ["2026-12-09", "2026-12-08"],
      total_scanned: 45,
      total_selected: 1,
      items: [{
        importance_score: 88,
        reason_tag: "多方都在报",
        reason_note: "3 家来源同时报道 · 涉及监管、安全或行业边界变化",
        dossier_id: "dos-1",
        dossier_source_count: 3,
        news: { ...newsItem, event_id: event.id, related_sources: ["TechCrunch"] },
      }],
    });
    vi.spyOn(api, "news").mockResolvedValue({ items: [{ ...newsItem, event_id: event.id }], total: 1, limit: 80, offset: 0 });
    vi.spyOn(v2Api, "dossiers").mockResolvedValue({ total: 0, limit: 30, offset: 0, items: [] });
    vi.spyOn(api, "event").mockResolvedValue(event);
    vi.spyOn(api, "analysis").mockResolvedValue(analysis);
    vi.spyOn(api, "impacts").mockResolvedValue(mockGraph);
    vi.spyOn(v2Api, "eventMarketContext").mockResolvedValue({ event_id: event.id, assets: [] });
    vi.spyOn(forecastApi, "list").mockResolvedValue([]);
    const suggestSpy = vi.spyOn(v2Api, "suggestForecastDrafts").mockResolvedValue({
      event_id: event.id,
      version: "forecast-suggest-v1.0",
      suggestions_count: 1,
      saved_count: 1,
      suggestions: [],
    });

    render(<PredictStudio />);
    expect(await screen.findByLabelText("3D 未来走向图画布")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "全览" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "聚焦选中" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /拖动平移/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /导出走向图/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /多事件合流/ })).toBeInTheDocument();
    expect(await screen.findByText("这次具体变了什么")).toBeInTheDocument();

    // Open built-in news switcher right inside Prediction Studio
    fireEvent.click(screen.getByRole("button", { name: /切换新闻/ }));
    expect(await screen.findByPlaceholderText("搜一条新闻或热议事件…")).toBeInTheDocument();

    // Trigger AI forecast draft suggestion
    fireEvent.click(screen.getByRole("button", { name: "+ 记一条后续看点" }));
    await waitFor(() => expect(suggestSpy).toHaveBeenCalledWith(event.id, { max_suggestions: 2, save_as_drafts: true }));
  });

  it("persists BYOK credentials locally in browser and produces X-LLM headers without server storage", async () => {
    vi.spyOn(v2Api, "llmPresets").mockResolvedValue({
      server_default: { configured: true, provider: "openai-compatible", model: "deepseek-chat" },
      byok_headers: ["X-LLM-Base-URL", "X-LLM-API-Key", "X-LLM-Model"],
      presets: [{
        id: "qwen-plus",
        label: "通义千问 Qwen-Plus",
        provider_name: "阿里云百炼",
        base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
        model: "qwen-plus",
        requires_api_key: true,
        recommended_for: "中文理解",
      }],
    });
    vi.spyOn(v2Api, "testLlmConnection").mockResolvedValue({
      ok: true,
      model: "qwen-plus",
      base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
      latency_ms: 142,
      detail: "连接正常",
    });
    vi.spyOn(v2Api, "fetchLlmModels").mockResolvedValue({
      ok: true,
      models: ["deepseek-v4-pro", "deepseek-flash"],
      total: 2,
      detail: "已实时拉取 2 个可用模型",
    });

    const onClose = vi.fn();
    render(<ByokModal open={true} onClose={onClose} />);
    fireEvent.click(await screen.findByText("通义千问 Qwen-Plus"));
    fireEvent.change(screen.getByPlaceholderText("sk-..."), { target: { value: "sk-local-only-demo" } });
    fireEvent.click(screen.getByRole("button", { name: /拉取平台最新模型/ }));
    expect(await screen.findByRole("button", { name: "deepseek-v4-pro" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "测试连通性" }));
    expect(await screen.findByText(/142ms/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "保存并生效" }));
    expect(getByokHeaders()).toEqual({
      "X-LLM-Base-URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
      "X-LLM-Model": "qwen-plus",
      "X-LLM-API-Key": "sk-local-only-demo",
    });
  });

  it("renders EntitiesStudio index and chronological timeline", async () => {
    vi.spyOn(v2Api, "entities").mockResolvedValue({
      total: 1,
      limit: 60,
      offset: 0,
      items: [{
        id: "ent-openai",
        name: "OpenAI",
        entity_type: "company",
        domain: "ai",
        event_count: 4,
        impact_count: 3,
        latest_event_at: "2026-12-06T00:00:00Z",
      }],
    });
    vi.spyOn(v2Api, "entityTimeline").mockResolvedValue({
      entity: {
        id: "ent-openai",
        name: "OpenAI",
        entity_type: "company",
        domain: "ai",
        event_count: 4,
        impact_count: 3,
        latest_event_at: "2026-12-06T00:00:00Z",
      },
      timeline: [{
        event_id: event.id,
        title: "OpenAI 联合发布 PQC 声明",
        summary: "摘要",
        domain: "ai",
        published_at: "2026-12-06T00:00:00Z",
        source_name: "OpenAI News",
        source_url: "https://openai.com/index/pqc",
        changes: [],
        impacts_on_entity: [],
      }],
      related_entities: [{ id: "ent-anth", name: "Anthropic", entity_type: "company", co_occurrences: 2 }],
    });

    render(<EntitiesStudio />);
    expect(await screen.findByText("OpenAI 联合发布 PQC 声明")).toBeInTheDocument();
    expect(screen.getByText("Anthropic (2)")).toBeInTheDocument();
  });
});
