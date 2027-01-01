// Mirrors backend/src/docs_medic/models.py.

export type Category = "docs_bug" | "environment" | "code_bug" | "agent_mistake" | "unsure";

export type RunStatus =
  | "queued"
  | "running"
  | "awaiting_approval"
  | "healthy"
  | "diagnosed"
  | "approved"
  | "rejected"
  | "failed"
  | "cancelled";

export const TERMINAL: ReadonlySet<RunStatus> = new Set<RunStatus>([
  "healthy",
  "diagnosed",
  "approved",
  "rejected",
  "failed",
  "cancelled",
]);

export type SkipReason =
  "already_satisfied" | "alternative" | "optional" | "other_platform" | "placeholder";

export interface Step {
  ordinal: number;
  kind: "command" | "server" | "write_file";
  command: string;
  file: string;
  line_start: number;
  line_end: number;
  write_path: string | null;
  write_content: string | null;
  expected: string | null;
  skip: SkipReason | null;
}

export interface Plan {
  guide: string;
  steps: Step[];
  prerequisites: string[];
  network: "none" | "registry";
  starts_in_project: boolean;
  /** Code blocks that could not be read as steps, as "README.md:41-44". Older plans lack it. */
  ignored?: string[];
}

export interface ExecResult {
  status: "exited" | "running" | "timeout" | "output_limit" | "sandbox_dead";
  exit_code: number | null;
  output: string;
  truncated: boolean;
  duration_ms: number;
}

export interface StepResult {
  step: Step;
  outcome: "passed" | "failed" | "skipped";
  reason: string | null;
  result: ExecResult | null;
}

export interface Evidence {
  source: string;
  quote: string;
  line: number | null;
}

export interface Diagnosis {
  category: Category;
  summary: string;
  explanation: string;
  failing_step: number;
  root_step: number;
  evidence: Evidence[];
  confidence: "low" | "medium" | "high";
}

export type Verdict =
  "verified" | "still_failing" | "goal_not_met" | "hides_failure" | "rejected_by_policy";

export interface Verification {
  attempt: number;
  diff: string;
  rationale: string;
  verdict: Verdict;
  problems: string[];
  warnings: string[];
}

export type Source =
  { kind: "fixture"; fixture_id: string } | { kind: "github"; url: string; ref: string | null };

export interface RunRequest {
  source: Source;
  guide_path?: string;
  goal?: { command: string; contains: string | null };
}

export type Provider = "scripted" | "openai";

export interface RunSummary {
  id: string;
  title: string;
  source: Source;
  commit_sha: string | null;
  status: RunStatus;
  provider: Provider;
  cost_usd: number;
  created_at: string;
  finished_at: string | null;
}

export interface LlmCall {
  node: string;
  model: string;
  tier: "cheap" | "strong" | "embedding";
  input_tokens: number;
  cached_tokens: number;
  output_tokens: number;
  cost_usd: number;
  latency_ms: number;
  status: "ok" | "invalid" | "error";
  cache_hit: boolean;
}

export interface NodeTrace {
  node: string;
  started_at: string;
  duration_ms: number;
  status: "ok" | "error";
  calls: LlmCall[];
}

export interface RunDetail extends RunSummary {
  guide: string | null;
  guide_text: string | null;
  plan: Plan | null;
  attempts: StepResult[][];
  diagnosis: Diagnosis | null;
  verifications: Verification[];
  trace: NodeTrace[];
  error: string | null;
  goal: { command: string; contains: string | null } | null;
  goal_output: string | null;
}

export type RunEvent = { seq: number; at: string } & (
  | { type: "status"; data: { status: RunStatus; decision?: string; note?: string | null } }
  | { type: "node"; data: { node: string; notes?: string[]; passed?: boolean; output?: string } }
  | { type: "plan"; data: { plan: Plan } }
  | { type: "step_started"; data: { attempt: number; ordinal: number; command: string } }
  | { type: "step_finished"; data: { attempt: number; result: StepResult } }
  | { type: "diagnosis"; data: { diagnosis: Diagnosis } }
  | { type: "verification"; data: { verification: Verification } }
  | { type: "done"; data: { status: RunStatus; error?: string | null } }
);

export const EVENT_TYPES: RunEvent["type"][] = [
  "status",
  "node",
  "plan",
  "step_started",
  "step_finished",
  "diagnosis",
  "verification",
  "done",
];

export interface Meta {
  provider: Provider;
  provider_label: string;
  models: { cheap: string; strong: string; embedding: string | null } | null;
  max_cost_usd: number;
}

export interface Fixture {
  id: string;
  title: string;
  project: string;
  language: string;
  blurb: string;
  scripted: boolean;
}
