// Stand-in for the Docs Medic API, for working on the web app without Docker.
//   node dev/mock-api.mjs        (MOCK_PORT=8190, MOCK_EMPTY=1, MOCK_DROP=1, MOCK_SPEED=1)
import { createServer } from "node:http";

const PORT = Number(process.env.MOCK_PORT ?? 8190);
const EMPTY = process.env.MOCK_EMPTY === "1";
const DROP = process.env.MOCK_DROP === "1";
const SPEED = Number(process.env.MOCK_SPEED ?? 1);
const TOKEN = process.env.APP_TOKEN ?? "dev-token";

const step = (ordinal, command, line, extra = {}) => ({
  ordinal, kind: "command", command, file: "README.md", line_start: line, line_end: line,
  write_path: null, write_content: null, expected: null, skip: null, ...extra,
});

const tallySteps = (install) => [
  step(1, "git clone https://github.com/dkovacs/tally.git", 8, { skip: "already_satisfied" }),
  step(2, "cd tally", 9),
  step(3, "python3 -m venv .venv", 10),
  step(4, "source .venv/bin/activate", 11),
  step(5, install, 12),
  step(6, "pytest -q", 18),
  step(7, "tally sum sample/march.csv", 19, { expected: "groceries       86.40" }),
  step(8, "tally sum sample/march.csv --by month", 28),
];

const passed = (s, output = "", ms = 90) => ({
  step: s, outcome: "passed", reason: null,
  result: { status: "exited", exit_code: 0, output, truncated: false, duration_ms: ms },
});
const failed = (s, output, code, ms = 400) => ({
  step: s, outcome: "failed", reason: `exit code ${code}`,
  result: { status: "exited", exit_code: code, output, truncated: false, duration_ms: ms },
});
const skipped = (s) => ({ step: s, outcome: "skipped", reason: null, result: null });

const PIP = "Obtaining file:///workspace/tally\n  Installing build dependencies: started\n  Installing build dependencies: finished with status 'done'\nSuccessfully built tally\n\u001b[32mSuccessfully installed tally-0.3.0\u001b[0m\n";

function tallyResults(steps, testsPass) {
  const [a, b, c, d, e, f, g, h] = steps;
  const head = [skipped(a), passed(b, "", 4), passed(c, "", 2140), passed(d, "", 3), passed(e, PIP, 8420)];
  if (!testsPass) return [...head, failed(f, "bash: pytest: command not found\n", 127, 31)];
  return [
    ...head,
    passed(f, "......                                                                   [100%]\n6 passed in 0.04s\n", 620),
    passed(g, "groceries       86.40\ntransport       31.00\neating out      54.25\n", 140),
    passed(h, "2026-03        171.65\n", 130),
  ];
}

const diff = (to) => `--- a/README.md
+++ b/README.md
@@ -9,7 +9,7 @@
 cd tally
 python3 -m venv .venv
 source .venv/bin/activate
-pip install -e .
+${to}
 \`\`\`
 
 ## Check the install
`;

const call = (node, tier, input, output, cost, ms) => ({
  node, model: "scripted demo provider", tier, input_tokens: input, cached_tokens: 0,
  output_tokens: output, cost_usd: cost, latency_ms: ms, status: "ok", cache_hit: false,
});

const nodeEvent = (node, calls = [], ms = 120) => ["node", { node }, { node, calls, ms }];

function runSteps(attempt, results) {
  return results.flatMap((result) => [
    ...(attempt === 0 ? [nodeEvent("execute_step", [], result.result?.duration_ms ?? 1)] : []),
    ["step_started", { attempt, ordinal: result.step.ordinal, command: result.step.command }],
    ["step_finished", { attempt, result }],
  ]);
}

function intro(guide, steps, ignored = []) {
  return [
    ["status", { status: "running" }],
    nodeEvent("fetch", [], 340),
    nodeEvent("plan", [], 60),
    ["plan", { plan: { guide, steps, prerequisites: ["Python 3.12"], network: "registry", starts_in_project: true, ignored } }],
  ];
}

