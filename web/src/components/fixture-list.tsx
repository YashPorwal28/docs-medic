import { clean } from "@/lib/text";
import type { Fixture } from "@/lib/types";

const LANGUAGE: Record<string, string> = { python: "Python", node: "Node.js" };

/** Fixture titles start with the project name, which a group heading already says. */
function shortTitle(title: string): string {
  return title.slice(title.indexOf(": ") + 1).trim();
}

/** What the cases of a project share, such as "install from source", or "" if they differ. */
function sharedTitle(cases: Fixture[]): string {
  const bases = new Set(cases.map((f) => shortTitle(f.title).replace(/\s*#\d+$/, "")));
  return bases.size === 1 ? [...bases][0]! : "";
}

function projectName(fixture: Fixture): string {
  const colon = fixture.title.indexOf(": ");
  return colon > 0 ? fixture.title.slice(0, colon) : fixture.project;
}

export function FixtureList({
  fixtures,
  scripted,
  busy,
  onRun,
}: {
  fixtures: Fixture[];
  scripted: boolean;
  busy: boolean;
  onRun: (id: string) => void;
}) {
  const canned = scripted ? fixtures.filter((f) => f.scripted) : [];
  const projects = new Map<string, Fixture[]>();
  for (const fixture of fixtures) {
    if (canned.includes(fixture)) continue;
    projects.set(fixture.project, [...(projects.get(fixture.project) ?? []), fixture]);
  }

  const run = (fixture: Fixture, label: string, className: string) => (
    <button
      key={fixture.id}
      type="button"
      disabled={busy}
      aria-label={`Run ${fixture.title}`}
      onClick={() => onRun(fixture.id)}
      className={className}
    >
      {clean(label)}
    </button>
  );

  return (
    <div className="space-y-6">
      {canned.length > 0 && (
        <div>
          <h3 className="mb-1 font-semibold">With a canned diagnosis</h3>
          <ul className="grid grid-cols-1 sm:grid-cols-2 sm:gap-x-4">
            {canned.map((fixture) => (
              <li key={fixture.id} className="flex items-center gap-3 border-t border-rule py-1.5">
                <span className="min-w-0 flex-1 text-sm">{clean(fixture.title)}</span>
                {run(fixture, "Run", "button !px-3 !py-1 text-sm")}
              </li>
            ))}
          </ul>
        </div>
      )}
      {[...projects].map(([project, cases]) => {
        const shared = sharedTitle(cases);
        return (
          <div key={project} className="border-t border-rule pt-2">
            <h3 className="font-semibold">
              {clean(projectName(cases[0]!))}{" "}
              <span className="text-sm font-normal text-muted">
                {LANGUAGE[cases[0]!.language] ?? clean(cases[0]!.language)}
              </span>
            </h3>
            <p className="mb-2 text-sm text-muted">{clean(cases[0]!.blurb)}</p>
            <div className="flex flex-wrap items-center gap-2">
              {shared && <span className="text-sm first-letter:uppercase">{clean(shared)}:</span>}
              {cases.map((fixture) => {
                const title = shortTitle(fixture.title);
                return run(
                  fixture,
                  shared ? title.slice(shared.length).trim() || title : title,
                  "button min-w-11 !px-2.5 !py-1 text-center text-sm !font-normal",
                );
              })}
            </div>
          </div>
        );
      })}
    </div>
  );
}
