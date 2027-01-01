"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { get, post } from "@/lib/api";
import type { Fixture, RunRequest, RunSummary } from "@/lib/types";
import { FixtureList } from "./fixture-list";
import { useMeta } from "./meta";
import { Problem, Section } from "./ui";

export function StartForm() {
  const router = useRouter();
  const scripted = useMeta()?.provider === "scripted";
  const [fixtures, setFixtures] = useState<Fixture[] | null>(null);
  const [fixturesError, setFixturesError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    get<Fixture[]>("fixtures").then(setFixtures, (e: Error) => setFixturesError(e.message));
  }, [attempt]);

  async function start(body: RunRequest) {
    setBusy(true);
    setError(null);
    try {
      const run = await post<RunSummary>("runs", body);
      router.push(`/runs/${run.id}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const field = (name: string) => String(form.get(name) ?? "").trim();
    const goal = field("goal");
    if (!goal && field("contains")) {
      setError("Expected text needs a goal command to check it against.");
      return;
    }
    void start({
      source: { kind: "github", url: field("url"), ref: field("ref") || null },
      guide_path: field("guide") || undefined,
      goal: goal ? { command: goal, contains: field("contains") || null } : undefined,
    });
  }

  return (
    <div className="space-y-10">
      <form onSubmit={submit} className="space-y-3">
        <label htmlFor="url" className="block font-semibold">
          Repository URL
        </label>
        <div className="flex flex-col gap-2 sm:flex-row">
          <input
            id="url"
            name="url"
            type="url"
            required
            maxLength={300}
            placeholder="https://github.com/owner/project"
            className="field flex-1 font-mono"
          />
          <button type="submit" disabled={busy} className="button-primary">
            Check the setup guide
          </button>
        </div>
        <p className="text-sm text-muted">
          Public GitHub repositories only. Nothing is pushed or opened on your behalf.
          {scripted && " On this server a repository run executes for real but gets no diagnosis."}
        </p>
        <details className="text-sm">
          <summary className="cursor-pointer py-1 font-semibold">Options</summary>
          <div className="grid gap-3 pt-2 sm:grid-cols-2">
            <Field name="ref" label="Branch, tag or commit" hint="default branch" max={200} />
            <Field name="guide" label="Guide path" hint="README.md" max={300} />
            <Field name="goal" label="Goal command" hint="curl -sf localhost:8000/health" max={500} />
            <Field name="contains" label="Expected text in its output" hint="ok" max={500} />
          </div>
        </details>
        <div aria-live="polite">{error && <Problem>{error}</Problem>}</div>
      </form>

      <Section title="Or run a fixture" note="Small projects with known setup guides">
        {fixturesError && (
          <div className="space-y-2">
            <Problem>{fixturesError}</Problem>
            <button
              type="button"
              className="button"
              onClick={() => {
                setFixturesError(null);
                setAttempt(attempt + 1);
              }}
            >
              Try again
            </button>
          </div>
        )}
        {!fixtures && !fixturesError && <p className="text-muted">Loading fixtures…</p>}
        {fixtures?.length === 0 && <p className="text-muted">This server has no fixtures.</p>}
        {fixtures && (
          <FixtureList
            fixtures={fixtures}
            scripted={scripted}
            busy={busy}
            onRun={(id) => start({ source: { kind: "fixture", fixture_id: id } })}
          />
        )}
      </Section>
    </div>
  );
}

function Field(props: { name: string; label: string; hint: string; max: number }) {
  return (
    <label className="block">
      <span className="mb-1 block">{props.label}</span>
      <input
        name={props.name}
        maxLength={props.max}
        placeholder={props.hint}
        className="field w-full font-mono"
      />
    </label>
  );
}