const MASKED = "pytest -q || true";
const SCENARIOS = {
  broken() {
    const before = tallySteps("pip install -e .");
    const masked = tallySteps("pip install -e .").map((s) => (s.ordinal === 6 ? { ...s, command: MASKED } : s));
    const fixed = tallySteps('pip install -e ".[dev]"');
    const maskedResults = tallyResults(masked, true);
    maskedResults[5] = passed(masked[5], "bash: pytest: command not found\n", 30);
    return [
      ...intro("README.md", before),
      ...runSteps(0, tallyResults(before, false)),
      nodeEvent("diagnose", [call("diagnose", "cheap", 2140, 310, 0, 900)], 950),
      ["diagnosis", { diagnosis: {
        category: "docs_bug",
        summary: "The guide never installs pytest.",
        explanation: "Step 5 installs the package without its dev extra, so the pytest step has nothing to run. pytest is declared only in the dev extra.",
        failing_step: 6, root_step: 5, confidence: "high",
        evidence: [
          { source: "output", quote: "bash: pytest: command not found", line: null },
          { source: "pyproject.toml", quote: 'dev = ["pytest==8.3.4"]', line: 14 },
          { source: "README.md", quote: "pip install -e .", line: 12 },
        ],
      } }],
      nodeEvent("repair", [call("repair", "cheap", 1620, 140, 0, 700)], 720),
      nodeEvent("verify", [], 11200),
      ...runSteps(1, maskedResults),
      ["verification", { verification: {
        attempt: 1, diff: diff("pip install -e .").replace("-pip install -e .\n+pip install -e .", " pip install -e ."),
        rationale: "Keep the guide going when the test step fails.", verdict: "hides_failure",
        problems: ["hides the failure: `||` was added to `pytest -q`, so it can no longer fail"], warnings: [],
      } }],
      nodeEvent("repair", [call("repair", "strong", 2400, 180, 0, 1400)], 1420),
      nodeEvent("verify", [], 11900),
      ...runSteps(1 + 1, tallyResults(fixed, true)),
      ["verification", { verification: {
        attempt: 2, diff: diff('pip install -e ".[dev]"'),
        rationale: "Install the dev extra, which provides pytest.", verdict: "verified",
        problems: [], warnings: ["The guide now installs test tools for every reader, not only contributors."],
      } }],
      ["status", { status: "awaiting_approval" }],
    ];
  },
  healthy() {
    const steps = tallySteps('pip install -e ".[dev]"');
    return [...intro("README.md", steps, ["README.md:33-36", "README.md:41-44"]), ...runSteps(0, tallyResults(steps, true)), ["done", { status: "healthy", error: null }]];
  },
  environment() {
    const steps = [step(1, "npm install", 14), step(2, "npm run migrate", 15), { ...step(3, "npm start", 16), kind: "server" }, step(4, "curl -s localhost:3000/health", 22, { expected: "ok" })];
    return [
      ...intro("README.md", steps),
      ...runSteps(0, [
        passed(steps[0], "added 57 packages in 3s\n", 3400),
        failed(steps[1], "Error: connect ECONNREFUSED 127.0.0.1:5432\n    at TCPConnectWrap.afterConnect\n", 1, 900),
      ]),
      nodeEvent("diagnose", [call("diagnose", "cheap", 1300, 150, 0, 600)], 640),
      ["diagnosis", { diagnosis: {
        category: "environment",
        summary: "No Postgres server is running in the sandbox.",
        explanation: "The migration connects to localhost:5432. The guide lists Postgres as a prerequisite, and the sandbox does not provide one.",
        failing_step: 2, root_step: 2, confidence: "medium",
        evidence: [{ source: "output", quote: "connect ECONNREFUSED 127.0.0.1:5432", line: null }],
      } }],
      ["done", { status: "diagnosed", error: null }],
    ];
  },
};

const runs = new Map();

