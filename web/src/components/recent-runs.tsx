"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { get } from "@/lib/api";
import { sourceLabel, usd, when } from "@/lib/format";
import { clean } from "@/lib/text";
import { TERMINAL, type RunSummary } from "@/lib/types";
import { Problem, Status } from "./ui";

const SHOWN = 8;

export function RecentRuns() {
  const [runs, setRuns] = useState<RunSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [all, setAll] = useState(false);
  const active = runs?.some((run) => !TERMINAL.has(run.status));

  useEffect(() => {
    const load = () =>
      get<RunSummary[]>("runs").then(
        (next) => {
          setRuns(next);
          setError(null);
        },
        (e: Error) => setError(e.message),
      );
    void load();
    if (!active && !error) return;
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  }, [active, error]);

  return (
    <section aria-labelledby="recent">
      <h2 id="recent" className="mb-3 font-semibold">
        Recent runs
      </h2>
      {error && <Problem>{error}</Problem>}
      {!runs && !error && <p className="text-muted">Loading runs…</p>}
      {runs?.length === 0 && (
        <p className="text-muted">No runs yet. Paste a repository URL or run a fixture.</p>
      )}
      <ul>
        {(all ? runs : runs?.slice(0, SHOWN))?.map((run) => (
          <li key={run.id} className="border-b border-rule">
            <Link href={`/runs/${run.id}`} className="block py-2.5 hover:bg-sunken">
              <span className="block font-semibold break-words">{clean(run.title)}</span>
              <span className="flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
                <Status status={run.status} />
                <span className="text-muted">
                  {when(run.created_at)}
                  {run.cost_usd > 0 && `, ${usd(run.cost_usd)}`}
                  {run.provider === "scripted" && ", scripted demo"}
                </span>
              </span>
              <span className="block truncate font-mono text-xs text-muted">
                {sourceLabel(run.source)}
              </span>
            </Link>
          </li>
        ))}
      </ul>
      {runs && runs.length > SHOWN && (
        <button type="button" onClick={() => setAll(!all)} className="button mt-3 text-sm">
          {all ? "Show fewer" : `Show all (${runs.length})`}
        </button>
      )}
    </section>
  );
}
