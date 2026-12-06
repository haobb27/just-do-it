import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "FutureLens · 资讯分析工作台", template: "%s · FutureLens" },
  description: "AI 行业海外资讯与结构化事件分析。区分事实、官方声明、推断和假设，保留引用与分析限制。",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="zh-CN"><body>
    <a className="skip-link" href="#main-content">跳转到主要内容</a>
    <header className="site-header"><div className="header-inner"><Link className="brand" href="/" aria-label="FutureLens 情报工作台"><span className="brand-mark" aria-hidden="true">F</span>FutureLens</Link><nav aria-label="主导航"><Link href="/">今日情报</Link><Link href="/world">世界事件</Link><Link href="/reviews">影响审核</Link><Link href="/forecasts">预测校准</Link><Link href="/history">历史验证</Link></nav><span className="header-note">世界情报与因果沙盘</span></div></header>
    <main id="main-content" className="main-shell">{children}</main>
    <footer className="site-footer"><span>FutureLens · v1.1 因果沙盘工作台</span><span>以原文为依据 · 区分事实与推断</span><span>时间均为北京时间（UTC+8）</span></footer>
  </body></html>;
}
