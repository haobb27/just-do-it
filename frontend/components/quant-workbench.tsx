"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { errorMessage } from "@/lib/api";
import {
  v2Api,
  type QuantBacktestParams,
  type QuantBacktestResponse,
  type QuantRadarAsset,
  type QuantRadarResponse,
} from "@/lib/v2-api";

const DOMAIN_OPTIONS = [
  { key: "all", label: "全球全部" },
  { key: "ai", label: "AI 科技" },
  { key: "macro", label: "宏观金融" },
  { key: "geopolitics", label: "国际政策" },
  { key: "energy_climate", label: "能源气候" },
] as const;

function fmtPct(v: number | null | undefined): string {
  if (typeof v !== "number" || Number.isNaN(v)) return "--";
  return v > 0 ? `+${v.toFixed(2)}%` : `${v.toFixed(2)}%`;
}

function pctColor(v: number | null | undefined): string {
  if (typeof v !== "number" || Number.isNaN(v) || v === 0) return "var(--text-secondary)";
  return v > 0 ? "var(--tone-pos)" : "var(--tone-neg)";
}

function stanceMeta(stance: QuantRadarAsset["stance"]): { label: string; color: string; bg: string } {
  if (stance === "bullish") return { label: "偏多信号", color: "var(--tone-pos)", bg: "rgba(93, 198, 134, 0.12)" };
  if (stance === "bearish") return { label: "偏空信号", color: "var(--tone-neg)", bg: "rgba(235, 111, 111, 0.12)" };
  if (stance === "contested") return { label: "多空分歧", color: "#e6b86a", bg: "rgba(230, 184, 106, 0.12)" };
  return { label: "暂观望", color: "var(--text-dim)", bg: "rgba(255,255,255,0.04)" };
}

