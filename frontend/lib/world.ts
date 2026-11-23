export const domainNames = {
  ai: "AI 行业",
  macroeconomics: "宏观经济与经济政策",
  technology_policy: "科技产业政策",
} as const;

export type EventDomain = keyof typeof domainNames;

export const worldEventNames = {
  legislation: "立法与法规",
  monetary_policy: "货币政策",
  statistical_release: "统计发布",
  technology_release: "技术发布",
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
}

export interface WorldRelationInfo {
  relation_type: keyof typeof worldRelationNames;
  target_domain: EventDomain;
  starts_on: string;
  ends_on: string | null;
  related_event_id: string | null;
}
