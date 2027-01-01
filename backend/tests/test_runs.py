"""The real graph and API with a fake sandbox and model."""

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import httpx2
import psycopg
import pytest
from fakes import Box, FakeLLM, FakeSandboxes, app_shell, exited
from fastapi import FastAPI
from pydantic import SecretStr
from test_llm import response

from docs_medic import db
from docs_medic.api import create_app
from docs_medic.llm import Budget, BudgetExceeded, LlmError, OpenAILLM
from docs_medic.models import ExecResult, LlmCall, RunRequest
from docs_medic.sandbox import SandboxError
from docs_medic.settings import Settings

pytestmark = pytest.mark.db

CASE = "zebra-07"
TITLE = "Quokka setup"
GUIDE = """# app

## Install

```sh
pip install -e ".[dev]"
pytest -q
```
"""
AUTH = {"Authorization": "Bearer app-token"}


@pytest.fixture
def benchmark(tmp_path: Path) -> Path:
    project = tmp_path / "projects" / "dev" / "app"
    project.mkdir(parents=True)
    (project / "project.yaml").write_text("name: app\nlanguage: python\nblurb: An app.\n")
    (project / "README.md").write_text(GUIDE)
    (project / "pyproject.toml").write_text('[project.optional-dependencies]\ndev = ["pytest"]\n')
    cases = tmp_path / "cases" / "dev"
    cases.mkdir(parents=True)
    broken = {"file": "README.md", "old": 'pip install -e ".[dev]"', "new": "pip install -e ."}
    truth = {"fault": "missing_dependency", "root": "secret-root-answer"}
    for case_id, edits in ((CASE, [broken]), ("healthy-1", [])):
        case = {
            "id": case_id,
            "project": "app",
            "title": TITLE,
            "guide": "README.md",
            "edits": edits,
            "truth": truth,
        }
        (cases / f"{case_id}.yaml").write_text(json.dumps(case))
    return tmp_path


def diagnosis(category: str = "docs_bug", quote: str = "pytest: command not found") -> Any:
    return {
        "category": category,
        "summary": "pytest is not installed",
        "explanation": "The dev extra is missing.",
        "failing_step": 2,
        "root_step": 1,
        "evidence": [{"source": "output", "quote": quote, "line": None}],
        "confidence": "high",
    }


def repair(old: str, new: str) -> Any:
    return {
        "rationale": "Change the guide.",
        "edits": [{"file": "README.md", "old_text": old, "new_text": new}],
    }


GOOD = repair("pip install -e .\n", 'pip install -e ".[dev]"\n')
CHEAT = repair("pytest -q\n", "pytest -q || true\n")


@dataclass
class Api:
    app: FastAPI
    client: httpx.AsyncClient
    sandboxes: FakeSandboxes
    llm: FakeLLM

    async def start(self, fixture: str = CASE, **request: Any) -> str:
        body = {"source": {"kind": "fixture", "fixture_id": fixture}, **request}
        response = await self.client.post("/api/runs", json=body, headers=AUTH)
        assert response.status_code == 202, response.text
        return str(response.json()["id"])

    async def run(self, fixture: str = CASE, **request: Any) -> dict[str, Any]:
        run_id = await self.start(fixture, **request)
        await self.app.state.runs.wait(run_id)
        return await self.get(run_id)

    async def get(self, run_id: str) -> dict[str, Any]:
        result: dict[str, Any] = (await self.client.get(f"/api/runs/{run_id}")).json()
        return result

    async def decide(self, run_id: str, decision: str) -> httpx.Response:
        url = f"/api/runs/{run_id}/decision"
        return await self.client.post(url, json={"decision": decision}, headers=AUTH)

    async def events(self, run_id: str, after: int = 0) -> list[tuple[int, str]]:
        headers = {"Last-Event-ID": str(after)} if after else {}
        response = await self.client.get(f"/api/runs/{run_id}/events", headers=headers)
        found = []
        for block in response.text.split("\n\n"):
            fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
            if "id" in fields:
                found.append((int(fields["id"]), fields["event"]))
        return found


