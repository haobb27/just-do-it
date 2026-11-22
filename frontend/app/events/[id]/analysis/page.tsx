import type { Metadata } from "next";
import EventView from "@/components/event-view";

export const metadata: Metadata = { title: "结构分析与引用" };

export default async function AnalysisPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <EventView id={id} showAnalysis />;
}
