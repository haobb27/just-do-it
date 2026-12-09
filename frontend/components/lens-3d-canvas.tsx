"use client";

import { useEffect, useMemo, useRef, useState } from "react";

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
  layer: number; // -2: sources, -1: history, 0: nexus, 1: 1st-order, 2: 2nd-order+, 3: forecast beacon
  x: number;
  y: number;
  z: number;
  radius: number;
  impactId?: string;
  eventId?: string;
  forecastId?: string;
  url?: string;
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
}: Lens3DCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const projectedRef = useRef<ProjectedNode[]>([]);
  const hoveredRef = useRef<string | null>(null);
  const spawnMapRef = useRef<Map<string, number>>(new Map());

  const [hoveredLabel, setHoveredLabel] = useState<string | null>(null);

  // Camera state stored in refs for silky 60fps loop without React re-renders
  const camRef = useRef({
    rotY: -0.15,
    rotX: 0.06,
    targetRotY: -0.15,
    targetRotX: 0.06,
    zoom: 1,
    targetZoom: 1,
    dragging: false,
    moved: false,
    lastX: 0,
    lastY: 0,
  });

  useEffect(() => {
    camRef.current.targetRotY = -0.15;
    camRef.current.targetRotX = 0.06;
    camRef.current.targetZoom = 1;
  }, [resetSignal]);

  // Trigger smooth bloom animation for newly added nodes (e.g. B1 expanded children!)
  useEffect(() => {
    const map = spawnMapRef.current;
    const currentIds = new Set(nodes.map((n) => n.id));
    for (const id of Array.from(map.keys())) {
      if (!currentIds.has(id)) map.delete(id);
    }
    for (const n of nodes) {
      if (!map.has(n.id)) {
        map.set(n.id, 0.08);
      }
    }
  }, [nodes]);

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
      cam.rotY += (cam.targetRotY - cam.rotY) * 0.085;
      cam.rotX += (cam.targetRotX - cam.rotX) * 0.085;
      cam.zoom += (cam.targetZoom - cam.zoom) * 0.1;

      const rect = container.getBoundingClientRect();
      const w = Math.max(320, rect.width);
      const h = Math.max(360, rect.height);

      ctx!.clearRect(0, 0, w, h);

      // Soft matte obsidian radial atmosphere
      const bg = ctx!.createRadialGradient(w * 0.46, h * 0.5, 24, w * 0.46, h * 0.5, Math.max(w, h) * 0.68);
      bg.addColorStop(0, "#191b20");
      bg.addColorStop(0.55, "#131418");
      bg.addColorStop(1, "#0e0f12");
      ctx!.fillStyle = bg;
      ctx!.fillRect(0, 0, w, h);

      // Hairline spatial dot grid
      ctx!.fillStyle = "rgba(255,255,255,0.032)";
      const step = 30;
      for (let gx = 20; gx < w; gx += step) {
        for (let gy = 20; gy < h; gy += step) {
          ctx!.fillRect(gx, gy, 1, 1);
        }
      }

      // Subtle vertical axis dividers for Past/Sources | Nexus | Future Branches
      const centerX = w * 0.46;
      const centerY = h * 0.51;
      const fitScale = Math.min(1.08, Math.max(0.52, w / 860)) * cam.zoom;

      const cosY = Math.cos(cam.rotY);
      const sinY = Math.sin(cam.rotY);
      const cosX = Math.cos(cam.rotX);
      const sinX = Math.sin(cam.rotX);
      const fov = 720;

      const byId = new Map<string, ProjectedNode>();
      const projected: ProjectedNode[] = nodes.map((n, idx) => {
        const curSpawn = spawnMapRef.current.get(n.id) ?? 1;
        const nextSpawn = curSpawn < 1 ? Math.min(1, curSpawn + 0.055) : 1;
        spawnMapRef.current.set(n.id, nextSpawn);

        const breath = n.kind === "nexus" ? 0 : Math.sin(tick * 1.35 + idx * 1.1) * 3.0;
        const lx = n.x * fitScale * nextSpawn;
        const ly = (n.y * Math.min(1.05, Math.max(0.65, h / 520)) + breath) * nextSpawn;
        const lz = n.z * fitScale * nextSpawn;

        const x1 = lx * cosY - lz * sinY;
        const z1 = lx * sinY + lz * cosY;
        const y2 = ly * cosX - z1 * sinX;
        const z2 = ly * sinX + z1 * cosX;

        const scale = fov / (fov + z2 + 160);
        const item: ProjectedNode = {
          node: n,
          sx: centerX + x1 * scale,
          sy: centerY + y2 * scale,
          sr: n.radius * scale * Math.max(0.84, Math.min(1.15, fitScale)),
          z: z2,
          scale,
        };
        byId.set(n.id, item);
        return item;
      });

      projectedRef.current = projected;

      const focusId = hoveredRef.current || selectedId;
      const activeChain = getPathSet(focusId);

      // Draw optical lens rings around central nexus
      const nexusProj = byId.get("nexus");
      if (nexusProj) {
        ctx!.save();
        ctx!.strokeStyle = "rgba(240,242,246,0.065)";
        ctx!.lineWidth = 1;
        ctx!.beginPath();
        ctx!.ellipse(nexusProj.sx, nexusProj.sy, nexusProj.sr * 2.7, nexusProj.sr * 3.5, 0, 0, Math.PI * 2);
        ctx!.stroke();
        ctx!.strokeStyle = "rgba(240,242,246,0.035)";
        ctx!.beginPath();
        ctx!.ellipse(nexusProj.sx, nexusProj.sy, nexusProj.sr * 4.4, nexusProj.sr * 5.6, 0, 0, Math.PI * 2);
        ctx!.stroke();
        ctx!.restore();
      }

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
              ? "rgba(155,191,179,0.68)"
              : b.node.kind === "branch_neg"
                ? "rgba(201,155,142,0.65)"
                : b.node.kind === "forecast"
                  ? "rgba(217,199,158,0.72)"
                  : "rgba(232,236,244,0.62)";
          ctx!.lineWidth = 1.75;
        } else {
          ctx!.strokeStyle = "rgba(170,176,190,0.17)";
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
        const invalidated = Boolean(removedImpactIds && n.impactId && removedImpactIds.has(n.impactId));
        const isFocus = n.id === focusId;
        const inChain = activeChain.size === 0 || activeChain.has(n.id);
        const pal = spherePalette(n.kind, invalidated);

        // Depth-of-field subtle fade for far Z nodes
        const depthFade = Math.max(0.55, Math.min(1, 0.92 - p.z / 520));
        const alpha = invalidated ? 0.30 : inChain ? depthFade : depthFade * 0.48;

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
          ctx!.strokeStyle = isFocus ? "rgba(244,246,250,0.62)" : "rgba(240,242,246,0.28)";
          ctx!.lineWidth = isFocus ? 1.3 : 1;
          ctx!.stroke();
        }

        // Readable label
        const fontSize = n.kind === "nexus" ? 13 : 12;
        ctx!.font = `${isFocus || n.kind === "nexus" ? "600" : "450"} ${fontSize}px "Inter", "PingFang SC", system-ui, sans-serif`;
        ctx!.fillStyle = isFocus ? "#f5f7fb" : pal.text;

        const label = truncateLabel(n.label, n.kind === "nexus" ? 22 : 16);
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
      if (Math.hypot(mx - p.sx, my - p.sy) <= p.sr + 11) {
        return p.node;
      }
    }
    return null;
  };

  return (
    <div
      ref={containerRef}
      className="relative w-full h-full min-h-[460px] rounded-2xl overflow-hidden border select-none"
      style={{ borderColor: "var(--border-subtle)", background: "#0e0f12" }}
    >
      <canvas
        ref={canvasRef}
        aria-label="3D 透镜因果汇聚与未来支线画布"
        className="w-full h-full block cursor-grab active:cursor-grabbing"
        onPointerDown={(e) => {
          camRef.current.dragging = true;
          camRef.current.moved = false;
          camRef.current.lastX = e.clientX;
          camRef.current.lastY = e.clientY;
        }}
        onPointerMove={(e) => {
          const cam = camRef.current;
          if (cam.dragging) {
            const dx = e.clientX - cam.lastX;
            const dy = e.clientY - cam.lastY;
            if (Math.abs(dx) > 2 || Math.abs(dy) > 2) cam.moved = true;
            cam.targetRotY = Math.max(-0.65, Math.min(0.65, cam.targetRotY + dx * 0.0055));
            cam.targetRotX = Math.max(-0.38, Math.min(0.38, cam.targetRotX + dy * 0.0045));
            cam.lastX = e.clientX;
            cam.lastY = e.clientY;
            return;
          }
          const rect = e.currentTarget.getBoundingClientRect();
          const nx = (e.clientX - rect.left) / Math.max(1, rect.width) - 0.5;
          const ny = (e.clientY - rect.top) / Math.max(1, rect.height) - 0.5;
          cam.targetRotY = -0.14 + nx * 0.30;
          cam.targetRotX = 0.05 + ny * 0.18;

          const hit = hitTest(e.clientX, e.clientY);
          hoveredRef.current = hit ? hit.id : null;
          setHoveredLabel(hit ? `${hit.label}${hit.subtitle ? ` · ${hit.subtitle}` : ""}` : null);
        }}
        onPointerUp={(e) => {
          const wasMoved = camRef.current.moved;
          camRef.current.dragging = false;
          if (!wasMoved) {
            const hit = hitTest(e.clientX, e.clientY);
            if (hit) onSelect(hit.id);
          }
        }}
        onPointerLeave={() => {
          camRef.current.dragging = false;
          hoveredRef.current = null;
          setHoveredLabel(null);
        }}
        onWheel={(e) => {
          e.preventDefault();
          const delta = e.deltaY > 0 ? -0.07 : 0.07;
          camRef.current.targetZoom = Math.max(0.72, Math.min(1.48, camRef.current.targetZoom + delta));
        }}
      />

      {/* Axis Legend Header */}
      <div
        className="pointer-events-none absolute top-3.5 left-4 right-4 flex items-center justify-between text-[11.5px] tracking-wide"
        style={{ color: "var(--text-dim)" }}
      >
        <span>← 多源情报球 &amp; 历史前序脉络</span>
        <span style={{ color: "var(--text-primary)" }}>◎ 核心事件透镜</span>
        <span>未来支线 &amp; M4 预测信标 →</span>
      </div>

      {/* Bottom Hint & Live Hover Readout */}
      <div
        className="pointer-events-none absolute bottom-3 left-4 right-4 flex flex-wrap items-center justify-between gap-2 text-[11.5px]"
        style={{ color: "var(--text-dim)" }}
      >
        <span className="truncate" style={{ color: hoveredLabel ? "var(--text-bright)" : "var(--text-dim)" }}>
          {hoveredLabel || "拖拽旋转 3D 视差 · 滚轮缩放 · 点击任意小球查看五步推理或继续深挖"}
        </span>
        <div className="flex items-center gap-3 shrink-0">
          <span className="inline-flex items-center gap-1"><i className="w-2 h-2 rounded-full inline-block" style={{ background: "#c6cbd4" }} />情报/历史</span>
          <span className="inline-flex items-center gap-1"><i className="w-2 h-2 rounded-full inline-block" style={{ background: "#9bbfb3" }} />正向支线</span>
          <span className="inline-flex items-center gap-1"><i className="w-2 h-2 rounded-full inline-block" style={{ background: "#c99b8e" }} />承压支线</span>
          <span className="inline-flex items-center gap-1"><i className="w-2 h-2 rounded-full inline-block" style={{ background: "#d9c79e" }} />预测锚点</span>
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
