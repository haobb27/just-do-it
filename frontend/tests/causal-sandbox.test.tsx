import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import CausalSandbox from "@/components/causal-sandbox";
import { api } from "@/lib/api";
import type { EventOut, ImpactGraph } from "@/lib/types";
import { event as baseEvent } from "./fixtures";

const richEvent: EventOut = {
  ...baseEvent,
  prior_events: [
    { event_id: "prior-1", date: "2026-11-20", title: "OpenAI 与 Cisco 联合发布安全运行时", summary: "过往安全布局", entities: ["OpenAI"], matched_terms: ["OpenAI"] },
  ],
  background_brief: ["ECC 256-bit 长期是 TLS 默认基线。"],
  significance_brief: ["前沿实验室借安全议程强化标准制定权。"],
  verification_questions: ["2027 年 6 月前 NIST 是否发布 256-bit ECC 迁移建议？"],
};

const graph: ImpactGraph = {
  event_id: richEvent.id,
  event_title: richEvent.title,
  is_demo: false,
  prompt_version: "event-analysis-v3.0-causal",
  can_build: false,
  changes: [{ id: "chg-1", description: "模型披露密码学弱点", kind: "inference", evidence_ids: ["ev-1"] }],
  entities: [{ id: "ent-1", name: "云厂商与 CA 机构", entity_type: "organization" }],
  evidence: [{ id: "ev-1", position: 0, quote: "ECC 256 bit weakened", url: "https://example.com/ecc", kind: "inference", source_kind: "aggregator", verification_status: "unverified" }],
  impacts: [{
    id: "imp-1", target: "云厂商与 CA 机构", target_entity_id: "ent-1", change_ids: ["chg-1"], parent_ids: [],
    level: "direct", description: "后量子密钥迁移提前排期", reasoning: "既往依赖 ECC + 本次披露 → 合规加速切换。",
    direction: "mixed", kind: "inference", evidence_ids: ["ev-1"], uncertainties: ["若官方未公布技术细节则放缓"],
    origin: "structured", analysis_version: "v1", created_at: "2026-12-06T00:00:00Z",
  }],
};

describe("Obsidian-style CausalSandbox", () => {
  afterEach(() => { vi.restoreAllMocks(); });

  it("renders briefing drawer, toggles live M3 simulation mode, and saves a branch", async () => {
    const createSpy = vi.spyOn(api, "createScenario").mockResolvedValue({
      id: "new-branch-1", event_id: richEvent.id, change_id: "chg-1", name: "沙盘推演", revision: 1,
      created_at: "2026-12-06T00:00:00Z", updated_at: "2026-12-06T00:00:00Z", baseline_hash: "h",
      baseline: { graph, event_input_hash: "h", event_published_at: null, captured_at: "2026-12-06T00:00:00Z" },
      original_condition: null, condition: null, result: { engine_version: "v2", status: "computed", changes: [], counts: { unchanged: 0, added: 0, removed: 1, recalculated: 0, unresolved: 0 } },
    });

    render(<CausalSandbox event={richEvent} graph={graph} />);

    // Default drawer shows 5-step deep reasoning briefing
    expect(screen.getByText("ECC 256-bit 长期是 TLS 默认基线。")).toBeVisible();
    expect(screen.getByText("前沿实验室借安全议程强化标准制定权。")).toBeVisible();

    // Switch to live simulation mode and flip change node to 未发生
    fireEvent.click(screen.getByRole("button", { name: "实时条件推演 (M3)" }));
    fireEvent.click(await screen.findByRole("button", { name: "未发生" }));

    // Save button appears in floating bar and persists via M3 API
    fireEvent.click(await screen.findByRole("button", { name: "保存为 M3 推演分支" }));
    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(1));
    expect(await screen.findByRole("link", { name: "已保存！去分支对比 →" })).toHaveAttribute(
      "href",
      `/events/${richEvent.id}/scenarios?branch=new-branch-1`,
    );
  });
});
