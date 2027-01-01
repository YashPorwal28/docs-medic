"use client";

import Link from "next/link";
import { useState } from "react";
import { post } from "@/lib/api";
import { skipText, sourceLabel, usd, when } from "@/lib/format";
import { rerunAttempt, type RunView } from "@/lib/run-view";
import { clean } from "@/lib/text";
import type { Plan } from "@/lib/types";
import { useRun, type StreamState } from "@/lib/use-run";
import { Decision } from "./decision";
import { DiagnosisSection } from "./diagnosis";
import { GoalSection } from "./goal";
import { BeforeAfter, ProposedFix, RejectedAttempts } from "./fix";
import { StepRail } from "./step-rail";
import { StripChart } from "./strip-chart";
import { Terminal } from "./terminal";
import { TraceTable } from "./trace-table";
import { Problem, Status } from "./ui";

export interface Selection {
  attempt: number;
  ordinal: number;
}

const PHASE: Record<string, string> = {
  fetch: "fetching the repository",
  plan: "reading the guide",
  execute_step: "following the guide",
  diagnose: "diagnosing the failure",
  repair: "writing a docs change",
  verify: "rerunning the guide with the change",
  export: "preparing the export",
};

/** What the terminal shows while the reader has not picked a step. */
function followed(view: RunView): Selection | null {
  if (view.running) return view.running;
  const first = [...(view.attempts.get(0)?.values() ?? [])];
  const step = (
    first.find((r) => r.outcome === "failed") ??
    first.findLast((r) => r.outcome !== "skipped") ??
    first.at(-1)
  )?.step;
  return step ? { attempt: 0, ordinal: step.ordinal } : null;
}

export function RunScreen({ id }: { id: string }) {
  const { detail, view, stream, error, missing, reload } = useRun(id);
  const [picked, setPicked] = useState<Selection | null>(null);
  const [cancelError, setCancelError] = useState<string | null>(null);

  if (missing) {
    return (
      <p>
        There is no run with this id.{" "}
        <Link href="/" className="underline underline-offset-4">
          Back to runs
        </Link>
      </p>
    );
  }

  if (!detail || !view) {
    return error ? (
      <div className="space-y-3">
        <Problem>Could not load this run: {error}</Problem>
        <Link href="/" className="underline underline-offset-4">
          Back to runs
        </Link>
      </div>
    ) : (
      <p className="text-muted">Loading the run…</p>
    );
  }

  const scripted = detail.provider === "scripted";
  const selection = picked ?? followed(view);
  const fix = view.verifications.find((v) => v.verdict === "verified");
  const rejected = view.verifications.filter((v) => v.verdict !== "verified");
  const compared = fix?.attempt ?? rerunAttempt(view);
  const phase = view.status === "running" && view.node ? PHASE[view.node] : null;

  async function cancel() {
    setCancelError(null);
    try {
      await post(`runs/${id}/cancel`, {});
      reload();
    } catch (e) {
      setCancelError((e as Error).message);
    }
  }

  return (
    <div className="space-y-8">
      <header className="space-y-2">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <h1 className="min-w-0 text-2xl font-bold tracking-tight break-words">{clean(detail.title)}</h1>
          {(view.status === "queued" || view.status === "running") && (
            <button type="button" onClick={cancel} className="button">
              Cancel run
            </button>
          )}
        </div>
        <p aria-live="polite" className="text-lg">
          <Status status={view.status} />
          {view.status === "awaiting_approval" && (
            <>
              {" "}
              <a href="#decision" className="underline underline-offset-4">
                Review and decide
              </a>
            </>
          )}
          {phase && <span className="text-muted">: {phase}</span>}
          {view.status === "queued" && <span className="text-muted">: waiting for a free sandbox</span>}
          {view.status === "healthy" && <span>: every step that was run passed. Nothing to change.</span>}
          {view.status === "diagnosed" && view.verifications.length > 0 && (
            <span>: no change passed verification</span>
          )}
        </p>
        {view.status === "healthy" && view.plan && <NotChecked plan={view.plan} />}
        <p className="text-sm text-muted">
          <span className="font-mono break-all">{sourceLabel(detail.source)}</span>
          {detail.commit_sha && (
            <span className="font-mono">, commit {detail.commit_sha.slice(0, 10)}</span>
          )}
          , started {when(detail.created_at)}, cost {usd(detail.cost_usd)}
          {scripted && ", scripted demo provider"}
        </p>
        <StreamNotice stream={stream} />
        {view.notes.map((note) => (
          <p key={note} className="text-sm">
            {clean(note)}
          </p>
        ))}
        {view.error && <Problem>{clean(view.error)}</Problem>}
        {cancelError && <Problem>{cancelError}</Problem>}
        {view.status === "failed" && (
          <p className="text-sm">
            <Link href="/" className="underline underline-offset-4">
              Start a new run
            </Link>{" "}
            once the cause is fixed.
          </p>
        )}
      </header>

      <StripChart view={view} selected={selection} onSelect={setPicked} />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <StepRail view={view} selected={selection} onSelect={setPicked} />
        {/* Taken out of flow so long output never makes the row taller than the step rail. */}
        <div id="terminal" className="relative lg:min-h-64">
          <div className="lg:absolute lg:inset-0">
            <Terminal
              view={view}
              selection={selection}
              pinned={!!picked}
              onFollow={() => setPicked(null)}
            />
          </div>
        </div>
      </div>

      <GoalSection view={view} goal={detail.goal ?? null} output={detail.goal_output ?? null} />

      {view.diagnosis && <DiagnosisSection diagnosis={view.diagnosis} scripted={scripted} />}
      {fix && <ProposedFix fix={fix} />}
      {/* Stays mounted while the decision is recorded, so focus and warnings are not lost. */}
      {fix && (["awaiting_approval", "approved", "rejected"].includes(view.status) ||
        (view.status === "running" && view.decided)) && (
        <Decision
          id={id}
          status={view.status}
          note={view.decisionNote}
          warnings={fix.warnings}
          onDone={reload}
        />
      )}
      {compared !== null && <BeforeAfter view={view} attempt={compared} onSelect={setPicked} />}
      {rejected.length > 0 && <RejectedAttempts attempts={rejected} />}
      <TraceTable trace={detail.trace} scripted={scripted} />
    </div>
  );
}

/** What a healthy result says nothing about. */
function NotChecked({ plan }: { plan: Plan }) {
  const skipped = plan.steps.filter((step) => step.skip);
  const ignored = plan.ignored ?? [];
  if (skipped.length === 0 && ignored.length === 0) return null;
  return (
    <div className="border-l-4 border-ink py-1 pl-3 text-sm">
      {ignored.length > 0 && (
        <p>
          <strong>
            {ignored.length === 1 ? "1 code block was" : `${ignored.length} code blocks were`} not
            read:
          </strong>{" "}
          <span className="font-mono">{clean(ignored.join(", "))}</span>
        </p>
      )}
      {skipped.length > 0 && (
        <ul>
          {skipped.map((step) => (
            <li key={step.ordinal}>
              <strong>Step {step.ordinal}</strong>{" "}
              <code className="font-mono">{clean(step.command)}</code> {skipText(step.skip)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function StreamNotice({ stream }: { stream: StreamState }) {
  return (
    <div role="status">
      {stream === "reconnecting" && (
        <p className="border-l-4 border-ink py-1 pl-3 text-sm">
          Live updates were lost. Reconnecting; the run continues on the server.
        </p>
      )}
    </div>
  );
}
