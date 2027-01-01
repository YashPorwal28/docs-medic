"""One run as a LangGraph: fetch, plan, execute, diagnose, repair, verify, approve.

State is plain JSON and holds no file contents; snapshots are read back from Postgres.
"""

import contextlib
import hashlib
import re
import time
from bisect import bisect_right
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any, Literal, Protocol, TypedDict, runtime_checkable

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from pydantic import BaseModel

from docs_medic import db, integrity, prompts, retrieval
from docs_medic.docs_policy import PolicyError, apply_repair
from docs_medic.fetch import (
    Snapshot,
    fetch_github,
    from_tar,
    load_fixture,
    to_tar,
)
from docs_medic.guide import GuideError, build_plan
from docs_medic.llm import LLM, BudgetExceeded, LlmError, Tier, Tool
from docs_medic.logs import compress, quote_in, strip_ansi
from docs_medic.models import (
    Diagnosis,
    Evidence,
    FixtureSource,
    GoalCheck,
    LlmCall,
    NodeTrace,
    Plan,
    Repair,
    RunRequest,
    StepResult,
    Verification,
)
from docs_medic.sandbox import (
    SandboxError,
    Sandboxes,
    check_goal,
    destroy_sandbox,
    fresh_sandbox,
    open_sandbox,
    replay,
)
from docs_medic.settings import Settings
from docs_medic.skips import justified

MAX_STEPS = 60
MAX_TOOL_CALLS = 6
MAX_REPAIRS = 2
EMBED_BATCH = 100
# Shorter than this, even a whole line proves nothing.
MIN_QUOTE = 6
# A piece of a line shorter than this must be distinctive.
LONG_QUOTE = 20
MAX_LINES_WITH_PIECE = 3
_PLAIN_WORD = re.compile(r"[A-Z]?[a-z]+")
MARKUP = {".md", ".mdx", ".rst", ".adoc"}
_HEADING_OR_FENCE = re.compile(r"#{1,6} |```|~~~")
# One graph step per guide step, plus the fixed nodes.
RECURSION_LIMIT = MAX_STEPS + 40

SkipByModel = Literal["alternative", "optional", "other_platform", "placeholder"]


class Annotation(BaseModel):
    ordinal: int
    skip: SkipByModel | None
    expected: str | None


class Annotations(BaseModel):
    steps: list[Annotation]


class State(TypedDict, total=False):
    request: dict[str, Any]
    snapshot_id: str
    repo: str
    project_dir: str
    plan: dict[str, Any]
    annotations: dict[str, dict[str, str]]  # what the model added, by ordinal
    results: list[dict[str, Any]]
    goal_output: str | None  # set when the goal check of the first run failed
    failed: bool
    diagnosis: dict[str, Any]
    attempt: int
    patched: dict[str, Any] | None
    verifications: list[dict[str, Any]]
    decision: str
    status: str
    error: str


@dataclass
class Deps:
    pool: db.Pool
    sandboxes: Sandboxes
    settings: Settings


@runtime_checkable
class Embedder(Protocol):
    embedding_model: str | None

    async def embed(
        self, task: str, texts: list[str]
    ) -> tuple[list[list[float]], list[LlmCall]]: ...


class Node(Protocol):
    def __call__(self, state: State) -> Awaitable[State]: ...


