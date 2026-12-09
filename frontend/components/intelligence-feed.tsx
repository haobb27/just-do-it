"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, errorMessage } from "@/lib/api";
import { safeUrl } from "@/lib/format";
import type { NewsOut } from "@/lib/types";
import { v2Api, type DossierListItem, type EntityListItem } from "@/lib/v2-api";

type FeedTab = "all" | "official" | "dossier" | "analyzed" | "pending";

const FEED_TABS: Array<{ id: FeedTab; label: string }> = [
  { id: "all", label: "全部" },
  { id: "official", label: "官方一手" },
  { id: "dossier", label: "多方报道" },
  { id: "analyzed", label: "已有走向" },
  { id: "pending", label: "还没看" },
];

const WEEKDAYS = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"];

function toBeijingParts(iso: string | null): { dateKey: string; dateLabel: string; weekday: string; time: string } {
  const d = iso ? new Date(iso) : new Date();
  if (Number.isNaN(d.getTime())) {
    return { dateKey: "unknown", dateLabel: "近期", weekday: "", time: "--:--" };
  }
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
  return item.translation?.summary_zh || item.summary || "暂无简介，点开即可查看原文和后续走向。";
}

function sourceTag(item: NewsOut): string {
  if (item.source_kind === "official") return "官方发布";
  if (item.source_kind === "aggregator") return "热门精选";
  if (item.source_kind === "research") return "研究机构";
  if (item.source_kind === "media" || item.source_kind === "publisher") return "媒体报道";
  return "公开消息";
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
  const [dossierTotal, setDossierTotal] = useState(0);
  const [topEntities, setTopEntities] = useState<EntityListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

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

  useEffect(() => {
    const controller = new AbortController();
    v2Api
      .entities({ limit: 10 }, controller.signal)
      .then((res) => setTopEntities(res.items))
      .catch(() => {});
    return () => controller.abort();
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
        v2Api.dossiers({ min_sources: 2, q: queryText || undefined, limit: tab === "dossier" ? 24 : 8 }, signal),
      ]);
      setNews(newsPage.items);
      setTotal(newsPage.total);
      setDossiers(dossierPage.items);
      setDossierTotal(dossierPage.total);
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
      setBanner(`刷新完成：新拉取 ${res.inserted} 条消息。`);
      await loadData();
    } catch (err) {
      setBanner(`刷新失败：${errorMessage(err)}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleAutoCluster = async () => {
    setBusyAction("cluster");
    setBanner(null);
    try {
      const res = await v2Api.autoCluster({ days: 30 });
      setBanner(`整理完成：从 ${res.scanned} 条消息里合并了 ${res.clusters_found} 件多方热议大事。`);
      await loadData();
    } catch (err) {
      setBanner(`合并失败：${errorMessage(err)}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleBatchAutoAnalyze = async () => {
    setBusyAction("analyze");
    setBanner(null);
    try {
      const res = await v2Api.autoAnalyzeNews({ max_items: 3 });
      setBanner(`批量分析完成：处理了 ${res.selected} 条重要消息，成功生成 ${res.analyzed} 条未来走向${res.failed ? `（${res.failed} 条未完成）` : ""}。`);
      await loadData();
    } catch (err) {
      setBanner(`批量分析未完成：${errorMessage(err)}`);
    } finally {
      setBusyAction(null);
    }
  };

  const submitSearch = (e: React.FormEvent) => {
    e.preventDefault();
    setOffset(0);
    setQueryText(searchInput.trim());
  };

  const applyQuickQuery = (term: string) => {
    const next = queryText === term ? "" : term;
    setSearchInput(next);
    setQueryText(next);
    setOffset(0);
  };

  return (
    <div className="max-w-[1480px] mx-auto px-6 lg:px-10 pt-7 pb-20">
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-8 items-start">
        {/* ====================================================================
            LEFT MAIN COLUMN (8 cols / ~67%): Chronological Timeline & Cards
            ==================================================================== */}
        <section aria-label="时间轴情报主阅读区" className="xl:col-span-8 min-w-0 space-y-6 order-2 xl:order-1">
          {/* Clean Top Filter Pill Strip */}
          <div
            className="flex flex-wrap items-center justify-between gap-3 pb-3.5 border-b"
            style={{ borderColor: "var(--border-subtle)" }}
          >
            <div className="flex flex-wrap items-center gap-2" role="tablist" aria-label="情报筛选">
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
                    className="px-3.5 py-1.5 rounded-full text-[13px] transition border"
                    style={{
                      background: active ? "rgba(240,242,246,0.12)" : "transparent",
                      borderColor: active ? "rgba(240,242,246,0.25)" : "transparent",
                      color: active ? "var(--text-bright)" : "var(--text-secondary)",
                      fontWeight: active ? 560 : 420,
                    }}
                  >
                    {t.label}
                  </button>
                );
              })}
            </div>

            <div className="text-xs technical flex items-center gap-2" style={{ color: "var(--text-dim)" }}>
              <span>共 {total} 条动态</span>
              {queryText && (
                <button
                  type="button"
                  onClick={() => applyQuickQuery(queryText)}
                  className="px-2 py-0.5 rounded-full border hover:border-white/25"
                  style={{ borderColor: "var(--border-default)", color: "var(--text-bright)" }}
                >
                  “{queryText}” ✕
                </button>
              )}
            </div>
          </div>

          {error && <div className="error-banner">{error}</div>}

          {/* Dedicated Multi-Source Dossiers View when tab === "dossier" */}
          {tab === "dossier" ? (
            <div className="space-y-3.5">
              {dossiers.map((d, idx) => {
                const targetHref = d.latest_analysis_event_id
                  ? `/predict?eventId=${encodeURIComponent(d.latest_analysis_event_id)}`
                  : `/predict?dossierId=${encodeURIComponent(d.id)}`;
                return (
                  <Link
                    key={d.id}
                    href={targetHref}
                    className="block rounded-2xl border p-5 transition hover:-translate-y-0.5 hover:border-white/25"
                    style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
                  >
                    <div className="flex items-center justify-between gap-3 text-xs mb-2">
                      <span className="technical" style={{ color: "var(--text-dim)" }}>
                        热议大事 #{idx + 1}
                      </span>
                      <div className="flex items-center gap-2 technical">
                        <span className="px-2.5 py-0.5 rounded-full border" style={{ borderColor: "var(--border-default)", color: "var(--text-primary)" }}>
                          {d.source_count} 家报道
                        </span>
                        {d.captured_page_count > 0 && (
                          <span style={{ color: "var(--text-secondary)" }}>含 {d.captured_page_count} 篇官网原文</span>
                        )}
                      </div>
                    </div>
                    <h3 className="text-[16.5px] font-semibold leading-snug" style={{ color: "var(--text-bright)" }}>
                      {d.title}
                    </h3>
                    {d.summary_zh && (
                      <p className="text-sm mt-2 line-clamp-2" style={{ color: "var(--text-secondary)" }}>
                        {d.summary_zh}
                      </p>
                    )}
                  </Link>
                );
              })}
            </div>
          ) : loading ? (
            <div className="space-y-4">
              {[1, 2, 3, 4].map((n) => (
                <div
                  key={n}
                  className="h-36 rounded-2xl border animate-pulse"
                  style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
                />
              ))}
            </div>
          ) : groupedByDay.length === 0 ? (
            <div
              className="rounded-2xl border p-12 text-center space-y-2.5"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
            >
              <div className="text-base font-medium" style={{ color: "var(--text-bright)" }}>
                当前筛选条件下暂无匹配情报
              </div>
              <p className="text-xs" style={{ color: "var(--text-secondary)" }}>
                可切换上方筛选胶囊、清除搜索词，或在右侧控制台点击“同步情报”。
              </p>
            </div>
          ) : (
            <div className="space-y-8">
              {groupedByDay.map((group) => (
                <div key={group.key} className="space-y-4">
                  {/* Date Header */}
                  <div className="flex items-baseline gap-3 pl-1">
                    <h2 className="text-[18px] font-semibold tracking-tight" style={{ color: "var(--text-bright)" }}>
                      {group.dateLabel}
                    </h2>
                    <span className="text-[12.5px]" style={{ color: "var(--text-dim)" }}>
                      {group.weekday} · {group.items.length} 条
                    </span>
                  </div>

                  {/* Timeline Spine + Spacious Spotlight Hover Cards */}
                  <div className="fl-timeline-group space-y-4">
                    {group.items.map(({ item, time }) => {
                      const detailHref = `/news/${encodeURIComponent(item.id)}`;
                      const predictHref = item.event_id
                        ? `/predict?eventId=${encodeURIComponent(item.event_id)}`
                        : `/predict?newsId=${encodeURIComponent(item.id)}`;
                      const outUrl = safeUrl(item.official_url || item.url);
                      const hasEvent = Boolean(item.event_id);

                      return (
                        <article key={item.id} className="fl-feed-row">
                          <div className="pt-5 text-right text-[12.5px] technical" style={{ color: "var(--text-dim)" }}>
                            {time}
                          </div>

                          <div className="relative flex justify-center">
                            <div
                              className="absolute top-0 bottom-0 w-px"
                              style={{ background: "var(--border-subtle)" }}
                              aria-hidden="true"
                            />
                            <div className="fl-feed-dot relative mt-[23px] z-10" aria-hidden="true" />
                          </div>

                          <div
                            className="fl-feed-card cursor-pointer"
                            onClick={() => router.push(detailHref)}
                          >
                            {/* Top Meta Row */}
                            <div className="flex flex-wrap items-center justify-between gap-2 mb-2.5 text-[12.5px]">
                              <div className="flex flex-wrap items-center gap-2 min-w-0">
                                <span className="font-medium truncate" style={{ color: "var(--text-secondary)" }}>
                                  {item.source_name}
                                </span>
                                <span
                                  className="px-2 py-0.5 rounded text-[11px] border"
                                  style={{ borderColor: "var(--border-subtle)", color: "var(--text-dim)" }}
                                >
                                  {sourceTag(item)}
                                </span>
                                {item.related_sources && item.related_sources.length > 0 && (
                                  <span
                                    className="px-2 py-0.5 rounded text-[11px]"
                                    style={{ background: "rgba(255,255,255,0.06)", color: "var(--text-primary)" }}
                                  >
                                    +{item.related_sources.length} 同题来源
                                  </span>
                                )}
                              </div>

                              <div className="flex items-center gap-2.5 shrink-0">
                                <span
                                  className="px-2.5 py-0.5 rounded-full text-[11.5px]"
                                  style={{
                                    background: hasEvent ? "var(--tone-pos-bg)" : "rgba(255,255,255,0.04)",
                                    color: hasEvent ? "var(--tone-pos)" : "var(--text-dim)",
                                  }}
                                >
                                  {hasEvent ? "● 已有走向" : "○ 点击看走向"}
                                </span>
                                {outUrl && (
                                  <a
                                    href={outUrl}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    onClick={(e) => e.stopPropagation()}
                                    className="px-1.5 py-0.5 rounded text-[11.5px] hover:bg-white/10 transition"
                                    style={{ color: "var(--text-dim)" }}
                                    title="查看原始报道"
                                  >
                                    原文 ↗
                                  </a>
                                )}
                              </div>
                            </div>

                            {/* Upscaled Crisp Title -> Opens clean reading detail page */}
                            <h3 className="fl-feed-title">
                              <Link href={detailHref} onClick={(e) => e.stopPropagation()}>
                                {displayTitle(item)}
                              </Link>
                            </h3>

                            {/* Upscaled Readable Summary */}
                            <p className="fl-feed-summary mt-2 line-clamp-2">
                              {displaySummary(item)}
                            </p>

                            {/* Bottom Lens Entry Bar */}
                            <div
                              className="mt-3.5 px-3.5 py-2.5 rounded-xl flex flex-wrap items-center justify-between gap-2.5 text-[12.5px]"
                              style={{ background: "var(--bg-surface-inset)", border: "1px solid var(--border-subtle)" }}
                            >
                              <span className="truncate flex-1 min-w-[180px]" style={{ color: "var(--text-dim)" }}>
                                {item.related_sources && item.related_sources.length > 0
                                  ? `相关报道：${item.related_sources.join(" · ")}`
                                  : hasEvent
                                    ? "已梳理来龙去脉与后续可能变化，点开继续往下看"
                                    : "点开即可串起过往动态，看看接下来会怎么发展"}
                              </span>
                              <Link
                                href={predictHref}
                                onClick={(e) => e.stopPropagation()}
                                className="fl-feed-cta px-3 py-1 rounded-lg text-xs font-medium border shrink-0"
                                style={{ borderColor: "var(--border-default)", color: "var(--text-primary)" }}
                              >
                                {hasEvent ? "查看未来走向 →" : "看看后续影响 →"}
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

          {/* Pagination */}
          {tab !== "dossier" && total > limit && (
            <div className="flex items-center justify-between pt-5 border-t text-xs" style={{ borderColor: "var(--border-subtle)" }}>
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - limit))}
                className="px-4 py-2 rounded-xl border transition"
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
                className="px-4 py-2 rounded-xl border transition"
                style={{ borderColor: "var(--border-default)", color: "var(--text-primary)", background: "var(--bg-surface)" }}
              >
                下一页 →
              </button>
            </div>
          )}
        </section>

        {/* ====================================================================
            RIGHT STICKY RAIL (4 cols / ~33%): Console, Multi-Source Focus & Entities
            ==================================================================== */}
        <aside
          aria-label="情报全流控制台与多源焦点"
          className="xl:col-span-4 xl:sticky xl:top-7 space-y-5 order-1 xl:order-2"
        >
          {/* Panel 1: 全部动态 Control Card */}
          <div
            className="rounded-2xl border p-5 space-y-4"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <div>
              <div className="flex items-center justify-between gap-2">
                <h1 className="text-[20px] font-semibold tracking-tight" style={{ color: "var(--text-bright)" }}>
                  全部动态
                </h1>
                <span className="text-xs technical" style={{ color: "var(--text-dim)" }}>
                  {total} 条 · {dossierTotal} 件大事
                </span>
              </div>
              <p className="text-[12.5px] mt-1 leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                按时间汇总值得关注的重要消息，点开任意一条即可看它的来龙去脉与后续影响
              </p>
            </div>

            {/* Search Input */}
            <form onSubmit={submitSearch} className="relative">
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
                placeholder="搜标题、公司或关键词…"
                aria-label="搜索动态"
                className="w-full pl-3.5 pr-9 py-2 text-[13px] rounded-xl border transition focus:border-white/30"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-default)", color: "var(--text-bright)" }}
              />
              <span
                className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-[10.5px] px-1.5 py-0.5 rounded border technical"
                style={{ borderColor: "var(--border-subtle)", color: "var(--text-dim)" }}
              >
                /
              </span>
            </form>

            {/* Quick Action Buttons */}
            <div className="grid grid-cols-3 gap-2">
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={handleSyncFeeds}
                className="px-2.5 py-2 rounded-xl text-xs border transition hover:border-white/25 text-center"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
              >
                {busyAction === "sync" ? "刷新中…" : "↻ 刷新消息"}
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={handleAutoCluster}
                className="px-2.5 py-2 rounded-xl text-xs border transition hover:border-white/25 text-center"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
              >
                {busyAction === "cluster" ? "整理中…" : "◎ 合并同题"}
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={handleBatchAutoAnalyze}
                className="px-2.5 py-2 rounded-xl text-xs border transition hover:border-white/30 text-center font-medium"
                style={{ background: "rgba(240,242,246,0.09)", borderColor: "var(--border-default)", color: "var(--text-bright)" }}
                title="自动分析最近 3 条还没看过的重要消息"
              >
                {busyAction === "analyze" ? "分析中…" : "✦ 自动分析 3 条"}
              </button>
            </div>

            <label className="flex items-center justify-between pt-1 text-xs cursor-pointer" style={{ color: "var(--text-secondary)" }}>
              <span>只看重要消息（隐藏琐碎更新）</span>
              <input
                type="checkbox"
                checked={highSignalOnly}
                onChange={(e) => {
                  setHighSignalOnly(e.target.checked);
                  setOffset(0);
                }}
                className="accent-zinc-300"
              />
            </label>

            {banner && (
              <div
                className="flex items-start justify-between gap-2 px-3 py-2.5 rounded-xl border text-xs"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-default)", color: "var(--text-bright)" }}
              >
                <span>{banner}</span>
                <button type="button" onClick={() => setBanner(null)} className="text-[11px] opacity-60 hover:opacity-100 shrink-0">
                  ✕
                </button>
              </div>
            )}
          </div>

          {/* Panel 2: Multi-Source Focus Leaderboard */}
          {dossiers.length > 0 && (
            <section
              aria-label="多源推演焦点"
              className="rounded-2xl border overflow-hidden"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
            >
              <div
                className="flex items-center justify-between px-4 py-3.5 border-b"
                style={{ borderColor: "var(--border-subtle)" }}
              >
                <div className="flex items-center gap-2">
                  <span className="w-1.5 h-1.5 rounded-full" style={{ background: "var(--text-bright)" }} />
                  <h2 className="text-[13px] font-medium" style={{ color: "var(--text-bright)" }}>
                    近期热议大事
                  </h2>
                </div>
                <Link
                  href="/predict"
                  className="text-xs transition opacity-75 hover:opacity-100"
                  style={{ color: "var(--text-primary)" }}
                >
                  看未来走向 →
                </Link>
              </div>

              <div className="divide-y" style={{ borderColor: "var(--border-subtle)" }}>
                {dossiers.slice(0, 8).map((d, idx) => {
                  const targetHref = d.latest_analysis_event_id
                    ? `/predict?eventId=${encodeURIComponent(d.latest_analysis_event_id)}`
                    : `/predict?dossierId=${encodeURIComponent(d.id)}`;
                  return (
                    <Link
                      key={d.id}
                      href={targetHref}
                      className="fl-hot-row block px-4 py-3 space-y-1.5"
                    >
                      <div className="flex items-start gap-2.5">
                        <span className="w-4 text-xs technical shrink-0 pt-0.5" style={{ color: idx < 3 ? "var(--text-bright)" : "var(--text-dim)" }}>
                          {idx + 1}
                        </span>
                        <span className="fl-hot-title text-[13.5px] leading-snug line-clamp-2 transition" style={{ color: "var(--text-primary)" }}>
                          {d.title}
                        </span>
                      </div>
                      <div className="flex items-center justify-between pl-6 text-[11.5px] technical">
                        <span style={{ color: "var(--text-dim)" }}>
                          {d.source_count} 家报道{d.captured_page_count > 0 ? ` · ${d.captured_page_count} 篇原文` : ""}
                        </span>
                        <span
                          style={{
                            color: d.has_analysis ? "var(--tone-pos)" : "var(--text-secondary)",
                          }}
                        >
                          {d.has_analysis ? "看走向 →" : "去分析 →"}
                        </span>
                      </div>
                    </Link>
                  );
                })}
              </div>
            </section>
          )}

          {/* Panel 3: High-Frequency Tracked Entities Quick Filter */}
          {topEntities.length > 0 && (
            <section
              aria-label="常提到的公司与技术"
              className="rounded-2xl border p-4 space-y-3"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
            >
              <div className="flex items-center justify-between">
                <h2 className="text-[13px] font-medium" style={{ color: "var(--text-bright)" }}>
                  常提到的公司与技术
                </h2>
                <Link href="/entities" className="text-xs opacity-75 hover:opacity-100" style={{ color: "var(--text-secondary)" }}>
                  过往动态 →
                </Link>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {topEntities.map((ent) => {
                  const active = queryText.toLowerCase() === ent.name.toLowerCase();
                  return (
                    <button
                      key={ent.id}
                      type="button"
                      onClick={() => applyQuickQuery(ent.name)}
                      className="px-2.5 py-1 rounded-lg text-xs border transition hover:border-white/25"
                      style={{
                        background: active ? "rgba(240,242,246,0.13)" : "var(--bg-surface-inset)",
                        borderColor: active ? "rgba(240,242,246,0.3)" : "var(--border-subtle)",
                        color: active ? "var(--text-bright)" : "var(--text-primary)",
                      }}
                    >
                      {ent.name}
                      <span className="ml-1.5 text-[11px] technical" style={{ color: "var(--text-dim)" }}>
                        {ent.event_count}
                      </span>
                    </button>
                  );
                })}
              </div>
            </section>
          )}
        </aside>
      </div>
    </div>
  );
}
