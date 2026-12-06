import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import InteractiveCausalGraph from "@/components/causal-graph";
import type { ImpactGraph } from "@/lib/types";

const graph: ImpactGraph = {
  event_id: "evt-causal",
  event_title: "测试因果事件",
  is_demo: false,
  prompt_version: "event-analysis-v3.0-causal",
  can_build: false,
  changes: [
    { id: "chg-1", description: "OpenAI 开放蛋白设计模型接口", kind: "inference", evidence_ids: ["ev-1"] },
  ],
  entities: [
    { id: "ent-1", name: "生物医药初创公司", entity_type: "organization" },
    { id: "ent-2", name: "云算力供应商", entity_type: "company" },
  ],
  evidence: [
    { id: "ev-1", position: 0, quote: "GPT-6 demonstrates intrinsic protein-design capabilities.", url: "https://openai.com/news/gpt6", kind: "official_statement", source_kind: "official", verification_status: "unverified" },
  ],
  impacts: [
    {
      id: "imp-direct", target: "生物医药初创公司", target_entity_id: "ent-1", change_ids: ["chg-1"], parent_ids: [],
      level: "direct", description: "早期蛋白候选筛选周期缩短", reasoning: "既往依赖昂贵湿实验 + 本次模型开放 → 筛选成本下降。",
      direction: "positive", kind: "inference", evidence_ids: ["ev-1"], uncertainties: ["若湿实验复现率低则结论反转"],
      origin: "structured", analysis_version: "v1", created_at: "2026-12-06T00:00:00Z",
    },
    {
      id: "imp-indirect", target: "云算力供应商", target_entity_id: "ent-2", change_ids: ["chg-1"], parent_ids: ["imp-direct"],
      level: "indirect", description: "生物计算推理算力订单增加", reasoning: "药企采用率提升 → 推理调用量放大 → 云 GPU 需求增长。",
      direction: "positive", kind: "assumption", evidence_ids: [], uncertainties: ["取决于开源替代模型是否分流"],
      origin: "structured", analysis_version: "v1", created_at: "2026-12-06T00:00:00Z",
    },
  ],
};

it("renders interactive 3-column causal graph and switches reasoning panel on node click", () => {
  render(<InteractiveCausalGraph graph={graph} />);

  // Default inspects first impact node with underlying reasoning & action links
  expect(screen.getByText(/既往依赖昂贵湿实验 \+ 本次模型开放 → 筛选成本下降/)).toBeVisible();
  expect(screen.getByText(/若湿实验复现率低则结论反转/)).toBeVisible();
  expect(screen.getByRole("link", { name: "修改此条件做情景推演 →" })).toHaveAttribute(
    "href",
    "/events/evt-causal/scenarios?change=chg-1",
  );

  // Clicking the second-order indirect node switches the inspection panel
  fireEvent.click(screen.getByText(/云算力供应商 · 正向/));
  expect(screen.getByText(/药企采用率提升 → 推理调用量放大 → 云 GPU 需求增长/)).toBeVisible();
  expect(screen.getByText(/取决于开源替代模型是否分流/)).toBeVisible();
});
