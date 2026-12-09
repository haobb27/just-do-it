"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, errorMessage } from "@/lib/api";
import { safeUrl } from "@/lib/format";
import type { NewsOut } from "@/lib/types";
import { v2Api } from "@/lib/v2-api";

interface RelatedRow {
  news_id: string;
  title: string;
  source: string;
  published_at: string | null;
}

function formatDateTimeAndAgo(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const utcMs = d.getTime() + d.getTimezoneOffset() * 60_000;
  const bj = new Date(utcMs + 8 * 3600_000);
  const yyyy = bj.getFullYear();
  const mm = String(bj.getMonth() + 1).padStart(2, "0");
  const dd = String(bj.getDate()).padStart(2, "0");
  const hh = String(bj.getHours()).padStart(2, "0");
  const mi = String(bj.getMinutes()).padStart(2, "0");
  const diffHours = Math.max(0, Math.floor((Date.now() - d.getTime()) / 3600_000));
  const ago =
    diffHours < 1
      ? "刚刚"
      : diffHours < 24
        ? `${diffHours} 小时前`
        : `${Math.floor(diffHours / 24)} 天前`;
  return `${yyyy}-${mm}-${dd} ${hh}:${mi} · ${ago}`;
}

function shortAgo(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const diffHours = Math.max(0, Math.floor((Date.now() - d.getTime()) / 3600_000));
  if (diffHours < 1) return "刚刚";
  if (diffHours < 24) return `${diffHours} 小时前`;
  return `${Math.floor(diffHours / 24)} 天前`;
}

function urlHost(raw: string | null | undefined): string {
  if (!raw) return "";
  try {
    return new URL(raw).hostname.replace(/^www\./, "");
  } catch {
    return "";
  }
}

