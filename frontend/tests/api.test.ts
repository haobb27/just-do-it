import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, errorMessage } from "@/lib/api";
import { safeUrl, formatTime, kindLabels } from "@/lib/format";
import { analysis, event, newsItem, source, status } from "./fixtures";

const fetchMock = vi.fn<typeof fetch>();
function respond(body: unknown, code = 200) {
  fetchMock.mockResolvedValueOnce(new Response(JSON.stringify(body), { status: code, headers: { "content-type": "application/json" } }));
}
beforeEach(() => { fetchMock.mockReset(); vi.stubGlobal("fetch", fetchMock); });

describe("same-origin API contract", () => {
  it("reads the exact sources array and status object", async () => {
    respond([source]); respond(status);
    expect(await api.sources()).toEqual([source]);
    expect(await api.status()).toEqual(status);
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(["/api/v1/sources", "/api/v1/status"]);
  });
  it("serializes the news filter and pagination without empty source IDs", async () => {
    const page = { items: [newsItem], total: 30, limit: 20, offset: 20 };
    respond(page); respond({ ...page, offset: 0 });
    expect(await api.news({ data_mode: "demo", source_id: "id with &", offset: 20 })).toEqual(page);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/news?data_mode=demo&limit=20&offset=20&source_id=id+with+%26");
    await api.news();
    expect(fetchMock.mock.calls[1][0]).toBe("/api/v1/news?data_mode=all&limit=20&offset=0");
  });
  it("sends ingestion {} or source_ids and preserves per-source errors in a 200", async () => {
    const result = { results: [{ source_id: source.id, source_name: source.name, status: "error", inserted: 0, skipped: 0, error: "RSS unavailable" }], inserted: 0 };
    respond(result); respond(result);
    expect(await api.ingest()).toEqual(result);
    await api.ingest([source.id]);
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: "POST", body: "{}" });
    expect(fetchMock.mock.calls[1][1]).toMatchObject({ method: "POST", body: JSON.stringify({ source_ids: [source.id] }) });
  });
  it("loads a demo only by explicit POST with an empty object", async () => {
    respond({ news_id: newsItem.id, event_id: event.id, message: "自编演示" });
    await api.demo();
    expect(fetchMock).toHaveBeenCalledWith("/api/v1/demo", expect.objectContaining({ method: "POST", body: "{}" }));
  });
  it("analyzes without a request body and returns EventOut", async () => {
    respond(event);
    expect(await api.analyze(newsItem.id)).toEqual(event);
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/v1/news/${newsItem.id}/analyze`);
    expect(fetchMock.mock.calls[0][1]?.method).toBe("POST");
    expect(fetchMock.mock.calls[0][1]?.body).toBeUndefined();
    expect(fetchMock.mock.calls[0][1]?.headers).not.toHaveProperty("Content-Type");
  });
  it("encodes event IDs and reads nested analysis exactly", async () => {
    respond(event); respond(analysis);
    await api.event("a/b");
    expect(await api.analysis(event.id)).toEqual(analysis);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/events/a%2Fb");
    expect(fetchMock.mock.calls[1][0]).toBe(`/api/v1/events/${event.id}/analysis`);
  });
  it.each([
    [503, "LLM_NOT_CONFIGURED", "模型尚未配置"],
    [409, "DEMO_ANALYSIS_FORBIDDEN", "演示资讯不能调用模型"],
    [404, "NOT_FOUND", "未找到"],
  ])("handles HTTP %i %s without any fallback request", async (httpStatus, code, label) => {
    respond({ error: { code, message: "backend message", request_id: "req-test" } }, httpStatus);
    const caught = await api.analyze(newsItem.id).catch((error: unknown) => error);
    expect(caught).toBeInstanceOf(ApiError);
    expect(caught).toMatchObject({ code, requestId: "req-test", status: httpStatus });
    expect(errorMessage(caught)).toContain(label);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
  it("normalizes network errors without fabricating data", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    await expect(api.news()).rejects.toMatchObject({ code: "NETWORK_ERROR", status: 0 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
  it("does not expose a proxy HTML error as content", async () => {
    fetchMock.mockResolvedValueOnce(new Response("<html>proxy error</html>", { status: 502, headers: { "x-request-id": "proxy-id" } }));
    await expect(api.sources()).rejects.toMatchObject({ code: "HTTP_ERROR", status: 502, requestId: "proxy-id" });
  });
  it("rejects invalid JSON even on a successful response", async () => {
    fetchMock.mockResolvedValueOnce(new Response("not JSON", { status: 200 }));
    await expect(api.sources()).rejects.toMatchObject({ code: "INVALID_RESPONSE" });
  });
  it("reports timeouts without silently repeating a mutation", async () => {
    const deadline = new AbortController();
    vi.spyOn(AbortSignal, "timeout").mockReturnValueOnce(deadline.signal);
    fetchMock.mockImplementationOnce((_url, init) => new Promise((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => reject(new DOMException("timeout", "AbortError")), { once: true });
    }));
    const result = api.ingest();
    deadline.abort();
    await expect(result).rejects.toMatchObject({ code: "TIMEOUT" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
  it("propagates caller cancellation rather than displaying a network failure", async () => {
    const controller = new AbortController();
    const abort = new DOMException("cancelled", "AbortError");
    fetchMock.mockRejectedValueOnce(abort);
    controller.abort();
    await expect(api.news({}, controller.signal)).rejects.toBe(abort);
    expect(fetchMock.mock.calls[0][1]?.signal?.aborted).toBe(true);
  });
});

describe("safe display helpers", () => {
  it.each(["javascript:alert(1)", "data:text/html,test", "/relative", "not a URL"])("rejects unsafe external URL %s", (url) => {
    expect(safeUrl(url)).toBeUndefined();
  });
  it("accepts only explicit web protocols", () => {
    expect(safeUrl("https://example.com/path")).toBe("https://example.com/path");
    expect(safeUrl("http://example.com/path")).toBe("http://example.com/path");
  });
  it("uses Chinese labels and deterministic timezone formatting", () => {
    expect(kindLabels).toEqual({ fact: "事实", official_statement: "官方声明", media_report: "媒体报道", inference: "推断", assumption: "假设" });
    expect(formatTime(null)).toBe("时间未提供");
    expect(formatTime("invalid")).toBe("时间无效");
    expect(formatTime("2026-11-20T08:00:00Z")).toContain("16:00");
  });
});
