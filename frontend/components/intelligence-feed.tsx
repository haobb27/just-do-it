"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, errorMessage } from "@/lib/api";
import { safeUrl } from "@/lib/format";
import type { NewsOut } from "@/lib/types";
import { v2Api, type DossierListItem } from "@/lib/v2-api";

type FeedTab = "all" | "official" | "dossier" | "analyzed" | "pending";

const FEED_TABS: Array<{ id: FeedTab; label: string }> = [
  { id: "all", label: "全部情报" },
  { id: "official", label: "一手官方" },
  { id: "dossier", label: "多源卷宗" },
  { id: "analyzed", label: "已建支线" },
  { id: "pending", label: "待推演" },
];

const WEEKDAYS = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"];

function toBeijingParts(iso: string | null): { dateKey: string; dateLabel: string; weekday: string; time: string } {
  const d = iso ? new Date(iso) : new Date();
  if (Number.isNaN(d.getTime())) {
    return { dateKey: "unknown", dateLabel: "近期", weekday: "", time: "--:--" };
  }
  // Convert to UTC+8 reliably
  const utcMs = d.getTime() + d.getTimezoneOffset() * 60_000;
  const bj = new Date(utcMs + 8 * 3600_000);
  const y = bj.getFullYear();
  const m = bj.getMonth() + 1;
  const day = bj.getDate();
  const hh = String(bj.getHours()).padStart(2, "0");
  const mm = String(bj.getMinutes()).padStart(2, "0");
  return {
    dateKey: `${y}-${String(m).padStart(2, "0")}-${String(day).padStart(2, "0")}`,
    dateLabel: `${m}月${day}日`,
    weekday: WEEKDAYS[bj.getDay()],
    time: `${hh}:${mm}`,
  };
}

function displayTitle(item: NewsOut): string {
  return item.translation?.title_zh || item.title;
}

function displaySummary(item: NewsOut): string {
  return item.translation?.summary_zh || item.summary || "暂无摘要，点击进入推演台抓取一手原文。";
}

function sourceTag(item: NewsOut): string {
  if (item.source_kind === "official") return "一手官方";
  if (item.source_kind === "aggregator") return "精选热点";
  if (item.source_kind === "research") return "前沿研究";
  if (item.source_kind === "media" || item.source_kind === "publisher") return "深度媒体";
  return "公开情报";
}

