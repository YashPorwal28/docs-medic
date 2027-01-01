"""Running guide steps in a throwaway sandbox, through the tools service."""

import asyncio
import base64
import contextlib
import shlex
from collections.abc import AsyncIterator
from typing import Any, Protocol

import httpx2
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp_types import TextContent

from docs_medic.expectations import matches
from docs_medic.models import ExecResult, GoalCheck, Plan, Step, StepResult

COMMAND_TIMEOUT_S = 300
GOAL_TIMEOUT_S = 60
READY_TIMEOUT_S = 20
MAX_COMMAND_CHARS = 20_000
# Longer than the runner's longest command plus its own grace period.
CALL_TIMEOUT_S = 360


class SandboxError(Exception):
    pass


class Sandboxes(Protocol):
    async def create(self, run_id: str, project_dir: str, network: str) -> str: ...
    async def upload(self, sandbox_id: str, snapshot_id: str) -> None: ...
    async def run(
        self,
        sandbox_id: str,
        command: str,
        *,
        background: bool = False,
        timeout_s: int = COMMAND_TIMEOUT_S,
    ) -> ExecResult: ...
    async def read_file(self, sandbox_id: str, path: str) -> str: ...
    async def list_files(self, sandbox_id: str, path: str) -> str: ...
    async def search_docs(
        self, snapshot_id: str, query: str, vector: list[float] | None = None
    ) -> str: ...
    async def destroy(self, sandbox_id: str) -> None: ...


class McpSandboxes:
    """One MCP connection per call, so that no connection is tied to a graph node's task."""

    def __init__(self, url: str, token: str) -> None:
        self.url = url
        self._headers = {"Authorization": f"Bearer {token}"}

    async def _call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            async with (
                httpx2.AsyncClient(headers=self._headers, timeout=CALL_TIMEOUT_S) as http,
                Client(
                    streamable_http_client(self.url, http_client=http),
                    read_timeout_seconds=CALL_TIMEOUT_S,
                ) as client,
            ):
                result = await client.call_tool(tool, arguments)
        except Exception as error:
            raise SandboxError(f"tools service call {tool} failed: {error}") from error
        if result.is_error:
            text = " ".join(c.text for c in result.content if isinstance(c, TextContent))
            raise SandboxError(text)
        assert result.structured_content is not None
        content: dict[str, Any] = result.structured_content
        return content

    async def create(self, run_id: str, project_dir: str, network: str) -> str:
        arguments = {"run_id": run_id, "project_dir": project_dir, "network": network}
        return str((await self._call("create_sandbox", arguments))["sandbox_id"])

    async def upload(self, sandbox_id: str, snapshot_id: str) -> None:
        await self._call("upload_snapshot", {"sandbox_id": sandbox_id, "snapshot_id": snapshot_id})

    async def run(
        self,
        sandbox_id: str,
        command: str,
        *,
        background: bool = False,
        timeout_s: int = COMMAND_TIMEOUT_S,
    ) -> ExecResult:
        arguments = {
            "sandbox_id": sandbox_id,
            "command": command,
            "mode": "background" if background else "foreground",
            "timeout_s": timeout_s,
            "ready_timeout_s": READY_TIMEOUT_S,
        }
        return ExecResult.model_validate(await self._call("run_command", arguments))

    async def read_file(self, sandbox_id: str, path: str) -> str:
        arguments = {"sandbox_id": sandbox_id, "path": path}
        return str((await self._call("read_file", arguments))["content"])

    async def list_files(self, sandbox_id: str, path: str) -> str:
        arguments = {"sandbox_id": sandbox_id, "path": path}
        return "\n".join((await self._call("list_files", arguments))["files"])

    async def search_docs(
        self, snapshot_id: str, query: str, vector: list[float] | None = None
    ) -> str:
        arguments = {"snapshot_id": snapshot_id, "query": query, "vector": vector}
        chunks = (await self._call("search_docs", arguments))["chunks"]
        return "\n\n".join(f"{c['path']}:{c['start_line']}\n{c['content']}" for c in chunks)

    async def destroy(self, sandbox_id: str) -> None:
        await self._call("destroy_sandbox", {"sandbox_id": sandbox_id})


