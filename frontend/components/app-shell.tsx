"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { EMPTY_BYOK, loadByokConfig, subscribeByokChange, type ByokConfig } from "@/lib/byok";
import { clearTeamKey, loadTeamKey, subscribeTeamAuth } from "@/lib/team-auth";
import { v2Api } from "@/lib/v2-api";
import ByokModal from "./byok-modal";

// Clean public navigation: ZERO internal review queue exposed to visitors!
const NAV_LINKS = [
  { href: "/", label: "精选与动态", icon: "✦" },
  { href: "/entities", label: "公司过往动态", icon: "◷" },
  { href: "/forecasts", label: "预测记录", icon: "✓" },
];

export default function AppShell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [byokOpen, setByokOpen] = useState(false);
  const [byok, setByok] = useState<ByokConfig>(EMPTY_BYOK);
  const [teamUnlocked, setTeamUnlocked] = useState(false);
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
    ]).then(([dRes, fRes]) => {
      setStats({
        dossiers: dRes.status === "fulfilled" ? dRes.value.total : 0,
        forecasts: fRes.status === "fulfilled" ? fRes.value.summary.total : 0,
        awaiting: fRes.status === "fulfilled" ? fRes.value.summary.awaiting_review : 0,
      });
    });
    return () => controller.abort();
  }, [pathname]);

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

      {/* Left Sidebar */}
      <aside className={`fl-sidebar ${mobileOpen ? "is-open" : ""}`} aria-label="侧边导航">
        {/* Brand */}
        <div className="flex items-center justify-between px-2 pb-4">
          <Link href="/" onClick={() => setMobileOpen(false)} className="flex items-center gap-2.5">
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
              <div className="text-[11.5px] mt-1 leading-none" style={{ color: "var(--text-dim)" }}>
                未来透镜 · 顺着消息看走向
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

        {/* Prominent Prediction Hero Card */}
        <Link
          href="/predict"
          onClick={() => setMobileOpen(false)}
          className={`fl-predict-hero mb-4 ${isPredictActive ? "is-active" : ""}`}
        >
          <svg viewBox="0 0 210 56" className="w-full h-12 mb-2.5 opacity-85" aria-hidden="true">
            <g stroke="rgba(220,224,232,0.28)" strokeWidth="1" fill="none">
              <path d="M 18 12 C 52 12, 68 28, 102 28" />
              <path d="M 14 28 C 52 28, 68 28, 102 28" />
              <path d="M 22 44 C 54 44, 68 28, 102 28" />
              <path d="M 102 28 C 136 28, 152 12, 190 10" stroke="rgba(155,191,179,0.52)" />
              <path d="M 102 28 C 138 28, 156 28, 194 28" stroke="rgba(240,242,246,0.45)" />
              <path d="M 102 28 C 136 28, 152 44, 188 46" stroke="rgba(201,155,142,0.48)" />
            </g>
            <circle cx="18" cy="12" r="3" fill="#9ea4b0" />
            <circle cx="14" cy="28" r="3.5" fill="#c4c8d0" />
            <circle cx="22" cy="44" r="2.8" fill="#7d828d" />
            <circle cx="102" cy="28" r="6.5" fill="#f0f2f6" />
            <circle cx="102" cy="28" r="10" fill="none" stroke="rgba(240,242,246,0.25)" />
            <circle cx="190" cy="10" r="3.5" fill="#9bbfb3" />
            <circle cx="194" cy="28" r="3.2" fill="#d9c79e" />
            <circle cx="188" cy="46" r="3.2" fill="#c99b8e" />
          </svg>

          <div className="flex items-center justify-between">
            <span className="text-[14px] font-semibold tracking-tight" style={{ color: "var(--text-bright)" }}>
              未来走向图
            </span>
            <span className="text-[11px] px-2 py-0.5 rounded" style={{ background: "rgba(255,255,255,0.08)", color: "var(--text-primary)" }}>
              进入画板 →
            </span>
          </div>
          <p className="text-[12px] mt-1 leading-relaxed" style={{ color: "var(--text-secondary)" }}>
            把多方消息串在一起，直观看到接下来可能发生的变化。
          </p>
          <div className="flex items-center gap-3 mt-2.5 pt-2 border-t text-[11px] technical" style={{ borderColor: "rgba(255,255,255,0.07)", color: "var(--text-dim)" }}>
            <span>热议事件 {stats.dossiers}</span>
            <span>·</span>
            <span>预测记录 {stats.forecasts}</span>
            {stats.awaiting > 0 && (
              <>
                <span>·</span>
                <span style={{ color: "var(--tone-beacon)" }}>到期 {stats.awaiting}</span>
              </>
            )}
          </div>
        </Link>

        {/* Public Navigation */}
        <nav className="space-y-1 flex-1" aria-label="主导航">
          {NAV_LINKS.map((item) => {
            const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setMobileOpen(false)}
                className={`fl-nav-item ${active ? "is-active" : ""}`}
              >
                <span className="w-4 text-center text-sm opacity-80" aria-hidden="true">{item.icon}</span>
                <div className="min-w-0 flex-1">
                  <div className="leading-tight truncate">{item.label}</div>
                </div>
              </Link>
            );
          })}

          {/* Only visible to unlocked team members in current session */}
          {teamUnlocked && (
            <div className="pt-2">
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
        </nav>

        {/* Bottom AI Model Switcher + Compact Team Admin Toggle Plugin */}
        <div className="pt-3 mt-3 border-t space-y-2" style={{ borderColor: "var(--border-subtle)" }}>
          <button
            type="button"
            onClick={() => setByokOpen(true)}
            className="w-full text-left px-3 py-2.5 rounded-xl border transition hover:border-white/20"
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
            <div className="text-[11.5px] mt-1 truncate technical" style={{ color: "var(--text-secondary)" }}>
              {byok.enabled ? `我的模型 · ${byok.model}` : "默认模型 · 点击填入自己的 Key"}
            </div>
          </button>

          <div className="flex items-center gap-1.5">
            <Link
              href="/reviews"
              onClick={() => setMobileOpen(false)}
              className="flex-1 flex items-center justify-between px-3 py-2 rounded-xl border text-xs transition hover:border-white/20"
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
                className="px-2.5 py-2 rounded-xl border text-[11px] hover:border-white/25"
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
