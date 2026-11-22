import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import EventView, { AnalysisContent } from "@/components/event-view";
import { api, ApiError } from "@/lib/api";
import { analysis, event } from "./fixtures";

describe("event details and structured analysis", () => {
  it("renders the event and a separate analysis route without inventing analysis data", async () => {
    vi.spyOn(api, "event").mockResolvedValue(event);
    const getAnalysis = vi.spyOn(api, "analysis");
    render(<EventView id={event.id} />);
    expect(await screen.findByRole("heading", { name: event.title })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "查看结构分析与引用 →" })).toHaveAttribute("href", `/events/${event.id}/analysis`);
    expect(screen.getByText("test-model")).toBeInTheDocument();
    expect(getAnalysis).not.toHaveBeenCalled();
  });
  it("loads the exact analysis endpoint on the analysis route", async () => {
    vi.spyOn(api, "event").mockResolvedValue(event);
    vi.spyOn(api, "analysis").mockResolvedValue(analysis);
    render(<EventView id={event.id} showAnalysis />);
    expect(await screen.findByText(analysis.analysis.summary)).toBeInTheDocument();
    expect(api.analysis).toHaveBeenCalledWith(event.id, expect.any(AbortSignal));
    expect(screen.getByRole("link", { name: "结构分析与引用" })).toHaveAttribute("aria-current", "page");
  });
  it("offers an explicit retry for event 404 errors", async () => {
    vi.spyOn(api, "event").mockRejectedValueOnce(new ApiError("NOT_FOUND", "not found", 404, "request-404")).mockResolvedValueOnce(event);
    render(<EventView id={event.id} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("未找到");
    expect(screen.getByRole("link", { name: "返回资讯仪表盘" })).toHaveAttribute("href", "/");
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    expect(await screen.findByRole("heading", { name: event.title })).toBeInTheDocument();
  });
  it("distinguishes official sources from verification and presents claims, citations, model records and limitations", () => {
    render(<AnalysisContent response={analysis} />);
    expect(screen.getByText("未经独立核验（unverified）")).toBeInTheDocument();
    expect(screen.getByText("官方来源")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "查看引用原文（新窗口）" })).toHaveAttribute("href", "https://example.com/news");
    expect(screen.getAllByRole("link", { name: "引用 [1]" })[0]).toHaveAttribute("href", "#evidence-1");
    expect(screen.getByText("测试材料尚不完整")).toBeInTheDocument();
    expect(screen.getByText("仅根据测试原文整理")).toBeInTheDocument();
    expect(screen.getByText("test-model")).toBeInTheDocument();
    for (const label of ["事实", "官方声明", "推断", "假设"]) expect(screen.getAllByText(label).length).toBeGreaterThan(0);
  });
  it("renders untrusted content as plain text and rejects javascript links", () => {
    const unsafe = structuredClone(analysis);
    unsafe.analysis.evidence[0].quote = '<script>alert("test")</script>';
    unsafe.analysis.evidence[0].url = "javascript:alert(1)";
    const { container } = render(<AnalysisContent response={unsafe} />);
    expect(screen.getByText('<script>alert("test")</script>')).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector('a[href^="javascript:"]')).toBeNull();
    expect(screen.getByText("原文链接不可用")).toBeInTheDocument();
  });
  it("never labels demo analysis as real model output", () => {
    render(<AnalysisContent response={{ ...analysis, is_demo: true }} />);
    expect(screen.getByText("自编演示，未调用模型")).toBeInTheDocument();
    expect(screen.getByText("不适用（非模型输出）")).toBeInTheDocument();
    expect(screen.queryByText("test-model")).not.toBeInTheDocument();
    expect(screen.getByText("自编演示 · 不适用核验")).toBeInTheDocument();
  });
  it("does not keep the previous event visible when route ID changes", async () => {
    vi.spyOn(api, "event").mockResolvedValueOnce(event).mockResolvedValueOnce({ ...event, id: "new", title: "新事件" });
    const { rerender } = render(<EventView id={event.id} />);
    await screen.findByRole("heading", { name: event.title });
    rerender(<EventView id="new" />);
    expect(screen.queryByRole("heading", { name: event.title })).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("heading", { name: "新事件" })).toBeInTheDocument());
  });
});
