import { duration, skipText } from "@/lib/format";
import { stepState, type RunView, type StepState } from "@/lib/run-view";
import { clean } from "@/lib/text";
import type { Selection } from "./run-screen";
import { STATE_LABEL } from "./strip-chart";

/** The same pen trace, drawn downwards beside each step. */
function Gutter({ state }: { state: StepState }) {
  const line =
    state === "passed"
      ? "border-l-2 border-solid border-ink"
      : state === "skipped"
        ? "border-l-2 border-dashed border-faint"
        : "border-l-2 border-dotted border-faint";
  if (state === "failed") {
    return (
      <span aria-hidden="true" className="relative w-6 shrink-0">
        <span className="absolute top-0 left-[11px] h-2 border-l-2 border-alarm" />
        <svg viewBox="0 0 24 20" className="absolute top-2 left-0 h-5 w-6">
          <path d="M12 0 L12 4 L22 8 L2 13 L12 16" fill="none" className="stroke-alarm" strokeWidth="2" />
        </svg>
      </span>
    );
  }
  return (
    <span aria-hidden="true" className="relative w-6 shrink-0">
      <span className={`absolute inset-y-0 left-[11px] ${line}`} />
      {state === "running" && (
        <>
          <span className="absolute top-0 left-[11px] h-4 border-l-2 border-ink" />
          <span className="pen-head absolute top-3 left-2 size-2 bg-ink" />
        </>
      )}
    </span>
  );
}

export function StepRail({
  view,
  selected,
  onSelect,
}: {
  view: RunView;
  selected: Selection | null;
  onSelect: (selection: Selection) => void;
}) {
  if (!view.plan) {
    return (
      <div className="chart-paper border border-rule p-4 text-muted">
        {view.status === "queued" || view.status === "running"
          ? "Reading the guide. Steps appear here."
          : "No steps were read from a guide."}
      </div>
    );
  }
  const goal = view.goals.get(0);
  return (
    <div className="chart-paper border border-rule">
      <p className="border-b border-rule bg-paper px-3 py-2 text-sm">
        <span className="font-mono">{clean(view.plan.guide)}</span>
        <span className="text-muted">, {view.plan.steps.length} steps</span>
      </p>
      <ol aria-label="Steps of the guide">
        {view.plan.steps.map((step) => {
          const state = stepState(view, 0, step.ordinal);
          const result = view.attempts.get(0)?.get(step.ordinal);
          const current = selected?.attempt === 0 && selected.ordinal === step.ordinal;
          return (
            <li key={step.ordinal}>
              <button
                type="button"
                aria-pressed={current}
                onClick={() => onSelect({ attempt: 0, ordinal: step.ordinal })}
                className={`flex w-full items-stretch gap-2 pr-3 text-left hover:bg-sunken ${current ? "bg-sunken" : ""}`}
              >
                <Gutter state={state} />
                <span className="min-w-0 flex-1 py-2">
                  <span
                    className={`block font-mono text-[0.8125rem] break-words ${state === "not_run" || state === "skipped" ? "text-muted" : ""}`}
                  >
                    {clean(step.command)}
                  </span>
                  <span className="flex flex-wrap gap-x-3 text-xs text-muted">
                    <span>
                      {step.ordinal}. {clean(step.file)}:{step.line_start}
                    </span>
                    {step.kind === "write_file" && <span>writes this file</span>}
                    <span className={state === "failed" ? "font-semibold text-alarm" : ""}>
                      {step.skip ? skipText(step.skip) : STATE_LABEL[state]}
                      {state === "failed" && result?.reason && `, ${clean(result.reason)}`}
                    </span>
                    {result?.result && <span>{duration(result.result.duration_ms)}</span>}
                  </span>
                </span>
              </button>
            </li>
          );
        })}
      </ol>
      {goal && (
        <p className="flex items-stretch gap-2 border-t border-rule bg-paper pr-3 text-sm">
          <Gutter state={goal.passed ? "passed" : "failed"} />
          <span className="py-2">
            Goal check {goal.passed ? "passed" : <strong className="text-alarm">failed</strong>}
          </span>
        </p>
      )}
    </div>
  );
}
