import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import QuantWorkbench from "@/components/quant-workbench";
import { v2Api, type QuantBacktestResponse, type QuantRadarResponse } from "@/lib/v2-api";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
}));

const MOCK_RADAR: QuantRadarResponse = {
  as_of: "2026-12-09T12:00:00Z",
  days: 30,
  domain: "all",
  summary: {
    tracked_assets: 2,
    active_signal_assets: 1,
    total_signals: 2,
    bullish_assets: 1,
    bearish_assets: 0,
    contested_assets: 0,
  },
  assets: [
    {
      ticker: "NVDA",
      name_zh: "英伟达",
      sector: "AI 芯片",
      price: 145.5,
      currency: "USD",
      change_1d_pct: 2.4,
      change_5d_pct: 6.1,
      change_20d_pct: 12.3,
      sparkline: [130, 134, 139, 142, 145.5],
      latest_bar_date: "2026-12-08",
      net_score: 74.0,
      stance: "bullish",
      signal_count: 1,
      bullish_count: 1,
      bearish_count: 0,
      neutral_count: 0,
      avg_probability: 74.0,
      top_signals: [
        {
          event_id: "ev-1",
          event_title: "NVIDIA 加速下一代算力芯片量产",
          target: "NVIDIA",
          direction: "positive",
          side: "long",
          predicted_probability: 74,
          depth_layer: 1,
          conviction_score: 74,
          signal_date: "2026-12-04",
        },
      ],
    },
  ],
};

const MOCK_BACKTEST: QuantBacktestResponse = {
  as_of: "2026-12-09T12:00:00Z",
  params: {
    days: 90,
    domain: "all",
    min_probability: 50,
    max_depth: 3,
    holding_days: 3,
    allow_short: true,
    fee_bps: 10,
    ticker: null,
  },
  summary: {
    total_signals: 1,
    evaluated_trades: 1,
    settled_trades: 1,
    open_trades: 0,
    pending_trades: 0,
    win_rate_pct: 100.0,
    cumulative_return_pct: 6.4,
    benchmark_return_pct: 1.2,
    alpha_pct: 5.2,
    max_drawdown_pct: 0.0,
    avg_trade_return_pct: 6.4,
    profit_factor: 6.4,
  },
  calibration_buckets: [
    { label: "高把握度 (70%+)", min_prob: 70, max_prob: 100, trade_count: 1, win_rate_pct: 100.0, avg_return_pct: 6.4 },
    { label: "中等把握度 (60–69%)", min_prob: 60, max_prob: 69, trade_count: 0, win_rate_pct: null, avg_return_pct: null },
    { label: "观察区间 (<60%)", min_prob: 0, max_prob: 59, trade_count: 0, win_rate_pct: null, avg_return_pct: null },
  ],
  equity_curve: [
    { date: "2026-12-04", strategy_nav: 100.0, benchmark_nav: 100.0, trade_count: 0 },
    { date: "2026-12-08", strategy_nav: 106.4, benchmark_nav: 101.2, trade_count: 1 },
  ],
  trades: [
    {
      check_id: "chk-1",
      event_id: "ev-1",
      event_title: "NVIDIA 加速下一代算力芯片量产",
      domain: "ai",
      target: "NVIDIA",
      prediction_text: "算力供应链受益",
      ticker: "NVDA",
      name_zh: "英伟达",
      sector: "AI 芯片",
      direction: "positive",
      side: "long",
      depth_layer: 1,
      predicted_probability: 74,
      conviction_score: 74,
      verification_status: "tracking",
      signal_at: "2026-12-04T08:00:00Z",
      signal_date: "2026-12-04",
      status: "settled",
      entry_date: "2026-12-04",
      entry_price: 136.5,
      exit_date: "2026-12-08",
      exit_price: 145.5,
      holding_bars: 3,
      asset_return_pct: 6.5,
      raw_return_pct: 6.5,
      fee_pct: 0.1,
      net_return_pct: 6.4,
      benchmark_pct: 1.2,
      alpha_pct: 5.2,
    },
  ],
};

describe("QuantWorkbench", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders global asset signal radar and drills into ticker paper backtest", async () => {
    vi.spyOn(v2Api, "quantRadar").mockResolvedValue(MOCK_RADAR);
    const btSpy = vi.spyOn(v2Api, "quantBacktest").mockResolvedValue(MOCK_BACKTEST);

    render(<QuantWorkbench />);

    await waitFor(() => expect(screen.getByText("NVDA")).toBeInTheDocument());
    expect(screen.getByText("偏多信号")).toBeInTheDocument();
    expect(screen.getByText("+74")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "回测此标的 →" }));

    await waitFor(() => expect(screen.getByText("策略累计净收益 · 超额 Alpha")).toBeInTheDocument());
    expect(screen.getByText("把握度分层校准")).toBeInTheDocument();
    expect(screen.getByText("当前仅看标的：NVDA ✕")).toBeInTheDocument();
    expect(btSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({ ticker: "NVDA", holding_days: 3 }),
      expect.any(AbortSignal),
    );
  });
});
