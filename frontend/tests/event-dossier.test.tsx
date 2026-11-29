import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { NewsDossiers, type ArticleDossiers } from "@/components/event-dossier";
import * as api from "@/lib/api";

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
