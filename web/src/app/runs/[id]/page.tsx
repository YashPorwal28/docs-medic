import { RunScreen } from "@/components/run-screen";

export default async function RunPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  // Keyed so that moving between runs never carries events or selection across.
  return <RunScreen key={id} id={id} />;
}
