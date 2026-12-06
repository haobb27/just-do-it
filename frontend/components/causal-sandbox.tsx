"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
  useEdgesState,
  useNodesState,
} from "@xyflow/react";
import { api } from "@/lib/api";
import { directionLabels } from "@/lib/i18n";
import type { ConditionInput } from "@/lib/scenario-types";
import type { EventOut, ImpactGraph, PriorEventRef } from "@/lib/types";
import { useZh } from "./translation-context";
import { ErrorNotice, OriginalLink } from "./ui";

type SimChoice = "occurs" | "not_occurs" | "timing";
type SimImpactState = "unchanged" | "removed" | "unresolved";
type ImpactNode = ImpactGraph["impacts"][number];

interface SandboxNodeData extends Record<string, unknown> {
  kind: "prior" | "change" | "impact" | "forecast";
  eyebrow: string;
  badge?: string;
  title: string;
  body: string;
  direction?: string;
  selected?: boolean;
  dimmed?: boolean;
  simState?: SimImpactState;
  simMode?: boolean;
  simChoice?: SimChoice;
  onSimChoice?: (choice: SimChoice) => void;
}

function SandboxCardNode({ data }: NodeProps<Node<SandboxNodeData>>) {
  const classes = [
    "fl-node",
    data.kind === "prior" ? "fl-prior" : "",
    data.kind === "change" ? "fl-change" : "",
    data.kind === "forecast" ? "fl-forecast" : "",
    data.kind === "impact" ? `fl-${data.direction ?? "unknown"}` : "",
    data.selected ? "is-selected" : "",
    data.dimmed ? "is-dimmed" : "",
    data.simState === "removed" ? "sim-removed" : "",
    data.simState === "unresolved" ? "sim-unresolved" : "",
  ].filter(Boolean).join(" ");

  return (
    <div className={classes}>
      {data.kind !== "prior" && <Handle type="target" position={Position.Left} style={{ background: "#475569", border: 0, width: 7, height: 7 }} />}
      <div className="fl-node-eyebrow">
        <span>{data.eyebrow}</span>
        {data.badge && <span style={{ color: data.simState === "removed" ? "#fb7185" : data.simState === "unresolved" ? "#fbbf24" : "#7dd3fc" }}>{data.badge}</span>}
      </div>
      <div className="fl-node-title">{data.title}</div>
      {data.body && <div className="fl-node-body">{data.body}</div>}
      {data.kind === "change" && data.simMode && data.onSimChoice && (
        <div className="fl-sim-toggles" onClick={(e) => e.stopPropagation()}>
          <button type="button" aria-pressed={data.simChoice === "occurs"} onClick={() => data.onSimChoice?.("occurs")}>发生</button>
          <button type="button" aria-pressed={data.simChoice === "not_occurs"} onClick={() => data.onSimChoice?.("not_occurs")}>未发生</button>
          <button type="button" aria-pressed={data.simChoice === "timing"} onClick={() => data.onSimChoice?.("timing")}>改期</button>
        </div>
      )}
      {data.kind !== "forecast" && <Handle type="source" position={Position.Right} style={{ background: "#6366f1", border: 0, width: 7, height: 7 }} />}
    </div>
  );
}

const NODE_TYPES = { sandboxCard: SandboxCardNode };
const EMPTY_SIM_STATES: Record<string, SimImpactState> = {};

function simulateGraph(
  graph: ImpactGraph,
  simChoices: Record<string, SimChoice>,
): Record<string, SimImpactState> {
  const result: Record<string, SimImpactState> = {};
  const impactsById = new Map(graph.impacts.map((i) => [i.id, i]));
  const visiting = new Set<string>();

  function evalImpact(id: string): SimImpactState {
    if (result[id]) return result[id];
    if (visiting.has(id)) return "unresolved";
    visiting.add(id);
    const imp = impactsById.get(id);
    if (!imp) return "unchanged";

    const parentStates = imp.parent_ids.map((pid) => evalImpact(pid));
    const changeChoices = imp.change_ids.map((cid) => simChoices[cid] ?? "occurs");

    let state: SimImpactState = "unchanged";
    if (imp.parent_ids.length > 0) {
      if (parentStates.every((s) => s === "removed")) state = "removed";
      else if (parentStates.some((s) => s !== "unchanged")) state = "unresolved";
    }
    if (state !== "removed" && changeChoices.length > 0) {
      if (changeChoices.every((c) => c === "not_occurs") && imp.parent_ids.length === 0) {
        state = "removed";
      } else if (changeChoices.some((c) => c === "timing" || c === "not_occurs")) {
        state = "unresolved";
      }
    }
    visiting.delete(id);
    result[id] = state;
    return state;
  }

  for (const imp of graph.impacts) evalImpact(imp.id);
  return result;
}

