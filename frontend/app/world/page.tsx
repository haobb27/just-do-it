"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, type FormEvent } from "react";
import { ErrorNotice, Loading, OriginalLink } from "@/components/ui";
import { newsDisplay, words } from "@/lib/i18n";
import { request } from "@/lib/api";
import type { EventOut } from "@/lib/types";
import { useResource } from "@/lib/use-resource";
import { domainName, domainNames, regionName, reviewNames } from "@/lib/world";

interface WorkbenchItem extends EventOut {
  subjects: string[];
  evidence_status: keyof typeof evidenceNames;
  confirmed_links: number;
  review_statuses: (keyof typeof reviewNames)[];
}
interface WorkbenchPage { items: WorkbenchItem[]; total: number; limit: number; offset: number }
interface WorkbenchOptions { sources: { id: string; name: string }[]; regions: string[] }

const evidenceNames = { demo: "测试证据", official_source: "官方来源", unverified: "未经独立核验", missing: "缺少引用" };
const fields = ["q", "domain", "region", "date_from", "date_to", "source_id", "review_status", "sort"] as const;
const domains = Object.entries(domainNames).filter(([key]) => key !== "technology_policy");

function EventCard({ event }: { event: WorkbenchItem }) {
  const news = newsDisplay(event.news);
  const date = event.world?.occurred_on ?? event.world?.published_on ?? event.news.published_at?.slice(0, 10);
  return <article className="card break-anywhere reader-card">
    <div className="item-meta">
      <span>{date ?? "日期未知"}</span>
      {(event.world?.domains ?? [event.domain]).map((domain) => <span key={domain}>{domainName(domain)}</span>)}
      {event.is_demo && <span className="demo-label">测试数据</span>}
      {event.world?.importance && <span>重要程度 {event.world.importance}/5</span>}
    </div>
    <h2><Link className="reader-card-title" href={`/news/${event.news.id}`}>{news.title}</Link></h2>
    {news.title !== event.news.title && <p className="small muted" lang={event.news.translation?.source_language}>{event.news.title}</p>}
    <p>{news.summary || words.emptySummary}</p>
    {!!event.subjects.length && <p className="small">主体 · {event.subjects.join("、")}</p>}
    {!!event.world?.regions?.length && <p className="small">地区 · {event.world.regions.map(regionName).join("、")}</p>}
    <div className="item-meta">
      <span>{event.news.source_name}</span><span>{evidenceNames[event.evidence_status]}</span>
      <span>{event.confirmed_links} 条已确认关联</span>
      <span>{event.review_statuses.map((status) => reviewNames[status]).join("、") || "暂无审核记录"}</span>
      {news.label && <span>{news.label}</span>}
    </div>
    <div className="actions"><Link href={`/news/${event.news.id}`}>阅读详情</Link><Link href={`/events/${event.id}`}>查看事件分析</Link><OriginalLink url={event.news.url}>{words.original}</OriginalLink></div>
  </article>;
}

function Workbench() {
  const search = useSearchParams();
  const router = useRouter();
  const query = new URLSearchParams();
  for (const field of [...fields, "offset"]) {
    const value = search.get(field);
    if (value) query.set(field, value);
  }
  const options = useResource("world-options", (signal) => request<WorkbenchOptions>("/world/workbench/options", { signal }));
  const result = useResource(query.toString(), (signal) => request<WorkbenchPage>(`/world/workbench?${query}`, { signal }));
  const page = result.data;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = new URLSearchParams();
    for (const [field, input] of new FormData(event.currentTarget)) {
      if (typeof input === "string" && input.trim()) next.set(field, input.trim());
    }
    router.push(`/world?${next}`);
  }

  function pageHref(offset: number) {
    const next = new URLSearchParams(query);
    next.set("offset", String(offset));
    return `/world?${next}`;
  }

  return <div className="page-stack">
    <header className="page-heading"><h1>世界事件工作台</h1></header>
    <form className="card world-filters" key={fields.map((field) => query.get(field) ?? "").join("\u0000")} onSubmit={submit}>
      <label className="select-field world-search">搜索事件<input name="q" type="search" maxLength={200}
        defaultValue={query.get("q") ?? ""} placeholder="输入标题、主体或关键词" /></label>
      <label className="select-field">领域<select name="domain" defaultValue={query.get("domain") ?? ""}>
        <option value="">全部领域</option>
        {domains.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        {query.get("domain") === "technology_policy" && <option value="technology_policy">{domainNames.technology_policy}</option>}
      </select></label>
      <label className="select-field">国家或地区<select name="region" defaultValue={query.get("region") ?? ""}>
        <option value="">全部地区</option>
        {[...new Set([...(options.data?.regions ?? []), ...(query.get("region") ? [query.get("region")!] : [])])]
          .map((code) => <option key={code} value={code}>{regionName(code)}</option>)}
      </select></label>
      <label className="select-field">起始日期<input name="date_from" type="date" defaultValue={query.get("date_from") ?? ""} /></label>
      <label className="select-field">结束日期<input name="date_to" type="date" defaultValue={query.get("date_to") ?? ""} /></label>
      <label className="select-field">来源<select name="source_id" key={options.data?.sources.length ?? 0} defaultValue={query.get("source_id") ?? ""}>
        <option value="">全部来源</option>
        {options.data?.sources.map((source) => <option key={source.id} value={source.id}>{source.name}</option>)}
        {query.get("source_id") && !options.data?.sources.some((source) => source.id === query.get("source_id")) &&
          <option value={query.get("source_id")!}>已选来源</option>}
      </select></label>
      <label className="select-field">关联审核状态<select name="review_status" defaultValue={query.get("review_status") ?? ""}>
        <option value="">全部状态</option>
        {Object.entries(reviewNames).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
      </select></label>
      <label className="select-field">排序<select name="sort" defaultValue={query.get("sort") ?? "importance"}>
        <option value="importance">重要程度优先</option><option value="recent">时间从新到旧</option>
      </select></label>
      <div className="actions world-filter-actions"><button className="button button-primary">应用筛选</button>
        <Link href="/world" className="button">重置</Link></div>
    </form>
    {!!options.error && <ErrorNotice title="加载来源与地区失败" error={options.error} retry={options.reload} />}
    {result.loading ? <Loading text="正在读取世界事件…" /> : result.error ? <ErrorNotice error={result.error} retry={result.reload} /> :
      page && <>
        <p className="muted small" role="status">共 {page.total} 条事件</p>
        {page.items.length ? page.items.map((event) => <EventCard key={event.id} event={event} />) : <p>当前页没有符合条件的事件。</p>}
        {(page.offset > 0 || page.offset + page.limit < page.total) && <nav className="actions" aria-label="世界事件分页">
          {page.offset > 0 && <Link className="button" href={pageHref(Math.max(0, page.offset - page.limit))}>{words.prior}</Link>}
          {page.offset + page.limit < page.total && <Link className="button" href={pageHref(page.offset + page.limit)}>{words.next}</Link>}
        </nav>}
      </>}
  </div>;
}

export default function WorldEvents() {
  return <Suspense fallback={<Loading text="正在读取世界事件…" />}><Workbench /></Suspense>;
}
