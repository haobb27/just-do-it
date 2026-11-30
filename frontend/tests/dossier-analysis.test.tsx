import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { DossierAnalysis } from "@/components/dossier-analysis";

const { push } = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const base = { state: "not_started", can_start: true, event_id: null, started_at: null, error_code: null,
  versions: [], sources: [], excluded: [] };

it("does not submit until explicitly clicked, blocks a repeated click, and opens the saved event", async () => {
  let finish!: (response: Response) => void;
  const post = new Promise<Response>(resolve => { finish = resolve; });
  const fetch = vi.fn(async (_url: string, init: RequestInit) =>
    init.method === "POST" ? post : Response.json(base));
  vi.stubGlobal("fetch", fetch);
  render(<DossierAnalysis id="fixture" />);
  const button = await screen.findByRole("button", { name: "开始 AI 分析" });
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(button);
  expect(button).toBeDisabled();
  fireEvent.click(button);
  expect(fetch.mock.calls.filter(([, init]) => init.method === "POST")).toHaveLength(1);
  expect(screen.getByRole("status")).toHaveTextContent(/正在分析.*已等待/);
  finish(Response.json({ event_id: "saved" }));
  await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/events/saved/analysis"));
});

it("shows applicable restrictions and a prior version without sending a model request", async () => {
  const fetch = vi.fn(async (_url: string, _init: RequestInit) => Response.json({
    ...base, state: "insufficient_material", can_start: false,
    excluded: [{ news_id: "excluded", source_name: "仅元数据的发布方", code: "approval_required" }],
    versions: [{ event_id: "previous", created_at: "2026-11-15T09:00:00Z", model: "local-model" }],
  }));
  vi.stubGlobal("fetch", fetch);
  render(<DossierAnalysis id="fixture" />);
  expect(await screen.findByText("资料不足")).toBeInTheDocument();
  expect(screen.getByText(/缺少适用的模型分析/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "开始 AI 分析" })).toBeNull();
  const previous = screen.getByText(/local-model/);
  expect(previous).toHaveAttribute("href", "/events/previous/analysis");
  expect(fetch.mock.calls.every(([, init]) => init.method !== "POST")).toBe(true);
});