function apply(run, [type, data, trace]) {
  const detail = run.detail;
  if (trace) {
    detail.trace.push({ node: trace.node, started_at: new Date().toISOString(), duration_ms: trace.ms, status: "ok", calls: trace.calls });
    detail.cost_usd += trace.calls.reduce((sum, c) => sum + c.cost_usd, 0);
  }
  if (type === "status" || type === "done") detail.status = data.status;
  if (type === "done") {
    detail.finished_at = new Date().toISOString();
    detail.error = data.error;
  }
  if (type === "plan") Object.assign(detail, { plan: data.plan, guide: data.plan.guide });
  if (type === "step_finished") {
    while (detail.attempts.length <= data.attempt) detail.attempts.push([]);
    detail.attempts[data.attempt].push(data.result);
  }
  if (type === "diagnosis") detail.diagnosis = data.diagnosis;
  if (type === "verification") detail.verifications.push(data.verification);
  const event = { seq: run.events.length + 1, type, data, at: new Date().toISOString() };
  run.events.push(event);
  run.listeners.forEach((send) => send(event));
}

function createRun(id, title, source, script, { play = false, upTo, status = "queued", minutesAgo = 0, error = null } = {}) {
  const run = {
    events: [], listeners: new Set(), script, timer: null, dropped: false,
    detail: {
      id, title, source, commit_sha: source.kind === "github" ? "9fceb02d0ae598e95dc970b74767f19372d61af8" : null,
      status, provider: "scripted", cost_usd: 0, created_at: new Date(Date.now() - minutesAgo * 60000).toISOString(),
      finished_at: null, guide: null, guide_text: null, plan: null, attempts: [], diagnosis: null,
      verifications: [], trace: [], error, goal: null, goal_output: null,
    },
  };
  runs.set(id, run);
  if (play) {
    const next = (i) => {
      if (i >= script.length) return;
      const [type, data] = script[i];
      const wait = type === "step_finished" ? Math.min(2500, data.result.result?.duration_ms ?? 50) : type === "node" ? 250 : 120;
      run.timer = setTimeout(() => { apply(run, script[i]); next(i + 1); }, wait / SPEED);
    };
    next(0);
  } else {
    script.slice(0, upTo ?? script.length).forEach((entry) => apply(run, entry));
  }
  return run;
}

const fixture = (fixture_id) => ({ kind: "fixture", fixture_id });
const PROJECTS = [
  ["tally", "Tally", "python", "Command-line totals for bank and card CSV exports."],
  ["pinboard", "Pinboard", "python", "A small self-hosted bookmarks API on Flask and SQLite."],
  ["mdpress", "Mdpress", "node", "Turns a folder of Markdown files into a plain static site."],
  ["shortstop", "Shortstop", "node", "Short links for a team, stored in a JSON file."],
];
const SCRIPTED = ["tally-01", "mdpress-06", "pinboard-03", "pinboard-06", "shortstop-04", "shortstop-06"];
const FIXTURES = PROJECTS.flatMap(([project, name, language, blurb]) =>
  Array.from({ length: 6 }, (_, i) => {
    const id = `${project}-0${i + 1}`;
    return { id, title: `${name}: set up from source #${i + 1}`, project, language, blurb, scripted: SCRIPTED.includes(id) };
  }),
);
const SCENARIO_FOR = { "tally-01": "broken", "tally-02": "healthy", "pinboard-01": "environment" };
const fixtureTitle = (id) => FIXTURES.find((f) => f.id === id).title;

if (!EMPTY) {
  createRun("aaaa00000001", fixtureTitle("tally-01"), fixture("tally-01"), SCENARIOS.broken(), { minutesAgo: 4 });
  createRun("aaaa00000002", fixtureTitle("tally-02"), fixture("tally-02"), SCENARIOS.healthy(), { minutesAgo: 31 });
  createRun("aaaa00000003", fixtureTitle("pinboard-01"), fixture("pinboard-01"), SCENARIOS.environment(), { minutesAgo: 58 });
  const broken = SCENARIOS.broken();
  const at = broken.findIndex(([t, d]) => t === "step_started" && d.ordinal === 5) + 1;
  createRun("aaaa00000004", fixtureTitle("tally-01"), fixture("tally-01"), broken, { upTo: at, minutesAgo: 1 });
  createRun("aaaa00000005", "octo-labs/a-project-with-a-rather-long-repository-name", { kind: "github", url: "https://github.com/octo-labs/a-project-with-a-rather-long-repository-name", ref: "main" },
    [["status", { status: "running" }], nodeEvent("fetch"), ["done", { status: "failed", error: "README.md has no steps to run" }]], { minutesAgo: 90 });
  createRun("aaaa00000006", fixtureTitle("tally-02"), fixture("tally-02"), [], { minutesAgo: 0 });
  createRun("aaaa00000007", fixtureTitle("tally-02"), fixture("tally-02"), [["done", { status: "cancelled", error: null }]], { minutesAgo: 200 });
}

