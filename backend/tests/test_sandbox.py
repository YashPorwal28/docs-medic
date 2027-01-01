import asyncio
import base64
import contextlib
import socket
from collections.abc import AsyncIterator

import httpx
import pytest
import uvicorn
from fakes import FakeSandboxes, Shell, exited

from docs_medic import db
from docs_medic.fetch import to_tar
from docs_medic.models import ExecResult, Plan, Step
from docs_medic.sandbox import (
    McpSandboxes,
    SandboxError,
    fresh_sandbox,
    replay,
    write_command,
)
from docs_medic.tools_server import create_app


def step(ordinal: int, command: str, **fields: object) -> Step:
    values = {"kind": "command", "file": "README.md", "line_start": 1, "line_end": 1} | fields
    return Step.model_validate({"ordinal": ordinal, "command": command, **values})


async def outcomes(
    shell: Shell, plan: Plan, *, check_expected: bool = True
) -> list[tuple[str, str | None]]:
    sandboxes = FakeSandboxes(shell)
    sandbox_id = await sandboxes.create("r", "app", "none")
    results = replay(sandboxes, sandbox_id, plan, check_expected=check_expected)
    return [(r.outcome, r.reason) async for r in results]


async def test_replay_stops_at_the_first_failure() -> None:
    plan = Plan(
        guide="README.md",
        steps=[
            step(1, "optional-thing", skip="optional"),
            step(2, "server", kind="server"),
            step(3, "greet", expected="hello"),
            step(4, "never"),
        ],
    )

    def shell(box: object, command: str) -> ExecResult:
        if command == "server":
            return exited().model_copy(update={"status": "running", "exit_code": None})
        return exited(0, "goodbye")

    assert await outcomes(shell, plan) == [
        ("skipped", None),
        ("passed", None),
        ("failed", "expected text missing"),
    ]
    baseline = await outcomes(shell, plan, check_expected=False)
    assert [o for o, _ in baseline] == ["skipped", "passed", "passed", "passed"]


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        ("timeout", "timed out"),
        ("output_limit", "printed too much output"),
        ("sandbox_dead", "the sandbox died"),
    ],
)
async def test_replay_failures_without_an_exit_code(status: str, reason: str) -> None:
    plan = Plan(guide="README.md", steps=[step(1, "make")])

    def shell(box: object, command: str) -> ExecResult:
        return ExecResult.model_validate(
            exited().model_dump() | {"status": status, "exit_code": None}
        )

    assert await outcomes(shell, plan) == [("failed", reason)]


async def cancel_twice(task: asyncio.Task[None]) -> None:
    for _ in range(2):
        task.cancel()
        await asyncio.sleep(0.01)


@pytest.mark.parametrize("during", ["create", "destroy"])
async def test_a_second_cancel_does_not_leak_the_sandbox(during: str) -> None:
    sandboxes = FakeSandboxes()

    async def upload(sandbox_id: str, snapshot_id: str) -> None:
        pass

    sandboxes.upload = upload  # type: ignore[method-assign]
    gate = asyncio.Event()
    setattr(sandboxes, f"{during}_gate", gate)

    async def use() -> None:
        plan = Plan(guide="README.md", steps=[])
        async with fresh_sandbox(sandboxes, "r", "s", "app", plan):
            await asyncio.Event().wait()

    task = asyncio.create_task(use())
    if during == "create":
        await sandboxes.creating.wait()
        await cancel_twice(task)
    else:
        await asyncio.sleep(0.01)
        task.cancel()
        await sandboxes.destroying.wait()
        await cancel_twice(task)
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.01)

    assert sandboxes.created == sandboxes.destroyed == ["sbx-0"]


def test_write_step_keeps_guide_text_out_of_the_shell() -> None:
    content = "A='$(whoami)'\n`x` \"y\"\nEOF\n"
    command = write_command(
        step(1, "a b.env", kind="write_file", write_path="a b.env", write_content=content)
    )

    encoded = base64.b64encode(content.encode()).decode()
    assert f"printf %s {encoded} | base64 -d > 'a b.env'" in command
    assert "whoami" not in command


