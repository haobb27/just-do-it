import EventDossier from "@/components/event-dossier";

export default async function DossierPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <EventDossier id={id} />;
}
