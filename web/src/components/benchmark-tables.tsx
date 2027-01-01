"use client";

import { useEffect, useState } from "react";
import { get } from "@/lib/api";
import {
  commandFor,
  METRIC_LABEL,
  misses,
  parseBenchmarks,
  percent,
  splitByProvider,
  SPLITS,
  SYSTEM_LABEL,
  SYSTEMS,
  type Answer,
  type Benchmark,
  type Benchmarks,
} from "@/lib/benchmarks";
import { duration, usd } from "@/lib/format";
import { clean } from "@/lib/text";
import { Problem, Section } from "./ui";

const SPLIT_LABEL: Record<string, string> = { dev: "Development split", heldout: "Held-out split" };

export function BenchmarkTables() {
  const [data, setData] = useState<Benchmarks | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    get<{ name: string; result: unknown }[]>("benchmarks").then(
      (files) => setData(parseBenchmarks(files)),
      (e: Error) => setError(e.message),
    );
  }, []);

  if (error) return <Problem>Could not load results: {error}</Problem>;
  if (!data) return <p className="text-muted">Loading results…</p>;

  const { scripted, real } = splitByProvider(data.results);
  return (
    <div className="space-y-10">
      {data.unreadable.length > 0 && (
        <Problem>Not shown, unreadable result files: {data.unreadable.join(", ")}</Problem>
      )}
      {SPLITS.map((split) => (
        <Section
          key={split}
          title={SPLIT_LABEL[split]!}
          note={split === "dev" ? "Used while building" : "Never used for tuning"}
        >
          <div className="space-y-8">
            {SYSTEMS.map((system) => {
              const result = real.find((r) => r.system === system && r.split === split);
              const name = SYSTEM_LABEL[system]!;
              if (result) return <Result key={system} name={name} result={result} />;
              return (
                <div key={system}>
                  <h3 className="font-semibold">
                    {name} <span className="font-normal text-muted">not yet run</span>
                  </h3>
                  {system !== "baseline" && (
                    <p className="text-sm text-muted">Needs OPENAI_API_KEY in .env.</p>
                  )}
                  <Command command={commandFor(system, split)} />
                </div>
              );
            })}
          </div>
        </Section>
      ))}
      {scripted.length > 0 && (
        <div className="border-2 border-dashed border-ink px-3 pb-4 sm:px-4">
          <h2 className="mt-3 text-lg font-bold">Scripted provider: a plumbing check</h2>
          <p className="mb-4 max-w-2xl">
            The answers are canned. These numbers show that the pipeline and graders run; they say
            nothing about quality and are not comparable with the results above.
          </p>
          <div className="space-y-8">
            {scripted.map((result) => (
              <Result
                key={`${result.system}-${result.split}`}
                name={`${SYSTEM_LABEL[result.system] ?? result.system}, ${(SPLIT_LABEL[result.split] ?? result.split).toLowerCase()}, scripted`}
                result={result}
              />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function Command({ command }: { command: string }) {
  return (
    <pre
      className="mt-1 bg-sunken px-3 py-2 font-mono text-[0.8125rem] whitespace-pre-wrap"
      tabIndex={0}
    >
      {clean(command)}
    </pre>
  );
}

function Result({ name, result }: { name: string; result: Benchmark }) {
  const provider =
    result.provider === "none"
      ? "no model"
      : result.models
        ? `${result.provider} (${result.models.cheap}, ${result.models.strong})`
        : result.provider;
  const commit =
    result.commit === "uncommitted" ? "uncommitted code" : `commit ${result.commit.slice(0, 10)}`;
  return (
    <div>
      <h3 className="font-semibold">{clean(name)}</h3>
      <p className="text-sm text-muted">
        {result.cases} cases, {clean(result.date)}, {clean(commit)}, sources{" "}
        <span className="font-mono">{clean(result.source_sha256 ?? "").slice(0, 12)}</span>,{" "}
        {clean(provider)}
      </p>
      <p className="text-sm text-muted">
        {result.cost_usd !== null && `Cost ${usd(result.cost_usd)}. `}
        {result.latency_ms_p50 !== null && `Per case: median ${duration(result.latency_ms_p50)}`}
        {result.latency_ms_max !== null && `, slowest ${duration(result.latency_ms_max)}`}.
      </p>
      {(!result.complete || result.errors > 0) && (
        <p className="text-sm font-semibold text-alarm">
          {!result.complete && "Incomplete run. "}
          {result.errors > 0 && `Cases that errored and are left out of the counts: ${result.errors}.`}
        </p>
      )}
      <dl className="mt-2 grid grid-cols-1 border-t border-rule lg:grid-cols-2 lg:gap-x-8">
        {Object.entries(result.metrics).map(([metric, value]) => (
          <div key={metric} className="flex justify-between gap-4 border-b border-rule py-1">
            <dt>{METRIC_LABEL[metric] ?? clean(metric).replaceAll("_", " ")}</dt>
            <dd className="whitespace-nowrap">
              {value ? (
                <>
                  {value.hit}/{value.of}{" "}
                  <span className="inline-block w-11 text-right text-muted">
                    {percent(value.hit, value.of)}
                  </span>
                </>
              ) : (
                <span className="text-muted">
                  {metric === "verified_repair" ? "n/a, no repair" : "n/a, no model"}
                </span>
              )}
            </dd>
          </div>
        ))}
      </dl>
      <Command command={result.command} />
      {result.split === "heldout" ? (
        <p className="mt-2 text-sm">
          Per-case results are left out so that nobody tunes on the held-out cases.
        </p>
      ) : (
        result.rows.length > 0 && <Cases result={result} />
      )}
    </div>
  );
}

function Cases({ result }: { result: Benchmark }) {
  const [onlyMisses, setOnlyMisses] = useState(false);
  const rows = result.rows.map((row) => ({ row, missed: misses(row, result.system) }));
  const count = rows.filter((r) => r.missed.length > 0).length;
  return (
    <details className="mt-2">
      <summary className="text-sm font-semibold">
        Per case: {count} of {rows.length} with a miss
      </summary>
      <label className="mt-2 flex items-center gap-2 text-sm">
        <input type="checkbox" checked={onlyMisses} onChange={(e) => setOnlyMisses(e.target.checked)} />
        Only cases with a miss
      </label>
      <ul className="mt-2 border-t border-ink">
        {rows
          .filter((r) => !onlyMisses || r.missed.length > 0)
          .map(({ row, missed }) => (
            <li
              key={row.case}
              className={`grid grid-cols-1 gap-x-4 gap-y-1 border-b border-rule py-2 text-sm md:grid-cols-[12rem_1fr_1fr] ${missed.length ? "border-l-4 border-l-alarm pl-2" : "pl-3"}`}
            >
              <div>
                <p className="font-mono font-semibold">{clean(row.case)}</p>
                {missed.length ? (
                  <p className="text-alarm">{missed.join(", ")}</p>
                ) : (
                  <p className="text-muted">no miss</p>
                )}
                {row.error && <p>{clean(row.error)}</p>}
              </div>
              <Said title="Expected" answer={row.expected} />
              <Said title="Reported" answer={row.reported} />
            </li>
          ))}
      </ul>
    </details>
  );
}

function Said({ title, answer }: { title: string; answer: Answer }) {
  return (
    <div>
      <p className="text-muted">
        {title}:{" "}
        {answer.healthy === null ? "no answer" : answer.healthy ? "healthy" : "broken"}
        {answer.category && `, ${answer.category.replaceAll("_", " ")}`}
      </p>
      {answer.healthy === false && (
        <p className="font-mono text-xs">
          fails: {clean(answer.symptom ?? "not named")}
          <br />
          change: {clean(answer.root ?? "not named")}
        </p>
      )}
    </div>
  );
}
