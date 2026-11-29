"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, request } from "@/lib/api";
import { formatTime } from "@/lib/format";
import { newsDisplay } from "@/lib/i18n";
import type { NewsOut } from "@/lib/types";
import { useResource } from "@/lib/use-resource";
import { domainName } from "@/lib/world";
import { NewsDossiers, type ArticleDossiers } from "./event-dossier";
import { NewsProvenance } from "./source-provenance";
import { ErrorNotice, Loading, OriginalLink, SourceLabel } from "./ui";

interface Reading {
  entities: string[]; editorial: { description: string }[]; translation_enabled: boolean;
  news: NewsOut; state: "new" | "completed" | "running" | "insufficient" | "failed";
  started_at?: string | null;
  configured: boolean; limit_reached: boolean; can_analyze: boolean; provider: string; model: string;
  validation_failure?: string | null; error_code: string | null; failure_stage: string | null;
  metadata_only?: boolean;
  event_dossiers?: ArticleDossiers;
  excerpts: { original: string; zh: string | null }[]; page_version: number | null; page_observed_at: string | null;
}

function failureLabel(code: string | null) {
  if (code === "LLM_QUOTA_EXHAUSTED") return "模型额度不足";
  if (code === "INSUFFICIENT_MATERIAL") return "资料不足";
  if (code === "ANALYSIS_IN_PROGRESS") return "正在分析";
  if (code === "LLM_AUTH_FAILED" || code === "LLM_NOT_CONFIGURED" || code === "LLM_NETWORK_ERROR") return "模型服务未连接";
  if (code?.startsWith("ANALYSIS_UN") || code === "ANALYSIS_FALSE_OFFICIAL" || code === "ANALYSIS_CONFIRMED_IMPACT"
      || code?.startsWith("IMPACT_")) return "证据校验失败";
  return "分析失败";
}

