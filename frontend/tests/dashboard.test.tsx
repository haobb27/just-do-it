import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import NewsDashboard from "@/components/news-dashboard";
import { api, ApiError } from "@/lib/api";
import { event, newsItem, source, status } from "./fixtures";

const { push } = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

beforeEach(() => {
  push.mockReset();
  vi.spyOn(api, "sources").mockResolvedValue([source]);
  vi.spyOn(api, "status").mockResolvedValue(status);
  vi.spyOn(api, "news").mockResolvedValue({ items: [newsItem], total: 1, limit: 20, offset: 0 });
  vi.spyOn(api, "ingest").mockResolvedValue({ results: [], inserted: 0 });
  vi.spyOn(api, "demo").mockResolvedValue({ news_id: newsItem.id, event_id: event.id, message: "已载入自编示例" });
  vi.spyOn(api, "analyze").mockResolvedValue(event);
});

describe("news workbench", () => {
  it("loads live news without automatically loading demos or running a model", async () => {
    render(<NewsDashboard />);
    expect(await screen.findByText(newsItem.title)).toBeInTheDocument();
    expect(api.news).toHaveBeenCalledWith({ data_mode: "live", source_id: "", scope: "all", order: "published", signal: "high", dedup: true, limit: 20, offset: 0 }, expect.any(AbortSignal));
    expect(api.demo).not.toHaveBeenCalled();
    expect(api.analyze).not.toHaveBeenCalled();
  });
  it("supports toggling high-signal filter, domain filter, and keyword search", async () => {
    render(<NewsDashboard />);
    await screen.findByText(newsItem.title);
    fireEvent.click(screen.getByRole("button", { name: "全部资讯" }));
    await waitFor(() => expect(api.news).toHaveBeenLastCalledWith(expect.objectContaining({ signal: "all" }), expect.any(AbortSignal)));
    fireEvent.change(screen.getByLabelText("领域"), { target: { value: "ai" } });
    await waitFor(() => expect(api.news).toHaveBeenLastCalledWith(expect.objectContaining({ domain: "ai" }), expect.any(AbortSignal)));
    fireEvent.change(screen.getByLabelText("关键词搜索"), { target: { value: "Claude" } });
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    await waitFor(() => expect(api.news).toHaveBeenLastCalledWith(expect.objectContaining({ q: "Claude", offset: 0 }), expect.any(AbortSignal)));
  });
  it("disables new model calls at zero cap and keeps saved analyses available", async () => {
    vi.mocked(api.status).mockResolvedValue({ ...status, llm: { ...status.llm, zero_call_limit: true } });
    vi.mocked(api.news).mockResolvedValue({
      items: [newsItem, { ...newsItem, id: "saved-item", event_id: event.id }], total: 2, limit: 20, offset: 0,
    });
    render(<NewsDashboard />);
    expect(await screen.findByText("本地模型调用上限为 0")).toBeInTheDocument();
    const button = await screen.findByRole("button", { name: "分析这条资讯" });
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(api.analyze).not.toHaveBeenCalled();
    expect(screen.getByRole("link", { name: "查看事件 →" })).toHaveAttribute("href", `/events/${event.id}`);
  });
  it("analyzes an unanalyzed article and navigates to its returned event", async () => {
    render(<NewsDashboard />);
    fireEvent.click(await screen.findByRole("button", { name: "分析这条资讯" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/events/${event.id}/analysis`));
    expect(api.analyze).toHaveBeenCalledWith(newsItem.id, expect.any(AbortSignal));
  });
  it("prevents duplicate model calls and cancels navigation after unmount", async () => {
    let finish!: (value: typeof event) => void;
    vi.mocked(api.analyze).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const user = userEvent.setup();
    const { unmount } = render(<NewsDashboard />);
    const button = await screen.findByRole("button", { name: "分析这条资讯" });
    await user.dblClick(button);
    expect(api.analyze).toHaveBeenCalledTimes(1);
    expect(button).toBeDisabled();
    const signal = vi.mocked(api.analyze).mock.calls[0][1];
    unmount();
    expect(signal?.aborted).toBe(true);
    await act(async () => { finish(event); });
    expect(push).not.toHaveBeenCalled();
  });
  it("links an already analyzed article directly to its event", async () => {
    vi.mocked(api.news).mockResolvedValue({ items: [{ ...newsItem, event_id: event.id }], total: 1, limit: 20, offset: 0 });
    render(<NewsDashboard />);
    expect(await screen.findByRole("link", { name: "查看事件 →" })).toHaveAttribute("href", `/events/${event.id}`);
    expect(screen.queryByRole("button", { name: "分析这条资讯" })).not.toBeInTheDocument();
    expect(api.analyze).not.toHaveBeenCalled();
  });
  it("pages and resets pagination when source/data filters change", async () => {
    vi.mocked(api.news).mockImplementation(async (query) => ({ items: [newsItem], total: 42, limit: 20, offset: query?.offset ?? 0 }));
    render(<NewsDashboard />);
    await screen.findByText(newsItem.title);
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() => expect(api.news).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 20 }), expect.any(AbortSignal)));
    fireEvent.change(screen.getByLabelText("资讯来源"), { target: { value: source.id } });
    await waitFor(() => expect(api.news).toHaveBeenLastCalledWith(expect.objectContaining({ source_id: source.id, offset: 0 }), expect.any(AbortSignal)));
    fireEvent.click(screen.getByRole("button", { name: "全部内容" }));
    await waitFor(() => expect(api.news).toHaveBeenLastCalledWith(expect.objectContaining({ data_mode: "all", offset: 0 }), expect.any(AbortSignal)));
  });
  it("prominently reports per-source errors in successful ingestion responses and retries that source", async () => {
    vi.mocked(api.ingest).mockResolvedValueOnce({ inserted: 2, results: [
      { source_id: source.id, source_name: source.name, status: "error", inserted: 0, skipped: 0, error: "RSS 上游不可用" },
      { source_id: "other", source_name: "另一个来源", status: "ok", inserted: 2, skipped: 1, error: null },
    ] });
    render(<NewsDashboard />);
    fireEvent.click(screen.getByRole("button", { name: "抓取最新资讯" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveClass("notice-error");
    expect(within(alert).getByText(/1 个来源失败/)).toBeInTheDocument();
    expect(within(alert).getByText("RSS 上游不可用")).toBeInTheDocument();
    expect(within(alert).getByText("另一个来源：成功")).toBeInTheDocument();
    fireEvent.click(within(alert).getByRole("button", { name: "重试此来源" }));
    await waitFor(() => expect(api.ingest).toHaveBeenLastCalledWith([source.id], expect.any(AbortSignal)));
  });
  it("shows cached source metadata and blocks all source retry buttons until the cooldown expires", async () => {
    const deadline = new Date(Date.now() + 10_000).toISOString();
    const limited = {
      ...source, last_status: "error", health: "rate_limited" as const, has_cached_news: true,
      last_error: "FEED_RATE_LIMITED", last_success_at: "2026-11-22T00:00:00Z", next_fetch_at: deadline,
    };
    vi.mocked(api.sources).mockResolvedValue([limited]);
    vi.mocked(api.ingest).mockResolvedValue({
      inserted: 0, results: [
        { source_id: source.id, source_name: source.name, status: "error", next_fetch_at: deadline, inserted: 0, skipped: 0, error: limited.last_error },
      ],
    });
    render(<NewsDashboard />);
    expect(await screen.findByText("临时限流")).toBeInTheDocument();
    expect(screen.getByText(/可再次尝试/)).toBeInTheDocument();
    expect(screen.getByText(/最近成功/)).toBeInTheDocument();
    expect(screen.getByText("已有资讯可阅读，本次更新失败。")).toBeInTheDocument();
    expect(screen.getByText(newsItem.title)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重试抓取" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "抓取最新资讯" }));
    expect(await screen.findByRole("button", { name: "重试此来源" })).toBeDisabled();
    const picker = screen.getByLabelText("资讯来源");
    await waitFor(() => expect(picker).toBeEnabled());
    fireEvent.change(picker, { target: { value: source.id } });
    expect(screen.getByRole("button", { name: "抓取所选来源" })).toBeDisabled();
    expect(api.ingest).toHaveBeenCalledTimes(1);
  });
  it("loads demos only after an explicit click and switches to the labeled demo list", async () => {
    render(<NewsDashboard />);
    await screen.findByText(newsItem.title);
    expect(api.demo).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "加载自编演示" }));
    expect(await screen.findByText("自编演示已加载")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "查看演示事件 →" })).toHaveAttribute("href", `/events/${event.id}`);
    expect(api.news).toHaveBeenLastCalledWith(expect.objectContaining({ data_mode: "demo", offset: 0 }), expect.any(AbortSignal));
    expect(api.analyze).not.toHaveBeenCalled();
  });
  it("explains missing models, preserves request IDs, and allows an explicit retry", async () => {
    vi.mocked(api.analyze).mockRejectedValueOnce(new ApiError("LLM_NOT_CONFIGURED", "not configured", 503, "request-503"));
    render(<NewsDashboard />);
    fireEvent.click(await screen.findByRole("button", { name: "分析这条资讯" }));
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText(/模型尚未配置/)).toBeInTheDocument();
    expect(within(alert).getByText(/request-503/)).toBeInTheDocument();
    expect(api.demo).not.toHaveBeenCalled();
    fireEvent.click(within(alert).getByRole("button", { name: "重试" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/events/${event.id}/analysis`));
  });
  it("shows network errors with retry and never silently falls back to demos", async () => {
    vi.mocked(api.news).mockRejectedValueOnce(new ApiError("NETWORK_ERROR", "网络不可用"));
    render(<NewsDashboard />);
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("网络不可用")).toBeInTheDocument();
    expect(api.demo).not.toHaveBeenCalled();
    fireEvent.click(within(alert).getByRole("button", { name: "重试" }));
    expect(await screen.findByText(newsItem.title)).toBeInTheDocument();
  });
  it("explains empty states without silently fetching or seeding data", async () => {
    vi.mocked(api.news).mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 });
    render(<NewsDashboard />);
    expect(await screen.findByRole("heading", { name: "当前筛选下暂无资讯" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "下一页" })).toBeDisabled();
    expect(api.demo).not.toHaveBeenCalled();
    expect(api.ingest).not.toHaveBeenCalled();
  });
  it("forbids model analysis for demo articles without an event", async () => {
    vi.mocked(api.news).mockResolvedValue({ items: [{ ...newsItem, is_demo: true }], total: 1, limit: 20, offset: 0 });
    render(<NewsDashboard />);
    expect(await screen.findByText("演示未关联事件，不能调用模型")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "分析这条资讯" })).not.toBeInTheDocument();
  });
  it("keeps news readable when sources or service status fail", async () => {
    vi.mocked(api.sources).mockRejectedValue(new ApiError("NETWORK_ERROR", "来源接口断开"));
    vi.mocked(api.status).mockRejectedValue(new ApiError("NETWORK_ERROR", "状态接口断开"));
    render(<NewsDashboard />);
    expect(await screen.findByText(newsItem.title)).toBeInTheDocument();
    expect(await screen.findByText("状态接口断开")).toBeInTheDocument();
    expect(await screen.findByText("来源接口断开")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "重试" })).toHaveLength(2);
  });
});