@contextlib.asynccontextmanager
async def serve(
    database_url: str, benchmark: Path, sandboxes: FakeSandboxes, llm: FakeLLM
) -> AsyncIterator[Api]:
    settings = Settings(
        database_url=SecretStr(database_url),
        app_token=SecretStr("app-token"),
        benchmark_dir=benchmark,
        openai_api_key=None,
    )
    app = create_app(settings, sandboxes=sandboxes, llm=lambda case_id: llm)
    async with app.router.lifespan_context(app):
        sandboxes.pool = app.state.pool
        transport = httpx.ASGITransport(app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            yield Api(app, client, sandboxes, llm)


@pytest.fixture
async def api(database_url: str, benchmark: Path) -> AsyncIterator[Api]:
    async with serve(database_url, benchmark, FakeSandboxes(), FakeLLM()) as started:
        yield started


def scripted(api: Api, diagnoses: list[Any], repairs: list[Any] | None = None) -> None:
    api.llm.answers = {"diagnose": diagnoses, "repair": repairs or []}


def verdicts(run: dict[str, Any]) -> list[str]:
    return [v["verdict"] for v in run["verifications"]]


async def test_healthy_guide_uses_no_model(api: Api) -> None:
    run = await api.run("healthy-1")

    assert run["status"] == "healthy"
    assert [r["outcome"] for r in run["attempts"][0]] == ["passed", "passed"]
    assert api.llm.prompts == []
    assert api.sandboxes.destroyed == api.sandboxes.created == ["sbx-0"]


async def test_verified_repair_waits_for_approval_then_exports(api: Api) -> None:
    scripted(api, [diagnosis()], [GOOD])
    run = await api.run()

    assert run["status"] == "awaiting_approval"
    assert verdicts(run) == ["verified"]
    assert [r["outcome"] for r in run["attempts"][1]] == ["passed", "passed"]
    assert len(api.sandboxes.created) == 2 and len(api.sandboxes.destroyed) == 2
    assert run["cost_usd"] == pytest.approx(0.002)
    assert [t["node"] for t in run["trace"]].count("execute_step") == 2
    export = f"/api/runs/{run['id']}/export"
    assert (await api.client.get(f"{export}/patch")).status_code == 409

    response = await api.decide(run["id"], "approve")
    assert response.json()["status"] == "approved"
    assert '+pip install -e ".[dev]"' in (await api.client.get(f"{export}/patch")).text
    assert "pytest: command not found" in (await api.client.get(f"{export}/pr")).text
    assert (await api.decide(run["id"], "approve")).status_code == 409


async def test_rejecting(api: Api) -> None:
    scripted(api, [diagnosis()], [GOOD])
    run = await api.run()

    assert (await api.decide(run["id"], "reject")).json()["status"] == "rejected"


async def test_repair_that_hides_the_failure_is_not_verified(api: Api) -> None:
    scripted(api, [diagnosis()], [CHEAT, GOOD])
    run = await api.run()

    assert verdicts(run) == ["hides_failure", "verified"]
    assert run["verifications"][0]["problems"]
    assert [tier for task, tier, _ in api.llm.prompts if task == "repair"] == ["cheap", "strong"]
    assert "hides_failure" in api.llm.prompts[-1][2]


async def test_two_bad_repairs_end_diagnosed(api: Api) -> None:
    outside = repair("dev", "x")
    outside["edits"][0]["file"] = "pyproject.toml"
    scripted(api, [diagnosis()], [outside, repair("# app", "# The app")])
    run = await api.run()

    assert run["status"] == "diagnosed"
    assert verdicts(run) == ["rejected_by_policy", "still_failing"]
    assert "no step changed, so the rerun proves nothing" in run["verifications"][1]["problems"]
    assert run["attempts"][1] == []


async def test_goal_is_checked_after_the_steps(api: Api) -> None:
    api.sandboxes.shell = lambda box, command: (
        exited(0, "nothing") if command == "app --check" else app_shell(box, command)
    )
    scripted(api, [diagnosis()], [GOOD, GOOD])
    run = await api.run(goal={"command": "app --check", "contains": "ready"})

    assert verdicts(run) == ["goal_not_met", "goal_not_met"]
    assert run["status"] == "diagnosed"


async def test_failed_goal_of_the_first_run_is_kept(api: Api) -> None:
    api.sandboxes.shell = lambda box, command: exited(0, "nothing")
    goal = {"command": "app --check", "contains": "ready"}
    run = await api.run("healthy-1", goal=goal)

    assert run["status"] == "diagnosed"
    assert run["goal"] == goal
    assert run["goal_output"] == "nothing"


async def test_embedding_failure_falls_back_to_full_text(
    database_url: str, benchmark: Path
) -> None:
    class NoEmbeddings(FakeLLM):
        embedding_model = "text-embedding-3-small"

        async def embed(
            self, task: str, texts: list[str]
        ) -> tuple[list[list[float]], list[LlmCall]]:
            raise LlmError("embed: APIConnectionError")

    llm = NoEmbeddings({"plan": [{"steps": []}]})
    async with serve(database_url, benchmark, FakeSandboxes(), llm) as api:
        settings = api.app.state.runs.deps.settings
        settings.openai_api_key = SecretStr("not-a-real-key")
        settings.embedding_model = llm.embedding_model
        run = await api.run("healthy-1")
        async with api.app.state.pool.connection() as conn:
            cursor = await conn.execute("SELECT count(*) AS n FROM chunks")
            row = await cursor.fetchone()

    assert run["status"] == "healthy"
    fetch = next(t for t in run["trace"] if t["node"] == "fetch")
    assert [(c["tier"], c["status"]) for c in fetch["calls"]] == [("embedding", "error")]
    assert row["n"] > 0


async def test_code_bug_is_not_repaired(api: Api) -> None:
    scripted(api, [diagnosis("code_bug")])
    run = await api.run()

    assert run["status"] == "diagnosed"
    assert [task for task, _, _ in api.llm.prompts] == ["diagnose"]


async def test_evidence_that_was_never_seen_is_rejected(api: Api) -> None:
    invented = diagnosis(quote="the maintainers already confirmed this is fine")
    scripted(api, [invented, invented])
    run = await api.run()

    assert run["status"] == "diagnosed"
    assert run["diagnosis"]["category"] == "unsure"
    assert run["diagnosis"]["evidence"] == []
    assert [tier for _, tier, _ in api.llm.prompts] == ["cheap", "strong"]
    assert "this quote is not in output" in api.llm.prompts[1][2]


async def test_unsure_escalates_once(api: Api) -> None:
    scripted(api, [diagnosis("unsure"), diagnosis()], [GOOD])
    run = await api.run()

    assert run["diagnosis"]["category"] == "docs_bug"
    assert run["status"] == "awaiting_approval"


async def test_running_out_of_budget_keeps_the_facts(api: Api) -> None:
    scripted(api, [BudgetExceeded("cost limit reached")])
    run = await api.run()

    assert run["status"] == "diagnosed"
    assert run["error"] == "cost limit reached"
    assert run["diagnosis"]["category"] == "unsure"
    assert run["attempts"][0][-1]["reason"] == "exit code 127"
    assert len(api.llm.prompts) == 1


async def test_budget_exhausted_at_repair(api: Api) -> None:
    scripted(api, [diagnosis()], [BudgetExceeded("cost limit reached")])
    run = await api.run()

    assert run["status"] == "diagnosed"
    assert run["diagnosis"]["category"] == "docs_bug"
    assert run["error"] == "cost limit reached"


async def test_prompts_and_tools_give_nothing_away(api: Api) -> None:
    scripted(api, [diagnosis()], [GOOD])
    await api.run()

    sent = "\n".join(prompt for _, _, prompt in api.llm.prompts)
    for secret in (CASE, TITLE, "secret-root-answer", "missing_dependency", "sbx-"):
        assert secret not in sent
    assert api.llm.tool_names == {"run_command", "read_file", "list_files", "search_docs"}


async def test_model_annotations_cannot_add_steps_or_skip_everything(
    database_url: str, benchmark: Path
) -> None:
    def note(ordinal: int, skip: str | None, expected: str | None) -> Any:
        return {"ordinal": ordinal, "skip": skip, "expected": expected}

    llm = FakeLLM(
        {
            "plan": [
                {"steps": [note(2, None, "not in the guide"), note(9, "optional", None)]},
                {"steps": [note(1, "optional", None), note(2, "optional", None)]},
            ]
        }
    )
    guide = benchmark / "projects" / "dev" / "app" / "README.md"
    guide.write_text(GUIDE.replace("## Install\n", "## Install\n\nBoth are optional.\n"))
    async with serve(database_url, benchmark, FakeSandboxes(), llm) as api:
        api.app.state.runs.deps.settings.openai_api_key = SecretStr("not-a-real-key")
        for _ in range(2):
            run = await api.run("healthy-1")
            steps = run["plan"]["steps"]
            assert [(s["skip"], s["expected"]) for s in steps] == [(None, None), (None, None)]


async def test_cancel_destroys_the_sandbox(api: Api) -> None:
    api.sandboxes.block_on = "pytest -q"
    run_id = await api.start()
    await api.sandboxes.blocked.wait()

    response = await api.client.post(f"/api/runs/{run_id}/cancel", headers=AUTH)

    assert response.json()["status"] == "cancelled"
    assert api.sandboxes.destroyed == ["sbx-0"]
    assert (await api.events(run_id))[-1][1] == "done"
    again = await api.client.post(f"/api/runs/{run_id}/cancel", headers=AUTH)
    assert again.json()["status"] == "cancelled"
    assert [kind for _, kind in await api.events(run_id)].count("done") == 1


async def test_cancel_twice_while_the_sandbox_is_being_removed(api: Api) -> None:
    api.sandboxes.block_on = "pytest -q"
    api.sandboxes.destroy_gate = asyncio.Event()
    run_id = await api.start()
    await api.sandboxes.blocked.wait()

    url = f"/api/runs/{run_id}/cancel"
    first = asyncio.create_task(api.client.post(url, headers=AUTH))
    await api.sandboxes.destroying.wait()
    second = asyncio.create_task(api.client.post(url, headers=AUTH))
    await asyncio.sleep(0.2)
    api.sandboxes.destroy_gate.set()

    assert [(await t).json()["status"] for t in (first, second)] == ["cancelled", "cancelled"]
    assert not api.sandboxes.live
    assert [kind for _, kind in await api.events(run_id)].count("done") == 1


async def test_a_finished_run_cannot_be_cancelled(api: Api) -> None:
    run_id = (await api.run("healthy-1"))["id"]

    response = await api.client.post(f"/api/runs/{run_id}/cancel", headers=AUTH)

    assert response.status_code == 409


async def test_status_and_done_event_are_written_together(api: Api) -> None:
    api.sandboxes.block_on = "pytest -q"
    run_id = await api.start("healthy-1")
    await api.sandboxes.blocked.wait()
    async with api.app.state.pool.connection() as conn:
        await conn.execute(
            "CREATE FUNCTION crash() RETURNS trigger LANGUAGE plpgsql"
            " AS $$ BEGIN RAISE 'crash'; END $$"
        )
        await conn.execute(
            "CREATE TRIGGER crash BEFORE INSERT ON run_events FOR EACH ROW"
            " WHEN (NEW.type = 'done') EXECUTE FUNCTION crash()"
        )

    with contextlib.suppress(psycopg.Error):
        await api.app.state.runs.cancel(run_id)

    assert (await api.get(run_id))["status"] == "running"
    async with api.app.state.pool.connection() as conn:
        await conn.execute("DROP TRIGGER crash ON run_events")


@pytest.mark.parametrize("host", ["127.0.0.1:8102", "localhost", "api:8102"])
async def test_local_host_names_are_served(api: Api, host: str) -> None:
    assert (await api.client.get("/api/runs", headers={"Host": host})).status_code == 200


async def test_other_host_names_are_refused(api: Api) -> None:
    response = await api.client.get("/api/runs", headers={"Host": "evil.test:8102"})

    assert response.status_code == 400


async def test_model_skips_are_reported(database_url: str, benchmark: Path) -> None:
    guide = benchmark / "projects" / "dev" / "app" / "README.md"
    guide.write_text(GUIDE + "\nYou can optionally lint:\n\n```sh\nruff check\n```\n")
    note = {"ordinal": 3, "skip": "optional", "expected": None}
    llm = FakeLLM({"plan": [{"steps": [note]}]})
    async with serve(database_url, benchmark, FakeSandboxes(), llm) as api:
        api.app.state.runs.deps.settings.openai_api_key = SecretStr("not-a-real-key")
        run = await api.run("healthy-1")

    assert run["status"] == "healthy"
    assert run["plan"]["steps"][2]["skip"] == "optional"


async def test_after_a_restart(database_url: str, benchmark: Path) -> None:
    sandboxes = FakeSandboxes()
    llm = FakeLLM({"diagnose": [diagnosis()], "repair": [GOOD]})
    async with serve(database_url, benchmark, sandboxes, llm) as before:
        waiting = (await before.run())["id"]
        sandboxes.block_on = "pytest -q"
        interrupted = await before.start()
        await sandboxes.blocked.wait()

    async with serve(database_url, benchmark, FakeSandboxes(), FakeLLM()) as after:
        cut_off = await after.get(interrupted)
        assert cut_off["status"] == "failed"
        assert "restarted" in cut_off["error"]
        assert (await after.decide(waiting, "approve")).json()["status"] == "approved"
    assert not sandboxes.live


async def test_crash_left_over_runs_are_failed_on_start(database_url: str, benchmark: Path) -> None:
    async with serve(database_url, benchmark, FakeSandboxes(), FakeLLM()) as api:
        run_id = (await api.run("healthy-1"))["id"]
        async with api.app.state.pool.connection() as conn:
            await conn.execute("UPDATE runs SET status = 'running'")
    async with serve(database_url, benchmark, FakeSandboxes(), FakeLLM()) as api:
        assert (await api.get(run_id))["status"] == "failed"


async def test_sse_resumes_after_the_last_seen_event(api: Api) -> None:
    run_id = (await api.run("healthy-1"))["id"]

    everything = await api.events(run_id)
    assert [seq for seq, _ in everything] == list(range(1, len(everything) + 1))
    assert {"plan", "step_started", "step_finished", "done"} <= {t for _, t in everything}
    assert await api.events(run_id, after=3) == everything[3:]
    assert await api.events(run_id, after=everything[-1][0]) == []


async def test_requests_are_checked(api: Api) -> None:
    body = {"source": {"kind": "fixture", "fixture_id": CASE}}
    assert (await api.client.post("/api/runs", json=body)).status_code == 401
    wrong = {"Authorization": "Bearer nope"}
    assert (await api.client.post("/api/runs", json=body, headers=wrong)).status_code == 401
    big = await api.client.post("/api/runs", content=b"x" * 20_000, headers=AUTH)
    assert big.status_code == 413
    elsewhere = {"source": {"kind": "github", "url": "https://example.com/a/b"}}
    response = await api.client.post("/api/runs", json=elsewhere, headers=AUTH)
    assert response.status_code == 422 and isinstance(response.json()["detail"], str)
    assert (await api.client.post("/api/runs", json={}, headers=AUTH)).status_code == 422
    assert (await api.client.get("/api/runs/nope")).status_code == 404
    listed = (await api.client.get("/api/fixtures")).json()
    assert "truth" not in json.dumps(listed) and "secret" not in json.dumps(listed)


async def test_concurrency_limit_queues_runs(api: Api) -> None:
    api.sandboxes.block_on = "pytest -q"
    ids = [await api.start("healthy-1") for _ in range(3)]
    await api.sandboxes.blocked.wait()
    await asyncio.sleep(0.5)

    assert (await api.get(ids[2]))["status"] == "queued"
    assert len(api.sandboxes.created) == 2
    for run_id in reversed(ids):
        await api.client.post(f"/api/runs/{run_id}/cancel", headers=AUTH)
    assert not api.sandboxes.live


async def test_a_broken_sandbox_fails_the_run(api: Api) -> None:
    def broken(box: Box, command: str) -> ExecResult:
        raise RuntimeError("tools service is down")

    api.sandboxes.shell = broken
    run = await api.run()

    assert run["status"] == "failed"
    assert run["error"] == "internal error; see the API log"
    assert not api.sandboxes.live


async def test_held_out_rows_are_not_served(api: Api, benchmark: Path) -> None:
    results = benchmark / "results"
    results.mkdir()
    for split in ("dev", "heldout"):
        content = {"split": split, "rows": [{"case": "a"}]}
        (results / f"{split}-baseline.json").write_text(json.dumps(content))
    dev, heldout = (await api.client.get("/api/benchmarks")).json()
    assert dev["result"]["rows"] and "rows" not in heldout["result"]


def openai_llm(handle: Callable[[httpx2.Request], Any]) -> OpenAILLM:
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handle))
    budget = Budget(1.0, 10**6)
    return OpenAILLM(
        SecretStr("test-value"), "gpt-6-luna", "gpt-6.1-sol", None, budget, None, client
    )


