"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, errorMessage } from "@/lib/api";
import {
  closeLocalPaperPosition,
  createLocalPaperPosition,
  deleteLocalPaperPosition,
  isLocalPaperId,
  loadLocalPaperPositions,
  mergeServerAndLocalPaper,
} from "@/lib/local-paper";
import {
  v2Api,
  type PaperPositionsResponse,
  type QuantBacktestParams,
  type QuantBacktestResponse,
  type QuantCalibrationProfile,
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

const MARKET_OPTIONS = [
  { key: "all", label: "全部市场" },
  { key: "us_tech", label: "美股与芯片" },
  { key: "china_hk", label: "中概与港A" },
  { key: "macro_fx", label: "宏观债汇" },
  { key: "energy_geo", label: "能源与避险" },
] as const;

const QUICK_TICKERS = [
  { ticker: "NVDA", label: "NVDA · 英伟达" },
  { ticker: "MSFT", label: "MSFT · 微软" },
  { ticker: "GOOGL", label: "GOOGL · 谷歌" },
  { ticker: "ASML", label: "ASML · 阿斯麦" },
  { ticker: "AVGO", label: "AVGO · 博通" },
  { ticker: "MU", label: "MU · 美光" },
  { ticker: "TSM", label: "TSM · 台积电" },
  { ticker: "QQQ", label: "QQQ · 纳指100" },
  { ticker: "9988.HK", label: "9988.HK · 阿里巴巴" },
  { ticker: "0700.HK", label: "0700.HK · 腾讯控股" },
  { ticker: "KWEB", label: "KWEB · 中概互联" },
  { ticker: "ASHR", label: "ASHR · 沪深300" },
  { ticker: "FXI", label: "FXI · 中国大盘" },
  { ticker: "SPY", label: "SPY · 标普500" },
  { ticker: "TLT", label: "TLT · 20年美债" },
  { ticker: "UUP", label: "UUP · 美元指数" },
  { ticker: "GLD", label: "GLD · 黄金 ETF" },
  { ticker: "USO", label: "USO · 原油 ETF" },
  { ticker: "BTC-USD", label: "BTC-USD · 比特币" },
] as const;

function fmtPct(v: number | null | undefined): string {
  if (typeof v !== "number" || Number.isNaN(v)) return "--";
  return v > 0 ? `+${v.toFixed(2)}%` : `${v.toFixed(2)}%`;
}

const CUSTOM_TICKERS_KEY = "futurelens_custom_quant_tickers_v1";

function loadCustomTickers(): string[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(CUSTOM_TICKERS_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string" && x.trim().length > 0).slice(0, 20) : [];
  } catch {
    return [];
  }
}

function saveCustomTickers(list: string[]) {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(CUSTOM_TICKERS_KEY, JSON.stringify(list.slice(0, 20)));
  } catch {
    // Ignore storage quota errors
  }
}

function fmtPrice(price: number | null | undefined, currency?: string): string {
  if (typeof price !== "number" || Number.isNaN(price)) return "--";
  const prefix = currency === "HKD" ? "HK$" : currency === "CNY" || currency === "JPY" ? "¥" : "$";
  return `${prefix}${price.toFixed(2)}`;
}

