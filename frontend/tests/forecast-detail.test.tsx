import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { forecastApi } from "@/lib/forecast-api";
import { ApiError } from "@/lib/api";
import ForecastDetail from "@/components/forecast-detail";
import type { Forecast } from "@/lib/forecast-api";
import type { ImpactGraph } from "@/lib/types";

const graph: ImpactGraph = {
  event_id: "event", event_title: "演示", is_demo: true, prompt_version: "test", can_build: false,
  changes: [], entities: [], impacts: [], evidence: [],
};
const base: Forecast = {
  id: "prediction", probability: "0.60000", status: "resolved",
  definition: { event_id: "event", impact_id: "impact", source_id: "source", source_name: "测试来源", source_website: "https://example.invalid/",
    is_demo: true, rule: { metric: "发布数", unit: "次", threshold: "1", window_days: 2 }, question: "完整窗口内公告是否达到 1 次？",
    horizon_start: "2026-02-02T00:00:00Z", deadline: "2026-02-04T00:00:00Z", evidence_ids: [], scenario: null },
  versions: [{ version: 1, created_at: "2026-02-01T12:00:00Z", data_cutoff: "2026-02-01T12:00:00Z", dataset_id: null,
    note: "初次预测", brier_score: "0.160000", estimate: { probability: "0.60000", status: "estimated", sample_count: 5,
      positive_count: 3, method: "empirical_frequency", model_version: "test-v1", reason: "同口径案例基准频率。",
      sample_case_ids: [], observed_from: null, observed_until: null, available_from: null, available_until: null } }],
  reviews: [{ id: "review", sequence: 1, reviewed_at: "2026-02-04T12:00:00Z", reviewer: "测试核验",
    rationale: "完整窗口已核对。", outcome: "occurred", reports: [], replaced_previous: false }],
};

it("keeps a pending question unpublished and shows the admission failure reason", async () => {
  vi.spyOn(forecastApi,"advance").mockRejectedValueOnce(new ApiError("insufficient_evidence","当前路径尚无人工支持裁决",422));
  render(<ForecastDetail forecast={{...base,status:"pending_review",reviews:[],versions:[],probability:null}}
    graph={graph} datasets={[]} eventPath="/events/event" onChange={() => {}}/>);
  expect(screen.getByText(base.definition.question)).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:"核验并正式发布"}));
  expect(await screen.findByText("预测准入失败")).toBeVisible();
  expect(screen.getByText("当前路径尚无人工支持裁决")).toBeVisible();
});

it("renders version probability, score, and reviewed outcome", () => {
  render(<ForecastDetail forecast={base} graph={graph} datasets={[]} eventPath="/events/event" onChange={() => {}} />);
  expect(screen.getByText("版本 1 · 60%")).toBeVisible();
  expect(screen.getByText("布里尔分数（Brier Score） · 0.160000")).toBeVisible();
  expect(screen.getByText("已达标 · 测试核验")).toBeVisible();
});

it("identifies a conditional forecast and renders an empty probability as insufficient", () => {
  const condition: Forecast = { ...base, probability: null, status: "open", reviews: [], versions: [],
    definition: { ...base.definition, scenario: { scenario_id: "scenario", revision: 2, baseline_hash: "baseline",
      change_id: "change", condition: { kind: "occurrence", occurs: false } } } };
  render(<ForecastDetail forecast={condition} graph={graph} datasets={[]} eventPath="/events/event" onChange={() => {}} />);
  expect(screen.getByText("证据不足，暂无概率")).toBeVisible();
  expect(screen.getByText("冻结版本 2 · 假设未发生")).toBeVisible();
  expect(screen.getByRole("link", { name: "查看关联假设" })).toHaveAttribute("href", "/events/event/scenarios?branch=scenario");
});
