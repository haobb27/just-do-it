import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import ScenarioWorkspace, { ScenarioComparison } from "@/components/scenario-workspace";
import { api } from "@/lib/api";
import type { Scenario } from "@/lib/scenario-types";
import type { ImpactGraph } from "@/lib/types";

const { replace } = vi.hoisted(() => ({ replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));

const graph: ImpactGraph = {
  event_id: "test-event", event_title: "[测试替身] 工具开放", is_demo: true, prompt_version: "test", can_build: false,
  changes: [{ id: "change-one", description: "工具开放", kind: "assumption", evidence_ids: ["evidence-one"] }],
  evidence: [{ id: "evidence-one", position: 0, quote: "演示材料", url: "https://example.invalid/tool", kind: "assumption", source_kind: "demo", verification_status: "demo" }],
  entities: [],
  impacts: [{ id: "impact-one", target: "测试团队", target_entity_id: null, change_ids: ["change-one"], parent_ids: [],
    level: "direct", description: "评测工作或有变化。", reasoning: "依赖工具开放。", direction: "unknown", kind: "inference",
    evidence_ids: ["evidence-one"], uncertainties: [], origin: "structured", analysis_version: "test", created_at: "2026-11-22T09:00:00Z" }],
};
const branch: Scenario = {
  id: "branch-one", event_id: graph.event_id, change_id: "change-one", name: "工具不开放", revision: 1,
  created_at: "2026-11-22T09:00:00Z", updated_at: "2026-11-22T09:00:00Z", baseline_hash: "fixture",
  baseline: { graph, event_input_hash: "test", event_published_at: null, captured_at: "2026-11-22T09:00:00Z" },
  original_condition: { kind: "occurrence", recorded_in_analysis: true, effective_on: null, evidence_ids: ["evidence-one"] },
  condition: { kind: "occurrence", occurs: false },
  result: { engine_version: "test", status: "computed", counts: { unchanged: 0, added: 0, removed: 1, recalculated: 0, unresolved: 0 },
    changes: [{ impact_id: "impact-one", disposition: "removed", change_ids: ["change-one"], active_change_ids: [],
      parent_ids: [], removed_parent_ids: [], evidence_ids: ["evidence-one"], basis: "该路径的起点已关闭。", uncertainties: [] }] },
};

it("creates a branch for the chosen event change", async () => {
  vi.spyOn(api, "impacts").mockResolvedValue(graph);
  vi.spyOn(api, "scenarios").mockResolvedValue([]);
  const create = vi.spyOn(api, "createScenario").mockResolvedValue(branch);
  render(<ScenarioWorkspace eventId={graph.event_id} initialChange="change-one" />);
  fireEvent.change(await screen.findByLabelText("分支名称"), { target: { value: "工具不开放" } });
  fireEvent.click(screen.getByRole("button", { name: "创建并推演" }));
  await waitFor(() => expect(replace).toHaveBeenCalledWith("/events/test-event/scenarios?branch=branch-one"));
  expect(create).toHaveBeenCalledWith("test-event", { name: "工具不开放", change_id: "change-one",
    condition: { kind: "occurrence", occurs: false } }, expect.any(AbortSignal));
});

it("shows the saved condition, changed path and evidence anchor", () => {
  render(<ScenarioComparison branch={branch} eventPath="/events/test-event" />);
  expect(screen.getByText("假设该变化未发生")).toBeVisible();
  expect(screen.getByText("路径失效 · 1")).toBeVisible();
  expect(screen.getByText("该路径的起点已关闭。")).toBeVisible();
  expect(screen.getAllByRole("link", { name: "引用 [1]" })[0]).toHaveAttribute("href", "/events/test-event/analysis#evidence-1");
});

it("reads all conditions without opening the single-condition editor", async () => {
  const combined: Scenario = {...branch, condition:null, original_condition:null, change_id:null, conditions:[
    {condition_id:"a",change_id:"change-one",condition:{kind:"occurrence",occurs:true}},
    {condition_id:"b",change_id:"change-one",condition:{kind:"timing",effective_on:"2027-01-10"}},
  ]};
  vi.spyOn(api,"impacts").mockResolvedValue(graph);
  vi.spyOn(api,"scenarios").mockResolvedValue([combined]);
  vi.spyOn(api,"scenario").mockResolvedValue(combined);
  render(<ScenarioWorkspace eventId={graph.event_id} branchId={branch.id}/>);
  expect(await screen.findByText(/工具开放 · 假设发生日期 2027-01-10/)).toBeVisible();
  expect(screen.getByText(/工具开放 · 假设该变化仍发生/)).toBeVisible();
  expect(screen.queryByRole("button",{name:"保存修改"})).toBeNull();
});
