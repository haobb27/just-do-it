import ScenarioWorkspace from "@/components/scenario-workspace";

export default async function ScenariosPage({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ change?: string | string[]; branch?: string | string[] }>;
}) {
  const { id } = await params;
  const { change, branch } = await searchParams;
  return <ScenarioWorkspace
    key={id} eventId={id} initialChange={typeof change === "string" ? change : undefined}
    branchId={typeof branch === "string" ? branch : undefined}
  />;
}
