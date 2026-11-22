import Link from "next/link";

export default function NotFound() {
  return <section className="card empty-state"><p className="eyebrow">404</p><h1>页面不存在</h1><p>请检查地址，或返回仪表盘重新选择资讯。</p><Link className="button button-primary" href="/">返回资讯仪表盘</Link></section>;
}
