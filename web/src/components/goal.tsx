import type { RunView } from "@/lib/run-view";
import { clean, cleanOutput } from "@/lib/text";
import type { RunDetail } from "@/lib/types";
import { Section } from "./ui";

export function GoalSection({
  view,
  goal,
  output,
}: {
  view: RunView;
  goal: RunDetail["goal"];
  output: string | null;
}) {
  const results = [...view.goals].sort(([a], [b]) => a - b);
  if (!goal && results.length === 0) return null;
  return (
    <Section title="Goal check" note="Run after the last step, to check the setup works">
      {goal && (
        <p className="mb-3">
          <code className="font-mono text-[0.8125rem]">{clean(goal.command)}</code>
          {goal.contains && (
            <>
              <span className="text-muted"> should print </span>
              <code className="font-mono text-[0.8125rem]">{clean(goal.contains)}</code>
            </>
          )}
        </p>
      )}
      {results.length === 0 && <p className="text-muted">Not run yet.</p>}
      <ul className="space-y-3">
        {results.map(([attempt, result]) => {
          const text = result.output || (attempt === 0 ? output : null);
          return (
            <li key={attempt}>
              <p className="text-sm font-semibold">
                {attempt === 0 ? "First run" : `Rerun ${attempt}`}:{" "}
                <span className={result.passed ? "" : "text-alarm"}>
                  {result.passed ? "passed" : "failed"}
                </span>
              </p>
              {text && (
                <pre
                  tabIndex={0}
                  className="terminal mt-1 max-h-48 overflow-auto px-4 py-2 font-mono text-[0.8125rem] whitespace-pre-wrap"
                >
                  {cleanOutput(text)}
                </pre>
              )}
            </li>
          );
        })}
      </ul>
    </Section>
  );
}
