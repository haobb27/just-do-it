"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

export type LensNodeKind =
  | "source"
  | "history"
  | "nexus"
  | "branch_pos"
  | "branch_neg"
  | "branch_mix"
  | "forecast";

export interface LensNode {
  id: string;
  label: string;
  subtitle?: string;
  kind: LensNodeKind;
  layer: number; // -2: sources, -1: history, 0: nexus, 1: 1st-order, 2+: 2nd/3rd-order, terminal: forecast beacon
  x: number;
  y: number;
  z: number;
  radius: number;
  impactId?: string;
  eventId?: string;
  forecastId?: string;
  url?: string;
  probabilityPct?: number;
  probFormula?: string;
  meta?: Record<string, unknown>;
}

export interface LensEdge {
  from: string;
  to: string;
  dashed?: boolean;
}

interface Lens3DCanvasProps {
  nodes: LensNode[];
  edges: LensEdge[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  removedImpactIds?: Set<string>;
  emptyMessage?: string;
  resetSignal?: number;
  focusSignal?: number;
}

interface ProjectedNode {
  node: LensNode;
  sx: number;
  sy: number;
  sr: number;
  z: number;
  scale: number;
}

function spherePalette(kind: LensNodeKind, dimmed: boolean): { fill: string; glow: string; text: string } {
  if (dimmed) {
    return { fill: "#282b33", glow: "rgba(95,100,112,0.06)", text: "#4f5460" };
  }
  switch (kind) {
    case "nexus":
      return { fill: "#eef1f6", glow: "rgba(238,241,246,0.32)", text: "#f4f6fa" };
    case "source":
      return { fill: "#c6cbd4", glow: "rgba(198,203,212,0.18)", text: "#ced3dc" };
    case "history":
      return { fill: "#8b919e", glow: "rgba(139,145,158,0.14)", text: "#969ca9" };
    case "branch_pos":
      return { fill: "#9bbfb3", glow: "rgba(155,191,179,0.24)", text: "#c9ddd6" };
    case "branch_neg":
      return { fill: "#c99b8e", glow: "rgba(201,155,142,0.22)", text: "#dfc2ba" };
    case "forecast":
      return { fill: "#d9c79e", glow: "rgba(217,199,158,0.28)", text: "#eadec0" };
    case "branch_mix":
    default:
      return { fill: "#b4bac6", glow: "rgba(180,186,198,0.18)", text: "#d2d6df" };
  }
}

function truncateLabel(text: string, max = 18): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

export default function Lens3DCanvas({
  nodes,
  edges,
  selectedId,
  onSelect,
  removedImpactIds,
  emptyMessage,
  resetSignal = 0,
  focusSignal = 0,
}: Lens3DCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const projectedRef = useRef<ProjectedNode[]>([]);
  const hoveredRef = useRef<string | null>(null);
  const spawnMapRef = useRef<Map<string, number>>(new Map());
  const scaleRef = useRef({ fitScale: 1, yScale: 1 });

  const [hoveredLabel, setHoveredLabel] = useState<string | null>(null);
  const [dragMode, setDragMode] = useState<"pan" | "orbit">("pan");

  // Camera state stored in refs for silky 60fps loop without React re-renders
  const camRef = useRef({
    panX: 0,
    panY: 0,
    targetPanX: 0,
    targetPanY: 0,
    rotY: -0.10,
    rotX: 0.05,
    targetRotY: -0.10,
    targetRotX: 0.05,
    zoom: 1,
    targetZoom: 1,
    dragging: false,
    activeAction: "pan" as "pan" | "orbit",
    moved: false,
    lastX: 0,
    lastY: 0,
  });

  // Precompute upstream + downstream connected chain for active focus highlighting
  const adjacency = useMemo(() => {
    const forward = new Map<string, string[]>();
    const backward = new Map<string, string[]>();
    for (const e of edges) {
      if (!forward.has(e.from)) forward.set(e.from, []);
      forward.get(e.from)!.push(e.to);
      if (!backward.has(e.to)) backward.set(e.to, []);
      backward.get(e.to)!.push(e.from);
    }
    return { forward, backward };
  }, [edges]);

  const nodeMap = useMemo(() => {
    const map = new Map<string, LensNode>();
    for (const n of nodes) map.set(n.id, n);
    return map;
  }, [nodes]);

  const focusOnNode = useCallback(
    (id: string | null) => {
      if (!id) return;
      const target = nodeMap.get(id);
      if (!target) return;
      const cam = camRef.current;

      if (target.id === "nexus") {
        cam.targetPanX = 0;
        cam.targetPanY = 0;
        return;
      }

      // If this node has outgoing children, frame both the node and its immediate downstream children cleanly
      const childIds = adjacency.forward.get(target.id) || [];
      const children = childIds.map((cid) => nodeMap.get(cid)).filter((n): n is LensNode => Boolean(n));

      if (children.length > 0 && target.layer >= 1) {
        const xs = [target.x, ...children.map((c) => c.x)];
        const ys = [target.y, ...children.map((c) => c.y)];
        const midX = (Math.min(...xs) + Math.max(...xs)) / 2 + 28;
        const midY = (Math.min(...ys) + Math.max(...ys)) / 2;
        cam.targetPanX = midX;
        cam.targetPanY = midY;
      } else {
        // Shift slightly toward label direction so Chinese label stays comfortably inside canvas
        const labelOffsetX = target.layer < 0 ? -36 : 44;
        cam.targetPanX = target.x + labelOffsetX;
        cam.targetPanY = target.y;
      }
      // Keep node comfortably readable without shrinking everything down
      if (cam.targetZoom < 0.88) {
        cam.targetZoom = 1.0;
      }
    },
    [nodeMap, adjacency],
  );

  const fitAllNodes = useCallback(() => {
    const container = containerRef.current;
    if (!container || nodes.length === 0) return;
    const rect = container.getBoundingClientRect();
    const w = Math.max(320, rect.width);
    const h = Math.max(360, rect.height);

    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const n of nodes) {
      // Reserve horizontal breathing room for left/right labels
      const padLeft = n.layer < 0 ? 150 : 40;
      const padRight = n.layer >= 0 ? 175 : 40;
      minX = Math.min(minX, n.x - padLeft);
      maxX = Math.max(maxX, n.x + padRight);
      minY = Math.min(minY, n.y - 55);
      maxY = Math.max(maxY, n.y + 55);
    }

    const spanX = Math.max(260, maxX - minX);
    const spanY = Math.max(220, maxY - minY);
    const baseFit = Math.min(1.08, Math.max(0.52, w / 860));
    const baseY = Math.min(1.05, Math.max(0.65, h / 520));

    const neededZoomX = (w * 0.88) / (spanX * baseFit);
    const neededZoomY = (h * 0.82) / (spanY * baseY);
    const targetZoom = Math.max(0.35, Math.min(1.18, Math.min(neededZoomX, neededZoomY)));

    const cam = camRef.current;
    cam.targetPanX = (minX + maxX) / 2;
    cam.targetPanY = (minY + maxY) / 2;
    cam.targetRotY = -0.06;
    cam.targetRotX = 0.04;
    cam.targetZoom = targetZoom;
  }, [nodes]);

