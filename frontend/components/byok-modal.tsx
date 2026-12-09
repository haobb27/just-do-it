"use client";

import { useEffect, useState } from "react";
import { clearByokConfig, EMPTY_BYOK, loadByokConfig, saveByokConfig, type ByokConfig } from "@/lib/byok";
import {
  v2Api,
  type ConnectionTestResponse,
  type LlmPresetsResponse,
  type ModelPreset,
} from "@/lib/v2-api";

interface ByokModalProps {
  open: boolean;
  onClose: () => void;
}

export default function ByokModal({ open, onClose }: ByokModalProps) {
  const [presetsData, setPresetsData] = useState<LlmPresetsResponse | null>(null);
  const [draft, setDraft] = useState<ByokConfig>(EMPTY_BYOK);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<ConnectionTestResponse | null>(null);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [remoteModels, setRemoteModels] = useState<string[]>([]);
  const [remoteModelsNotice, setRemoteModelsNotice] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  const [enableLocalWorker, setEnableLocalWorker] = useState(false);
  const [workerAutoAnalyze, setWorkerAutoAnalyze] = useState(true);
  const [workerConfigured, setWorkerConfigured] = useState(false);

  useEffect(() => {
    if (!open) return;
    setDraft(loadByokConfig());
    setTestResult(null);
    setRemoteModels([]);
    setRemoteModelsNotice(null);
    setSavedNotice(null);
    const controller = new AbortController();
    v2Api.llmPresets(controller.signal).then(setPresetsData).catch(() => {});
    v2Api
      .localWorkerStatus(controller.signal)
      .then((st) => {
        setWorkerConfigured(st.configured);
        setEnableLocalWorker(st.enabled);
        setWorkerAutoAnalyze(st.auto_analyze_top);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [open]);

  if (!open) return null;

  const applyPreset = (preset: ModelPreset) => {
    setDraft((prev) => ({
      ...prev,
      presetId: preset.id,
      label: preset.label,
      baseUrl: preset.base_url,
      model: preset.model,
      enabled: true,
    }));
    setTestResult(null);
    setRemoteModels([]);
    setRemoteModelsNotice(null);
    setSavedNotice(null);
  };

  const handleFetchModels = async () => {
    if (!draft.baseUrl.trim()) return;
    setFetchingModels(true);
    setRemoteModelsNotice(null);
    try {
      const res = await v2Api.fetchLlmModels({
        base_url: draft.baseUrl.trim(),
        api_key: draft.apiKey.trim(),
      });
      setRemoteModels(res.models || []);
      setRemoteModelsNotice(res.detail);
    } catch (err) {
      setRemoteModels([]);
      setRemoteModelsNotice(err instanceof Error ? err.message : "拉取模型列表失败，可直接手动填写模型名。");
    } finally {
      setFetchingModels(false);
    }
  };

  const handleTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const res = await v2Api.testLlmConnection({
        base_url: draft.baseUrl.trim(),
        model: draft.model.trim(),
        api_key: draft.apiKey.trim(),
      });
      setTestResult(res);
    } catch (err) {
      setTestResult({
        ok: false,
        model: draft.model,
        base_url: draft.baseUrl,
        latency_ms: 0,
        detail: err instanceof Error ? err.message : "连接测试失败，请检查地址与密钥。",
      });
    } finally {
      setTesting(false);
    }
  };

  const handleSave = async () => {
    const cleanBase = draft.baseUrl.trim();
    const cleanModel = draft.model.trim();
    const cleanKey = draft.apiKey.trim();
    saveByokConfig({
      ...draft,
      baseUrl: cleanBase,
      model: cleanModel,
      apiKey: cleanKey,
    });
    if (draft.enabled && enableLocalWorker && cleanBase && cleanModel) {
      try {
        await v2Api.saveLocalWorker({
          enabled: true,
          base_url: cleanBase,
          api_key: cleanKey,
          model: cleanModel,
          auto_translate: true,
          auto_analyze_top: workerAutoAnalyze,
        });
        setWorkerConfigured(true);
      } catch {
        // Keep browser BYOK saved even if local worker save fails
      }
    } else if (workerConfigured && !enableLocalWorker) {
      v2Api.clearLocalWorker().catch(() => {});
      setWorkerConfigured(false);
    }
    setSavedNotice(
      draft.enabled
        ? `已启用自填模型：${cleanModel}${enableLocalWorker ? "（并开启本机后台自动预热）" : ""}`
        : "已切换回服务端默认模型",
    );
    setTimeout(() => onClose(), 450);
  };

  const handleReset = () => {
    clearByokConfig();
    v2Api.clearLocalWorker().catch(() => {});
    setWorkerConfigured(false);
    setEnableLocalWorker(false);
    setDraft(loadByokConfig());
    setTestResult(null);
    setRemoteModels([]);
    setRemoteModelsNotice(null);
    setSavedNotice("已清除本地 API Key 与后台托管配置，恢复服务端默认设置。");
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ background: "rgba(7, 8, 10, 0.78)", backdropFilter: "blur(8px)" }}
      role="dialog"
      aria-modal="true"
      aria-label="模型引擎配置（BYOK）"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl max-h-[90vh] overflow-y-auto rounded-2xl border p-6 space-y-5 shadow-2xl"
        style={{ background: "var(--bg-surface)", borderColor: "var(--border-strong)" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4">
          <div>
            <div className="text-xs" style={{ color: "var(--text-dim)" }}>
              AI 模型设置
            </div>
            <h2 className="text-lg font-semibold mt-0.5" style={{ color: "var(--text-bright)" }}>
              切换自己的 AI 模型
            </h2>
            <p className="text-xs mt-1 leading-relaxed" style={{ color: "var(--text-secondary)" }}>
              已更新 2026 主流最新模型预设，也可手动输入任意新模型名，或填入 Key 后一键实时拉取该平台的最新模型列表。密钥仅保存在本地浏览器。
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="px-2.5 py-1 rounded-lg text-xs border transition shrink-0"
            style={{ borderColor: "var(--border-default)", color: "var(--text-secondary)" }}
          >
            关闭
          </button>
        </div>

        {/* Mode toggle */}
        <div
          className="flex items-center justify-between px-4 py-3 rounded-xl border"
          style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
        >
          <div className="text-xs space-y-0.5">
            <div className="font-medium" style={{ color: "var(--text-bright)" }}>
              {draft.enabled ? "当前：优先使用自填模型 API" : "当前：使用服务端默认模型"}
            </div>
            <div style={{ color: "var(--text-secondary)" }}>
              服务端默认：{presetsData?.server_default.configured ? `${presetsData.server_default.model}` : "未配置"}
            </div>
          </div>
          <button
            type="button"
            onClick={() => setDraft((prev) => ({ ...prev, enabled: !prev.enabled }))}
            className="px-3 py-1.5 rounded-lg text-xs font-medium border transition"
            style={{
              background: draft.enabled ? "rgba(240,242,246,0.14)" : "transparent",
              borderColor: draft.enabled ? "rgba(240,242,246,0.34)" : "var(--border-default)",
              color: draft.enabled ? "var(--text-bright)" : "var(--text-secondary)",
            }}
          >
            {draft.enabled ? "已开启自填 API" : "开启自填 API"}
          </button>
        </div>

        {/* Presets grid */}
        {presetsData && presetsData.presets.length > 0 && (
          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium" style={{ color: "var(--text-secondary)" }}>
                快捷最新模型预设（点击一键填充）
              </span>
              <span style={{ color: "var(--text-dim)" }}>均支持下方手动改写任意模型名</span>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 max-h-52 overflow-y-auto pr-1">
              {presetsData.presets.map((preset) => {
                const active = draft.enabled && draft.presetId === preset.id;
                return (
                  <button
                    key={preset.id}
                    type="button"
                    onClick={() => applyPreset(preset)}
                    title={preset.recommended_for}
                    className="text-left p-2.5 rounded-xl border transition"
                    style={{
                      background: active ? "rgba(240,242,246,0.11)" : "var(--bg-surface-inset)",
                      borderColor: active ? "rgba(240,242,246,0.34)" : "var(--border-subtle)",
                    }}
                  >
                    <div className="text-xs font-medium truncate" style={{ color: active ? "var(--text-bright)" : "var(--text-primary)" }}>
                      {preset.label}
                    </div>
                    <div className="text-[11px] truncate mt-0.5 technical" style={{ color: "var(--text-dim)" }}>
                      {preset.provider_name}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* Fields */}
        <div className="space-y-3">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="block space-y-1">
              <span className="text-xs" style={{ color: "var(--text-secondary)" }}>Base URL（OpenAI 兼容接口）</span>
              <input
                type="text"
                value={draft.baseUrl}
                onChange={(e) => setDraft((prev) => ({ ...prev, baseUrl: e.target.value, enabled: true, presetId: "custom" }))}
                placeholder="https://api.deepseek.com/v1"
                className="w-full px-3 py-2 text-xs technical"
              />
            </label>
            <div className="space-y-1">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs" style={{ color: "var(--text-secondary)" }}>模型名称（可自由填写）</span>
                <button
                  type="button"
                  disabled={fetchingModels || !draft.baseUrl.trim()}
                  onClick={handleFetchModels}
                  className="text-[11px] underline opacity-80 hover:opacity-100 disabled:opacity-40"
                  style={{ color: "var(--text-bright)" }}
                >
                  {fetchingModels ? "拉取中…" : "↻ 拉取平台最新模型"}
                </button>
              </div>
              <input
                type="text"
                aria-label="模型名称"
                value={draft.model}
                onChange={(e) => setDraft((prev) => ({ ...prev, model: e.target.value, enabled: true, label: e.target.value }))}
                placeholder="deepseek-flash"
                className="w-full px-3 py-2 text-xs technical"
              />
            </div>
          </div>

          <label className="block space-y-1">
            <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
              API Key（本机 Ollama 可留空；远端 HTTPS 必填）
            </span>
            <input
              type="password"
              autoComplete="off"
              value={draft.apiKey}
              onChange={(e) => setDraft((prev) => ({ ...prev, apiKey: e.target.value, enabled: true }))}
              placeholder="sk-..."
              className="w-full px-3 py-2 text-xs technical"
            />
          </label>

          {/* Opt-in local-only background auto-warming config */}
          <div
            className="p-3 rounded-xl border space-y-2 text-xs"
            style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
          >
            <label className="flex items-start gap-2.5 cursor-pointer">
              <input
                type="checkbox"
                checked={enableLocalWorker}
                onChange={(e) => setEnableLocalWorker(e.target.checked)}
                className="mt-0.5"
              />
              <span className="leading-relaxed" style={{ color: "var(--text-primary)" }}>
                允许<strong>本机后台定时任务</strong>每 30 分钟用此 Key 自动翻译英文精选并预热今日热点
                <span className="block text-[11px] mt-0.5" style={{ color: "var(--text-dim)" }}>
                  仅保存在本机 <code>.local/</code>（已在 .gitignore 忽略），绝不上传云端、不会提交到 GitHub；随时可取消清除。
                </span>
              </span>
            </label>
            {enableLocalWorker && (
              <label className="flex items-center gap-2 pl-6 cursor-pointer text-[11.5px]" style={{ color: "var(--text-secondary)" }}>
                <input
                  type="checkbox"
                  checked={workerAutoAnalyze}
                  onChange={(e) => setWorkerAutoAnalyze(e.target.checked)}
                />
                同时自动预推演当日 Top 2 高影响力事件（生成 3D 走向与量化信号）
              </label>
            )}
          </div>

          {/* Live fetched remote models list */}
          {remoteModelsNotice && (
            <div
              className="p-3 rounded-xl border space-y-2 text-xs"
              style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
            >
              <div style={{ color: "var(--text-secondary)" }}>{remoteModelsNotice}</div>
              {remoteModels.length > 0 && (
                <div className="flex flex-wrap gap-1.5 max-h-28 overflow-y-auto pt-1">
                  {remoteModels.map((mid) => {
                    const selected = draft.model === mid;
                    return (
                      <button
                        key={mid}
                        type="button"
                        onClick={() =>
                          setDraft((prev) => ({ ...prev, model: mid, label: mid, enabled: true, presetId: "custom" }))
                        }
                        className="px-2 py-1 rounded-lg border text-[11px] technical transition"
                        style={{
                          background: selected ? "rgba(240,242,246,0.16)" : "var(--bg-surface)",
                          borderColor: selected ? "rgba(240,242,246,0.38)" : "var(--border-subtle)",
                          color: selected ? "var(--text-bright)" : "var(--text-primary)",
                        }}
                      >
                        {mid}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Test result / Notice */}
        {testResult && (
          <div
            className="px-3.5 py-2.5 rounded-xl border text-xs"
            style={{
              background: testResult.ok ? "var(--tone-pos-bg)" : "var(--error-surface)",
              borderColor: testResult.ok ? "rgba(155,191,179,0.35)" : "rgba(216,143,143,0.35)",
              color: testResult.ok ? "var(--tone-pos)" : "#f0b8b8",
            }}
          >
            {testResult.ok ? `✓ 连接成功（${testResult.latency_ms}ms）· ${testResult.detail}` : `✕ ${testResult.detail}`}
          </div>
        )}
        {savedNotice && (
          <div className="text-xs px-3 py-2 rounded-lg" style={{ background: "rgba(255,255,255,0.06)", color: "var(--text-bright)" }}>
            {savedNotice}
          </div>
        )}

        {/* Footer Actions */}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t" style={{ borderColor: "var(--border-subtle)" }}>
          <button
            type="button"
            onClick={handleReset}
            className="px-3 py-1.5 rounded-lg text-xs border transition"
            style={{ borderColor: "var(--border-subtle)", color: "var(--text-dim)" }}
          >
            清除本地 Key
          </button>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={testing || !draft.baseUrl.trim() || !draft.model.trim()}
              onClick={handleTest}
              className="px-3.5 py-1.5 rounded-lg text-xs border transition"
              style={{ borderColor: "var(--border-default)", color: "var(--text-primary)", background: "var(--bg-surface-inset)" }}
            >
              {testing ? "测试中…" : "测试连通性"}
            </button>
            <button
              type="button"
              onClick={handleSave}
              className="px-4 py-1.5 rounded-lg text-xs font-medium transition"
              style={{ background: "var(--text-bright)", color: "#111214" }}
            >
              保存并生效
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