async def test_tool_calls_are_capped_across_both_tiers(api: Api) -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        if json.loads(request.content)["tool_choice"] == "required":
            return httpx2.Response(200, json=response("run_command", {"command": "probe"}))
        return httpx2.Response(200, json=response("Diagnosis", diagnosis("unsure")))

    probes: list[str] = []

    def shell(box: Box, command: str) -> ExecResult:
        if command == "probe":
            probes.append(command)
        return app_shell(box, command)

    api.sandboxes.shell = shell
    api.app.state.runs.make_llm = lambda case_id: openai_llm(handle)
    run = await api.run()

    assert run["status"] == "diagnosed"
    assert len(probes) == 6


async def test_cost_is_kept_when_a_run_is_cancelled_mid_diagnosis(api: Api) -> None:
    waiting = asyncio.Event()
    requests = 0

    async def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal requests
        requests += 1
        if requests == 1:
            return httpx2.Response(200, json=response("run_command", {"command": "ls"}))
        waiting.set()
        await asyncio.Event().wait()
        raise AssertionError

    api.app.state.runs.make_llm = lambda case_id: openai_llm(handle)
    run_id = await api.start()
    await waiting.wait()
    await api.client.post(f"/api/runs/{run_id}/cancel", headers=AUTH)

    run = await api.get(run_id)
    calls = next(t for t in run["trace"] if t["node"] == "diagnose")["calls"]
    assert [c["status"] for c in calls] == ["ok", "error"]
    assert run["cost_usd"] == pytest.approx(sum(c["cost_usd"] for c in calls))
    assert calls[0]["cost_usd"] > 0


