import { RecentRuns } from "@/components/recent-runs";
import { StartForm } from "@/components/start-form";

export default function Home() {
  return (
    <>
      <h1 className="mb-2 text-3xl font-bold tracking-tight">Find where your setup guide breaks</h1>
      <p className="mb-8 max-w-2xl text-muted">
        Docs Medic follows the guide step by step in a throwaway sandbox. When a step fails it
        proposes a docs change and reruns the whole guide to check it.
      </p>
      <div className="grid grid-cols-1 gap-12 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <StartForm />
        <RecentRuns />
      </div>
    </>
  );
}
