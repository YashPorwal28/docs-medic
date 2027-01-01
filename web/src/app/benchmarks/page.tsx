import type { Metadata } from "next";
import { BenchmarkTables } from "@/components/benchmark-tables";

export const metadata: Metadata = { title: "Benchmarks · Docs Medic" };

export default function BenchmarksPage() {
  return (
    <>
      <h1 className="mb-2 text-3xl font-bold tracking-tight">Benchmarks</h1>
      <p className="mb-8 max-w-2xl text-muted">
        Read from the files in benchmark/results. The fixtures are small and their faults planted, so these
        numbers say little about large repositories.
      </p>
      <BenchmarkTables />
    </>
  );
}