  const resetCamera = useCallback(() => {
    const cam = camRef.current;
    cam.targetPanX = 0;
    cam.targetPanY = 0;
    cam.targetRotY = -0.10;
    cam.targetRotX = 0.05;
    cam.targetZoom = 1;
  }, []);

  // Reset camera when parent requests reset
  useEffect(() => {
    if (resetSignal > 0) resetCamera();
  }, [resetSignal, resetCamera]);

  // Smoothly auto-follow whenever selectedId changes (e.g., clicking a branch or expanding downstream nodes!)
  useEffect(() => {
    if (selectedId) {
      focusOnNode(selectedId);
    }
  }, [selectedId, focusSignal, focusOnNode]);

  // Trigger smooth bloom animation for newly added nodes (e.g. expanded 2nd/3rd-order children)
  useEffect(() => {
    const map = spawnMapRef.current;
    const currentIds = new Set(nodes.map((n) => n.id));
    for (const id of Array.from(map.keys())) {
      if (!currentIds.has(id)) map.delete(id);
    }
    for (const n of nodes) {
      if (!map.has(n.id)) {
        map.set(n.id, 0.12);
      }
    }
  }, [nodes]);

  const getPathSet = useMemo(() => {
    return (focusId: string | null) => {
      const set = new Set<string>();
      if (!focusId) return set;
      set.add(focusId);
      const qFwd = [focusId];
      while (qFwd.length) {
        const cur = qFwd.pop()!;
        for (const nxt of adjacency.forward.get(cur) || []) {
          if (!set.has(nxt)) {
            set.add(nxt);
            qFwd.push(nxt);
          }
        }
      }
      const qBwd = [focusId];
      while (qBwd.length) {
        const cur = qBwd.pop()!;
        for (const prev of adjacency.backward.get(cur) || []) {
          if (!set.has(prev)) {
            set.add(prev);
            qBwd.push(prev);
          }
        }
      }
      return set;
    };
  }, [adjacency]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const container = containerRef.current;
    if (!canvas || !container) return;
    let ctx: CanvasRenderingContext2D | null = null;
    try {
      ctx = canvas.getContext("2d");
    } catch {
      ctx = null;
    }
    if (!ctx) return;

    let raf = 0;
    let tick = 0;

    const resize = () => {
      const rect = container.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.max(320, rect.width);
      const h = Math.max(360, rect.height);
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      ctx!.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(resize) : null;
    ro?.observe(container);

    const draw = () => {
      tick += 0.015;
      const cam = camRef.current;
      cam.panX += (cam.targetPanX - cam.panX) * 0.11;
      cam.panY += (cam.targetPanY - cam.panY) * 0.11;
      cam.rotY += (cam.targetRotY - cam.rotY) * 0.10;
      cam.rotX += (cam.targetRotX - cam.rotX) * 0.10;
      cam.zoom += (cam.targetZoom - cam.zoom) * 0.11;

      const rect = container.getBoundingClientRect();
      const w = Math.max(320, rect.width);
      const h = Math.max(360, rect.height);

      ctx!.clearRect(0, 0, w, h);

      // Soft matte obsidian radial atmosphere
      const bg = ctx!.createRadialGradient(w * 0.48, h * 0.5, 24, w * 0.48, h * 0.5, Math.max(w, h) * 0.72);
      bg.addColorStop(0, "#191b20");
      bg.addColorStop(0.55, "#131418");
      bg.addColorStop(1, "#0e0f12");
      ctx!.fillStyle = bg;
      ctx!.fillRect(0, 0, w, h);

      const baseFit = Math.min(1.08, Math.max(0.52, w / 860));
      const fitScale = baseFit * cam.zoom;
      const yScale = Math.min(1.05, Math.max(0.65, h / 520)) * cam.zoom;
      scaleRef.current = { fitScale, yScale };

      // Pan-responsive hairline spatial dot grid so panning gives tangible spatial feedback!
      ctx!.fillStyle = "rgba(255,255,255,0.036)";
      const step = 32;
      const offX = ((-cam.panX * fitScale) % step + step) % step;
      const offY = ((-cam.panY * yScale) % step + step) % step;
      for (let gx = offX; gx < w; gx += step) {
        for (let gy = offY; gy < h; gy += step) {
          ctx!.fillRect(gx, gy, 1, 1);
        }
      }

      const centerX = w * 0.47;
      const centerY = h * 0.50;

      const cosY = Math.cos(cam.rotY);
      const sinY = Math.sin(cam.rotY);
      const cosX = Math.cos(cam.rotX);
      const sinX = Math.sin(cam.rotX);
      const fov = 780;

      const byId = new Map<string, ProjectedNode>();
      const projected: ProjectedNode[] = nodes.map((n, idx) => {
        const curSpawn = spawnMapRef.current.get(n.id) ?? 1;
        const nextSpawn = curSpawn < 1 ? Math.min(1, curSpawn + 0.065) : 1;
        spawnMapRef.current.set(n.id, nextSpawn);

        const breath = n.kind === "nexus" ? 0 : Math.sin(tick * 1.35 + idx * 1.1) * 2.6;
        const lx = (n.x - cam.panX) * fitScale;
        const ly = (n.y - cam.panY) * yScale + breath;
        const lz = n.z * fitScale;

        const x1 = lx * cosY - lz * sinY;
        const z1 = lx * sinY + lz * cosY;
        const y2 = ly * cosX - z1 * sinX;
        const z2 = ly * sinX + z1 * cosX;

        const scale = fov / Math.max(180, fov + z2 + 150);
        const item: ProjectedNode = {
          node: n,
          sx: centerX + x1 * scale,
          sy: centerY + y2 * scale,
          sr: n.radius * scale * Math.max(0.76, Math.min(1.22, fitScale)) * (0.45 + 0.55 * nextSpawn),
          z: z2,
          scale,
        };
        byId.set(n.id, item);
        return item;
      });

      projectedRef.current = projected;

      const focusId = hoveredRef.current || selectedId;
      const activeChain = getPathSet(focusId);

      // Draw optical lens rings around central nexus (enhanced prism pulse for multi-source fusion)
      const nexusProj = byId.get("nexus");
      if (nexusProj) {
        const sourceCount = nodes.filter((n) => n.kind === "source").length;
        const pulse = 1 + Math.sin(tick * 2.2) * 0.04;
        ctx!.save();
        ctx!.strokeStyle = sourceCount >= 2 ? "rgba(217,199,158,0.14)" : "rgba(240,242,246,0.065)";
        ctx!.lineWidth = sourceCount >= 2 ? 1.2 : 1;
        ctx!.beginPath();
        ctx!.ellipse(nexusProj.sx, nexusProj.sy, nexusProj.sr * 2.7 * pulse, nexusProj.sr * 3.5 * pulse, 0, 0, Math.PI * 2);
        ctx!.stroke();
        ctx!.strokeStyle = "rgba(240,242,246,0.04)";
        ctx!.beginPath();
        ctx!.ellipse(nexusProj.sx, nexusProj.sy, nexusProj.sr * 4.4, nexusProj.sr * 5.6, 0, 0, Math.PI * 2);
        ctx!.stroke();
        if (sourceCount >= 2) {
          ctx!.setLineDash([3, 6]);
          ctx!.strokeStyle = "rgba(155,191,179,0.16)";
          ctx!.beginPath();
          ctx!.ellipse(nexusProj.sx, nexusProj.sy, nexusProj.sr * 6.0, nexusProj.sr * 7.2, 0, 0, Math.PI * 2);
          ctx!.stroke();
        }
        ctx!.restore();
      }

      // World-space subtle layer guide headers so deep 2nd/3rd-order panning stays oriented
      const maxLayer = nodes.reduce((m, n) => Math.max(m, n.layer), 1);
      const layerGuides: Array<{ x: number; label: string }> = [
        { x: -240, label: "多方信源" },
        { x: 0, label: "核心交汇点" },
        { x: 162, label: "直接变化" },
      ];
      if (maxLayer >= 2) layerGuides.push({ x: 330, label: "二层连锁" });
      if (maxLayer >= 3) layerGuides.push({ x: 498, label: "三层延伸" });
      ctx!.save();
      ctx!.font = '500 10.5px "Inter", "PingFang SC", system-ui, sans-serif';
      ctx!.textAlign = "center";
      for (const g of layerGuides) {
        const gx = centerX + (g.x - cam.panX) * fitScale * cosY;
        if (gx < 60 || gx > w - 60) continue;
        ctx!.fillStyle = "rgba(180,186,198,0.28)";
        ctx!.fillText(g.label, gx, 48);
        ctx!.strokeStyle = "rgba(255,255,255,0.025)";
        ctx!.beginPath();
        ctx!.moveTo(gx, 56);
        ctx!.lineTo(gx, h - 52);
        ctx!.stroke();
      }
      ctx!.restore();

      // Draw 3D Bezier filaments & flowing energy particles
      edges.forEach((edge, idx) => {
        const a = byId.get(edge.from);
        const b = byId.get(edge.to);
        if (!a || !b) return;

        const invalidated = Boolean(
          removedImpactIds &&
            ((a.node.impactId && removedImpactIds.has(a.node.impactId)) ||
              (b.node.impactId && removedImpactIds.has(b.node.impactId))),
        );
        const inChain = !invalidated && activeChain.has(edge.from) && activeChain.has(edge.to);

        const dx = b.sx - a.sx;
        const cx1 = a.sx + dx * 0.44;
        const cy1 = a.sy;
        const cx2 = a.sx + dx * 0.58;
        const cy2 = b.sy;

        ctx!.save();
        ctx!.beginPath();
        ctx!.moveTo(a.sx, a.sy);
        ctx!.bezierCurveTo(cx1, cy1, cx2, cy2, b.sx, b.sy);
        if (invalidated || edge.dashed) {
          ctx!.setLineDash([4, 5]);
          ctx!.strokeStyle = "rgba(120,126,140,0.20)";
          ctx!.lineWidth = 1;
        } else if (inChain) {
          ctx!.strokeStyle =
            b.node.kind === "branch_pos"
              ? "rgba(155,191,179,0.72)"
              : b.node.kind === "branch_neg"
                ? "rgba(201,155,142,0.68)"
                : b.node.kind === "forecast"
                  ? "rgba(217,199,158,0.75)"
                  : "rgba(232,236,244,0.65)";
          ctx!.lineWidth = 1.8;
        } else {
          ctx!.strokeStyle = "rgba(170,176,190,0.18)";
          ctx!.lineWidth = 1.05;
        }
        ctx!.stroke();
        ctx!.restore();

        // Flowing signal pulse along active filaments
        if (!invalidated && !edge.dashed) {
          const speed = inChain ? 0.38 : 0.24;
          const t = (tick * speed + idx * 0.17) % 1;
          const mt = 1 - t;
          const px = mt * mt * mt * a.sx + 3 * mt * mt * t * cx1 + 3 * mt * t * t * cx2 + t * t * t * b.sx;
          const py = mt * mt * mt * a.sy + 3 * mt * mt * t * cy1 + 3 * mt * t * t * cy2 + t * t * t * b.sy;
          ctx!.beginPath();
          ctx!.arc(px, py, inChain ? 2.2 : 1.35, 0, Math.PI * 2);
          ctx!.fillStyle = inChain ? "rgba(244,246,250,0.92)" : "rgba(196,200,210,0.40)";
          ctx!.fill();
        }
      });

      // Painter's depth sort (farthest first)
      const sorted = [...projected].sort((a, b) => b.z - a.z);

      for (const p of sorted) {
        const n = p.node;
        const spawn = spawnMapRef.current.get(n.id) ?? 1;
        const invalidated = Boolean(removedImpactIds && n.impactId && removedImpactIds.has(n.impactId));
        const isFocus = n.id === focusId;
        const inChain = activeChain.size === 0 || activeChain.has(n.id);
        const pal = spherePalette(n.kind, invalidated);

        const depthFade = Math.max(0.58, Math.min(1, 0.94 - p.z / 620));
        const probFactor =
          typeof n.probabilityPct === "number" && n.layer >= 1
            ? 0.52 + (n.probabilityPct / 100) * 0.48
            : 1;
        const alpha = (invalidated ? 0.30 : inChain ? depthFade * probFactor : depthFade * probFactor * 0.50) * spawn;

        ctx!.save();
        ctx!.globalAlpha = alpha;

        // Volumetric halo
        const haloR = p.sr * (n.kind === "nexus" ? 3.2 : isFocus ? 2.8 : 2.1);
        const halo = ctx!.createRadialGradient(p.sx, p.sy, p.sr * 0.15, p.sx, p.sy, haloR);
        halo.addColorStop(0, pal.glow);
        halo.addColorStop(1, "rgba(17,18,20,0)");
        ctx!.beginPath();
        ctx!.arc(p.sx, p.sy, haloR, 0, Math.PI * 2);
        ctx!.fillStyle = halo;
        ctx!.fill();

        // 3D lit matte sphere
        const sGrad = ctx!.createRadialGradient(
          p.sx - p.sr * 0.34,
          p.sy - p.sr * 0.34,
          p.sr * 0.08,
          p.sx,
          p.sy,
          p.sr,
        );
        sGrad.addColorStop(0, invalidated ? "#484c57" : "#ffffff");
        sGrad.addColorStop(0.36, pal.fill);
        sGrad.addColorStop(1, "#1e2027");
        ctx!.beginPath();
        ctx!.arc(p.sx, p.sy, p.sr, 0, Math.PI * 2);
        ctx!.fillStyle = sGrad;
        ctx!.fill();

        // Crisp focus halo ring
        if (isFocus || n.kind === "nexus") {
          ctx!.beginPath();
          ctx!.arc(p.sx, p.sy, p.sr + (isFocus ? 4.5 : 3.2), 0, Math.PI * 2);
          ctx!.strokeStyle = isFocus ? "rgba(244,246,250,0.66)" : "rgba(240,242,246,0.28)";
          ctx!.lineWidth = isFocus ? 1.4 : 1;
          ctx!.stroke();
        }

        // Readable label
        const fontSize = n.kind === "nexus" ? 13 : 12;
        ctx!.font = `${isFocus || n.kind === "nexus" ? "600" : "450"} ${fontSize}px "Inter", "PingFang SC", system-ui, sans-serif`;
        ctx!.fillStyle = isFocus ? "#f5f7fb" : pal.text;

        const baseLabel = truncateLabel(n.label, n.kind === "nexus" ? 22 : 15);
        const label =
          typeof n.probabilityPct === "number" && n.layer >= 1
            ? `${baseLabel} · ${n.probabilityPct}%`
            : baseLabel;
        if (n.kind === "nexus") {
          ctx!.textAlign = "center";
          ctx!.fillText(label, p.sx, p.sy + p.sr + 20);
        } else if (n.layer < 0) {
          ctx!.textAlign = "right";
          ctx!.fillText(label, p.sx - p.sr - 8, p.sy + 4);
        } else {
          ctx!.textAlign = "left";
          ctx!.fillText(label, p.sx + p.sr + 8, p.sy + 4);
        }

        ctx!.restore();
      }

      raf = window.requestAnimationFrame(draw);
    };

    raf = window.requestAnimationFrame(draw);
    return () => {
      window.cancelAnimationFrame(raf);
      ro?.disconnect();
    };
  }, [nodes, edges, selectedId, removedImpactIds, getPathSet]);

