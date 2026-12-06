import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import ForecastWorkspace from "@/components/forecast-workspace";
import { api } from "@/lib/api";
import { forecastApi, type Forecast, type ScenarioForecastContext } from "@/lib/forecast-api";
import type { ScenarioSummary, VersionSummary } from "@/lib/scenario-types";
import type { ImpactGraph, SourceOut } from "@/lib/types";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));

vi.mock("@/components/translation-context", async () => {
  const actual = await vi.importActual<typeof import("@/components/translation-context")>("@/components/translation-context");
  return {
    ...actual,
    useTranslations: () => undefined,
  };
});

vi.mock("@/components/impact-reviews", async () => {
  const actual = await vi.importActual<typeof import("@/components/impact-reviews")>("@/components/impact-reviews");
  return {
    ...actual,
    useReviewStates: () => ({ loading: false, error: null, data: { "imp-1": { status: "SUPPORTED", version: 1, stale: false, eligible: true } }, reload: vi.fn() }),
  };
});

const graph: ImpactGraph = {
  event_id: "evt-1",
  event_title: "测试事件",
  is_demo: false,
  prompt_version: "test",
  can_build: false,
  changes: [
    { id: "chg-1", description: "算力补贴提前", kind: "official_statement", evidence_ids: [] },
    { id: "chg-2", description: "数据中心挑战取消", kind: "assumption", evidence_ids: [] },
  ],
  entities: [],
  impacts: [
    {
      id: "imp-1", target: "数据中心", target_entity_id: null, description: "扩建提速", kind: "inference",
      direction: "positive", change_ids: ["chg-1"], parent_ids: [], level: "direct", reasoning: "直接影响",
      evidence_ids: [], uncertainties: [], origin: "structured", analysis_version: "v1", created_at: "2026-11-30T00:00:00Z",
    },
  ],
  evidence: [],
};

const sources: SourceOut[] = [
  {
    id: "src-1", name: "官方统计局", adapter_type: "rss", feed_url: "https://example.gov/rss",
    website_url: "https://example.gov", source_kind: "official", usage_notes: "",
    enabled: true, last_fetched_at: null, last_status: null, last_error: null,
  },
];

const scenarios: ScenarioSummary[] = [
  { id: "scn-1", event_id: "evt-1", change_id: null, name: "多条件组合分支", revision: 2, created_at: "2026-11-30T00:00:00Z", updated_at: "2026-11-30T01:00:00Z" },
];

const versions: VersionSummary[] = [
  { version_id: "ver-2", scenario_id: "scn-1", revision: 2, scenario_name: "多条件组合分支", branch_status: "active", baseline_fingerprint: "abc", rules_version: "v2", snapshot_origin: "edited", created_at: "2026-11-30T01:00:00Z" },
  { version_id: "ver-1", scenario_id: "scn-1", revision: 1, scenario_name: "多条件组合分支", branch_status: "active", baseline_fingerprint: "abc", rules_version: "v2", snapshot_origin: "created", created_at: "2026-11-30T00:00:00Z" },
];

function makeContext(revision: number, eligible: boolean, reasons: string[]): ScenarioForecastContext {
  return {
    current_revision: 2,
    version: {
      ...versions.find((v) => v.revision === revision)!,
      conditions_snapshot: [
        { condition_id: "c1", change_id: "chg-1", modified_value: { kind: "occurrence", occurs: true } },
        { condition_id: "c2", change_id: "chg-2", modified_value: { kind: "timing", effective_on: "2027-01-11" } },
      ],
      baseline_snapshot: { graph, event_input_hash: "h", event_published_at: null, captured_at: "2026-11-30T00:00:00Z" },
      result_snapshot: { engine_version: "v2", status: "computed", changes: [], counts: { unchanged: 1, added: 0, removed: 0, recalculated: 0, unresolved: 0 } },
      evidence_snapshot: [],
    },
    paths: {
      "imp-1": { status: "SUPPORTED", review_version: 1, stale: false, eligible, reasons },
    },
  };
}

describe("ForecastWorkspace M3 -> M4 revision linkage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("loads branch revision context, blocks publish on historical revision, and submits scenario_revision for draft", async () => {
    vi.spyOn(api, "impacts").mockResolvedValue(graph);
    vi.spyOn(api, "sources").mockResolvedValue(sources);
    vi.spyOn(api, "scenarios").mockResolvedValue(scenarios);
    vi.spyOn(api, "scenarioVersions").mockResolvedValue(versions);
    vi.spyOn(forecastApi, "list").mockResolvedValue([]);
    vi.spyOn(forecastApi, "datasets").mockResolvedValue([]);
    const ctxSpy = vi.spyOn(forecastApi, "scenarioContext").mockImplementation(async (_e, _s, rev) =>
      rev === 1
        ? makeContext(1, false, ["所选为历史或归档修订，可保存草稿。发布须使用当前有效修订。"])
        : makeContext(2, true, []),
    );
    const created: Forecast = {
      id: "fc-1", probability: null, status: "draft", versions: [], reviews: [],
      definition: {
        event_id: "evt-1", impact_id: "imp-1", source_id: "src-1", source_name: "官方统计局",
        source_website: "https://example.gov", is_demo: false,
        rule: { metric: "获批项目数", unit: "次", threshold: "1", window_days: 30 },
        question: "测试问题", horizon_start: "2026-12-07T00:00:00Z", deadline: "2027-01-06T00:00:00Z",
        evidence_ids: [], scenario: null,
      },
    };
    const createSpy = vi.spyOn(forecastApi, "create").mockResolvedValue(created);

    render(<ForecastWorkspace eventId="evt-1" scenarioId="scn-1" scenarioRevision={1} />);

    expect(await screen.findByText(/条件性预测 · 多条件组合分支 · 修订 1（当前版本 2）/)).toBeVisible();
    expect(screen.getByText(/算力补贴提前：假设该变化仍发生/)).toBeVisible();
    expect(screen.getByText(/数据中心挑战取消：假设发生日期 2027-01-11/)).toBeVisible();
    expect(screen.getByText(/所选为历史或归档修订，可保存草稿/)).toBeVisible();

    // Switching to publish on historical revision disables submit button
    fireEvent.change(screen.getByLabelText("保存方式"), { target: { value: "publish" } });
    expect(screen.getByRole("button", { name: "保存预测" })).toBeDisabled();

    // Switching back to draft allows submission with scenario_revision: 1
    fireEvent.change(screen.getByLabelText("保存方式"), { target: { value: "draft" } });
    fireEvent.change(screen.getByLabelText("观测指标"), { target: { value: "获批项目数" } });
    fireEvent.click(screen.getByRole("button", { name: "保存预测" }));

    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(1));
    expect(createSpy).toHaveBeenCalledWith(
      "evt-1",
      expect.objectContaining({ scenario_id: "scn-1", scenario_revision: 1, intent: "draft" }),
      expect.anything(),
    );
    expect(ctxSpy).toHaveBeenCalledWith("evt-1", "scn-1", 1, expect.anything());
  });
});