async def _to_completion[T](work: asyncio.Future[T]) -> T:
    """Wait for `work` however often the caller is cancelled, then pass the cancellation on."""
    cancelled: asyncio.CancelledError | None = None
    while not work.done():
        try:
            await asyncio.wait([work])
        except asyncio.CancelledError as error:
            cancelled = error
    if cancelled:
        raise cancelled
    return work.result()


async def destroy_sandbox(sandboxes: Sandboxes, sandbox_id: str) -> None:
    """Removal that a second cancel cannot interrupt."""
    await _to_completion(asyncio.ensure_future(sandboxes.destroy(sandbox_id)))


async def open_sandbox(
    sandboxes: Sandboxes,
    run_id: str,
    snapshot_id: str,
    project_dir: str,
    plan: Plan,
) -> str:
    """A new sandbox with the snapshot in it. The caller must destroy it."""
    creating = asyncio.ensure_future(sandboxes.create(run_id, project_dir, plan.network))
    try:
        sandbox_id = await _to_completion(creating)
    except asyncio.CancelledError:
        # It may have come into being all the same; its id is needed to remove it.
        if not creating.cancelled() and creating.exception() is None:
            await destroy_sandbox(sandboxes, creating.result())
        raise
    try:
        await sandboxes.upload(sandbox_id, snapshot_id)
        if not plan.starts_in_project:
            await sandboxes.run(sandbox_id, "cd /workspace")
    except BaseException:
        await destroy_sandbox(sandboxes, sandbox_id)
        raise
    return sandbox_id


@contextlib.asynccontextmanager
async def fresh_sandbox(
    sandboxes: Sandboxes, run_id: str, snapshot_id: str, project_dir: str, plan: Plan
) -> AsyncIterator[str]:
    sandbox_id = await open_sandbox(sandboxes, run_id, snapshot_id, project_dir, plan)
    try:
        yield sandbox_id
    finally:
        await destroy_sandbox(sandboxes, sandbox_id)


async def replay(
    sandboxes: Sandboxes, sandbox_id: str, plan: Plan, *, check_expected: bool = True
) -> AsyncIterator[StepResult]:
    """Run the plan in order and stop after the first failure.

    `check_expected=False` judges by exit status alone, as the no-LLM baseline does.
    """
    for step in plan.steps:
        result = await _run_step(sandboxes, sandbox_id, step, check_expected)
        yield result
        if result.outcome == "failed":
            return


async def check_goal(
    sandboxes: Sandboxes, sandbox_id: str, goal: GoalCheck
) -> tuple[bool, ExecResult]:
    result = await sandboxes.run(sandbox_id, goal.command, timeout_s=GOAL_TIMEOUT_S)
    met = result.status == "exited" and result.exit_code == 0
    return met and (goal.contains is None or goal.contains in result.output), result


def write_command(step: Step) -> str:
    assert step.write_path is not None and step.write_content is not None
    path = shlex.quote(step.write_path)
    content = base64.b64encode(step.write_content.encode()).decode()
    return f'mkdir -p -- "$(dirname -- {path})" && printf %s {content} | base64 -d > {path}'


async def _run_step(
    sandboxes: Sandboxes, sandbox_id: str, step: Step, check_expected: bool
) -> StepResult:
    if step.skip is not None:
        return StepResult(step=step, outcome="skipped")
    command = write_command(step) if step.kind == "write_file" else step.command
    if len(command) > MAX_COMMAND_CHARS:
        return StepResult(step=step, outcome="failed", reason="too long to run")
    result = await sandboxes.run(sandbox_id, command, background=step.kind == "server")
    reason = _failure(step, result, check_expected)
    return StepResult(
        step=step, outcome="failed" if reason else "passed", reason=reason, result=result
    )


def _failure(step: Step, result: ExecResult, check_expected: bool) -> str | None:
    if result.status == "timeout":
        return "timed out"
    if result.status == "output_limit":
        return "printed too much output"
    if result.status == "sandbox_dead":
        return "the sandbox died"
    if result.status == "exited" and result.exit_code != 0:
        return f"exit code {result.exit_code}"
    if check_expected and step.expected and not matches(step.expected, result.output):
        return "expected text missing"
    return None