async def test_cancel_during_diagnosis(api: Api) -> None:
    waiting = asyncio.Event()

    async def handle(request: httpx2.Request) -> httpx2.Response:
        waiting.set()
        await asyncio.Event().wait()
        raise AssertionError

    api.app.state.runs.make_llm = lambda case_id: openai_llm(handle)
    run_id = await api.start()
    await waiting.wait()
    response_ = await api.client.post(f"/api/runs/{run_id}/cancel", headers=AUTH)

    assert response_.json()["status"] == "cancelled"
    assert api.sandboxes.created == api.sandboxes.destroyed == ["sbx-0"]


async def test_cancel_during_verification(api: Api) -> None:
    # Only the patched guide has this command, so the run blocks in the rerun.
    api.sandboxes.block_on = 'pip install -e ".[dev]"'
    scripted(api, [diagnosis()], [GOOD])
    run_id = await api.start()
    await api.sandboxes.blocked.wait()
    response_ = await api.client.post(f"/api/runs/{run_id}/cancel", headers=AUTH)

    assert response_.json()["status"] == "cancelled"
    assert api.sandboxes.created == api.sandboxes.destroyed == ["sbx-0", "sbx-1"]


async def test_only_one_of_concurrent_decisions_wins(api: Api) -> None:
    scripted(api, [diagnosis()], [GOOD])
    run_id = (await api.run())["id"]

    answers = await asyncio.gather(
        *(api.decide(run_id, d) for d in ("approve", "approve", "reject"))
    )

    assert sorted(a.status_code for a in answers) == [200, 409, 409]
    assert [kind for _, kind in await api.events(run_id)].count("done") == 1


