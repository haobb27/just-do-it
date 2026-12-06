"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { formatTime } from "@/lib/format";
import { domainName, regionName, worldEventNames } from "@/lib/world";
import { useResource } from "@/lib/use-resource";
import type { AnalysisResponse, Claim, EntityInput, EventOut } from "@/lib/types";
import { directionLabels, newsDisplay, translateText, words } from "@/lib/i18n";
import { TranslationNotice, TranslationProvider, useTranslations, useZh } from "./translation-context";
import CandidatePanel from "./event-candidates";
import ImpactGraphPanel from "./impact-graph";
import { NewsProvenance } from "./source-provenance";
import { DemoNotice, ErrorNotice, KindBadge, KindLegend, Loading, OriginalLink, SourceLabel } from "./ui";

const entityLabels: Record<EntityInput["entity_type"], string> = {
  company: "公司", product: "产品", technology: "技术", person: "人物", organization: "组织", other: "其他",
};

export default function EventView({ id, showAnalysis = false }: { id: string; showAnalysis?: boolean }) {
  const [linksRevision, setLinksRevision] = useState(0);
  const resource = useResource(`event:${id}:${showAnalysis}`, async (signal) => {
    const [event, analysis] = await Promise.all([
      api.event(id, signal),
      showAnalysis ? api.analysis(id, signal) : Promise.resolve(null),
    ]);
    return { event, analysis };
  });
  const eventPath = `/events/${encodeURIComponent(id)}`;
  const translations = useTranslations(eventPath);
  if (resource.loading) return <div className="page-stack"><Link className="text-link" href="/">← 资讯仪表盘</Link><Loading text={showAnalysis ? "正在加载结构分析与引用…" : "正在加载事件…"} /></div>;
  if (resource.error || !resource.data) return <div className="page-stack"><Link className="text-link" href="/">← 资讯仪表盘</Link><ErrorNotice error={resource.error} retry={resource.reload} title={showAnalysis ? "结构分析加载失败" : "事件加载失败"} /></div>;
  const { event, analysis } = resource.data;
  const originalNews = newsDisplay(event.news);
  const zh = (value: string) => translateText(translations, value);
  return <TranslationProvider value={translations}><div className="page-stack">
    <nav className="breadcrumb" aria-label="面包屑"><Link href="/world">世界事件</Link><span aria-hidden="true">/</span><span>{showAnalysis ? "结构分析" : "事件详情"}</span></nav>
    <header className="event-heading break-anywhere"><div className="item-meta"><span className={event.is_demo ? "demo-label" : "live-label"}>{event.is_demo ? "自编演示" : "真实资讯事件"}</span><span>{(event.world?.domains ?? [event.domain]).map(domainName).join(" · ")}</span><span>整理于 {formatTime(event.created_at)}</span></div><h1>{event.title === event.news.title ? originalNews.title : zh(event.title)}</h1>{event.dossier_id
      ? <Link className="text-link" href={`/dossiers/${event.dossier_id}`}>查看多来源事件档案 →</Link>
      : <p className="muted">关联来源：{event.news.source_name} · <SourceLabel kind={event.news.source_kind} /></p>}</header>
    {event.is_demo && <DemoNotice />}
    <TranslationNotice value={translations} />
    {event.world && <section className="card">
      <p>{worldEventNames[event.world.event_type]} · 信息公布日期 {event.world.published_on}</p>
      {event.world.occurred_on && <p>事件发生日期 {event.world.occurred_on}</p>}
      {!!event.world.regions?.length && <p>国家或地区 · {event.world.regions.map(regionName).join("、")}</p>}
      <p>{event.world.evidence_standard}</p>
      <OriginalLink url={event.world.reference_url}>参考资料</OriginalLink>
    </section>}
    <nav className="event-tabs" aria-label="事件视图"><Link href={eventPath} aria-current={!showAnalysis ? "page" : undefined}>① 研究简报与因果图</Link><Link href={`${eventPath}/analysis`} aria-current={showAnalysis ? "page" : undefined}>结构分析与引用</Link><Link href={`${eventPath}#impacts-heading`}>② 影响传导</Link><Link href={`${eventPath}/scenarios`}>③ 多条件推演</Link><Link href={`${eventPath}/forecasts`}>④ 可验证预测</Link></nav>
    {analysis ? <AnalysisContent response={analysis} /> : <div className="workspace-grid">
      <div className="event-main page-stack">
        <section className="card page-stack" aria-label="纵深推理简报">
          <div>
            <p className="eyebrow">第一步 · 发生了什么与底层逻辑</p>
            <h2>事件纵深简报</h2>
            <p className="body-copy" style={{ marginTop: 8 }}>{event.summary === event.news.summary ? originalNews.summary : zh(event.summary)}</p>
          </div>

          {!!event.prior_events?.length && <div className="notice">
            <strong>关联的历史事件脉络（推理参考背景）</strong>
            <ul className="plain-list small" style={{ marginTop: 6 }}>
              {event.prior_events.map((p) => <li key={p.event_id} style={{ marginTop: 4 }}>
                <span className="muted">{p.date ?? "历史"} · </span>
                <Link className="text-link" href={`/events/${encodeURIComponent(p.event_id)}`}>{p.title}</Link>
                {p.matched_terms?.length ? <span className="muted">（关联：{p.matched_terms.slice(0, 3).join("、")}）</span> : null}
              </li>)}
            </ul>
          </div>}

          {!!event.background_brief?.length && <div>
            <h3>历史背景与主体此前布局</h3>
            <ul className="plain-list" style={{ marginTop: 6 }}>
              {event.background_brief.map((item, idx) => <li key={idx} className="body-copy">• {zh(item)}</li>)}
            </ul>
          </div>}

          {!!event.significance_brief?.length && <div>
            <h3>为什么现在这样做（战略动机与历史连续性）</h3>
            <ul className="plain-list" style={{ marginTop: 6 }}>
              {event.significance_brief.map((item, idx) => <li key={idx} className="body-copy">• {zh(item)}</li>)}
            </ul>
          </div>}

          {!!event.verification_questions?.length && <div className="notice notice-success">
            <strong>接下来可追踪验证的问题（适合转为 M4 预测）</strong>
            <ul className="plain-list small" style={{ marginTop: 6 }}>
              {event.verification_questions.map((q, idx) => <li key={idx}>• {zh(q)}</li>)}
            </ul>
          </div>}

          <div className="actions">
            <Link className="button button-primary" href={`${eventPath}/scenarios`}>进入多条件情景推演 →</Link>
            <Link className="button" href={`${eventPath}/forecasts`}>发起可验证预测 →</Link>
            <Link className="text-link" href={`${eventPath}/analysis`}>查看结构分析与引用 →</Link>
          </div>
        </section>

        <ImpactGraphPanel key={`${id}:${linksRevision}`} eventId={id} />

        <details className="card">
          <summary className="text-link">展开原始资讯、资料版本与跨事件候选（次要参考）</summary>
          <div className="page-stack" style={{ marginTop: 16 }}>
            <CandidatePanel key={id} eventId={id} onAccepted={() => setLinksRevision((revision) => revision + 1)} />
            {!event.is_demo && <NewsProvenance newsId={event.news.id} />}
            <div>
              <p className="eyebrow">原始资讯</p>
              <h3>{originalNews.title}</h3>
              {originalNews.title !== event.news.title && <p className="small muted break-anywhere" lang={event.news.translation?.source_language}>{event.news.title}</p>}
              <div className="item-meta"><span>{event.news.source_name}</span><SourceLabel kind={event.news.source_kind} />{originalNews.label && <span>{originalNews.label}</span>}</div>
              <p className="body-copy">{originalNews.summary || words.emptySummary}</p>
              <dl className="metadata"><div><dt>原文发布时间</dt><dd>{formatTime(event.news.published_at)}</dd></div><div><dt>资讯抓取时间</dt><dd>{formatTime(event.news.fetched_at)}</dd></div></dl>
              <OriginalLink url={event.news.url}>{words.original}</OriginalLink>
            </div>
          </div>
        </details>
      </div>
      <aside className="sidebar">
        <section className="card page-stack">
          <h2>研究流程指引</h2>
          <ol className="plain-list small" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <li><strong>1. 看懂脉络：</strong>核对上方历史背景、动机与原文引文。</li>
            <li><strong>2. 点因果图：</strong>点击左侧因果图节点，查看每条推导机制与反转条件。</li>
            <li><strong>3. 改条件推演：</strong><Link className="text-link" href={`${eventPath}/scenarios`}>进入 M3 情景工作台</Link> 组合多个变量对比推演结果。</li>
            <li><strong>4. 审核与预测：</strong>在 <Link className="text-link" href="/reviews">影响审核队列</Link> 确认路径后，前往 <Link className="text-link" href={`${eventPath}/forecasts`}>M4 预测</Link> 锁定截止时间并等待核验。</li>
          </ol>
        </section>
        <details className="card">
          <summary className="text-link">生成记录与信息类别说明</summary>
          <div className="page-stack" style={{ marginTop: 12 }}>
            <GenerationInfo info={event} />
            <section><h3>信息类别</h3><KindLegend /></section>
          </div>
        </details>
      </aside>
    </div>}
  </div></TranslationProvider>;
}

