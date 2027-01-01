"""Postgres access. Run state the API serves lives here; LangGraph keeps its own tables."""

from pathlib import Path
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic_core import to_jsonable_python

from docs_medic.models import (
    TERMINAL,
    LlmCall,
    NodeTrace,
    RunDetail,
    RunEvent,
    RunRequest,
    RunStatus,
    RunSummary,
    StepResult,
)

Pool = AsyncConnectionPool[AsyncConnection[DictRow]]

MIGRATIONS = Path(__file__).parent / "migrations"
_MIGRATION_LOCK = 4_711_001


async def open_pool(url: str) -> Pool:
    """Autocommit and dict rows are also what the LangGraph Postgres checkpointer needs."""
    pool: Pool = AsyncConnectionPool(
        url,
        connection_class=AsyncConnection[DictRow],
        kwargs={"autocommit": True, "row_factory": dict_row},
        max_size=10,
        open=False,
    )
    await pool.open(wait=True, timeout=30)
    return pool


async def migrate(pool: Pool) -> None:
    async with pool.connection() as conn, conn.transaction():
        # Several services start at once; only one may apply a file.
        await conn.execute("SELECT pg_advisory_xact_lock(%s)", [_MIGRATION_LOCK])
        await conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY)")
        done = {
            row["name"]
            for row in await (await conn.execute("SELECT name FROM schema_migrations")).fetchall()
        }
        for file in sorted(MIGRATIONS.glob("*.sql")):
            if file.name not in done:
                await conn.execute(file.read_bytes())
                await conn.execute("INSERT INTO schema_migrations VALUES (%s)", [file.name])


def _json(value: Any) -> Jsonb:
    return Jsonb(_without_nul(to_jsonable_python(value)))


def _without_nul(value: Any) -> Any:
    """Command output can contain NUL bytes, which Postgres cannot store."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {key: _without_nul(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_without_nul(item) for item in value]
    return value


async def insert_snapshot(
    pool: Pool, snapshot_id: str, source: str, commit_sha: str | None, tar: bytes
) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO snapshots (id, source, commit_sha, tar) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (id) DO NOTHING",
            [snapshot_id, source, commit_sha, tar],
        )


async def get_snapshot_tar(pool: Pool, snapshot_id: str) -> bytes | None:
    async with pool.connection() as conn:
        cursor = await conn.execute("SELECT tar FROM snapshots WHERE id = %s", [snapshot_id])
        row = await cursor.fetchone()
    return bytes(row["tar"]) if row else None


async def create_run(
    pool: Pool,
    run_id: str,
    title: str,
    request: RunRequest,
    provider: str,
    *,
    owner: str | None = None,
) -> RunSummary:
    """Only rows with an owner are counted as that process's queue or failed when it restarts."""
    async with pool.connection() as conn:
        cursor = await conn.execute(
            "INSERT INTO runs (id, request, detail, provider) VALUES (%s, %s, %s, %s)"
            " RETURNING created_at",
            [run_id, _json(request), _json({"title": title, "owner": owner}), provider],
        )
        row = await cursor.fetchone()
    assert row
    return RunSummary.model_validate(
        {
            "id": run_id,
            "title": title,
            "source": request.source,
            "status": "queued",
            "provider": provider,
            "created_at": row["created_at"],
        }
    )


async def update_run(
    pool: Pool,
    run_id: str,
    *,
    status: RunStatus | None = None,
    expect_status: RunStatus | None = None,
    snapshot_id: str | None = None,
    detail: dict[str, Any] | None = None,
) -> bool:
    """`detail` keys replace those of RunDetail. False if the run is not in `expect_status`."""
    async with pool.connection() as conn:
        return await _update_run(conn, run_id, status, expect_status, snapshot_id, detail)


async def finish_run(
    pool: Pool,
    run_id: str,
    status: RunStatus,
    error: str | None = None,
    *,
    expect_status: RunStatus | None = None,
) -> bool:
    """Set a final status and append its `done` event together, so that an event stream can
    rely on the event. A run that has already finished is left alone."""
    async with pool.connection() as conn, conn.transaction():
        cursor = await conn.execute("SELECT status FROM runs WHERE id = %s FOR UPDATE", [run_id])
        row = await cursor.fetchone()
        if not row or row["status"] in TERMINAL:
            return False
        detail = {"error": error} if error else None
        if not await _update_run(conn, run_id, status, expect_status, None, detail):
            return False
        await _append_event(conn, run_id, "done", {"status": status, "error": error})
    return True


async def _update_run(
    conn: AsyncConnection[DictRow],
    run_id: str,
    status: RunStatus | None,
    expect_status: RunStatus | None,
    snapshot_id: str | None,
    detail: dict[str, Any] | None,
) -> bool:
    cursor = await conn.execute(
        "UPDATE runs SET status = coalesce(%(status)s, status),"
        " snapshot_id = coalesce(%(snapshot)s, snapshot_id),"
        " detail = detail || %(detail)s,"
        " finished_at = CASE WHEN %(finished)s THEN now() ELSE finished_at END"
        " WHERE id = %(id)s AND (%(expect)s::text IS NULL OR status = %(expect)s)",
        {
            "id": run_id,
            "status": status,
            "expect": expect_status,
            "snapshot": snapshot_id,
            "detail": _json(detail or {}),
            "finished": status in TERMINAL,
        },
    )
    return cursor.rowcount == 1


