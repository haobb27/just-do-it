import { NextResponse } from "next/server";

const backendUrl = (process.env.BACKEND_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");

export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  try {
    const url = new URL(request.url);
    const base = `${url.protocol}//${url.host}`;
    const res = await fetch(`${backendUrl}/api/v1/llms.txt?base_url=${encodeURIComponent(base)}`, {
      cache: "no-store",
      headers: { Accept: "text/markdown, text/plain" },
    });
    const text = await res.text();
    return new NextResponse(text, {
      status: res.status,
      headers: {
        "Content-Type": "text/markdown; charset=utf-8",
        "Cache-Control": "no-store",
      },
    });
  } catch {
    return new NextResponse("# FutureLens\n\nBackend temporarily unavailable.\n", {
      status: 503,
      headers: { "Content-Type": "text/markdown; charset=utf-8" },
    });
  }
}