export default function CausalSandbox({ event, graph }: { event: EventOut; graph: ImpactGraph }) {
  const zh = useZh();
  const zhRef = useRef(zh);
  zhRef.current = zh;
  const [selectedId, setSelectedId] = useState<string>("");
  const [drawerOpen, setDrawerOpen] = useState(true);
  const [simMode, setSimMode] = useState(false);
  const [simChoices, setSimChoices] = useState<Record<string, SimChoice>>({});
  const [simDate, setSimDate] = useState("2027-03-01");
  const [savingBranch, setSavingBranch] = useState(false);
  const [savedBranchId, setSavedBranchId] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<unknown>(null);

  const entityById = useMemo(() => new Map(graph.entities.map((e) => [e.id, e.name])), [graph.entities]);
  const evidenceById = useMemo(() => new Map(graph.evidence.map((e) => [e.id, e])), [graph.evidence]);
  const changeById = useMemo(() => new Map(graph.changes.map((c) => [c.id, c])), [graph.changes]);
  const impactById = useMemo(() => new Map(graph.impacts.map((i) => [i.id, i])), [graph.impacts]);
  const priorById = useMemo(() => new Map((event.prior_events ?? []).map((p) => [`prior:${p.event_id}`, p])), [event.prior_events]);
  const targetName = useCallback(
    (imp: ImpactNode) => zhRef.current(imp.target_entity_id ? entityById.get(imp.target_entity_id) ?? imp.target : imp.target),
    [entityById],
  );

  const simStates = useMemo(() => (simMode ? simulateGraph(graph, simChoices) : EMPTY_SIM_STATES), [graph, simChoices, simMode]);
  const hasSimEdits = useMemo(() => Object.values(simChoices).some((v) => v !== "occurs"), [simChoices]);

  // Build structural adjacency list for chain highlighting
  const rawEdges = useMemo(() => {
    const list: { id: string; source: string; target: string; kind: "prior" | "change" | "parent" | "forecast" }[] = [];
    const priors = (event.prior_events ?? []).slice(0, 4);
    const firstChange = graph.changes[0];
    if (firstChange) {
      for (const p of priors) {
        list.push({ id: `e-prior-${p.event_id}`, source: `prior:${p.event_id}`, target: firstChange.id, kind: "prior" });
      }
    }
    for (const imp of graph.impacts) {
      if (imp.parent_ids.length > 0) {
        for (const pid of imp.parent_ids) {
          list.push({ id: `e-${pid}-${imp.id}`, source: pid, target: imp.id, kind: "parent" });
        }
      } else {
        for (const cid of imp.change_ids) {
          list.push({ id: `e-${cid}-${imp.id}`, source: cid, target: imp.id, kind: "change" });
        }
      }
    }
    const leaves = graph.impacts.filter((imp) => !graph.impacts.some((other) => other.parent_ids.includes(imp.id)));
    const anchorLeaf = leaves[0] ?? graph.impacts[0];
    if (anchorLeaf) {
      (event.verification_questions ?? []).slice(0, 3).forEach((_, idx) => {
        list.push({ id: `e-vq-${idx}`, source: anchorLeaf.id, target: `forecast:${idx}`, kind: "forecast" });
      });
    }
    return list;
  }, [event.prior_events, event.verification_questions, graph.changes, graph.impacts]);

  const highlighted = useMemo(() => {
    const set = new Set<string>();
    if (!selectedId) return set;
    set.add(selectedId);
    const up = [selectedId];
    while (up.length) {
      const cur = up.pop()!;
      for (const e of rawEdges) {
        if (e.target === cur && !set.has(e.source)) { set.add(e.source); up.push(e.source); }
      }
    }
    const down = [selectedId];
    while (down.length) {
      const cur = down.pop()!;
      for (const e of rawEdges) {
        if (e.source === cur && !set.has(e.target)) { set.add(e.target); down.push(e.target); }
      }
    }
    return set;
  }, [selectedId, rawEdges]);

  const setChangeChoice = useCallback((changeId: string, choice: SimChoice) => {
    setSimChoices((prev) => ({ ...prev, [changeId]: choice }));
    setSavedBranchId(null);
    setSaveError(null);
  }, []);

  const computedGraph = useMemo(() => {
    const priors = (event.prior_events ?? []).slice(0, 4);
    const direct = graph.impacts.filter((i) => i.level !== "indirect");
    const indirect = graph.impacts.filter((i) => i.level === "indirect");
    const forecasts = (event.verification_questions ?? []).slice(0, 3);

    const colGap = 310;
    const rowGap = 152;
    let col = 0;
    const xPrior = priors.length ? col++ * colGap : 0;
    const xChange = col++ * colGap;
    const xDirect = col++ * colGap;
    const xIndirect = indirect.length ? col++ * colGap : xDirect;
    const xForecast = forecasts.length ? col++ * colGap : xIndirect;

    const nodes: Node<SandboxNodeData>[] = [];
    const dim = (id: string) => Boolean(selectedId && !highlighted.has(id));

    priors.forEach((p, idx) => {
      const id = `prior:${p.event_id}`;
      nodes.push({
        id,
        type: "sandboxCard",
        position: { x: xPrior, y: idx * rowGap + 20 },
        data: {
          kind: "prior",
          eyebrow: `历史脉络 · ${p.date ?? "过往"}`,
          title: p.title,
          body: p.summary,
          selected: selectedId === id,
          dimmed: dim(id),
        },
      });
    });

    graph.changes.forEach((c, idx) => {
      const choice = simChoices[c.id] ?? "occurs";
      nodes.push({
        id: c.id,
        type: "sandboxCard",
        position: { x: xChange, y: idx * (rowGap + 18) + 20 },
        data: {
          kind: "change",
          eyebrow: `核心变化 ${idx + 1}`,
          badge: simMode ? (choice === "occurs" ? "保持发生" : choice === "not_occurs" ? "假设未发生" : `改期 ${simDate}`) : "起点",
          title: zhRef.current(c.description),
          body: "",
          selected: selectedId === c.id,
          dimmed: dim(c.id),
          simMode,
          simChoice: choice,
          onSimChoice: (next) => setChangeChoice(c.id, next),
        },
      });
    });

    const pushImpact = (imp: ImpactNode, x: number, idx: number, levelText: string) => {
      const sState = simMode ? simStates[imp.id] : undefined;
      const badgeText = sState === "removed" ? "此情景失效" : sState === "unresolved" ? "条件变动待定" : directionLabels[imp.direction];
      nodes.push({
        id: imp.id,
        type: "sandboxCard",
        position: { x, y: idx * rowGap + 20 },
        data: {
          kind: "impact",
          eyebrow: levelText,
          badge: badgeText,
          title: targetName(imp),
          body: zhRef.current(imp.description),
          direction: imp.direction,
          selected: selectedId === imp.id,
          dimmed: dim(imp.id),
          simState: sState,
        },
      });
    };

    direct.forEach((imp, idx) => pushImpact(imp, xDirect, idx, "一阶直接影响"));
    indirect.forEach((imp, idx) => pushImpact(imp, xIndirect, idx, "二阶间接传导"));

    forecasts.forEach((q, idx) => {
      const id = `forecast:${idx}`;
      nodes.push({
        id,
        type: "sandboxCard",
        position: { x: xForecast, y: idx * rowGap + 20 },
        data: {
          kind: "forecast",
          eyebrow: `可验证命题 ${idx + 1}`,
          badge: "M4 靶点",
          title: zhRef.current(q),
          body: "点击右侧直接创建带截止时间的真实预测。",
          selected: selectedId === id,
          dimmed: dim(id),
        },
      });
    });

    const edges: Edge[] = rawEdges.map((e) => {
      const active = selectedId ? highlighted.has(e.source) && highlighted.has(e.target) : true;
      const targetSim = simMode ? simStates[e.target] : undefined;
      const stroke = targetSim === "removed"
        ? "#fb7185"
        : targetSim === "unresolved"
          ? "#fbbf24"
          : e.kind === "prior"
            ? "#475569"
            : e.kind === "forecast"
              ? "#2dd4bf"
              : active
                ? "#818cf8"
                : "#334155";
      return {
        id: e.id,
        source: e.source,
        target: e.target,
        animated: active && (e.kind === "change" || e.kind === "parent") && targetSim !== "removed",
        style: {
          stroke,
          strokeWidth: active ? 2 : 1.2,
          strokeDasharray: e.kind === "prior" || e.kind === "parent" || e.kind === "forecast" || targetSim === "removed" ? "5 4" : undefined,
          opacity: active ? (targetSim === "removed" ? 0.35 : 0.9) : 0.2,
        },
        markerEnd: { type: MarkerType.ArrowClosed, color: stroke, width: 16, height: 16 },
      };
    });

    return { nodes, edges };
  }, [event.prior_events, event.verification_questions, graph.changes, graph.impacts, highlighted, rawEdges, selectedId, setChangeChoice, simChoices, simDate, simMode, simStates, targetName]);

  const [nodes, setNodes, onNodesChange] = useNodesState(computedGraph.nodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(computedGraph.edges);

  useEffect(() => {
    setNodes((prev) => {
      const posMap = new Map(prev.map((n) => [n.id, n.position]));
      return computedGraph.nodes.map((n) => ({ ...n, position: posMap.get(n.id) ?? n.position }));
    });
    setEdges(computedGraph.edges);
  }, [computedGraph, setNodes, setEdges]);

  async function saveAsBranch() {
    if (savingBranch || !graph.changes.length) return;
    setSavingBranch(true);
    setSaveError(null);
    try {
      const conditions: ConditionInput[] = graph.changes.map((c) => {
        const choice = simChoices[c.id] ?? "occurs";
        if (choice === "timing") return { change_id: c.id, condition: { kind: "timing", effective_on: simDate } };
        return { change_id: c.id, condition: { kind: "occurrence", occurs: choice === "occurs" } };
      });
      const label = conditions.some((c) => c.condition.kind === "timing")
        ? `沙盘推演 · 改期至 ${simDate}`
        : `沙盘推演 · ${conditions.filter((c) => c.condition.kind === "occurrence" && !c.condition.occurs).length} 项未发生`;
      const branch = await api.createScenario(event.id, { name: label, conditions });
      setSavedBranchId(branch.id);
    } catch (err) {
      setSaveError(err);
    } finally {
      setSavingBranch(false);
    }
  }

  const selectedImpact = impactById.get(selectedId);
  const selectedChange = changeById.get(selectedId);
  const selectedPrior: PriorEventRef | undefined = priorById.get(selectedId);
  const selectedForecastIdx = selectedId.startsWith("forecast:") ? Number(selectedId.split(":")[1]) : -1;
  const selectedForecastQ = selectedForecastIdx >= 0 ? event.verification_questions?.[selectedForecastIdx] : undefined;
  const eventPath = `/events/${encodeURIComponent(event.id)}`;

  return (
    <div className="sandbox-shell" aria-label="Obsidian 风格无限因果沙盘">
      <div className="sandbox-topbar">
        <div className="sandbox-topbar-title">
          <div className="item-meta" style={{ marginBottom: 4 }}>
            <Link className="text-link" href="/">← 返回今日情报</Link>
            <span>·</span>
            <span>{event.news.source_name}</span>
            {event.prior_events?.length ? <span>· 关联 {event.prior_events.length} 条历史事件</span> : null}
          </div>
          <h1>{event.title}</h1>
        </div>
        <div className="actions">
          <div className="segmented" role="group" aria-label="沙盘模式">
            <button type="button" aria-pressed={!simMode} onClick={() => setSimMode(false)}>因果脉络画板</button>
            <button type="button" aria-pressed={simMode} onClick={() => setSimMode(true)}>实时条件推演 (M3)</button>
          </div>
          <button type="button" className="button" onClick={() => { setSelectedId(""); setDrawerOpen(true); }}>纵深简报</button>
          <button type="button" className="button button-quiet" onClick={() => setDrawerOpen((v) => !v)}>
            {drawerOpen ? "收起侧栏" : "展开透视"}
          </button>
          <Link className="button button-primary" href={`${eventPath}/forecasts`}>发起预测 →</Link>
        </div>
      </div>

      <div className={`sandbox-stage ${drawerOpen ? "" : "drawer-closed"}`}>
        <div className="sandbox-canvas-wrap">
          <div className="sandbox-legend-pill">
            <span>拖动画布 / 滚轮缩放 / 拖动任意卡片排布</span>
            <span style={{ color: "#2dd4bf" }}>● 正向</span>
            <span style={{ color: "#fb7185" }}>● 负向</span>
            <span style={{ color: "#fbbf24" }}>● 混合/待定</span>
          </div>

          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={NODE_TYPES}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onNodeClick={(_, node) => { setSelectedId(node.id); setDrawerOpen(true); }}
            onPaneClick={() => setSelectedId("")}
            fitView
            fitViewOptions={{ padding: 0.22 }}
            minZoom={0.35}
            maxZoom={1.6}
            proOptions={{ hideAttribution: true }}
          >
            <Background variant={BackgroundVariant.Dots} gap={22} size={1.2} color="#252b3b" />
            <Controls position="bottom-left" />
            <MiniMap
              position="bottom-right"
              nodeColor={(n) => {
                const d = n.data as SandboxNodeData;
                if (d.kind === "change") return "#6366f1";
                if (d.kind === "prior") return "#475569";
                if (d.kind === "forecast") return "#2dd4bf";
                return d.direction === "positive" ? "#2dd4bf" : d.direction === "negative" ? "#fb7185" : "#fbbf24";
              }}
              maskColor="rgba(11, 13, 17, 0.72)"
            />
          </ReactFlow>

          {simMode && (
            <div className="sandbox-floating-bar">
              <span className="small muted">推演模式：直接在蓝色「核心变化」卡片上切换条件</span>
              {Object.values(simChoices).includes("timing") && (
                <input type="date" value={simDate} onChange={(e) => setSimDate(e.target.value)} style={{ height: 30, padding: "2px 6px", fontSize: 12 }} />
              )}
              {hasSimEdits && (
                <>
                  <button type="button" className="button button-quiet" onClick={() => { setSimChoices({}); setSavedBranchId(null); }}>重置</button>
                  <button type="button" className="button button-primary" disabled={savingBranch || graph.can_build} onClick={saveAsBranch}>
                    {savingBranch ? "保存中…" : "保存为 M3 推演分支"}
                  </button>
                </>
              )}
              {savedBranchId && (
                <Link className="text-link small" href={`${eventPath}/scenarios?branch=${encodeURIComponent(savedBranchId)}`}>已保存！去分支对比 →</Link>
              )}
            </div>
          )}
        </div>

        {drawerOpen && (
          <aside className="sandbox-drawer" aria-label="沙盘节点透视抽屉">
            {!!saveError && <ErrorNotice title="保存沙盘分支失败" error={saveError} />}

            {simMode && graph.changes.length > 0 && (
              <div className="notice" aria-label="沙盘实时条件控制台">
                <strong>实时条件推演控制台</strong>
                <div className="page-stack" style={{ gap: 10, marginTop: 8 }}>
                  {graph.changes.map((c, idx) => {
                    const choice = simChoices[c.id] ?? "occurs";
                    return (
                      <div key={c.id} style={{ borderTop: idx ? "1px solid var(--line)" : 0, paddingTop: idx ? 8 : 0 }}>
                        <p className="small">变化 {idx + 1}：{zh(c.description)}</p>
                        <div className="fl-sim-toggles" style={{ marginTop: 6, borderTop: 0, paddingTop: 0 }}>
                          <button type="button" aria-pressed={choice === "occurs"} onClick={() => setChangeChoice(c.id, "occurs")}>发生</button>
                          <button type="button" aria-pressed={choice === "not_occurs"} onClick={() => setChangeChoice(c.id, "not_occurs")}>未发生</button>
                          <button type="button" aria-pressed={choice === "timing"} onClick={() => setChangeChoice(c.id, "timing")}>改期</button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {selectedImpact ? (
              <>
                <div>
                  <p className="eyebrow">底层推理透视 · {selectedImpact.level === "indirect" ? "二阶间接传导" : "一阶直接影响"}</p>
                  <h2>{targetName(selectedImpact)} · {directionLabels[selectedImpact.direction]}</h2>
                  <p className="body-copy">{zh(selectedImpact.description)}</p>
                </div>

                <div className="notice">
                  <strong>为什么这样推（底层因果机制）</strong>
                  <p>{zh(selectedImpact.reasoning)}</p>
                </div>

                {selectedImpact.change_ids.length > 0 && (
                  <div>
                    <p className="small muted">触发起点</p>
                    <p className="small">{selectedImpact.change_ids.map((cid) => zh(changeById.get(cid)?.description ?? cid)).join("；")}</p>
                  </div>
                )}

                {selectedImpact.uncertainties.length > 0 && (
                  <div>
                    <p className="small muted">反转条件与不确定性</p>
                    <ul className="plain-list small">
                      {selectedImpact.uncertainties.map((u, idx) => <li key={idx}>{zh(u)}</li>)}
                    </ul>
                  </div>
                )}

                {selectedImpact.evidence_ids.length > 0 && (
                  <div>
                    <p className="small muted">直接原文依据</p>
                    {selectedImpact.evidence_ids.map((eid) => {
                      const ev = evidenceById.get(eid);
                      return ev ? (
                        <div key={eid} style={{ marginTop: 6 }}>
                          <blockquote>{ev.quote}</blockquote>
                          <OriginalLink url={ev.url}>查看原文</OriginalLink>
                        </div>
                      ) : null;
                    })}
                  </div>
                )}

                <div className="actions">
                  <button type="button" className="button button-primary" onClick={() => setSimMode(true)}>在沙盘中改条件推演</button>
                  <Link className="button" href={`${eventPath}/forecasts`}>基于此路径建预测</Link>
                  <Link className="text-link small" href="/reviews">前往 M2 审核队列</Link>
                </div>
              </>
            ) : selectedChange ? (
              <>
                <div>
                  <p className="eyebrow">核心变化起点</p>
                  <h2>{zh(selectedChange.description)}</h2>
                </div>
                <p className="small muted">开启「实时条件推演」模式后，可直接在本卡片上切换发生/未发生/改期，实时观察沙盘中所有下游节点的连锁反应。</p>
                <div className="actions">
                  <button type="button" className="button button-primary" onClick={() => setSimMode(true)}>在沙盘中反事实推演</button>
                  {!graph.can_build && <Link className="button" href={`${eventPath}/scenarios?change=${encodeURIComponent(selectedChange.id)}`}>打开 M3 完整工作台</Link>}
                </div>
              </>
            ) : selectedPrior ? (
              <>
                <div>
                  <p className="eyebrow">关联历史脉络 · {selectedPrior.date ?? "历史"}</p>
                  <h2>{selectedPrior.title}</h2>
                  <p className="body-copy">{selectedPrior.summary}</p>
                </div>
                {selectedPrior.matched_terms?.length > 0 && (
                  <p className="small muted">关联锚点：{selectedPrior.matched_terms.join("、")}</p>
                )}
                <div className="actions">
                  <Link className="button button-primary" href={`/events/${encodeURIComponent(selectedPrior.event_id)}`}>跳转到该历史事件的沙盘 →</Link>
                </div>
              </>
            ) : selectedForecastQ ? (
              <>
                <div>
                  <p className="eyebrow">可验证预测靶点</p>
                  <h2>{zh(selectedForecastQ)}</h2>
                </div>
                <p className="small muted">这是基于当前因果推导生成的可验证命题草案。进入 M4 预测工作台后可锁定截止时间、判定官方源与达标阈值，到期后以真实结果检验 Brier 准确率。</p>
                <div className="actions">
                  <Link className="button button-primary" href={`${eventPath}/forecasts`}>立即创建此预测 →</Link>
                </div>
              </>
            ) : (
              <>
                <div>
                  <p className="eyebrow">五步纵深推理简报</p>
                  <h2>发生了什么</h2>
                  <p className="body-copy">{zh(event.summary)}</p>
                </div>

                {!!event.background_brief?.length && (
                  <div>
                    <h3>历史背景与主体此前布局</h3>
                    <ul className="plain-list small" style={{ marginTop: 6 }}>
                      {event.background_brief.map((b, idx) => <li key={idx}>{zh(b)}</li>)}
                    </ul>
                  </div>
                )}

                {!!event.significance_brief?.length && (
                  <div className="notice">
                    <strong>为什么现在这样做（动机与过往联系）</strong>
                    <ul className="plain-list small" style={{ marginTop: 6 }}>
                      {event.significance_brief.map((s, idx) => <li key={idx}>{zh(s)}</li>)}
                    </ul>
                  </div>
                )}

                {!!event.verification_questions?.length && (
                  <div className="notice notice-success">
                    <strong>未来可验证命题（点击画布右侧绿色靶点或下方直达）</strong>
                    <ul className="plain-list small" style={{ marginTop: 6 }}>
                      {event.verification_questions.map((q, idx) => <li key={idx}>{zh(q)}</li>)}
                    </ul>
                  </div>
                )}

                <div className="actions">
                  <Link className="text-link small" href={`${eventPath}/analysis`}>查看完整结构分析与原文引文 →</Link>
                  <Link className="text-link small" href={`${eventPath}/scenarios`}>M3 多分支对比</Link>
                </div>
              </>
            )}
          </aside>
        )}
      </div>
    </div>
  );
}
