import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import ScenarioWorkspace, { ScenarioComparison } from "@/components/scenario-workspace";
import ScenarioArchive from "@/components/scenario-archive";
import type { ScenarioVersion } from "@/lib/scenario-types";
import { api, ApiError } from "@/lib/api";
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
  fireEvent.click(screen.getByRole("button", { name: "保存并推演" }));
  await waitFor(() => expect(replace).toHaveBeenCalledWith("/events/test-event/scenarios?branch=branch-one"));
  expect(create).toHaveBeenCalledWith("test-event", { name: "工具不开放", conditions: [{ change_id: "change-one",
    condition: { kind: "occurrence", occurs: false } }] }, expect.any(AbortSignal));
});

it("shows the saved condition, changed path and evidence anchor", () => {
  render(<ScenarioComparison branch={branch} eventPath="/events/test-event" />);
  expect(screen.getByText("假设该变化未发生")).toBeVisible();
  expect(screen.getByText("路径失效 · 1")).toBeVisible();
  expect(screen.getByText("该路径的起点已关闭。")).toBeVisible();
  expect(screen.getAllByRole("link", { name: "引用 [1]" })[0]).toHaveAttribute("href", "/events/test-event/analysis#evidence-1");
});

it("edits all saved conditions in one request and retains the draft on conflict", async () => {
  const combined: Scenario = {...branch, condition:null, original_condition:null, change_id:null, conditions:[
    {condition_id:"a",change_id:"change-one",condition:{kind:"occurrence",occurs:true}},
    {condition_id:"b",change_id:"change-one",condition:{kind:"timing",effective_on:"2027-01-10"}},
  ]};
  vi.spyOn(api,"impacts").mockResolvedValue(graph);
  vi.spyOn(api,"scenarios").mockResolvedValue([combined]);
  vi.spyOn(api,"scenario").mockResolvedValue(combined);
  render(<ScenarioWorkspace eventId={graph.event_id} branchId={branch.id}/>);
  await screen.findByDisplayValue("2027-01-10");
  const update = vi.spyOn(api, "updateScenario").mockRejectedValue(new ApiError("SCENARIO_STALE_REVISION", "分支已有更新", 409));
  fireEvent.change(screen.getByLabelText("假设日期"), { target: { value: "2027-02-01" } });
  fireEvent.click(screen.getByRole("button",{name:"保存并推演"}));
  expect(await screen.findByText(/版本冲突/)).toBeVisible();
  expect(screen.getByDisplayValue("2027-02-01")).toBeVisible();
  expect(update).toHaveBeenCalledTimes(1);
  expect(update).toHaveBeenCalledWith(graph.event_id, branch.id, { name: branch.name, expected_revision: 1, conditions: [
    combined.conditions![0], {...combined.conditions![1],condition:{kind:"timing",effective_on:"2027-02-01"}}
  ] }, expect.any(AbortSignal));
});

it("requires a coherent entire combination before submission and lets users remove draft rows", async () => {
  vi.spyOn(api,"impacts").mockResolvedValue(graph);
  vi.spyOn(api,"scenarios").mockResolvedValue([]);
  const create = vi.spyOn(api,"createScenario");
  render(<ScenarioWorkspace eventId={graph.event_id}/>);
  fireEvent.change(await screen.findByLabelText("分支名称"), {target:{value:"组合"}});
  fireEvent.click(screen.getByRole("button",{name:"添加条件"}));
  fireEvent.change(screen.getByLabelText("假设日期"), {target:{value:"2027-04-01"}});
  expect(screen.getByText(/不能同时设为未发生和指定日期/)).toBeVisible();
  expect(screen.getByRole("button",{name:"保存并推演"})).toBeDisabled();
  fireEvent.click(screen.getByRole("button",{name:"删除条件 2"}));
  expect(screen.getByRole("button",{name:"保存并推演"})).toBeEnabled();
  expect(create).not.toHaveBeenCalled();
});

function version(id: string, rev: number): ScenarioVersion {
  return { version_id:id + rev, scenario_id:id, revision:rev, scenario_name:"分支 " + id, created_at:branch.created_at,
    snapshot_origin:"created", branch_status:"active",baseline_fingerprint:"hash",rules_version:"rules",
    baseline_snapshot:branch.baseline,result_snapshot:branch.result,evidence_snapshot:graph.evidence,
    conditions_snapshot:[{change_id:"change-one", modified_value:{kind:"timing", effective_on:"2027-01-0" + rev}}] };
}
function mockVersions() {
  vi.spyOn(api,"scenarioVersion").mockImplementation(async (id,rev) => version(id,rev));
  vi.spyOn(api,"compareScenarios").mockImplementation(async (_event,l,r) => ({
    comparable:true,same_baseline:true,same_rules:true,left_version_id:l.version_id,right_version_id:r.version_id,
    paths:[{impact_id:"impact-one",left:branch.result.changes[0],right:branch.result.changes[0]}]
  }));
}

it("shows the exact historical snapshot and compares two immutable revisions", async () => {
  vi.spyOn(api,"scenarios").mockResolvedValue([branch]);
  vi.spyOn(api,"scenarioVersions").mockResolvedValue([version(branch.id,1),version(branch.id,2)]);
  const current = vi.spyOn(api,"scenario");
  mockVersions();
  render(<ScenarioArchive eventId={graph.event_id} mode="history" initialBranch={branch.id} initialRevision="1"/>);
  expect(await screen.findByText(/假设发生日期 2027-01-01/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("与另一个历史版本比较"), {target:{value:"2"}});
  expect(await screen.findByText(/假设发生日期 2027-01-02/)).toBeVisible();
  expect(current).not.toHaveBeenCalled();
  expect(screen.getAllByRole("heading",{name:"测试团队"})).toHaveLength(1);
});

it("merges one common path across three branches", async () => {
  vi.spyOn(api,"scenarios").mockResolvedValue(["A","B","C"].map(id => ({...branch,id,name:id})));
  vi.spyOn(api,"scenarioVersions").mockImplementation(async id => [version(id,1)]);
  mockVersions();
  render(<ScenarioArchive eventId={graph.event_id} mode="compare"/>);
  await screen.findByRole("heading",{name:"分支 B · 第 1 版"});
  fireEvent.click(screen.getByText("加入第三个分支"));
  expect(await screen.findByRole("heading",{name:"分支 C · 第 1 版"})).toBeVisible();
  expect(screen.getAllByRole("heading",{name:"测试团队"})).toHaveLength(1);
});
