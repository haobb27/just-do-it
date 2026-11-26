import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import NewsReader from "@/components/news-reader";
import { newsItem } from "./fixtures";
const { push } = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
afterEach(() => vi.unstubAllGlobals());

it("shows the internal reading and only posts after an explicit click", async () => {
  const fetch = vi.fn(async (_url: string, init: RequestInit) => Response.json(init.method === "POST"
    ? { id: "saved-event" } : { news: newsItem, state: "new", can_analyze: true, configured: true,
      excerpts: [], entities: [], editorial: [], model: "local", translation_enabled: false }));
  vi.stubGlobal("fetch", fetch);
  render(<NewsReader id={newsItem.id} />);
  expect(await screen.findByText("核心简报")).toBeInTheDocument();
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "开始 AI 分析" }));
  await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/events/saved-event/analysis"));
  expect(fetch.mock.calls[1][1].method).toBe("POST");
});