function MiniSparkline({ values, positive }: { values: number[]; positive: boolean }) {
  if (!values || values.length < 2) {
    return <div className="h-9 w-24 flex items-center justify-center text-[10px]" style={{ color: "var(--text-dim)" }}>暂无走势</div>;
  }
  const w = 96;
  const h = 34;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const pts = values
    .map((v, i) => {
      const x = (i / (values.length - 1)) * (w - 4) + 2;
      const y = h - 3 - ((v - min) / span) * (h - 6);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const stroke = positive ? "var(--tone-pos)" : "var(--tone-neg)";
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-label="近期价格走势" className="shrink-0">
      <polyline fill="none" stroke={stroke} strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" points={pts} />
    </svg>
  );
}

function EquityCurveChart({
  points,
}: {
  points: QuantBacktestResponse["equity_curve"];
}) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  if (!points || points.length < 2) {
    return (
      <div
        className="h-56 rounded-xl border flex flex-col items-center justify-center text-xs gap-1.5 px-6 text-center"
        style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-dim)" }}
      >
        <div>当前筛选条件下暂无已结算的净值曲线点</div>
        <div>当天新生成的推演需等真实市场下一个交易日收盘后才会进入结算（绝不使用未来数据）。</div>
      </div>
    );
  }

  const w = 760;
  const h = 230;
  const padL = 48;
  const padR = 18;
  const padT = 18;
  const padB = 30;
  const allVals = points.flatMap((p) => [p.strategy_nav, p.benchmark_nav, 100]);
  const minVal = Math.min(...allVals) - 0.8;
  const maxVal = Math.max(...allVals) + 0.8;
  const span = maxVal - minVal || 1;

  const xOf = (i: number) => padL + (i / (points.length - 1)) * (w - padL - padR);
  const yOf = (v: number) => padT + (1 - (v - minVal) / span) * (h - padT - padB);

  const stratPts = points.map((p, i) => `${xOf(i).toFixed(1)},${yOf(p.strategy_nav).toFixed(1)}`).join(" ");
  const benchPts = points.map((p, i) => `${xOf(i).toFixed(1)},${yOf(p.benchmark_nav).toFixed(1)}`).join(" ");
  const baseY = yOf(100);
  const lastStrat = points[points.length - 1].strategy_nav;
  const stratStroke = lastStrat >= 100 ? "var(--tone-pos)" : "var(--tone-neg)";
  const active = hoverIdx !== null && points[hoverIdx] ? points[hoverIdx] : points[points.length - 1];

  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-4">
          <span className="inline-flex items-center gap-1.5" style={{ color: "var(--text-bright)" }}>
            <span className="w-3 h-0.5 inline-block" style={{ background: stratStroke }} />
            FutureLens 事件策略净值
          </span>
          <span className="inline-flex items-center gap-1.5" style={{ color: "var(--text-dim)" }}>
            <span className="w-3 h-0.5 inline-block border-t border-dashed" style={{ borderColor: "var(--text-dim)" }} />
            标普500 (SPY) 同期基准
          </span>
        </div>
        <div className="technical text-[11px] flex items-center gap-3" style={{ color: "var(--text-secondary)" }}>
          <span>{active.date}</span>
          <span style={{ color: stratStroke }}>策略 {active.strategy_nav.toFixed(2)}</span>
          <span>SPY {active.benchmark_nav.toFixed(2)}</span>
          {active.trade_count > 0 && <span>当日结算 {active.trade_count} 笔</span>}
        </div>
      </div>

      <div
        className="rounded-xl border p-2 overflow-x-auto"
        style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
      >
        <svg viewBox={`0 0 ${w} ${h}`} className="w-full min-w-[520px] h-52 select-none">
          {/* Baseline 100 */}
          <line
            x1={padL}
            x2={w - padR}
            y1={baseY}
            y2={baseY}
            stroke="rgba(255,255,255,0.12)"
            strokeDasharray="3 3"
          />
          <text x={padL - 8} y={baseY + 3} textAnchor="end" fontSize="10" fill="rgba(255,255,255,0.45)">
            100
          </text>
          <text x={padL - 8} y={padT + 8} textAnchor="end" fontSize="10" fill="rgba(255,255,255,0.45)">
            {maxVal.toFixed(1)}
          </text>
          <text x={padL - 8} y={h - padB} textAnchor="end" fontSize="10" fill="rgba(255,255,255,0.45)">
            {minVal.toFixed(1)}
          </text>

          {/* Benchmark SPY Line */}
          <polyline
            fill="none"
            stroke="rgba(180,188,200,0.48)"
            strokeWidth="1.5"
            strokeDasharray="4 3"
            points={benchPts}
          />
          {/* Strategy Line */}
          <polyline
            fill="none"
            stroke={stratStroke}
            strokeWidth="2.2"
            strokeLinecap="round"
            strokeLinejoin="round"
            points={stratPts}
          />

          {/* Interactive Points */}
          {points.map((p, i) => {
            const cx = xOf(i);
            const cy = yOf(p.strategy_nav);
            const isHover = hoverIdx === i;
            return (
              <g key={`${p.date}-${i}`}>
                <circle
                  cx={cx}
                  cy={cy}
                  r={isHover ? 5 : 2.8}
                  fill={stratStroke}
                  opacity={isHover ? 1 : 0.78}
                />
                <rect
                  x={cx - 12}
                  y={padT}
                  width={24}
                  height={h - padT - padB}
                  fill="transparent"
                  onMouseEnter={() => setHoverIdx(i)}
                  onMouseLeave={() => setHoverIdx(null)}
                />
              </g>
            );
          })}

          {/* X-axis start & end dates */}
          <text x={padL} y={h - 8} textAnchor="start" fontSize="10" fill="rgba(255,255,255,0.45)">
            {points[0].date}
          </text>
          <text x={w - padR} y={h - 8} textAnchor="end" fontSize="10" fill="rgba(255,255,255,0.45)">
            {points[points.length - 1].date}
          </text>
        </svg>
      </div>
    </div>
  );
}

