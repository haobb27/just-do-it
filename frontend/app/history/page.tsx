import type { Metadata } from "next";
import HistoryWorkspace from "@/components/history-workspace";

export const metadata: Metadata = { title: "历史验证" };

export default function HistoryPage() {
  return <HistoryWorkspace />;
}
