import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import ImpactGraphPanel from "@/components/impact-graph";
import { api } from "@/lib/api";
import type { ImpactGraph } from "@/lib/types";

const graph: ImpactGraph = {
  event_id: "test-event", event_title: "测试事件", is_demo: true, prompt_version: "test-prompt", can_build: false,
  changes: [{ id: "change-1", description: "测试：评测工具开放", kind: "assumption", evidence_ids: ["evidence-1"] }],
  entities: [{ id: "entity-1", name: "测试开发团队", entity_type: "organization" }],
  evidence: [{ id: "evidence-1", position: 0, quote: "测试原文", url: "https://example.invalid/news", kind: "assumption", source_kind: "demo", verification_status: "demo" }],
  impacts: [{
    id: "path-direct", target: "测试开发团队", target_entity_id: "entity-1", change_ids: ["change-1"], parent_ids: [],
    level: "direct", description: "可能减少重复搭建。", reasoning: "若组件可以复用。", direction: "positive",
    kind: "inference", evidence_ids: ["evidence-1"], uncertainties: ["使用条款待核对。"], origin: "structured",
    analysis_version: "event-impact-v1", created_at: "2026-11-22T11:00:00Z",
  }, {
    id: "path-indirect", target: "测试发布流程", target_entity_id: null, change_ids: ["change-1"], parent_ids: ["path-direct"],
    level: "indirect", description: "发布周期可能缩短。", reasoning: "若重复工作实际减少。", direction: "unknown",
    kind: "assumption", evidence_ids: [], uncertainties: ["上游关系尚待核验。"], origin: "structured",
    analysis_version: "event-impact-v1", created_at: "2026-11-22T11:00:00Z",
  }],
};

it("renders direct and indirect impacts with separate citations and anchors", async () => {
  vi.spyOn(api, "impacts").mockResolvedValue(graph);
  render(<ImpactGraphPanel eventId={graph.event_id} />);

  const panel = await screen.findByRole("region", { name: "事件影响关系" });
  expect(await within(panel).findByText("间接推断 · 方向不明")).toBeVisible();
  expect(within(panel).getByText("直接影响 · 正向")).toBeVisible();
  expect(within(panel).getByRole("link", { name: "上游影响 1" })).toHaveAttribute("href", "#impact-path-direct");
  expect(within(panel).getAllByRole("link", { name: "变化 1" })[0]).toHaveAttribute("href", "#change-change-1");
  expect(within(panel).getAllByRole("link", { name: "引用 [1]" })[0]).toHaveAttribute("href", "/events/test-event/analysis#evidence-1");
  expect(within(panel).getByText("上游关系尚待核验。")).toBeVisible();
});

it("organizes historical relations once on request and refreshes from GET", async () => {
  const read = vi.spyOn(api, "impacts")
    .mockResolvedValueOnce({ ...graph, impacts: [], can_build: true })
    .mockResolvedValue(graph);
  const build = vi.spyOn(api, "buildImpacts").mockResolvedValue(graph);
  render(<ImpactGraphPanel eventId={graph.event_id} />);

  const button = await screen.findByRole("button", { name: "整理影响关系" });
  expect(build).not.toHaveBeenCalled();
  fireEvent.click(button);
  expect(await screen.findByText("直接影响 · 正向")).toBeVisible();
  expect(build).toHaveBeenCalledTimes(1);
  expect(read).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole("button", { name: "整理影响关系" })).not.toBeInTheDocument();
});