function downloadCsv(filename: string, headers: string[], rows: Array<Array<string | number | null | undefined>>) {
  const escape = (cell: string | number | null | undefined) => {
    const s = cell == null ? "" : String(cell);
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const csv = "\uFEFF" + [headers.map(escape).join(","), ...rows.map((r) => r.map(escape).join(","))].join("\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export default function QuantWorkbench() {
  const searchParams = useSearchParams();
  const initialTab = searchParams.get("tab") === "backtest" ? "backtest" : "radar";
  const initialTicker = searchParams.get("ticker") || "";

  const [tab, setTab] = useState<"radar" | "backtest">(initialTab);
  const [radarDomain, setRadarDomain] = useState("all");
  const [radarDays, setRadarDays] = useState(30);
  const [radar, setRadar] = useState<QuantRadarResponse | null>(null);
  const [radarLoading, setRadarLoading] = useState(true);
  const [radarError, setRadarError] = useState<string | null>(null);

  const [btParams, setBtParams] = useState<QuantBacktestParams>({
    days: 90,
    domain: "all",
    min_probability: 50,
    max_depth: 3,
    holding_days: 3,
    allow_short: true,
    fee_bps: 10,
    ticker: initialTicker || null,
  });
  const [backtest, setBacktest] = useState<QuantBacktestResponse | null>(null);
  const [btLoading, setBtLoading] = useState(false);
  const [btError, setBtError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setRadarLoading(true);
    setRadarError(null);
    v2Api
      .quantRadar({ days: radarDays, domain: radarDomain }, controller.signal)
      .then(setRadar)
      .catch((err) => {
        if (!controller.signal.aborted) setRadarError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setRadarLoading(false);
      });
    return () => controller.abort();
  }, [radarDays, radarDomain]);

  const runBacktest = useCallback((params: QuantBacktestParams, signal?: AbortSignal) => {
    setBtLoading(true);
    setBtError(null);
    v2Api
      .quantBacktest(params, signal)
      .then(setBacktest)
      .catch((err) => {
        if (!signal?.aborted) setBtError(errorMessage(err));
      })
      .finally(() => {
        if (!signal?.aborted) setBtLoading(false);
      });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    runBacktest(btParams, controller.signal);
    return () => controller.abort();
  }, [btParams, runBacktest]);

  const handleDrillTicker = (ticker: string) => {
    setBtParams((prev) => ({ ...prev, ticker }));
    setTab("backtest");
  };

  const handleExportCsv = () => {
    if (tab === "radar" && radar) {
      downloadCsv(
        `futurelens-quant-radar-${radar.days}d.csv`,
        ["标的", "名称", "板块", "最新价", "1日涨跌%", "5日涨跌%", "净信号分", "方向", "利好事件", "承压事件", "平均把握度%"],
        radar.assets.map((a) => [
          a.ticker,
          a.name_zh,
          a.sector,
          a.price,
          a.change_1d_pct,
          a.change_5d_pct,
          a.net_score,
          stanceMeta(a.stance).label,
          a.bullish_count,
          a.bearish_count,
          a.avg_probability,
        ]),
      );
      return;
    }
    if (backtest) {
      downloadCsv(
        `futurelens-backtest-T+${backtest.params.holding_days}.csv`,
        ["信号日期", "标的", "名称", "方向", "层级", "把握度%", "入场日", "入场价", "退出日", "退出价", "净收益%", "SPY同期%", "超额Alpha%", "状态", "关联事件"],
        backtest.trades.map((t) => [
          t.signal_date,
          t.ticker,
          t.name_zh,
          t.side === "long" ? "做多" : "做空",
          `第${t.depth_layer}层`,
          t.predicted_probability,
          t.entry_date,
          t.entry_price,
          t.exit_date,
          t.exit_price,
          t.net_return_pct,
          t.benchmark_pct,
          t.alpha_pct,
          t.status === "settled" ? "已结算" : t.status === "open" ? "持有中" : "待收盘",
          t.event_title,
        ]),
      );
    }
  };

  const activeAssetCount = useMemo(
    () => (radar ? radar.assets.filter((a) => a.signal_count > 0).length : 0),
    [radar],
  );

  return (
    <div className="max-w-6xl mx-auto px-5 sm:px-8 pt-7 pb-20 space-y-6">
      {/* Header */}
      <header className="flex flex-wrap items-start justify-between gap-4 pb-5 border-b" style={{ borderColor: "var(--border-subtle)" }}>
        <div className="space-y-1.5">
          <div className="flex items-center gap-2.5">
            <h1 className="text-[22px] font-semibold tracking-tight" style={{ color: "var(--text-bright)" }}>
              ⚡ 量化信号与事件回测
            </h1>
            <span
              className="px-2 py-0.5 rounded text-[11px] border technical"
              style={{ borderColor: "var(--border-subtle)", color: "var(--text-secondary)", background: "var(--bg-surface)" }}
            >
              无未来数据 · 真实行情校验
            </span>
          </div>
          <p className="text-[13px] max-w-2xl leading-relaxed" style={{ color: "var(--text-secondary)" }}>
            将 FutureLens 推演出的全球事件影响链映射至真实美股 / ETF / 大宗商品行情，自动汇总多空信号并按真实日线收盘价回测胜率与超额收益（仅作研究验证，不构成投资建议）。
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleExportCsv}
            disabled={(tab === "radar" && !radar) || (tab === "backtest" && !backtest)}
            className="px-3.5 py-2 rounded-xl border text-xs font-medium transition hover:border-white/25 disabled:opacity-40"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
          >
            ↓ 导出 CSV 信号表
          </button>
          <Link
            href="/forecasts"
            className="px-3.5 py-2 rounded-xl border text-xs transition hover:border-white/25"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}
          >
            准确度核验台 →
          </Link>
        </div>
      </header>

      {/* Top Mode Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div
          className="inline-flex p-1 rounded-xl border"
          style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        >
          <button
            type="button"
            onClick={() => setTab("radar")}
            className="px-4 py-1.5 rounded-lg text-[13px] font-medium transition"
            style={{
              background: tab === "radar" ? "rgba(240,242,246,0.12)" : "transparent",
              color: tab === "radar" ? "var(--text-bright)" : "var(--text-secondary)",
            }}
          >
            全球资产信号雷达 {activeAssetCount > 0 ? `(${activeAssetCount})` : ""}
          </button>
          <button
            type="button"
            onClick={() => setTab("backtest")}
            className="px-4 py-1.5 rounded-lg text-[13px] font-medium transition"
            style={{
              background: tab === "backtest" ? "rgba(240,242,246,0.12)" : "transparent",
              color: tab === "backtest" ? "var(--text-bright)" : "var(--text-secondary)",
            }}
          >
            事件驱动策略回测 {backtest ? `(${backtest.summary.total_signals})` : ""}
          </button>
        </div>

        {tab === "radar" && (
          <div className="flex flex-wrap items-center gap-2">
            {DOMAIN_OPTIONS.map((d) => (
              <button
                key={d.key}
                type="button"
                onClick={() => setRadarDomain(d.key)}
                className="px-2.5 py-1 rounded-lg text-xs border transition"
                style={{
                  background: radarDomain === d.key ? "rgba(240,242,246,0.11)" : "transparent",
                  borderColor: radarDomain === d.key ? "var(--border-default)" : "var(--border-subtle)",
                  color: radarDomain === d.key ? "var(--text-bright)" : "var(--text-secondary)",
                }}
              >
                {d.label}
              </button>
            ))}
            <select
              aria-label="信号统计窗口"
              value={radarDays}
              onChange={(e) => setRadarDays(Number(e.target.value))}
              className="px-2.5 py-1 rounded-lg border text-xs technical"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
            >
              <option value={7}>近 7 天</option>
              <option value={30}>近 30 天</option>
              <option value={90}>近 90 天</option>
            </select>
          </div>
        )}
      </div>

      {/* TAB 1: ASSET SIGNAL RADAR */}
      {tab === "radar" && (
        <section className="space-y-5">
          {radarError && <div className="error-banner">{radarError}</div>}

          {radar && (
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="p-3.5 rounded-xl border" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>活跃事件信号标的</div>
                <div className="text-xl font-semibold mt-1 technical" style={{ color: "var(--text-bright)" }}>
                  {radar.summary.active_signal_assets}
                  <span className="text-xs font-normal ml-1" style={{ color: "var(--text-dim)" }}>/ {radar.summary.tracked_assets}</span>
                </div>
              </div>
              <div className="p-3.5 rounded-xl border" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>偏多共振资产</div>
                <div className="text-xl font-semibold mt-1 technical" style={{ color: "var(--tone-pos)" }}>
                  {radar.summary.bullish_assets}
                </div>
              </div>
              <div className="p-3.5 rounded-xl border" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>偏空承压资产</div>
                <div className="text-xl font-semibold mt-1 technical" style={{ color: "var(--tone-neg)" }}>
                  {radar.summary.bearish_assets}
                </div>
              </div>
              <div className="p-3.5 rounded-xl border" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>多空分歧资产</div>
                <div className="text-xl font-semibold mt-1 technical" style={{ color: "#e6b86a" }}>
                  {radar.summary.contested_assets}
                </div>
              </div>
            </div>
          )}

          {radarLoading ? (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {Array.from({ length: 6 }).map((_, i) => (
                <div key={i} className="h-48 rounded-2xl animate-pulse" style={{ background: "var(--bg-surface)" }} />
              ))}
            </div>
          ) : radar && radar.assets.length > 0 ? (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {radar.assets.map((asset) => {
                const st = stanceMeta(asset.stance);
                const barWidth = Math.min(100, Math.abs(asset.net_score));
                const sparkUp = (asset.change_20d_pct ?? asset.change_5d_pct ?? 0) >= 0;
                return (
                  <article
                    key={asset.ticker}
                    className="rounded-2xl border p-4 flex flex-col justify-between gap-3.5 transition hover:border-white/20"
                    style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
                  >
                    <div className="space-y-3">
                      {/* Asset Top Row */}
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="text-[16px] font-semibold technical" style={{ color: "var(--text-bright)" }}>
                              {asset.ticker}
                            </span>
                            <span
                              className="px-1.5 py-0.5 rounded text-[10px]"
                              style={{ background: st.bg, color: st.color }}
                            >
                              {st.label}
                            </span>
                          </div>
                          <div className="text-xs mt-0.5 truncate" style={{ color: "var(--text-secondary)" }}>
                            {asset.name_zh} · <span style={{ color: "var(--text-dim)" }}>{asset.sector}</span>
                          </div>
                        </div>

                        <div className="text-right technical shrink-0">
                          <div className="text-[15px] font-semibold" style={{ color: "var(--text-bright)" }}>
                            {asset.price != null ? `$${asset.price.toFixed(2)}` : "--"}
                          </div>
                          <div className="text-[11px] flex items-center justify-end gap-1.5">
                            <span style={{ color: pctColor(asset.change_1d_pct) }}>1日 {fmtPct(asset.change_1d_pct)}</span>
                            <span style={{ color: "var(--text-dim)" }}>·</span>
                            <span style={{ color: pctColor(asset.change_5d_pct) }}>5日 {fmtPct(asset.change_5d_pct)}</span>
                          </div>
                        </div>
                      </div>

                      {/* Conviction Meter + Sparkline */}
                      <div
                        className="rounded-xl p-2.5 border flex items-center justify-between gap-3"
                        style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
                      >
                        <div className="flex-1 min-w-0 space-y-1.5">
                          <div className="flex items-center justify-between text-[11px]">
                            <span style={{ color: "var(--text-dim)" }}>净信号强度</span>
                            <span className="font-semibold technical" style={{ color: st.color }}>
                              {asset.net_score > 0 ? `+${asset.net_score}` : asset.net_score}
                            </span>
                          </div>
                          <div className="h-1.5 rounded-full overflow-hidden" style={{ background: "rgba(255,255,255,0.06)" }}>
                            <div
                              className="h-full rounded-full transition-all"
                              style={{ width: `${barWidth}%`, background: st.color }}
                            />
                          </div>
                          <div className="text-[10.5px] technical flex items-center gap-2" style={{ color: "var(--text-dim)" }}>
                            <span style={{ color: "var(--tone-pos)" }}>多 {asset.bullish_count}</span>
                            <span style={{ color: "var(--tone-neg)" }}>空 {asset.bearish_count}</span>
                            {asset.avg_probability != null && <span>均把握 {asset.avg_probability}%</span>}
                          </div>
                        </div>
                        <MiniSparkline values={asset.sparkline} positive={sparkUp} />
                      </div>

                      {/* Top Linked Events */}
                      {asset.top_signals.length > 0 ? (
                        <div className="space-y-1.5">
                          {asset.top_signals.slice(0, 2).map((s) => (
                            <Link
                              key={`${asset.ticker}-${s.event_id}`}
                              href={`/predict?eventId=${encodeURIComponent(s.event_id)}`}
                              className="block text-xs leading-snug hover:underline truncate"
                              style={{ color: "var(--text-primary)" }}
                              title={s.event_title}
                            >
                              <span
                                className="mr-1.5 technical"
                                style={{
                                  color: s.side === "long" ? "var(--tone-pos)" : s.side === "short" ? "var(--tone-neg)" : "var(--text-dim)",
                                }}
                              >
                                {s.side === "long" ? "↗" : s.side === "short" ? "↘" : "⇄"} {s.predicted_probability}%
                              </span>
                              {s.event_title}
                            </Link>
                          ))}
                        </div>
                      ) : (
                        <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>
                          近期暂无直接映射到该标的的已推演事件。
                        </div>
                      )}
                    </div>

                    <div className="pt-2 border-t flex items-center justify-between text-[11px]" style={{ borderColor: "var(--border-subtle)" }}>
                      <span className="technical" style={{ color: "var(--text-dim)" }}>
                        {asset.latest_bar_date ? `日线至 ${asset.latest_bar_date}` : "行情待同步"}
                      </span>
                      <button
                        type="button"
                        onClick={() => handleDrillTicker(asset.ticker)}
                        className="font-medium transition hover:opacity-100 opacity-85"
                        style={{ color: "var(--text-bright)" }}
                      >
                        回测此标的 →
                      </button>
                    </div>
                  </article>
                );
              })}
            </div>
          ) : (
            <div className="p-8 rounded-2xl border text-center text-xs" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-dim)" }}>
              暂无量化信号数据，请先在「未来走向」中推演几条全球动态。
            </div>
          )}
        </section>
      )}

      {/* TAB 2: ZERO-LOOK-AHEAD EVENT BACKTEST */}
      {tab === "backtest" && (
        <section className="space-y-5">
          {/* Strategy Parameter Control Bar */}
          <div
            className="rounded-2xl border p-4 space-y-3"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-semibold" style={{ color: "var(--text-bright)" }}>
                事件驱动策略参数（严格按信号发布后首个真实交易日收盘价入场）
              </div>
              {btParams.ticker && (
                <button
                  type="button"
                  onClick={() => setBtParams((p) => ({ ...p, ticker: null }))}
                  className="px-2.5 py-1 rounded-lg border text-[11px] technical transition hover:border-white/30"
                  style={{ background: "rgba(240,242,246,0.1)", borderColor: "var(--border-default)", color: "var(--text-bright)" }}
                >
                  当前仅看标的：{btParams.ticker} ✕
                </button>
              )}
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5 text-xs">
              <label className="space-y-1 block">
                <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>领域范围</span>
                <select
                  value={btParams.domain}
                  onChange={(e) => setBtParams((p) => ({ ...p, domain: e.target.value }))}
                  className="w-full px-2.5 py-1.5 rounded-lg border"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                >
                  {DOMAIN_OPTIONS.map((d) => (
                    <option key={d.key} value={d.key}>{d.label}</option>
                  ))}
                </select>
              </label>

              <label className="space-y-1 block">
                <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>最低把握度</span>
                <select
                  value={btParams.min_probability}
                  onChange={(e) => setBtParams((p) => ({ ...p, min_probability: Number(e.target.value) }))}
                  className="w-full px-2.5 py-1.5 rounded-lg border technical"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                >
                  <option value={0}>不限概率</option>
                  <option value={50}>≥ 50%</option>
                  <option value={60}>≥ 60%</option>
                  <option value={65}>≥ 65%</option>
                  <option value={70}>≥ 70%</option>
                </select>
              </label>

              <label className="space-y-1 block">
                <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>持有窗口</span>
                <select
                  value={btParams.holding_days}
                  onChange={(e) => setBtParams((p) => ({ ...p, holding_days: Number(e.target.value) }))}
                  className="w-full px-2.5 py-1.5 rounded-lg border technical"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                >
                  <option value={1}>T+1 交易日</option>
                  <option value={3}>T+3 交易日</option>
                  <option value={5}>T+5 交易日</option>
                  <option value={10}>T+10 交易日</option>
                </select>
              </label>

              <label className="space-y-1 block">
                <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>传导层级</span>
                <select
                  value={btParams.max_depth}
                  onChange={(e) => setBtParams((p) => ({ ...p, max_depth: Number(e.target.value) }))}
                  className="w-full px-2.5 py-1.5 rounded-lg border"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                >
                  <option value={1}>仅第 1 层直接影响</option>
                  <option value={2}>包含第 1–2 层</option>
                  <option value={3}>全部 3 层</option>
                </select>
              </label>

              <label className="space-y-1 block">
                <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>交易方向</span>
                <select
                  value={btParams.allow_short ? "long_short" : "long_only"}
                  onChange={(e) => setBtParams((p) => ({ ...p, allow_short: e.target.value === "long_short" }))}
                  className="w-full px-2.5 py-1.5 rounded-lg border"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                >
                  <option value="long_short">多空双向</option>
                  <option value="long_only">仅做多（利好）</option>
                </select>
              </label>

              <label className="space-y-1 block">
                <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>双边成本</span>
                <select
                  value={btParams.fee_bps}
                  onChange={(e) => setBtParams((p) => ({ ...p, fee_bps: Number(e.target.value) }))}
                  className="w-full px-2.5 py-1.5 rounded-lg border technical"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                >
                  <option value={0}>0 bps (无滑点)</option>
                  <option value={10}>10 bps (0.10%)</option>
                  <option value={20}>20 bps (0.20%)</option>
                </select>
              </label>
            </div>
          </div>

          {btError && <div className="error-banner">{btError}</div>}

          {btLoading && !backtest ? (
            <div className="h-64 rounded-2xl animate-pulse" style={{ background: "var(--bg-surface)" }} />
          ) : backtest ? (
            <>
              {/* 4 KPI Summary Cards */}
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                <div className="p-4 rounded-2xl border space-y-1" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                  <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>策略累计净收益 · 超额 Alpha</div>
                  <div className="text-2xl font-semibold technical" style={{ color: pctColor(backtest.summary.cumulative_return_pct) }}>
                    {fmtPct(backtest.summary.cumulative_return_pct)}
                  </div>
                  <div className="text-[11px] technical" style={{ color: "var(--text-secondary)" }}>
                    SPY 基准 {fmtPct(backtest.summary.benchmark_return_pct)} · Alpha{" "}
                    <span style={{ color: pctColor(backtest.summary.alpha_pct) }}>{fmtPct(backtest.summary.alpha_pct)}</span>
                  </div>
                </div>

                <div className="p-4 rounded-2xl border space-y-1" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                  <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>方向胜率（已检验）</div>
                  <div className="text-2xl font-semibold technical" style={{ color: "var(--text-bright)" }}>
                    {backtest.summary.win_rate_pct != null ? `${backtest.summary.win_rate_pct}%` : "--"}
                  </div>
                  <div className="text-[11px] technical" style={{ color: "var(--text-secondary)" }}>
                    已结算 {backtest.summary.settled_trades} · 持有中 {backtest.summary.open_trades} · 待收盘 {backtest.summary.pending_trades}
                  </div>
                </div>

                <div className="p-4 rounded-2xl border space-y-1" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                  <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>最大回撤</div>
                  <div className="text-2xl font-semibold technical" style={{ color: "var(--tone-neg)" }}>
                    {fmtPct(backtest.summary.max_drawdown_pct)}
                  </div>
                  <div className="text-[11px]" style={{ color: "var(--text-secondary)" }}>
                    净值峰值至谷底最大跌幅
                  </div>
                </div>

                <div className="p-4 rounded-2xl border space-y-1" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                  <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>单笔平均净收益 · 盈亏比</div>
                  <div className="text-2xl font-semibold technical" style={{ color: pctColor(backtest.summary.avg_trade_return_pct) }}>
                    {fmtPct(backtest.summary.avg_trade_return_pct)}
                  </div>
                  <div className="text-[11px] technical" style={{ color: "var(--text-secondary)" }}>
                    盈亏比 {backtest.summary.profit_factor != null ? backtest.summary.profit_factor.toFixed(2) : "--"}
                  </div>
                </div>
              </div>

              {/* Equity Curve + Calibration Buckets */}
              <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
                <div
                  className="lg:col-span-8 rounded-2xl border p-4"
                  style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
                >
                  <EquityCurveChart points={backtest.equity_curve} />
                </div>

                <div
                  className="lg:col-span-4 rounded-2xl border p-4 space-y-3"
                  style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
                >
                  <div>
                    <h2 className="text-[13.5px] font-semibold" style={{ color: "var(--text-bright)" }}>
                      把握度分层校准
                    </h2>
                    <p className="text-[11px] mt-0.5" style={{ color: "var(--text-dim)" }}>
                      检验 3D 走向图中高概率分支是否真的比低概率更准
                    </p>
                  </div>
                  <div className="space-y-2.5">
                    {backtest.calibration_buckets.map((b) => (
                      <div
                        key={b.label}
                        className="p-3 rounded-xl border space-y-1.5"
                        style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
                      >
                        <div className="flex items-center justify-between text-xs">
                          <span style={{ color: "var(--text-primary)" }}>{b.label}</span>
                          <span className="technical text-[11px]" style={{ color: "var(--text-dim)" }}>
                            {b.trade_count} 笔
                          </span>
                        </div>
                        <div className="flex items-center justify-between text-xs technical">
                          <span style={{ color: "var(--text-secondary)" }}>
                            胜率 <strong style={{ color: "var(--text-bright)" }}>{b.win_rate_pct != null ? `${b.win_rate_pct}%` : "--"}</strong>
                          </span>
                          <span style={{ color: pctColor(b.avg_return_pct) }}>
                            均收益 {fmtPct(b.avg_return_pct)}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              {/* Trade Ledger Table */}
              <div
                className="rounded-2xl border overflow-hidden"
                style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
              >
                <div className="px-4 py-3 border-b flex items-center justify-between" style={{ borderColor: "var(--border-subtle)" }}>
                  <h2 className="text-[13.5px] font-semibold" style={{ color: "var(--text-bright)" }}>
                    逐笔事件交易核验账本 <span className="text-xs font-normal technical ml-1" style={{ color: "var(--text-dim)" }}>· {backtest.trades.length} 笔</span>
                  </h2>
                  <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>
                    点击事件标题可跳转回 3D 走向图核对依据
                  </span>
                </div>

                {backtest.trades.length === 0 ? (
                  <div className="p-8 text-center text-xs" style={{ color: "var(--text-dim)" }}>
                    当前筛选条件下暂无符合条件的事件交易信号，请调低最低把握度或切换领域。
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left border-collapse text-xs">
                      <thead>
                        <tr className="border-b text-[11px]" style={{ borderColor: "var(--border-subtle)", color: "var(--text-dim)" }}>
                          <th className="py-2.5 px-3 font-medium">信号日</th>
                          <th className="py-2.5 px-3 font-medium">标的</th>
                          <th className="py-2.5 px-3 font-medium">方向 / 概率</th>
                          <th className="py-2.5 px-3 font-medium">入场</th>
                          <th className="py-2.5 px-3 font-medium">退出</th>
                          <th className="py-2.5 px-3 font-medium text-right">净收益</th>
                          <th className="py-2.5 px-3 font-medium text-right">超额 Alpha</th>
                          <th className="py-2.5 px-3 font-medium">状态</th>
                          <th className="py-2.5 px-3 font-medium">触发事件</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y" style={{ borderColor: "var(--border-subtle)" }}>
                        {backtest.trades.map((tr) => {
                          const statusBadge =
                            tr.status === "settled"
                              ? { text: "已结算", color: "var(--tone-pos)", bg: "rgba(93,198,134,0.12)" }
                              : tr.status === "open"
                                ? { text: "持有中", color: "#e6b86a", bg: "rgba(230,184,106,0.12)" }
                                : { text: "待收盘", color: "var(--text-dim)", bg: "rgba(255,255,255,0.05)" };
                          return (
                            <tr key={`${tr.event_id}-${tr.ticker}-${tr.check_id}`} className="hover:bg-white/[0.02]">
                              <td className="py-2.5 px-3 technical whitespace-nowrap" style={{ color: "var(--text-secondary)" }}>
                                {tr.signal_date}
                              </td>
                              <td className="py-2.5 px-3 whitespace-nowrap">
                                <span className="font-semibold technical" style={{ color: "var(--text-bright)" }}>{tr.ticker}</span>
                                <span className="ml-1.5 text-[11px]" style={{ color: "var(--text-dim)" }}>{tr.name_zh}</span>
                              </td>
                              <td className="py-2.5 px-3 whitespace-nowrap technical">
                                <span style={{ color: tr.side === "long" ? "var(--tone-pos)" : "var(--tone-neg)" }}>
                                  {tr.side === "long" ? "做多 ↗" : "做空 ↘"}
                                </span>
                                <span className="ml-1.5" style={{ color: "var(--text-secondary)" }}>
                                  {tr.predicted_probability}% · L{tr.depth_layer}
                                </span>
                              </td>
                              <td className="py-2.5 px-3 technical whitespace-nowrap" style={{ color: "var(--text-secondary)" }}>
                                {tr.entry_date ? `${tr.entry_date} · $${tr.entry_price?.toFixed(2)}` : "--"}
                              </td>
                              <td className="py-2.5 px-3 technical whitespace-nowrap" style={{ color: "var(--text-secondary)" }}>
                                {tr.exit_date ? `${tr.exit_date} · $${tr.exit_price?.toFixed(2)}` : "--"}
                              </td>
                              <td className="py-2.5 px-3 technical text-right font-medium whitespace-nowrap" style={{ color: pctColor(tr.net_return_pct) }}>
                                {fmtPct(tr.net_return_pct)}
                              </td>
                              <td className="py-2.5 px-3 technical text-right whitespace-nowrap" style={{ color: pctColor(tr.alpha_pct) }}>
                                {fmtPct(tr.alpha_pct)}
                              </td>
                              <td className="py-2.5 px-3 whitespace-nowrap">
                                <span className="px-2 py-0.5 rounded text-[10.5px]" style={{ color: statusBadge.color, background: statusBadge.bg }}>
                                  {statusBadge.text}
                                </span>
                              </td>
                              <td className="py-2.5 px-3 max-w-[260px] truncate">
                                <Link
                                  href={`/predict?eventId=${encodeURIComponent(tr.event_id)}`}
                                  className="hover:underline"
                                  style={{ color: "var(--text-primary)" }}
                                  title={tr.event_title}
                                >
                                  {tr.event_title}
                                </Link>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </>
          ) : null}
        </section>
      )}
    </div>
  );
}