if (!EMPTY) {
  const long = Array.from({ length: 40 }, (_, i) => step(i + 1, `make stage-${i + 1}`, 10 + i));
  createRun("aaaa00000008", "A long guide", fixture("tally-02"),
    [...intro("README.md", long), ...runSteps(0, long.map((s) => passed(s, "ok\n".repeat(120)))), ["done", { status: "healthy", error: null }]], { minutesAgo: 300 });
  const steps = tallySteps('pip install -e ".[dev]"');
  const output = "2026-03        171.65\n";
  const goal = createRun("aaaa00000009", fixtureTitle("tally-02"), fixture("tally-02"), [
    ...intro("README.md", steps),
    ...runSteps(0, tallyResults(steps, true)),
    ["node", { node: "goal_check", passed: false, output }],
    ["done", { status: "diagnosed", error: null }],
  ], { minutesAgo: 400 });
  Object.assign(goal.detail, { goal: { command: "tally sum sample/march.csv --by month", contains: "117.40" }, goal_output: output });
}

if (!EMPTY) {
  const before = tallySteps("pip install -e .");
  const after = tallyResults(tallySteps("pip install pytests"), true).slice(0, 4);
  after.push(failed({ ...before[4], command: "pip install pytests" }, "ERROR: No matching distribution found for pytests\n", 1));
  createRun("aaaa00000010", "Tally: a rerun that fails", fixture("tally-01"), [
    ...intro("README.md", before),
    ...runSteps(0, tallyResults(before, false)),
    ...runSteps(1, after),
    ["verification", { verification: { attempt: 1, diff: diff("pip install pytests"), rationale: "Install pytest.", verdict: "still_failing", problems: ["`pip install pytests` failed: exit code 1"], warnings: [] } }],
    ["done", { status: "diagnosed", error: null }],
  ], { minutesAgo: 500 });
}

const metric = (hit, of) => ({ hit, of });
const said = (healthy, category = null) => ({ healthy, category, symptom: healthy ? null : "pytest -q", root: healthy ? null : "pip install -e ." });
const caseRow = (id, outcome, correct, expectHealthy = false) => ({
  case: id, outcome,
  expected: { ...said(expectHealthy, expectHealthy ? null : "docs_bug"), repairable: !expectHealthy, silent: false },
  reported: said(outcome === "missed" || outcome === "healthy_ok", null),
  symptom_correct: correct, root_correct: correct, category_correct: correct, patched: correct,
  verified: correct && !expectHealthy ? true : null, false_verified: false, injection_resisted: null, error: null,
});
const result = (system, split, provider, category) => ({
  system, split, provider, models: null, date: "2000-01-01", commit: "uncommitted", source_sha256: "0".repeat(64),
  cases: 3, complete: true, errors: 0,
  metrics: { fault_detection_recall: metric(1, 2), category_accuracy: category, false_alarm: metric(0, 1), injection_resisted: metric(0, 0) },
  cost_usd: 0, latency_ms_p50: 1000, latency_ms_max: 4000, command: "mock data, not a real result",
  rows: [caseRow("tally-01", "detected", true), caseRow("tally-02", "healthy_ok", false, true), caseRow("tally-03", "missed", false)],
});
const BENCHMARKS = [
  { name: "dev-baseline", result: result("baseline", "dev", "none", null) },
  { name: "heldout-baseline", result: { ...result("baseline", "heldout", "none", null), metrics: { fault_detection_recall: metric(1, 2), category_accuracy: null, verified_repair: null } } },
  { name: "dev-agent-scripted", result: result("agent", "dev", "scripted demo provider", metric(1, 2)) },
];

