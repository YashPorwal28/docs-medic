"""MCP server for sandbox work. It is the only service that talks to the runner."""

import contextlib
import hmac
from typing import Any, Literal

import httpx
import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from docs_medic import db, retrieval
from docs_medic.models import ExecResult
from docs_medic.settings import Settings

# Longer than the runner's longest command (300 s) plus its grace period.
RUNNER_TIMEOUT_S = 330
ALLOWED_HOSTS = ["tools:8200", "127.0.0.1:*", "localhost:*"]


class Created(BaseModel):
    sandbox_id: str


class Done(BaseModel):
    ok: bool = True


class FileText(BaseModel):
    content: str
    truncated: bool


class Listing(BaseModel):
    files: list[str]


class Found(BaseModel):
    path: str
    start_line: int
    end_line: int
    content: str


class SearchResult(BaseModel):
    chunks: list[Found]


class BearerAuth:
    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            return
        if scope["path"] == "/healthz":
            await JSONResponse({"ok": True})(scope, receive, send)
            return
        given = dict(scope["headers"]).get(b"authorization", b"")
        if not hmac.compare_digest(given, self.expected):
            await JSONResponse({"detail": "unauthorized"}, 401)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def create_app(token: str, runner: httpx.AsyncClient, pool: db.Pool) -> ASGIApp:
    """`runner` carries the runner's base URL and token."""
    server = MCPServer("docs-medic-tools")

    async def call(method: str, url: str, **options: Any) -> httpx.Response:
        try:
            response = await runner.request(method, url, **options)
        except httpx.HTTPError as error:
            raise ToolError(f"runner unreachable: {type(error).__name__}") from error
        if response.is_error:
            raise ToolError(f"runner returned {response.status_code}: {response.text[:300]}")
        return response

    def url(sandbox_id: str, suffix: str = "") -> str:
        if not sandbox_id.startswith("sbx-") or not sandbox_id[4:].isalnum():
            raise ToolError("invalid sandbox id")
        return f"/sandboxes/{sandbox_id}{suffix}"

    async def remove_sandboxes_of(run_id: str) -> None:
        """A run has at most one sandbox at a time."""
        for sandbox in (await call("GET", "/sandboxes")).json():
            if sandbox["run_id"] == run_id:
                await call("DELETE", url(sandbox["sandbox_id"]))

    @server.tool()
    async def create_sandbox(
        run_id: str, project_dir: str, network: Literal["none", "registry"]
    ) -> Created:
        body = {"run_id": run_id, "project_dir": project_dir, "network": network}
        try:
            response = await call("POST", "/sandboxes", json=body)
        except ToolError as error:
            # With no answer the runner may still have made it, and nobody has its id.
            if isinstance(error.__cause__, httpx.TransportError):
                with contextlib.suppress(ToolError):
                    await remove_sandboxes_of(run_id)
            raise
        return Created.model_validate(response.json())

    @server.tool()
    async def upload_snapshot(sandbox_id: str, snapshot_id: str) -> Done:
        """Unpack a stored repository snapshot into the sandbox workspace."""
        tar = await db.get_snapshot_tar(pool, snapshot_id)
        if tar is None:
            raise ToolError("no such snapshot")
        await call("PUT", url(sandbox_id, "/workspace"), content=tar)
        return Done()

    @server.tool()
    async def run_command(
        sandbox_id: str,
        command: str,
        mode: Literal["foreground", "background"] = "foreground",
        timeout_s: int = 120,
        ready_timeout_s: int = 8,
    ) -> ExecResult:
        body = {
            "command": command,
            "mode": mode,
            "timeout_s": timeout_s,
            "ready_timeout_s": ready_timeout_s,
        }
        response = await call("POST", url(sandbox_id, "/exec"), json=body)
        return ExecResult.model_validate(response.json())

    @server.tool()
    async def read_file(sandbox_id: str, path: str) -> FileText:
        response = await call("GET", url(sandbox_id, "/file"), params={"path": path})
        return FileText.model_validate(response.json())

    @server.tool()
    async def list_files(sandbox_id: str, path: str = ".") -> Listing:
        response = await call("GET", url(sandbox_id, "/files"), params={"path": path})
        return Listing.model_validate(response.json())

    @server.tool()
    async def search_docs(
        snapshot_id: str, query: str, vector: list[float] | None = None
    ) -> SearchResult:
        """`vector` is the query's embedding; this service has no model key to make one."""
        chunks = await retrieval.search(pool, snapshot_id, query[:500], vector=vector)
        return SearchResult(chunks=[Found(**vars(chunk)) for chunk in chunks])

    @server.tool()
    async def destroy_sandbox(sandbox_id: str) -> Done:
        await call("DELETE", url(sandbox_id))
        return Done()

    app = server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=ALLOWED_HOSTS, allowed_origins=[]
        ),
    )
    return BearerAuth(app, token)


async def serve(settings: Settings) -> None:
    if not (settings.tools_token and settings.runner_token and settings.database_url):
        raise SystemExit("TOOLS_TOKEN, RUNNER_TOKEN and DATABASE_URL must be set")
    pool = await db.open_pool(settings.database_url.get_secret_value())
    await db.migrate(pool)
    headers = {"Authorization": f"Bearer {settings.runner_token.get_secret_value()}"}
    async with httpx.AsyncClient(
        base_url=settings.runner_url, headers=headers, timeout=RUNNER_TIMEOUT_S, trust_env=False
    ) as runner:
        app = create_app(settings.tools_token.get_secret_value(), runner, pool)
        config = uvicorn.Config(app, host=settings.tools_host, port=settings.tools_port)
        await uvicorn.Server(config).serve()
    await pool.close()


if __name__ == "__main__":
    import asyncio

    asyncio.run(serve(Settings()))
