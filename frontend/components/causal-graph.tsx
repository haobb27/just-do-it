"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { directionLabels } from "@/lib/i18n";
import type { ImpactGraph } from "@/lib/types";
import { useZh } from "./translation-context";
import { OriginalLink } from "./ui";

type ImpactNode = ImpactGraph["impacts"][number];

const DIRECTION_STYLE: Record<string, { border: string; bg: string; badge: string }> = {
  positive: { border: "#0f766e", bg: "#f0fdfa", badge: "#0f766e" },
  negative: { border: "#b91c1c", bg: "#fef2f2", badge: "#b91c1c" },
  mixed: { border: "#b45309", bg: "#fffbeb", badge: "#b45309" },
  unknown: { border: "#475569", bg: "#f8fafc", badge: "#475569" },
};

function clip(text: string, max: number) {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

export default function InteractiveCausalGraph({ graph }: { graph: ImpactGraph }) {
  const zh = useZh();
  const [selectedId, setSelectedId] = useState<string>(graph.impacts[0]?.id ?? graph.changes[0]?.id ?? "");

  const directImpacts = useMemo(() => graph.impacts.filter((i) => i.level !== "indirect"), [graph.impacts]);
  const indirectImpacts = useMemo(() => graph.impacts.filter((i) => i.level === "indirect"), [graph.impacts]);
  const hasIndirect = indirectImpacts.length > 0;

  const entityById = useMemo(() => new Map(graph.entities.map((e) => [e.id, e.name])), [graph.entities]);
  const evidenceById = useMemo(() => new Map(graph.evidence.map((e) => [e.id, e])), [graph.evidence]);
  const changeById = useMemo(() => new Map(graph.changes.map((c) => [c.id, c])), [graph.changes]);
  const impactById = useMemo(() => new Map(graph.impacts.map((i) => [i.id, i])), [graph.impacts]);

  // Compute node positions for clean 2- or 3-column SVG layout
  const layout = useMemo(() => {
    const colW = 230;
    const nodeH = 74;
    const gapY = 20;
    const padX = 16;
    const padY = 40;
    const colGap = hasIndirect ? 76 : 120;
    const xChange = padX;
    const xDirect = padX + colW + colGap;
    const xIndirect = padX + (colW + colGap) * 2;

    const coords = new Map<string, { x: number; y: number; w: number; h: number }>();
    graph.changes.forEach((c, idx) => coords.set(c.id, { x: xChange, y: padY + idx * (nodeH + gapY), w: colW, h: nodeH }));
    directImpacts.forEach((i, idx) => coords.set(i.id, { x: xDirect, y: padY + idx * (nodeH + gapY), w: colW, h: nodeH }));
    indirectImpacts.forEach((i, idx) => coords.set(i.id, { x: xIndirect, y: padY + idx * (nodeH + gapY), w: colW, h: nodeH }));

    const maxRows = Math.max(graph.changes.length, directImpacts.length, indirectImpacts.length, 1);
    const width = hasIndirect ? xIndirect + colW + padX : xDirect + colW + padX;
    const height = padY + maxRows * (nodeH + gapY) + 12;

    const edges: { id: string; from: string; to: string; kind: "change" | "parent" }[] = [];
    for (const imp of graph.impacts) {
      if (imp.parent_ids.length > 0) {
        for (const pid of imp.parent_ids) {
          if (coords.has(pid)) edges.push({ id: `${pid}->${imp.id}`, from: pid, to: imp.id, kind: "parent" });
        }
      } else {
        for (const cid of imp.change_ids) {
          if (coords.has(cid)) edges.push({ id: `${cid}->${imp.id}`, from: cid, to: imp.id, kind: "change" });
        }
      }
    }
    return { coords, edges, width, height, xChange, xDirect, xIndirect, colW };
  }, [graph.changes, graph.impacts, directImpacts, indirectImpacts, hasIndirect]);

  // Highlight full upstream + downstream chain of selected node
  const highlighted = useMemo(() => {
    const nodes = new Set<string>();
    if (!selectedId) return nodes;
    nodes.add(selectedId);
    // Walk upstream
    const upQueue = [selectedId];
    while (upQueue.length) {
      const cur = upQueue.pop()!;
      for (const e of layout.edges) {
        if (e.to === cur && !nodes.has(e.from)) {
          nodes.add(e.from);
          upQueue.push(e.from);
        }
      }
    }
    // Walk downstream
    const downQueue = [selectedId];
    while (downQueue.length) {
      const cur = downQueue.pop()!;
      for (const e of layout.edges) {
        if (e.from === cur && !nodes.has(e.to)) {
          nodes.add(e.to);
          downQueue.push(e.to);
        }
      }
    }
    return nodes;
  }, [selectedId, layout.edges]);

  if (!graph.changes.length && !graph.impacts.length) return null;

  const selectedImpact: ImpactNode | undefined = impactById.get(selectedId);
  const selectedChange = changeById.get(selectedId);
  const targetName = (imp: ImpactNode) => zh(imp.target_entity_id ? entityById.get(imp.target_entity_id) ?? imp.target : imp.target);
  const primaryChangeId = selectedImpact?.change_ids[0] ?? selectedChange?.id ?? graph.changes[0]?.id;

  return <div className="page-stack" aria-label="交互式因果推导网络图">
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
      <p className="small muted">点击图中任意节点，高亮它的完整上下游因果链并透视底层推理逻辑。</p>
      <div className="actions small">
        <span style={{ color: "#0f766e" }}>● 正向</span>
        <span style={{ color: "#b91c1c" }}>● 负向</span>
        <span style={{ color: "#b45309" }}>● 混合</span>
        <span style={{ color: "#475569" }}>● 待定</span>
      </div>
    </div>

    <div style={{ overflowX: "auto", background: "#f8fafc", border: "1px solid var(--line)", borderRadius: 8, padding: 8 }}>
      <svg width={layout.width} height={layout.height} viewBox={`0 0 ${layout.width} ${layout.height}`} role="img" aria-label="事件因果传导图谱" style={{ display: "block", minWidth: layout.width }}>
        <defs>
          <marker id="fl-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 0 1 L 10 5 L 0 9 z" fill="#94a3b8" />
          </marker>
          <marker id="fl-arrow-active" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M 0 1 L 10 5 L 0 9 z" fill="#177a86" />
          </marker>
        </defs>

        <text x={layout.xChange} y={22} fontSize="12" fontWeight="700" fill="#193d6d">① 本次核心变化（{graph.changes.length}）</text>
        <text x={layout.xDirect} y={22} fontSize="12" fontWeight="700" fill="#193d6d">② 一阶直接影响（{directImpacts.length}）</text>
        {hasIndirect && <text x={layout.xIndirect} y={22} fontSize="12" fontWeight="700" fill="#193d6d">③ 二阶间接传导（{indirectImpacts.length}）</text>}

        {layout.edges.map((edge) => {
          const from = layout.coords.get(edge.from)!;
          const to = layout.coords.get(edge.to)!;
          const x1 = from.x + from.w;
          const y1 = from.y + from.h / 2;
          const x2 = to.x;
          const y2 = to.y + to.h / 2;
          const midX = (x1 + x2) / 2;
          const active = highlighted.has(edge.from) && highlighted.has(edge.to);
          return <path
            key={edge.id}
            d={`M ${x1} ${y1} C ${midX} ${y1}, ${midX} ${y2}, ${x2} ${y2}`}
            fill="none"
            stroke={active ? "#177a86" : "#cbd5e1"}
            strokeWidth={active ? 2.5 : 1.5}
            strokeDasharray={edge.kind === "parent" ? "5 3" : undefined}
            markerEnd={active ? "url(#fl-arrow-active)" : "url(#fl-arrow)"}
          />;
        })}

        {graph.changes.map((c, idx) => {
          const pos = layout.coords.get(c.id)!;
          const isSelected = selectedId === c.id;
          const inChain = highlighted.has(c.id);
          return <g key={c.id} onClick={() => setSelectedId(c.id)} style={{ cursor: "pointer", opacity: inChain ? 1 : 0.45 }}>
            <rect x={pos.x} y={pos.y} width={pos.w} height={pos.h} rx={7} fill="#edf2fa" stroke={isSelected ? "#177a86" : "#193d6d"} strokeWidth={isSelected ? 2.5 : 1.2} />
            <text x={pos.x + 10} y={pos.y + 20} fontSize="11" fontWeight="700" fill="#193d6d">变化 {idx + 1}</text>
            <foreignObject x={pos.x + 10} y={pos.y + 24} width={pos.w - 20} height={pos.h - 28}>
              <div style={{ fontSize: 12, lineHeight: 1.35, color: "#22364e", overflow: "hidden" }}>{clip(zh(c.description), 40)}</div>
            </foreignObject>
          </g>;
        })}

        {graph.impacts.map((imp) => {
          const pos = layout.coords.get(imp.id);
          if (!pos) return null;
          const isSelected = selectedId === imp.id;
          const inChain = highlighted.has(imp.id);
          const style = DIRECTION_STYLE[imp.direction] ?? DIRECTION_STYLE.unknown;
          return <g key={imp.id} onClick={() => setSelectedId(imp.id)} style={{ cursor: "pointer", opacity: inChain ? 1 : 0.45 }}>
            <rect x={pos.x} y={pos.y} width={pos.w} height={pos.h} rx={7} fill={style.bg} stroke={isSelected ? "#177a86" : style.border} strokeWidth={isSelected ? 2.5 : 1.3} />
            <text x={pos.x + 10} y={pos.y + 19} fontSize="11" fontWeight="700" fill={style.badge}>{clip(targetName(imp), 15)} · {directionLabels[imp.direction]}</text>
            <foreignObject x={pos.x + 10} y={pos.y + 24} width={pos.w - 20} height={pos.h - 28}>
              <div style={{ fontSize: 12, lineHeight: 1.35, color: "#22364e", overflow: "hidden" }}>{clip(zh(imp.description), 42)}</div>
            </foreignObject>
          </g>;
        })}
      </svg>
    </div>

    {selectedImpact && <div className="notice" aria-label="底层推理透视面板">
      <div className="section-heading" style={{ marginBottom: 8 }}>
        <div>
          <p className="eyebrow" style={{ marginBottom: 2 }}>底层推导逻辑透视 · {selectedImpact.level === "indirect" ? "二阶间接传导" : "一阶直接影响"}</p>
          <h3>{targetName(selectedImpact)}（{directionLabels[selectedImpact.direction]}）：{zh(selectedImpact.description)}</h3>
        </div>
      </div>

      {selectedImpact.change_ids.length > 0 && <p className="small">
        <strong>触发起点：</strong>
        {selectedImpact.change_ids.map((cid) => zh(changeById.get(cid)?.description ?? cid)).join("；")}
      </p>}
      {selectedImpact.parent_ids.length > 0 && <p className="small">
        <strong>依赖上游传导：</strong>
        {selectedImpact.parent_ids.map((pid) => {
          const parent = impactById.get(pid);
          return parent ? `${targetName(parent)}（${zh(parent.description)}）` : pid;
        }).join("；")}
      </p>}
      <p><strong>为什么这样推（底层机制）：</strong>{zh(selectedImpact.reasoning)}</p>

      {selectedImpact.uncertainties.length > 0 && <div style={{ marginTop: 8 }}>
        <strong className="small">反转条件与不确定性（可在 M3 中改条件推演）：</strong>
        <ul className="plain-list small muted">
          {selectedImpact.uncertainties.map((u, idx) => <li key={idx}>• {zh(u)}</li>)}
        </ul>
      </div>}

      {selectedImpact.evidence_ids.length > 0 && <div style={{ marginTop: 8 }}>
        <strong className="small">直接原文依据：</strong>
        {selectedImpact.evidence_ids.map((eid) => {
          const ev = evidenceById.get(eid);
          return ev ? <div key={eid} className="small" style={{ marginTop: 4 }}>
            <blockquote style={{ margin: "4px 0", paddingLeft: 10, borderLeft: "2px solid #9ab0c9" }}>{ev.quote}</blockquote>
            <OriginalLink url={ev.url}>查看原文</OriginalLink>
          </div> : null;
        })}
      </div>}

      <div className="actions" style={{ marginTop: 14 }}>
        {!graph.can_build && primaryChangeId && <Link className="button button-primary" href={`/events/${encodeURIComponent(graph.event_id)}/scenarios?change=${encodeURIComponent(primaryChangeId)}`}>修改此条件做情景推演 →</Link>}
        <Link className="button" href={`/events/${encodeURIComponent(graph.event_id)}/forecasts`}>基于此路径建可验证预测 →</Link>
        <Link className="text-link" href="/reviews">去审核队列裁决</Link>
      </div>
    </div>}

    {selectedChange && <div className="notice" aria-label="变化起点透视面板">
      <p className="eyebrow" style={{ marginBottom: 2 }}>核心变化起点</p>
      <h3>{zh(selectedChange.description)}</h3>
      <div className="actions" style={{ marginTop: 12 }}>
        {!graph.can_build && <Link className="button button-primary" href={`/events/${encodeURIComponent(graph.event_id)}/scenarios?change=${encodeURIComponent(selectedChange.id)}`}>假设此变化未发生或改期（M3 推演）→</Link>}
        <Link className="button" href={`/events/${encodeURIComponent(graph.event_id)}/forecasts`}>进入 M4 预测 →</Link>
      </div>
    </div>}
  </div>;
}
