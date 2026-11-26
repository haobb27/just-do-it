"use client";

import { useState, type ReactNode } from "react";
import { request } from "@/lib/api";
import { formatTime } from "@/lib/format";
import { useResource } from "@/lib/use-resource";
import { ErrorNotice, Loading, OriginalLink, SourceLabel } from "./ui";

type Identity = { kind: string; trust_level: string; verification_status: string; verified_at: string | null };
type Rate = { attempted: number; successful: number; success_rate: number | null };
type Attempt = {
  id: string; started_at: string; finished_at: string; duration_ms: number; http_status: number | null;
  result: keyof typeof fetchStates; inserted: number; updated: number; duplicates: number;
  error_code: string | null; failure_reason: string | null; retry_after: string | null;
};
type SourceHistory = { identity: Identity; days_7: Rate; days_30: Rate; attempts: Attempt[] };
type Material = {
  title: string; summary: string; url: string; publisher: string | null; publisher_url: string | null;
  repost_url: string | null; index_source: string | null; official_link_status: string;
  status: keyof typeof materialStates; published_at: string | null; updated_at: string | null;
  body_excerpt: string | null; language: string | null; raw_hash: string | null; http_status: number | null;
  verification_reason: string | null;
};
type Version = {
  capture_kind: "feed" | "page"; sequence: number; first_observed_at: string; last_observed_at: string;
  changes: string[]; material: Material; canonical_url: string | null; version_hash: string;
};
type Provenance = {
  identity: Identity; original: Material; canonical_url: string | null; first_fetched_at: string; can_capture: boolean;
  versions: Version[]; duplicates: { news_id: string; reason: string }[];
  evidence_checks: { id: string; status: "located_in_page_excerpt" | "unverified" }[];
};

const fetchStates = { success: "抓取成功", not_modified: "源内容未变化", failed: "抓取失败", cooldown: "冷却中，未发起请求" };
const materialStates = {
  legacy_unverified: "历史记录 · 原始网页未核验", feed_metadata: "已观察来源元数据",
  page_observed: "已观察原始网页", page_unreadable: "网页正文无法定位",
  page_unavailable: "网页已失效", page_unverified: "网页未核验",
};
const changeNames: Readonly<Record<string, string>> = {
  first_capture: "首次保存", title: "标题", summary: "摘要", url: "链接", publisher_url: "发布地址",
  status: "状态", published_at: "首发时间", updated_at: "更新时间", raw_hash: "原始响应", body_excerpt: "正文摘录",
};
const officialLink: Readonly<Record<string, string>> = {
  unverified: "官方链接待核验", declared: "已登记发布地址", publisher_page_observed: "已观察登记发布方的页面",
};
const captureReasons: Readonly<Record<string, string>> = {
  redirect_limit: "重定向次数超限", redirect_outside_allowed_pages: "重定向超出允许范围",
  http_error: "页面返回 HTTP 错误", unsupported_content_type: "响应类型不受支持",
  page_too_large: "页面超过采集大小限制", timeout: "连接或读取超时", network_error: "无法连接原始网页",
  main_content_missing: "未定位页面正文",
};

