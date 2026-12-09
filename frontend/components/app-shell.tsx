"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { EMPTY_BYOK, loadByokConfig, subscribeByokChange, type ByokConfig } from "@/lib/byok";
import { clearTeamKey, loadTeamKey, subscribeTeamAuth } from "@/lib/team-auth";
import { v2Api, type FeedHighlightItem } from "@/lib/v2-api";
import { DEFAULT_WATCHLIST, loadWatchlist, subscribeWatchlist } from "@/lib/watchlist";
import ByokModal from "./byok-modal";

const CHANNEL_LINKS = [
  { key: "global", href: "/", label: "今日全球精选", icon: "✦", countKey: "all" },
  { key: "ai", href: "/?channel=ai", label: "AI 与前沿科技", icon: "◈", countKey: "ai" },
  { key: "macro", href: "/?channel=macro", label: "宏观与金融", icon: "▤", countKey: "macro" },
  { key: "geopolitics", href: "/?channel=geopolitics", label: "国际与政策", icon: "◎", countKey: "geopolitics" },
  { key: "energy_climate", href: "/?channel=energy_climate", label: "能源与气候", icon: "⚡", countKey: "energy_climate" },
  { key: "all", href: "/?tab=all", label: "全部动态流", icon: "≡", countKey: null },
] as const;

const TOOL_LINKS = [
  { href: "/quant", matchPath: "/quant", label: "量化信号与回测", icon: "⚡" },
  { href: "/?tab=dossier", matchTab: "dossier", label: "多方热议大事", icon: "❖" },
  { href: "/entities", matchPath: "/entities", label: "公司与机构过往", icon: "◷" },
  { href: "/forecasts", matchPath: "/forecasts", label: "预测与验证记录", icon: "✓" },
] as const;

