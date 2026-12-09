"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { errorMessage } from "@/lib/api";
import { clearTeamKey, loadTeamKey, saveTeamKey } from "@/lib/team-auth";
import { v2Api } from "@/lib/v2-api";

export default function TeamGate({ children }: { children: React.ReactNode }) {
  const [checking, setChecking] = useState(true);
  const [configured, setConfigured] = useState(true);
  const [unlocked, setUnlocked] = useState(false);
  const [passcode, setPasscode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Change-key panel
  const [showChange, setShowChange] = useState(false);
  const [oldKey, setOldKey] = useState("");
  const [newKey, setNewKey] = useState("");
  const [changeMsg, setChangeMsg] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    v2Api
      .teamStatus(controller.signal)
      .then((res) => {
        setConfigured(res.configured);
        setUnlocked(res.unlocked);
      })
      .catch(() => {
        setConfigured(true);
        setUnlocked(false);
      })
      .finally(() => {
        if (!controller.signal.aborted) setChecking(false);
      });
    return () => controller.abort();
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const key = passcode.trim();
    if (!key) return;
    setSubmitting(true);
    setError(null);
    try {
      if (!configured) {
        await v2Api.teamSetup(key);
        setConfigured(true);
      } else {
        await v2Api.teamVerify(key);
      }
      saveTeamKey(key);
      setUnlocked(true);
      setPasscode("");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSubmitting(false);
    }
  };

  const handleChangeKey = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setChangeMsg(null);
    setError(null);
    try {
      const current = oldKey.trim() || loadTeamKey();
      await v2Api.teamChangeKey(current, newKey.trim());
      saveTeamKey(newKey.trim());
      setOldKey("");
      setNewKey("");
      setChangeMsg("口令已更新并生效。");
      setTimeout(() => setShowChange(false), 700);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSubmitting(false);
    }
  };

  const handleLogout = () => {
    clearTeamKey();
    setUnlocked(false);
  };

  if (checking) {
    return (
      <div className="max-w-md mx-auto mt-24 p-8 text-center text-sm" style={{ color: "var(--text-secondary)" }}>
        正在检查访问权限…
      </div>
    );
  }

  if (!unlocked) {
    return (
      <div className="max-w-md mx-auto mt-20 px-6">
        <form
          onSubmit={handleSubmit}
          className="rounded-2xl border p-7 space-y-5"
          style={{ background: "var(--bg-surface)", borderColor: "var(--border-default)" }}
        >
          <div>
            <div className="text-xs" style={{ color: "var(--text-dim)" }}>
              团队内部入口
            </div>
            <h1 className="text-lg font-semibold mt-1" style={{ color: "var(--text-bright)" }}>
              {configured ? "输入团队口令进入审核后台" : "首次使用：设置团队口令"}
            </h1>
            <p className="text-xs mt-1.5 leading-relaxed" style={{ color: "var(--text-secondary)" }}>
              {configured
                ? "仅限你和团队成员验证后进入人工审核与确认结算，进入后可随时修改口令。"
                : "设置一个至少 4 位的专属口令（本地加密保存），之后凭口令解锁审核后台。"}
            </p>
          </div>

          <input
            type="password"
            autoFocus
            required
            minLength={4}
            value={passcode}
            onChange={(e) => setPasscode(e.target.value)}
            placeholder={configured ? "请输入团队口令…" : "设置至少 4 位团队口令…"}
            className="w-full px-3.5 py-2.5 text-sm"
          />

          {error && <div className="error-banner">{error}</div>}

          <div className="flex items-center justify-between gap-3 pt-1">
            <Link href="/" className="text-xs" style={{ color: "var(--text-dim)" }}>
              ← 返回动态流
            </Link>
            <button
              type="submit"
              disabled={submitting || passcode.trim().length < 4}
              className="px-5 py-2 rounded-xl text-xs font-medium"
              style={{ background: "var(--text-bright)", color: "#111214" }}
            >
              {submitting ? "验证中…" : configured ? "解锁进入" : "保存并进入"}
            </button>
          </div>
        </form>
      </div>
    );
  }

  return (
    <div>
      <div
        className="max-w-[1180px] mx-auto px-7 pt-5 space-y-3"
        style={{ color: "var(--text-secondary)" }}
      >
        <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
          <span>🔒 团队内部审核台（已解锁）</span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                setShowChange((v) => !v);
                setError(null);
                setChangeMsg(null);
              }}
              className="px-3 py-1 rounded-lg border hover:border-white/25"
              style={{ borderColor: "var(--border-default)", color: "var(--text-primary)" }}
            >
              {showChange ? "取消修改" : "修改口令"}
            </button>
            <button
              type="button"
              onClick={handleLogout}
              className="px-3 py-1 rounded-lg border hover:border-white/25"
              style={{ borderColor: "var(--border-default)", color: "var(--text-primary)" }}
            >
              锁定退出
            </button>
          </div>
        </div>

        {showChange && (
          <form
            onSubmit={handleChangeKey}
            className="rounded-xl border p-4 flex flex-wrap items-center gap-2.5 text-xs"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-default)" }}
          >
            <input
              type="password"
              value={oldKey}
              onChange={(e) => setOldKey(e.target.value)}
              placeholder="当前口令（留空则用已登录口令）"
              className="px-3 py-1.5 flex-1 min-w-[170px]"
            />
            <input
              type="password"
              required
              minLength={4}
              value={newKey}
              onChange={(e) => setNewKey(e.target.value)}
              placeholder="输入新口令（至少 4 位）"
              className="px-3 py-1.5 flex-1 min-w-[170px]"
            />
            <button
              type="submit"
              disabled={submitting || newKey.trim().length < 4}
              className="px-4 py-1.5 rounded-lg font-medium"
              style={{ background: "var(--text-bright)", color: "#111214" }}
            >
              {submitting ? "保存中…" : "确认修改"}
            </button>
            {changeMsg && <span style={{ color: "var(--tone-pos)" }}>{changeMsg}</span>}
            {error && <span className="error-text">{error}</span>}
          </form>
        )}
      </div>
      {children}
    </div>
  );
}
