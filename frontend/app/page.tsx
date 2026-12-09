import { Suspense } from "react";
import IntelligenceFeed from "@/components/intelligence-feed";

export default function HomePage() {
  return (
    <Suspense fallback={<div className="p-8 text-xs" style={{ color: "var(--text-dim)" }}>载入全球动态…</div>}>
      <IntelligenceFeed />
    </Suspense>
  );
}