export default function AppShell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [byokOpen, setByokOpen] = useState(false);
  const [byok, setByok] = useState<ByokConfig>(EMPTY_BYOK);
  const [teamUnlocked, setTeamUnlocked] = useState(false);
  const [watchlist, setWatchlist] = useState<string[]>(DEFAULT_WATCHLIST);
  const [activeKey, setActiveKey] = useState<string>("global");
  const [syncing, setSyncing] = useState(false);
  const [autoEnabled, setAutoEnabled] = useState(true);
  const [recentGraphs, setRecentGraphs] = useState<FeedHighlightItem[]>([]);
  const [channelCounts, setChannelCounts] = useState<Record<string, number>>({});
  const [stats, setStats] = useState<{ dossiers: number; forecasts: number; awaiting: number }>({
    dossiers: 0,
    forecasts: 0,
    awaiting: 0,
  });

  useEffect(() => {
    setByok(loadByokConfig());
    return subscribeByokChange(setByok);
  }, []);

  useEffect(() => {
    setTeamUnlocked(Boolean(loadTeamKey()));
    return subscribeTeamAuth(setTeamUnlocked);
  }, []);

  useEffect(() => {
    setWatchlist(loadWatchlist());
    return subscribeWatchlist(setWatchlist);
  }, []);

  // Track active query-based channel/tab highlight on `/` without needing useSearchParams in root layout
  useEffect(() => {
    const syncActive = () => {
      if (pathname !== "/") {
        setActiveKey("");
        return;
      }
      const sp = new URLSearchParams(window.location.search);
      const tab = sp.get("tab");
      const ch = sp.get("channel");
      if (tab === "dossier") setActiveKey("dossier");
      else if (tab === "all") setActiveKey("all");
      else if (ch) setActiveKey(ch);
      else setActiveKey("global");
    };
    syncActive();
    window.addEventListener("popstate", syncActive);
    return () => window.removeEventListener("popstate", syncActive);
  }, [pathname]);

  // Hidden team shortcut: Alt + Shift + R jumps to /reviews
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.altKey && e.shiftKey && e.key.toLowerCase() === "r") {
        e.preventDefault();
        router.push("/reviews");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [router]);

  useEffect(() => {
    const controller = new AbortController();
    Promise.allSettled([
      v2Api.dossiers({ min_sources: 2, limit: 1 }, controller.signal),
      v2Api.forecastsOverview({}, controller.signal),
      v2Api.feedHighlights(3, controller.signal),
      v2Api.feedCurated({ domain: "all", limit: 4 }, controller.signal),
      v2Api.autoPipelineStatus(controller.signal),
    ]).then(([dRes, fRes, hRes, cRes, aRes]) => {
      setStats({
        dossiers: dRes.status === "fulfilled" ? dRes.value.total : 0,
        forecasts: fRes.status === "fulfilled" ? fRes.value.summary.total : 0,
        awaiting: fRes.status === "fulfilled" ? fRes.value.summary.awaiting_review : 0,
      });
      if (hRes.status === "fulfilled") setRecentGraphs(hRes.value.items.slice(0, 3));
      if (cRes.status === "fulfilled" && cRes.value.channel_counts) {
        setChannelCounts(cRes.value.channel_counts);
      }
      if (aRes.status === "fulfilled") setAutoEnabled(aRes.value.enabled);
    });
    return () => controller.abort();
  }, [pathname]);

  const handleQuickSync = async () => {
    if (syncing) return;
    setSyncing(true);
    try {
      await v2Api.runAutoPipelineNow();
      const cRes = await v2Api.feedCurated({ domain: "all", limit: 4 });
      if (cRes.channel_counts) setChannelCounts(cRes.channel_counts);
    } catch {
      // Non-blocking quick sync
    } finally {
      setSyncing(false);
    }
  };

  const isPredictActive = pathname.startsWith("/predict") || pathname.startsWith("/events/");

  return (
    <div className="fl-shell">
      <a className="skip-link" href="#main-content">跳转到主要内容</a>

      {/* Mobile Top Bar */}
      <div className="fl-mobile-bar">
        <button
          type="button"
          aria-label="打开侧边导航"
          onClick={() => setMobileOpen(true)}
          className="px-2.5 py-1 rounded-lg border text-xs"
          style={{ borderColor: "var(--border-default)", color: "var(--text-primary)" }}
        >
          ☰ 菜单
        </button>
        <Link href="/" className="font-semibold text-sm tracking-tight" style={{ color: "var(--text-bright)" }}>
          ◎ FutureLens
        </Link>
        <Link
          href="/predict"
          className="px-2.5 py-1 rounded-lg text-xs font-medium"
          style={{ background: "rgba(240,242,246,0.12)", color: "var(--text-bright)" }}
        >
          未来走向
        </Link>
      </div>

      {mobileOpen && (
        <div
          className="fixed inset-0 z-30 md:hidden"
          style={{ background: "rgba(0,0,0,0.65)" }}
          onClick={() => setMobileOpen(false)}
        />
      )}

      {/* Left Sidebar: Global Intelligence Command Rail */}
      <aside className={`fl-sidebar ${mobileOpen ? "is-open" : ""}`} aria-label="侧边导航">
        {/* Brand */}
        <div className="flex items-center justify-between px-2 pb-3.5 shrink-0">
          <Link
            href="/"
            onClick={() => {
              setActiveKey("global");
              setMobileOpen(false);
            }}
            className="flex items-center gap-2.5"
          >
            <span
              className="w-7 h-7 rounded-lg flex items-center justify-center text-xs font-semibold border"
              style={{
                background: "radial-gradient(circle at 30% 30%, #f0f2f6, #6b7280)",
                color: "#0d0e10",
                borderColor: "rgba(255,255,255,0.22)",
              }}
            >
              ◎
            </span>
            <div>
              <div className="text-[15px] font-semibold tracking-tight leading-none" style={{ color: "var(--text-bright)" }}>
                FutureLens
              </div>
              <div className="text-[11px] mt-1 leading-none" style={{ color: "var(--text-dim)" }}>
                全球动态 · 顺着消息看走向
              </div>
            </div>
          </Link>
          <button
            type="button"
            className="md:hidden text-xs px-2 py-1 rounded"
            style={{ color: "var(--text-dim)" }}
            onClick={() => setMobileOpen(false)}
          >
            ✕
          </button>
        </div>

        {/* Prominent 3D Future Direction Hero Card */}
        <Link
          href="/predict"
          onClick={() => setMobileOpen(false)}
          className={`fl-predict-hero mb-4 shrink-0 ${isPredictActive ? "is-active" : ""}`}
        >
          <svg viewBox="0 0 210 48" className="w-full h-10 mb-2 opacity-85" aria-hidden="true">
            <g stroke="rgba(220,224,232,0.28)" strokeWidth="1" fill="none">
              <path d="M 18 10 C 52 10, 68 24, 102 24" />
              <path d="M 14 24 C 52 24, 68 24, 102 24" />
              <path d="M 22 38 C 54 38, 68 24, 102 24" />
              <path d="M 102 24 C 136 24, 152 10, 190 9" stroke="rgba(155,191,179,0.52)" />
              <path d="M 102 24 C 138 24, 156 24, 194 24" stroke="rgba(240,242,246,0.45)" />
              <path d="M 102 24 C 136 24, 152 38, 188 40" stroke="rgba(201,155,142,0.48)" />
            </g>
            <circle cx="18" cy="10" r="2.8" fill="#9ea4b0" />
            <circle cx="14" cy="24" r="3.2" fill="#c4c8d0" />
            <circle cx="22" cy="38" r="2.6" fill="#7d828d" />
            <circle cx="102" cy="24" r="6" fill="#f0f2f6" />
            <circle cx="102" cy="24" r="9.5" fill="none" stroke="rgba(240,242,246,0.25)" />
            <circle cx="190" cy="9" r="3.2" fill="#9bbfb3" />
            <circle cx="194" cy="24" r="3" fill="#d9c79e" />
            <circle cx="188" cy="40" r="3" fill="#c99b8e" />
          </svg>

          <div className="flex items-center justify-between">
            <span className="text-[13.5px] font-semibold tracking-tight" style={{ color: "var(--text-bright)" }}>
              未来走向图
            </span>
            <span className="text-[10.5px] px-2 py-0.5 rounded" style={{ background: "rgba(255,255,255,0.08)", color: "var(--text-primary)" }}>
              进入画板 →
            </span>
          </div>
          <p className="text-[11.5px] mt-1 leading-relaxed" style={{ color: "var(--text-secondary)" }}>
            跨领域串联多方动态，直观展开后续变化。
          </p>
        </Link>

        {/* Scrollable Middle Functional Navigation Area */}
        <div className="flex-1 min-h-0 overflow-y-auto space-y-4 pr-0.5">
          {/* Section 1: Global Multi-Domain Channels */}
          <nav className="space-y-0.5" aria-label="全球频道">
            <div className="px-2.5 pb-1 text-[10.5px] font-medium tracking-wider uppercase" style={{ color: "var(--text-dim)" }}>
              全球频道
            </div>
            {CHANNEL_LINKS.map((item) => {
              const active = pathname === "/" && activeKey === item.key;
              const cnt = item.countKey ? channelCounts[item.countKey] : undefined;
              return (
                <Link
                  key={item.key}
                  href={item.href}
                  onClick={() => {
                    setActiveKey(item.key);
                    setMobileOpen(false);
                  }}
                  className={`fl-nav-item ${active ? "is-active" : ""}`}
                >
                  <span className="w-4 text-center text-xs opacity-80" aria-hidden="true">{item.icon}</span>
                  <span className="flex-1 truncate leading-tight">{item.label}</span>
                  {typeof cnt === "number" && cnt > 0 && (
                    <span
                      className="text-[10.5px] px-1.5 py-0.5 rounded technical"
                      style={{
                        background: active ? "rgba(240,242,246,0.12)" : "rgba(255,255,255,0.04)",
                        color: active ? "var(--text-bright)" : "var(--text-dim)",
                      }}
                    >
                      {cnt}
                    </span>
                  )}
                </Link>
              );
            })}
          </nav>

          {/* Section 2: Analysis & Tracking Tools */}
          <nav className="space-y-0.5" aria-label="分析工具">
            <div className="px-2.5 pb-1 text-[10.5px] font-medium tracking-wider uppercase" style={{ color: "var(--text-dim)" }}>
              追踪与档案
            </div>
            {TOOL_LINKS.map((item) => {
              const active =
                "matchPath" in item
                  ? pathname.startsWith(item.matchPath)
                  : pathname === "/" && activeKey === item.matchTab;
              const badge =
                "matchTab" in item && item.matchTab === "dossier"
                  ? stats.dossiers
                  : "matchPath" in item && item.matchPath === "/forecasts"
                    ? stats.forecasts
                    : 0;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  onClick={() => {
                    if ("matchTab" in item) setActiveKey(item.matchTab);
                    setMobileOpen(false);
                  }}
                  className={`fl-nav-item ${active ? "is-active" : ""}`}
                >
                  <span className="w-4 text-center text-xs opacity-80" aria-hidden="true">{item.icon}</span>
                  <span className="flex-1 truncate leading-tight">{item.label}</span>
                  {badge > 0 && (
                    <span
                      className="text-[10.5px] px-1.5 py-0.5 rounded technical"
                      style={{ background: "rgba(255,255,255,0.04)", color: "var(--text-dim)" }}
                    >
                      {badge}
                    </span>
                  )}
                </Link>
              );
            })}
          </nav>

          {/* Section 3: Recent Analyzed 3D Graphs (Quick Jump from Any Page) */}
          {recentGraphs.length > 0 && (
            <div className="space-y-1.5 px-1">
              <div className="px-1.5 text-[10.5px] font-medium tracking-wider uppercase" style={{ color: "var(--text-dim)" }}>
                最近推演的走向
              </div>
              <div className="space-y-1">
                {recentGraphs.map((g) => (
                  <Link
                    key={g.event_id}
                    href={`/predict?eventId=${encodeURIComponent(g.event_id)}`}
                    onClick={() => setMobileOpen(false)}
                    className="block px-2.5 py-2 rounded-lg border transition hover:border-white/20"
                    style={{ background: "rgba(255,255,255,0.02)", borderColor: "var(--border-subtle)" }}
                  >
                    <div className="text-[12px] leading-snug line-clamp-1" style={{ color: "var(--text-primary)" }}>
                      {g.title}
                    </div>
                    <div className="flex items-center justify-between mt-1 text-[10.5px] technical" style={{ color: "var(--text-dim)" }}>
                      <span className="truncate max-w-[130px]">{g.source_name}</span>
                      <span style={{ color: "var(--tone-pos)" }}>{g.impacts_preview.length} 条支线 →</span>
                    </div>
                  </Link>
                ))}
              </div>
            </div>
          )}

          {/* Section 4: Watchlist Quick Shortcuts */}
          {watchlist.length > 0 && (
            <div className="space-y-1.5 px-2">
              <div className="text-[10.5px] font-medium tracking-wider uppercase" style={{ color: "var(--text-dim)" }}>
                ★ 关注雷达快捷入口
              </div>
              <div className="flex flex-wrap gap-1">
                {watchlist.slice(0, 6).map((term) => (
                  <Link
                    key={term}
                    href={`/?tab=all&q=${encodeURIComponent(term)}`}
                    onClick={() => {
                      setActiveKey("all");
                      setMobileOpen(false);
                    }}
                    className="px-2 py-0.5 rounded-md border text-[11px] transition hover:border-white/25"
                    style={{
                      background: "var(--bg-surface)",
                      borderColor: "var(--border-subtle)",
                      color: "var(--text-secondary)",
                    }}
                  >
                    {term}
                  </Link>
                ))}
              </div>
            </div>
          )}

          {/* Only visible to unlocked team members in current session */}
          {teamUnlocked && (
            <div className="px-1">
              <div
                className="flex items-center justify-between px-3 py-2 rounded-lg text-xs border"
                style={{ borderColor: "var(--border-default)", background: "rgba(255,255,255,0.04)" }}
              >
                <Link href="/reviews" className="font-medium" style={{ color: "var(--text-bright)" }}>
                  🔒 团队审核后台
                </Link>
                <button
                  type="button"
                  onClick={() => clearTeamKey()}
                  className="text-[11px] opacity-65 hover:opacity-100"
                  style={{ color: "var(--text-secondary)" }}
                >
                  退出
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Bottom Live Status + AI Model Switcher + Team Admin Gate */}
        <div className="pt-3 mt-3 border-t space-y-2 shrink-0" style={{ borderColor: "var(--border-subtle)" }}>
          <div
            className="flex items-center justify-between px-2.5 py-1.5 rounded-lg text-[11px]"
            style={{ background: "rgba(255,255,255,0.025)", color: "var(--text-dim)" }}
          >
            <span className="flex items-center gap-1.5 truncate">
              <span
                className="w-1.5 h-1.5 rounded-full shrink-0"
                style={{ background: autoEnabled ? "var(--tone-pos)" : "#6e7482" }}
              />
              {syncing ? "正在拉取全球新动态…" : autoEnabled ? "全球一手源 · 自动更新中" : "自动更新已暂停"}
            </span>
            <button
              type="button"
              disabled={syncing}
              onClick={handleQuickSync}
              className="px-1.5 py-0.5 rounded hover:bg-white/10 transition shrink-0"
              style={{ color: "var(--text-secondary)" }}
              title="立即抓取一轮全球最新一手源并自动翻译"
            >
              ↻
            </button>
          </div>

          <button
            type="button"
            onClick={() => setByokOpen(true)}
            className="w-full text-left px-3 py-2 rounded-xl border transition hover:border-white/20"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium" style={{ color: "var(--text-bright)" }}>⚙ 切换 AI 模型</span>
              <span
                className="w-2 h-2 rounded-full"
                style={{ background: byok.enabled ? "var(--tone-pos)" : "#6e7482" }}
                title={byok.enabled ? "当前使用你自己填入的模型" : "当前使用系统默认模型"}
              />
            </div>
            <div className="text-[11px] mt-0.5 truncate technical" style={{ color: "var(--text-secondary)" }}>
              {byok.enabled ? `我的模型 · ${byok.model}` : "默认模型 · 点击填入自己的 Key"}
            </div>
          </button>

          <div className="flex items-center gap-1.5">
            <Link
              href="/reviews"
              onClick={() => setMobileOpen(false)}
              className="flex-1 flex items-center justify-between px-3 py-1.5 rounded-xl border text-xs transition hover:border-white/20"
              style={{
                background: pathname.startsWith("/reviews") ? "rgba(240,242,246,0.08)" : "transparent",
                borderColor: "var(--border-subtle)",
                color: teamUnlocked ? "var(--text-bright)" : "var(--text-dim)",
              }}
              title="团队内部审核入口（需输入口令）"
            >
              <span>{teamUnlocked ? "🔓 团队审核 · 已解锁" : "🔒 团队后台"}</span>
              <span className="text-[11px]">→</span>
            </Link>
            {teamUnlocked && (
              <button
                type="button"
                onClick={() => clearTeamKey()}
                className="px-2.5 py-1.5 rounded-xl border text-[11px] hover:border-white/25"
                style={{ borderColor: "var(--border-subtle)", color: "var(--text-dim)" }}
                title="退出并锁定团队后台"
              >
                锁
              </button>
            )}
          </div>
        </div>
      </aside>

      <main id="main-content" className="fl-main">
        {children}
      </main>

      <ByokModal open={byokOpen} onClose={() => setByokOpen(false)} />
    </div>
  );
}