_RUNS = (
    "SELECT runs.*, snapshots.commit_sha FROM runs"
    " LEFT JOIN snapshots ON snapshots.id = runs.snapshot_id"
)


def _run_fields(row: DictRow) -> dict[str, Any]:
    columns = ("id", "status", "provider", "cost_usd", "created_at", "finished_at", "commit_sha")
    fields: dict[str, Any] = dict(row["detail"])
    fields.update({name: row[name] for name in columns}, source=row["request"]["source"])
    fields["goal"] = row["request"].get("goal")
    return fields


async def get_run(pool: Pool, run_id: str) -> RunDetail | None:
    async with pool.connection() as conn:
        row = await (await conn.execute(f"{_RUNS} WHERE runs.id = %s", [run_id])).fetchone()
        if not row:
            return None
        cursor = await conn.execute(
            "SELECT attempt, data FROM step_results WHERE run_id = %s ORDER BY attempt, ordinal",
            [run_id],
        )
        results = await cursor.fetchall()
    attempts: list[list[Any]] = []
    for result in results:
        while len(attempts) <= result["attempt"]:
            attempts.append([])
        attempts[result["attempt"]].append(result["data"])
    return RunDetail.model_validate(_run_fields(row) | {"attempts": attempts})


async def list_runs(pool: Pool, limit: int = 50) -> list[RunSummary]:
    async with pool.connection() as conn:
        cursor = await conn.execute(f"{_RUNS} ORDER BY runs.created_at DESC LIMIT %s", [limit])
        rows = await cursor.fetchall()
    return [RunSummary.model_validate(_run_fields(row)) for row in rows]


async def count_active_runs(pool: Pool, owner: str) -> int:
    async with pool.connection() as conn:
        cursor = await conn.execute(
            "SELECT count(*) AS n FROM runs"
            " WHERE status IN ('queued', 'running') AND detail->>'owner' = %s",
            [owner],
        )
        row = await cursor.fetchone()
    assert row
    return int(row["n"])


async def interrupted_runs(pool: Pool, owner: str) -> list[str]:
    async with pool.connection() as conn:
        cursor = await conn.execute(
            "SELECT id FROM runs WHERE status IN ('queued', 'running') AND detail->>'owner' = %s",
            [owner],
        )
        return [row["id"] for row in await cursor.fetchall()]


async def append_trace(pool: Pool, run_id: str, trace: NodeTrace) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE runs SET detail = jsonb_set(detail, '{trace}',"
            " coalesce(detail->'trace', '[]') || %s) WHERE id = %s",
            [_json([trace]), run_id],
        )


async def save_step_result(pool: Pool, run_id: str, attempt: int, result: StepResult) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO step_results VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (run_id, attempt, ordinal) DO UPDATE SET data = excluded.data",
            [run_id, attempt, result.step.ordinal, _json(result)],
        )


async def append_event(pool: Pool, run_id: str, type: str, data: dict[str, Any]) -> RunEvent:
    async with pool.connection() as conn, conn.transaction():
        return await _append_event(conn, run_id, type, data)


async def _append_event(
    conn: AsyncConnection[DictRow], run_id: str, type: str, data: dict[str, Any]
) -> RunEvent:
    # The row lock makes concurrent writers take sequence numbers one at a time.
    await conn.execute("SELECT 1 FROM runs WHERE id = %s FOR UPDATE", [run_id])
    cursor = await conn.execute(
        "INSERT INTO run_events (run_id, seq, type, data)"
        " SELECT %(run)s, coalesce(max(seq), 0) + 1, %(type)s, %(data)s"
        " FROM run_events WHERE run_id = %(run)s RETURNING seq, type, data, at",
        {"run": run_id, "type": type, "data": _json(data)},
    )
    row = await cursor.fetchone()
    assert row
    return RunEvent.model_validate(row)


async def events_after(pool: Pool, run_id: str, seq: int) -> list[RunEvent]:
    async with pool.connection() as conn:
        cursor = await conn.execute(
            "SELECT seq, type, data, at FROM run_events"
            " WHERE run_id = %s AND seq > %s ORDER BY seq",
            [run_id, seq],
        )
        return [RunEvent.model_validate(row) for row in await cursor.fetchall()]


async def record_llm_call(pool: Pool, run_id: str, call: LlmCall) -> None:
    """Also adds the call's cost to the run."""
    async with pool.connection() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO llm_calls (run_id, node, model, tier, input_tokens, cached_tokens,"
            " output_tokens, cost_usd, latency_ms, status, cache_hit) VALUES (%(run_id)s, %(node)s,"
            " %(model)s, %(tier)s, %(input_tokens)s, %(cached_tokens)s, %(output_tokens)s,"
            " %(cost_usd)s, %(latency_ms)s, %(status)s, %(cache_hit)s)",
            call.model_dump() | {"run_id": run_id},
        )
        await conn.execute(
            "UPDATE runs SET cost_usd = cost_usd + %s WHERE id = %s", [call.cost_usd, run_id]
        )


class PgResponseCache:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def get(self, key: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            cursor = await conn.execute("SELECT response FROM llm_cache WHERE key = %s", [key])
            row = await cursor.fetchone()
        return row["response"] if row else None

    async def put(self, key: str, response: dict[str, Any], usage: dict[str, Any]) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO llm_cache (key, response, usage) VALUES (%s, %s, %s)"
                " ON CONFLICT (key) DO NOTHING",
                [key, _json(response), _json(usage)],
            )
