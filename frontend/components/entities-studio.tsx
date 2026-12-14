"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { errorMessage } from "@/lib/api";
import { v2Api, type EntityListItem, type EntityTimelineResponse } from "@/lib/v2-api";
import { DEFAULT_WATCHLIST, loadWatchlist, subscribeWatchlist, toggleWatchTerm } from "@/lib/watchlist";

export default function EntitiesStudio() {
  const [query, setQuery] = useState("");
  const [entities, setEntities] = useState<EntityListItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [timeline, setTimeline] = useState<EntityTimelineResponse | null>(null);
  const [watchlist, setWatchlist] = useState<string[]>(DEFAULT_WATCHLIST);
  const [loadingList, setLoadingList] = useState(true);
  const [loadingTimeline, setLoadingTimeline] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setWatchlist(loadWatchlist());
    return subscribeWatchlist(setWatchlist);
  }, []);

  const isWatched = (name: string) => watchlist.some((w) => w.toLowerCase() === name.toLowerCase());

  const sortedEntities = useMemo(() => {
    return [...entities].sort((a, b) => {
      const aw = watchlist.some((w) => w.toLowerCase() === a.name.toLowerCase()) ? 0 : 1;
      const bw = watchlist.some((w) => w.toLowerCase() === b.name.toLowerCase()) ? 0 : 1;
      return aw - bw;
    });
  }, [entities, watchlist]);

  useEffect(() => {
    const controller = new AbortController();
    setLoadingList(true);
    v2Api
      .entities({ q: query.trim() || undefined, limit: 120 }, controller.signal)
      .then((res) => {
        setEntities(res.items);
        if (!selectedId && res.items.length > 0) {
          setSelectedId(res.items[0].id);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingList(false);
      });
    return () => controller.abort();
  }, [query, selectedId]);

  useEffect(() => {
    if (!selectedId) return;
    const controller = new AbortController();
    setLoadingTimeline(true);
    v2Api
      .entityTimeline(selectedId, controller.signal)
      .then(setTimeline)
      .catch((err) => {
        if (!controller.signal.aborted) setError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingTimeline(false);
      });
    return () => controller.abort();
  }, [selectedId]);

  return (
    <div className="max-w-5xl mx-auto px-5 sm:px-8 pt-7 pb-20 space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[22px] font-semibold tracking-tight" style={{ color: "var(--text-bright)" }}>
            公司过往动态
          </h1>
          <p className="text-xs mt-1" style={{ color: "var(--text-secondary)" }}>
            按时间线回顾每家公司、产品和技术以前干过的事，点开任意一条看它的后续走向
          </p>
        </div>
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="搜公司、产品或技术…"
          aria-label="搜公司或技术"
          className="px-3.5 py-1.5 rounded-full text-xs w-60"
        />
      </header>

      {error && <div className="error-banner">{error}</div>}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        {/* Left Entity Index */}
        <section
          aria-label="主体索引"
          className="lg:col-span-4 rounded-2xl border overflow-hidden self-start"
          style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        >
          <div className="px-4 py-3 border-b text-xs font-medium" style={{ borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}>
            全部公司与技术（{entities.length}）
          </div>
          {loadingList ? (
            <div className="p-6 text-xs" style={{ color: "var(--text-dim)" }}>载入主体库…</div>
          ) : entities.length === 0 ? (
            <div className="p-6 text-xs" style={{ color: "var(--text-dim)" }}>暂无匹配主体</div>
          ) : (
            <div className="max-h-[68vh] overflow-y-auto divide-y" style={{ borderColor: "var(--border-subtle)" }}>
              {sortedEntities.map((ent) => {
                const active = ent.id === selectedId;
                const starred = isWatched(ent.name);
                return (
                  <button
                    key={ent.id}
                    type="button"
                    onClick={() => setSelectedId(ent.id)}
                    className="w-full text-left px-4 py-3 transition flex items-center justify-between gap-3"
                    style={{ background: active ? "rgba(240,242,246,0.08)" : "transparent" }}
                  >
                    <div className="min-w-0">
                      <div className="text-[13.5px] font-medium truncate flex items-center gap-1.5" style={{ color: active ? "var(--text-bright)" : "var(--text-primary)" }}>
                        {starred && <span style={{ color: "var(--tone-beacon)" }}>★</span>}
                        <span className="truncate">{ent.name}</span>
                      </div>
                      <div className="text-[11px] mt-0.5" style={{ color: "var(--text-dim)" }}>
                        {ent.entity_type} · {ent.domain}
                      </div>
                    </div>
                    <div className="text-[11px] technical shrink-0 text-right" style={{ color: "var(--text-secondary)" }}>
                      <div>{ent.event_count} 条动态</div>
                      <div style={{ color: "var(--text-dim)" }}>{ent.impact_count} 条影响</div>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </section>

        {/* Right Entity Chronological Timeline */}
        <section className="lg:col-span-8 space-y-4">
          {loadingTimeline ? (
            <div className="rounded-2xl border p-8 text-xs" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-dim)" }}>
              正在回溯该主体的历史事件链…
            </div>
          ) : !timeline ? (
            <div className="rounded-2xl border p-8 text-xs" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-dim)" }}>
              请选择左侧任意主体查看完整时间轴
            </div>
          ) : (
            <>
              {/* Entity Header Summary */}
              <div className="rounded-2xl border p-5 space-y-3" style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-lg font-semibold" style={{ color: "var(--text-bright)" }}>
                      {timeline.entity.name}
                    </h2>
                    <div className="text-xs mt-0.5 technical" style={{ color: "var(--text-secondary)" }}>
                      {timeline.entity.event_count} 条过往动态 · {timeline.entity.impact_count} 条相关影响 · {timeline.related_entities.length} 个常一起出现的对象
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => setWatchlist(toggleWatchTerm(timeline.entity.name))}
                    className="px-3 py-1.5 rounded-lg text-xs border transition"
                    style={{
                      background: isWatched(timeline.entity.name) ? "var(--tone-beacon-bg)" : "var(--bg-surface-inset)",
                      borderColor: isWatched(timeline.entity.name) ? "rgba(217,199,158,0.4)" : "var(--border-subtle)",
                      color: isWatched(timeline.entity.name) ? "var(--tone-beacon)" : "var(--text-primary)",
                    }}
                  >
                    {isWatched(timeline.entity.name) ? "★ 已加入关注雷达" : "☆ 加入关注雷达"}
                  </button>
                </div>
                {timeline.related_entities.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5 pt-2 border-t" style={{ borderColor: "var(--border-subtle)" }}>
                    <span className="text-[11px] mr-1" style={{ color: "var(--text-dim)" }}>高频关联：</span>
                    {timeline.related_entities.slice(0, 10).map((rel) => (
                      <button
                        key={rel.id}
                        type="button"
                        onClick={() => setSelectedId(rel.id)}
                        className="px-2 py-0.5 rounded-full text-[11px] border hover:border-white/30 transition"
                        style={{ borderColor: "var(--border-subtle)", color: "var(--text-primary)", background: "var(--bg-surface-inset)" }}
                      >
                        {rel.name} ({rel.co_occurrences})
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* Timeline Entries */}
              <div className="fl-timeline-group space-y-3">
                {timeline.timeline.map((row) => {
                  const isRawNews = row.event_id.startsWith("news:");
                  const newsId = (row as { news_id?: string | null }).news_id || (isRawNews ? row.event_id.slice(5) : null);
                  const href = isRawNews && newsId
                    ? `/news/${encodeURIComponent(newsId)}`
                    : `/predict?eventId=${encodeURIComponent(row.event_id)}`;
                  return (
                  <article key={row.event_id} className="fl-feed-row">
                    <div className="pt-4 text-right text-[11px] technical" style={{ color: "var(--text-dim)" }}>
                      {(row.date || row.published_at) ? (row.date || row.published_at || "").slice(5, 10) : "--"}
                    </div>
                    <div className="relative flex justify-center">
                      <div className="absolute top-0 bottom-0 w-px" style={{ background: "var(--border-subtle)" }} />
                      <div className="fl-feed-dot relative mt-[19px] z-10" />
                    </div>
                    <div className="fl-feed-card space-y-2.5">
                      <div className="flex items-start justify-between gap-3">
                        <div className="space-y-1 min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5 text-[10.5px]">
                            <span
                              className="px-1.5 py-0.5 rounded"
                              style={{
                                background: isRawNews ? "rgba(120,178,225,0.12)" : "rgba(217,199,158,0.14)",
                                color: isRawNews ? "#8bc4f0" : "var(--tone-beacon)",
                              }}
                            >
                              {isRawNews ? "📰 实时新闻" : "🧠 已做 3D 推演"}
                            </span>
                            {row.source_name && (
                              <span style={{ color: "var(--text-dim)" }}>来自 {row.source_name}</span>
                            )}
                          </div>
                          <h3 className="fl-feed-title">
                            <Link href={href}>{row.title}</Link>
                          </h3>
                        </div>
                        <Link
                          href={href}
                          className="fl-feed-cta px-2.5 py-1 rounded-md text-[11px] border shrink-0"
                          style={{ borderColor: "var(--border-default)", color: "var(--text-primary)" }}
                        >
                          {isRawNews ? "看详情 →" : "看走向 →"}
                        </Link>
                      </div>
                      <p className="fl-feed-summary line-clamp-2">{row.summary}</p>
                      {row.impacts_on_entity.length > 0 && (
                        <div className="space-y-1.5 pt-2 border-t" style={{ borderColor: "var(--border-subtle)" }}>
                          {row.impacts_on_entity.map((imp, idx) => (
                            <div
                              key={imp.id || imp.impact_id || `${row.event_id}-imp-${idx}`}
                              className="text-xs px-3 py-2 rounded-lg"
                              style={{ background: "var(--bg-surface-inset)" }}
                            >
                              <span
                                className="mr-2 font-medium"
                                style={{
                                  color:
                                    imp.direction === "positive"
                                      ? "var(--tone-pos)"
                                      : imp.direction === "negative"
                                        ? "var(--tone-neg)"
                                        : "var(--text-primary)",
                                }}
                              >
                                [{imp.direction === "positive" ? "利好" : imp.direction === "negative" ? "有压力" : "有好有坏"}]
                              </span>
                              <span style={{ color: "var(--text-primary)" }}>{imp.description}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </article>
                  );
                })}
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