  const hitTest = (clientX: number, clientY: number): LensNode | null => {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const mx = clientX - rect.left;
    const my = clientY - rect.top;
    // Check front-most first (lowest z)
    const frontFirst = [...projectedRef.current].sort((a, b) => a.z - b.z);
    for (const p of frontFirst) {
      if (Math.hypot(mx - p.sx, my - p.sy) <= p.sr + 12) {
        return p.node;
      }
    }
    return null;
  };

  // Trace ancestor breadcrumb trail from nexus -> ... -> selectedId for effortless deep navigation
  const breadcrumb = useMemo(() => {
    if (!selectedId || selectedId === "nexus" || !nodeMap.has(selectedId)) return [];
    const chain: LensNode[] = [];
    const seen = new Set<string>();
    let cur: string | undefined = selectedId;
    while (cur && !seen.has(cur) && chain.length < 6) {
      seen.add(cur);
      const node = nodeMap.get(cur);
      if (node) chain.unshift(node);
      if (cur === "nexus") break;
      const parents = adjacency.backward.get(cur);
      cur = parents && parents.length > 0 ? parents[0] : undefined;
    }
    return chain.length >= 2 ? chain : [];
  }, [selectedId, nodeMap, adjacency]);

  return (
    <div
      ref={containerRef}
      className="relative w-full h-full min-h-[460px] rounded-2xl overflow-hidden border select-none"
      style={{ borderColor: "var(--border-subtle)", background: "#0e0f12" }}
    >
      <canvas
        ref={canvasRef}
        aria-label="3D 未来走向图画布"
        className="w-full h-full block cursor-grab active:cursor-grabbing"
        onContextMenu={(e) => e.preventDefault()}
        onPointerDown={(e) => {
          const cam = camRef.current;
          cam.dragging = true;
          cam.moved = false;
          // Right click, middle click, Shift+drag, or explicit orbit toggle rotates 3D; default left-drag pans freely!
          cam.activeAction = e.button === 2 || e.shiftKey || dragMode === "orbit" ? "orbit" : "pan";
          cam.lastX = e.clientX;
          cam.lastY = e.clientY;
          try {
            e.currentTarget.setPointerCapture(e.pointerId);
          } catch {
            // Ignore in jsdom
          }
        }}
        onPointerMove={(e) => {
          const cam = camRef.current;
          if (cam.dragging) {
            const dx = e.clientX - cam.lastX;
            const dy = e.clientY - cam.lastY;
            if (Math.abs(dx) > 2 || Math.abs(dy) > 2) cam.moved = true;
            if (cam.activeAction === "orbit") {
              cam.targetRotY = Math.max(-0.72, Math.min(0.72, cam.targetRotY + dx * 0.0055));
              cam.targetRotX = Math.max(-0.42, Math.min(0.42, cam.targetRotX + dy * 0.0045));
            } else {
              const { fitScale, yScale } = scaleRef.current;
              const invX = 1 / Math.max(0.25, fitScale * 0.85);
              const invY = 1 / Math.max(0.25, yScale * 0.85);
              cam.targetPanX = Math.max(-900, Math.min(1800, cam.targetPanX - dx * invX));
              cam.targetPanY = Math.max(-750, Math.min(750, cam.targetPanY - dy * invY));
            }
            cam.lastX = e.clientX;
            cam.lastY = e.clientY;
            return;
          }

          const hit = hitTest(e.clientX, e.clientY);
          hoveredRef.current = hit ? hit.id : null;
          setHoveredLabel(hit ? `${hit.label}${hit.subtitle ? ` · ${hit.subtitle}` : ""}` : null);
        }}
        onPointerUp={(e) => {
          const wasMoved = camRef.current.moved;
          camRef.current.dragging = false;
          try {
            e.currentTarget.releasePointerCapture(e.pointerId);
          } catch {
            // Ignore in jsdom
          }
          if (!wasMoved && e.button === 0) {
            const hit = hitTest(e.clientX, e.clientY);
            if (hit) {
              onSelect(hit.id);
              focusOnNode(hit.id);
            }
          }
        }}
        onDoubleClick={(e) => {
          const hit = hitTest(e.clientX, e.clientY);
          if (hit) {
            onSelect(hit.id);
            focusOnNode(hit.id);
          } else {
            fitAllNodes();
          }
        }}
        onPointerLeave={() => {
          if (!camRef.current.dragging) {
            hoveredRef.current = null;
            setHoveredLabel(null);
          }
        }}
        onWheel={(e) => {
          e.preventDefault();
          const delta = e.deltaY > 0 ? -0.09 : 0.09;
          camRef.current.targetZoom = Math.max(0.35, Math.min(2.2, camRef.current.targetZoom + delta));
        }}
      />

      {/* Axis Legend Header */}
      <div
        className="pointer-events-none absolute top-3.5 left-4 right-4 flex items-center justify-between text-[11.5px] tracking-wide"
        style={{ color: "var(--text-dim)" }}
      >
        <span>← 消息来源 &amp; 以前的事</span>
        <span style={{ color: "var(--text-primary)" }}>◎ 这件事本身</span>
        <span>接下来可能发生的变化 →</span>
      </div>

      {/* Live Ancestor Breadcrumb Trail when inspecting deep branches */}
      {breadcrumb.length >= 2 && (
        <div
          className="absolute top-12 left-4 flex flex-wrap items-center gap-1 px-2.5 py-1.5 rounded-xl border backdrop-blur-md text-[11px] max-w-[75%]"
          style={{ background: "rgba(17,18,20,0.78)", borderColor: "var(--border-subtle)" }}
        >
          {breadcrumb.map((node, i) => (
            <span key={node.id} className="inline-flex items-center gap-1 min-w-0">
              {i > 0 && <span style={{ color: "var(--text-dim)" }}>→</span>}
              <button
                type="button"
                onClick={() => {
                  onSelect(node.id);
                  focusOnNode(node.id);
                }}
                className="truncate max-w-[130px] hover:underline"
                style={{ color: i === breadcrumb.length - 1 ? "var(--text-bright)" : "var(--text-secondary)" }}
              >
                {node.id === "nexus" ? "核心事件" : node.label}
              </button>
            </span>
          ))}
        </div>
      )}

      {/* On-Canvas Camera Controls (Pan / Orbit / Focus / Fit All / Zoom) */}
      <div
        className="absolute bottom-11 right-4 flex items-center gap-1 p-1 rounded-xl border backdrop-blur-md text-[11.5px]"
        style={{ background: "rgba(17,18,20,0.82)", borderColor: "var(--border-subtle)" }}
      >
        <button
          type="button"
          onClick={() => setDragMode((m) => (m === "pan" ? "orbit" : "pan"))}
          className="px-2 py-1 rounded-lg transition hover:bg-white/10"
          style={{ color: "var(--text-primary)" }}
          title="切换左键拖动方式（也可随时右键/Shift 旋转）"
        >
          {dragMode === "pan" ? "✋ 拖动平移" : "↻ 拖动旋转"}
        </button>
        <span className="h-3.5 w-px" style={{ background: "var(--border-subtle)" }} />
        <button
          type="button"
          onClick={() => focusOnNode(selectedId || "nexus")}
          className="px-2 py-1 rounded-lg transition hover:bg-white/10"
          style={{ color: "var(--text-primary)" }}
          title="把镜头平滑移到当前选中的小球"
        >
          聚焦选中
        </button>
        <button
          type="button"
          onClick={fitAllNodes}
          className="px-2 py-1 rounded-lg transition hover:bg-white/10"
          style={{ color: "var(--text-primary)" }}
          title="自适应缩放查看整张图"
        >
          全览
        </button>
        <button
          type="button"
          onClick={resetCamera}
          className="px-2 py-1 rounded-lg transition hover:bg-white/10"
          style={{ color: "var(--text-secondary)" }}
          title="回到中心事件"
        >
          回中心
        </button>
        <span className="h-3.5 w-px" style={{ background: "var(--border-subtle)" }} />
        <button
          type="button"
          aria-label="缩小画布"
          onClick={() => {
            camRef.current.targetZoom = Math.max(0.35, camRef.current.targetZoom - 0.16);
          }}
          className="w-6 h-6 rounded-lg flex items-center justify-center transition hover:bg-white/10"
          style={{ color: "var(--text-primary)" }}
        >
          −
        </button>
        <button
          type="button"
          aria-label="放大画布"
          onClick={() => {
            camRef.current.targetZoom = Math.min(2.2, camRef.current.targetZoom + 0.16);
          }}
          className="w-6 h-6 rounded-lg flex items-center justify-center transition hover:bg-white/10"
          style={{ color: "var(--text-primary)" }}
        >
          +
        </button>
      </div>

      {/* Bottom Hint & Live Hover Readout */}
      <div
        className="pointer-events-none absolute bottom-3 left-4 right-4 flex flex-wrap items-center justify-between gap-2 text-[11.5px]"
        style={{ color: "var(--text-dim)" }}
      >
        <span className="truncate" style={{ color: hoveredLabel ? "var(--text-bright)" : "var(--text-dim)" }}>
          {hoveredLabel || "左键自由平移画布 · 右键/Shift 旋转 3D · 滚轮缩放 · 点击任意小球自动跟随聚焦"}
        </span>
        <div className="flex items-center gap-3 shrink-0">
          <span className="inline-flex items-center gap-1"><i className="w-2 h-2 rounded-full inline-block" style={{ background: "#c6cbd4" }} />来源/过往</span>
          <span className="inline-flex items-center gap-1"><i className="w-2 h-2 rounded-full inline-block" style={{ background: "#9bbfb3" }} />利好方向</span>
          <span className="inline-flex items-center gap-1"><i className="w-2 h-2 rounded-full inline-block" style={{ background: "#c99b8e" }} />风险压力</span>
          <span className="inline-flex items-center gap-1"><i className="w-2 h-2 rounded-full inline-block" style={{ background: "#d9c79e" }} />后续看点</span>
        </div>
      </div>

      {nodes.length === 0 && emptyMessage && (
        <div className="absolute inset-0 flex items-center justify-center p-6 text-center">
          <p className="text-sm" style={{ color: "var(--text-secondary)" }}>{emptyMessage}</p>
        </div>
      )}
    </div>
  );
}