class RunGraph:
    """The graph of one run. It owns that run's model and its first-run sandbox."""

    def __init__(
        self,
        deps: Deps,
        run_id: str,
        llm: Callable[[], LLM],
        checkpointer: BaseCheckpointSaver[str],
    ) -> None:
        self.pool = deps.pool
        self.sandboxes = deps.sandboxes
        self.settings = deps.settings
        self.run_id = run_id
        self._make_llm = llm
        self._llm: LLM | None = None
        self._sandbox_id: str | None = None
        self._replay: AsyncIterator[StepResult] | None = None
        self._calls: list[LlmCall] = []
        self._recorded = 0  # how many of the model's calls are in the database
        self._tool_calls = 0
        self._snapshots: dict[str, Snapshot] = {}
        self.graph = self._build(checkpointer)
        self.config: RunnableConfig = {
            "configurable": {"thread_id": run_id},
            "recursion_limit": RECURSION_LIMIT,
        }

    @property
    def llm(self) -> LLM:
        if self._llm is None:
            self._llm = self._make_llm()
            self._recorded = len(self._llm.calls)
        return self._llm

    async def close(self) -> None:
        sandbox_id, self._sandbox_id, self._replay = self._sandbox_id, None, None
        if sandbox_id:
            await destroy_sandbox(self.sandboxes, sandbox_id)

    def _build(self, checkpointer: BaseCheckpointSaver[str]) -> CompiledStateGraph[State]:
        graph = StateGraph(State)
        graph.add_node("fetch", self._traced("fetch", self._fetch))
        graph.add_node("plan", self._traced("plan", self._plan))
        graph.add_node("execute_step", self._traced("execute_step", self._execute_step))
        graph.add_node("diagnose", self._traced("diagnose", self._diagnose))
        graph.add_node("repair", self._traced("repair", self._repair))
        graph.add_node("verify", self._traced("verify", self._verify))
        graph.add_node("await_approval", self._await_approval)
        graph.add_node("export", self._traced("export", self._export))
        graph.add_edge(START, "fetch")
        graph.add_edge("fetch", "plan")
        graph.add_edge("plan", "execute_step")
        graph.add_conditional_edges(
            "execute_step", self._after_step, ["execute_step", "diagnose", END]
        )
        graph.add_conditional_edges("diagnose", self._after_diagnosis, ["repair", END])
        graph.add_conditional_edges("repair", self._after_repair, ["verify", "repair", END])
        graph.add_conditional_edges("verify", self._after_verify, ["await_approval", "repair", END])
        graph.add_conditional_edges("await_approval", self._after_approval, ["export", END])
        graph.add_edge("export", END)
        return graph.compile(checkpointer=checkpointer)

    def _traced(self, name: str, node: Callable[[State], Awaitable[State]]) -> Node:
        async def run(state: State) -> State:
            started_at, started = datetime.now(UTC), time.monotonic()
            self._calls = []
            await self._event("node", {"node": name})
            status: Literal["ok", "error"] = "error"
            try:
                update = await node(state)
                status = "ok"
                return update
            finally:
                # Also on cancel and errors: a call that was made has been paid for.
                await self._record_calls()
                trace = NodeTrace(
                    node=name,
                    started_at=started_at,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    status=status,
                    calls=self._calls,
                )
                await db.append_trace(self.pool, self.run_id, trace)

        return run

    async def _event(self, type: str, data: dict[str, Any]) -> None:
        await db.append_event(self.pool, self.run_id, type, data)

    async def _record_calls(self) -> None:
        if self._llm is None:
            return
        new = self._llm.calls[self._recorded :]
        self._recorded += len(new)
        for call in new:
            self._calls.append(call)
            await db.record_llm_call(self.pool, self.run_id, call)

    def _embedder(self) -> retrieval.Embed | None:
        """None unless there is a real provider with an embedding model."""
        if self.settings.provider != "openai" or not self.settings.embedding_model:
            return None
        llm = self.llm
        if not isinstance(llm, Embedder):
            return None

        async def embed(texts: list[str]) -> list[list[float]]:
            vectors: list[list[float]] = []
            # A batch at a time, so that what was spent is recorded even if a later one fails.
            for start in range(0, len(texts), EMBED_BATCH):
                started = time.monotonic()
                try:
                    batch, _ = await llm.embed("embed", texts[start : start + EMBED_BATCH])
                except LlmError:
                    failed = LlmCall(
                        node="embed",
                        model=llm.embedding_model or "",
                        tier="embedding",
                        input_tokens=0,
                        output_tokens=0,
                        cost_usd=0,
                        latency_ms=int((time.monotonic() - started) * 1000),
                        status="error",
                    )
                    self.llm.calls.append(failed)
                    raise
                vectors += batch
            return vectors

        return embed

    async def _files(self, snapshot_id: str) -> Snapshot:
        if snapshot_id not in self._snapshots:
            tar = await db.get_snapshot_tar(self.pool, snapshot_id)
            assert tar is not None
            self._snapshots[snapshot_id] = from_tar(tar)
        return self._snapshots[snapshot_id]

    async def _store_snapshot(self, files: Snapshot, source: str, commit_sha: str | None) -> str:
        tar = to_tar(files)
        # The commit is part of the id so that the same tree at two commits keeps both.
        snapshot_id = hashlib.sha256(f"{commit_sha}\0".encode() + tar).hexdigest()
        await db.insert_snapshot(self.pool, snapshot_id, source, commit_sha, tar)
        return snapshot_id

    async def _fetch(self, state: State) -> State:
        request = RunRequest.model_validate(state["request"])
        source = request.source
        guide_path = request.guide_path
        if isinstance(source, FixtureSource):
            fixture = load_fixture(self.settings.benchmark_dir, source.fixture_id)
            files, repo, commit_sha = fixture.files, fixture.project, None
            guide_path = guide_path or fixture.guide
            label, notes = f"fixture:{fixture.id}", []
        else:
            fetched = await fetch_github(source.url, source.ref)
            files, repo, commit_sha = fetched.files, fetched.repo, fetched.commit_sha
            label, notes = f"github:{fetched.repo}", fetched.notes
        snapshot_id = await self._store_snapshot(files, label, commit_sha)
        try:
            await retrieval.index_snapshot(self.pool, snapshot_id, files, self._embedder())
        except LlmError:
            # The failed call is in the trace; search still works on words.
            await retrieval.index_snapshot(self.pool, snapshot_id, files)
        if notes:
            await self._event("node", {"node": "fetch", "notes": notes})
        await db.update_run(self.pool, self.run_id, snapshot_id=snapshot_id)
        name = re.sub(r"[^A-Za-z0-9._-]", "-", repo.split("/")[-1])[:64]
        return {
            "snapshot_id": snapshot_id,
            "repo": repo,
            "project_dir": "project" if name in ("", ".", "..") else name,
            # Only the path for now; the plan node resolves the default.
            "plan": {"guide": guide_path},
        }

    async def _plan(self, state: State) -> State:
        files = await self._files(state["snapshot_id"])
        plan = build_plan(files, repo=state["repo"], guide=state["plan"]["guide"])
        if not any(step.skip is None for step in plan.steps):
            raise GuideError(f"{plan.guide} has no steps to run")
        if len(plan.steps) > MAX_STEPS:
            raise GuideError(f"{plan.guide} has more than {MAX_STEPS} steps")
        guide_text = files[plan.guide].decode("utf-8", "replace")
        update: State = {"annotations": {}, "results": [], "verifications": [], "attempt": 0}
        if self.settings.provider == "openai":
            plan, update["annotations"], error = await self._annotate(plan, guide_text)
            if error:
                update["error"] = error
        dumped = plan.model_dump(mode="json")
        detail = {
            "guide": plan.guide,
            "guide_text": guide_text,
            "plan": dumped,
        }
        await db.update_run(self.pool, self.run_id, detail=detail)
        await self._event("plan", {"plan": dumped})
        update["plan"] = dumped
        return update

    async def _annotate(
        self, plan: Plan, guide_text: str
    ) -> tuple[Plan, dict[str, dict[str, str]], str | None]:
        try:
            answer, _ = await self.llm.structured(
                "plan",
                prompts.ANNOTATE,
                prompts.annotate(plan, guide_text),
                Annotations,
                "cheap",
            )
        except LlmError as error:
            return plan, {}, str(error)
        by_ordinal = {a.ordinal: a for a in answer.steps}
        added: dict[str, dict[str, str]] = {}
        for step in plan.steps:
            note = by_ordinal.get(step.ordinal)
            if note is None or step.skip is not None:
                continue
            changes: dict[str, str] = {}
            if note.skip and justified(note.skip, step, guide_text):
                changes["skip"] = note.skip
            if note.expected and not step.expected and quote_in(guide_text, note.expected, 3):
                changes["expected"] = note.expected
            if changes:
                added[str(step.ordinal)] = changes
        annotated = _annotated(plan, added)
        if not any(step.skip is None for step in annotated.steps):
            return plan, {}, "ignored model annotations that would have skipped every step"
        return annotated, added, None

    async def _execute_step(self, state: State) -> State:
        plan = Plan.model_validate(state["plan"])
        results = state["results"]
        if self._replay is None:
            self._sandbox_id = await open_sandbox(
                self.sandboxes, self.run_id, state["snapshot_id"], state["project_dir"], plan
            )
            self._replay = replay(self.sandboxes, self._sandbox_id, plan)
        result = await self._next_result(self._replay, plan, len(results), attempt=0)
        results = [*results, result.model_dump(mode="json")]
        if result.outcome == "failed":
            return {"results": results, "failed": True}
        if len(results) < len(plan.steps):
            return {"results": results}

        goal = RunRequest.model_validate(state["request"]).goal
        if goal:
            met, output = await self._goal(self._sandbox_id, goal)
            if not met:
                await db.update_run(self.pool, self.run_id, detail={"goal_output": output})
                return {"results": results, "failed": True, "goal_output": output}
        await self.close()
        return {"results": results, "status": "healthy"}

    async def _next_result(
        self, results: AsyncIterator[StepResult], plan: Plan, index: int, attempt: int
    ) -> StepResult:
        step = plan.steps[index]
        data = {"attempt": attempt, "ordinal": step.ordinal, "command": step.command}
        await self._event("step_started", data)
        result = await anext(results)
        await db.save_step_result(self.pool, self.run_id, attempt, result)
        await self._event(
            "step_finished", {"attempt": attempt, "result": result.model_dump(mode="json")}
        )
        return result

    async def _goal(self, sandbox_id: str | None, goal: GoalCheck) -> tuple[bool, str]:
        assert sandbox_id is not None
        met, result = await check_goal(self.sandboxes, sandbox_id, goal)
        # Postgres cannot store NUL, and this goes into the checkpoint as well as the run.
        output = compress(result.output, 500).text.replace("\x00", "")
        await self._event("node", {"node": "goal_check", "passed": met, "output": output})
        return met, output

    def _after_step(self, state: State) -> str:
        if state.get("failed"):
            return "diagnose"
        return END if state.get("status") else "execute_step"

    async def _diagnose(self, state: State) -> State:
        plan = Plan.model_validate(state["plan"])
        results = [StepResult.model_validate(r) for r in state["results"]]
        files = await self._files(state["snapshot_id"])
        goal_output = state.get("goal_output")
        failed = results[-1]
        if goal_output is None:
            failure = f"Step {failed.step.ordinal} failed: {failed.reason}."
        else:
            goal = RunRequest.model_validate(state["request"]).goal
            assert goal
            failure = (
                "Every step passed, but the check of the finished setup failed.\n"
                + prompts.data("check", f"{goal.command}\nexpected: {goal.contains}\n{goal_output}")
            )
        outputs = [r.result.output for r in results if r.result]
        outputs += [goal_output] if goal_output else []
        user = prompts.diagnose(plan, _guide_text(files, plan), results, failure, [])
        ordinals = {step.ordinal for step in plan.steps}

        answers: list[Diagnosis] = []
        error: str | None = None
        problems: list[str] = []
        tiers: tuple[Tier, ...] = ("cheap", "strong")
        self._tool_calls = 0
        for tier in tiers:
            if problems:
                user = prompts.diagnose(plan, _guide_text(files, plan), results, failure, problems)
            try:
                answer, _ = await self.llm.with_tools(
                    "diagnose",
                    prompts.DIAGNOSE,
                    user,
                    self._tools(state["snapshot_id"]),
                    Diagnosis,
                    tier,
                    MAX_TOOL_CALLS - self._tool_calls,
                )
            except LlmError as failure_error:
                error = str(failure_error)
                if isinstance(failure_error, BudgetExceeded):
                    break
                continue
            answer = answer.model_copy(update={"failing_step": failed.step.ordinal})
            if answer.category == "unsure":
                # Nothing is claimed, so only the citations need to hold up.
                answer = answer.model_copy(
                    update={
                        "root_step": failed.step.ordinal,
                        "evidence": [
                            found for e in answer.evidence if (found := _checked(e, outputs, files))
                        ],
                    }
                )
                answers.append(answer)
                continue
            answer, problems = _verify_diagnosis(answer, ordinals, outputs, files)
            if not problems:
                answers.append(answer)
                break
        await self.close()

        diagnosis = next((a for a in answers if a.category != "unsure"), None)
        if diagnosis is None:
            diagnosis = answers[-1] if answers else _unsure(failed.step.ordinal, error, problems)
        dumped = diagnosis.model_dump(mode="json")
        update: State = {"diagnosis": dumped}
        detail: dict[str, Any] = {"diagnosis": dumped}
        # An error from the first model does not matter if the second one answered.
        if error and not answers:
            update["error"] = detail["error"] = error
        if diagnosis.category != "docs_bug":
            update["status"] = "diagnosed"
        await db.update_run(self.pool, self.run_id, detail=detail)
        await self._event("diagnosis", {"diagnosis": dumped})
        return update

    def _tools(self, snapshot_id: str) -> list[Tool]:
        """What the model may use. Creating and destroying sandboxes is not on the list, and
        the sandbox it works in is chosen here, not by the model."""
        sandbox_id = self._sandbox_id
        assert sandbox_id is not None

        def tool(
            name: str, description: str, argument: str, run: Callable[[str], Awaitable[str]]
        ) -> Tool:
            async def call(arguments: dict[str, Any]) -> str:
                self._tool_calls += 1
                value = arguments.get(argument)
                if not isinstance(value, str):
                    return f"{argument} must be a string"
                try:
                    return await run(value)
                except SandboxError as error:
                    return str(error)

            parameters = {
                "type": "object",
                "properties": {argument: {"type": "string"}},
                "required": [argument],
                "additionalProperties": False,
            }
            return Tool(name, description, parameters, call)

        async def run_command(command: str) -> str:
            result = await self.sandboxes.run(sandbox_id, command, timeout_s=60)
            output = compress(result.output, 2000).text
            return f"status {result.status}, exit code {result.exit_code}\n{output}"

        async def search_docs(query: str) -> str:
            vector = None
            if embed := self._embedder():
                # On failure the call is in the trace and the search uses words only.
                with contextlib.suppress(LlmError):
                    vector = (await embed([query]))[0]
            return await self.sandboxes.search_docs(snapshot_id, query, vector)

        return [
            tool("run_command", "Run a shell command in the sandbox.", "command", run_command),
            tool(
                "read_file",
                "Read a file under /workspace.",
                "path",
                lambda path: self.sandboxes.read_file(sandbox_id, path),
            ),
            tool(
                "list_files",
                "List files under a directory in /workspace.",
                "path",
                lambda path: self.sandboxes.list_files(sandbox_id, path),
            ),
            tool(
                "search_docs",
                "Search the repository's documentation and code.",
                "query",
                search_docs,
            ),
        ]

    def _after_diagnosis(self, state: State) -> str:
        return END if state.get("status") else "repair"

    async def _repair(self, state: State) -> State:
        attempt = state["attempt"] + 1
        plan = Plan.model_validate(state["plan"])
        diagnosis = Diagnosis.model_validate(state["diagnosis"])
        files = await self._files(state["snapshot_id"])
        sources = [plan.guide, *(e.source for e in diagnosis.evidence)]
        docs = {
            path: files[path].decode("utf-8", "replace")
            for path in dict.fromkeys(sources)
            if path in files
        }
        results = [StepResult.model_validate(r) for r in state["results"]]
        previous = ""
        if state["verifications"]:
            last = Verification.model_validate(state["verifications"][-1])
            previous = "\n".join([last.verdict, *last.problems, last.diff])
        update: State = {"attempt": attempt, "patched": None}
        try:
            repair, _ = await self.llm.structured(
                "repair",
                prompts.REPAIR,
                prompts.repair(diagnosis, plan, results, docs, previous),
                Repair,
                "cheap" if attempt == 1 else "strong",
            )
        except LlmError as error:
            if isinstance(error, BudgetExceeded):
                update["attempt"] = MAX_REPAIRS
            if update["attempt"] >= MAX_REPAIRS:
                update |= {"status": "diagnosed", "error": str(error)}
                await db.update_run(self.pool, self.run_id, detail={"error": str(error)})
            return update
        try:
            patched = apply_repair(files, repair)
        except PolicyError as error:
            rejected = Verification(
                attempt=attempt,
                diff="",
                rationale=repair.rationale,
                verdict="rejected_by_policy",
                problems=error.problems,
            )
            return update | await self._add_verification(state, rejected, attempt)
        snapshot_id = await self._store_snapshot(patched.files, "repair", None)
        update["patched"] = {
            "snapshot_id": snapshot_id,
            "diff": patched.diff,
            "rationale": repair.rationale,
            "warnings": patched.warnings,
        }
        return update

    async def _add_verification(
        self, state: State, verification: Verification, attempt: int
    ) -> State:
        dumped = verification.model_dump(mode="json")
        verifications = [*state["verifications"], dumped]
        await db.update_run(self.pool, self.run_id, detail={"verifications": verifications})
        await self._event("verification", {"verification": dumped})
        update: State = {"verifications": verifications}
        if verification.verdict != "verified" and attempt >= MAX_REPAIRS:
            update["status"] = "diagnosed"
        return update

    def _after_repair(self, state: State) -> str:
        if state.get("status"):
            return END
        return "verify" if state.get("patched") else "repair"

    async def _verify(self, state: State) -> State:
        """No model here: the patched guide is parsed and run again from nothing."""
        proposal = state["patched"]
        assert proposal
        attempt = state["attempt"]
        original = Plan.model_validate(state["plan"])
        files = await self._files(proposal["snapshot_id"])
        rebuilt = build_plan(files, repo=state["repo"], guide=original.guide)
        patched = _annotated(rebuilt, _carried(original, state["annotations"], rebuilt))
        problems, warnings = integrity.check(original, patched)
        hides = bool(problems)

        verdict: Literal["verified", "still_failing", "goal_not_met", "hides_failure"] = "verified"
        goal = RunRequest.model_validate(state["request"]).goal
        if len(patched.steps) > MAX_STEPS:
            verdict = "still_failing"
            problems = [*problems, f"the patched guide has more than {MAX_STEPS} steps"]
        else:
            async with fresh_sandbox(
                self.sandboxes,
                self.run_id,
                proposal["snapshot_id"],
                state["project_dir"],
                patched,
            ) as sandbox_id:
                results = replay(self.sandboxes, sandbox_id, patched)
                for index in range(len(patched.steps)):
                    result = await self._next_result(results, patched, index, attempt)
                    if result.outcome == "failed":
                        verdict = "still_failing"
                        assert result.step
                        tail = compress(result.result.output, 300).text if result.result else ""
                        problems = [
                            *problems,
                            f"`{result.step.command}` failed: {result.reason}\n{tail}",
                        ]
                        break
                if verdict == "verified" and goal:
                    met, output = await self._goal(sandbox_id, goal)
                    if not met:
                        verdict = "goal_not_met"
                        problems = [*problems, f"the goal check failed\n{output}"]
        # A rewording alone hides nothing; if the rerun failed, "still failing" says it better.
        if hides and (verdict == "verified" or _asked(patched) != _asked(original)):
            verdict = "hides_failure"
        verification = Verification(
            attempt=attempt,
            diff=proposal["diff"],
            rationale=proposal["rationale"],
            verdict=verdict,
            problems=problems,
            warnings=[*proposal["warnings"], *warnings],
        )
        return await self._add_verification(state, verification, attempt)

    def _after_verify(self, state: State) -> str:
        if state["verifications"][-1]["verdict"] == "verified":
            return "await_approval"
        return END if state.get("status") else "repair"

    async def _await_approval(self, state: State) -> State:
        # Runs again from the top on resume, so nothing may happen before the interrupt.
        decision = interrupt({"diff": state["verifications"][-1]["diff"]})
        if decision == "approve":
            return {"decision": decision}
        return {"decision": decision, "status": "rejected"}

    def _after_approval(self, state: State) -> str:
        return "export" if state["decision"] == "approve" else END

    async def _export(self, state: State) -> State:
        # The patch and PR text are derived from the stored run when asked for; nothing is sent.
        return {"status": "approved"}


