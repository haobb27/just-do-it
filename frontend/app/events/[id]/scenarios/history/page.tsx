import ScenarioArchive from "@/components/scenario-archive";

export default async function HistoryPage({ params, searchParams }: {
  params: Promise<{ id: string }>; searchParams: Promise<{ branch?: string; revision?: string }>;
}) {
  const { id } = await params;
  const { branch, revision } = await searchParams;
  return <ScenarioArchive key={id + branch} eventId={id} mode="history" initialBranch={branch} initialRevision={revision} />;
}
