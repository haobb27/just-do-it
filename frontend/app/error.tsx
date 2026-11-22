"use client";

import Link from "next/link";

export default function ErrorPage({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return <section className="notice notice-error" role="alert"><h1>页面暂时无法显示</h1><p>请重试加载，或返回资讯仪表盘。不会自动替换为演示内容。</p><div className="actions"><button className="button" onClick={reset}>重试加载</button><Link className="text-link" href="/">返回资讯仪表盘</Link></div></section>;
}
