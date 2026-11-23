"use client";

import Link from "next/link";
import { useState } from "react";
import { ErrorNotice, Loading, OriginalLink } from "@/components/ui";
import { newsDisplay, words } from "@/lib/i18n";
import { api } from "@/lib/api";
import { useResource } from "@/lib/use-resource";
import { domainNames, worldEventNames } from "@/lib/world";

const PAGE_SIZE = 20;

export default function WorldEvents() {
  const [domain, setDomain] = useState("");
  const [offset, setOffset] = useState(0);
  const result = useResource(`world:${domain}:${offset}`, (signal) => api.worldEvents(domain, offset, signal));
  return <div className="page-stack">
    <header className="page-heading"><h1>世界事件</h1></header>
    <label className="select-field">领域
      <select value={domain} onChange={(change) => { setDomain(change.target.value); setOffset(0); }}>
        <option value="">全部试点</option>
        <option value="technology_policy">{domainNames.technology_policy}</option>
        <option value="macroeconomics">{domainNames.macroeconomics}</option>
      </select>
    </label>
    {result.loading ? <Loading text="正在读取世界事件…" /> : result.error ? <ErrorNotice error={result.error} retry={result.reload} /> :
      result.data?.length ? result.data.map((event) => event.world && <article className="card" key={event.id}>
        <p className="small muted">{event.world.published_on} · {worldEventNames[event.world.event_type]} · {event.world.domains.map((item) => domainNames[item]).join(" · ")}</p>
        <h2><Link href={`/events/${event.id}`}>{event.news.translation?.title_zh ?? event.title}</Link></h2>
        <p>{newsDisplay(event.news).summary || words.emptySummary}</p>
        <div className="item-meta"><span>{event.news.source_name}</span>{newsDisplay(event.news).label && <span>{newsDisplay(event.news).label}</span>}</div>
        <OriginalLink url={event.news.official_url ?? event.news.url}>{words.original}</OriginalLink>
      </article>) : <p>尚无已导入的试点事件。</p>}
    <nav className="actions" aria-label="世界事件分页">
      <button className="button" disabled={offset === 0 || result.loading} onClick={() => setOffset(offset - PAGE_SIZE)}>{words.prior}</button>
      <button className="button" disabled={result.loading || (result.data?.length ?? 0) < PAGE_SIZE} onClick={() => setOffset(offset + PAGE_SIZE)}>{words.next}</button>
    </nav>
  </div>;
}
