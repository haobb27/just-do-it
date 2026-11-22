import type { Metadata } from "next";
import EventView from "@/components/event-view";

export const metadata: Metadata = { title: "事件详情" };

export default async function EventPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <EventView id={id} />;
}