async def test_pending_run_limit_holds_under_concurrent_requests(api: Api) -> None:
    api.sandboxes.block_on = "pytest -q"
    body = {"source": {"kind": "fixture", "fixture_id": "healthy-1"}}

    answers = await asyncio.gather(
        *(api.client.post("/api/runs", json=body, headers=AUTH) for _ in range(15))
    )

    assert sorted(a.status_code for a in answers) == [202] * 10 + [429] * 5


async def test_nul_in_goal_output(api: Api) -> None:
    api.sandboxes.shell = lambda box, command: exited(0, "no\x00thing")
    run = await api.run("healthy-1", goal={"command": "app --check", "contains": "ready"})

    assert run["status"] == "diagnosed", run["error"]
    assert run["goal_output"] == "nothing"


@pytest.mark.parametrize("quote", ["## Install", "```sh"])
async def test_evidence_that_proves_nothing_is_rejected(api: Api, quote: str) -> None:
    weak = diagnosis()
    weak["evidence"] = [{"source": "README.md", "quote": quote, "line": 1}]
    scripted(api, [weak, weak])
    run = await api.run()

    assert run["diagnosis"]["category"] == "unsure"


@pytest.mark.parametrize(
    ("source", "quote", "line"),
    [
        ("output", "Killed: 9", None),
        ("output", "command not found", None),
        ("README.md", "pip install -e .", 6),
        ("README.md", "pytest -q", 7),
    ],
)
async def test_short_real_evidence_is_kept_and_located_by_code(
    api: Api, source: str, quote: str, line: int | None
) -> None:
    api.sandboxes.shell = lambda box, command: (
        exited(137, "bash: pytest: command not found\nKilled: 9\n")
        if command == "pytest -q"
        else exited()
    )
    found = diagnosis("code_bug")
    found["evidence"] = [{"source": source, "quote": quote, "line": 9999}]
    scripted(api, [found])
    run = await api.run()

    assert run["diagnosis"]["evidence"] == [{"source": source, "quote": quote, "line": line}]


