import Link from "next/link";
import { ApiError, errorMessage } from "@/lib/api";
import { kindLabels, safeUrl, sourceKindLabel } from "@/lib/format";
import type { KnowledgeKind } from "@/lib/types";

export function ErrorNotice({ error, retry, title = "请求未完成" }: { error: unknown; retry?: () => void; title?: string }) {
  return (
    <div className="notice notice-error" role="alert">
      <strong>{title}</strong>
      <p>{errorMessage(error)}</p>
      {error instanceof ApiError && <p className="small technical">错误代码：{error.code}{error.requestId ? ` · 请求编号：${error.requestId}` : ""}</p>}
      <div className="actions">
        {retry && <button className="button button-danger" onClick={retry}>重试</button>}
        {error instanceof ApiError && error.status === 404 && <Link className="text-link" href="/">返回资讯仪表盘</Link>}
      </div>
    </div>
  );
}

export function Loading({ text = "正在加载…" }: { text?: string }) {
  return <div className="loading-state" role="status" aria-live="polite"><span className="loading-mark" aria-hidden="true" />{text}</div>;
}

export function KindBadge({ kind }: { kind: KnowledgeKind }) {
  return <span className={`kind-badge kind-${kind}`}>{kindLabels[kind]}</span>;
}

export function SourceLabel({ kind }: { kind: string }) {
  return <span className="source-label">{sourceKindLabel(kind)}</span>;
}

export function OriginalLink({ url, children = "阅读原文" }: { url: string; children?: React.ReactNode }) {
  const href = safeUrl(url);
  return href ? <a className="text-link external-link" href={href} target="_blank" rel="noopener noreferrer">{children}<span aria-hidden="true"> ↗</span><span className="sr-only">（新窗口）</span></a> : <span className="muted small">原文链接不可用</span>;
}

export function DemoNotice() {
  return <div className="notice notice-demo"><strong>自编演示 · 非实时资讯 · 非模型输出</strong><p>此内容仅用于展示事件与分析结构，不代表真实发生的事件，也不会调用模型重新分析。</p></div>;
}

export function KindLegend() {
  return <div className="legend" aria-label="信息类别说明">
    <span><KindBadge kind="fact" />预留类别，本阶段不自动判定</span>
    <span><KindBadge kind="official_statement" />发布方的声明</span>
    <span><KindBadge kind="media_report" />媒体提供的信息</span>
    <span><KindBadge kind="inference" />基于材料的推断</span>
    <span><KindBadge kind="assumption" />尚未证实的前提</span>
  </div>;
}