export default function IntelligenceFeed() {
  const router = useRouter();
  const searchRef = useRef<HTMLInputElement | null>(null);

  const [tab, setTab] = useState<FeedTab>("all");
  const [highSignalOnly, setHighSignalOnly] = useState(true);
  const [searchInput, setSearchInput] = useState("");
  const [queryText, setQueryText] = useState("");
  const [offset, setOffset] = useState(0);
  const limit = 30;

  const [news, setNews] = useState<NewsOut[]>([]);
  const [total, setTotal] = useState(0);
  const [dossiers, setDossiers] = useState<DossierListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  // `/` keyboard shortcut to focus search (just like AIHOT)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "/" && document.activeElement?.tagName !== "INPUT" && document.activeElement?.tagName !== "TEXTAREA") {
        e.preventDefault();
        searchRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const loadData = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const [newsPage, dossierPage] = await Promise.all([
        api.news(
          {
            data_mode: "live",
            scope: "all",
            order: "published",
            signal: highSignalOnly ? "high" : "all",
            dedup: true,
            source_kind: tab === "official" ? "official" : undefined,
            q: queryText || undefined,
            limit,
            offset,
          },
          signal,
        ),
        v2Api.dossiers({ min_sources: 2, q: queryText || undefined, limit: tab === "dossier" ? 20 : 5 }, signal),
      ]);
      setNews(newsPage.items);
      setTotal(newsPage.total);
      setDossiers(dossierPage.items);
    } catch (err) {
      if (signal?.aborted) return;
      setError(errorMessage(err));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [highSignalOnly, tab, queryText, offset]);

  useEffect(() => {
    const controller = new AbortController();
    loadData(controller.signal);
    return () => controller.abort();
  }, [loadData]);

  const visibleNews = useMemo(() => {
    if (tab === "analyzed") return news.filter((n) => Boolean(n.event_id));
    if (tab === "pending") return news.filter((n) => !n.event_id);
    return news;
  }, [news, tab]);

  const groupedByDay = useMemo(() => {
    const groups: Array<{ key: string; dateLabel: string; weekday: string; items: Array<{ item: NewsOut; time: string }> }> = [];
    const byKey = new Map<string, (typeof groups)[number]>();
    for (const item of visibleNews) {
      const parts = toBeijingParts(item.published_at || item.fetched_at);
      let group = byKey.get(parts.dateKey);
      if (!group) {
        group = { key: parts.dateKey, dateLabel: parts.dateLabel, weekday: parts.weekday, items: [] };
        byKey.set(parts.dateKey, group);
        groups.push(group);
      }
      group.items.push({ item, time: parts.time });
    }
    return groups;
  }, [visibleNews]);

  const handleSyncFeeds = async () => {
    setBusyAction("sync");
    setBanner(null);
    try {
      const res = await api.ingest();
      setBanner(`已同步公开情报源：新增 ${res.inserted} 条资讯。`);
      await loadData();
    } catch (err) {
      setBanner(`同步失败：${errorMessage(err)}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleAutoCluster = async () => {
    setBusyAction("cluster");
    setBanner(null);
    try {
      const res = await v2Api.autoCluster({ days: 30 });
      setBanner(`多源聚类完成：扫描 ${res.scanned} 条，发现 ${res.clusters_found} 个多源簇（新建 ${res.dossiers_created} 个卷宗）。`);
      await loadData();
    } catch (err) {
      setBanner(`聚类失败：${errorMessage(err)}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleBatchAutoAnalyze = async () => {
    setBusyAction("analyze");
    setBanner(null);
    try {
      const res = await v2Api.autoAnalyzeNews({ max_items: 3 });
      setBanner(`高信号批量推演完成：选中 ${res.selected} 条，成功生成 ${res.analyzed} 条因果推演${res.failed ? `（失败 ${res.failed} 条）` : ""}。`);
      await loadData();
    } catch (err) {
      setBanner(`批量推演未完成：${errorMessage(err)}`);
    } finally {
      setBusyAction(null);
    }
  };

  const submitSearch = (e: React.FormEvent) => {
    e.preventDefault();
    setOffset(0);
    setQueryText(searchInput.trim());
  };

  return (
    <div className="max-w-4xl mx-auto px-5 sm:px-8 pt-7 pb-20 space-y-6">
      {/* Top Header */}
      <header className="space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-[22px] font-semibold tracking-tight" style={{ color: "var(--text-bright)" }}>
              今日情报全流
            </h1>
            <p className="text-xs mt-1" style={{ color: "var(--text-secondary)" }}>
              全量高信号呈现 · 悬浮聚焦 · 点击任意一条即可进入 3D 未来支线推演
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={handleSyncFeeds}
              className="px-3 py-1.5 rounded-lg text-xs border transition hover:border-white/25"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
            >
              {busyAction === "sync" ? "同步中…" : "↻ 同步情报"}
            </button>
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={handleAutoCluster}
              className="px-3 py-1.5 rounded-lg text-xs border transition hover:border-white/25"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
            >
              {busyAction === "cluster" ? "聚类中…" : "◎ 多源聚卷"}
            </button>
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={handleBatchAutoAnalyze}
              className="px-3 py-1.5 rounded-lg text-xs border transition hover:border-white/30"
              style={{ background: "rgba(240,242,246,0.08)", borderColor: "var(--border-default)", color: "var(--text-bright)" }}
              title="按当前配置模型（支持 BYOK 自填 API）自动分析前 3 条高信号未推演资讯"
            >
              {busyAction === "analyze" ? "推演中…" : "✦ 高信号批推 (3)"}
            </button>
          </div>
        </div>

        {/* Filter Pills + Search Box (AIHOT-inspired clean horizontal toolbar) */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="情报筛选">
            {FEED_TABS.map((t) => {
              const active = tab === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => {
                    setTab(t.id);
                    setOffset(0);
                  }}
                  className="px-3 py-1.5 rounded-full text-xs transition border"
                  style={{
                    background: active ? "rgba(240,242,246,0.12)" : "transparent",
                    borderColor: active ? "rgba(240,242,246,0.24)" : "transparent",
                    color: active ? "var(--text-bright)" : "var(--text-secondary)",
                    fontWeight: active ? 550 : 400,
                  }}
                >
                  {t.label}
                </button>
              );
            })}
          </div>

          <form onSubmit={submitSearch} className="relative flex-1 min-w-[210px] max-w-[290px]">
            <input
              ref={searchRef}
              type="search"
              value={searchInput}
              onChange={(e) => {
                setSearchInput(e.target.value);
                if (!e.target.value.trim() && queryText) {
                  setQueryText("");
                  setOffset(0);
                }
              }}
              placeholder="搜索标题、摘要、公司…"
              aria-label="搜索情报"
              className="w-full pl-3 pr-8 py-1.5 text-xs rounded-full border transition focus:border-white/30"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-bright)" }}
            />
            <span
              className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-[10px] px-1.5 py-0.5 rounded border technical"
              style={{ borderColor: "var(--border-subtle)", color: "var(--text-dim)" }}
            >
              /
            </span>
          </form>
        </div>

        {banner && (
          <div
            className="flex items-center justify-between px-3.5 py-2.5 rounded-xl border text-xs"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-default)", color: "var(--text-bright)" }}
          >
            <span>{banner}</span>
            <button type="button" onClick={() => setBanner(null)} className="text-[11px] opacity-60 hover:opacity-100">
              收起
            </button>
          </div>
        )}
        {error && <div className="error-banner">{error}</div>}
      </header>

      {/* Top Band: Multi-Source Dossier Focus Leaderboard (Differentiated from AIHOT Hot List) */}
      {dossiers.length > 0 && (
        <section
          aria-label="今日多源推演焦点"
          className="rounded-2xl border overflow-hidden"
          style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        >
          <div
            className="flex items-center justify-between px-4 py-3 border-b"
            style={{ borderColor: "var(--border-subtle)" }}
          >
            <div className="flex items-center gap-2">
              <span className="w-1.5 h-1.5 rounded-full" style={{ background: "var(--text-bright)" }} />
              <h2 className="text-xs font-medium tracking-wide" style={{ color: "var(--text-bright)" }}>
                {tab === "dossier" ? `全部多源汇聚卷宗（${dossiers.length}）` : "多源推演焦点 · 已交叉印证事件"}
              </h2>
            </div>
            <Link
              href="/predict"
              className="text-xs transition hover:opacity-100 opacity-70"
              style={{ color: "var(--text-primary)" }}
            >
              进入 3D 沙盘 →
            </Link>
          </div>

          <div className="divide-y" style={{ borderColor: "var(--border-subtle)" }}>
            {dossiers.map((d, idx) => {
              const targetHref = d.latest_analysis_event_id
                ? `/predict?eventId=${encodeURIComponent(d.latest_analysis_event_id)}`
                : `/predict?dossierId=${encodeURIComponent(d.id)}`;
              return (
                <Link
                  key={d.id}
                  href={targetHref}
                  className="fl-hot-row flex items-center justify-between gap-4 px-4 py-2.5"
                >
                  <div className="flex items-center gap-3 min-w-0">
                    <span className="w-4 text-xs technical text-right shrink-0" style={{ color: idx < 3 ? "var(--text-primary)" : "var(--text-dim)" }}>
                      {idx + 1}
                    </span>
                    <span className="fl-hot-title text-[13.5px] truncate transition" style={{ color: "var(--text-primary)" }}>
                      {d.title}
                    </span>
                  </div>
                  <div className="flex items-center gap-2.5 shrink-0 text-[11.5px] technical">
                    <span className="px-2 py-0.5 rounded-full border" style={{ borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}>
                      {d.source_count} 源印证
                    </span>
                    {d.captured_page_count > 0 && (
                      <span className="hidden sm:inline" style={{ color: "var(--text-dim)" }}>
                        {d.captured_page_count} 原文
                      </span>
                    )}
                    <span
                      className="px-2 py-0.5 rounded-full"
                      style={{
                        background: d.has_analysis ? "var(--tone-pos-bg)" : "rgba(255,255,255,0.05)",
                        color: d.has_analysis ? "var(--tone-pos)" : "var(--text-secondary)",
                      }}
                    >
                      {d.has_analysis ? "查看 3D 支线" : "多源推演 →"}
                    </span>
                  </div>
                </Link>
              );
            })}
          </div>
        </section>
      )}

      {/* Main Chronological Timeline Feed (Unless user explicitly chose Dossiers-only tab) */}
      {tab !== "dossier" && (
        <section aria-label="时间轴情报全流" className="space-y-6">
          {/* Sub-header controls */}
          <div className="flex items-center justify-between">
            <div className="text-xs technical" style={{ color: "var(--text-dim)" }}>
              共 {total} 条真实情报{queryText ? ` · 检索 “${queryText}”` : ""}
            </div>
            <label className="inline-flex items-center gap-2 text-xs cursor-pointer" style={{ color: "var(--text-secondary)" }}>
              <input
                type="checkbox"
                checked={highSignalOnly}
                onChange={(e) => {
                  setHighSignalOnly(e.target.checked);
                  setOffset(0);
                }}
                className="accent-zinc-300"
              />
              高信号降噪（过滤目录与补丁）
            </label>
          </div>

          {loading ? (
            <div className="space-y-3">
              {[1, 2, 3, 4].map((n) => (
                <div
                  key={n}
                  className="h-28 rounded-xl border animate-pulse"
                  style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
                />
              ))}
            </div>
          ) : groupedByDay.length === 0 ? (
            <div
              className="rounded-2xl border p-10 text-center space-y-2"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
            >
              <div className="text-sm font-medium" style={{ color: "var(--text-bright)" }}>
                当前筛选条件下暂无匹配情报
              </div>
              <p className="text-xs" style={{ color: "var(--text-secondary)" }}>
                可切换上方筛选胶囊、关闭高信号过滤，或点击右上角“同步情报”。
              </p>
            </div>
          ) : (
            <div className="space-y-7">
              {groupedByDay.map((group) => (
                <div key={group.key} className="space-y-3">
                  {/* Date Section Header */}
                  <div className="flex items-baseline gap-2.5 pl-1">
                    <h2 className="text-base font-semibold tracking-tight" style={{ color: "var(--text-bright)" }}>
                      {group.dateLabel}
                    </h2>
                    <span className="text-xs" style={{ color: "var(--text-dim)" }}>
                      {group.weekday} · {group.items.length} 条
                    </span>
                  </div>

                  {/* Timeline Spine + Spotlight Hover Cards */}
                  <div className="fl-timeline-group space-y-3">
                    {group.items.map(({ item, time }) => {
                      const predictHref = item.event_id
                        ? `/predict?eventId=${encodeURIComponent(item.event_id)}`
                        : `/predict?newsId=${encodeURIComponent(item.id)}`;
                      const outUrl = safeUrl(item.official_url || item.url);
                      const hasEvent = Boolean(item.event_id);

                      return (
                        <article key={item.id} className="fl-feed-row">
                          {/* Timestamp */}
                          <div className="pt-4 text-right text-xs technical" style={{ color: "var(--text-dim)" }}>
                            {time}
                          </div>

                          {/* Vertical Hairline Spine + Glowing Dot */}
                          <div className="relative flex justify-center">
                            <div
                              className="absolute top-0 bottom-0 w-px"
                              style={{ background: "var(--border-subtle)" }}
                              aria-hidden="true"
                            />
                            <div className="fl-feed-dot relative mt-[19px] z-10" aria-hidden="true" />
                          </div>

                          {/* Interactive Monochrome Card */}
                          <div
                            className="fl-feed-card cursor-pointer"
                            onClick={() => router.push(predictHref)}
                          >
                            {/* Top Meta Row */}
                            <div className="flex flex-wrap items-center justify-between gap-2 mb-2 text-xs">
                              <div className="flex flex-wrap items-center gap-2 min-w-0">
                                <span className="font-medium truncate" style={{ color: "var(--text-secondary)" }}>
                                  {item.source_name}
                                </span>
                                <span
                                  className="px-1.5 py-0.5 rounded text-[10.5px] border"
                                  style={{ borderColor: "var(--border-subtle)", color: "var(--text-dim)" }}
                                >
                                  {sourceTag(item)}
                                </span>
                                {item.related_sources && item.related_sources.length > 0 && (
                                  <span
                                    className="px-1.5 py-0.5 rounded text-[10.5px]"
                                    style={{ background: "rgba(255,255,255,0.06)", color: "var(--text-primary)" }}
                                  >
                                    +{item.related_sources.length} 同题来源
                                  </span>
                                )}
                              </div>

                              <div className="flex items-center gap-2 shrink-0">
                                <span
                                  className="px-2 py-0.5 rounded-full text-[11px]"
                                  style={{
                                    background: hasEvent ? "var(--tone-pos-bg)" : "rgba(255,255,255,0.04)",
                                    color: hasEvent ? "var(--tone-pos)" : "var(--text-dim)",
                                  }}
                                >
                                  {hasEvent ? "● 已建 3D 支线" : "○ 待推演"}
                                </span>
                                {outUrl && (
                                  <a
                                    href={outUrl}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    onClick={(e) => e.stopPropagation()}
                                    className="px-1.5 py-0.5 rounded text-[11px] hover:bg-white/10 transition"
                                    style={{ color: "var(--text-dim)" }}
                                    title="查看原始出处"
                                  >
                                    原文 ↗
                                  </a>
                                )}
                              </div>
                            </div>

                            {/* Title (Brightens smoothly on hover!) */}
                            <h3 className="fl-feed-title">
                              <Link href={predictHref} onClick={(e) => e.stopPropagation()}>
                                {displayTitle(item)}
                              </Link>
                            </h3>

                            {/* Summary */}
                            <p className="fl-feed-summary mt-1.5 line-clamp-2">
                              {displaySummary(item)}
                            </p>

                            {/* Differentiated Bottom Inset Bar: Lens Entry + Predict CTA */}
                            <div
                              className="mt-3 px-3 py-2 rounded-lg flex flex-wrap items-center justify-between gap-2 text-xs"
                              style={{ background: "var(--bg-surface-inset)", border: "1px solid var(--border-subtle)" }}
                            >
                              <span className="truncate flex-1 min-w-[160px]" style={{ color: "var(--text-dim)" }}>
                                {item.related_sources && item.related_sources.length > 0
                                  ? `交叉印证源：${item.related_sources.join(" · ")}`
                                  : hasEvent
                                    ? "已完成五步底层因果与历史脉络绑定，可在 3D 沙盘继续深挖二阶支线"
                                    : "点击载入 3D 未来透镜，自动回溯历史脉络并推演未来支线"}
                              </span>
                              <Link
                                href={predictHref}
                                onClick={(e) => e.stopPropagation()}
                                className="fl-feed-cta px-2.5 py-1 rounded-md text-[11.5px] font-medium border shrink-0"
                                style={{ borderColor: "var(--border-default)", color: "var(--text-primary)" }}
                              >
                                {hasEvent ? "打开 3D 推演 →" : "推演未来支线 →"}
                              </Link>
                            </div>
                          </div>
                        </article>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* Clean Pagination */}
          {total > limit && (
            <div className="flex items-center justify-between pt-4 border-t text-xs" style={{ borderColor: "var(--border-subtle)" }}>
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - limit))}
                className="px-3.5 py-1.5 rounded-lg border transition"
                style={{ borderColor: "var(--border-default)", color: "var(--text-primary)", background: "var(--bg-surface)" }}
              >
                ← 上一页
              </button>
              <span className="technical" style={{ color: "var(--text-dim)" }}>
                第 {Math.floor(offset / limit) + 1} / {Math.max(1, Math.ceil(total / limit))} 页
              </span>
              <button
                type="button"
                disabled={offset + limit >= total}
                onClick={() => setOffset(offset + limit)}
                className="px-3.5 py-1.5 rounded-lg border transition"
                style={{ borderColor: "var(--border-default)", color: "var(--text-primary)", background: "var(--bg-surface)" }}
              >
                下一页 →
              </button>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
