"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import DecisionCockpit from "./decision-cockpit";
import { api, errorMessage } from "@/lib/api";
import { safeUrl } from "@/lib/format";
import type { NewsOut } from "@/lib/types";
import {
  v2Api,
  type AutoPipelineStatusResponse,
  type CuratedFeedItem,
  type DossierListItem,
  type EntityListItem,
  type FeedHighlightItem,
} from "@/lib/v2-api";
import {
  DEFAULT_WATCHLIST,
  loadWatchlist,
  matchesWatchlist,
  saveWatchlist,
  subscribeWatchlist,
} from "@/lib/watchlist";

type FeedTab = "curated" | "all" | "official" | "dossier" | "analyzed" | "pending";
type DomainScope = "all" | "ai" | "macro" | "geopolitics" | "energy_climate";

const DOMAIN_PILLS: Array<[DomainScope, string]> = [
  ["all", "🌍 全球综合"],
  ["ai", "AI 科技"],
  ["macro", "宏观金融"],
  ["geopolitics", "国际政策"],
  ["energy_climate", "能源气候"],
];

function domainTagLabel(domain: string | undefined): string {
  switch (domain) {
    case "ai":
    case "technology_policy":
      return "AI 科技";
    case "macroeconomics":
    case "finance":
      return "宏观金融";
    case "geopolitics":
    case "international_politics":
    case "policy_regulation":
      return "国际政策";
    case "energy_climate":
      return "能源气候";
    default:
      return "全球动态";
  }
}

const PRIMARY_FEED_TABS: Array<{ id: FeedTab; label: string }> = [
  { id: "curated", label: "✦ 今日精选" },
  { id: "all", label: "全部" },
  { id: "analyzed", label: "已有走向" },
];

const SECONDARY_FEED_TABS: Array<{ id: FeedTab; label: string }> = [
  { id: "official", label: "官方一手" },
  { id: "dossier", label: "多方报道" },
  { id: "pending", label: "还没看" },
];

function formatShortDay(isoDate: string): string {
  const parts = isoDate.split("-");
  if (parts.length !== 3) return isoDate;
  return `${Number(parts[1])}月${Number(parts[2])}日`;
}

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

function sourceBadgeText(item: NewsOut): string {
  const isTranslated = item.translation?.status === "translated";
  if (isTranslated) return `来自 ${item.source_name} · 已译中文`;
  return `来自 ${item.source_name}`;
}