def fake_runner(seen: list[tuple[str, str, bytes]]) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer runner-token"
        path = request.url.path
        seen.append((request.method, path, request.content))
        if path == "/sandboxes":
            return httpx.Response(201, json={"sandbox_id": "sbx-abc", "workdir": "/w"})
        if path.endswith("/exec"):
            return httpx.Response(200, json=exited(0, "hi").model_dump())
        if path.endswith("/file"):
            return httpx.Response(404, json={"detail": "no such path"})
        return httpx.Response(204)

    return httpx.MockTransport(handle)


@contextlib.asynccontextmanager
async def tools_service(
    pool: db.Pool,
    seen: list[tuple[str, str, bytes]],
    transport: httpx.MockTransport | None = None,
) -> AsyncIterator[str]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    async with httpx.AsyncClient(
        transport=transport or fake_runner(seen),
        base_url="http://runner",
        headers={"Authorization": "Bearer runner-token"},
    ) as runner:
        app = create_app("tools-token", runner, pool)
        server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
        task = asyncio.create_task(server.serve())
        while not server.started:  # noqa: ASYNC110 (uvicorn offers no event)
            await asyncio.sleep(0.02)
        try:
            yield f"http://127.0.0.1:{port}/mcp"
        finally:
            server.should_exit = True
            await task


@pytest.mark.db
async def test_tools_service_round_trip(pool: db.Pool) -> None:
    await db.insert_snapshot(pool, "s1", "fixture:x", None, to_tar({"a.txt": b"a"}))
    seen: list[tuple[str, str, bytes]] = []
    async with tools_service(pool, seen) as url:
        client = McpSandboxes(url, "tools-token")
        sandbox_id = await client.create("run1", "app", "none")
        await client.upload(sandbox_id, "s1")
        assert (await client.run(sandbox_id, "echo hi")).output == "hi"
        with pytest.raises(SandboxError, match="404"):
            await client.read_file(sandbox_id, "missing")
        with pytest.raises(SandboxError, match="invalid sandbox id"):
            await client.destroy("sbx-x/y")
        await client.destroy(sandbox_id)

    assert [(method, path) for method, path, _ in seen] == [
        ("POST", "/sandboxes"),
        ("PUT", "/sandboxes/sbx-abc/workspace"),
        ("POST", "/sandboxes/sbx-abc/exec"),
        ("GET", "/sandboxes/sbx-abc/file"),
        ("DELETE", "/sandboxes/sbx-abc"),
    ]
    assert seen[1][2] == to_tar({"a.txt": b"a"})


@pytest.mark.db
async def test_tools_service_refuses_strangers(pool: db.Pool) -> None:
    seen: list[tuple[str, str, bytes]] = []
    async with tools_service(pool, seen) as url:
        with pytest.raises(SandboxError):
            await McpSandboxes(url, "wrong").create("run1", "app", "none")
        async with httpx.AsyncClient(trust_env=False) as http:
            assert (await http.post(url, json={})).status_code == 401
            headers = {"Authorization": "Bearer tools-token"}
            rebound = await http.post(url, json={}, headers=headers | {"Host": "evil.test"})
            assert rebound.status_code == 421
            cross = await http.post(url, json={}, headers=headers | {"Origin": "http://evil.test"})
            assert cross.status_code == 403
    assert seen == []


@pytest.mark.db
async def test_a_sandbox_whose_creation_timed_out_is_removed(pool: db.Pool) -> None:
    deleted: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            raise httpx.ReadTimeout("slow", request=request)
        if request.method == "GET":
            listed = [("sbx-mine", "run1"), ("sbx-other", "run2")]
            return httpx.Response(
                200, json=[{"sandbox_id": s, "run_id": r, "created": 0} for s, r in listed]
            )
        deleted.append(request.url.path)
        return httpx.Response(204)

    async with tools_service(pool, [], httpx.MockTransport(handle)) as url:
        with pytest.raises(SandboxError, match="ReadTimeout"):
            await McpSandboxes(url, "tools-token").create("run1", "app", "none")

    assert deleted == ["/sandboxes/sbx-mine"]