function GenerationInfo({ info }: { info: EventOut | AnalysisResponse }) {
  return <section className="card"><h2>生成记录</h2>{info.is_demo && <p className="demo-label">自编演示，未调用模型</p>}<dl className="metadata">
    <div><dt>生成方式</dt><dd>{info.is_demo ? "人工编写的演示内容" : info.generation_method === "model" ? "模型结构化分析" : info.generation_method === "curated_official" ? "人工核对官方公告" : info.generation_method}</dd></div>
    <div><dt>模型提供方</dt><dd>{info.is_demo ? "不适用（自编演示）" : info.provider ?? "未提供"}</dd></div>
    <div><dt>模型名称</dt><dd>{info.is_demo ? "不适用（非模型输出）" : info.model_name ?? "未提供"}</dd></div>
    <div><dt>提示词版本</dt><dd>{info.prompt_version}</dd></div>
    <div><dt>生成时间</dt><dd>{formatTime(info.created_at)}</dd></div>
    <div><dt>输入校验哈希</dt><dd className="technical hash">{info.input_hash}</dd></div>
  </dl><p className="small muted">记录用于追溯分析输入与生成配置，不代表内容已获验证。</p></section>;
}

function ClaimContent({ claim, evidenceCount }: { claim: Claim; evidenceCount: number }) {
  const zh = useZh();
  return <><KindBadge kind={claim.kind} /><p className="body-copy">{zh(claim.description)}</p><div className="citation-links">{claim.evidence_indices.length ? claim.evidence_indices.map((index) => index < evidenceCount && index >= 0 ? <a className="text-link" key={index} href={`#evidence-${index + 1}`}>引用 [{index + 1}]</a> : <span className="error-text small" key={index}>引用 [{index + 1}] 不可用</span>) : <span className="small muted">未关联直接引用，请谨慎阅读。</span>}</div></>;
}