def _annotated(plan: Plan, annotations: dict[str, dict[str, str]]) -> Plan:
    steps = [step.model_copy(update=annotations.get(str(step.ordinal), {})) for step in plan.steps]
    return plan.model_copy(update={"steps": steps})


def _carried(
    original: Plan, annotations: dict[str, dict[str, str]], patched: Plan
) -> dict[str, dict[str, str]]:
    """The model's notes, moved to the steps of the patched guide that are the same as before."""
    available = [
        (step.kind, step.command, step.write_content, annotations[str(step.ordinal)])
        for step in original.steps
        if str(step.ordinal) in annotations
    ]
    carried: dict[str, dict[str, str]] = {}
    for step in patched.steps:
        for index, (kind, command, content, notes) in enumerate(available):
            if (step.kind, step.command, step.write_content) == (kind, command, content):
                if step.skip is None:
                    # What the patched guide now says wins over an earlier note.
                    carried[str(step.ordinal)] = {
                        k: v for k, v in notes.items() if getattr(step, k) is None
                    }
                del available[index]
                break
    return carried


def _asked(plan: Plan) -> list[tuple[str, str, str | None, str | None]]:
    """What the guide has the reader run and expect."""
    return [(s.kind, s.command, s.write_content, s.expected) for s in plan.steps if s.skip is None]


