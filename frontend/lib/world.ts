export const domainNames = {
  ai: "AI 与科技",
  macroeconomics: "宏观经济",
  technology_policy: "科技产业政策",
  finance: "金融与资本市场",
  international_politics: "国际政治",
  geopolitics: "地缘政治",
  policy_regulation: "政策与监管",
  energy_climate: "能源与气候",
  culture_society: "文化与社会",
} as const;

export type EventDomain = keyof typeof domainNames;

export function domainName(domain: string) {
  const labels: Readonly<Record<string, string>> = domainNames;
  return labels[domain] ?? domain;
}

export const reviewNames = {
  pending: "待审核", accepted: "已确认", rejected: "已拒绝", insufficient_evidence: "证据不足",
} as const;

const regionNames = new Intl.DisplayNames(["zh-CN"], { type: "region" });
export function regionName(code: string) {
  return /^[A-Z]{2}$/.test(code) ? regionNames.of(code) ?? code : code;
}

export const worldEventNames = {
  legislation: "立法与法规",
  monetary_policy: "货币政策",
  statistical_release: "统计发布",
  technology_release: "技术发布",
  market_event: "市场事件",
  diplomatic_event: "外交事件",
  energy_event: "能源事件",
  social_event: "社会事件",
} as const;

export const worldRelationNames = {
  policy_channel: "政策执行路径",
  contextual_association: "背景关联",
  operational_dependency: "观察条件组合",
} as const;

export interface WorldEventInfo {
  domains: EventDomain[];
  event_type: keyof typeof worldEventNames;
  published_on: string;
  evidence_standard: string;
  source_id: string;
  reference_url: string;
  occurred_on?: string;
  regions?: string[];
  keywords?: string[];
  importance?: number;
}

export interface WorldRelationInfo {
  relation_type: keyof typeof worldRelationNames;
  target_domain: EventDomain;
  starts_on: string;
  ends_on: string | null;
  related_event_id: string | null;
}
