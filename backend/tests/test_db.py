import pytest

from docs_medic import db
from docs_medic.models import LlmCall, RunRequest, Step, StepResult
from docs_medic.retrieval import index_snapshot, search

pytestmark = pytest.mark.db


REQUEST = RunRequest.model_validate({"source": {"kind": "fixture", "fixture_id": "app-01"}})


async def test_run_round_trip(pool: db.Pool) -> None:
    await db.migrate(pool)
    await db.create_run(pool, "r1", "App", REQUEST, "scripted", owner="api")
    await db.insert_snapshot(pool, "s1", "fixture:app-01", "c" * 40, b"tar")
    assert await db.count_active_runs(pool, "api") == 1
    await db.update_run(
        pool, "r1", status="running", snapshot_id="s1", detail={"guide": "README.md"}
    )
    step = Step(
        ordinal=1, kind="command", command="make", file="README.md", line_start=2, line_end=2
    )
    result = StepResult(step=step, outcome="failed", reason="bad\x00 output")
    await db.save_step_result(pool, "r1", 1, result)
    await db.save_step_result(pool, "r1", 1, result)
    call = LlmCall(
        node="diagnose", model="m", tier="cheap", input_tokens=1, output_tokens=1,
        cost_usd=0.25, latency_ms=1, status="ok",
    )  # fmt: skip
    await db.record_llm_call(pool, "r1", call)

    run = await db.get_run(pool, "r1")
    assert run is not None
    assert (run.title, run.status, run.guide, run.cost_usd) == ("App", "running", "README.md", 0.25)
    assert run.commit_sha == "c" * 40
    assert run.attempts[0] == []
    assert run.attempts[1][0].reason == "bad output"
    assert [r.id for r in await db.list_runs(pool)] == ["r1"]
    assert await db.get_snapshot_tar(pool, "s1") == b"tar"
    assert await db.get_run(pool, "nope") is None


async def test_status_change_is_conditional(pool: db.Pool) -> None:
    await db.create_run(pool, "r1", "App", REQUEST, "scripted")
    await db.update_run(pool, "r1", status="awaiting_approval")
    assert await db.update_run(pool, "r1", status="approved", expect_status="awaiting_approval")
    assert not await db.update_run(pool, "r1", status="rejected", expect_status="awaiting_approval")
    run = await db.get_run(pool, "r1")
    assert run is not None and run.status == "approved" and run.finished_at


async def test_events_are_numbered_and_resumable(pool: db.Pool) -> None:
    await db.create_run(pool, "r1", "App", REQUEST, "scripted")
    for name in ("a", "b", "c"):
        await db.append_event(pool, "r1", "status", {"status": name})
    events = await db.events_after(pool, "r1", 1)
    assert [(e.seq, e.data["status"]) for e in events] == [(2, "b"), (3, "c")]


async def test_response_cache(pool: db.Pool) -> None:
    cache = db.PgResponseCache(pool)
    assert await cache.get("k") is None
    await cache.put("k", {"a": 1}, {})
    assert await cache.get("k") == {"a": 1}


FILES = {
    "README.md": b"# Setup\nRun the server with flask.\n",
    "app/config.py": b"DATABASE_PATH = 'data.db'\n",
    "notes.md": b"Unrelated text about birds.\n",
}


async def test_full_text_search(pool: db.Pool) -> None:
    await db.insert_snapshot(pool, "s1", "x", None, b"")
    await index_snapshot(pool, "s1", FILES)
    await index_snapshot(pool, "s1", FILES)
    found = await search(pool, "s1", "KeyError: DATABASE_PATH not set")
    assert [c.path for c in found] == ["app/config.py"]
    assert await search(pool, "s1", "zebra") == []
    assert await search(pool, "other", "flask") == []
    assert await search(pool, "s1", "flask server", max_chars=5) == []


async def test_vector_ranking_is_merged(pool: db.Pool) -> None:
    async def embed(texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] if "bird" in text else [0.0, 1.0] for text in texts]

    await db.insert_snapshot(pool, "s1", "x", None, b"")
    await index_snapshot(pool, "s1", FILES, embed)
    found = await search(pool, "s1", "which bird", k=1, vector=(await embed(["which bird"]))[0])
    assert [c.path for c in found] == ["notes.md"]
