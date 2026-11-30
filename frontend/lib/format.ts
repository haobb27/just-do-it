import type { KnowledgeKind } from "./types";

export const kindLabels: Record<KnowledgeKind, string> = {
  fact: "事实",
  official_statement: "官方声明",
  media_report: "媒体报道",
  inference: "推断",
  assumption: "假设",
};

export function formatTime(value: string | null): string {
  if (!value) return "时间未提供";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "时间无效";
  return new Intl.DateTimeFormat("zh-CN", {
    dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Shanghai", hour12: false,
  }).format(date);
}

export function safeUrl(value: string): string | undefined {
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) ? url.href : undefined;
  } catch { return undefined; }
}

export function sourceKindLabel(kind: string): string {
  if (kind === "official") return "官方来源";
  if (kind === "demo") return "演示来源";
  if (kind === "media") return "媒体来源";
  if (kind === "aggregator") return "第三方聚合索引";
  if (kind === "index") return "第三方索引";
  if (kind === "repost") return "转载来源";
  if (kind === "publisher") return "发布平台 / 社区作者";
  if (kind === "research") return "研究来源 / 预印本";
  if (kind === "community") return "社区来源";
  if (!kind || kind === "unknown") return "来源性质未标注";
  return `来源类型：${kind}`;
}
