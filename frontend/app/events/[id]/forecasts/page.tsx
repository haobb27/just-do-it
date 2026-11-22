import ForecastWorkspace from "@/components/forecast-workspace";

export default async function ForecastPage({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ forecast?: string | string[]; scenario?: string | string[] }>;
}) {
  const { id } = await params;
  const { forecast, scenario } = await searchParams;
  return <ForecastWorkspace key={id} eventId={id} forecastId={typeof forecast === "string" ? forecast : undefined}
    scenarioId={typeof scenario === "string" ? scenario : undefined} />;
}
