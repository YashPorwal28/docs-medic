import { clean, cleanOutput } from "@/lib/text";
import type { Diagnosis } from "@/lib/types";
import { Section } from "./ui";

const CATEGORY: Record<Diagnosis["category"], string> = {
  docs_bug: "Docs bug",
  environment: "Environment problem",
  code_bug: "Bug in the project code",
  agent_mistake: "Mistake by the agent",
  unsure: "Unsure",
};

const NEXT: Record<Diagnosis["category"], string> = {
  docs_bug: "",
  environment: "The guide is probably fine. Check the runtime or service named above; no docs change is proposed.",
  code_bug: "Editing the docs would only hide this. Fix the code, then run again.",
  agent_mistake: "No docs change is proposed. Run again, or follow the failing step by hand.",
  unsure: "No docs change is proposed. Read the output of the failing step.",
};

export function DiagnosisSection({
  diagnosis,
  scripted,
}: {
  diagnosis: Diagnosis;
  scripted: boolean;
}) {
  return (
    <Section
      title="Diagnosis"
      note={scripted ? "Canned answer from the scripted demo provider" : undefined}
    >
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="space-y-2">
          <p className="text-sm">
            <strong className="text-alarm">{CATEGORY[diagnosis.category]}</strong>
            <span className="text-muted">
              , {diagnosis.confidence} confidence, step {diagnosis.failing_step} fails
              {diagnosis.root_step !== diagnosis.failing_step &&
                `, cause at step ${diagnosis.root_step}`}
            </span>
          </p>
          <p className="text-xl font-semibold">{clean(diagnosis.summary)}</p>
          <p>{clean(diagnosis.explanation)}</p>
          {NEXT[diagnosis.category] && <p className="font-semibold">{NEXT[diagnosis.category]}</p>}
        </div>
        <div>
          <h3 className="mb-2 text-sm font-semibold">Evidence</h3>
          {diagnosis.evidence.length === 0 && (
            <p className="text-sm text-muted">No quote could be checked against the run.</p>
          )}
          <ul className="space-y-3">
            {diagnosis.evidence.map((evidence, index) => (
              <li key={index} className="border-l-2 border-ink pl-3">
                <pre className="font-mono text-[0.8125rem] break-words whitespace-pre-wrap">
                  {(evidence.source === "output" ? cleanOutput : clean)(evidence.quote).trimEnd()}
                </pre>
                <p className="text-xs text-muted">
                  from {evidence.source === "output" ? "terminal output" : clean(evidence.source)}
                  {evidence.line !== null && `, line ${evidence.line}`}
                </p>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Section>
  );
}
