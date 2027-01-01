import { alignRuns } from "@/lib/align";
import { duration, skipText } from "@/lib/format";
import { stepState, type RunView } from "@/lib/run-view";
import { clean, cleanOutput, splitFinding } from "@/lib/text";
import type { StepResult, Verdict, Verification } from "@/lib/types";
import { DiffView } from "./diff-view";
import type { Selection } from "./run-screen";
import { STATE_LABEL } from "./strip-chart";
import { Quoted, Section } from "./ui";

const VERDICT: Record<Verdict, string> = {
  verified: "Verified by a clean rerun",
  still_failing: "Rejected: the guide still fails",
  goal_not_met: "Rejected: the steps pass but the goal check fails",
  hides_failure: "Rejected: it hides the failure",
  rejected_by_policy: "Rejected before running: not an allowed edit",
};

export function ProposedFix({ fix }: { fix: Verification }) {
  return (
    <Section
      title="Proposed docs change"
      note={<strong className="text-verified">{VERDICT[fix.verdict]}</strong>}
    >
      <p className="mb-3">{clean(fix.rationale)}</p>
      <DiffView diff={fix.diff} />
    </Section>
  );
}

/** A sentence, sometimes followed by the end of the output that shows it. */
function Finding({ text }: { text: string }) {
  const [sentence, output] = splitFinding(text);
  return (
    <>
      <p className="whitespace-pre-wrap">
        <Quoted text={sentence} />
      </p>
      {output && (
        <pre className="font-mono text-[0.8125rem] break-words whitespace-pre-wrap">
          {cleanOutput(output)}
        </pre>
      )}
    </>
  );
}

export function RejectedAttempts({ attempts }: { attempts: Verification[] }) {
  return (
    <Section title="Rejected attempts">
      <ul className="space-y-5">
        {attempts.map((attempt) => (
          <li key={attempt.attempt}>
            <p className="font-semibold">
              Attempt {attempt.attempt}. <span className="text-alarm">{VERDICT[attempt.verdict]}</span>
            </p>
            <p className="text-muted">{clean(attempt.rationale)}</p>
            <ul className="mt-1">
              {attempt.problems.map((problem, index) => (
                <li key={index}>
                  <Finding text={problem} />
                </li>
              ))}
            </ul>
            {attempt.diff && (
              <details className="mt-2">
                <summary className="cursor-pointer text-sm font-semibold">
                  The change that was rejected
                </summary>
                <div className="pt-2">
                  <DiffView diff={attempt.diff} />
                </div>
              </details>
            )}
          </li>
        ))}
      </ul>
    </Section>
  );
}

export function BeforeAfter({
  view,
  attempt,
  onSelect,
}: {
  view: RunView;
  attempt: number;
  onSelect: (selection: Selection) => void;
}) {
  const verdict = view.verifications.find((v) => v.attempt === attempt)?.verdict;
  const verified = verdict === "verified";
  const steps = new Map((view.plan?.steps ?? []).map((step) => [step.ordinal, { step }]));
  const before = [...steps.values()];
  const after = [...(view.attempts.get(attempt)?.values() ?? [])];
  const rows = alignRuns<{ step: StepResult["step"] }>(before, after);
  // A rerun that failed or is still going has not reached the steps after its last one.
  // They are still in the guide, so they must not look removed.
  const failed = [...(view.attempts.get(attempt)?.values() ?? [])].some(
    (r) => r.outcome === "failed",
  );
  if (failed || !verdict) {
    const reached = rows.findLastIndex((row) => row.after);
    for (const row of rows.slice(reached + 1)) row.after = row.before;
  }

  const cell = (entry: { step: StepResult["step"] } | null, index: number, unreached = false) => {
    if (!entry) return <td className="border-l border-rule px-2 py-2 first:border-l-0" />;
    const { ordinal, command } = entry.step;
    const state = unreached ? (failed ? "not_run" : "pending") : stepState(view, index, ordinal);
    const result = unreached ? undefined : view.attempts.get(index)?.get(ordinal);
    const tone =
      state === "failed"
        ? "text-alarm font-semibold"
        : state === "passed" && index > 0 && verified
          ? "text-verified font-semibold"
          : state === "passed"
            ? ""
            : "text-muted";
    return (
      <td className="w-1/2 border-l border-rule p-0 align-top first:border-l-0">
        <button
          type="button"
          onClick={() => {
            onSelect({ attempt: unreached ? 0 : index, ordinal });
            document.getElementById("terminal")?.scrollIntoView({ block: "nearest" });
          }}
          className="block h-full w-full px-2 py-2 text-left hover:bg-sunken"
        >
          <span className="block font-mono text-xs break-words sm:text-[0.8125rem]">
            {clean(command)}
          </span>
          <span className={`text-xs ${tone}`}>
            {entry.step.skip ? skipText(entry.step.skip) : STATE_LABEL[state]}
            {result?.result && `, ${duration(result.result.duration_ms)}`}
          </span>
        </button>
      </td>
    );
  };

  return (
    <Section
      title="Before and after"
      note={
        verdict && !verified ? (
          <strong className="text-alarm">This change was not accepted, see below</strong>
        ) : (
          "Each rerun starts in a new sandbox"
        )
      }
    >
      <table className="w-full table-fixed border-collapse border-y border-rule">
        <thead>
          <tr className="text-left text-sm">
            <th className="px-2 py-1">The guide as written</th>
            <th className="border-l border-rule px-2 py-1">With the change (attempt {attempt})</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={index} className="border-t border-rule">
              {cell(row.before, 0)}
              {cell(row.after, attempt, row.after !== null && row.after === row.before)}
            </tr>
          ))}
        </tbody>
      </table>
    </Section>
  );
}