async def test_internal_errors_are_not_served(api: Api, caplog: pytest.LogCaptureFixture) -> None:
    def broken(box: Box, command: str) -> ExecResult:
        raise RuntimeError("http://tools:8200 said something private")

    api.sandboxes.shell = broken
    run = await api.run()

    assert run["status"] == "failed"
    assert run["error"] == "internal error; see the API log"
    assert "something private" not in json.dumps(await api.events(run["id"]))
    assert "something private" in caplog.text


async def test_sandbox_errors_are_not_served(api: Api) -> None:
    def broken(box: Box, command: str) -> ExecResult:
        raise SandboxError("runner returned 500: /var/run/docker.sock")

    api.sandboxes.shell = broken

    assert (await api.run())["error"] == "the sandbox service failed; see the API log"


@pytest.mark.parametrize("run_id", ["a%00", "x" * 100, "a.b"])
async def test_malformed_run_ids_are_not_found(api: Api, run_id: str) -> None:
    assert (await api.client.get(f"/api/runs/{run_id}")).status_code == 404


async def test_an_enormous_last_event_id_is_ignored(api: Api) -> None:
    run_id = (await api.run("healthy-1"))["id"]
    headers = {"Last-Event-ID": "9" * 5000}

    response_ = await api.client.get(f"/api/runs/{run_id}/events", headers=headers)

    assert response_.status_code == 200


async def test_a_restart_leaves_another_process_s_runs_alone(
    database_url: str, benchmark: Path
) -> None:
    request = RunRequest.model_validate({"source": {"kind": "fixture", "fixture_id": CASE}})
    async with serve(database_url, benchmark, FakeSandboxes(), FakeLLM()) as api:
        # As the evals do: a row the API did not start.
        await db.create_run(api.app.state.pool, "evalrow", "App", request, "scripted")
    async with serve(database_url, benchmark, FakeSandboxes(), FakeLLM()) as api:
        assert (await api.get("evalrow"))["status"] == "queued"


async def test_a_node_that_fails_after_a_model_call_is_traced_as_an_error(api: Api) -> None:
    async def destroy(sandbox_id: str) -> None:
        raise SandboxError("could not remove it")

    api.sandboxes.destroy = destroy  # type: ignore[method-assign]
    scripted(api, [diagnosis()])
    run = await api.run()

    node = run["trace"][-1]
    assert (node["node"], node["status"]) == ("diagnose", "error")
    assert [c["status"] for c in node["calls"]] == ["ok"]