function fmtUsdSigned(v: number | null | undefined): string {
  if (typeof v !== "number" || Number.isNaN(v)) return "--";
  const sign = v > 0 ? "+" : v < 0 ? "-" : "";
  return `${sign}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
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

function EquityCurveChart({ points }: { points: QuantBacktestResponse["equity_curve"] }) {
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
          <line x1={padL} x2={w - padR} y1={baseY} y2={baseY} stroke="rgba(255,255,255,0.12)" strokeDasharray="3 3" />
          <text x={padL - 8} y={baseY + 3} textAnchor="end" fontSize="10" fill="rgba(255,255,255,0.45)">100</text>
          <text x={padL - 8} y={padT + 8} textAnchor="end" fontSize="10" fill="rgba(255,255,255,0.45)">{maxVal.toFixed(1)}</text>
          <text x={padL - 8} y={h - padB} textAnchor="end" fontSize="10" fill="rgba(255,255,255,0.45)">{minVal.toFixed(1)}</text>
          <polyline fill="none" stroke="rgba(180,188,200,0.48)" strokeWidth="1.5" strokeDasharray="4 3" points={benchPts} />
          <polyline fill="none" stroke={stratStroke} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" points={stratPts} />
          {points.map((p, i) => {
            const cx = xOf(i);
            const cy = yOf(p.strategy_nav);
            const isHover = hoverIdx === i;
            return (
              <g key={`${p.date}-${i}`}>
                <circle cx={cx} cy={cy} r={isHover ? 5 : 2.8} fill={stratStroke} opacity={isHover ? 1 : 0.78} />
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
          <text x={padL} y={h - 8} textAnchor="start" fontSize="10" fill="rgba(255,255,255,0.45)">{points[0].date}</text>
          <text x={w - padR} y={h - 8} textAnchor="end" fontSize="10" fill="rgba(255,255,255,0.45)">{points[points.length - 1].date}</text>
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
  const rawTab = searchParams.get("tab");
  const initialTab: "radar" | "backtest" | "paper" =
    rawTab === "backtest" ? "backtest" : rawTab === "paper" ? "paper" : "radar";
  const initialTicker = searchParams.get("ticker") || "";

  const [tab, setTab] = useState<"radar" | "backtest" | "paper">(initialTab);
  const [radarDomain, setRadarDomain] = useState("all");
  const [radarMarket, setRadarMarket] = useState("all");
  const [radarDays, setRadarDays] = useState(30);
  const [radarLayer, setRadarLayer] = useState<"all" | "deep_inference" | "news_pulse">("all");
  const [radar, setRadar] = useState<QuantRadarResponse | null>(null);
  const [radarLoading, setRadarLoading] = useState(true);
  const [radarError, setRadarError] = useState<string | null>(null);
  const [customTickers, setCustomTickers] = useState<string[]>([]);
  const [customInput, setCustomInput] = useState("");
  const [addingTicker, setAddingTicker] = useState(false);
  const [customNotice, setCustomNotice] = useState<string | null>(null);
  const [catalogList, setCatalogList] = useState<Array<{ ticker: string; name_zh: string; sector: string }>>([]);

  const [btParams, setBtParams] = useState<QuantBacktestParams>({
    days: 90,
    domain: "all",
    min_probability: 50,
    max_depth: 3,
    holding_days: 1,
    allow_short: true,
    fee_bps: 10,
    ticker: initialTicker || null,
  });
  const [backtest, setBacktest] = useState<QuantBacktestResponse | null>(null);
  const [btLoading, setBtLoading] = useState(false);
  const [btError, setBtError] = useState<string | null>(null);

  const [calibration, setCalibration] = useState<QuantCalibrationProfile | null>(null);
  const [paper, setPaper] = useState<PaperPositionsResponse | null>(null);
  const [paperLoading, setPaperLoading] = useState(false);
  const [paperBusy, setPaperBusy] = useState<string | null>(null);
  const [paperMsg, setPaperMsg] = useState<string | null>(null);
  const [paperError, setPaperError] = useState<string | null>(null);

  // Quick paper order form
  const [orderTicker, setOrderTicker] = useState("NVDA");
  const [orderSide, setOrderSide] = useState<"long" | "short">("long");
  const [orderNotional, setOrderNotional] = useState(10000);
  const [orderHoldDays, setOrderHoldDays] = useState(3);
  const [orderNotes, setOrderNotes] = useState("");

  useEffect(() => {
    setCustomTickers(loadCustomTickers());
    const controller = new AbortController();
    v2Api
      .quantCatalog(controller.signal)
      .then((res) => setCatalogList(res.items || []))
      .catch(() => {});
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setRadarLoading(true);
    setRadarError(null);
    v2Api
      .quantRadar(
        {
          days: radarDays,
          domain: radarDomain,
          market: radarMarket,
          signal_layer: radarLayer,
          extra_tickers: customTickers,
        },
        controller.signal,
      )
      .then(setRadar)
      .catch((err) => {
        if (!controller.signal.aborted) setRadarError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setRadarLoading(false);
      });
    return () => controller.abort();
  }, [radarDays, radarDomain, radarMarket, radarLayer, customTickers]);

  const handleAddCustomTicker = async (rawSymbol: string) => {
    const sym = rawSymbol.trim().toUpperCase();
    if (!sym) return;
    if (customTickers.includes(sym)) {
      setCustomNotice(`${sym} 已在你的自选雷达中。`);
      setCustomInput("");
      return;
    }
    setAddingTicker(true);
    setCustomNotice(null);
    try {
      const q = await v2Api.quantTickerQuote(sym);
      const next = [q.ticker, ...customTickers].slice(0, 20);
      setCustomTickers(next);
      saveCustomTickers(next);
      setCustomInput("");
      setCustomNotice(`已验证并加入 ${q.ticker}（${q.name_zh} · 真实现价 ${fmtPrice(q.price, q.currency)}）`);
    } catch (err) {
      setCustomNotice(errorMessage(err));
    } finally {
      setAddingTicker(false);
    }
  };

  const handleRemoveCustomTicker = (sym: string) => {
    const next = customTickers.filter((t) => t !== sym);
    setCustomTickers(next);
    saveCustomTickers(next);
  };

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

  const refreshPaperAndCalibration = useCallback((signal?: AbortSignal) => {
    setPaperLoading(true);
    Promise.allSettled([
      v2Api.quantCalibration(true, signal),
      v2Api.paperPositions("all", signal),
    ]).then(async ([cRes, pRes]) => {
      if (signal?.aborted) return;
      if (cRes.status === "fulfilled") setCalibration(cRes.value);
      const serverPaper = pRes.status === "fulfilled" ? pRes.value : null;

      // Mark any browser-local open positions to live Yahoo market prices
      const localOpenTickers = Array.from(
        new Set(loadLocalPaperPositions().filter((p) => p.status === "open").map((p) => p.ticker)),
      );
      const priceMap: Record<string, number> = {};
      if (localOpenTickers.length > 0) {
        const quoteResults = await Promise.allSettled(
          localOpenTickers.slice(0, 12).map((tk) => v2Api.quantTickerQuote(tk, signal)),
        );
        quoteResults.forEach((qr) => {
          if (qr.status === "fulfilled" && qr.value.price != null) {
            priceMap[qr.value.ticker] = qr.value.price;
          }
        });
      }
      if (!signal?.aborted) {
        setPaper(mergeServerAndLocalPaper(serverPaper, priceMap));
        setPaperLoading(false);
      }
    });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    refreshPaperAndCalibration(controller.signal);
    return () => controller.abort();
  }, [refreshPaperAndCalibration]);

  const handleDrillTicker = (ticker: string) => {
    setBtParams((prev) => ({ ...prev, ticker }));
    setTab("backtest");
  };

  const handleQuickPaperOpen = async (opts: {
    ticker: string;
    side: "long" | "short";
    notional_usd?: number;
    event_id?: string | null;
    event_title?: string | null;
    predicted_probability?: number;
    target_hold_days?: number;
    notes?: string;
  }) => {
    setPaperBusy(`open:${opts.ticker}`);
    setPaperError(null);
    setPaperMsg(null);
    try {
      const created = await v2Api.openPaperPosition({
        ticker: opts.ticker,
        side: opts.side,
        notional_usd: opts.notional_usd ?? 10000,
        event_id: opts.event_id ?? null,
        event_title: opts.event_title ?? null,
        predicted_probability: opts.predicted_probability ?? 65,
        target_hold_days: opts.target_hold_days ?? 3,
        notes: opts.notes,
      });
      setPaperMsg(
        `已按真实市价 ${fmtPrice(created.entry_price, created.currency)} ${created.side === "long" ? "模拟做多" : "模拟做空"} ${created.ticker}（$${created.notional_usd.toLocaleString()}）`,
      );
      refreshPaperAndCalibration();
      setTab("paper");
    } catch (err) {
      // Public visitors without team admin key get private browser-local paper trading backed by live Yahoo quotes!
      if (err instanceof ApiError && (err.status === 401 || err.status === 403 || err.code === "TEAM_AUTH_REQUIRED")) {
        try {
          const sym = opts.ticker.trim().toUpperCase();
          const quote = await v2Api.quantTickerQuote(sym);
          if (quote.price == null) {
            throw new Error(`暂时无法获取 ${sym} 的实时行情，无法按真实市价开仓。`);
          }
          const created = createLocalPaperPosition({
            ticker: quote.ticker,
            name_zh: quote.name_zh,
            sector: quote.sector,
            currency: quote.currency,
            entry_price: quote.price,
            side: opts.side,
            notional_usd: opts.notional_usd ?? 10000,
            event_id: opts.event_id ?? null,
            event_title: opts.event_title ?? null,
            predicted_probability: opts.predicted_probability ?? 65,
            target_hold_days: opts.target_hold_days ?? 3,
            notes: opts.notes,
          });
          setPaperMsg(
            `已按真实市价 ${fmtPrice(created.entry_price, created.currency)} ${created.side === "long" ? "模拟做多" : "模拟做空"} ${created.ticker}（$${created.notional_usd.toLocaleString()} · 保存在你的本机浏览器，互不干扰）`,
          );
          refreshPaperAndCalibration();
          setTab("paper");
          return;
        } catch (localErr) {
          setPaperError(errorMessage(localErr));
          return;
        }
      }
      setPaperError(errorMessage(err));
    } finally {
      setPaperBusy(null);
    }
  };

  const handleClosePosition = async (positionId: string) => {
    setPaperBusy(`close:${positionId}`);
    setPaperError(null);
    setPaperMsg(null);
    try {
      if (isLocalPaperId(positionId)) {
        const target = loadLocalPaperPositions().find((p) => p.id === positionId);
        if (!target) throw new Error("未找到该笔本机模拟持仓。");
        const quote = await v2Api.quantTickerQuote(target.ticker).catch(() => null);
        const exitPrice = quote?.price ?? target.current_price ?? target.entry_price;
        const closed = closeLocalPaperPosition(positionId, exitPrice);
        if (closed) {
          setPaperMsg(
            `已按真实市价 ${fmtPrice(closed.exit_price, closed.currency)} 平仓 ${closed.ticker}，实现盈亏 ${fmtPct(closed.pnl_pct)}（${fmtUsdSigned(closed.pnl_usd)}）`,
          );
        }
        refreshPaperAndCalibration();
        return;
      }
      const closed = await v2Api.closePaperPosition(positionId);
      setPaperMsg(
        `已按市价 ${fmtPrice(closed.exit_price, closed.currency)} 平仓 ${closed.ticker}，实现盈亏 ${fmtPct(closed.pnl_pct)}（${fmtUsdSigned(closed.pnl_usd)}）`,
      );
      refreshPaperAndCalibration();
    } catch (err) {
      setPaperError(errorMessage(err));
    } finally {
      setPaperBusy(null);
    }
  };

  const handleDeletePosition = async (positionId: string) => {
    setPaperBusy(`del:${positionId}`);
    try {
      if (isLocalPaperId(positionId)) {
        deleteLocalPaperPosition(positionId);
        refreshPaperAndCalibration();
        return;
      }
      await v2Api.deletePaperPosition(positionId);
      refreshPaperAndCalibration();
    } catch (err) {
      setPaperError(errorMessage(err));
    } finally {
      setPaperBusy(null);
    }
  };

  const handleExportCsv = () => {
    if (tab === "radar" && radar) {
      downloadCsv(
        `futurelens-quant-radar-${radar.days}d.csv`,
        ["标的", "名称", "板块", "市场", "最新价", "1日涨跌%", "5日涨跌%", "净信号分", "方向", "利好事件", "承压事件", "平均把握度%"],
        radar.assets.map((a) => [
          a.ticker,
          a.name_zh,
          a.sector,
          a.market || "",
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
    if (tab === "paper" && paper) {
      downloadCsv(
        "futurelens-paper-portfolio.csv",
        ["开仓时间", "标的", "名称", "方向", "名义仓位USD", "开仓价", "现价/平仓价", "盈亏%", "盈亏USD", "把握度%", "状态", "关联事件"],
        paper.items.map((p) => [
          p.created_at,
          p.ticker,
          p.name_zh,
          p.side === "long" ? "做多" : "做空",
          p.notional_usd,
          p.entry_price,
          p.exit_price ?? p.current_price,
          p.pnl_pct,
          p.pnl_usd,
          p.predicted_probability,
          p.status === "open" ? "持仓中" : "已平仓",
          p.event_title,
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
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-[22px] font-semibold tracking-tight" style={{ color: "var(--text-bright)" }}>
              ⚡ 量化信号与事件回测
            </h1>
            <span
              className="px-2 py-0.5 rounded text-[11px] border technical"
              style={{ borderColor: "var(--border-subtle)", color: "var(--text-secondary)", background: "var(--bg-surface)" }}
            >
              78+ 全球内置标的 · 支持任意美/港/A股代码 · 真实行情
            </span>
          </div>
          <p className="text-[13px] max-w-2xl leading-relaxed" style={{ color: "var(--text-secondary)" }}>
            覆盖美股芯片、中概与港 A 股、宏观债汇及大宗商品，按真实行情执行无未来数据事件回测、概率自校准与前瞻模拟持仓追踪（仅作研究验证，不构成投资建议）。
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleExportCsv}
            disabled={(tab === "radar" && !radar) || (tab === "backtest" && !backtest) || (tab === "paper" && !paper)}
            className="px-3.5 py-2 rounded-xl border text-xs font-medium transition hover:border-white/25 disabled:opacity-40"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
          >
            ↓ 导出 CSV 表格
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

      {tab === "backtest" && backtest && (
        <div
          className="px-4 py-2.5 rounded-xl border text-xs flex flex-wrap items-center justify-between gap-2"
          style={{
            background: "rgba(217,199,158,0.06)",
            borderColor: "rgba(217,199,158,0.28)",
            color: "var(--text-secondary)",
          }}
        >
          <span>
            <strong style={{ color: "var(--tone-beacon)" }}>研究样本提示：</strong>
            当前回测窗口包含 <strong style={{ color: "var(--text-bright)" }}>{backtest.summary.evaluated_trades}</strong> 笔已结算/持有样本
            {backtest.summary.evaluated_trades < 30 ? "（小样本阶段，统计波动较大）" : ""}
            ，所有收益与 Alpha 均基于历史收盘价无前视偏差测算，仅用于量化研究与模型校准，不构成任何投资建议或收益承诺。
          </span>
        </div>
      )}

      {/* Top Mode Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div
          className="inline-flex flex-wrap p-1 rounded-xl border"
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
          <button
            type="button"
            onClick={() => setTab("paper")}
            className="px-4 py-1.5 rounded-lg text-[13px] font-medium transition"
            style={{
              background: tab === "paper" ? "rgba(240,242,246,0.12)" : "transparent",
              color: tab === "paper" ? "var(--text-bright)" : "var(--text-secondary)",
            }}
          >
            概率自校准与模拟实盘 {paper && paper.summary.open_count > 0 ? `(${paper.summary.open_count})` : ""}
          </button>
        </div>

        {tab === "radar" && (
          <div className="flex flex-wrap items-center gap-2">
            {MARKET_OPTIONS.map((m) => (
              <button
                key={m.key}
                type="button"
                onClick={() => setRadarMarket(m.key)}
                className="px-2.5 py-1 rounded-lg text-xs border transition"
                style={{
                  background: radarMarket === m.key ? "rgba(240,242,246,0.11)" : "transparent",
                  borderColor: radarMarket === m.key ? "var(--border-default)" : "var(--border-subtle)",
                  color: radarMarket === m.key ? "var(--text-bright)" : "var(--text-secondary)",
                }}
              >
                {m.label}
              </button>
            ))}
            <select
              aria-label="事件领域筛选"
              value={radarDomain}
              onChange={(e) => setRadarDomain(e.target.value)}
              className="px-2.5 py-1 rounded-lg border text-xs"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
            >
              {DOMAIN_OPTIONS.map((d) => (
                <option key={d.key} value={d.key}>{d.label}</option>
              ))}
            </select>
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

      {paperMsg && (
        <div
          className="px-4 py-2.5 rounded-xl border text-xs flex items-center justify-between gap-2"
          style={{ background: "rgba(93,198,134,0.08)", borderColor: "rgba(93,198,134,0.3)", color: "var(--tone-pos)" }}
        >
          <span>✓ {paperMsg}</span>
          <button type="button" onClick={() => setPaperMsg(null)} className="opacity-70 hover:opacity-100">✕</button>
        </div>
      )}
      {paperError && <div className="error-banner">{paperError}</div>}

      {/* TAB 1: ASSET SIGNAL RADAR */}
      {tab === "radar" && (
        <section className="space-y-5">
          {/* Custom Global Ticker Bar (stored per-visitor in browser localStorage, validated against live Yahoo Finance) */}
          <div
            className="rounded-2xl border p-3.5 space-y-2.5"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void handleAddCustomTicker(customInput);
              }}
              className="flex flex-wrap items-center gap-2 text-xs"
            >
              <span className="font-medium shrink-0" style={{ color: "var(--text-bright)" }}>
                + 自选任意股票 / ETF
              </span>
              <input
                type="text"
                value={customInput}
                onChange={(e) => setCustomInput(e.target.value)}
                placeholder="输入代码如 PLTR、ARM、1810.HK、688256.SS、300750.SZ、ETH-USD…"
                className="flex-1 min-w-[240px] px-3 py-1.5 rounded-lg border technical"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
              />
              <button
                type="submit"
                disabled={addingTicker || !customInput.trim()}
                className="px-3.5 py-1.5 rounded-lg text-xs font-medium transition hover:opacity-90 disabled:opacity-40"
                style={{ background: "var(--text-bright)", color: "#111214" }}
              >
                {addingTicker ? "校验行情中…" : "加入雷达"}
              </button>
              <div className="flex flex-wrap items-center gap-1.5">
                {["PLTR", "ARM", "1810.HK", "0981.HK", "688256.SS", "300750.SZ"].map((tk) => (
                  <button
                    key={tk}
                    type="button"
                    disabled={addingTicker}
                    onClick={() => void handleAddCustomTicker(tk)}
                    className="px-2 py-0.5 rounded border text-[11px] technical transition hover:border-white/25"
                    style={{ borderColor: "var(--border-subtle)", color: "var(--text-dim)", background: "var(--bg-surface-inset)" }}
                  >
                    +{tk}
                  </button>
                ))}
              </div>
            </form>
            {customTickers.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                <span style={{ color: "var(--text-dim)" }}>我的自选：</span>
                {customTickers.map((tk) => (
                  <span
                    key={tk}
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md border technical"
                    style={{ background: "rgba(240,242,246,0.08)", borderColor: "var(--border-default)", color: "var(--text-bright)" }}
                  >
                    {tk}
                    <button
                      type="button"
                      onClick={() => handleRemoveCustomTicker(tk)}
                      aria-label={`移除 ${tk}`}
                      className="opacity-65 hover:opacity-100 ml-0.5"
                    >
                      ✕
                    </button>
                  </span>
                ))}
              </div>
            )}
            {customNotice && (
              <div className="text-[11.5px]" style={{ color: "var(--text-secondary)" }}>
                {customNotice}
              </div>
            )}
          </div>

          {/* Dual-Layer Signal Orbit Switcher: Deep 3D Causal Inference vs Real-Time Zero-LLM News Pulse */}
          <div
            className="rounded-2xl border p-3 flex flex-wrap items-center justify-between gap-3"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <div className="flex flex-wrap items-center gap-1.5">
              {(
                [
                  { id: "all", label: "⚡ 全部双轨信号", count: radar?.summary.total_signals },
                  { id: "deep_inference", label: "🧠 仅深度 3D 推演", count: radar?.summary.deep_signals_total },
                  { id: "news_pulse", label: "📰 仅新闻实时快讯（免推演）", count: radar?.summary.pulse_signals_total },
                ] as const
              ).map((opt) => {
                const active = radarLayer === opt.id;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setRadarLayer(opt.id)}
                    className="px-3 py-1.5 rounded-lg text-xs font-medium border transition"
                    style={{
                      background: active ? "rgba(240,242,246,0.12)" : "var(--bg-surface-inset)",
                      borderColor: active ? "var(--border-default)" : "var(--border-subtle)",
                      color: active ? "var(--text-bright)" : "var(--text-secondary)",
                    }}
                  >
                    {opt.label}
                    {typeof opt.count === "number" ? ` (${opt.count})` : ""}
                  </button>
                );
              })}
            </div>
            <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>
              📰 实时快讯由全球 26 源新闻自动实时驱动（无需 API） · 🧠 深度推演来自 3D 因果链分析
            </div>
          </div>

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
                const defaultSide: "long" | "short" = asset.stance === "bearish" ? "short" : "long";
                const topEv = asset.top_signals[0];
                return (
                  <article
                    key={asset.ticker}
                    className="rounded-2xl border p-4 flex flex-col justify-between gap-3.5 transition hover:border-white/20"
                    style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
                  >
                    <div className="space-y-3">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="text-[16px] font-semibold technical" style={{ color: "var(--text-bright)" }}>
                              {asset.ticker}
                            </span>
                            <span className="px-1.5 py-0.5 rounded text-[10px]" style={{ background: st.bg, color: st.color }}>
                              {st.label}
                            </span>
                          </div>
                          <div className="text-xs mt-0.5 truncate" style={{ color: "var(--text-secondary)" }}>
                            {asset.name_zh} · <span style={{ color: "var(--text-dim)" }}>{asset.sector}</span>
                          </div>
                        </div>

                        <div className="text-right technical shrink-0">
                          <div className="text-[15px] font-semibold" style={{ color: "var(--text-bright)" }}>
                            {fmtPrice(asset.price, asset.currency)}
                          </div>
                          <div className="text-[11px] flex items-center justify-end gap-1.5">
                            <span style={{ color: pctColor(asset.change_1d_pct) }}>1日 {fmtPct(asset.change_1d_pct)}</span>
                            <span style={{ color: "var(--text-dim)" }}>·</span>
                            <span style={{ color: pctColor(asset.change_5d_pct) }}>5日 {fmtPct(asset.change_5d_pct)}</span>
                          </div>
                        </div>
                      </div>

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
                            <div className="h-full rounded-full transition-all" style={{ width: `${barWidth}%`, background: st.color }} />
                          </div>
                          <div className="text-[10.5px] technical flex items-center gap-2" style={{ color: "var(--text-dim)" }}>
                            <span style={{ color: "var(--tone-pos)" }}>多 {asset.bullish_count}</span>
                            <span style={{ color: "var(--tone-neg)" }}>空 {asset.bearish_count}</span>
                            {asset.avg_probability != null && <span>均把握 {asset.avg_probability}%</span>}
                          </div>
                        </div>
                        <MiniSparkline values={asset.sparkline} positive={sparkUp} />
                      </div>

                      {/* Dual-Track Score Badges: Deep 3D Inference vs Zero-LLM Real-Time News Pulse */}
                      <div className="grid grid-cols-2 gap-1.5 text-[10.5px] technical">
                        <div
                          className="px-2 py-1 rounded-lg border flex items-center justify-between"
                          style={{
                            background: (asset.deep_signal_count ?? 0) > 0 ? "rgba(217,199,158,0.08)" : "var(--bg-surface-inset)",
                            borderColor: (asset.deep_signal_count ?? 0) > 0 ? "rgba(217,199,158,0.3)" : "var(--border-subtle)",
                          }}
                        >
                          <span style={{ color: (asset.deep_signal_count ?? 0) > 0 ? "var(--tone-beacon)" : "var(--text-dim)" }}>
                            🧠 推演 ({asset.deep_signal_count ?? 0})
                          </span>
                          <span
                            className="font-semibold"
                            style={{
                              color:
                                (asset.deep_net_score ?? 0) > 0
                                  ? "var(--tone-pos)"
                                  : (asset.deep_net_score ?? 0) < 0
                                    ? "var(--tone-neg)"
                                    : "var(--text-dim)",
                            }}
                          >
                            {(asset.deep_signal_count ?? 0) > 0
                              ? (asset.deep_net_score ?? 0) > 0
                                ? `+${asset.deep_net_score}`
                                : asset.deep_net_score
                              : "--"}
                          </span>
                        </div>
                        <div
                          className="px-2 py-1 rounded-lg border flex items-center justify-between"
                          style={{
                            background: (asset.pulse_signal_count ?? 0) > 0 ? "rgba(120,178,225,0.08)" : "var(--bg-surface-inset)",
                            borderColor: (asset.pulse_signal_count ?? 0) > 0 ? "rgba(120,178,225,0.28)" : "var(--border-subtle)",
                          }}
                        >
                          <span style={{ color: (asset.pulse_signal_count ?? 0) > 0 ? "#8bc4f0" : "var(--text-dim)" }}>
                            📰 快讯 ({asset.pulse_signal_count ?? 0})
                          </span>
                          <span
                            className="font-semibold"
                            style={{
                              color:
                                (asset.pulse_net_score ?? 0) > 0
                                  ? "var(--tone-pos)"
                                  : (asset.pulse_net_score ?? 0) < 0
                                    ? "var(--tone-neg)"
                                    : "var(--text-dim)",
                            }}
                          >
                            {(asset.pulse_signal_count ?? 0) > 0
                              ? (asset.pulse_net_score ?? 0) > 0
                                ? `+${asset.pulse_net_score}`
                                : asset.pulse_net_score
                              : "--"}
                          </span>
                        </div>
                      </div>

                      {asset.top_signals.length > 0 ? (
                        <div className="space-y-1.5">
                          {asset.top_signals.slice(0, 3).map((s) => {
                            const isDeep = s.signal_layer !== "news_pulse";
                            const href =
                              isDeep || (s.event_id && !s.event_id.startsWith("news:"))
                                ? `/predict?eventId=${encodeURIComponent(s.event_id)}`
                                : s.news_id
                                  ? `/news/${encodeURIComponent(s.news_id)}`
                                  : "/predict";
                            return (
                              <Link
                                key={`${asset.ticker}-${s.signal_layer ?? "deep"}-${s.event_id}-${s.news_id ?? ""}`}
                                href={href}
                                className="block text-xs leading-snug hover:underline truncate"
                                style={{ color: "var(--text-primary)" }}
                                title={`${isDeep ? "[深度3D推演]" : `[实时快讯 · ${s.source_name || "新闻"}]`} ${s.event_title}`}
                              >
                                <span
                                  className="mr-1 px-1 py-0.2 rounded text-[10px]"
                                  style={{
                                    background: isDeep ? "rgba(217,199,158,0.14)" : "rgba(120,178,225,0.14)",
                                    color: isDeep ? "var(--tone-beacon)" : "#8bc4f0",
                                  }}
                                >
                                  {isDeep ? "推演" : "快讯"}
                                </span>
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
                            );
                          })}
                        </div>
                      ) : (
                        <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>
                          近期暂无直接映射到该标的新闻或推演信号。
                        </div>
                      )}
                    </div>

                    <div className="pt-2 border-t flex items-center justify-between gap-2 text-[11px]" style={{ borderColor: "var(--border-subtle)" }}>
                      <button
                        type="button"
                        disabled={paperBusy === `open:${asset.ticker}`}
                        onClick={() =>
                          handleQuickPaperOpen({
                            ticker: asset.ticker,
                            side: defaultSide,
                            event_id:
                              topEv?.event_id && !topEv.event_id.startsWith("news:") ? topEv.event_id : null,
                            event_title: topEv?.event_title ?? `${asset.name_zh} 信号跟踪`,
                            predicted_probability: Math.round(asset.avg_probability ?? 65),
                          })
                        }
                        className="px-2.5 py-1 rounded-lg border transition hover:border-white/25 disabled:opacity-50"
                        style={{ borderColor: "var(--border-subtle)", color: "var(--text-secondary)", background: "var(--bg-surface-inset)" }}
                      >
                        {paperBusy === `open:${asset.ticker}` ? "开仓中…" : `+ 模拟${defaultSide === "long" ? "做多" : "做空"}`}
                      </button>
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
              当前市场筛选下暂无资产记录，切换「全部市场」即可查看完整列表。
            </div>
          )}
        </section>
      )}

      {/* TAB 2: ZERO-LOOK-AHEAD EVENT BACKTEST */}
      {tab === "backtest" && (
        <section className="space-y-5">
          <div className="rounded-2xl border p-4 space-y-3" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-semibold" style={{ color: "var(--text-bright)" }}>
                事件驱动策略参数（严格按信号发布后首个真实交易日收盘价入场）
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {(
                  [
                    { id: "all", label: "⚡ 双轨合并" },
                    { id: "deep_inference", label: "🧠 仅深度推演" },
                    { id: "news_pulse", label: "📰 仅新闻实时" },
                  ] as const
                ).map((opt) => {
                  const active = (btParams.signal_layer ?? "all") === opt.id;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      onClick={() => setBtParams((p) => ({ ...p, signal_layer: opt.id }))}
                      className="px-2.5 py-1 rounded-lg border text-[11px] transition"
                      style={{
                        background: active ? "rgba(240,242,246,0.12)" : "var(--bg-surface-inset)",
                        borderColor: active ? "var(--border-default)" : "var(--border-subtle)",
                        color: active ? "var(--text-bright)" : "var(--text-secondary)",
                      }}
                    >
                      {opt.label}
                    </button>
                  );
                })}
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
                <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>持有窗口（实测短线更优）</span>
                <select
                  value={btParams.holding_days}
                  onChange={(e) => setBtParams((p) => ({ ...p, holding_days: Number(e.target.value) }))}
                  className="w-full px-2.5 py-1.5 rounded-lg border technical"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                >
                  <option value={1}>T+1 交易日（推荐）</option>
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
                  <div className="text-[11px]" style={{ color: "var(--text-secondary)" }}>净值峰值至谷底最大跌幅</div>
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

              <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
                <div className="lg:col-span-8 rounded-2xl border p-4" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                  <EquityCurveChart points={backtest.equity_curve} />
                </div>

                <div className="lg:col-span-4 rounded-2xl border p-4 space-y-3" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                  <div>
                    <h2 className="text-[13.5px] font-semibold" style={{ color: "var(--text-bright)" }}>把握度分层校准</h2>
                    <p className="text-[11px] mt-0.5" style={{ color: "var(--text-dim)" }}>检验 3D 走向图中高概率分支是否真的比低概率更准</p>
                  </div>
                  <div className="space-y-2.5">
                    {backtest.calibration_buckets.map((b) => (
                      <div key={b.label} className="p-3 rounded-xl border space-y-1.5" style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}>
                        <div className="flex items-center justify-between text-xs">
                          <span style={{ color: "var(--text-primary)" }}>{b.label}</span>
                          <span className="technical text-[11px]" style={{ color: "var(--text-dim)" }}>{b.trade_count} 笔</span>
                        </div>
                        <div className="flex items-center justify-between text-xs technical">
                          <span style={{ color: "var(--text-secondary)" }}>
                            胜率 <strong style={{ color: "var(--text-bright)" }}>{b.win_rate_pct != null ? `${b.win_rate_pct}%` : "--"}</strong>
                          </span>
                          <span style={{ color: pctColor(b.avg_return_pct) }}>均收益 {fmtPct(b.avg_return_pct)}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              <div className="rounded-2xl border overflow-hidden" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                <div className="px-4 py-3 border-b flex items-center justify-between" style={{ borderColor: "var(--border-subtle)" }}>
                  <h2 className="text-[13.5px] font-semibold" style={{ color: "var(--text-bright)" }}>
                    逐笔事件交易核验账本 <span className="text-xs font-normal technical ml-1" style={{ color: "var(--text-dim)" }}>· {backtest.trades.length} 笔</span>
                  </h2>
                  <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>点击事件标题可跳转回 3D 走向图核对依据</span>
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
                              <td className="py-2.5 px-3 technical whitespace-nowrap" style={{ color: "var(--text-secondary)" }}>{tr.signal_date}</td>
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
                                <Link href={`/predict?eventId=${encodeURIComponent(tr.event_id)}`} className="hover:underline" style={{ color: "var(--text-primary)" }} title={tr.event_title}>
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

      {/* TAB 3: EMPIRICAL PROBABILITY SELF-CALIBRATION & PAPER PORTFOLIO */}
      {tab === "paper" && (
        <section className="space-y-6">
          {/* Self-Calibration Engine Card */}
          <div className="rounded-2xl border p-5 space-y-4" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 className="text-[15px] font-semibold" style={{ color: "var(--text-bright)" }}>
                  ◎ 真实反馈概率自校准引擎
                </h2>
                <p className="text-xs mt-1" style={{ color: "var(--text-secondary)" }}>
                  自动汇总「3–4 天核验结果」与「真实收盘行情方向检验」，采用贝叶斯平滑收缩把 3D 走向图概率动态拉回真实命中率，避免小样本过拟合。
                </p>
              </div>
              {calibration && (
                <div
                  className="px-3 py-1.5 rounded-xl border text-xs technical"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-bright)" }}
                >
                  当前全局校准系数：<strong>×{calibration.overall.multiplier.toFixed(2)}</strong>
                  <span className="ml-2 text-[11px]" style={{ color: "var(--text-dim)" }}>
                    ({calibration.sources_breakdown.total_observations} 条真实检验)
                  </span>
                </div>
              )}
            </div>

            {calibration ? (
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                <div className="space-y-2">
                  <div className="text-xs font-medium" style={{ color: "var(--text-secondary)" }}>分领域概率校准</div>
                  {calibration.by_domain.map((b) => (
                    <div
                      key={b.key}
                      className="p-3 rounded-xl border flex flex-wrap items-center justify-between gap-2 text-xs"
                      style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
                    >
                      <div className="space-y-0.5">
                        <div className="font-medium" style={{ color: "var(--text-bright)" }}>
                          {b.label}{" "}
                          <span className="technical text-[11px] font-normal" style={{ color: "var(--text-dim)" }}>
                            · {b.sample_count} 样本
                          </span>
                        </div>
                        <div className="text-[11px]" style={{ color: "var(--text-secondary)" }}>{b.verdict_zh}</div>
                      </div>
                      <div className="text-right technical shrink-0">
                        <div style={{ color: "var(--text-bright)" }}>×{b.multiplier.toFixed(2)}</div>
                        <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>
                          预 {b.raw_avg_predicted_pct ?? "--"}% / 实 {b.empirical_hit_rate_pct ?? "--"}%
                        </div>
                      </div>
                    </div>
                  ))}
                </div>

                <div className="space-y-2">
                  <div className="text-xs font-medium" style={{ color: "var(--text-secondary)" }}>分传导层级校准</div>
                  {calibration.by_depth.map((b) => (
                    <div
                      key={b.key}
                      className="p-3 rounded-xl border flex flex-wrap items-center justify-between gap-2 text-xs"
                      style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
                    >
                      <div className="space-y-0.5">
                        <div className="font-medium" style={{ color: "var(--text-bright)" }}>
                          {b.label}{" "}
                          <span className="technical text-[11px] font-normal" style={{ color: "var(--text-dim)" }}>
                            · {b.sample_count} 样本
                          </span>
                        </div>
                        <div className="text-[11px]" style={{ color: "var(--text-secondary)" }}>{b.verdict_zh}</div>
                      </div>
                      <div className="text-right technical shrink-0">
                        <div style={{ color: "var(--text-bright)" }}>×{b.multiplier.toFixed(2)}</div>
                        <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>
                          预 {b.raw_avg_predicted_pct ?? "--"}% / 实 {b.empirical_hit_rate_pct ?? "--"}%
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            ) : (
              <div className="h-24 rounded-xl animate-pulse" style={{ background: "var(--bg-surface-inset)" }} />
            )}
          </div>

          {/* Paper Portfolio Summary + Order Form */}
          <div className="space-y-4">
            {paper && (
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                <div className="p-4 rounded-2xl border space-y-1" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                  <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>总模拟盈亏（浮盈 + 已实现）</div>
                  <div className="text-2xl font-semibold technical" style={{ color: pctColor(paper.summary.total_pnl_usd) }}>
                    {fmtUsdSigned(paper.summary.total_pnl_usd)}
                  </div>
                  <div className="text-[11px] technical" style={{ color: "var(--text-secondary)" }}>
                    浮盈 {fmtUsdSigned(paper.summary.unrealized_pnl_usd)} · 已实现 {fmtUsdSigned(paper.summary.realized_pnl_usd)}
                  </div>
                </div>
                <div className="p-4 rounded-2xl border space-y-1" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                  <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>当前在途模拟仓位</div>
                  <div className="text-2xl font-semibold technical" style={{ color: "var(--text-bright)" }}>
                    ${paper.summary.active_notional_usd.toLocaleString()}
                  </div>
                  <div className="text-[11px]" style={{ color: "var(--text-secondary)" }}>实时按 Yahoo Finance 现价盯市</div>
                </div>
                <div className="p-4 rounded-2xl border space-y-1" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                  <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>已平仓胜率</div>
                  <div className="text-2xl font-semibold technical" style={{ color: "var(--text-bright)" }}>
                    {paper.summary.closed_win_rate_pct != null ? `${paper.summary.closed_win_rate_pct}%` : "--"}
                  </div>
                  <div className="text-[11px] technical" style={{ color: "var(--text-secondary)" }}>
                    持仓中 {paper.summary.open_count} · 已平仓 {paper.summary.closed_count}
                  </div>
                </div>
                <div className="p-4 rounded-2xl border space-y-1" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                  <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>累计模拟交易笔数</div>
                  <div className="text-2xl font-semibold technical" style={{ color: "var(--text-bright)" }}>
                    {paper.summary.total_positions}
                  </div>
                  <div className="text-[11px]" style={{ color: "var(--text-secondary)" }}>本地 PostgreSQL 永久留痕</div>
                </div>
              </div>
            )}

            {/* Quick Open Paper Trade Bar */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                handleQuickPaperOpen({
                  ticker: orderTicker,
                  side: orderSide,
                  notional_usd: orderNotional,
                  target_hold_days: orderHoldDays,
                  notes: orderNotes.trim() || undefined,
                });
                setOrderNotes("");
              }}
              className="rounded-2xl border p-4 space-y-3"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
            >
              <div className="text-xs font-semibold" style={{ color: "var(--text-bright)" }}>
                按当前真实市价新建模拟持仓（前瞻验证）
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-6 gap-2.5 text-xs items-end">
                <label className="space-y-1 sm:col-span-2 block">
                  <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>标的（可下拉或输入任意代码）</span>
                  <input
                    type="text"
                    list="quant-ticker-datalist"
                    value={orderTicker}
                    onChange={(e) => setOrderTicker(e.target.value.toUpperCase())}
                    placeholder="NVDA / 1810.HK / 688256.SS / PLTR"
                    className="w-full px-2.5 py-1.5 rounded-lg border technical"
                    style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                  />
                  <datalist id="quant-ticker-datalist">
                    {(catalogList.length > 0
                      ? catalogList
                      : QUICK_TICKERS.map((q) => ({ ticker: q.ticker, name_zh: q.label, sector: "" }))
                    ).map((item) => (
                      <option key={item.ticker} value={item.ticker}>
                        {item.ticker} · {item.name_zh}
                      </option>
                    ))}
                  </datalist>
                </label>

                <label className="space-y-1 block">
                  <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>方向</span>
                  <select
                    value={orderSide}
                    onChange={(e) => setOrderSide(e.target.value as "long" | "short")}
                    className="w-full px-2.5 py-1.5 rounded-lg border"
                    style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                  >
                    <option value="long">做多 ↗</option>
                    <option value="short">做空 ↘</option>
                  </select>
                </label>

                <label className="space-y-1 block">
                  <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>模拟仓位 (USD)</span>
                  <input
                    type="number"
                    min={100}
                    max={1000000}
                    step={500}
                    value={orderNotional}
                    onChange={(e) => setOrderNotional(Math.max(100, Number(e.target.value) || 10000))}
                    className="w-full px-2.5 py-1.5 rounded-lg border technical"
                    style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                  />
                </label>

                <label className="space-y-1 block">
                  <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>计划持有</span>
                  <select
                    value={orderHoldDays}
                    onChange={(e) => setOrderHoldDays(Number(e.target.value))}
                    className="w-full px-2.5 py-1.5 rounded-lg border technical"
                    style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                  >
                    <option value={1}>T+1 天</option>
                    <option value={3}>T+3 天</option>
                    <option value={5}>T+5 天</option>
                    <option value={10}>T+10 天</option>
                  </select>
                </label>

                <button
                  type="submit"
                  disabled={Boolean(paperBusy)}
                  className="px-3.5 py-1.5 rounded-lg text-xs font-medium transition hover:opacity-90 disabled:opacity-50"
                  style={{ background: "var(--text-bright)", color: "#111214" }}
                >
                  {paperBusy?.startsWith("open:") ? "撮合中…" : "按现价开仓"}
                </button>
              </div>
              <input
                type="text"
                value={orderNotes}
                onChange={(e) => setOrderNotes(e.target.value)}
                placeholder="可选备注：写下开仓逻辑或触发的新闻催化，平仓时方便复盘…"
                className="w-full px-3 py-1.5 rounded-lg border text-xs"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
              />
            </form>

            {/* Paper Positions Ledger */}
            <div className="rounded-2xl border overflow-hidden" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
              <div className="px-4 py-3 border-b flex items-center justify-between" style={{ borderColor: "var(--border-subtle)" }}>
                <h2 className="text-[13.5px] font-semibold" style={{ color: "var(--text-bright)" }}>
                  模拟持仓与平仓流水
                </h2>
                <button
                  type="button"
                  onClick={() => refreshPaperAndCalibration()}
                  disabled={paperLoading}
                  className="text-xs opacity-80 hover:opacity-100"
                  style={{ color: "var(--text-secondary)" }}
                >
                  {paperLoading ? "刷新行情中…" : "↻ 刷新实时盈亏"}
                </button>
              </div>

              {!paper || paper.items.length === 0 ? (
                <div className="p-8 text-center text-xs" style={{ color: "var(--text-dim)" }}>
                  暂无模拟持仓记录。你可以直接在上方新建，或在「全球资产信号雷达」任意卡片点击「+ 模拟做多/做空」。
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse text-xs">
                    <thead>
                      <tr className="border-b text-[11px]" style={{ borderColor: "var(--border-subtle)", color: "var(--text-dim)" }}>
                        <th className="py-2.5 px-3 font-medium">标的</th>
                        <th className="py-2.5 px-3 font-medium">方向 / 仓位</th>
                        <th className="py-2.5 px-3 font-medium">开仓价</th>
                        <th className="py-2.5 px-3 font-medium">现价 / 平仓价</th>
                        <th className="py-2.5 px-3 font-medium text-right">盈亏 %</th>
                        <th className="py-2.5 px-3 font-medium text-right">盈亏 USD</th>
                        <th className="py-2.5 px-3 font-medium">状态</th>
                        <th className="py-2.5 px-3 font-medium">触发依据</th>
                        <th className="py-2.5 px-3 font-medium text-right">操作</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y" style={{ borderColor: "var(--border-subtle)" }}>
                      {paper.items.map((pos) => (
                        <tr key={pos.id} className="hover:bg-white/[0.02]">
                          <td className="py-2.5 px-3 whitespace-nowrap">
                            <span className="font-semibold technical" style={{ color: "var(--text-bright)" }}>{pos.ticker}</span>
                            <span className="ml-1.5 text-[11px]" style={{ color: "var(--text-dim)" }}>{pos.name_zh}</span>
                          </td>
                          <td className="py-2.5 px-3 whitespace-nowrap technical">
                            <span style={{ color: pos.side === "long" ? "var(--tone-pos)" : "var(--tone-neg)" }}>
                              {pos.side === "long" ? "做多 ↗" : "做空 ↘"}
                            </span>
                            <span className="ml-1.5" style={{ color: "var(--text-secondary)" }}>
                              ${pos.notional_usd.toLocaleString()}
                            </span>
                          </td>
                          <td className="py-2.5 px-3 technical whitespace-nowrap" style={{ color: "var(--text-secondary)" }}>
                            {fmtPrice(pos.entry_price, pos.currency)}
                          </td>
                          <td className="py-2.5 px-3 technical whitespace-nowrap" style={{ color: "var(--text-bright)" }}>
                            {fmtPrice(pos.exit_price ?? pos.current_price, pos.currency)}
                          </td>
                          <td className="py-2.5 px-3 technical text-right font-medium whitespace-nowrap" style={{ color: pctColor(pos.pnl_pct) }}>
                            {fmtPct(pos.pnl_pct)}
                          </td>
                          <td className="py-2.5 px-3 technical text-right font-medium whitespace-nowrap" style={{ color: pctColor(pos.pnl_usd) }}>
                            {fmtUsdSigned(pos.pnl_usd)}
                          </td>
                          <td className="py-2.5 px-3 whitespace-nowrap">
                            <span
                              className="px-2 py-0.5 rounded text-[10.5px]"
                              style={
                                pos.status === "open"
                                  ? { color: "#e6b86a", background: "rgba(230,184,106,0.12)" }
                                  : { color: "var(--text-dim)", background: "rgba(255,255,255,0.05)" }
                              }
                            >
                              {pos.status === "open" ? "持仓中" : "已平仓"}
                            </span>
                          </td>
                          <td className="py-2.5 px-3 max-w-[220px] truncate" style={{ color: "var(--text-secondary)" }}>
                            {pos.event_id ? (
                              <Link href={`/predict?eventId=${encodeURIComponent(pos.event_id)}`} className="hover:underline" style={{ color: "var(--text-primary)" }}>
                                {pos.event_title || "查看关联 3D 图"}
                              </Link>
                            ) : (
                              pos.notes || pos.event_title || "手动模拟建仓"
                            )}
                          </td>
                          <td className="py-2.5 px-3 text-right whitespace-nowrap space-x-2">
                            {pos.status === "open" && (
                              <button
                                type="button"
                                disabled={paperBusy === `close:${pos.id}`}
                                onClick={() => handleClosePosition(pos.id)}
                                className="px-2.5 py-1 rounded-lg border text-[11px] transition hover:border-white/25"
                                style={{ borderColor: "var(--border-default)", color: "var(--text-bright)", background: "var(--bg-surface-inset)" }}
                              >
                                {paperBusy === `close:${pos.id}` ? "平仓中…" : "按现价平仓"}
                              </button>
                            )}
                            <button
                              type="button"
                              disabled={paperBusy === `del:${pos.id}`}
                              onClick={() => handleDeletePosition(pos.id)}
                              className="text-[11px] opacity-60 hover:opacity-100"
                              style={{ color: "var(--tone-neg)" }}
                            >
                              删除
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
