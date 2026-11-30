import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import EventDossier, { NewsDossiers, type ArticleDossiers } from "@/components/event-dossier";
import * as api from "@/lib/api";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

test("reviews a candidate with a note and leaves original sources linked", async () => {
  const article = {
    source: "Publisher", title: "Reported original", kind: "media", summary: "", url: "https://example.invalid/report",
    published_at: null, fetched_at: "2026-11-29T00:00:00Z",
  };
  const data: ArticleDossiers = { dossiers: [], candidates: [{
    id: "pair", left_id: "news-a", right_id: "news-b", left: article, right: article, relation: "same_event",
    status: "pending", review_note: null, dossier_id: null, heading_terms: [], summary_terms: [],
    publication_gap_days: null, explicit_citation: false, targets: [],
  }] };
  const request = vi.spyOn(api, "request").mockResolvedValue({});
  const reload = vi.fn();
  render(<NewsDossiers id="news-a" data={data} reload={reload} />);
  fireEvent.click(screen.getByText("可能是同一事件 · 待审核"));
  expect(screen.getByRole("link", { name: /核对原文/ })).toHaveAttribute("href", article.url);
  expect(screen.getByRole("button", { name: "确认归档" })).toBeDisabled();
  fireEvent.change(screen.getByRole("textbox", { name: "审核依据" }), { target: { value: "验证报道引用的原始公告" } });
  fireEvent.click(screen.getByRole("button", { name: "确认归档" }));
  await waitFor(() => expect(reload).toHaveBeenCalledOnce());
  expect(request).toHaveBeenCalledWith("/dossiers/candidates/pair/review", expect.objectContaining({ method: "POST" }));
  request.mockRestore();
});

test("shows reviewed common facts and separates independent reporting from an official reference", async () => {
  const request = vi.spyOn(api, "request").mockImplementation(async (path) => path.endsWith("/analysis")
    ? { state: "insufficient_material", can_start: false, sources: [], excluded: [], versions: [] } : {
    id: "dossier-1", title: "示例发布", summary_zh: "官方和媒体分别报道示例发布。", category: "ai",
    occurred_at: "2026-07-01T00:00:00Z", first_seen_at: "2026-07-01T00:00:00Z", entities: [],
    independent_origins: 2, confidence: "multiple_origins", existing_event_id: null,
    sources: [
      { title: "Official release", news_id: "a", role: "official_original", source: "Original vendor",
        published_at: "2026-07-01T00:00:00Z", publication_precision: "day", url: "https://vendor.invalid/a" },
      { title: "News coverage", news_id: "b", role: "independent_media", source: "Independent desk",
        published_at: "2026-07-01T17:00:00Z", publication_precision: "timestamp", url: "https://desk.invalid/b" },
    ],
    editorial_brief: { source_ids: ["a", "b"], common_fact: "同日宣布发布。", differences: "报道补充背景。" },
    common: [], conflicts: [], observations: [], historical_evidence: [], history: [],
  });
  try {
    render(<EventDossier id="dossier-1" />);
    expect(await screen.findByRole("heading", { name: "官方公告" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "独立报道与研究" })).toBeVisible();
    expect(screen.getByText(/仅公布日期/)).toBeVisible();
    expect(screen.getByText("同日宣布发布。")).toBeVisible();
    expect(screen.getByRole("link", { name: /M1 证据清单/ })).toHaveAttribute("href", "/api/v1/dossiers/dossier-1/m1-evidence");
  } finally {
    request.mockRestore();
  }
});