export default function IntelligenceFeed() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const searchRef = useRef<HTMLInputElement | null>(null);

  const paramChannel = searchParams.get("channel") as DomainScope | null;
  const paramTab = searchParams.get("tab") as FeedTab | null;
  const paramQ = searchParams.get("q");

  const [tab, setTab] = useState<FeedTab>(paramTab || "curated");
  const [showMoreTabs, setShowMoreTabs] = useState(
    Boolean(paramTab && ["official", "dossier", "pending"].includes(paramTab)),
  );
  const [domainScope, setDomainScope] = useState<DomainScope>(paramChannel || "all");
  const [directOnly, setDirectOnly] = useState(true);
  const [highSignalOnly, setHighSignalOnly] = useState(true);
  const [searchInput, setSearchInput] = useState(paramQ || "");
  const [queryText, setQueryText] = useState(paramQ || "");
  const [offset, setOffset] = useState(0);
  const limit = 24;

  // Sync homepage filters when user clicks global channels / tabs / watchlist chips in the Left Sidebar!
  useEffect(() => {
    const ch = searchParams.get("channel");
    const tb = searchParams.get("tab");
    const q = searchParams.get("q");
    if (tb && ["curated", "all", "official", "dossier", "analyzed", "pending"].includes(tb)) {
      setTab(tb as FeedTab);
    } else if (ch) {
      setTab("curated");
    } else if (!tb && !ch && !q) {
      setTab("curated");
    }
    if (ch && ["all", "ai", "macro", "geopolitics", "energy_climate"].includes(ch)) {
      setDomainScope(ch as DomainScope);
    } else if (!ch && !tb) {
      setDomainScope("all");
    }
    if (q !== null) {
      setSearchInput(q);
      setQueryText(q);
    } else if (!q && queryText && !searchInput) {
      setQueryText("");
    }
    setOffset(0);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  const [curatedItems, setCuratedItems] = useState<CuratedFeedItem[]>([]);
  const [curatedScanned, setCuratedScanned] = useState(0);
  const [curatedDate, setCuratedDate] = useState<string | null>(null);
  const [curatedSelectedDate, setCuratedSelectedDate] = useState<string>("");
  const [curatedIsToday, setCuratedIsToday] = useState<boolean>(true);
  const [curatedDates, setCuratedDates] = useState<string[]>([]);
  const [news, setNews] = useState<NewsOut[]>([]);
  const [total, setTotal] = useState(0);
  const [highlights, setHighlights] = useState<FeedHighlightItem[]>([]);
  const [dossiers, setDossiers] = useState<DossierListItem[]>([]);
  const [dossierTotal, setDossierTotal] = useState(0);
  const [topEntities, setTopEntities] = useState<EntityListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  // Personal Watchlist Radar (SSR-safe via useEffect)
  const [watchlist, setWatchlist] = useState<string[]>(DEFAULT_WATCHLIST);
  const [watchOnly, setWatchOnly] = useState(false);
  const [watchInput, setWatchInput] = useState("");

  // Auto-Pipeline Status
  const [autoStatus, setAutoStatus] = useState<AutoPipelineStatusResponse | null>(null);

  // Multi-News 3D Convergence Synthesis Tray
  const [fusionItems, setFusionItems] = useState<Array<{ id: string; title: string; source: string }>>([]);
  const [fusionQuestion, setFusionQuestion] = useState("");
  const [fusionBusy, setFusionBusy] = useState(false);

  useEffect(() => {
    setWatchlist(loadWatchlist());
    return subscribeWatchlist(setWatchlist);
  }, []);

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
    Promise.allSettled([
      v2Api.entities({ limit: 10 }, controller.signal),
      v2Api.feedHighlights(3, controller.signal),
      v2Api.autoPipelineStatus(controller.signal),
    ]).then(([entRes, hlRes, autoRes]) => {
      if (entRes.status === "fulfilled") setTopEntities(entRes.value.items);
      if (hlRes.status === "fulfilled") setHighlights(hlRes.value.items);
      if (autoRes.status === "fulfilled") setAutoStatus(autoRes.value);
    });
    return () => controller.abort();
  }, []);

  const loadData = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      if (tab === "curated") {
        const [curatedPage, dossierPage] = await Promise.all([
          v2Api.feedCurated(
            {
              domain: domainScope === "all" ? "all" : domainScope,
              exclude_aggregators: directOnly,
              q: queryText || undefined,
              date: curatedDate || undefined,
              limit: 14,
            },
            signal,
          ),
          v2Api.dossiers({ min_sources: 2, q: queryText || undefined, limit: 6 }, signal),
        ]);
        setCuratedItems(curatedPage.items);
        setCuratedScanned(curatedPage.total_scanned);
        setCuratedSelectedDate(curatedPage.selected_date);
        setCuratedIsToday(curatedPage.is_today);
        setCuratedDates(curatedPage.available_dates || []);
        setNews(curatedPage.items.map((c) => c.news));
        setTotal(curatedPage.total_selected);
        setDossiers(dossierPage.items);
        setDossierTotal(dossierPage.total);
        return;
      }

      const [newsPage, dossierPage] = await Promise.all([
        api.news(
          {
            data_mode: "live",
            scope: "all",
            domain: domainScope === "all" ? undefined : domainScope,
            order: "published",
            signal: highSignalOnly ? "high" : "all",
            dedup: true,
            exclude_aggregators: directOnly,
            source_kind: tab === "official" ? "official" : undefined,
            q: queryText || undefined,
            limit,
            offset,
          },
          signal,
        ),
        v2Api.dossiers({ min_sources: 2, q: queryText || undefined, limit: tab === "dossier" ? 24 : 6 }, signal),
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
  }, [domainScope, directOnly, highSignalOnly, tab, queryText, offset, curatedDate]);

  useEffect(() => {
    const controller = new AbortController();
    loadData(controller.signal);
    return () => controller.abort();
  }, [loadData]);

  const visibleCurated = useMemo(() => {
    if (!watchOnly || watchlist.length === 0) return curatedItems;
    return curatedItems.filter(({ news: n }) =>
      matchesWatchlist(
        `${n.title} ${n.summary} ${n.translation?.title_zh || ""} ${n.translation?.summary_zh || ""} ${n.source_name}`,
        watchlist,
      ),
    );
  }, [curatedItems, watchOnly, watchlist]);

  const visibleNews = useMemo(() => {
    let list = news;
    if (tab === "analyzed") list = list.filter((n) => Boolean(n.event_id));
    else if (tab === "pending") list = list.filter((n) => !n.event_id);
    if (watchOnly && watchlist.length > 0) {
      list = list.filter((n) =>
        matchesWatchlist(
          `${n.title} ${n.summary} ${n.translation?.title_zh || ""} ${n.translation?.summary_zh || ""} ${n.source_name}`,
          watchlist,
        ),
      );
    }
    return list;
  }, [news, tab, watchOnly, watchlist]);

  const toggleFusionItem = (item: NewsOut) => {
    setFusionItems((prev) => {
      if (prev.some((x) => x.id === item.id)) {
        return prev.filter((x) => x.id !== item.id);
      }
      if (prev.length >= 4) {
        setBanner("合流推演一次最多选择 4 条新闻，可先移除一条再添加。");
        return prev;
      }
      return [...prev, { id: item.id, title: displayTitle(item), source: item.source_name }];
    });
  };

  const handleRunFusion = async () => {
    if (fusionItems.length < 2) return;
    setFusionBusy(true);
    setBanner(null);
    try {
      const res = await v2Api.synthesizeMultiNews({
        news_ids: fusionItems.map((x) => x.id),
        focus_question: fusionQuestion.trim() || undefined,
      });
      setFusionItems([]);
      setFusionQuestion("");
      router.push(`/predict?eventId=${encodeURIComponent(res.event_id)}`);
    } catch (err) {
      setBanner(`合流推演未完成：${errorMessage(err)}`);
    } finally {
      setFusionBusy(false);
    }
  };

  const handleToggleAutoSync = async () => {
    if (!autoStatus) return;
    try {
      const next = await v2Api.toggleAutoPipeline(!autoStatus.enabled);
      setAutoStatus(next);
    } catch (err) {
      setBanner(`切换自动更新失败：${errorMessage(err)}`);
    }
  };

  const handleAddWatchTerm = (e: React.FormEvent) => {
    e.preventDefault();
    const term = watchInput.trim();
    if (!term) return;
    setWatchlist(saveWatchlist([term, ...watchlist]));
    setWatchInput("");
  };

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
      setBanner(`刷新完成：新拉取 ${res.inserted} 条一手消息。`);
      await loadData();
    } catch (err) {
      setBanner(`刷新失败：${errorMessage(err)}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleTranslateBatch = async () => {
    setBusyAction("translate");
    setBanner(null);
    try {
      const activeItems = tab === "curated" ? visibleCurated.map((c) => c.news) : visibleNews;
      const feedUntranslatedIds = activeItems
        .filter((item) => !item.translation?.title_zh && !/[\u4e00-\u9fff]/.test(item.title || ""))
        .map((item) => item.id);
      const dossierUntranslatedIds = dossiers
        .filter((d) => !/[\u4e00-\u9fff]/.test(d.title || ""))
        .map((d) => d.sources_preview?.[0]?.news_id)
        .filter((id): id is string => Boolean(id));
      const untranslatedIds = Array.from(new Set([...dossierUntranslatedIds, ...feedUntranslatedIds])).slice(0, 30);
      const res = await v2Api.translateBatch({
        limit: Math.max(20, untranslatedIds.length),
        exclude_aggregators: directOnly,
        news_ids: untranslatedIds.length > 0 ? untranslatedIds : undefined,
      });
      setBanner(
        res.translated > 0
          ? `翻译完成：已将 ${res.translated} 条海外官网消息译为中文并永久缓存。`
          : "当前页最新一手英文消息均已译为中文，无需重复翻译。",
      );
      await loadData();
    } catch (err) {
      setBanner(`翻译未完成：${errorMessage(err)}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleBatchAutoAnalyze = async () => {
    setBusyAction("analyze");
    setBanner(null);
    try {
      const res = await v2Api.autoAnalyzeNews({ max_items: 3 });
      setBanner(`分析完成：处理了 ${res.selected} 条重要消息，新生成 ${res.analyzed} 条未来走向${res.failed ? `（${res.failed} 条未完成）` : ""}。`);
      await loadData();
      const hl = await v2Api.feedHighlights(3).catch(() => null);
      if (hl) setHighlights(hl.items);
    } catch (err) {
      setBanner(`分析未完成：${errorMessage(err)}`);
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
    <div className="max-w-[1500px] mx-auto px-6 lg:px-10 pt-7 pb-20 space-y-7">
      {!queryText && (tab === "curated" || tab === "all") && (
        <DecisionCockpit onWarmedUp={() => void loadData()} />
      )}
      {/* ====================================================================
          FUTURELENS SIGNATURE TOP BAND: 关键走向聚焦 (Unique to FutureLens!)
          ==================================================================== */}
      {highlights.length > 0 && !queryText && (tab === "curated" || tab === "all") && (
        <section aria-label="关键走向聚焦" className="space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              <span className="text-xs font-semibold tracking-wide" style={{ color: "var(--text-bright)" }}>
                ◎ 关键走向聚焦
              </span>
              <span className="text-xs" style={{ color: "var(--text-dim)" }}>
                不只看新闻本身，直接看它接下来会改变谁
              </span>
            </div>
            <Link href="/predict" className="text-xs opacity-80 hover:opacity-100" style={{ color: "var(--text-primary)" }}>
              打开完整 3D 走向图 →
            </Link>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {highlights.slice(0, 3).map((hl) => (
              <Link
                key={hl.event_id}
                href={`/predict?eventId=${encodeURIComponent(hl.event_id)}`}
                className="fl-highlight-card p-4 flex flex-col justify-between gap-3.5"
              >
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2 text-[11.5px] technical" style={{ color: "var(--text-dim)" }}>
                    <span>
                      {hl.source_count > 1 ? `${hl.source_count} 家综合` : `来自 ${hl.source_name}`}
                      {hl.prior_count > 0 ? ` · 串联 ${hl.prior_count} 条过往` : ""}
                    </span>
                    <span style={{ color: "var(--text-secondary)" }}>3D 走向 →</span>
                  </div>
                  <h2 className="text-[14.5px] font-semibold leading-snug line-clamp-2" style={{ color: "var(--text-bright)" }}>
                    {hl.title}
                  </h2>
                </div>

                {/* Miniature FutureLens impact direction pills */}
                {hl.impacts_preview.length > 0 && (
                  <div className="pt-2.5 border-t space-y-1.5" style={{ borderColor: "var(--border-subtle)" }}>
                    <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>接下来可能影响：</div>
                    <div className="flex flex-wrap gap-1.5">
                      {hl.impacts_preview.slice(0, 3).map((imp) => {
                        const arrow = imp.direction === "positive" ? "↗" : imp.direction === "negative" ? "↘" : "⇄";
                        const color =
                          imp.direction === "positive"
                            ? "var(--tone-pos)"
                            : imp.direction === "negative"
                              ? "var(--tone-neg)"
                              : "var(--text-primary)";
                        const bg =
                          imp.direction === "positive"
                            ? "var(--tone-pos-bg)"
                            : imp.direction === "negative"
                              ? "var(--tone-neg-bg)"
                              : "rgba(255,255,255,0.05)";
                        return (
                          <span
                            key={imp.impact_id}
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11.5px] max-w-full truncate"
                            style={{ background: bg, color }}
                          >
                            <span className="truncate">{imp.target}</span>
                            <span>{arrow}</span>
                          </span>
                        );
                      })}
                    </div>
                  </div>
                )}
              </Link>
            ))}
          </div>
        </section>
      )}

      {/* ====================================================================
          MAIN TWO-COLUMN OBSERVATORY: Left Signal Matrix (8) + Right Console (4)
          ==================================================================== */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-8 items-start">
        {/* LEFT COLUMN: Spacious 2-Column Matte Signal Card Matrix (Zero AIHOT Vertical Timeline!) */}
        <section aria-label="全部动态信号矩阵" className="xl:col-span-8 min-w-0 space-y-6 order-2 xl:order-1">
          {/* Filter Bar: Tabs + Domain Scope */}
          <div
            className="flex flex-wrap items-center justify-between gap-3 pb-3.5 border-b"
            style={{ borderColor: "var(--border-subtle)" }}
          >
            <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="动态筛选">
              {PRIMARY_FEED_TABS.map((t) => {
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
              <button
                type="button"
                onClick={() => setShowMoreTabs((v) => !v)}
                className="px-2.5 py-1.5 rounded-full text-[12px] transition border"
                style={{
                  background:
                    showMoreTabs || ["official", "dossier", "pending"].includes(tab)
                      ? "rgba(240,242,246,0.08)"
                      : "transparent",
                  borderColor: "var(--border-subtle)",
                  color: "var(--text-dim)",
                }}
              >
                {showMoreTabs ? "收起筛选 ▴" : "更多筛选 ▾"}
              </button>
              {showMoreTabs &&
                SECONDARY_FEED_TABS.map((t) => {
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
                      className="px-3 py-1.5 rounded-full text-[12.5px] transition border"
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

            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              <button
                type="button"
                onClick={() => setWatchOnly((v) => !v)}
                className="px-2.5 py-1 rounded-lg border transition"
                style={{
                  background: watchOnly ? "var(--tone-beacon-bg)" : "transparent",
                  borderColor: watchOnly ? "rgba(217,199,158,0.42)" : "var(--border-subtle)",
                  color: watchOnly ? "var(--tone-beacon)" : "var(--text-secondary)",
                }}
              >
                ★ {watchOnly ? "仅看关注中" : "只看我关注的"}
              </button>
              {DOMAIN_PILLS.map(([sc, lbl]) => (
                <button
                  key={sc}
                  type="button"
                  onClick={() => {
                    setDomainScope(sc);
                    setOffset(0);
                  }}
                  className="px-2.5 py-1 rounded-lg border transition"
                  style={{
                    background: domainScope === sc ? "rgba(240,242,246,0.09)" : "transparent",
                    borderColor: domainScope === sc ? "var(--border-default)" : "transparent",
                    color: domainScope === sc ? "var(--text-bright)" : "var(--text-dim)",
                  }}
                >
                  {lbl}
                </button>
              ))}
            </div>
          </div>

          {error && <div className="error-banner">{error}</div>}

          {tab === "curated" ? (
            <div className="space-y-4">
              {/* Daily Curated Date Switcher Bar */}
              <div
                className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 rounded-xl border text-xs"
                style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
              >
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="mr-1 font-medium" style={{ color: "var(--text-dim)" }}>
                    按天查看精选：
                  </span>
                  {(curatedDates.length > 0 ? curatedDates.slice(0, 7) : curatedSelectedDate ? [curatedSelectedDate] : []).map((d, idx) => {
                    const active = d === curatedSelectedDate;
                    const label = idx === 0 && (curatedIsToday || curatedDate === null) && d === curatedDates[0]
                      ? `今天 · ${formatShortDay(d)}`
                      : formatShortDay(d);
                    return (
                      <button
                        key={d}
                        type="button"
                        onClick={() => setCuratedDate(d)}
                        className="px-2.5 py-1 rounded-lg border text-[11.5px] transition"
                        style={{
                          background: active ? "rgba(240,242,246,0.12)" : "transparent",
                          borderColor: active ? "rgba(240,242,246,0.3)" : "var(--border-subtle)",
                          color: active ? "var(--text-bright)" : "var(--text-secondary)",
                          fontWeight: active ? 560 : 420,
                        }}
                      >
                        {label}
                      </button>
                    );
                  })}
                </div>
                <div className="flex items-center gap-3 shrink-0">
                  <span style={{ color: "var(--text-secondary)" }}>
                    当日 <strong style={{ color: "var(--text-bright)" }}>{curatedScanned}</strong> 条中精选{" "}
                    <strong style={{ color: "var(--text-bright)" }}>{visibleCurated.length}</strong> 条
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      setTab("all");
                      setOffset(0);
                    }}
                    className="underline opacity-80 hover:opacity-100"
                    style={{ color: "var(--text-bright)" }}
                  >
                    看全部 →
                  </button>
                </div>
              </div>

              {loading ? (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {[1, 2, 3, 4, 5, 6].map((n) => (
                    <div
                      key={n}
                      className="h-48 rounded-2xl border animate-pulse"
                      style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
                    />
                  ))}
                </div>
              ) : visibleCurated.length === 0 ? (
                <div
                  className="rounded-2xl border p-12 text-center space-y-2.5"
                  style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
                >
                  <div className="text-base font-medium" style={{ color: "var(--text-bright)" }}>
                    {curatedSelectedDate ? `${formatShortDay(curatedSelectedDate)} 暂无符合条件的精选动态` : "当日暂无精选动态"}
                  </div>
                  <p className="text-xs" style={{ color: "var(--text-secondary)" }}>
                    可以点上方日期切换查看前一天的精选，或切到「全部」浏览完整动态流。
                  </p>
                </div>
              ) : (
                <div className="fl-signal-grid grid grid-cols-1 md:grid-cols-2 gap-4">
                  {visibleCurated.map((entry) => {
                    const item = entry.news;
                    const detailHref = `/news/${encodeURIComponent(item.id)}`;
                    const predictHref = item.event_id
                      ? `/predict?eventId=${encodeURIComponent(item.event_id)}`
                      : entry.dossier_id
                        ? `/predict?dossierId=${encodeURIComponent(entry.dossier_id)}`
                        : `/predict?newsId=${encodeURIComponent(item.id)}`;
                    const outUrl = safeUrl(item.official_url || item.url);
                    const hasEvent = Boolean(item.event_id);
                    const inFusion = fusionItems.some((f) => f.id === item.id);
                    const parts = toBeijingParts(item.published_at || item.fetched_at);

                    return (
                      <article
                        key={item.id}
                        className="fl-signal-card cursor-pointer justify-between gap-3.5"
                        style={inFusion ? { borderColor: "rgba(217,199,158,0.48)" } : undefined}
                        onClick={() => router.push(detailHref)}
                      >
                        <div className="space-y-2.5">
                          <div className="flex items-center justify-between gap-2 text-[11.5px]">
                            <div className="flex items-center gap-1.5 min-w-0 max-w-[64%]">
                              <span
                                className="px-1.5 py-0.5 rounded text-[10.5px] shrink-0"
                                style={{ background: "rgba(240,242,246,0.08)", color: "var(--text-primary)" }}
                              >
                                {domainTagLabel(item.domain)}
                              </span>
                              <span
                                className="px-2 py-0.5 rounded-md border truncate"
                                style={{
                                  background: "var(--bg-surface-inset)",
                                  borderColor: "var(--border-subtle)",
                                  color: "var(--text-secondary)",
                                }}
                              >
                                {sourceBadgeText(item)}
                              </span>
                            </div>
                            <div className="flex items-center gap-1.5 shrink-0">
                              <span
                                className="px-2 py-0.5 rounded-md border text-[11px]"
                                style={{
                                  background: "var(--tone-beacon-bg)",
                                  borderColor: "rgba(217,199,158,0.28)",
                                  color: "var(--tone-beacon)",
                                }}
                              >
                                {entry.reason_tag}
                              </span>
                              <span className="technical text-[11px]" style={{ color: "var(--text-dim)" }}>
                                {entry.importance_score}分
                              </span>
                            </div>
                          </div>

                          <h3 className="fl-feed-title">
                            <Link href={detailHref} onClick={(e) => e.stopPropagation()}>
                              {displayTitle(item)}
                            </Link>
                          </h3>

                          <p className="fl-feed-summary line-clamp-3">{displaySummary(item)}</p>

                          <div
                            className="text-[11.5px] px-2.5 py-1.5 rounded-lg flex items-center justify-between gap-2"
                            style={{ background: "var(--bg-surface-inset)", color: "var(--text-secondary)" }}
                          >
                            <span className="truncate">
                              <strong style={{ color: "var(--text-primary)" }}>值得看：</strong>
                              {entry.reason_note}
                            </span>
                            <span className="technical text-[11px] shrink-0" style={{ color: "var(--text-dim)" }}>
                              {parts.time}
                            </span>
                          </div>
                        </div>

                        <div
                          className="pt-3 border-t flex items-center justify-between gap-2 text-xs"
                          style={{ borderColor: "var(--border-subtle)" }}
                        >
                          <div className="flex items-center gap-2 min-w-0">
                            <span
                              className="inline-flex items-center gap-1 text-[11.5px]"
                              style={{ color: hasEvent ? "var(--tone-pos)" : "var(--text-dim)" }}
                            >
                              {hasEvent ? "● 已有走向" : "○ 未分析"}
                            </span>
                            {outUrl && (
                              <a
                                href={outUrl}
                                target="_blank"
                                rel="noopener noreferrer"
                                onClick={(e) => e.stopPropagation()}
                                className="text-[11.5px] hover:underline"
                                style={{ color: "var(--text-dim)" }}
                              >
                                原文 ↗
                              </a>
                            )}
                          </div>

                          <div className="flex items-center gap-1.5 shrink-0">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                toggleFusionItem(item);
                              }}
                              className="px-2 py-1 rounded-lg text-[11px] border transition"
                              style={{
                                background: inFusion ? "var(--tone-beacon-bg)" : "transparent",
                                borderColor: inFusion ? "rgba(217,199,158,0.45)" : "var(--border-subtle)",
                                color: inFusion ? "var(--tone-beacon)" : "var(--text-dim)",
                              }}
                              title="选 2~4 条新闻合流到同一张 3D 走向图里交叉推演"
                            >
                              {inFusion ? "✓ 已选合流" : "+ 合流"}
                            </button>
                            <Link
                              href={predictHref}
                              onClick={(e) => e.stopPropagation()}
                              className="fl-feed-cta px-2.5 py-1 rounded-lg text-[11.5px] font-medium border shrink-0"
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
              )}
            </div>
          ) : tab === "dossier" ? (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 fl-signal-grid">
              {dossiers.map((d, idx) => {
                const targetHref = d.latest_analysis_event_id
                  ? `/predict?eventId=${encodeURIComponent(d.latest_analysis_event_id)}`
                  : `/predict?dossierId=${encodeURIComponent(d.id)}`;
                return (
                  <Link key={d.id} href={targetHref} className="fl-signal-card justify-between gap-3">
                    <div>
                      <div className="flex items-center justify-between gap-2 text-xs mb-2">
                        <span className="technical" style={{ color: "var(--text-dim)" }}>热议大事 #{idx + 1}</span>
                        <span className="px-2 py-0.5 rounded-full border technical" style={{ borderColor: "var(--border-default)", color: "var(--text-primary)" }}>
                          {d.source_count} 家报道
                        </span>
                      </div>
                      <h3 className="fl-feed-title">{d.title}</h3>
                      {d.summary_zh && <p className="fl-feed-summary mt-2 line-clamp-2">{d.summary_zh}</p>}
                    </div>
                    <div className="pt-2.5 border-t flex items-center justify-between text-xs" style={{ borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}>
                      <span>{d.captured_page_count > 0 ? `已收 ${d.captured_page_count} 篇官网原文` : "多方交叉印证"}</span>
                      <span style={{ color: d.has_analysis ? "var(--tone-pos)" : "var(--text-bright)" }}>
                        {d.has_analysis ? "看 3D 走向 →" : "生成走向 →"}
                      </span>
                    </div>
                  </Link>
                );
              })}
            </div>
          ) : loading ? (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {[1, 2, 3, 4, 5, 6].map((n) => (
                <div
                  key={n}
                  className="h-44 rounded-2xl border animate-pulse"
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
                当前筛选下暂无动态
              </div>
              <p className="text-xs" style={{ color: "var(--text-secondary)" }}>
                可以切换上方领域、清除搜索词，或在右侧开启“包含聚合热点”。
              </p>
            </div>
          ) : (
            <div className="space-y-8">
              {groupedByDay.map((group) => (
                <div key={group.key} className="space-y-3.5">
                  {/* Clean Horizontal Date Section Divider (FutureLens style, NOT AIHOT vertical spine) */}
                  <div className="flex items-center gap-3">
                    <h2 className="text-[16px] font-semibold tracking-tight shrink-0" style={{ color: "var(--text-bright)" }}>
                      {group.dateLabel}
                    </h2>
                    <span className="text-xs shrink-0" style={{ color: "var(--text-dim)" }}>
                      {group.weekday} · {group.items.length} 条
                    </span>
                    <div className="h-px flex-1" style={{ background: "var(--border-subtle)" }} />
                  </div>

                  {/* 2-Column Matte Signal Card Grid with Spotlight Hover */}
                  <div className="fl-signal-grid grid grid-cols-1 md:grid-cols-2 gap-4">
                    {group.items.map(({ item, time }) => {
                      const detailHref = `/news/${encodeURIComponent(item.id)}`;
                      const predictHref = item.event_id
                        ? `/predict?eventId=${encodeURIComponent(item.event_id)}`
                        : `/predict?newsId=${encodeURIComponent(item.id)}`;
                      const outUrl = safeUrl(item.official_url || item.url);
                      const hasEvent = Boolean(item.event_id);
                      const inFusion = fusionItems.some((f) => f.id === item.id);

                      return (
                        <article
                          key={item.id}
                          className="fl-signal-card cursor-pointer justify-between gap-3.5"
                          style={inFusion ? { borderColor: "rgba(217,199,158,0.48)" } : undefined}
                          onClick={() => router.push(detailHref)}
                        >
                          <div className="space-y-2.5">
                            {/* Source Attribution Header */}
                            <div className="flex items-center justify-between gap-2 text-[12px]">
                              <div className="flex items-center gap-1.5 min-w-0 max-w-[78%]">
                                <span
                                  className="px-1.5 py-0.5 rounded text-[10.5px] shrink-0"
                                  style={{ background: "rgba(240,242,246,0.08)", color: "var(--text-primary)" }}
                                >
                                  {domainTagLabel(item.domain)}
                                </span>
                                <span
                                  className="px-2 py-0.5 rounded-md border truncate"
                                  style={{
                                    background: "var(--bg-surface-inset)",
                                    borderColor: "var(--border-subtle)",
                                    color: "var(--text-secondary)",
                                  }}
                                >
                                  {sourceBadgeText(item)}
                                </span>
                              </div>
                              <span className="text-[11.5px] technical shrink-0" style={{ color: "var(--text-dim)" }}>
                                {time}
                              </span>
                            </div>

                            {/* Translated Chinese Headline */}
                            <h3 className="fl-feed-title">
                              <Link href={detailHref} onClick={(e) => e.stopPropagation()}>
                                {displayTitle(item)}
                              </Link>
                            </h3>

                            {/* Translated Chinese Summary */}
                            <p className="fl-feed-summary line-clamp-3">
                              {displaySummary(item)}
                            </p>
                          </div>

                          {/* Card Footer: Direct Source + Future Direction CTA */}
                          <div
                            className="pt-3 border-t flex items-center justify-between gap-2 text-xs"
                            style={{ borderColor: "var(--border-subtle)" }}
                          >
                            <div className="flex items-center gap-2 min-w-0">
                              <span
                                className="inline-flex items-center gap-1 text-[11.5px]"
                                style={{ color: hasEvent ? "var(--tone-pos)" : "var(--text-dim)" }}
                              >
                                {hasEvent ? "● 已有走向" : "○ 未分析"}
                              </span>
                              {outUrl && (
                                <a
                                  href={outUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  onClick={(e) => e.stopPropagation()}
                                  className="text-[11.5px] hover:underline"
                                  style={{ color: "var(--text-dim)" }}
                                >
                                  原文 ↗
                                </a>
                              )}
                            </div>

                            <div className="flex items-center gap-1.5 shrink-0">
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  toggleFusionItem(item);
                                }}
                                className="px-2 py-1 rounded-lg text-[11px] border transition"
                                style={{
                                  background: inFusion ? "var(--tone-beacon-bg)" : "transparent",
                                  borderColor: inFusion ? "rgba(217,199,158,0.45)" : "var(--border-subtle)",
                                  color: inFusion ? "var(--tone-beacon)" : "var(--text-dim)",
                                }}
                                title="选 2~4 条新闻合流到同一张 3D 走向图里交叉推演"
                              >
                                {inFusion ? "✓ 已选合流" : "+ 合流"}
                              </button>
                              <Link
                                href={predictHref}
                                onClick={(e) => e.stopPropagation()}
                                className="fl-feed-cta px-2.5 py-1 rounded-lg text-[11.5px] font-medium border shrink-0"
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
          {tab !== "curated" && tab !== "dossier" && total > limit && (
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

        {/* RIGHT STICKY CONSOLE */}
        <aside
          aria-label="全部动态控制台"
          className="xl:col-span-4 xl:sticky xl:top-7 space-y-5 order-1 xl:order-2"
        >
          <div
            className="rounded-2xl border p-5 space-y-4"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <div>
              <div className="flex items-center justify-between gap-2">
                <h1 className="text-[20px] font-semibold tracking-tight" style={{ color: "var(--text-bright)" }}>
                  {tab === "curated"
                    ? curatedIsToday || !curatedSelectedDate
                      ? "今日精选"
                      : `${formatShortDay(curatedSelectedDate)} 精选`
                    : "全部动态"}
                </h1>
                <span className="text-xs technical" style={{ color: "var(--text-dim)" }}>
                  {tab === "curated" ? `当日精选 ${visibleCurated.length} 条 · ${dossierTotal} 件大事` : `${total} 条 · ${dossierTotal} 件大事`}
                </span>
              </div>
              <p className="text-[12.5px] mt-1 leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                {tab === "curated"
                  ? "仅精选当天最值得关注的全球一手大事件，自动过滤琐碎教程与重复报道，可按天翻看往日精选"
                  : "直采海外一手官网与外媒并译为中文，每条都标明原始出处，点开即可看导读或后续走向"}
              </p>
            </div>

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

            {/* Quick Action Buttons: Sync / Batch Translate to Chinese / Auto Analyze */}
            <div className="grid grid-cols-3 gap-2">
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={handleSyncFeeds}
                className="px-2 py-2 rounded-xl text-xs border transition hover:border-white/25 text-center"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
              >
                {busyAction === "sync" ? "刷新中…" : "↻ 刷新一手"}
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={handleTranslateBatch}
                className="px-2 py-2 rounded-xl text-xs border transition hover:border-white/25 text-center"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
                title="一键把未翻译的海外英文官网新闻批量译为中文并永久缓存"
              >
                {busyAction === "translate" ? "翻译中…" : "文 译为中文"}
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={handleBatchAutoAnalyze}
                className="px-2 py-2 rounded-xl text-xs border transition hover:border-white/30 text-center font-medium"
                style={{ background: "rgba(240,242,246,0.09)", borderColor: "var(--border-default)", color: "var(--text-bright)" }}
              >
                {busyAction === "analyze" ? "分析中…" : "✦ 批推 3 条"}
              </button>
            </div>

            <div className="space-y-2 pt-1 text-xs" style={{ color: "var(--text-secondary)" }}>
              <label className="flex items-center justify-between cursor-pointer">
                <span>优先直采一手官网与外媒（不看二手聚合）</span>
                <input
                  type="checkbox"
                  checked={directOnly}
                  onChange={(e) => {
                    setDirectOnly(e.target.checked);
                    setOffset(0);
                  }}
                  className="accent-zinc-300"
                />
              </label>
              <label className="flex items-center justify-between cursor-pointer">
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
              {autoStatus && (
                <div
                  className="flex items-center justify-between pt-2 mt-1 border-t text-[11.5px]"
                  style={{ borderColor: "var(--border-subtle)" }}
                >
                  <span className="flex items-center gap-1.5" style={{ color: "var(--text-dim)" }}>
                    <span
                      className="w-1.5 h-1.5 rounded-full inline-block"
                      style={{ background: autoStatus.enabled ? "var(--tone-pos)" : "var(--text-dim)" }}
                    />
                    {autoStatus.enabled
                      ? `后台每 ${autoStatus.configured_interval_minutes} 分钟自动抓新译文`
                      : "后台定时自动更新已暂停"}
                  </span>
                  <button
                    type="button"
                    onClick={handleToggleAutoSync}
                    className="underline opacity-80 hover:opacity-100"
                    style={{ color: "var(--text-secondary)" }}
                  >
                    {autoStatus.enabled ? "暂停" : "开启"}
                  </button>
                </div>
              )}
            </div>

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

          {/* Personal Watchlist Radar */}
          <section
            aria-label="我的关注雷达"
            className="rounded-2xl border p-4 space-y-3"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <div className="flex items-center justify-between">
              <h2 className="text-[13px] font-medium" style={{ color: "var(--text-bright)" }}>
                ★ 我的关注雷达
              </h2>
              <button
                type="button"
                onClick={() => setWatchOnly((v) => !v)}
                className="text-[11.5px] transition"
                style={{ color: watchOnly ? "var(--tone-beacon)" : "var(--text-secondary)" }}
              >
                {watchOnly ? "显示全部" : "只看关注 →"}
              </button>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {watchlist.map((term) => {
                const active = queryText.toLowerCase() === term.toLowerCase();
                return (
                  <span
                    key={term}
                    className="inline-flex items-center gap-1 pl-2.5 pr-1.5 py-1 rounded-lg text-xs border"
                    style={{
                      background: active ? "var(--tone-beacon-bg)" : "var(--bg-surface-inset)",
                      borderColor: active ? "rgba(217,199,158,0.42)" : "var(--border-subtle)",
                      color: active ? "var(--tone-beacon)" : "var(--text-primary)",
                    }}
                  >
                    <button type="button" onClick={() => applyQuickQuery(term)}>
                      {term}
                    </button>
                    <button
                      type="button"
                      aria-label={`移除关注 ${term}`}
                      onClick={() => setWatchlist(saveWatchlist(watchlist.filter((t) => t !== term)))}
                      className="opacity-50 hover:opacity-100 text-[10px] px-0.5"
                    >
                      ✕
                    </button>
                  </span>
                );
              })}
            </div>
            <form onSubmit={handleAddWatchTerm} className="flex gap-1.5">
              <input
                type="text"
                value={watchInput}
                onChange={(e) => setWatchInput(e.target.value)}
                placeholder="添加关心的公司或主题（如 芯片）"
                className="flex-1 min-w-0 px-2.5 py-1.5 rounded-lg text-xs border"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-bright)" }}
              />
              <button
                type="submit"
                className="px-2.5 py-1.5 rounded-lg text-xs border shrink-0 transition hover:border-white/25"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-default)", color: "var(--text-primary)" }}
              >
                + 关注
              </button>
            </form>
          </section>

          {/* Multi-Source Hot Events */}
          {dossiers.length > 0 && (
            <section
              aria-label="近期热议大事"
              className="rounded-2xl border overflow-hidden"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
            >
              <div className="flex items-center justify-between px-4 py-3.5 border-b" style={{ borderColor: "var(--border-subtle)" }}>
                <h2 className="text-[13px] font-medium" style={{ color: "var(--text-bright)" }}>
                  多方都在报的大事
                </h2>
                <Link href="/predict" className="text-xs opacity-75 hover:opacity-100" style={{ color: "var(--text-primary)" }}>
                  看走向图 →
                </Link>
              </div>
              <div className="divide-y" style={{ borderColor: "var(--border-subtle)" }}>
                {dossiers.slice(0, 6).map((d, idx) => {
                  const targetHref = d.latest_analysis_event_id
                    ? `/predict?eventId=${encodeURIComponent(d.latest_analysis_event_id)}`
                    : `/predict?dossierId=${encodeURIComponent(d.id)}`;
                  return (
                    <Link key={d.id} href={targetHref} className="fl-hot-row block px-4 py-3 space-y-1">
                      <div className="flex items-start gap-2.5">
                        <span className="w-4 text-xs technical shrink-0 pt-0.5" style={{ color: idx < 3 ? "var(--text-bright)" : "var(--text-dim)" }}>
                          {idx + 1}
                        </span>
                        <span className="fl-hot-title text-[13.5px] leading-snug line-clamp-2 transition" style={{ color: "var(--text-primary)" }}>
                          {d.title}
                        </span>
                      </div>
                      <div className="flex items-center justify-between pl-6 text-[11.5px] technical">
                        <span style={{ color: "var(--text-dim)" }}>{d.source_count} 家报道</span>
                        <span style={{ color: d.has_analysis ? "var(--tone-pos)" : "var(--text-secondary)" }}>
                          {d.has_analysis ? "看走向 →" : "去分析 →"}
                        </span>
                      </div>
                    </Link>
                  );
                })}
              </div>
            </section>
          )}

          {/* Frequent Companies & Technologies */}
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

      {/* Floating Multi-News 3D Convergence Synthesis Tray */}
      {fusionItems.length > 0 && (
        <div
          aria-label="多条新闻合流推演托盘"
          className="fixed bottom-5 left-1/2 -translate-x-1/2 z-40 w-[min(94vw,760px)] rounded-2xl border p-4 shadow-2xl backdrop-blur-xl space-y-3"
          style={{ background: "rgba(20,21,25,0.94)", borderColor: "rgba(217,199,158,0.38)" }}
        >
          <div className="flex items-center justify-between gap-3">
            <div className="text-xs font-medium flex items-center gap-2" style={{ color: "var(--text-bright)" }}>
              <span style={{ color: "var(--tone-beacon)" }}>✦ 多条新闻合流 3D 推演</span>
              <span className="technical" style={{ color: "var(--text-dim)" }}>
                已选 {fusionItems.length} / 4 条（至少 2 条即可启动）
              </span>
            </div>
            <button
              type="button"
              onClick={() => setFusionItems([])}
              className="text-xs opacity-65 hover:opacity-100"
              style={{ color: "var(--text-secondary)" }}
            >
              清空
            </button>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {fusionItems.map((item) => (
              <span
                key={item.id}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-xs max-w-[260px]"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-primary)" }}
              >
                <span className="truncate">{item.title}</span>
                <button
                  type="button"
                  onClick={() => setFusionItems((prev) => prev.filter((x) => x.id !== item.id))}
                  className="opacity-60 hover:opacity-100 shrink-0"
                >
                  ✕
                </button>
              </span>
            ))}
          </div>

          <div className="flex flex-col sm:flex-row gap-2">
            <input
              type="text"
              value={fusionQuestion}
              onChange={(e) => setFusionQuestion(e.target.value)}
              placeholder="可选：想重点看这几件事碰在一起对什么的影响？（如：对算力厂商或开发者的冲击）"
              className="flex-1 px-3 py-2 rounded-xl border text-xs"
              style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-bright)" }}
            />
            <button
              type="button"
              disabled={fusionBusy || fusionItems.length < 2}
              onClick={handleRunFusion}
              className="px-4 py-2 rounded-xl text-xs font-semibold shrink-0 transition disabled:opacity-45"
              style={{ background: "var(--text-bright)", color: "#111214" }}
            >
              {fusionBusy ? "合流推演中…" : `✦ 启动合流推演 (${fusionItems.length})`}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
