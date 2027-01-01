"""The real server process, stopped while a client is watching a run."""

import asyncio
import os
import signal
import socket
import sys

import httpx
import pytest

from docs_medic import db
from docs_medic.models import RunRequest

pytestmark = pytest.mark.db


async def test_a_watcher_does_not_block_shutdown(pool: db.Pool, database_url: str) -> None:
    request = RunRequest.model_validate({"source": {"kind": "fixture", "fixture_id": "a-1"}})
    await db.create_run(pool, "r1", "App", request, "scripted", owner="api")
    await db.update_run(pool, "r1", status="awaiting_approval")
    await db.append_event(pool, "r1", "status", {"status": "awaiting_approval"})
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    environment = os.environ | {
        "DATABASE_URL": database_url,
        "APP_TOKEN": "app-token",
        "TOOLS_TOKEN": "tools-token",
        "API_PORT": str(port),
        "OPENAI_API_KEY": "",
    }
    server = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        # The test database was migrated by the fixture, so the server has nothing to apply.
        "from docs_medic.api import main; main()",
        env=environment,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", trust_env=False
        ) as client:
            for _ in range(200):
                try:
                    await client.get("/healthz")
                    break
                except httpx.ConnectError:
                    await asyncio.sleep(0.05)
            async with client.stream("GET", "/api/runs/r1/events") as stream:
                # Kept in a name: a collected iterator would close the connection by itself.
                lines = stream.aiter_lines()
                await anext(lines)
                server.send_signal(signal.SIGTERM)
                _, errors = await asyncio.wait_for(server.communicate(), 15)
    finally:
        if server.returncode is None:
            server.kill()
            await server.wait()

    # Printed only after the lifespan's own shutdown, which removes sandboxes, has run.
    assert b"Application shutdown complete" in errors
