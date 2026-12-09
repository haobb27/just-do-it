import { Suspense } from "react";
import PredictStudio from "@/components/predict-studio";

export default function PredictPage() {
  return (
    <Suspense
      fallback={
        <div className="p-8 text-xs" style={{ color: "var(--text-secondary)" }}>
          正在载入 3D 未来透镜沙盘…
        </div>
      }
    >
      <PredictStudio />
    </Suspense>
  );
}
