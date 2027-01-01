"use client";

import { useCallback, useState } from "react";
import { getText, post } from "@/lib/api";
import type { RunStatus } from "@/lib/types";
import { Problem, Quoted, Section } from "./ui";

export function Decision({
  id,
  status,
  note,
  warnings,
  onDone,
}: {
  id: string;
  status: RunStatus;
  note: string | null;
  warnings: string[];
  onDone: () => void;
}) {
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [prText, setPrText] = useState<string | null>(null);
  const [decided, setDecided] = useState(false);
  // The buttons disappear once decided; keyboard focus moves to what replaced them.
  const focusOutcome = useCallback(
    (outcome: HTMLParagraphElement | null) => {
      if (decided) outcome?.focus();
    },
    [decided],
  );

  async function decide(decision: "approve" | "reject") {
    setBusy(true);
    setError(null);
    try {
      await post(`runs/${id}/decision`, { decision, note: draft.trim() || null });
      setDecided(true);
      onDone();
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  }

  async function copyPr() {
    setError(null);
    let text: string;
    try {
      text = await getText(`runs/${id}/export/pr`);
    } catch (e) {
      setError((e as Error).message);
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      setMessage("PR text copied.");
    } catch {
      setPrText(text);
      setMessage("The browser blocked the clipboard. Copy the text below.");
    }
  }

  return (
    <Section id="decision" title="Your decision">
      {warnings.length > 0 && (
        <div className="mb-4 border-l-4 border-ink pl-3">
          <h3 className="font-semibold">Check before you approve</h3>
          <ul className="list-disc pl-5">
            {warnings.map((warning) => (
              <li key={warning} className="whitespace-pre-wrap">
                <Quoted text={warning} />
              </li>
            ))}
          </ul>
        </div>
      )}
      {status === "running" && <p>Recording your decision…</p>}
      {status === "awaiting_approval" && (
        <div className="space-y-3">
          <p>
            Approving lets you download the patch and PR text. Docs Medic does not open a pull
            request.
          </p>
          <label className="block text-sm">
            <span className="mb-1 block">Note (optional)</span>
            <input
              value={draft}
              maxLength={2000}
              onChange={(e) => setDraft(e.target.value)}
              className="field w-full max-w-xl"
            />
          </label>
          <div className="flex gap-2">
            <button type="button" disabled={busy} onClick={() => decide("approve")} className="button-primary">
              Approve
            </button>
            <button type="button" disabled={busy} onClick={() => decide("reject")} className="button">
              Reject
            </button>
          </div>
        </div>
      )}
      {status === "approved" && (
        <div className="space-y-3">
          <p ref={focusOutcome} tabIndex={-1}>
            Approved. Apply the patch to your repository and open the pull request yourself.
          </p>
          <div className="flex flex-wrap gap-2">
            <a href={`/api/runs/${id}/export/patch`} download={`docs-medic-${id}.patch`} className="button-primary">
              Download patch
            </a>
            <button type="button" onClick={copyPr} className="button">
              Copy PR text
            </button>
          </div>
        </div>
      )}
      {status === "rejected" && (
        <p ref={focusOutcome} tabIndex={-1}>
          Rejected. Nothing was exported.
        </p>
      )}
      {note && <p className="mt-2 text-sm text-muted">Your note: {note}</p>}
      <div aria-live="polite" className="mt-2">
        {message && <p className="text-sm">{message}</p>}
        {error && <Problem>{error}</Problem>}
      </div>
      {prText !== null && (
        <textarea
          readOnly
          value={prText}
          rows={12}
          aria-label="PR text"
          className="field mt-2 w-full font-mono text-sm"
        />
      )}
    </Section>
  );
}
