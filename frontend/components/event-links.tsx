"use client";

import Link from "next/link";
import { relationNames, type EventLink, type LinkEndpoint } from "@/lib/event-links";
import { domainNames } from "@/lib/world";
import { useZh } from "./translation-context";
import { OriginalLink } from "./ui";

const verificationNames = {
  metadata_checked: "主体或日期已核对",
  inference: "推断 · 因果待验证",
  test_case: "测试案例",
};

export default function EventLinkList({ links, heading = "跨事件关联" }: { links?: EventLink[]; heading?: string }) {
  const zh = useZh();
  if (!links?.length) return null;
  return <div className="page-stack"><h3>{heading}</h3><ul className="claim-list">
    {links.map((link) => <li key={link.id} id={`event-link-${link.id}`}>
      <div className="item-meta"><strong>{relationNames[link.relation_type]}</strong><span>{verificationNames[link.verification_status]}</span></div>
      <p>{zh(link.source.title)} {link.relation_type === "shared_subject" ? "与" : "→"} {zh(link.target.title)}</p>
      {link.shared_entity_name && <p className="small">共同主体 · {link.shared_entity_name}</p>}
      <p>{zh(link.reasoning)}</p>
      <ul className="plain-list small muted">{link.uncertainties.map((note) => <li key={note}>{zh(note)}</li>)}</ul>
      <details><summary>查看两端引文与发布时间</summary>
        <Endpoint label="来源事件" side={link.source} />
        <Endpoint label="目标事件" side={link.target} />
        <p className="small muted">关联版本 {link.analysis_version}</p>
      </details>
    </li>)}
  </ul></div>;
}

function Endpoint({ label, side }: { label: string; side: LinkEndpoint }) {
  const zh = useZh();
  return <div className="page-stack">
    <p><strong>{label}</strong> · <Link className="text-link" href={`/events/${side.id}`}>{zh(side.title)}</Link></p>
    <p className="item-meta">{side.domains.map((domain) => domainNames[domain]).join(" · ")} · {side.published_on ?? "公布日期未知"}</p>
    {side.evidence.map((item) => <div key={item.id}>
      <div className="item-meta"><Link className="text-link" href={`/events/${side.id}/analysis#evidence-${item.position + 1}`}>引用 [{item.position + 1}]</Link><OriginalLink url={item.url}>查看原文</OriginalLink></div>
      <blockquote>{item.quote}</blockquote>
    </div>)}
  </div>;
}
