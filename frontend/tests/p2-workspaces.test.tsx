import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import ForecastCenterWorkspace from "@/components/forecast-center";
import ReviewQueueWorkspace from "@/components/review-queue";
import * as apiModule from "@/lib/api";
import { forecastApi, type ForecastOverviewResponse, type ReviewQueueResponse } from "@/lib/forecast-api";

const queueResponse: ReviewQueueResponse = {
  counts: { pending: 1, stale: 0, supported: 2, other_reviewed: 1, total: 4 },
  items: [{
    event_id: "evt-1",
    event_title: "GPT-6 蛋白质设计发布",
    event_domain: "ai",
    event_created_at: "2026-12-06T12:00:00Z",
    is_demo: false,
    impact_id: "imp-1",
    target: "生物医药研发团队",
    description: "早期蛋白设计筛选周期可能缩短",
    level: "direct",
    reasoning: "官方称模型具备内在蛋白设计能力。",
    uncertainties: ["尚缺第三方湿实验复现数据"],
    status: "PENDING_REVIEW",
    version: 0,
    stale: false,
    eligible: false,
    fingerprint: "a".repeat(64),
    evidence_gaps: ["模型提示的不确定性：尚缺第三方湿实验复现数据"],
    snapshot: {
      event_title: "GPT-6 蛋白质设计发布",
      changes: [],
      path: [],
      evidence: [{ id: "ev-1", news_id: "news-1", source: "OpenAI News", url: "https://openai.com/news/test", quote: "GPT-6 models demonstrate intrinsic protein-design capabilities." }],
    },
  }],
};

const overviewResponse: ForecastOverviewResponse = {
  summary: {
    total: 2, draft: 0, open: 0, simulation: 0, awaiting_review: 1, resolved: 1,
    undeterminable: 0, scored_count: 1, mean_brier_score: "0.040000", baseline_50_brier_score: "0.250000", occurred_count: 1,
  },
  by_domain: [{ domain: "ai", total: 2, open: 0, awaiting_review: 1, resolved: 1, scored_count: 1, mean_brier_score: "0.040000" }],
  calibration_bins: [
    { label: "0%–20%", low: 0, high: 0.2, count: 0, avg_predicted: null, observed_rate: null },
    { label: "20%–40%", low: 0.2, high: 0.4, count: 0, avg_predicted: null, observed_rate: null },
    { label: "40%–60%", low: 0.4, high: 0.6, count: 0, avg_predicted: null, observed_rate: null },
    { label: "60%–80%", low: 0.6, high: 0.8, count: 0, avg_predicted: null, observed_rate: null },
    { label: "80%–100%", low: 0.8, high: 1.0, count: 1, avg_predicted: "0.8000", observed_rate: "1.0000" },
  ],
  due_queue: [{
    id: "fc-due", event_id: "evt-1", event_title: "测试事件", event_domain: "ai", is_demo: false,
    question: "官方窗口内发布数是否达到 1 次？", status: "awaiting_review", is_conditional: false,
    scenario_name: null, scenario_revision: null, probability: "0.60000", brier_score: null,
    outcome: null, horizon_start: "2026-11-01T00:00:00Z", deadline: "2026-11-08T00:00:00Z",
    source_name: "OpenAI News", version_count: 1, latest_note: "初次预测",
  }],
  items: [{
    id: "fc-res", event_id: "evt-1", event_title: "测试事件", event_domain: "ai", is_demo: false,
    question: "已核验命题是否达标？", status: "resolved", is_conditional: false,
    scenario_name: null, scenario_revision: null, probability: "0.80000", brier_score: "0.040000",
    outcome: "occurred", horizon_start: "2026-10-01T00:00:00Z", deadline: "2026-10-08T00:00:00Z",
    source_name: "OpenAI News", version_count: 1, latest_note: "初次预测",
  }],
};

describe("P2 ReviewQueue and ForecastCenter workspaces", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders review queue gaps and submits explicit human review", async () => {
    vi.spyOn(forecastApi, "reviewQueue").mockResolvedValue(queueResponse);
    const reqSpy = vi.spyOn(apiModule, "request").mockResolvedValue({});

    render(<ReviewQueueWorkspace />);

    expect(await screen.findByText(/生物医药研发团队 · 早期蛋白设计筛选周期可能缩短/)).toBeVisible();
    expect(screen.getByText(/尚缺第三方湿实验复现数据/)).toBeVisible();

    fireEvent.change(screen.getByLabelText("统一审核人署名"), { target: { value: "项目审核员" } });
    fireEvent.click(screen.getByRole("button", { name: "依据不足" }));
    expect(screen.getByRole("button", { name: "保存人工裁决" })).toBeDisabled();

    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "保存人工裁决" }));

    await waitFor(() => expect(reqSpy).toHaveBeenCalledTimes(1));
    expect(reqSpy).toHaveBeenCalledWith(
      "/events/evt-1/impacts/imp-1/reviews",
      expect.objectContaining({
        method: "POST",
        body: expect.stringContaining('"decision":"INSUFFICIENT_EVIDENCE"'),
      }),
    );
  });

  it("renders forecast center KPIs, due verification queue, and calibration stats", async () => {
    vi.spyOn(forecastApi, "overview").mockResolvedValue(overviewResponse);

    render(<ForecastCenterWorkspace />);

    expect(await screen.findByText(/0\.040000（50% 基准 0\.250000）/)).toBeVisible();
    expect(screen.getByText(/已到期 · 待核验队列（1）/)).toBeVisible();
    expect(screen.getByRole("link", { name: "录入官方核验" })).toHaveAttribute("href", "/events/evt-1/forecasts?forecast=fc-due");
    expect(screen.getByText("80.0%")).toBeVisible();
    expect(screen.getByText("100.0%")).toBeVisible();
  });
});
