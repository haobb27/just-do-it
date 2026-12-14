"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "@/lib/api";
import { loadByokConfig, subscribeByokChange } from "@/lib/byok";
import { v2Api, type DailyBriefResponse } from "@/lib/v2-api";

function fmtUsdSigned(v: number): string {
  const sign = v > 0 ? "+" : v < 0 ? "-" : "";
  return `${sign}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export default function DecisionCockpit({ onWarmedUp }: { onWarmedUp?: () => void }) {
  const [brief, setBrief] = useState<DailyBriefResponse | null>(null);
  const [collapsed, setCollapsed] = useState(false);
  const [userToggled, setUserToggled] = useState(false);
  const [hasByok, setHasByok] = useState(false);
  const [warming, setWarming] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    const sync = () => {
      const cfg = loadByokConfig();
      setHasByok(Boolean(cfg.enabled && cfg.baseUrl.trim() && cfg.model.trim()));
    };
    sync();
    return subscribeByokChange(sync);
  }, []);

  const loadBrief = useCallback((signal?: AbortSignal) => {
    v2Api
      .dailyBrief(signal)
      .then((data) => {
        setBrief(data);
        if (
          !userToggled &&
          data.top_signals.length === 0 &&
          data.accuracy.verified_total === 0 &&
          data.portfolio.open_count === 0
        ) {
          setCollapsed(true);
        }
      })
      .catch(() => {});
  }, [userToggled]);

  useEffect(() => {
    const controller = new AbortController();
    loadBrief(controller.signal);
    return () => controller.abort();
  }, [loadBrief]);

  const handleWarmup = async () => {
    if (warming) return;
    setWarming(true);
    setNotice(null);
    try {
      const res = await v2Api.morningWarmup(10, 1);
      if (!res.llm_configured) {
        setNotice("请先在左下角「我的模型 API」填入 Key，再一键预热今日中文翻译与推演。");
      } else {
        const warnSuffix = res.warnings && res.warnings.length > 0 ? `（提示：${res.warnings.join("；")}）` : "";
        setNotice(
          `预热完成：翻译 ${res.translated} 条英文精选 · 新生成 ${res.analyzed} 条深度推演 · 核验 ${res.checks_verified} 条到期预测。${warnSuffix}`,
        );
        loadBrief();
        onWarmedUp?.();
      }
    } catch (err) {
      setNotice(`预热未完成：${errorMessage(err)}`);
    } finally {
      setWarming(false);
    }
  };

  if (!brief) return null;

  return (
    <section
      aria-label="今日决策驾驶舱"
      className="rounded-2xl border p-4 space-y-3"
      style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="text-xs font-semibold tracking-wide" style={{ color: "var(--text-bright)" }}>
            ◈ 今日决策驾驶舱
          </span>
          <span className="text-[11px] technical" style={{ color: "var(--text-dim)" }}>
            {brief.date} · 今日精选 {brief.feed.curated_total} 条
            {brief.feed.untranslated_count > 0 ? `（${brief.feed.untranslated_count} 条待译中文）` : "（已全部中文就绪）"}
          </span>
          {brief.worker.enabled && (
            <span
              className="px-2 py-0.5 rounded text-[10.5px] technical"
              style={{ background: "rgba(93,198,134,0.12)", color: "var(--tone-pos)" }}
            >
              ● 后台自动预热已开启 ({brief.worker.model})
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={warming}
            onClick={handleWarmup}
            className="px-3 py-1 rounded-lg border text-xs font-medium transition hover:border-white/30 disabled:opacity-50"
            style={{ background: "rgba(240,242,246,0.09)", borderColor: "var(--border-default)", color: "var(--text-bright)" }}
          >
            {warming ? "正在预热今日简报…" : "✦ 一键预热今日简报"}
          </button>
          <button
            type="button"
            onClick={() => {
              setUserToggled(true);
              setCollapsed((v) => !v);
            }}
            className="px-2 py-1 text-[11px] opacity-70 hover:opacity-100"
            style={{ color: "var(--text-secondary)" }}
          >
            {collapsed ? "展开驾驶舱 ▾" : "收起 ▴"}
          </button>
        </div>
      </div>

      {!hasByok && !brief.worker.enabled && (
        <div
          className="px-3 py-2 rounded-xl border text-xs flex flex-wrap items-center justify-between gap-2"
          style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}
        >
          <span>
            <strong style={{ color: "var(--text-bright)" }}>首次访问指引：</strong>
            可直接免费浏览下方全球情报与已有 3D 走向；如需实时中文翻译或新建推演，请先在左下角「我的模型 API」填入自己的 Key（仅存本机浏览器）。
          </span>
          <Link
            href="/predict"
            className="px-2.5 py-1 rounded-lg border text-[11px] font-medium shrink-0 transition hover:border-white/25"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-bright)" }}
          >
            先看已有 3D 走向 →
          </Link>
        </div>
      )}

      {notice && (
        <div
          className="px-3 py-2 rounded-xl border text-xs flex items-center justify-between gap-2"
          style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
        >
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)} className="opacity-65 hover:opacity-100">✕</button>
        </div>
      )}

      {!collapsed && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 pt-1">
          {/* Card 1: Top Directional Global Signals */}
          <div
            className="lg:col-span-5 rounded-xl border p-3 space-y-2"
            style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
          >
            <div className="flex items-center justify-between text-[11px]">
              <span className="font-medium" style={{ color: "var(--text-secondary)" }}>⚡ 当前最强多空信号标的</span>
              <Link href="/quant" className="hover:underline" style={{ color: "var(--text-dim)" }}>
                全部雷达 →
              </Link>
            </div>
            {brief.top_signals.length === 0 ? (
              <div className="text-[11px] py-2" style={{ color: "var(--text-dim)" }}>
                推演新闻后将自动生成全球资产多空信号。
              </div>
            ) : (
              <div className="grid grid-cols-2 gap-2">
                {brief.top_signals.slice(0, 4).map((s) => {
                  const pos = s.net_score > 0;
                  const neg = s.net_score < 0;
                  const col = pos ? "var(--tone-pos)" : neg ? "var(--tone-neg)" : "var(--text-secondary)";
                  const prefix = s.currency === "HKD" ? "HK$" : "$";
                  return (
                    <Link
                      key={s.ticker}
                      href={`/quant?ticker=${encodeURIComponent(s.ticker)}&tab=backtest`}
                      className="px-2.5 py-2 rounded-lg border flex items-center justify-between gap-1.5 transition hover:border-white/25"
                      style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
                    >
                      <div className="min-w-0">
                        <div className="text-xs font-semibold technical truncate" style={{ color: "var(--text-bright)" }}>
                          {s.ticker}
                        </div>
                        <div className="text-[10.5px] truncate" style={{ color: "var(--text-dim)" }}>
                          {s.name_zh}
                        </div>
                      </div>
                      <div className="text-right technical shrink-0">
                        <div className="text-[11.5px] font-semibold" style={{ color: col }}>
                          {pos ? `+${s.net_score}` : s.net_score}
                        </div>
                        <div className="text-[10px]" style={{ color: "var(--text-dim)" }}>
                          {s.price != null ? `${prefix}${s.price.toFixed(1)}` : "--"}
                        </div>
                      </div>
                    </Link>
                  );
                })}
              </div>
            )}
          </div>

          {/* Card 2: Paper Portfolio & Self-Calibration Pulse */}
          <div
            className="lg:col-span-4 rounded-xl border p-3 flex flex-col justify-between gap-2"
            style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
          >
            <div className="flex items-center justify-between text-[11px]">
              <span className="font-medium" style={{ color: "var(--text-secondary)" }}>◎ 模拟实盘与概率自校准</span>
              <Link href="/quant?tab=paper" className="hover:underline" style={{ color: "var(--text-dim)" }}>
                查看持仓 →
              </Link>
            </div>
            <div className="grid grid-cols-2 gap-2 text-xs technical">
              <div className="p-2 rounded-lg border" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                <div className="text-[10.5px]" style={{ color: "var(--text-dim)" }}>模拟总盈亏</div>
                <div
                  className="text-[15px] font-semibold mt-0.5"
                  style={{
                    color:
                      brief.portfolio.total_pnl_usd > 0
                        ? "var(--tone-pos)"
                        : brief.portfolio.total_pnl_usd < 0
                          ? "var(--tone-neg)"
                          : "var(--text-bright)",
                  }}
                >
                  {fmtUsdSigned(brief.portfolio.total_pnl_usd)}
                </div>
                <div className="text-[10px]" style={{ color: "var(--text-dim)" }}>
                  持仓中 {brief.portfolio.open_count} 笔
                </div>
              </div>
              <div className="p-2 rounded-lg border" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                <div className="text-[10.5px]" style={{ color: "var(--text-dim)" }}>概率自校准</div>
                <div className="text-[15px] font-semibold mt-0.5" style={{ color: "var(--text-bright)" }}>
                  ×{brief.accuracy.calibration_multiplier.toFixed(2)}
                </div>
                <div className="text-[10px]" style={{ color: "var(--text-dim)" }}>
                  {brief.accuracy.calibration_samples} 条真实检验
                </div>
              </div>
            </div>
          </div>

          {/* Card 3: Verification & Evolution Loop Status */}
          <div
            className="lg:col-span-3 rounded-xl border p-3 flex flex-col justify-between gap-2"
            style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
          >
            <div className="flex items-center justify-between text-[11px]">
              <span className="font-medium" style={{ color: "var(--text-secondary)" }}>✓ 预测核验与进化</span>
              <Link href="/forecasts" className="hover:underline" style={{ color: "var(--text-dim)" }}>
                去核验 →
              </Link>
            </div>
            <div className="space-y-1 text-xs">
              <div className="flex items-center justify-between technical">
                <span style={{ color: "var(--text-dim)" }}>追踪留档 / 已定论</span>
                <span style={{ color: "var(--text-bright)" }}>
                  {brief.accuracy.total} / {brief.accuracy.verified_total}
                </span>
              </div>
              <div className="flex items-center justify-between technical">
                <span style={{ color: "var(--text-dim)" }}>已沉淀进化规则</span>
                <span style={{ color: brief.accuracy.lessons_count > 0 ? "var(--tone-pos)" : "var(--text-secondary)" }}>
                  {brief.accuracy.lessons_count} 条
                </span>
              </div>
              <div className="pt-1">
                <Link
                  href="/forecasts"
                  className="block text-center py-1.5 rounded-lg border text-[11px] font-medium transition hover:border-white/25"
                  style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                >
                  {brief.accuracy.verified_total === 0
                    ? "用当前模型批量核验预测 →"
                    : brief.accuracy.due_now_count > 0
                      ? `有 ${brief.accuracy.due_now_count} 条到期预测待复查 →`
                      : "查看准确度与进化规则 →"}
                </Link>
              </div>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
