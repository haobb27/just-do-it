import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { NewsProvenance, SourceFetchHistory } from "@/components/source-provenance";

const identity = { kind: "official", trust_level: "documented_channel", verification_status: "endpoint_matched", verified_at: null };
const at = "2026-11-23T10:00:00Z";

function openDisclosure(container: HTMLElement) {
  const details = container.querySelector("details")!;
  details.open = true;
}

afterEach(() => vi.unstubAllGlobals());

describe("source provenance disclosures", () => {
  it("reads source audit history, success rate and failure reason", async () => {
    const fetch = vi.fn(() => Promise.resolve(Response.json({
      identity: { ...identity, kind: "index" },
      days_7: { attempted: 2, successful: 1, success_rate: 0.5 },
      days_30: { attempted: 2, successful: 1, success_rate: 0.5 },
      attempts: [{ id: "entry", started_at: at, duration_ms: 245, http_status: 429, result: "failed",
        inserted: 0, updated: 0, duplicates: 0, error_code: "FEED_RATE_LIMITED", failure_reason: "来源限流",
        retry_after: "1800" }],
    })));
    vi.stubGlobal("fetch", fetch);
    const { container } = render(<SourceFetchHistory sourceId="source-id" />);
    expect(fetch).not.toHaveBeenCalled();
    openDisclosure(container);
    expect(await screen.findByText("第三方索引")).toBeInTheDocument();
    expect(screen.getByText(/近 7 天 50%/)).toBeInTheDocument();
    expect(screen.getByText(/FEED_RATE_LIMITED · 来源限流/)).toBeInTheDocument();
    expect(screen.getByText(/HTTP 429/)).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith("/api/v1/sources/source-id/fetch-history?offset=0", expect.anything());
  });

  it("preserves the original URL and distinguishes historical and updated evidence", async () => {
    const original = { title: "Initial title", summary: "", url: "https://example.invalid/initial", source_kind: "official",
      status: "legacy_unverified", official_link_status: "declared", published_at: null, updated_at: null };
    const fetch = vi.fn(() => Promise.resolve(Response.json({
      identity, original, canonical_url: original.url, first_fetched_at: at, can_capture: true, duplicates: [],
      evidence_checks: [{ id: "stable-quote", status: "located_in_page_excerpt" }],
      versions: [{ capture_kind: "page", sequence: 2, first_observed_at: at, last_observed_at: at, changes: ["title"],
        material: { ...original, title: "New title", url: "https://example.invalid/second",
          status: "page_observed", official_link_status: "publisher_page_observed" } }],
    })));
    vi.stubGlobal("fetch", fetch);
    const { container } = render(<NewsProvenance newsId="item-id" />);
    openDisclosure(container);
    expect(await screen.findByText("历史记录 · 原始网页未核验")).toBeInTheDocument();
    expect(screen.getByText("已观察原始网页")).toBeInTheDocument();
    expect(screen.getByText("网页版本 2")).toBeInTheDocument();
    expect(screen.getByText("变动 · 标题")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /记录原始链接/ })[0]).toHaveAttribute("href", original.url);
    expect(screen.getByText(/已定位原有引文 1\/1/)).toBeInTheDocument();
    expect(screen.getByText("官方来源")).toBeInTheDocument();
  });
});
