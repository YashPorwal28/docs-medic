import asyncio
import contextlib
import hmac
import logging
import threading
from collections.abc import AsyncIterator
from typing import Annotated

from docker.errors import DockerException
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from medic_runner import workspace
from medic_runner.sandboxes import CREATED, RUN, SANDBOX, Network, Sandboxes

MAX_UPLOAD_BYTES = 32 * 1024 * 1024
UPLOAD_BODY_S = 60
# The longest allowed command, with every character escaped, is under this.
MAX_JSON_BYTES = 256 * 1024
REAP_EVERY_S = 30

log = logging.getLogger(__name__)


def _not_dots(name: str) -> str:
    if name in (".", ".."):
        raise ValueError("not a directory name")
    return name


FilePath = Annotated[str, Query(max_length=1000, pattern=r"^[^\x00]*$")]


class CreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(pattern=r"^[a-z0-9-]{1,64}$")
    project_dir: Annotated[str, AfterValidator(_not_dots)] = Field(
        pattern=r"^[A-Za-z0-9._-]{1,64}$"
    )
    network: Network


class ExecRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: str = Field(max_length=20_000, pattern=r"^[^\x00]*$")
    mode: workspace.Mode = "foreground"
    timeout_s: int = Field(120, ge=1, le=300)
    ready_timeout_s: int = Field(8, ge=1, le=30)


class Created(BaseModel):
    sandbox_id: str
    workdir: str


class Listed(BaseModel):
    sandbox_id: str
    run_id: str
    created: int


class Guard:
    """Checks the token before any of the body is read, unlike a route dependency,
    and caps every body except the archive upload before it is parsed."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["path"] != "/healthz":
            given = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(given, self.expected):
                await JSONResponse({"detail": "unauthorized"}, 401)(scope, receive, send)
                return
        if scope["method"] == "PUT":  # the upload, which counts its own bytes
            await self.app(scope, receive, send)
            return

        body = bytearray()
        more = True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > MAX_JSON_BYTES:
                await JSONResponse({"detail": "body too large"}, 413)(scope, receive, send)
                return
        buffered: list[Message] = [{"type": "http.request", "body": bytes(body)}]

        async def replay() -> Message:
            return buffered.pop() if buffered else await receive()

        await self.app(scope, replay, send)


def create_app(sandboxes: Sandboxes) -> FastAPI:
    stopping = threading.Event()

    def reaper() -> None:
        while not stopping.wait(REAP_EVERY_S):
            try:
                sandboxes.reap()
            except (DockerException, OSError):
                log.exception("reaping failed, will retry")

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        sandboxes.reap(everything=True)
        threading.Thread(target=reaper, daemon=True).start()
        yield
        stopping.set()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(Guard, token=sandboxes.settings.token)
    # One archive in memory at a time, whatever the number of sandboxes.
    upload_slot = asyncio.Lock()

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/sandboxes", status_code=201)
    def create(body: CreateRequest) -> Created:
        sandbox_id = sandboxes.create(body.run_id, body.project_dir, body.network)
        return Created(sandbox_id=sandbox_id, workdir=f"/workspace/{body.project_dir}")

    @app.get("/sandboxes")
    def index() -> list[Listed]:
        return [
            Listed(
                sandbox_id=c.labels[SANDBOX], run_id=c.labels[RUN], created=int(c.labels[CREATED])
            )
            for c in sandboxes.containers()
        ]

    @app.delete("/sandboxes/{sandbox_id}", status_code=204)
    def delete(sandbox_id: str) -> Response:
        sandboxes.delete(sandbox_id)
        return Response(status_code=204)

    @app.put("/sandboxes/{sandbox_id}/workspace", status_code=204)
    async def upload(sandbox_id: str, request: Request) -> Response:
        too_large = HTTPException(413, "archive is larger than 32 MiB")
        if int(request.headers.get("content-length", 0)) > MAX_UPLOAD_BYTES:
            raise too_large
        container = await asyncio.to_thread(sandboxes.find, sandbox_id)
        with sandboxes.exclusive(sandbox_id):
            async with upload_slot:
                archive = bytearray()
                try:
                    async with asyncio.timeout(UPLOAD_BODY_S):  # or one client stalls all
                        async for chunk in request.stream():
                            archive += chunk
                            if len(archive) > MAX_UPLOAD_BYTES:
                                raise too_large
                except TimeoutError:
                    raise HTTPException(408, "upload took too long") from None
                await asyncio.to_thread(workspace.upload, sandboxes, container, archive)
        return Response(status_code=204)

    @app.post("/sandboxes/{sandbox_id}/exec")
    def execute(sandbox_id: str, body: ExecRequest) -> workspace.ExecResult:
        container = sandboxes.find(sandbox_id)
        limit = body.timeout_s if body.mode == "foreground" else body.ready_timeout_s
        with sandboxes.exclusive(sandbox_id):
            return workspace.execute(sandboxes, container, body.command, body.mode, limit)

    @app.get("/sandboxes/{sandbox_id}/file")
    def file(sandbox_id: str, path: FilePath) -> workspace.FileContent:
        return workspace.read_file(sandboxes, sandboxes.find(sandbox_id), path)

    @app.get("/sandboxes/{sandbox_id}/files")
    def files(sandbox_id: str, path: FilePath = ".") -> workspace.FileList:
        return workspace.list_files(sandboxes, sandboxes.find(sandbox_id), path)

    return app
