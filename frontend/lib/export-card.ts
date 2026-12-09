/** High-DPI Matte Obsidian Future Direction Card PNG Exporter (100% client-side, zero server dependency). */
import type { EventOut, ImpactGraph } from "@/lib/types";
import type { ForecastSummary } from "@/lib/forecast-api";

function wrapLines(ctx: CanvasRenderingContext2D, text: string, maxWidth: number, maxLines = 4): string[] {
  const clean = (text || "").replace(/\s+/g, " ").trim();
  if (!clean) return [];
  const lines: string[] = [];
  let line = "";
  for (const ch of Array.from(clean)) {
    const test = line + ch;
    if (ctx.measureText(test).width > maxWidth && line.length > 0) {
      lines.push(line);
      line = ch;
      if (lines.length >= maxLines) {
        const last = lines[lines.length - 1];
        lines[lines.length - 1] = last.length > 2 ? last.slice(0, -1) + "…" : last + "…";
        return lines;
      }
    } else {
      line = test;
    }
  }
  if (line) lines.push(line);
  return lines.slice(0, maxLines);
}

function drawRoundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.lineTo(x + w - r, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + r);
  ctx.lineTo(x + w, y + h - r);
  ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  ctx.lineTo(x + r, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - r);
  ctx.lineTo(x, y + r);
  ctx.quadraticCurveTo(x, y, x + r, y);
  ctx.closePath();
}

