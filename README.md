# Docs Medic

Setup guides break quietly. A dependency gets renamed, a port changes, and the maintainer never notices because their machine was set up years ago. New users notice, and leave.

Docs Medic follows a repository's setup guide in a throwaway sandbox, as a new user would. When a step fails it works out why, proposes a change to the documentation, and runs the whole patched guide again in a second sandbox. Only a guide that passes from start to finish, without hiding the failing step, is marked verified. You review it and download a patch. It never opens a pull request.

![A run waiting for approval: the failing step, the diagnosis and the proposed change, from the scripted demo provider](docs/screenshots/run.png)

More screens: [start page](docs/screenshots/start.png), [a run in progress](docs/screenshots/live.png), [the rerun and a rejected fix](docs/screenshots/rerun.png), [benchmarks](docs/screenshots/benchmarks.png).

[quickstarted](https://pypi.org/project/quickstarted/) and similar tools already test whether a quickstart works. This project adds the diagnosis and a repair that has been rerun.

## Start

You need Docker Engine 28 or newer with Compose, and about 2 GB of free memory.

```sh
cp .env.example .env
docker compose up --build
```

Open http://localhost:3102 and run one of the bundled fixtures.

Without an `OPENAI_API_KEY` the app uses a **scripted demo provider**: six fixtures have canned diagnoses (four of them end in a verified fix), and everything else that fails is reported as "unsure". The sandbox runs, reruns and checks are real. The interface says so on every page. With a key in `.env`, the two models named there are used.

## How it works

```mermaid
flowchart LR
  fetch --> plan --> execute[execute steps]
  execute -->|all pass| healthy
  execute -->|a step fails| diagnose
  diagnose -->|code or environment| report[report only]
  diagnose -->|docs| repair --> verify[verify in a new sandbox]
  verify -->|failed or hides the step| repair
  verify -->|passes| approve[wait for approval] --> patch[patch and PR text]
```

- The steps are read from the Markdown by code. The model can mark a step as optional, but cannot write or change a command in the plan.
- Evidence quoted in a diagnosis must be found in the real output or files, or the diagnosis is thrown away.
- Verification uses no model. It compares the old and new steps and refuses fixes that remove, silence or weaken one.

[docs/design.md](docs/design.md) covers the services, the sandbox and the reasons behind them.

## Results

The benchmark has 48 cases built from 8 small projects written for it, half in Python and half in Node. 16 guides are healthy; the others have a planted fault. The dev split was used while building. The held-out split uses four other projects and is not used for tuning.

| Held-out, 24 cases | No model | Single prompt | Full agent |
| --- | --- | --- | --- |
| Faults detected | 13/16 | 16/16 | 16/16 |
| Faults that exit 0 detected | 0/3 | 3/3 | 3/3 |
| Step to change named | 11/16 | 11/16 | 15/16 |
| Category named | n/a | 12/16 | 13/16 |
| Repairs that pass a full rerun | n/a | 8/12 | 12/12 |
| False alarms on healthy guides | 0/8 | 4/8 | 0/8 |
| Median time per case | 4.2 s | 9.3 s | 24.8 s |
| Model cost, all cases | 0 | $0.064 | $0.028 |

Measured on 2027-01-01 with `gpt-6-luna` and `gpt-6.1-terra`, one run each. The agent named the wrong step once and the wrong category three times, twice calling an environment problem a docs bug. With 24 small cases and planted faults, a difference of one or two cases means little. The agent also compares each step's output with what the guide shows, in code, so its gain over the baseline on faults that exit 0 does not come from the model alone.

On the dev split the agent named the step in 16/16 and repaired 12/12; the single prompt managed 10/16 and 7/12. Those cases were used for tuning.

The no-model runs are from 2026-12-31. Each result file in [benchmark/results](benchmark/results) records a hash of the sources it came from.

| Baseline, no model | dev (24 cases) | held-out (24 cases) |
| --- | --- | --- |
| Faults detected | 13/16 | 13/16 |
| Faults that exit 0 detected | 0/3 | 0/3 |
| Step to change named | 10/16 | 11/16 |
| False alarms on healthy guides | 0/8 | 0/8 |
| Correct when it reports a fault | 13/13 | 13/13 |
| Median time per case | 6.1 s | 4.2 s |

```sh
docker compose run --rm eval run --system baseline --split dev
docker compose run --rm eval run --system baseline --split heldout
```

The baseline runs the guide's commands and reports the first one that fails. It misses the guides where every command succeeds and the result is wrong, and it blames the step that failed, which is often not the step that needs changing. It does not name a category or propose a fix.

The runs with a model need `OPENAI_API_KEY` in `.env`. The cap covers the whole run, and a case starts only if $0.50 of it is left:

```sh
docker compose run --rm eval run --system single_prompt --split heldout --max-cost-usd 1
docker compose run --rm eval run --system agent --split heldout --max-cost-usd 1
```

`docker compose run --rm eval estimate --system agent --split heldout` prints what a run should cost. `eval gate` compares a result with the thresholds in `benchmark/gate.toml`, which come from the dev split, and fails in CI on a regression. [benchmark/README.md](benchmark/README.md) explains the cases and the grading.

## Safety

Guides run in containers with no capabilities, no host mounts, no secrets, and network access limited to PyPI and npm through a proxy. Containers are not a perfect boundary: they share the host's kernel. The runner service holds the Docker socket, which is as good as root on the machine. Run this locally or on a machine you can afford to lose, not as a public service.

## Limitations

- Linux guides for Python and Node only. No `apt`, Docker, databases or services inside the sandbox.
- One shell. Steps that say "in a second terminal" run in the same one.
- Output appears when a step finishes, not while it runs.
- The check against cheating is a list of known tricks, and it refuses some honest fixes. Read the warnings before you approve.
- The fixtures are small and their faults are planted. Results on them say little about a large repository.

## Development

```sh
cd backend && uv sync && uv run pytest -m "not db"   # without that flag it needs Postgres on 5543
cd runner && uv sync && uv run pytest                # starts real sandboxes
cd web && npm ci && npm test && npm run dev
docker compose up --build -d --wait api && docker compose run --rm eval run --system baseline --split dev
```