export function AnalysisContent({ response }: { response: AnalysisResponse }) {
  const { analysis } = response;
  const zh = useZh();
  useEffect(() => {
    const hash = window.location.hash;
    if (!/^#evidence-\d+$/.test(hash)) return;
    const evidence = document.getElementById(hash.slice(1));
    evidence?.scrollIntoView({ block: "start" });
    evidence?.focus({ preventScroll: true });
  }, [response.event_id]);
  return <>
    {response.is_demo && <p className="notice notice-demo">以下分析为自编演示结构，非模型输出。</p>}
    <div className="notice"><strong>先区分表述，再核对证据</strong><p>{response.dossier_id
      ? "本报告保留各独立来源的原文和时间。出处已经定位，来源的主张仍需核验。"
      : "当前分析依据单一来源的资料，不具备独立核实条件，因此不会自动标为事实。官方声明仍未经独立核验。以下仅分析现有材料，不提供预测。"}</p></div>
    <KindLegend />
    <div className="workspace-grid">
      <div className="event-main page-stack">
        <section className="card"><div className="section-heading"><h2>事件概要</h2><KindBadge kind={analysis.summary_kind} /></div><p className="body-copy">{zh(analysis.summary)}</p>{analysis.summary_evidence_indices?.map(index => <a className="text-link" key={index} href={`#evidence-${index + 1}`}>引用 [{index + 1}] </a>)}</section>
        {([["事件背景", analysis.background], ["为什么值得关注", analysis.significance], ["潜在跨领域影响", analysis.cross_domain]] as const).map(([title, claims]) =>
          !!claims?.length && <section className="card" key={title}><h2>{title}</h2>{claims.map((claim, i) =>
            <div key={i}><ClaimContent claim={claim} evidenceCount={analysis.evidence.length} /></div>)}</section>)}
        {response.dossier_id && (["common", "conflicts"] as const).map(key => <section className="card" key={key}>
          <h2>{key === "common" ? "可比较的共同表述" : "来源分歧与待核验事项"}</h2>
          {response.dossier_comparison?.[key]?.length ? response.dossier_comparison[key].map((group, index) =>
            <div key={index}>{group.explanation && <p>{group.explanation}</p>}<ul className="clean-list">
              {group.observations.map((row, i) => <li key={i}><blockquote>{row.quote}</blockquote><OriginalLink url={row.url}>{row.source}</OriginalLink></li>)}
            </ul></div>) : <p>获准使用的资料中，暂未提取到可直接比较的表述。</p>}
        </section>)}
        {!analysis.cross_domain?.length && <section className="card"><h2>潜在跨领域影响</h2><p>此次分析没有提出有引文支持的跨领域影响。</p></section>}
        {!!analysis.verification_questions?.length && <section className="card"><h2>有待验证的问题</h2><ul>
          {analysis.verification_questions.map((question, i) => <li key={i}>{zh(question)}</li>)}</ul></section>}
        <section className="card"><h2>涉及实体</h2>{analysis.entities.length ? <ul className="entity-list">{analysis.entities.map((entity, index) => <li key={`${entity.name}-${index}`}><strong>{zh(entity.name)}</strong><span className="small muted">{entityLabels[entity.entity_type]}</span></li>)}</ul> : <p className="empty-copy">分析未列出实体。</p>}</section>
        <section className="card"><h2>发生了哪些变化</h2><ol className="claim-list">{analysis.changes.map((claim, index) => <li key={index}><ClaimContent claim={claim} evidenceCount={analysis.evidence.length} /></li>)}</ol></section>
        <section className="card"><h2>材料中的影响关系</h2><p className="small muted">影响方向为本次分析的归类，不表示未来结果。</p>{analysis.impacts.length ? <ul className="claim-list">{analysis.impacts.map((impact, index) => <li key={index}><div className="section-heading"><h3>{zh(impact.target)}</h3><span className="small muted">方向：{directionLabels[impact.direction]}</span></div><ClaimContent claim={impact} evidenceCount={analysis.evidence.length} /></li>)}</ul> : <p className="empty-copy">当前材料未提供足够的影响关系。</p>}</section>
        <section className="card" aria-labelledby="evidence-heading"><h2 id="evidence-heading">引用片段与原文</h2><p className="small muted">引用来自原始材料；不将“被引用”视为“已验证”。</p><ol className="evidence-list">{analysis.evidence.map((evidence, index) => {
          const metadata = response.evidence[index];
          const dossierCitation = response.dossier_citations?.find(item => item.position === index);
          return <li className="evidence-card" id={`evidence-${index + 1}`} key={index} tabIndex={-1}>
            <div className="item-meta"><strong>引用 [{index + 1}]</strong><KindBadge kind={evidence.kind} /><span className="verification-label">{response.is_demo || metadata?.verification_status === "demo" ? "自编演示 · 不适用核验" : "未经独立核验"}</span></div>
            {zh(evidence.quote) !== evidence.quote && <p className="small">机器译文（供阅读） · {zh(evidence.quote)}</p>}
            {dossierCitation && <p className="small muted">{dossierCitation.source_name} · {formatTime(dossierCitation.published_at)} ·
              资料第 {dossierCitation.material_version} 版 · 来源组 {dossierCitation.independence_group} · <OriginalLink url={dossierCitation.permission.terms_url}>许可依据</OriginalLink></p>}
            <blockquote>{evidence.quote}</blockquote><div className="item-footer"><SourceLabel kind={metadata?.source_kind ?? "unknown"} /><OriginalLink url={evidence.url}>查看引用原文</OriginalLink></div><p className="small muted break-anywhere">{evidence.url}</p>
          </li>;
        })}</ol></section>
      </div>
      <aside className="sidebar">
        <section className="card uncertainty-card"><h2>尚不确定的部分</h2>{analysis.uncertainties.length ? <ul className="plain-list">{analysis.uncertainties.map((text, index) => <li key={index}>{zh(text)}</li>)}</ul> : <p>后端未提供不确定性说明，不表示不存在不确定性。</p>}</section>
        <section className="card"><h2>分析限制</h2>{response.limitations.length ? <ul className="plain-list">{response.limitations.map((text, index) => <li key={index}>{zh(text)}</li>)}</ul> : <p>后端未提供额外限制说明。引用内容未经独立核验。</p>}</section>
        <GenerationInfo info={response} />
      </aside>
    </div>
  </>;
}