export function exportDirectionCardPng(
  event: EventOut,
  graph: ImpactGraph,
  forecasts: ForecastSummary[] = [],
): boolean {
  if (typeof document === "undefined") return false;
  const width = 960;
  const pad = 56;
  const innerW = width - pad * 2;

  const direct = graph.impacts.filter((i) => i.parent_ids.length === 0).slice(0, 5);
  const indirect = graph.impacts.filter((i) => i.parent_ids.length > 0).slice(0, 5);
  const topForecast = forecasts[0] || null;

  // Estimate generous dynamic height so nothing ever clips
  const estHeight = Math.max(
    900,
    380 + direct.length * 106 + (indirect.length ? 54 + indirect.length * 98 : 0) + (topForecast ? 130 : 0) + 110,
  );

  const dpr = 2;
  const canvas = document.createElement("canvas");
  canvas.width = width * dpr;
  canvas.height = estHeight * dpr;
  const ctx = canvas.getContext("2d");
  if (!ctx) return false;
  ctx.scale(dpr, dpr);

  // 1. Matte Obsidian Gradient Backdrop
  const bg = ctx.createLinearGradient(0, 0, width, estHeight);
  bg.addColorStop(0, "#15171c");
  bg.addColorStop(0.5, "#111215");
  bg.addColorStop(1, "#0c0d10");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, width, estHeight);

  // Subtle dot grid texture
  ctx.fillStyle = "rgba(255,255,255,0.032)";
  for (let gx = 28; gx < width; gx += 28) {
    for (let gy = 28; gy < estHeight; gy += 28) {
      ctx.fillRect(gx, gy, 1, 1);
    }
  }

  // Soft outer border frame
  drawRoundedRect(ctx, 20, 20, width - 40, estHeight - 40, 24);
  ctx.strokeStyle = "rgba(255,255,255,0.08)";
  ctx.lineWidth = 1;
  ctx.stroke();

  let y = 64;

  // 2. Top Brand Row
  ctx.font = '600 18px "Inter", "PingFang SC", "Microsoft YaHei", sans-serif';
  ctx.fillStyle = "#f0f2f6";
  ctx.fillText("◎  FutureLens · 未来透镜", pad, y);

  ctx.font = '400 14px "Inter", "PingFang SC", "Microsoft YaHei", sans-serif';
  ctx.fillStyle = "#8a8f9b";
  const dateStr = (event.created_at || new Date().toISOString()).slice(0, 10);
  const srcText = `来源：${event.news?.source_name || "官方一手"}  ·  ${dateStr}`;
  const srcW = ctx.measureText(srcText).width;
  ctx.fillText(srcText, width - pad - srcW, y);

  y += 22;
  ctx.strokeStyle = "rgba(255,255,255,0.08)";
  ctx.beginPath();
  ctx.moveTo(pad, y);
  ctx.lineTo(width - pad, y);
  ctx.stroke();

  // 3. Event Title & Core Summary
  y += 42;
  ctx.font = '700 28px "Inter", "PingFang SC", "Microsoft YaHei", sans-serif';
  ctx.fillStyle = "#f5f7fb";
  const titleLines = wrapLines(ctx, event.title, innerW, 3);
  for (const line of titleLines) {
    ctx.fillText(line, pad, y);
    y += 39;
  }

  y += 6;
  ctx.font = '400 16px "Inter", "PingFang SC", "Microsoft YaHei", sans-serif';
  ctx.fillStyle = "#b8bdc8";
  const sumLines = wrapLines(ctx, event.summary, innerW, 3);
  for (const line of sumLines) {
    ctx.fillText(line, pad, y);
    y += 26;
  }

  // 4. Direct Impacts Section
  y += 24;
  ctx.font = '600 15px "Inter", "PingFang SC", "Microsoft YaHei", sans-serif';
  ctx.fillStyle = "#9bbfb3";
  ctx.fillText("●  接下来最直接的变化", pad, y);
  y += 18;

  const drawImpactCard = (
    target: string,
    direction: string,
    description: string,
    indentX: number,
  ) => {
    const cardX = pad + indentX;
    const cardW = innerW - indentX;
    ctx.font = '400 15px "Inter", "PingFang SC", "Microsoft YaHei", sans-serif';
    const descLines = wrapLines(ctx, description, cardW - 36, 2);
    const cardH = 44 + descLines.length * 23 + 14;

    drawRoundedRect(ctx, cardX, y, cardW, cardH, 14);
    ctx.fillStyle = "rgba(255,255,255,0.035)";
    ctx.fill();
    ctx.strokeStyle =
      direction === "positive"
        ? "rgba(155,191,179,0.28)"
        : direction === "negative"
          ? "rgba(201,155,142,0.28)"
          : "rgba(255,255,255,0.10)";
    ctx.lineWidth = 1;
    ctx.stroke();

    // Vertical connector tick when indented
    if (indentX > 0) {
      ctx.strokeStyle = "rgba(240,242,246,0.22)";
      ctx.beginPath();
      ctx.moveTo(pad + 14, y - 10);
      ctx.lineTo(pad + 14, y + 24);
      ctx.lineTo(cardX - 6, y + 24);
      ctx.stroke();
    }

    const dirLabel = direction === "positive" ? "偏利好 ↗" : direction === "negative" ? "有压力 ↘" : "有好有坏 ⇄";
    const dirColor = direction === "positive" ? "#9bbfb3" : direction === "negative" ? "#c99b8e" : "#c4c8d0";

    ctx.font = '600 16px "Inter", "PingFang SC", "Microsoft YaHei", sans-serif';
    ctx.fillStyle = "#f2f4f8";
    ctx.fillText(target.slice(0, 28), cardX + 18, y + 29);

    ctx.font = '500 13px "Inter", "PingFang SC", "Microsoft YaHei", sans-serif';
    ctx.fillStyle = dirColor;
    const dw = ctx.measureText(dirLabel).width;
    ctx.fillText(dirLabel, cardX + cardW - 18 - dw, y + 28);

    ctx.font = '400 14.5px "Inter", "PingFang SC", "Microsoft YaHei", sans-serif';
    ctx.fillStyle = "#aeb3bf";
    let ly = y + 54;
    for (const dl of descLines) {
      ctx.fillText(dl, cardX + 18, ly);
      ly += 22;
    }

    y += cardH + 12;
  };

  for (const imp of direct) {
    drawImpactCard(imp.target, imp.direction, imp.description, 0);
  }

  // 5. Deeper Indirect Chain Section
  if (indirect.length > 0) {
    y += 14;
    ctx.font = '600 15px "Inter", "PingFang SC", "Microsoft YaHei", sans-serif';
    ctx.fillStyle = "#d2d6df";
    ctx.fillText("↳  顺着往后延伸的连锁反应", pad, y);
    y += 18;
    for (const imp of indirect) {
      drawImpactCard(imp.target, imp.direction, imp.description, 32);
    }
  }

  // 6. Key Watchpoint / Forecast Beacon
  if (topForecast) {
    y += 14;
    const boxH = 88;
    drawRoundedRect(ctx, pad, y, innerW, boxH, 14);
    ctx.fillStyle = "rgba(217,199,158,0.09)";
    ctx.fill();
    ctx.strokeStyle = "rgba(217,199,158,0.32)";
    ctx.stroke();

    ctx.font = '600 14px "Inter", "PingFang SC", "Microsoft YaHei", sans-serif';
    ctx.fillStyle = "#d9c79e";
    ctx.fillText("✦  后续重点验证看点", pad + 18, y + 28);

    ctx.font = '400 15px "Inter", "PingFang SC", "Microsoft YaHei", sans-serif';
    ctx.fillStyle = "#f0e8d4";
    const fLines = wrapLines(ctx, topForecast.definition.question || topForecast.definition.rule.metric, innerW - 36, 2);
    fLines.forEach((fl, i) => ctx.fillText(fl, pad + 18, y + 54 + i * 22));
    y += boxH + 18;
  }

  // 7. Footer Watermark
  const footY = estHeight - 44;
  ctx.font = '400 12.5px "Inter", "PingFang SC", "Microsoft YaHei", sans-serif';
  ctx.fillStyle = "#6c727f";
  ctx.fillText("基于全球一手公开信源梳理的未来走向图 · 仅供趋势观察参考", pad, footY);
  const tag = "FutureLens 未来透镜";
  const tw = ctx.measureText(tag).width;
  ctx.fillText(tag, width - pad - tw, footY);

  // Trigger clean PNG download
  const dataUrl = canvas.toDataURL("image/png");
  const a = document.createElement("a");
  a.href = dataUrl;
  const safeName = (event.title || "futurelens").replace(/[\\/:*?"<>|\s]+/g, "_").slice(0, 28);
  a.download = `FutureLens_走向图_${safeName}.png`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  return true;
}
