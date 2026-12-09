"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "@/lib/api";
import { forecastApi, type ForecastOverviewResponse } from "@/lib/forecast-api";
import { v2Api, type CheckOutcomeResponse, type RetrospectivesResponse } from "@/lib/v2-api";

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
      const [ov, ret] = await Promise.all([
        forecastApi.overview({ status: statusFilter || undefined }, signal),
        v2Api.retrospectives(undefined, signal),
      ]);
      setOverview(ov);
      setRetrospectives(ret);
    } catch (err) {
      if (!signal?.aborted) setError(errorMessage(err));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [statusFilter]);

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
            预测与核验账本
          </h1>
          <p className="text-xs mt-1" style={{ color: "var(--text-secondary)" }}>
            跟踪全站可验证 M4 预测信标 · 官方来源自动核查助手 · 结算后误差归因复盘
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          {[
            ["", "全部"],
            ["draft", "草案"],
            ["open", "观察中"],
            ["awaiting_review", "待到期核验"],
            ["resolved", "已结算"],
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
      </header>

      {banner && <div className="notice">{banner}</div>}
      {error && <div className="error-banner">{error}</div>}

      {/* Summary Metrics Strip */}
      {overview && (
        <section className="grid grid-cols-2 sm:grid-cols-5 gap-3">
          {[
            { label: "预测总数", val: overview.summary.total },
            { label: "草案 / 待审核", val: overview.summary.draft },
            { label: "观察中", val: overview.summary.open },
            { label: "待到期核验", val: overview.summary.awaiting_review, accent: overview.summary.awaiting_review > 0 },
            { label: "平均 Brier", val: overview.summary.mean_brier_score ?? "—" },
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
          预测命题清单（{overview?.items.length ?? 0}）
        </h2>
        {loading ? (
          <div className="text-xs p-6" style={{ color: "var(--text-dim)" }}>载入预测账本…</div>
        ) : !overview || overview.items.length === 0 ? (
          <div className="rounded-2xl border p-8 text-center text-xs" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}>
            当前暂无符合条件的预测记录，可在 3D 预测沙盘点击「+ 生成 M4 预测信标」创建。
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
                      3D 沙盘 →
                    </Link>
                    {(item.status === "open" || item.status === "awaiting_review") && (
                      <button
                        type="button"
                        disabled={checkingId === item.id}
                        onClick={() => handleCheckOutcome(item.id)}
                        className="px-2.5 py-1 rounded-lg text-[11.5px] border"
                        style={{ background: "var(--tone-beacon-bg)", borderColor: "rgba(217,199,158,0.35)", color: "var(--tone-beacon)" }}
                      >
                        {checkingId === item.id ? "核查中…" : "自动核查结果"}
                      </button>
                    )}
                    {(item.status === "resolved" || item.status === "undeterminable") && (
                      <button
                        type="button"
                        onClick={() => setRetroTargetId(retroTargetId === item.id ? null : item.id)}
                        className="px-2.5 py-1 rounded-lg text-[11.5px] border"
                        style={{ borderColor: "var(--border-default)", color: "var(--text-primary)" }}
                      >
                        记录误差复盘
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
  );
}