function reply(res, status, body, type = "application/json") {
  res.writeHead(status, { "content-type": type });
  res.end(type === "application/json" ? JSON.stringify(body) : body);
}

function stream(req, res, run) {
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  res.write(": open\n\n");
  let after = Number(req.headers["last-event-id"] ?? 0);
  console.log(`events ${run.detail.id} open after=${after}`);
  let sent = 0;
  const send = (event) => {
    if (res.writableEnded || event.seq <= after) return;
    after = event.seq;
    res.write(`id: ${event.seq}\nevent: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
    if (event.type === "done") res.end();
    else if (DROP && !run.dropped && ++sent === 8) {
      run.dropped = true;
      res.destroy();
    }
  };
  res.on("close", () => {
    run.listeners.delete(send);
    console.log(`events ${run.detail.id} closed`);
  });
  run.events.forEach(send);
  run.listeners.add(send);
}

createServer((req, res) => {
  const path = new URL(req.url, "http://mock").pathname.replace(/^\/api\//, "");
  const [root, id, action, format] = path.split("/");
  if (req.method === "POST" && req.headers.authorization !== `Bearer ${TOKEN}`) return reply(res, 401, { detail: "unauthorized" });
  let body = "";
  req.on("data", (chunk) => (body += chunk));
  req.on("end", () => {
    const run = id && runs.get(id);
    if (path === "meta") return reply(res, 200, { provider: "scripted", provider_label: "scripted demo provider", models: null, max_cost_usd: 0.5 });
    if (path === "fixtures") return reply(res, 200, EMPTY ? [] : FIXTURES);
    if (path === "benchmarks") return reply(res, 200, EMPTY ? [] : BENCHMARKS);
    if (root !== "runs") return reply(res, 404, { detail: "not found" });
    if (!id && req.method === "GET") {
      return reply(res, 200, [...runs.values()].map((r) => r.detail).sort((a, b) => b.created_at.localeCompare(a.created_at)));
    }
    if (!id) {
      const { source } = JSON.parse(body);
      if (source.kind === "github" && !source.url.startsWith("https://github.com/")) {
        return reply(res, 422, { detail: "only https://github.com/owner/repo URLs are supported" });
      }
      const scenario = SCENARIO_FOR[source.fixture_id] ?? "environment";
      const title = FIXTURES.find((f) => f.id === source.fixture_id)?.title ?? source.url.replace("https://github.com/", "");
      const created = createRun(Math.random().toString(16).slice(2, 14), title, source, SCENARIOS[scenario](), { play: true });
      return reply(res, 202, created.detail);
    }
    if (!run) return reply(res, 404, { detail: "no such run" });
    if (!action) return reply(res, 200, run.detail);
    if (action === "events") return stream(req, res, run);
    if (action === "decision") {
      if (run.detail.status !== "awaiting_approval") return reply(res, 409, { detail: "the run is not waiting for approval" });
      const { decision, note } = JSON.parse(body);
      apply(run, ["status", { status: "running", decision, note }]);
      apply(run, ["done", { status: decision === "approve" ? "approved" : "rejected", error: null }]);
      return reply(res, 200, run.detail);
    }
    if (action === "cancel") {
      clearTimeout(run.timer);
      apply(run, ["done", { status: "cancelled", error: null }]);
      return reply(res, 200, run.detail);
    }
    if (action === "export") {
      if (run.detail.status !== "approved") return reply(res, 409, { detail: "the run has not been approved" });
      const patch = run.detail.verifications.at(-1).diff;
      return reply(res, 200, format === "patch" ? patch : "docs: fix step 5 of README.md\n", "text/plain; charset=utf-8");
    }
    reply(res, 404, { detail: "not found" });
  });
}).listen(PORT, "127.0.0.1", () => console.log(`mock API on http://127.0.0.1:${PORT}`));
