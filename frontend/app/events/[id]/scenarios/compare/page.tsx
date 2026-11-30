import ScenarioArchive from "@/components/scenario-archive";

export default async function ComparePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ScenarioArchive key={id} eventId={id} mode="compare" />;
}
