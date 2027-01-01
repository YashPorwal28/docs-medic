import { alignRuns } from "@/lib/align";
import { rerunAttempt, stepState, type RunView, type StepState } from "@/lib/run-view";
import { clean } from "@/lib/text";
import type { Step } from "@/lib/types";
import type { Selection } from "./run-screen";

export const STATE_LABEL: Record<StepState, string> = {
  passed: "passed",
  failed: "failed",
  skipped: "skipped",
  running: "running",
  pending: "waiting",
  not_run: "not run",
};

/** One segment of a pen trace, in a 40 by 24 box stretched to the column. */
function Segment({ state, verified }: { state: StepState | "none"; verified?: boolean }) {
  const line = (d: string, className: string, dash?: string) => (
    <path
      d={d}
      fill="none"
      strokeWidth={2}
      strokeDasharray={dash}
      vectorEffect="non-scaling-stroke"
      className={className}
    />
  );
  const pen = verified ? "stroke-verified" : "stroke-ink";
  return (
    <svg viewBox="0 0 40 24" preserveAspectRatio="none" className="h-8 w-full" aria-hidden="true">
      {state === "passed" && line("M0 14 H40", pen)}
      {state === "skipped" && line("M0 14 H40", "stroke-faint", "6 4")}
      {state === "running" && line("M0 14 H24", `${pen} trace-running`, "4 3")}
      {state === "failed" && line("M0 14 H12 L16 2 L21 23 L25 14 H28", "stroke-alarm")}
      {(state === "pending" || state === "not_run") && line("M0 14 H40", "stroke-faint", "1 5")}
    </svg>
  );
}

interface Cell {
  step: Step;
}

export function StripChart({
  view,
  selected,
  onSelect,
}: {
  view: RunView;
  selected: Selection | null;
  onSelect: (selection: Selection) => void;
}) {
  if (!view.plan) return null;
  const rerun = rerunAttempt(view);
  const first: Cell[] = view.plan.steps.map((step) => ({ step }));
  const again: Cell[] = rerun ? [...(view.attempts.get(rerun)?.values() ?? [])] : [];
  if (rerun && view.running?.attempt === rerun) {
    const { ordinal, command } = view.running;
    const planned = view.plan.steps.find((s) => s.command === command);
    again.push({ step: { ...(planned ?? view.plan.steps[0]!), ordinal, command } });
  }
  // Steps the rerun has not reached stand for themselves, so columns do not jump about.
  const rows = alignRuns(first, again);
  const verdict = view.verifications.find((v) => v.attempt === rerun)?.verdict;
  const verified = verdict === "verified";
  const stopped = [...(view.attempts.get(rerun ?? -1)?.values() ?? [])].some(
    (r) => r.outcome === "failed",
  );
  const lanes = rerun ? [0, rerun] : [0];
  const goal = lanes.some((attempt) => view.goals.has(attempt));

  return (
    <figure className="chart-paper overflow-x-auto border-y border-rule">
      <figcaption className="sr-only">
        Trace of the guide, one column per step{rerun ? ", first run above the rerun" : ""}
      </figcaption>
      {lanes.map((attempt) => (
        <div key={attempt} className="flex min-w-full items-stretch">
          <span className="sticky left-0 z-10 flex w-20 shrink-0 items-center bg-paper text-xs text-muted">
            {attempt === 0 ? "First run" : `Rerun ${attempt}`}
            {attempt > 0 && verdict && !verified && (
              <strong className="ml-1 text-alarm" title="Rejected">
                ✕<span className="sr-only">rejected</span>
              </strong>
            )}
          </span>
          {rows.map((row, index) => {
            const cell = attempt === 0 ? row.before : (row.after ?? row.before);
            if (!cell) {
              return (
                <span
                  key={index}
                  title="Added by the change"
                  className="flex min-w-6 flex-1 items-center justify-center text-[0.6875rem] text-muted"
                >
                  new
                </span>
              );
            }
            const { ordinal, command } = cell.step;
            const state =
              attempt > 0 && !row.after
                ? cell.step.skip
                  ? "skipped"
                  : stopped
                    ? "not_run"
                    : "pending"
                : stepState(view, attempt, ordinal);
            const current = selected?.attempt === attempt && selected.ordinal === ordinal;
            return (
              <button
                key={index}
                type="button"
                onClick={() => onSelect({ attempt, ordinal })}
                disabled={attempt > 0 && !row.after}
                aria-pressed={current}
                aria-label={`${attempt ? "Rerun, " : ""}step ${ordinal}, ${clean(command)}: ${STATE_LABEL[state]}`}
                title={`${ordinal}. ${clean(command)}`}
                className={`min-w-6 flex-1 focus-visible:-outline-offset-2 ${current ? "bg-sunken" : ""}`}
              >
                <Segment state={state} verified={attempt > 0 && verified} />
                <span className="block pb-0.5 text-[0.6875rem] leading-none text-muted">
                  {ordinal}
                </span>
              </button>
            );
          })}
          {goal && (
            <span
              className="w-12 shrink-0 text-center"
              title="Goal check"
              aria-label={`Goal check ${view.goals.get(attempt)?.passed ? "passed" : "failed"}`}
              role="img"
            >
              <Segment
                state={
                  view.goals.has(attempt)
                    ? view.goals.get(attempt)!.passed
                      ? "passed"
                      : "failed"
                    : "none"
                }
                verified={attempt > 0 && verified}
              />
              <span className="block pb-0.5 text-[0.6875rem] leading-none text-muted">goal</span>
            </span>
          )}
        </div>
      ))}
    </figure>
  );
}
