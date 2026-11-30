"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { ApiError, request } from "@/lib/api";
import { formatTime } from "@/lib/format";
import { useResource } from "@/lib/use-resource";
import { ErrorNotice } from "./ui";

const states = {
  not_started: "尚未分析",
  running: "正在分析",
  completed: "分析完成",
  insufficient_material: "资料不足",
  model_unavailable: "模型不可用",
  evidence_failed: "证据校验失败",
  failed: "分析失败",
};

const reasons: Record<string, string> = {
  unconfirmed: "归并尚未确认",
  non_independent: "转载或未能确认独立出处",
  unverified_material: "缺少可核验的原文版本或发布时间",
  approval_required: "缺少适用的模型分析、中文衍生或引文展示许可",
  insufficient_material: "原文摘要不足，或无法与入档版本匹配",
  duplicate_origin: "同一上游出处已有资料",
  input_limit: "超过单次分析的来源组上限",
};

const errors: Record<string, string> = {
  LLM_CALL_LIMIT_REACHED: "已达到本地累计调用上限。",
  LLM_NETWORK_ERROR: "未连接到本地模型服务。",
  LLM_TIMEOUT: "本地模型请求超时。",
  LLM_INVALID_OUTPUT: "模型输出与结构化规范不符。",
  LLM_INCOMPLETE: "模型输出未正常结束。",
  ANALYSIS_UNGROUNDED_EVIDENCE: "引用未通过原始证据校验。",
  DOSSIER_MATERIAL_CHANGED: "分析期间档案发生变化，请重新核对资料。",
  ANALYSIS_SAVE_FAILED: "数据库未能保存本次分析。",
};

interface DossierAnalysisStatus {
  state: keyof typeof states;
  can_start: boolean;
  event_id: string | null;
  started_at: string | null;
  error_code: string | null;
  sources: { news_item_id: string; source_name: string; independence_group: string; material_version: number }[];
  excluded: { news_id: string; source_name: string; code: string }[];
  versions: { event_id: string; created_at: string; model: string }[];
}

export function DossierAnalysis({ id }: { id: string }) {
  const route = `/dossiers/${encodeURIComponent(id)}/analysis`;
  const status = useResource(route, (signal) => request<DossierAnalysisStatus>(route, { signal }));
  const router = useRouter();
  const [started, setStarted] = useState<number | null>(null);
  const [clock, setClock] = useState(() => Date.now());
  const [error, setError] = useState<string>();
  const submitted = useRef(false);
  const [previous, setPrevious] = useState<DossierAnalysisStatus>();
  useEffect(() => { if (status.data) setPrevious(status.data); }, [status.data]);
  const data = status.data ?? previous;
  const since = started ?? (data?.started_at ? Date.parse(data.started_at) : null);
  const running = since !== null;

  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => setClock(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [running]);

  useEffect(() => {
    if (status.data?.state !== "running") return;
    const timer = window.setTimeout(status.reload, 3000);
    return () => window.clearTimeout(timer);
  }, [status.data, status.reload]);

  async function start() {
    if (!data?.can_start || submitted.current) return;
    submitted.current = true;
    setError(undefined);
    setClock(Date.now());
    setStarted(Date.now());
    try {
      const result = await request<{ event_id: string }>(route, { method: "POST" });
      router.push(`/events/${result.event_id}/analysis`);
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : "无法提交分析，请刷新查看状态。");
    } finally {
      status.reload();
      setStarted(null);
      submitted.current = false;
    }
  }

  return <section className="card" aria-labelledby="dossier-analysis-heading">
    <h2 id="dossier-analysis-heading">多来源 AI 分析</h2>
    {Boolean(status.error) && <ErrorNotice error={status.error} retry={status.reload} />}
    {!data && !status.error && <p role="status">正在读取分析状态…</p>}
    {data && <>
      <p role="status"><strong>{running ? states.running : states[data.state]}</strong>
        {running && since !== null && ` · 已等待 ${Math.max(0, Math.floor((clock - since) / 1000))} 秒`}</p>
      {data.state === "insufficient_material" && <p>需要两组已经审核、有明确使用许可且包含实质原文的独立来源。</p>}
      {data.state === "model_unavailable" && <p>请联系维护者启用经授权的本地模型。历史分析仍可查看。</p>}
      {data.error_code && <p className="error-text">{errors[data.error_code] ?? `分析错误（${data.error_code}）`}</p>}
      {error && <p role="alert" className="error-text">{error}</p>}
      {data.event_id && <Link className="text-link" href={`/events/${data.event_id}/analysis`}>查看本版分析与后续推演 →</Link>}
      {(data.can_start || running) && <button type="button" className="button button-primary" disabled={running} onClick={start}>开始 AI 分析</button>}
      <details>
        <summary>可用于分析的资料 {data.sources.length} 组</summary>
        <ul className="clean-list">
          {data.sources.map(item => <li key={item.news_item_id}>{item.source_name} · 资料第 {item.material_version} 版 · {item.independence_group}</li>)}
          {data.excluded.map(item => <li key={item.news_id}>{item.source_name} · {reasons[item.code] ?? item.code}</li>)}
        </ul>
      </details>
      {data.versions.length > 0 && <details><summary>历史分析版本（{data.versions.length}）</summary>
        <ul className="clean-list">{data.versions.map(version => <li key={version.event_id}>
          <Link className="text-link" href={`/events/${version.event_id}/analysis`}>{formatTime(version.created_at)} · {version.model}</Link>
        </li>)}</ul>
      </details>}
    </>}
  </section>;
}
