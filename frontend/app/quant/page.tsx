import { Suspense } from "react";
import QuantWorkbench from "@/components/quant-workbench";

export default function QuantPage() {
  return (
    <Suspense
      fallback={
        <div className="max-w-6xl mx-auto px-6 py-12">
          <div className="h-10 w-64 rounded animate-pulse" style={{ background: "var(--bg-surface)" }} />
        </div>
      }
    >
      <QuantWorkbench />
    </Suspense>
  );
}
