import { describe, expect, it } from "vitest";
import { addEvent, deriveRun, rerunAttempt, stepState } from "@/lib/run-view";
import type { RunDetail, RunEvent, Step, StepResult } from "@/lib/types";

const step = (ordinal: number, command: string): Step => ({
  ordinal,
  kind: "command",
  command,
  file: "README.md",
  line_start: ordinal,
  line_end: ordinal,
  write_path: null,
  write_content: null,
  expected: null,
  skip: null,
});
const steps = [step(1, "make deps"), step(2, "make test"), step(3, "make run")];
const result = (index: number, outcome: StepResult["outcome"]): StepResult => ({
  step: steps[index]!,
  outcome,
  reason: null,
  result: null,
});

const detail = (patch: Partial<RunDetail> = {}): RunDetail => ({
  id: "a",
  title: "a",
  source: { kind: "fixture", fixture_id: "a" },
  commit_sha: null,
  status: "queued",
  provider: "scripted",
  cost_usd: 0,
  created_at: "",
  finished_at: null,
  guide: null,
  guide_text: null,
  plan: null,
  attempts: [],
  diagnosis: null,
  verifications: [],
  trace: [],
  error: null,
  goal: null,
  goal_output: null,
  ...patch,
});

type Body = RunEvent extends infer E ? (E extends RunEvent ? Omit<E, "seq" | "at"> : never) : never;
const event = (seq: number, body: Body) => ({ seq, at: "", ...body }) as RunEvent;

const history: RunEvent[] = [
  event(1, { type: "status", data: { status: "running" } }),
  event(2, {
    type: "plan",
    data: { plan: { guide: "README.md", steps, prerequisites: [], network: "none", starts_in_project: true } },
  }),
  event(3, { type: "step_started", data: { attempt: 0, ordinal: 1, command: "make deps" } }),
  event(4, { type: "step_finished", data: { attempt: 0, result: result(0, "passed") } }),
  event(5, { type: "step_started", data: { attempt: 0, ordinal: 2, command: "make test" } }),
];

const fold = (events: RunEvent[]) => events.reduce(addEvent, [] as readonly RunEvent[]);

describe("addEvent", () => {
  it("drops what a reconnect replays", () => {
    const once = fold(history);
    expect(history.reduce(addEvent, once)).toBe(once);
  });

  it("orders events that arrive out of order", () => {
    const shuffled = [history[3]!, history[0]!, history[4]!, history[2]!, history[1]!];
    expect(fold(shuffled)).toEqual(history);
  });
});

describe("deriveRun", () => {
  it("shows the running step and what has not run yet", () => {
    const view = deriveRun(detail(), fold(history));
    expect(view.status).toBe("running");
    expect([1, 2, 3].map((n) => stepState(view, 0, n))).toEqual(["passed", "running", "pending"]);
  });

  it("marks later steps as not run once one fails", () => {
    const events = fold([
      ...history,
      event(6, { type: "step_finished", data: { attempt: 0, result: result(1, "failed") } }),
    ]);
    const view = deriveRun(detail(), events);
    expect(view.running).toBeNull();
    expect([2, 3].map((n) => stepState(view, 0, n))).toEqual(["failed", "not_run"]);
  });

  it("does not let replayed history undo a finished run", () => {
    const view = deriveRun(detail({ status: "cancelled" }), fold(history));
    expect(view.status).toBe("cancelled");
    expect(view.running).toBeNull();
    expect(stepState(view, 0, 3)).toBe("not_run");
  });

  it("merges fetched results with streamed ones and finds the rerun", () => {
    const view = deriveRun(
      detail({ attempts: [[result(0, "passed")]] }),
      fold([
        ...history,
        event(6, { type: "step_started", data: { attempt: 1, ordinal: 1, command: "make deps" } }),
      ]),
    );
    expect(view.attempts.get(0)?.size).toBe(1);
    expect(rerunAttempt(view)).toBe(1);
  });

  it("knows a run is running again only to record a decision", () => {
    const deciding = event(6, { type: "status", data: { status: "running", decision: "approve" } });
    expect(deriveRun(detail(), fold(history)).decided).toBe(false);
    expect(deriveRun(detail(), fold([...history, deciding])).decided).toBe(true);
  });

  it("assigns a goal check to the attempt that was running", () => {
    const events = fold([
      ...history,
      event(6, { type: "node", data: { node: "goal_check", passed: false, output: "no" } }),
    ]);
    expect(deriveRun(detail(), events).goals.get(0)).toEqual({ passed: false, output: "no" });
  });
});
