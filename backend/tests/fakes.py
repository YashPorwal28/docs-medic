"""An in-memory sandbox and a model that says what a test tells it to."""

import asyncio
import json
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from docs_medic import db
from docs_medic.fetch import Snapshot, from_tar
from docs_medic.llm import LlmError, Tier, Tool
from docs_medic.models import ExecResult, LlmCall


def exited(code: int = 0, output: str = "") -> ExecResult:
    return ExecResult(
        status="exited", exit_code=code, output=output, truncated=False, duration_ms=1
    )


class Box:
    def __init__(self) -> None:
        self.files: Snapshot = {}
        self.commands: list[str] = []


Shell = Callable[[Box, str], ExecResult]


def app_shell(box: Box, command: str) -> ExecResult:
    """pytest only exists once the dev extra has been installed."""
    if command == "pytest -q":
        if 'pip install -e ".[dev]"' not in box.commands:
            return exited(127, "bash: pytest: command not found")
        return exited(0, "3 passed")
    return exited()


class FakeSandboxes:
    def __init__(self, shell: Shell = app_shell) -> None:
        self.shell = shell
        self.pool: db.Pool | None = None
        self.live: dict[str, Box] = {}
        self.created: list[str] = []
        self.destroyed: list[str] = []
        self.block_on: str | None = None
        self.blocked = asyncio.Event()
        # Set to an unset event to make create or destroy wait for it.
        self.create_gate: asyncio.Event | None = None
        self.destroy_gate: asyncio.Event | None = None
        self.creating = asyncio.Event()
        self.destroying = asyncio.Event()

    async def create(self, run_id: str, project_dir: str, network: str) -> str:
        self.creating.set()
        if self.create_gate:
            await self.create_gate.wait()
        sandbox_id = f"sbx-{len(self.created)}"
        self.created.append(sandbox_id)
        self.live[sandbox_id] = Box()
        return sandbox_id

    async def upload(self, sandbox_id: str, snapshot_id: str) -> None:
        assert self.pool
        tar = await db.get_snapshot_tar(self.pool, snapshot_id)
        assert tar is not None
        self.live[sandbox_id].files = from_tar(tar)

    async def run(
        self, sandbox_id: str, command: str, *, background: bool = False, timeout_s: int = 300
    ) -> ExecResult:
        if command == self.block_on:
            self.blocked.set()
            await asyncio.Event().wait()
        box = self.live[sandbox_id]
        result = self.shell(box, command)
        box.commands.append(command)
        return result

    async def read_file(self, sandbox_id: str, path: str) -> str:
        return self.live[sandbox_id].files[path].decode()

    async def list_files(self, sandbox_id: str, path: str) -> str:
        return "\n".join(self.live[sandbox_id].files)

    async def search_docs(
        self, snapshot_id: str, query: str, vector: list[float] | None = None
    ) -> str:
        return ""

    async def destroy(self, sandbox_id: str) -> None:
        self.destroying.set()
        if self.destroy_gate:
            await self.destroy_gate.wait()
        self.destroyed.append(sandbox_id)
        self.live.pop(sandbox_id, None)


class FakeLLM:
    def __init__(self, answers: dict[str, list[Any]] | None = None) -> None:
        self.answers = {task: list(items) for task, items in (answers or {}).items()}
        self.calls: list[LlmCall] = []
        self.prompts: list[tuple[str, Tier, str]] = []
        self.tool_names: set[str] = set()

    async def structured[T: BaseModel](
        self, task: str, system: str, user: str, schema: type[T], tier: Tier
    ) -> tuple[T, LlmCall]:
        answer, calls = await self.with_tools(task, system, user, [], schema, tier, 0)
        return answer, calls[0]

    async def with_tools[T: BaseModel](
        self,
        task: str,
        system: str,
        user: str,
        tools: list[Tool],
        schema: type[T],
        tier: Tier,
        max_calls: int,
    ) -> tuple[T, list[LlmCall]]:
        self.prompts.append((task, tier, f"{system}\n{user}"))
        self.tool_names |= {tool.name for tool in tools}
        if not self.answers.get(task):
            raise LlmError(f"no answer for {task}")
        answer = self.answers[task].pop(0)
        if isinstance(answer, Exception):
            raise answer
        call = LlmCall(
            node=task, model="fake", tier=tier, input_tokens=10, output_tokens=5,
            cost_usd=0.001, latency_ms=1, status="ok",
        )  # fmt: skip
        self.calls.append(call)
        return schema.model_validate(json.loads(json.dumps(answer))), [call]