export default function NewsArticleDetail({ id }: { id: string }) {
  const router = useRouter();
  const [news, setNews] = useState<NewsOut | null>(null);
  const [excerpts, setExcerpts] = useState<Array<{ original: string; zh: string | null }>>([]);
  const [related, setRelated] = useState<RelatedRow[]>([]);
  const [dossierId, setDossierId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    v2Api
      .newsReading(id, controller.signal)
      .then(async (data) => {
        setNews(data.news);
        setExcerpts(data.excerpts || []);

        const firstDossier = data.event_dossiers?.dossiers?.[0];
        if (firstDossier) {
          setDossierId(firstDossier.id);
          try {
            const detail = await v2Api.dossierDetail(firstDossier.id, controller.signal);
            setRelated(
              detail.sources
                .filter((s) => s.news_id !== id)
                .map((s) => ({
                  news_id: s.news_id,
                  title: s.title,
                  source: s.source,
                  published_at: s.published_at || s.fetched_at,
                })),
            );
            return;
          } catch {
            // Fall through to same-source recent items
          }
        }

        // Fallback: load recent related items from same source/domain so the bottom section stays rich
        try {
          const sameSource = await api.news(
            { data_mode: "live", scope: "all", signal: "high", source_id: data.news.source_id, limit: 8, offset: 0 },
            controller.signal,
          );
          setRelated(
            sameSource.items
              .filter((item) => item.id !== id)
              .slice(0, 6)
              .map((item) => ({
                news_id: item.id,
                title: item.translation?.title_zh || item.title,
                source: item.source_name,
                published_at: item.published_at || item.fetched_at,
              })),
          );
        } catch {
          // Ignore optional related fetch errors
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });

    return () => controller.abort();
  }, [id]);

  if (loading) {
    return (
      <div className="max-w-3xl mx-auto px-6 py-12 space-y-4">
        <div className="h-5 w-24 rounded animate-pulse" style={{ background: "var(--bg-surface)" }} />
        <div className="h-10 w-3/4 rounded animate-pulse" style={{ background: "var(--bg-surface)" }} />
        <div className="h-32 rounded-xl animate-pulse" style={{ background: "var(--bg-surface)" }} />
      </div>
    );
  }

  if (error || !news) {
    return (
      <div className="max-w-3xl mx-auto px-6 py-12 space-y-4">
        <button
          type="button"
          onClick={() => router.back()}
          className="text-sm opacity-75 hover:opacity-100"
          style={{ color: "var(--text-secondary)" }}
        >
          ← 返回
        </button>
        <div className="error-banner">{error || "没有找到这条消息。"}</div>
      </div>
    );
  }

  const title = news.translation?.title_zh || news.title;
  const summary = news.translation?.summary_zh || news.summary;
  const primaryUrl = safeUrl(news.official_url || news.url);
  const host = urlHost(news.official_url || news.url);
  const predictHref = news.event_id
    ? `/predict?eventId=${encodeURIComponent(news.event_id)}`
    : dossierId
      ? `/predict?dossierId=${encodeURIComponent(dossierId)}`
      : `/predict?newsId=${encodeURIComponent(news.id)}`;

  return (
    <article className="max-w-3xl mx-auto px-6 sm:px-10 pt-8 pb-24 space-y-8">
      {/* Top Back Button */}
      <div>
        <button
          type="button"
          onClick={() => router.back()}
          className="inline-flex items-center gap-1.5 text-sm transition opacity-75 hover:opacity-100"
          style={{ color: "var(--text-secondary)" }}
        >
          ← 返回
        </button>
      </div>

      {/* Meta Line + Large Crisp Headline */}
      <header className="space-y-3.5">
        <div className="text-[13px] flex flex-wrap items-center gap-2" style={{ color: "var(--text-secondary)" }}>
          <span className="font-medium" style={{ color: "var(--text-primary)" }}>{news.source_name}</span>
          <span>·</span>
          <span className="technical">{formatDateTimeAndAgo(news.published_at || news.fetched_at)}</span>
        </div>

        <h1 className="text-[26px] sm:text-[30px] font-bold tracking-tight leading-[1.35]" style={{ color: "var(--text-bright)" }}>
          {title}
        </h1>
      </header>

      {/* Brief / AI Summary Section (Matching the clean reading screenshot) */}
      <section className="space-y-3">
        <div className="text-xs font-semibold tracking-wide" style={{ color: "var(--tone-pos)" }}>
          简要导读
        </div>
        <p className="text-[16px] sm:text-[17px] leading-[1.9]" style={{ color: "var(--text-primary)" }}>
          {summary || "这条消息暂未附带文字简介，可以点击下方原文链接阅读完整内容，或直接进入未来走向图查看后续影响。"}
        </p>

        {/* Optional saved official page excerpt */}
        {excerpts.length > 0 && (
          <div
            className="mt-4 p-4 rounded-xl border space-y-2"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <div className="text-xs font-medium" style={{ color: "var(--text-secondary)" }}>
              原文要点摘录
            </div>
            {excerpts.slice(0, 4).map((ex, idx) => (
              <p key={idx} className="text-[14px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                {ex.zh || ex.original}
              </p>
            ))}
          </div>
        )}
      </section>

      {/* Source Attribution + Original Link + Optional Jump to 3D Future Graph */}
      <section className="flex flex-wrap items-center justify-between gap-4 pt-2">
        <div className="text-[13.5px] flex flex-wrap items-center gap-2" style={{ color: "var(--text-secondary)" }}>
          <span>
            来源：{news.source_name}
            {host ? ` · ${host}` : ""}
          </span>
          {primaryUrl && (
            <a
              href={primaryUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="px-2.5 py-1 rounded-lg border text-xs transition hover:border-white/30"
              style={{ borderColor: "var(--border-default)", color: "var(--text-bright)", background: "var(--bg-surface)" }}
            >
              阅读原文 ↗
            </a>
          )}
        </div>

        <Link
          href={predictHref}
          className="px-4 py-2 rounded-xl text-[13px] font-medium transition hover:opacity-90"
          style={{ background: "var(--text-bright)", color: "#111214" }}
        >
          {news.event_id ? "查看 3D 未来走向 →" : "去看看后续影响 →"}
        </Link>
      </section>

      {/* Related Follow-up Stories Section (Matching "事件后续 · N" in screenshot) */}
      {related.length > 0 && (
        <section className="pt-8 border-t space-y-4" style={{ borderColor: "var(--border-subtle)" }}>
          <div className="flex items-center justify-between">
            <h2 className="text-[14px] font-semibold" style={{ color: "var(--text-bright)" }}>
              相关后续 <span className="font-normal ml-1 technical" style={{ color: "var(--text-dim)" }}>· {related.length}</span>
            </h2>
            <Link
              href={predictHref}
              className="text-xs transition hover:opacity-100 opacity-85"
              style={{ color: "var(--tone-pos)" }}
            >
              查看完整走向 &gt;
            </Link>
          </div>

          <div className="divide-y" style={{ borderColor: "var(--border-subtle)" }}>
            {related.map((row) => (
              <Link
                key={row.news_id}
                href={`/news/${encodeURIComponent(row.news_id)}`}
                className="fl-hot-row flex items-baseline justify-between gap-4 py-3.5 px-2 -mx-2 rounded-lg"
              >
                <span className="fl-hot-title text-[14.5px] leading-snug transition" style={{ color: "var(--text-primary)" }}>
                  {row.title}
                </span>
                <span className="text-xs shrink-0 technical" style={{ color: "var(--text-dim)" }}>
                  {row.source}
                  {row.published_at ? ` · ${shortAgo(row.published_at)}` : ""}
                </span>
              </Link>
            ))}
          </div>
        </section>
      )}
    </article>
  );
}
