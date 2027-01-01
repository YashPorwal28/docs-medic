"use client";

import { useEffect, useRef } from "react";
import { duration, skipText } from "@/lib/format";
import { stepState, type RunView } from "@/lib/run-view";
import { clean, cleanOutput } from "@/lib/text";
import type { Selection } from "./run-screen";

export function Terminal({
  view,
  selection,
  pinned,
  onFollow,
}: {
  view: RunView;
  selection: Selection | null;
  pinned: boolean;
  onFollow: () => void;
}) {
  const body = useRef<HTMLDivElement>(null);
  const result = selection && view.attempts.get(selection.attempt)?.get(selection.ordinal);
  const running =
    selection && view.running?.attempt === selection.attempt && view.running.ordinal === selection.ordinal
      ? view.running
      : null;
  // A repair can add or move steps, so only the first run can be looked up by ordinal.
  const step =
    result?.step ??
    view.plan?.steps.find((s) =>
      running ? s.command === running.command : selection?.attempt === 0 && s.ordinal === selection.ordinal,
    );
  const command = step?.command ?? running?.command;
  const output = result?.result?.output;
  const writes = step?.kind === "write_file";

  // The end of the output is where a command says why it failed.
  useEffect(() => {
    if (body.current) body.current.scrollTop = body.current.scrollHeight;
  }, [selection?.attempt, selection?.ordinal, output]);

  return (
    <section
      aria-label="Terminal output"
      className="terminal flex max-h-[70vh] min-h-64 flex-col lg:sticky lg:top-4 lg:h-full lg:max-h-[calc(100vh-2rem)]"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-term-rule px-4 py-2 text-sm">
        <span className="text-term-muted">
          {selection
            ? `${selection.attempt ? `Rerun ${selection.attempt}, step` : "Step"} ${selection.ordinal}`
            : "Output"}
        </span>
        {pinned && view.running ? (
          <button type="button" onClick={onFollow} className="underline underline-offset-4">
            Follow the running step
          </button>
        ) : (
          result?.result && (
            <span className="text-term-muted">
              {result.result.exit_code === null
                ? result.result.status.replaceAll("_", " ")
                : `exit ${result.result.exit_code}`}
              , {duration(result.result.duration_ms)}
            </span>
          )
        )}
      </header>
      <div ref={body} tabIndex={0} className="flex-1 overflow-auto px-4 py-3 font-mono text-[0.8125rem]">
        {command && (
          <pre className="mb-2 font-semibold whitespace-pre-wrap">
            {writes ? "Write " : "$ "}
            {clean(command)}
          </pre>
        )}
        {result?.step.write_content != null && (
          <pre className="whitespace-pre-wrap text-term-muted">{clean(result.step.write_content)}</pre>
        )}
        {output ? (
          <pre className="break-words whitespace-pre-wrap">{cleanOutput(output)}</pre>
        ) : (
          <p className="text-term-muted">{placeholder()}</p>
        )}
        {result?.result?.truncated && (
          <p className="mt-2 text-term-muted">The middle of this output was cut to keep it small.</p>
        )}
        {result?.outcome === "failed" && (
          <p className="mt-2 text-term-alarm">
            Step failed{result.reason ? `: ${clean(result.reason)}` : ""}
          </p>
        )}
      </div>
    </section>
  );

  function placeholder() {
    if (running) return "Running. Output appears when the step finishes.";
    if (result?.outcome === "skipped") {
      const text = skipText(result.step.skip);
      return `${text[0]!.toUpperCase()}${text.slice(1)}.`;
    }
    if (result) return "No output.";
    if (!selection) return "Output of the selected step appears here.";
    return stepState(view, selection.attempt, selection.ordinal) === "not_run"
      ? "Not run: the guide stopped before this step."
      : "Waiting to run.";
  }
}