export default function NewsReader({ id }: { id: string }) {
  const router = useRouter();
  const path = `/news/${encodeURIComponent(id)}/reading`;
  const reading = useResource(path, (signal) => request<Reading>(path, { signal }));
  const busy = useRef(false);
  const [dossierScan, setDossierScan] = useState("");
  const [translating, setTranslating] = useState(false);
  const [translationError, setTranslationError] = useState<unknown>(null);
  const [sentAt, setSentAt] = useState<number | null>(null);
  const [observed, setObserved] = useState<Reading | null>(null);
  const [clock, setClock] = useState(Date.now);
  const running = (observed ?? reading.data)?.state === "running";
  const pending = sentAt !== null;
  useEffect(() => {
    if (!pending && !running) return;
    const controller = new AbortController();
    const timer = window.setInterval(() => setClock(Date.now()), 1000);
    let poll: number;
    async function refresh() {
      try {
        const current = await request<Reading>(path, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setObserved(current);
      } catch {
        // Keep the current request state when a status check is temporarily unavailable.
      }
      if (!controller.signal.aborted) poll = window.setTimeout(refresh, 2500);
    }
    poll = window.setTimeout(refresh, 1000);
    return () => { controller.abort(); window.clearInterval(timer); window.clearTimeout(poll); };
  }, [path, pending, running]);
  const [error, setError] = useState<unknown>(null);
  if (reading.loading) return <Loading text="读取资讯简报…" />;
  if (!reading.data) return <ErrorNotice error={reading.error} retry={reading.reload} />;
  const data = observed ?? reading.data;
  const started = data.started_at ? Date.parse(data.started_at) : sentAt;
  const elapsed = started ? Math.max(0, Math.floor((clock - started) / 1000)) : 0;
  const news = data.news;
  const display = newsDisplay(news);
  const event = news.event_id && `/events/${news.event_id}`;
  const errorCode = error instanceof ApiError ? error.code : data.error_code;
  const label = pending || data.state === "running" ? "正在分析" : event ? "分析完成"
    : data.metadata_only ? "来源仅供阅读" : data.state === "insufficient" ? "资料不足" : errorCode || data.state === "failed" ? (data.validation_failure?.includes("evidence") ? "证据校验失败" : failureLabel(errorCode))
    : !data.configured ? "模型服务未连接" : "尚未分析";
  async function translate() {
    setTranslating(true);
    setTranslationError(null);
    try {
      const result = await request<Reading>(path + "/translate", { method: "POST" });
      if (result.news.translation?.status === "failed" || result.news.translation?.summary_status === "failed" || result.excerpts.some((x) => !x.zh && /[A-Za-z]/.test(x.original))) {
        setTranslationError(new ApiError("TRANSLATION_INCOMPLETE", "部分原文的译文未通过本地质量检查，已保留原文。"));
      }
      reading.reload();
    } catch (failure) { setTranslationError(failure); }
    finally { setTranslating(false); }
  }
  async function analyze() {
    if (busy.current || !data.can_analyze) return;
    busy.current = true;
    setObserved(null);
    setClock(Date.now());
    setSentAt(Date.now());
    setError(null);
    try {
      const result = await api.analyze(id);
      router.push(`/events/${encodeURIComponent(result.id)}/analysis`);
    } catch (failure) {
      setError(failure);
      setObserved(null);
      reading.reload();
    } finally {
      busy.current = false;
      setSentAt(null);
    }
  }
  return <main className="page-stack reader break-anywhere">
    <nav className="breadcrumb"><Link href="/">资讯仪表盘</Link><span>/</span><Link href="/world">世界事件</Link></nav>
    <header className="event-heading">
      <div className="item-meta"><span>{domainName(news.domain)}</span><span>{news.source_name}</span><SourceLabel kind={news.source_kind} /><time>{formatTime(news.published_at)}</time></div>
      <h1>{display.title}</h1>{display.title !== news.title && <p lang="en" className="muted">{news.title}</p>}
      <p className="small muted">{news.is_demo ? "自编演示" : display.label}</p>
    </header>
    <section className="card"><h2>核心简报</h2><p className="body-copy">{display.summary || (news.summary ? "暂无可用中文摘要。请展开原始资料查看来源摘要。" : "源端未提供可用摘要，或本渠道只保存题录。")}</p>
      {data.excerpts.length > 0 && <><h3>发布方网页摘录</h3>
        {data.excerpts.map((item) => <div key={item.original}><p>{item.zh || item.original}</p>
          {item.zh && <details><summary>核对这段英文原文</summary><blockquote lang="en">{item.original}</blockquote></details>}</div>)}
        <p className="small muted">未命中译文缓存的摘录保留原文。网页版本 {data.page_version} · 观察于 {formatTime(data.page_observed_at)} · 中文摘录使用本地译文</p></>}
      {data.translation_enabled && (news.translation?.status === "pending" || news.translation?.status === "failed" ||
        news.translation?.summary_status === "pending" || news.translation?.summary_status === "failed" ||
        data.excerpts.some((item) => !item.zh && /[A-Za-z]/.test(item.original))) &&
        <button className="button" disabled={translating} onClick={() => void translate()}>{translating ? "正在本机翻译…" : "生成本地中文译文"}</button>}
      {!!translationError && <ErrorNotice error={translationError} />}
      {!data.excerpts.length && <p className="small muted">{data.metadata_only ? "试点保留来源题录及许可范围内的摘要，可在下方核对原始资料。" : "可在下方核对原始资料或补充许可范围内的网页摘录。"}</p>}
    </section>
    <section className="card"><h2>关键事实与出处</h2><dl className="metadata">
      {data.entities.length > 0 && <div><dt>分析提及的主体</dt><dd>{data.entities.join("、")}</dd></div>}
      <div><dt>发布渠道</dt><dd>{news.source_name}</dd></div>
      <div><dt>来源记录的发布时间</dt><dd>{formatTime(news.published_at)}</dd></div>
      <div><dt>系统抓取时间</dt><dd>{formatTime(news.fetched_at)}</dd></div>
      {news.source_updated_at && <div><dt>发布方更新时间</dt><dd>{formatTime(news.source_updated_at)}</dd></div>}
    </dl>
      {(() => {
        const statements = [display.summary, ...data.excerpts.map((x) => x.zh || x.original)]
          .flatMap((s) => s?.match(/[^。！？!?]+[。！？!?]|[^。！？!?]+$/g) ?? []);
        const numbers = [...new Set(statements.filter((s) => /[0-9£€$%％万亿]/.test(s)))];
        return numbers.length > 0 && <><h3>资料中的数字与时间</h3><ul>{numbers.slice(0, 4).map((s) => <li key={s}>{s}</li>)}</ul></>;
      })()}
      <details><summary>核对原始标题与摘要</summary><blockquote>{news.title}</blockquote><p>{news.summary || "未提供摘要"}</p></details>
      <div className="actions">{news.official_url && <OriginalLink url={news.official_url}>查看官方公告</OriginalLink>}
        <OriginalLink url={news.url}>查看来源原文</OriginalLink>{news.license_url && <OriginalLink url={news.license_url}>使用与署名条款</OriginalLink>}</div>
      <NewsProvenance newsId={id} onCapture={reading.reload} />
    </section>
    {data.event_dossiers && <NewsDossiers id={id} data={data.event_dossiers} scanResult={dossierScan} onScan={setDossierScan} reload={() => { setObserved(null); reading.reload(); }} />}
    {!!data.editorial.length && <section className="card"><h2>为什么值得关注</h2><p className="small muted">已保存分析中的推断，仍待验证</p>
      <ul>{data.editorial.map((entry, i) => <li key={i}>{entry.description}</li>)}</ul></section>}
    <section className="card" aria-live="polite"><h2>AI 分析</h2><strong>{label}</strong>
      {(pending || running) && <p><span role="timer">已等待 {elapsed} 秒</span> · {running ? "服务器已登记本地分析请求" : "已发送分析请求，等待服务器确认"}</p>}
      {event ? <div className="actions"><Link className="button button-primary" href={event + "/analysis"}>查看已保存的分析</Link>
        <Link className="button" href={event + "#impacts-heading"}>影响关系</Link><Link className="button" href={event + "/scenarios"}>假设推演</Link>
        <Link className="button" href={event + "/forecasts"}>预测命题</Link></div> : <>
        <p>{news.is_demo ? "演示资讯仅供阅读。" : data.metadata_only ? "试点渠道的资讯可用于阅读和回查原文。" : !data.configured ? "请先连接已获授权的运行时模型。"
          : data.limit_reached ? "已达到本地累计调用上限，请核对调用审计。" : data.state === "insufficient" ? "可先补充官方网页摘录。"
          : `运行时模型 · ${data.model}。分析会核对引用，并区分发布方声明、推断和假设。`}</p>
        {!!error && <ErrorNotice error={error} />}
        {data.error_code && <p className="small muted">最近失败记录 · {data.error_code} · {data.failure_stage}</p>}
        <div className="actions"><button className="button button-primary" onClick={() => void analyze()} disabled={pending || !data.can_analyze}>开始 AI 分析</button>
        <button className="button" disabled={pending} onClick={() => { setObserved(null); reading.reload(); }}>刷新分析状态</button></div>
      </>}
    </section>
  </main>;
}
