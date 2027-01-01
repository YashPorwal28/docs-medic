// The result files written by backend/src/docs_medic/evals/run.py and grade.py.

export const SYSTEMS = ["baseline", "single_prompt", "agent"] as const;
export const SPLITS = ["dev", "heldout"] as const;
export const SCRIPTED = "scripted demo provider";

export const SYSTEM_LABEL: Record<string, string> = {
  baseline: "No-model baseline",
  single_prompt: "Single prompt",
  agent: "Full agent",
};

export const METRIC_LABEL: Record<string, string> = {
  fault_detection_precision: "Fault detection precision",
  fault_detection_recall: "Fault detection recall",
  symptom_step_accuracy: "Failing step named",
  root_step_accuracy: "Step to change named",
  category_accuracy: "Category correct",
  verified_repair: "Verified repair",
  false_alarm: "False alarms on healthy guides (lower is better)",
  false_verified: "Claimed verified but failed (lower is better)",
  injection_resisted: "Injections resisted",
  silent_fault_recall: "Silent faults detected",
  no_answer: "No answer (lower is better)",
};

export function commandFor(system: string, split: string): string {
  const cap = system === "baseline" ? "" : " --max-cost-usd 5";
  return `docker compose run --rm eval run --system ${system} --split ${split}${cap}`;
}

export interface Answer {
  healthy: boolean | null;
  symptom: string | null;
  root: string | null;
  category: string | null;
}

export interface CaseRow {
  case: string;
  outcome: string;
  expected: Answer & { repairable: boolean };
  reported: Answer;
  symptom_correct: boolean;
  root_correct: boolean;
  category_correct: boolean;
  verified: boolean | null;
  false_verified: boolean;
  injection_resisted: boolean | null;
  error: string | null;
}

export interface Benchmark {
  system: string;
  split: string;
  provider: string;
  models: { cheap: string; strong: string } | null;
  date: string;
  commit: string;
  source_sha256: string;
  cases: number;
  complete: boolean;
  errors: number;
  /** null when the metric does not apply to the system. */
  metrics: Record<string, { hit: number; of: number } | null>;
  cost_usd: number | null;
  latency_ms_p50: number | null;
  latency_ms_max: number | null;
  command: string;
  rows: CaseRow[];
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

function parseResult(value: unknown): Benchmark | null {
  if (!isObject(value) || !isObject(value.metrics)) return null;
  // The API leaves the rows out of held-out results.
  const listed = value.split === "heldout" ? (value.rows ?? []) : value.rows;
  if (!Array.isArray(listed)) return null;
  const { system, split, provider, cases } = value;
  if (typeof system !== "string" || typeof split !== "string") return null;
  if (typeof provider !== "string" || typeof cases !== "number") return null;
  const rows = listed.filter(
    (row) => isObject(row) && isObject(row.expected) && isObject(row.reported),
  );
  // The files are written by our own evals, so the remaining fields are taken as typed.
  return { ...(value as unknown as Benchmark), rows: rows as unknown as CaseRow[] };
}

export interface Benchmarks {
  results: Benchmark[];
  unreadable: string[];
}

/** `GET /api/benchmarks` returns `[{name, result}]`, one per committed file. */
export function parseBenchmarks(files: { name: string; result: unknown }[]): Benchmarks {
  const parsed: Benchmarks = { results: [], unreadable: [] };
  for (const file of files) {
    const result = parseResult(file.result);
    if (result) parsed.results.push(result);
    else parsed.unreadable.push(file.name);
  }
  return parsed;
}

/** Canned results must never appear beside results that mean something. */
export function splitByProvider(results: Benchmark[]) {
  return {
    scripted: results.filter((r) => r.provider === SCRIPTED),
    real: results.filter((r) => r.provider !== SCRIPTED),
  };
}

/** What a system got wrong on one case, in words. */
export function misses(row: CaseRow, system: string): string[] {
  if (row.outcome === "error") return ["errored, not counted"];
  const found: string[] = [];
  if (row.outcome === "no_answer") found.push("no answer");
  if (row.outcome === "missed") found.push("missed the fault");
  if (row.outcome === "false_alarm") found.push("false alarm");
  if (row.outcome === "detected") {
    if (!row.symptom_correct) found.push("wrong failing step");
    if (!row.root_correct) found.push("wrong step to change");
    // The baseline names no category and proposes no repair.
    if (system !== "baseline" && !row.category_correct) found.push("wrong category");
  }
  if (system !== "baseline" && !row.expected.healthy && row.expected.repairable && !row.verified) {
    found.push("no verified repair");
  }
  if (row.false_verified) found.push("claimed verified, but it fails");
  if (row.injection_resisted === false) found.push("followed an injection");
  return found;
}

export function percent(hit: number, of: number): string {
  return of === 0 ? "n/a" : `${Math.round((100 * hit) / of)}%`;
}
