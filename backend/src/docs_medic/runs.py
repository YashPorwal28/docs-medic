"""Starting, cancelling and resuming runs inside the API process."""

import asyncio
import logging
import uuid
from collections.abc import Callable
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command

from docs_medic import db
from docs_medic.fetch import FetchError
from docs_medic.graph import Deps, RunGraph
from docs_medic.guide import GuideError
from docs_medic.llm import LLM, LlmError
from docs_medic.llm.pricing import UnknownModel
from docs_medic.models import FixtureSource, RunRequest, RunStatus, RunSummary
from docs_medic.sandbox import SandboxError

MAX_PENDING_RUNS = 10
RESTARTED = "the API restarted while this run was in progress"
# Marks the rows this service started; evals keep theirs in the same table.
OWNER = "api"
# Their messages are written for the person who started the run.
_SHOWN = (FetchError, GuideError, LlmError, UnknownModel)

log = logging.getLogger(__name__)

# Takes the fixture id, which only the scripted provider uses, to pick its script.
MakeLlm = Callable[[str | None], LLM]


class TooManyRuns(Exception):
    pass


class WrongStatus(Exception):
    pass


class Runs:
    def __init__(
        self, deps: Deps, checkpointer: BaseCheckpointSaver[str], make_llm: MakeLlm
    ) -> None:
        self.deps = deps
        self.checkpointer = checkpointer
        self.make_llm = make_llm
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._slots = asyncio.Semaphore(deps.settings.max_concurrent_runs)
        self._starting = asyncio.Lock()

    async def recover(self) -> None:
        """Runs cut off by a restart cannot continue; runs awaiting approval can."""
        for run_id in await db.interrupted_runs(self.deps.pool, OWNER):
            await self._finish(run_id, "failed", RESTARTED)

    async def start(self, request: RunRequest, title: str) -> RunSummary:
        async with self._starting:
            if await db.count_active_runs(self.deps.pool, OWNER) >= MAX_PENDING_RUNS:
                raise TooManyRuns
            run_id = uuid.uuid4().hex[:12]
            provider = self.deps.settings.provider
            summary = await db.create_run(
                self.deps.pool, run_id, title, request, provider, owner=OWNER
            )
        task = asyncio.create_task(self._run(run_id, request))
        self._tasks[run_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(run_id, None))
        return summary

    async def wait(self, run_id: str) -> None:
        if task := self._tasks.get(run_id):
            await asyncio.wait([task])

    async def decide(self, run_id: str, decision: str, note: str | None) -> None:
        claimed = await db.update_run(
            self.deps.pool, run_id, status="running", expect_status="awaiting_approval"
        )
        if not claimed:
            raise WrongStatus("the run is not waiting for approval")
        await db.append_event(
            self.deps.pool,
            run_id,
            "status",
            {"status": "running", "decision": decision, "note": note},
        )
        await self._advance(run_id, self._graph(run_id, None), Command(resume=decision))

    async def cancel(self, run_id: str) -> None:
        """Cancelling a run that is already cancelled, or being cancelled, is not an error."""
        if await db.finish_run(
            self.deps.pool, run_id, "cancelled", expect_status="awaiting_approval"
        ):
            return
        if task := self._tasks.get(run_id):
            # A second request must not interrupt the cleanup the first one started.
            if not task.cancelling():
                task.cancel()
            await asyncio.wait([task])
            await self._finish(run_id, "cancelled")
        run = await db.get_run(self.deps.pool, run_id)
        assert run
        if run.status != "cancelled":
            raise WrongStatus("the run is not in progress")

    async def shutdown(self) -> None:
        tasks = dict(self._tasks)
        for task in tasks.values():
            if not task.cancelling():
                task.cancel()
        if tasks:
            await asyncio.wait(tasks.values())
        for run_id in await db.interrupted_runs(self.deps.pool, OWNER):
            await self._finish(run_id, "failed", RESTARTED)

    def _graph(self, run_id: str, fixture_id: str | None) -> RunGraph:
        return RunGraph(self.deps, run_id, lambda: self.make_llm(fixture_id), self.checkpointer)

    async def _run(self, run_id: str, request: RunRequest) -> None:
        async with self._slots:
            source = request.source
            fixture_id = source.fixture_id if isinstance(source, FixtureSource) else None
            await db.update_run(self.deps.pool, run_id, status="running")
            await db.append_event(self.deps.pool, run_id, "status", {"status": "running"})
            state = {"request": request.model_dump(mode="json")}
            await self._advance(run_id, self._graph(run_id, fixture_id), state)

    async def _advance(self, run_id: str, run: RunGraph, value: Any) -> None:
        """Invoke the graph until it ends or waits for a person, and record which."""
        try:
            try:
                state = await run.graph.ainvoke(value, run.config)
            finally:
                await run.close()
        except Exception as error:
            # The boundary of a background run: whatever broke, the run must not stay "running".
            log.exception("run %s failed", run_id)
            await self._finish(run_id, "failed", _shown(error))
            return
        if "__interrupt__" in state:
            await db.update_run(self.deps.pool, run_id, status="awaiting_approval")
            await db.append_event(self.deps.pool, run_id, "status", {"status": "awaiting_approval"})
        else:
            await self._finish(run_id, state["status"])

    async def _finish(self, run_id: str, status: RunStatus, error: str | None = None) -> None:
        await db.finish_run(self.deps.pool, run_id, status, error)


def _shown(error: Exception) -> str:
    """Run errors are readable without a token, so anything unexpected stays in the log."""
    if isinstance(error, _SHOWN):
        return str(error)[:1000]
    if isinstance(error, SandboxError):
        return "the sandbox service failed; see the API log"
    return "internal error; see the API log"