def _guide_text(files: Snapshot, plan: Plan) -> str:
    return files[plan.guide].decode("utf-8", "replace")


def _checked(evidence: Evidence, outputs: list[str], files: Snapshot) -> Evidence | None:
    """The evidence with its line filled in by code, or None if the quote does not hold up."""
    if evidence.source == "output":
        found = any(_quote_line(output, evidence.quote) for output in outputs)
        return evidence.model_copy(update={"line": None}) if found else None
    try:
        text = files[evidence.source].decode()
    except (KeyError, UnicodeDecodeError):
        return None
    markup = PurePosixPath(evidence.source).suffix.lower() in MARKUP
    if markup and _HEADING_OR_FENCE.match(evidence.quote.strip()):
        return None
    line = _quote_line(text, evidence.quote)
    return evidence.model_copy(update={"line": line}) if line else None


def _quote_line(text: str, quote: str) -> int | None:
    """The line where `quote` occurs, if it is specific enough to show something.

    It must not start or end inside a word. Whole lines always count; a short piece of a line
    must not be one plain word, or be found on many different lines. Whitespace is ignored.
    """
    wanted = " ".join(strip_ansi(quote).split())
    if len(wanted) < MIN_QUOTE:
        return None
    lines = [(n, " ".join(line.split())) for n, line in enumerate(strip_ansi(text).splitlines(), 1)]
    starts: list[int] = []
    numbered: list[tuple[int, str]] = []
    ends: set[int] = set()
    offset = 0
    for number, line in lines:
        if line:
            starts.append(offset)
            numbered.append((number, line))
            ends.add(offset + len(line))
            offset += len(line) + 1
    joined = " ".join(line for _, line in numbered)
    before = r"(?<!\w)" if re.match(r"\w", wanted[0]) else ""
    after = r"(?!\w)" if re.match(r"\w", wanted[-1]) else ""
    found = [m.start() for m in re.finditer(before + re.escape(wanted) + after, joined)]
    if not found:
        return None
    at_lines = [bisect_right(starts, at) - 1 for at in found]
    for at, index in zip(found, at_lines, strict=True):
        if at == starts[index] and at + len(wanted) in ends:
            return numbered[index][0]
    if len(wanted) < LONG_QUOTE:
        different = {numbered[index][1] for index in at_lines}
        if _PLAIN_WORD.fullmatch(wanted) or len(different) > MAX_LINES_WITH_PIECE:
            return None
    return numbered[at_lines[0]][0]


def _verify_diagnosis(
    diagnosis: Diagnosis, ordinals: set[int], outputs: list[str], files: Snapshot
) -> tuple[Diagnosis, list[str]]:
    problems = []
    if diagnosis.root_step not in ordinals:
        problems.append(f"there is no step {diagnosis.root_step}")
    if not diagnosis.evidence:
        problems.append("no evidence was quoted")
    checked = []
    for evidence in diagnosis.evidence:
        if found := _checked(evidence, outputs, files):
            checked.append(found)
        else:
            problems.append(
                f"this quote is not in {evidence.source}, or is too short or common "
                f"to show anything: {evidence.quote[:200]}"
            )
    return diagnosis.model_copy(update={"evidence": checked}), problems


def _unsure(step: int, error: str | None, problems: list[str]) -> Diagnosis:
    reason = error or "; ".join(problems) or "no usable answer"
    return Diagnosis(
        category="unsure",
        summary="The cause could not be determined.",
        explanation=f"The model gave no diagnosis that could be checked: {reason}",
        failing_step=step,
        root_step=step,
        evidence=[],
        confidence="low",
    )
