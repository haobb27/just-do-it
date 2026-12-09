"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "@/lib/api";
import { forecastApi, type ForecastOverviewResponse } from "@/lib/forecast-api";
import {
  v2Api,
  type AccuracyChecksResponse,
  type CheckOutcomeResponse,
  type EvolutionLessonsResponse,
  type RetrospectivesResponse,
} from "@/lib/v2-api";

const ERROR_CATEGORIES: Array<{ value: string; label: string }> = [
  { value: "accurate", label: "判断准确（因果与窗口一致）" },
  { value: "timing_mismatch", label: "时间偏差（方向对但超出观察窗）" },
  { value: "direction_error", label: "方向偏差（实际演进相反）" },
  { value: "assumption_invalidated", label: "前提失效（关键假设未成立）" },
  { value: "external_shock", label: "外部冲击（突发政策/黑天鹅）" },
  { value: "overconfident", label: "过度自信（概率高估）" },
  { value: "data_unavailable", label: "官方数据不可得" },
];

export default function ForecastsLedger() {
  const [viewMode, setViewMode] = useState<"auto_checks" | "formal">("auto_checks");
  const [checksData, setChecksData] = useState<AccuracyChecksResponse | null>(null);
  const [lessonsData, setLessonsData] = useState<EvolutionLessonsResponse | null>(null);
  const [checkStatusFilter, setCheckStatusFilter] = useState<string>("all");
  const [verifyingCheckId, setVerifyingCheckId] = useState<string | null>(null);
  const [runningDue, setRunningDue] = useState(false);
  const [runningBatch, setRunningBatch] = useState(false);

  const [overview, setOverview] = useState<ForecastOverviewResponse | null>(null);
  const [retrospectives, setRetrospectives] = useState<RetrospectivesResponse | null>(null);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  // Active verification assistant result
  const [checkingId, setCheckingId] = useState<string | null>(null);
  const [checkResult, setCheckResult] = useState<CheckOutcomeResponse | null>(null);
  const [reviewerName, setReviewerName] = useState("人工核验员");
  const [settling, setSettling] = useState(false);

  // Active retrospective form
  const [retroTargetId, setRetroTargetId] = useState<string | null>(null);
  const [retroCat, setRetroCat] = useState("accurate");
  const [retroCause, setRetroCause] = useState("");
  const [retroLesson, setRetroLesson] = useState("");
  const [savingRetro, setSavingRetro] = useState(false);

  const loadAll = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const [chk, les, ov, ret] = await Promise.all([
        v2Api.accuracyChecks(checkStatusFilter, signal).catch(() => null),
        v2Api.accuracyLessons(undefined, 8, signal).catch(() => null),
        forecastApi.overview({ status: statusFilter || undefined }, signal),
        v2Api.retrospectives(undefined, signal),
      ]);
      if (chk) setChecksData(chk);
      if (les) setLessonsData(les);
      setOverview(ov);
      setRetrospectives(ret);
    } catch (err) {
      if (!signal?.aborted) setError(errorMessage(err));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [statusFilter, checkStatusFilter]);

  const handleVerifyOneCheck = async (checkId: string) => {
    setVerifyingCheckId(checkId);
    setBanner(null);
    setError(null);
    try {
      const updated = await v2Api.verifyAccuracyCheckNow(checkId);
      setBanner(`核验完成：${updated.target} → ${updated.verdict_summary || updated.status}`);
      await loadAll();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setVerifyingCheckId(null);
    }
  };

  const handleRunAllDueChecks = async () => {
    setRunningDue(true);
    setBanner(null);
    setError(null);
    try {
      const res = await v2Api.runDueAccuracyChecks();
      setBanner(
        res.checked > 0
          ? `批量自动核验完成：已对照后续真实新闻与行情复查了 ${res.checked} 条到期预测。`
          : "当前暂无满 3 天到期的预测，可点击右侧「用当前模型立即批量核验 5 条」直接实测。",
      );
      await loadAll();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setRunningDue(false);
    }
  };

  const handleVerifyBatchNow = async () => {
    setRunningBatch(true);
    setBanner(null);
    setError(null);
    try {
      const res = await v2Api.verifyAccuracyChecksBatch(5, true);
      setBanner(
        res.verified > 0
          ? `已完成 ${res.verified} 条预测的即时核验（其中 ${res.decided} 条已得出明确结论，已同步回流至模型进化规则与 3D 概率自校准）。`
          : "当前没有待核验或暂无定论的预测记录。",
      );
      await loadAll();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setRunningBatch(false);
    }
  };

  useEffect(() => {
    const controller = new AbortController();
    loadAll(controller.signal);
    return () => controller.abort();
  }, [loadAll]);

  const handleCheckOutcome = async (forecastId: string) => {
    setCheckingId(forecastId);
    setCheckResult(null);
    setError(null);
    try {
      const res = await v2Api.checkForecastOutcome(forecastId);
      setCheckResult(res);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setCheckingId(null);
    }
  };

  const handleConfirmSettle = async () => {
    if (!checkResult) return;
    setSettling(true);
    setError(null);
    try {
      await v2Api.submitOutcomeReview(checkResult.event_id, checkResult.forecast_id, {
        ...checkResult.suggested_review_payload,
        reviewer: reviewerName.trim() || "人工核验员",
      });
      setBanner("预测结果已完成人工确认结算。");
      setCheckResult(null);
      await loadAll();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSettling(false);
    }
  };

  const handleSubmitRetro = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!retroTargetId) return;
    setSavingRetro(true);
    setError(null);
    try {
      await v2Api.createRetrospective(retroTargetId, {
        reviewer: reviewerName.trim() || "复盘分析员",
        error_category: retroCat,
        root_cause: retroCause.trim(),
        lesson_learned: retroLesson.trim(),
      });
      setBanner("误差复盘日志已归档。");
      setRetroTargetId(null);
      setRetroCause("");
      setRetroLesson("");
      await loadAll();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSavingRetro(false);
    }
  };

  return (
    <div className="max-w-5xl mx-auto px-5 sm:px-8 pt-7 pb-20 space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[22px] font-semibold tracking-tight" style={{ color: "var(--text-bright)" }}>
            预测准确度自检与模型进化
          </h1>
          <p className="text-xs mt-1" style={{ color: "var(--text-secondary)" }}>
            每次推演自动留档 → 对照后续真实新闻与行情核验 → 自动沉淀进化规则并校准下一次 3D 概率
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <Link
            href="/quant?tab=paper"
            className="px-3 py-1.5 rounded-xl border transition hover:border-white/25"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}
          >
            查看概率自校准与模拟盘 →
          </Link>
          {((overview?.summary.total ?? 0) > 0 || viewMode === "formal") && (
            <button
              type="button"
              onClick={() => setViewMode(viewMode === "auto_checks" ? "formal" : "auto_checks")}
              className="px-3 py-1.5 rounded-xl border transition"
              style={{
                background: viewMode === "formal" ? "rgba(240,242,246,0.13)" : "transparent",
                borderColor: "var(--border-subtle)",
                color: viewMode === "formal" ? "var(--text-bright)" : "var(--text-dim)",
              }}
            >
              {viewMode === "formal" ? "← 返回自动自检中心" : `旧版对账台账 (${overview?.summary.total ?? 0})`}
            </button>
          )}
        </div>
      </header>

      {banner && <div className="notice">{banner}</div>}
      {error && <div className="error-banner">{error}</div>}

      {/* ====================================================================
          TAB 1: 3-4 DAY AUTO-VERIFICATION & ACCURACY SELF-TEST TRACKER
          ==================================================================== */}
      {viewMode === "auto_checks" && (
        <div className="space-y-5">
          {checksData && (
            <section className="grid grid-cols-2 sm:grid-cols-5 gap-3">
              {[
                { label: "自动留档总数", val: checksData.summary.total },
                {
                  label: "综合准确度",
                  val: checksData.summary.accuracy_pct !== null ? `${checksData.summary.accuracy_pct}%` : "待验证",
                  accent: checksData.summary.accuracy_pct !== null,
                },
                {
                  label: "平均预计概率",
                  val: checksData.summary.avg_predicted_probability !== null ? `${checksData.summary.avg_predicted_probability}%` : "—",
                },
                { label: "已得出结论", val: checksData.summary.verified_total },
                {
                  label: "到期可立即核验",
                  val: checksData.summary.due_now_count,
                  accent: checksData.summary.due_now_count > 0,
                },
              ].map((m) => (
                <div
                  key={m.label}
                  className="rounded-xl border px-4 py-3"
                  style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
                >
                  <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>{m.label}</div>
                  <div
                    className="text-lg font-semibold mt-1 technical"
                    style={{ color: m.accent ? "var(--tone-beacon)" : "var(--text-bright)" }}
                  >
                    {m.val}
                  </div>
                </div>
              ))}
            </section>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              {[
                ["all", "全部"],
                ["tracking", "等待复查"],
                ["verified_hit", "吻合 ✓"],
                ["verified_partial", "部分吻合"],
                ["verified_miss", "偏离 ✕"],
                ["inconclusive", "暂无定论"],
              ].map(([val, lbl]) => (
                <button
                  key={val}
                  type="button"
                  onClick={() => setCheckStatusFilter(val)}
                  className="px-2.5 py-1 rounded-full border transition"
                  style={{
                    background: checkStatusFilter === val ? "rgba(240,242,246,0.12)" : "transparent",
                    borderColor: checkStatusFilter === val ? "rgba(240,242,246,0.25)" : "transparent",
                    color: checkStatusFilter === val ? "var(--text-bright)" : "var(--text-secondary)",
                  }}
                >
                  {lbl}
                </button>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={runningBatch || runningDue}
                onClick={handleVerifyBatchNow}
                className="px-3.5 py-1.5 rounded-xl text-xs font-medium transition hover:opacity-90 disabled:opacity-50"
                style={{ background: "var(--text-bright)", color: "#111214" }}
              >
                {runningBatch ? "正在用当前模型批量核验…" : "✦ 用当前模型立即批量核验 (5条)"}
              </button>
              <button
                type="button"
                disabled={runningDue || runningBatch}
                onClick={handleRunAllDueChecks}
                className="px-3 py-1.5 rounded-xl text-xs border transition hover:border-white/30 disabled:opacity-50"
                style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}
              >
                {runningDue ? "检查到期项…" : "↻ 仅核验到期项"}
              </button>
            </div>
          </div>

          {/* Model Self-Evolution Lessons Panel (automatically fed into next LLM analysis prompt!) */}
          <section
            aria-label="模型自我进化规则"
            className="rounded-2xl border p-4 space-y-2.5"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-semibold" style={{ color: "var(--text-bright)" }}>
                ◎ 模型近期自我进化规则（已自动注入下一次推演）
              </div>
              <span className="text-[11px] technical" style={{ color: "var(--text-dim)" }}>
                {lessonsData?.total ? `已沉淀 ${lessonsData.total} 条真实教训` : "完成核验后自动沉淀"}
              </span>
            </div>
            {lessonsData && lessonsData.lessons.length > 0 ? (
              <div className="space-y-1.5">
                {lessonsData.lessons.slice(0, 5).map((ls) => (
                  <div
                    key={ls.id}
                    className="px-3 py-2 rounded-xl border text-xs leading-relaxed"
                    style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                  >
                    {ls.rule}
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs leading-relaxed" style={{ color: "var(--text-dim)" }}>
                尚未产出定论的核验教训。点击上方「✦ 用当前模型立即批量核验 (5条)」，系统会立刻对照后续真实新闻与资产行情打分，并将高价值偏差警示自动写入后续推演上下文。
              </p>
            )}
          </section>

          {!checksData || checksData.items.length === 0 ? (
            <div
              className="rounded-2xl border p-10 text-center text-xs space-y-2"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}
            >
              <div>当前筛选下暂无自动追踪的预测记录。</div>
              <div>去「未来走向图」分析任意新闻，系统会自动留档并在 3 天后复查验证。</div>
            </div>
          ) : (
            <div className="space-y-3">
              {checksData.items.map((item) => {
                const statusMeta =
                  item.status === "verified_hit"
                    ? { label: "✓ 与预测吻合", color: "var(--tone-pos)", bg: "var(--tone-pos-bg)" }
                    : item.status === "verified_partial"
                      ? { label: "◐ 部分吻合", color: "var(--tone-beacon)", bg: "var(--tone-beacon-bg)" }
                      : item.status === "verified_miss"
                        ? { label: "✕ 与预测偏离", color: "var(--tone-neg)", bg: "var(--tone-neg-bg)" }
                        : item.status === "inconclusive"
                          ? { label: `◷ 暂未明朗 · ${item.check_interval_days}天后复查`, color: "var(--text-secondary)", bg: "rgba(255,255,255,0.05)" }
                          : item.is_due
                            ? { label: "● 已满 3 天 · 待核验", color: "var(--tone-beacon)", bg: "var(--tone-beacon-bg)" }
                            : { label: `◷ ${Math.max(1, item.days_until_check)} 天后自动核验`, color: "var(--text-dim)", bg: "rgba(255,255,255,0.04)" };

                const priceEntries = Object.entries(item.latest_prices || {});

                return (
                  <article
                    key={item.id}
                    className="rounded-2xl border p-4 space-y-3"
                    style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="space-y-1 min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2 text-[11px]">
                          <span className="px-2 py-0.5 rounded-full font-medium" style={{ background: statusMeta.bg, color: statusMeta.color }}>
                            {statusMeta.label}
                          </span>
                          <span className="px-2 py-0.5 rounded-full border technical" style={{ borderColor: "var(--border-subtle)", color: "var(--tone-beacon)" }}>
                            预计概率 {item.predicted_probability}% · 第 {item.depth_layer} 层
                          </span>
                          <span className="technical" style={{ color: "var(--text-dim)" }}>
                            记录于 {item.created_at ? item.created_at.slice(0, 10) : "--"}
                            {item.check_count > 0 ? ` · 已核验 ${item.check_count} 次` : ""}
                          </span>
                        </div>
                        <div className="text-[14.5px] font-semibold" style={{ color: "var(--text-bright)" }}>
                          {item.target}
                          <span className="ml-2 text-xs font-normal" style={{ color: item.direction === "positive" ? "var(--tone-pos)" : item.direction === "negative" ? "var(--tone-neg)" : "var(--text-secondary)" }}>
                            {item.direction === "positive" ? "偏利好 ↗" : item.direction === "negative" ? "有压力 ↘" : "有好有坏 ⇄"}
                          </span>
                        </div>
                        <p className="text-xs leading-relaxed" style={{ color: "var(--text-primary)" }}>
                          {item.prediction_text}
                        </p>
                        <div className="text-[11.5px] truncate" style={{ color: "var(--text-dim)" }}>
                          源自事件：
                          <Link href={`/predict?eventId=${encodeURIComponent(item.event_id)}`} className="hover:underline" style={{ color: "var(--text-secondary)" }}>
                            {item.event_title}
                          </Link>
                        </div>
                      </div>

                      <div className="flex items-center gap-2 shrink-0">
                        <button
                          type="button"
                          disabled={verifyingCheckId === item.id}
                          onClick={() => handleVerifyOneCheck(item.id)}
                          className="px-3 py-1.5 rounded-lg text-xs border transition hover:border-white/30"
                          style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-default)", color: "var(--text-bright)" }}
                        >
                          {verifyingCheckId === item.id ? "核验中…" : "立即验证一次"}
                        </button>
                      </div>
                    </div>

                    {/* Real Market Price Tracking Strip */}
                    {priceEntries.length > 0 && (
                      <div className="flex flex-wrap items-center gap-2 pt-2 border-t text-[11px] technical" style={{ borderColor: "var(--border-subtle)" }}>
                        <span style={{ color: "var(--text-dim)" }}>关联行情对照：</span>
                        {priceEntries.map(([tk, info]) => {
                          const pct = info.change_since_pred_pct ?? info.change_1d_pct;
                          const color =
                            typeof pct === "number" && pct > 0
                              ? "var(--tone-pos)"
                              : typeof pct === "number" && pct < 0
                                ? "var(--tone-neg)"
                                : "var(--text-secondary)";
                          return (
                            <span
                              key={tk}
                              className="px-2 py-0.5 rounded-md border"
                              style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
                            >
                              <strong style={{ color: "var(--text-bright)" }}>{tk}</strong>
                              {info.name_zh ? ` ${info.name_zh}` : ""}
                              {typeof info.price === "number" ? ` $${info.price}` : ""}
                              {typeof pct === "number" ? (
                                <span className="ml-1" style={{ color }}>
                                  {pct >= 0 ? `+${pct}%` : `${pct}%`}
                                </span>
                              ) : null}
                            </span>
                          );
                        })}
                      </div>
                    )}

                    {/* Verdict & Matched Post-Prediction News */}
                    {item.verdict_summary && (
                      <div
                        className="p-3 rounded-xl border text-xs space-y-1.5"
                        style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
                      >
                        <div className="font-medium" style={{ color: "var(--text-bright)" }}>
                          最近核验结论
                        </div>
                        <p className="leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                          {item.verdict_summary}
                        </p>
                        {item.matched_evidence.length > 0 && (
                          <div className="pt-1 space-y-1">
                            {item.matched_evidence.slice(0, 3).map((ev) => (
                              <a
                                key={ev.news_id}
                                href={ev.url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="block text-[11.5px] hover:underline truncate"
                                style={{ color: "var(--tone-pos)" }}
                              >
                                ↗ [{ev.source}] {ev.title}
                              </a>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* ====================================================================
          TAB 2: FORMAL M4 FORECASTS & RETROSPECTIVES LEDGER
          ==================================================================== */}
      {viewMode === "formal" && (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            {[
              ["", "全部"],
              ["draft", "待确认"],
              ["open", "观察中"],
              ["awaiting_review", "到期可对账"],
              ["resolved", "已出结果"],
            ].map(([val, label]) => (
              <button
                key={val}
                type="button"
                onClick={() => setStatusFilter(val)}
                className="px-3 py-1 rounded-full border transition"
                style={{
                  background: statusFilter === val ? "rgba(240,242,246,0.12)" : "transparent",
                  borderColor: statusFilter === val ? "rgba(240,242,246,0.24)" : "transparent",
                  color: statusFilter === val ? "var(--text-bright)" : "var(--text-secondary)",
                }}
              >
                {label}
              </button>
            ))}
          </div>

          {/* Summary Metrics Strip */}
          {overview && (
        <section className="grid grid-cols-2 sm:grid-cols-5 gap-3">
          {[
            { label: "预测总数", val: overview.summary.total },
            { label: "待确认", val: overview.summary.draft },
            { label: "观察中", val: overview.summary.open },
            { label: "到期可对账", val: overview.summary.awaiting_review, accent: overview.summary.awaiting_review > 0 },
            { label: "准确度得分", val: overview.summary.mean_brier_score ?? "—" },
          ].map((m) => (
            <div
              key={m.label}
              className="rounded-xl border px-4 py-3"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
            >
              <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>{m.label}</div>
              <div
                className="text-lg font-semibold mt-1 technical"
                style={{ color: m.accent ? "var(--tone-beacon)" : "var(--text-bright)" }}
              >
                {m.val}
              </div>
            </div>
          ))}
        </section>
      )}

      {/* Outcome Verification Assistant Panel */}
      {checkResult && (
        <section
          className="rounded-2xl border p-5 space-y-4"
          style={{ background: "var(--bg-surface)", borderColor: "rgba(217,199,158,0.38)" }}
        >
          <div className="flex items-start justify-between gap-4">
            <div>
              <div className="text-xs font-medium" style={{ color: "var(--tone-beacon)" }}>
                ◎ 到期官方结果核查建议 · {checkResult.source_name}
              </div>
              <p className="text-xs mt-1.5 leading-relaxed" style={{ color: "var(--text-bright)" }}>
                {checkResult.suggested_rationale}
              </p>
            </div>
            <button type="button" onClick={() => setCheckResult(null)} className="text-xs opacity-60 hover:opacity-100">
              关闭
            </button>
          </div>

          {checkResult.matched_official_items.length > 0 && (
            <div className="space-y-2">
              <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>
                观察窗口内匹配到的官方记录（{checkResult.matched_count} 篇强匹配 / 共 {checkResult.window_total_items} 条）：
              </div>
              {checkResult.matched_official_items.slice(0, 4).map((m) => (
                <div
                  key={m.news_id}
                  className="p-3 rounded-xl border text-xs space-y-1"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
                >
                  <div className="font-medium" style={{ color: "var(--text-bright)" }}>{m.title}</div>
                  <p className="line-clamp-2" style={{ color: "var(--text-secondary)" }}>{m.excerpt}</p>
                </div>
              ))}
            </div>
          )}

          {checkResult.is_due && (
            <div className="flex flex-wrap items-center gap-3 pt-2 border-t" style={{ borderColor: "var(--border-subtle)" }}>
              <input
                type="text"
                value={reviewerName}
                onChange={(e) => setReviewerName(e.target.value)}
                placeholder="复核人姓名"
                className="px-3 py-1.5 text-xs w-40"
              />
              <button
                type="button"
                disabled={settling}
                onClick={handleConfirmSettle}
                className="px-4 py-1.5 rounded-lg text-xs font-medium transition"
                style={{ background: "var(--text-bright)", color: "#111214" }}
              >
                {settling ? "提交中…" : "确认证据并一键结算"}
              </button>
            </div>
          )}
        </section>
      )}

      {/* Forecast Items List */}
      <section className="space-y-3">
        <h2 className="text-sm font-semibold" style={{ color: "var(--text-bright)" }}>
          全部看点清单（{overview?.items.length ?? 0}）
        </h2>
        {loading ? (
          <div className="text-xs p-6" style={{ color: "var(--text-dim)" }}>载入预测记录…</div>
        ) : !overview || overview.items.length === 0 ? (
          <div className="rounded-2xl border p-8 text-center text-xs" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}>
            暂时还没有预测记录，可以在“未来走向图”里点「+ 记一条后续看点」添加。
          </div>
        ) : (
          <div className="space-y-2.5">
            {overview.items.map((item) => (
              <div
                key={item.id}
                className="rounded-2xl border p-4 space-y-2.5 transition hover:border-white/20"
                style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-2">
                    <span className="px-2 py-0.5 rounded-full border technical" style={{ borderColor: "var(--border-default)", color: "var(--text-bright)" }}>
                      {item.status}
                    </span>
                    <span style={{ color: "var(--text-secondary)" }}>{item.source_name || "官方核验源"}</span>
                    {item.brier_score && (
                      <span className="technical" style={{ color: "var(--tone-pos)" }}>Brier {item.brier_score}</span>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <Link
                      href={`/predict?eventId=${encodeURIComponent(item.event_id)}`}
                      className="px-2.5 py-1 rounded-lg border text-[11.5px] hover:border-white/25"
                      style={{ borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                    >
                      看走向图 →
                    </Link>
                    {(item.status === "open" || item.status === "awaiting_review") && (
                      <button
                        type="button"
                        disabled={checkingId === item.id}
                        onClick={() => handleCheckOutcome(item.id)}
                        className="px-2.5 py-1 rounded-lg text-[11.5px] border"
                        style={{ background: "var(--tone-beacon-bg)", borderColor: "rgba(217,199,158,0.35)", color: "var(--tone-beacon)" }}
                      >
                        {checkingId === item.id ? "核对中…" : "看看准不准"}
                      </button>
                    )}
                    {(item.status === "resolved" || item.status === "undeterminable") && (
                      <button
                        type="button"
                        onClick={() => setRetroTargetId(retroTargetId === item.id ? null : item.id)}
                        className="px-2.5 py-1 rounded-lg text-[11.5px] border"
                        style={{ borderColor: "var(--border-default)", color: "var(--text-primary)" }}
                      >
                        写复盘小结
                      </button>
                    )}
                  </div>
                </div>

                <div className="text-[13.5px] font-medium" style={{ color: "var(--text-bright)" }}>
                  {item.question}
                </div>
                <div className="text-xs flex flex-wrap gap-4 technical" style={{ color: "var(--text-dim)" }}>
                  <span>事件：{item.event_title}</span>
                  <span>截止：{item.deadline.slice(0, 10)}</span>
                </div>

                {retroTargetId === item.id && (
                  <form
                    onSubmit={handleSubmitRetro}
                    className="mt-3 p-3.5 rounded-xl border space-y-2.5"
                    style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-default)" }}
                  >
                    <div className="text-xs font-medium" style={{ color: "var(--text-bright)" }}>新增结算后误差归因复盘</div>
                    <select
                      value={retroCat}
                      onChange={(e) => setRetroCat(e.target.value)}
                      className="w-full px-3 py-1.5 text-xs"
                    >
                      {ERROR_CATEGORIES.map((c) => (
                        <option key={c.value} value={c.value}>{c.label}</option>
                      ))}
                    </select>
                    <textarea
                      required
                      rows={2}
                      value={retroCause}
                      onChange={(e) => setRetroCause(e.target.value)}
                      placeholder="偏差/命中根因分析…"
                      className="w-full px-3 py-1.5 text-xs"
                    />
                    <textarea
                      required
                      rows={2}
                      value={retroLesson}
                      onChange={(e) => setRetroLesson(e.target.value)}
                      placeholder="反哺后续推演的校准经验…"
                      className="w-full px-3 py-1.5 text-xs"
                    />
                    <button
                      type="submit"
                      disabled={savingRetro}
                      className="px-4 py-1.5 rounded-lg text-xs font-medium"
                      style={{ background: "var(--text-bright)", color: "#111214" }}
                    >
                      {savingRetro ? "保存中…" : "归档复盘日志"}
                    </button>
                  </form>
                )}
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Error Retrospective Calibration Log */}
      {retrospectives && retrospectives.items.length > 0 && (
        <section className="space-y-3 pt-4 border-t" style={{ borderColor: "var(--border-subtle)" }}>
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold" style={{ color: "var(--text-bright)" }}>
              误差复盘与校准日志（{retrospectives.total}）
            </h2>
            {retrospectives.summary.avg_brier_score !== null && (
              <span className="text-xs technical" style={{ color: "var(--tone-pos)" }}>
                已复盘平均 Brier：{retrospectives.summary.avg_brier_score}
              </span>
            )}
          </div>
          <div className="space-y-2.5">
            {retrospectives.items.map((r) => (
              <div
                key={r.id}
                className="rounded-xl border p-4 space-y-1.5 text-xs"
                style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
              >
                <div className="flex items-center justify-between">
                  <span className="font-medium" style={{ color: "var(--text-bright)" }}>
                    [{r.error_category}] {r.event_title || r.proposition}
                  </span>
                  <span className="technical" style={{ color: "var(--text-dim)" }}>
                    {r.reviewer} · {r.outcome}
                  </span>
                </div>
                <p style={{ color: "var(--text-secondary)" }}>根因：{r.root_cause}</p>
                <p style={{ color: "var(--text-primary)" }}>校准经验：{r.lesson_learned}</p>
              </div>
            ))}
          </div>
        </section>
      )}
        </div>
      )}
    </div>
  );
}
