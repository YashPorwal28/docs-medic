"""The HTTP API the web app uses."""

import asyncio
import contextlib
import hmac
import json
import logging
import re
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from docs_medic import db, export
from docs_medic.fetch import FetchError, list_fixtures, load_fixture, parse_github_url
from docs_medic.graph import Deps
from docs_medic.llm import PROVIDER_LABEL, make_llm
from docs_medic.models import TERMINAL, FixtureSource, RunDetail, RunRequest, RunSummary
from docs_medic.runs import MakeLlm, Runs, TooManyRuns, WrongStatus
from docs_medic.sandbox import McpSandboxes, Sandboxes
from docs_medic.settings import Settings

MAX_BODY_BYTES = 16 * 1024
POLL_S = 0.5
HEARTBEAT_S = 15
# Event streams stay open as long as a run does, so shutting down cannot wait for them.
SHUTDOWN_GRACE_S = 5


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=2000)


class Guard:
    """Token and size checks on every POST, before the body is parsed."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return
        given = dict(scope["headers"]).get(b"authorization", b"")
        if not hmac.compare_digest(given, self.expected):
            await JSONResponse({"detail": "unauthorized"}, 401)(scope, receive, send)
            return
        body = bytearray()
        more = True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > MAX_BODY_BYTES:
                await JSONResponse({"detail": "request body too large"}, 413)(scope, receive, send)
                return
        replayed = False

        async def buffered() -> Message:
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, buffered, send)


def create_app(
    settings: Settings, *, sandboxes: Sandboxes | None = None, llm: MakeLlm | None = None
) -> FastAPI:
    """`sandboxes` and `llm` replace the real ones in tests."""
    if not (settings.app_token and settings.database_url):
        raise SystemExit("APP_TOKEN and DATABASE_URL must be set")
    database_url = settings.database_url.get_secret_value()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool = await db.open_pool(database_url)
        await db.migrate(pool)
        checkpointer = AsyncPostgresSaver(pool)
        await checkpointer.setup()
        client = sandboxes
        if client is None:
            if not settings.tools_token:
                raise SystemExit("TOOLS_TOKEN must be set")
            client = McpSandboxes(settings.tools_url, settings.tools_token.get_secret_value())
        cache = db.PgResponseCache(pool)
        factory = llm or (lambda case_id: make_llm(settings, case_id=case_id, cache=cache))
        app.state.pool = pool
        app.state.runs = Runs(Deps(pool, client, settings), checkpointer, factory)
        await app.state.runs.recover()
        try:
            yield
        finally:
            await app.state.runs.shutdown()
            await pool.close()

    app = FastAPI(lifespan=lifespan, title="Docs Medic")
    app.add_middleware(Guard, token=settings.app_token.get_secret_value())
    # A page on another site can point its own name at 127.0.0.1; refuse names we do not use.
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=settings.api_allowed_hosts, www_redirect=False
    )

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError) -> JSONResponse:
        detail = "; ".join(
            f"{'.'.join(str(part) for part in e['loc'][1:])}: {e['msg']}" for e in error.errors()
        )
        return JSONResponse({"detail": detail}, 422)

    def pool(request: Request) -> db.Pool:
        value: db.Pool = request.app.state.pool
        return value

    def runs(request: Request) -> Runs:
        value: Runs = request.app.state.runs
        return value

    Database = Annotated[db.Pool, Depends(pool)]
    Running = Annotated[Runs, Depends(runs)]

    async def run_or_404(run_id: str, database: Database) -> RunDetail:
        run = None
        if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id):
            run = await db.get_run(database, run_id)
        if run is None:
            raise HTTPException(404, "no such run")
        return run

    Run = Annotated[RunDetail, Depends(run_or_404)]

    @app.get("/healthz")
    async def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/meta")
    async def meta() -> dict[str, Any]:
        scripted = settings.provider == "scripted"
        return {
            "provider": settings.provider,
            "provider_label": PROVIDER_LABEL if scripted else "OpenAI",
            "models": None
            if scripted
            else {
                "cheap": settings.llm_cheap_model,
                "strong": settings.llm_strong_model,
                "embedding": settings.embedding_model,
            },
            "max_cost_usd": settings.max_cost_usd,
        }

    @app.get("/api/fixtures")
    def fixtures() -> list[dict[str, Any]]:
        scripted = settings.benchmark_dir / "scripted"
        return [
            {
                "id": f.id,
                "title": f.title,
                "project": f.project,
                "language": f.language,
                "blurb": f.blurb,
                "scripted": (scripted / f"{f.id}.json").is_file(),
            }
            for f in list_fixtures(settings.benchmark_dir)
        ]

    @app.post("/api/runs", status_code=202)
    async def start(body: RunRequest, running: Running) -> RunSummary:
        try:
            if isinstance(body.source, FixtureSource):
                title = load_fixture(settings.benchmark_dir, body.source.fixture_id).title
            else:
                owner, repo, _ = parse_github_url(body.source.url)
                title = f"{owner}/{repo}"
        except FetchError as error:
            raise HTTPException(422, str(error)) from None
        try:
            return await running.start(body, title)
        except TooManyRuns:
            raise HTTPException(429, "too many runs are already queued") from None

    @app.get("/api/runs")
    async def index(database: Database) -> list[RunSummary]:
        return await db.list_runs(database)

    @app.get("/api/runs/{run_id}")
    async def detail(run: Run) -> RunDetail:
        return run

    @app.get("/api/runs/{run_id}/events")
    async def events(
        run: Run,
        database: Database,
        last_event_id: Annotated[str | None, Header()] = None,
    ) -> StreamingResponse:
        seen = last_event_id or ""
        after = int(seen) if seen.isdecimal() and len(seen) < 19 else 0
        return StreamingResponse(
            _events(database, run.id, after),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/runs/{run_id}/decision")
    async def decide(body: Decision, run: Run, running: Running, database: Database) -> RunDetail:
        try:
            await running.decide(run.id, body.decision, body.note)
        except WrongStatus as error:
            raise HTTPException(409, str(error)) from None
        return await run_or_404(run.id, database)

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel(run: Run, running: Running, database: Database) -> RunDetail:
        try:
            await running.cancel(run.id)
        except WrongStatus as error:
            raise HTTPException(409, str(error)) from None
        return await run_or_404(run.id, database)

    def approved(run: Run) -> RunDetail:
        if run.status != "approved":
            raise HTTPException(409, "the run has not been approved")
        return run

    Approved = Annotated[RunDetail, Depends(approved)]

    @app.get("/api/runs/{run_id}/export/patch", response_class=PlainTextResponse)
    async def patch(run: Approved) -> str:
        return export.patch_text(run)

    @app.get("/api/runs/{run_id}/export/pr", response_class=PlainTextResponse)
    async def pr(run: Approved) -> str:
        return export.pr_text(run)

    @app.get("/api/benchmarks")
    def benchmarks() -> list[dict[str, Any]]:
        results = sorted((settings.benchmark_dir / "results").glob("*.json"))
        files = [{"name": path.stem, "result": json.loads(path.read_text())} for path in results]
        for file in files:
            if file["result"]["split"] == "heldout":
                del file["result"]["rows"]  # they would show what to tune for
        return files

    return app


async def _events(pool: db.Pool, run_id: str, after: int) -> AsyncIterator[str]:
    """Poll the event table. Ends with the `done` event; awaiting approval is not the end."""
    quiet = 0.0
    finished = False
    while True:
        events = await db.events_after(pool, run_id, after)
        for event in events:
            after = event.seq
            yield f"id: {event.seq}\nevent: {event.type}\ndata: {event.model_dump_json()}\n\n"
            if event.type == "done":
                return
        if not events:
            # A client that reconnects after `done` would otherwise wait for ever. One more
            # poll after seeing a terminal status picks up an event written just after it.
            if finished:
                return
            run = await db.get_run(pool, run_id)
            finished = run is None or run.status in TERMINAL
            quiet += POLL_S
            if quiet >= HEARTBEAT_S:
                quiet = 0
                yield ": ping\n\n"
        await asyncio.sleep(POLL_S)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    settings = Settings()
    uvicorn.run(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
        timeout_graceful_shutdown=SHUTDOWN_GRACE_S,
    )


if __name__ == "__main__":
    main()
