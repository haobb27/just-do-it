import type { NewsOut } from "./types";

export const directionLabels = {
  positive: "正向", negative: "负向", mixed: "混合", unknown: "方向不明",
} as const;

export const translationLabels = {
  translated: "简体中文 · 机器译文",
  pending: "等待翻译 · 显示原文",
  failed: "翻译未完成 · 显示原文",
  original_zh: "中文原文",
  unsupported: "原文语言暂未支持",
} as const;

export const words = {
  original: "查看原文",
  emptySummary: "来源未提供摘要，请阅读原文。",
  prior: "上一页",
  next: "下一页",
  brier: "布里尔分数",
};

const feedErrors: Record<string, string> = {
  FEED_RATE_LIMITED: "该来源暂时限流。",
  FEED_TIMEOUT: "该来源连接超时。",
  FEED_NETWORK_ERROR: "无法连接该来源。",
  FEED_HTTP_ERROR: "上游服务暂时异常。",
};

export function feedErrorText(value: string | null): string {
  if (!value) return "来源抓取失败，请重试。";
  const match = value.match(/^([A-Z_]+)(?::\s*(.*))?$/);
  return match ? match[2] || feedErrors[match[1]] || "来源抓取失败，请重试。" : value;
}

export function providerLabel(value: string): string {
  const labels: Record<string, string> = {
    "local-llama": "本机模型", "qoder-sdk": "Qoder 模型接口", "openai-compatible": "OpenAI 兼容接口", disabled: "已停用",
  };
  return labels[value] ?? value;
}

export interface TextTranslations {
  translated: Record<string, string>;
  pending: number;
  failed: number;
}

export function newsDisplay(news: NewsOut) {
  return {
    title: news.translation?.title_zh ?? news.title,
    summary: news.translation?.summary_zh ??
      (news.translation?.summary_status && news.translation.summary_status !== "original_zh" ? "" : news.summary),
    label: news.translation?.method === "synthetic-fixture" ? "测试译文" : news.translation && translationLabels[news.translation.status],
  };
}

export function translateText(map: TextTranslations | undefined, original: string): string {
  return map && Object.hasOwn(map.translated, original) ? map.translated[original] : original;
}
