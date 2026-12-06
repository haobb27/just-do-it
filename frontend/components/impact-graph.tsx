"use client";

import Link from "next/link";
import { domainNames, worldRelationNames } from "@/lib/world";
import { useEffect, useRef, useState } from "react";
import { directionLabels } from "@/lib/i18n";
import EventLinkList from "./event-links";
import InteractiveCausalGraph from "./causal-graph";
import ImpactReviews from "./impact-reviews";
import { useZh } from "./translation-context";
import { api } from "@/lib/api";
import type { ImpactGraph } from "@/lib/types";
import { useResource } from "@/lib/use-resource";
import { ErrorNotice, KindBadge, Loading, OriginalLink } from "./ui";

const levels = { direct: "直接影响", indirect: "间接推断", unlinked: "起点待补" } as const;

export default function ImpactGraphPanel({ eventId }: { eventId: string }) {
  const graph = useResource(`impacts:${eventId}`, (signal) => api.impacts(eventId, signal));
  const active = useRef<AbortController | null>(null);
  const [building, setBuilding] = useState(false);
  const [buildError, setBuildError] = useState<unknown>(null);
  useEffect(() => () => active.current?.abort(), []);

  async function build() {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBuilding(true);
    setBuildError(null);
    try {
      await api.buildImpacts(eventId, controller.signal);
      if (!controller.signal.aborted) graph.reload();
    } catch (error) {
      if (!controller.signal.aborted) setBuildError(error);
    } finally {
      active.current = null;
      if (!controller.signal.aborted) setBuilding(false);
    }
  }

  return <section className="card" aria-labelledby="impacts-heading">
    <h2 id="impacts-heading">事件影响关系</h2>
    {graph.loading ? <Loading text="正在加载影响关系…" /> : graph.error || !graph.data ?
      <ErrorNotice title="无法读取影响关系" error={graph.error} retry={graph.reload} /> : <>
        {graph.data.can_build && <div className="notice">
          <p>可用已保存的分析整理影响关系。整理过程无需调用模型。</p>
          <button className="button" disabled={building} onClick={build}>{building ? "正在整理…" : "整理影响关系"}</button>
          {!!buildError && <ErrorNotice title="整理影响关系失败" error={buildError} retry={build} />}
        </div>}
        <ImpactGraphContent graph={graph.data} />
        {!!graph.data.impacts.length && <ImpactReviews graph={graph.data} />}
        <EventLinkList links={graph.data.event_links} />
      </>}
  </section>;
}

export function ImpactGraphContent({ graph }: { graph: ImpactGraph }) {
  const zh = useZh();
  useEffect(() => {
    const hash = window.location.hash;
    if (!/^#impact-[a-f0-9-]{36}$/i.test(hash)) return;
    const target = document.getElementById(hash.slice(1));
    target?.scrollIntoView({ block: "start" });
    target?.focus({ preventScroll: true });
  }, [graph]);

  const analysisPath = `/events/${encodeURIComponent(graph.event_id)}/analysis`;
  const evidence = new Map(graph.evidence.map((item) => [item.id, item]));
  const changeIndex = new Map(graph.changes.map((item, index) => [item.id, index + 1]));
  const impactIndex = new Map(graph.impacts.map((item, index) => [item.id, index + 1]));
  const entityById = new Map(graph.entities.map((item) => [item.id, item.name]));

  function citations(ids: string[]) {
    return <div className="citation-links">{ids.map((id) => {
      const item = evidence.get(id);
      return item ? <span className="item-meta" key={id}>
        <Link className="text-link" href={`${analysisPath}#evidence-${item.position + 1}`}>引用 [{item.position + 1}]</Link>
        <OriginalLink url={item.url}>原始来源</OriginalLink>
      </span> : null;
    })}</div>;
  }

  return <div className="page-stack">
    <InteractiveCausalGraph graph={graph} />
    <div className="section-heading"><h3>关键变化</h3><div className="actions">
      <Link className="text-link" href={`/events/${graph.event_id}/scenarios`}>查看假设分支</Link>
      <Link className="text-link" href={`/events/${graph.event_id}/forecasts`}>可验证预测</Link>
    </div></div>
    {graph.changes.length ? <ol className="claim-list">{graph.changes.map((change) =>
      <li id={`change-${change.id}`} key={change.id} tabIndex={-1}>
        <KindBadge kind={change.kind} /><p className="body-copy">{zh(change.description)}</p>
        {citations(change.evidence_ids)}
        {!graph.can_build && <Link className="text-link" href={`/events/${graph.event_id}/scenarios?change=${change.id}`}>创建假设</Link>}
      </li>,
    )}</ol> : <p className="muted">当前事件没有已保存的关键变化。</p>}
    <h3>可能后果</h3>
    {graph.impacts.length ? <ol className="claim-list">{graph.impacts.map((impact) =>
      <li id={`impact-${impact.id}`} key={impact.id} tabIndex={-1}>
        <div className="section-heading"><h4>{zh(impact.target_entity_id ? entityById.get(impact.target_entity_id) ?? impact.target : impact.target)}</h4><KindBadge kind={impact.kind} /></div>
        <p className="small muted">{levels[impact.level]} · {directionLabels[impact.direction]}</p>
        <div className="citation-links">
          {impact.change_ids.map((id) => <a className="text-link" href={`#change-${id}`} key={id}>变化 {changeIndex.get(id)}</a>)}
          {impact.parent_ids.map((id) => <a className="text-link" href={`#impact-${id}`} key={id}>上游影响 {impactIndex.get(id)}</a>)}
        </div>
        {impact.world && <p className="small muted">{worldRelationNames[impact.world.relation_type]} · {domainNames[impact.world.target_domain]} · 研判窗口 {impact.world.starts_on} 至 {impact.world.ends_on ?? "待定"}</p>}
        {impact.world?.related_event_id && <Link className="text-link" href={`/events/${impact.world.related_event_id}`}>查看关联事件及原文</Link>}
        <p className="body-copy">{zh(impact.description)}</p>
        <p className="small">推理依据 · {zh(impact.reasoning)}</p>
        {citations(impact.evidence_ids)}
        <ul className="plain-list small muted">{impact.uncertainties.map((note) => <li key={note}>{zh(note)}</li>)}</ul>
      </li>,
    )}</ol> : !graph.can_build && <p className="muted">目前没有已保存的影响关系。</p>}
  </div>;
}
