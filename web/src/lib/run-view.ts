import {
  TERMINAL,
  type Diagnosis,
  type Plan,
  type RunDetail,
  type RunEvent,
  type RunStatus,
  type StepResult,
  type Verification,
} from "./types";

/** Keeps events unique and ordered by seq, so replays after a reconnect change nothing. */
export function addEvent(events: readonly RunEvent[], event: RunEvent): readonly RunEvent[] {
  let at = events.length;
  while (at > 0 && events[at - 1]!.seq >= event.seq) {
    if (events[at - 1]!.seq === event.seq) return events;
    at -= 1;
  }
  return [...events.slice(0, at), event, ...events.slice(at)];
}

export interface GoalResult {
  passed: boolean;
  output: string;
}

export interface RunningStep {
  attempt: number;
  ordinal: number;
  command: string;
}

export interface RunView {
  status: RunStatus;
  plan: Plan | null;
  /** Step results by attempt, then by step ordinal. Attempt 0 is the first run. */
  attempts: Map<number, Map<number, StepResult>>;
  running: RunningStep | null;
  diagnosis: Diagnosis | null;
  verifications: Verification[];
  goals: Map<number, GoalResult>;
  node: string | null;
  notes: string[];
  decisionNote: string | null;
  /** A decision was made. The run is "running" again while it is being recorded. */
  decided: boolean;
  error: string | null;
}

export function deriveRun(detail: RunDetail, events: readonly RunEvent[]): RunView {
  let status = detail.status;
  let plan = detail.plan;
  let diagnosis = detail.diagnosis;
  let error = detail.error;
  let running: RunningStep | null = null;
  let node: string | null = null;
  let decisionNote: string | null = null;
  let decided = false;
  let attempt = 0;
  const notes: string[] = [];
  const goals = new Map<number, GoalResult>();
  const attempts = new Map<number, Map<number, StepResult>>();
  const verifications = new Map(detail.verifications.map((v) => [v.attempt, v]));

  const record = (index: number, result: StepResult) => {
    const steps = attempts.get(index) ?? new Map<number, StepResult>();
    attempts.set(index, steps.set(result.step.ordinal, result));
  };
  detail.attempts.forEach((results, index) => results.forEach((r) => record(index, r)));

  for (const event of events) {
    switch (event.type) {
      case "status":
      case "done":
        // The fetched run can be newer than the replayed history; a final status never reverts.
        if (!TERMINAL.has(detail.status)) status = event.data.status;
        if (event.type === "status" && event.data.note) decisionNote = event.data.note;
        if (event.type === "status" && event.data.decision) decided = true;
        if (event.type === "done") {
          running = null;
          error = event.data.error ?? error;
        }
        break;
      case "node":
        if (event.data.node === "goal_check") {
          goals.set(attempt, { passed: !!event.data.passed, output: event.data.output ?? "" });
        } else {
          node = event.data.node;
          notes.push(...(event.data.notes ?? []));
        }
        break;
      case "plan":
        plan = event.data.plan;
        break;
      case "step_started":
        attempt = event.data.attempt;
        running = event.data;
        break;
      case "step_finished":
        record(event.data.attempt, event.data.result);
        if (
          running?.attempt === event.data.attempt &&
          running.ordinal === event.data.result.step.ordinal
        ) {
          running = null;
        }
        break;
      case "diagnosis":
        diagnosis = event.data.diagnosis;
        break;
      case "verification":
        verifications.set(event.data.verification.attempt, event.data.verification);
        break;
    }
  }

  return {
    status,
    plan,
    attempts,
    running: status === "running" ? running : null,
    diagnosis,
    verifications: [...verifications.values()].sort((a, b) => a.attempt - b.attempt),
    goals,
    node,
    notes,
    decisionNote,
    decided,
    error,
  };
}

export type StepState = "passed" | "failed" | "skipped" | "running" | "pending" | "not_run";

export function stepState(view: RunView, attempt: number, ordinal: number): StepState {
  const result = view.attempts.get(attempt)?.get(ordinal);
  if (result) return result.outcome;
  if (view.running?.attempt === attempt && view.running.ordinal === ordinal) return "running";
  const stopped =
    TERMINAL.has(view.status) ||
    [...(view.attempts.get(attempt)?.values() ?? [])].some((r) => r.outcome === "failed");
  return stopped ? "not_run" : "pending";
}

/** The latest attempt that ran in a sandbox after a repair, if any. */
export function rerunAttempt(view: RunView): number | null {
  let latest = view.running?.attempt ?? 0;
  for (const attempt of view.attempts.keys()) latest = Math.max(latest, attempt);
  return latest > 0 ? latest : null;
}