function Expand({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return <details className="provenance-details" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>{label}</summary>{open && children}
  </details>;
}

function IdentityLabel({ value }: { value: Identity }) {
  return <p className="item-meta">
    <SourceLabel kind={value.kind} />
    <span>{value.trust_level === "documented_channel" ? "登记渠道端点已核对" : "来源身份仅登记"}</span>
    {value.verified_at && <span>核对时间 {formatTime(value.verified_at)}</span>}
  </p>;
}

function rateText(rate: Rate) {
  return rate.success_rate == null ? "暂无尝试" : `${Math.round(rate.success_rate * 1000) / 10}%（${rate.successful}/${rate.attempted}）`;
}

function Pagination({ offset, count, change }: { offset: number; count: number; change: (offset: number) => void }) {
  return (offset > 0 || count === 10) && <div className="actions">
    <button type="button" className="button" disabled={!offset} onClick={() => change(offset - 10)}>上一页</button>
    <button type="button" className="button" disabled={count < 10} onClick={() => change(offset + 10)}>下一页</button>
  </div>;
}

export function SourceFetchHistory({ sourceId }: { sourceId: string }) {
  return <Expand label="抓取历史"><FetchHistory sourceId={sourceId} /></Expand>;
}

function FetchHistory({ sourceId }: { sourceId: string }) {
  const [offset, setOffset] = useState(0);
  const path = `/sources/${encodeURIComponent(sourceId)}/fetch-history?offset=${offset}`;
  const history = useResource(path, (signal) => request<SourceHistory>(path, { signal }));
  if (history.loading) return <Loading text="读取抓取历史…" />;
  if (!history.data || history.error) return <ErrorNotice error={history.error} retry={history.reload} />;
  return <div className="page-stack break-anywhere">
    <IdentityLabel value={history.data.identity} />
    <p>近 7 天 {rateText(history.data.days_7)} · 近 30 天 {rateText(history.data.days_30)}</p>
    {history.data.attempts.length ? <ul className="plain-list small">
      {history.data.attempts.map((item) => <li key={item.id}>
        <strong>{fetchStates[item.result]}</strong> · {formatTime(item.started_at)} · {item.duration_ms} ms
        {item.http_status != null && <span> · HTTP {item.http_status}</span>}
        <p>新增 {item.inserted} · 更新 {item.updated} · 重复 {item.duplicates}</p>
        {item.failure_reason && <p className="error-text">{item.error_code} · {item.failure_reason}</p>}
        {item.retry_after && <p>Retry-After · {item.retry_after}</p>}
      </li>)}
    </ul> : <p className="muted">本版本暂无抓取审计记录。</p>}
    <Pagination offset={offset} count={history.data.attempts.length} change={setOffset} />
  </div>;
}

export function NewsProvenance({ newsId, onCapture }: { newsId: string; onCapture?: () => void }) {
  return <Expand label="来源与内容版本"><MaterialHistory newsId={newsId} onCapture={onCapture} /></Expand>;
}

function MaterialDetails({ item }: { item: Material }) {
  return <div className="small break-anywhere">
    <p className="item-meta"><strong>{materialStates[item.status]}</strong><span>{officialLink[item.official_link_status]}</span>
      {item.http_status != null && <span>HTTP {item.http_status}</span>}</p>
    {item.title && <p lang={item.language ?? undefined}>{item.title}</p>}
    {item.summary && <p lang={item.language ?? undefined}>{item.summary}</p>}
    {item.publisher && <p>原始发布方 · {item.publisher}</p>}
    {item.index_source && <p>索引渠道 · {item.index_source}</p>}
    <p>首发 {formatTime(item.published_at)} · 更新 {formatTime(item.updated_at)}</p>
    {item.verification_reason && captureReasons[item.verification_reason] && <p>{captureReasons[item.verification_reason]}</p>}
    <div className="actions"><OriginalLink url={item.url}>记录原始链接</OriginalLink>
      {item.publisher_url && item.publisher_url !== item.url && <OriginalLink url={item.publisher_url}>登记发布地址</OriginalLink>}
      {item.repost_url && <OriginalLink url={item.repost_url}>转载地址</OriginalLink>}
    </div>
    {item.raw_hash && <p>原始内容 SHA-256 · <code>{item.raw_hash}</code></p>}
    {item.body_excerpt && <details><summary>网页正文摘录</summary><blockquote>{item.body_excerpt}</blockquote></details>}
  </div>;
}

function MaterialHistory({ newsId, onCapture }: { newsId: string; onCapture?: () => void }) {
  const [offset, setOffset] = useState(0);
  const [capturing, setCapturing] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const path = `/news/${encodeURIComponent(newsId)}/provenance`;
  const history = useResource(`${path}:${offset}`, (signal) => request<Provenance>(`${path}?offset=${offset}`, { signal }));
  async function capture() {
    setCapturing(true);
    setError(null);
    try {
      await request(`${path}/capture`, { method: "POST" });
      setOffset(0);
      history.reload();
      onCapture?.();
    } catch (failure) {
      setError(failure);
    } finally {
      setCapturing(false);
    }
  }
  if (history.loading) return <Loading text="读取来源与版本…" />;
  if (!history.data || history.error) return <ErrorNotice error={history.error} retry={history.reload} />;
  const { identity, original, can_capture, versions, duplicates, evidence_checks, first_fetched_at } = history.data;
  const checked = evidence_checks.filter((check) => check.status === "located_in_page_excerpt").length;
  return <div className="page-stack break-anywhere">
    <IdentityLabel value={identity} />
    <p className="small">系统首次抓取 {formatTime(first_fetched_at)}</p>
    <MaterialDetails item={original} />
    {history.data.canonical_url && <p className="small">规范化地址 · {history.data.canonical_url}</p>}
    {can_capture && <button type="button" className="button" disabled={capturing} onClick={() => void capture()}>采集当前原始网页</button>}
    {!!error && <ErrorNotice error={error} />}
    {evidence_checks.length > 0 && <p className="small">当前网页摘录已定位原有引文 {checked}/{evidence_checks.length}</p>}
    {duplicates.length > 0 && <p className="small">相同原始链接 {duplicates.filter((item) => item.reason === "same_original_url").length} 条 · 疑似同内容 {duplicates.filter((item) => item.reason === "possible_same_content").length} 条</p>}
    {versions.length ? <ul className="plain-list">
      {versions.map((version) => <li key={`${version.capture_kind}:${version.sequence}`}>
        <strong>{version.capture_kind === "page" ? "网页" : "来源元数据"}版本 {version.sequence}</strong>
        <p className="small">首次观察 {formatTime(version.first_observed_at)} · 最近观察 {formatTime(version.last_observed_at)}</p>
        <p className="small">变动 · {version.changes.map((key) => changeNames[key] ?? key).join("、") || "记录属性"}</p>
        <MaterialDetails item={version.material} />
      </li>)}
    </ul> : <p className="small muted">暂无可核对的历史观察版本。</p>}
    <Pagination offset={offset} count={versions.length} change={setOffset} />
  </div>;
}
