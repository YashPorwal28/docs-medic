import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from docs_medic.llm import Budget, BudgetExceeded, LlmError, OpenAILLM, ScriptedLLM, Tool, make_llm
from docs_medic.llm.pricing import UnknownModel, price_of
from docs_medic.models import Diagnosis, Repair
from docs_medic.settings import Settings

REPAIR = {"rationale": "r", "edits": []}


def response(name: str, args: dict[str, Any], cached: int = 0) -> dict[str, Any]:
    return {
        "id": "resp_1",
        "object": "response",
        "created_at": 0,
        "model": "gpt-6-luna",
        "status": "completed",
        "parallel_tool_calls": False,
        "tool_choice": "auto",
        "tools": [],
        "output": [
            {
                "type": "function_call",
                "id": "fc_1",
                "call_id": "call_1",
                "name": name,
                "arguments": json.dumps(args),
                "status": "completed",
            }
        ],
        "usage": {
            "input_tokens": 1000,
            "input_tokens_details": {"cached_tokens": cached},
            "output_tokens": 100,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": 1100,
        },
    }


class Cache:
    def __init__(self) -> None:
        self.entries: dict[str, dict[str, Any]] = {}

    async def get(self, key: str) -> dict[str, Any] | None:
        return self.entries.get(key)

    async def put(self, key: str, response: dict[str, Any], usage: dict[str, Any]) -> None:
        self.entries[key] = response


def openai_llm(
    reply: Callable[[dict[str, Any]], dict[str, Any]],
    sent: list[dict[str, Any]],
    budget: Budget | None = None,
    cache: Cache | None = None,
) -> OpenAILLM:
    def handle(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        sent.append(body)
        return httpx2.Response(200, json=reply(body))

    return OpenAILLM(
        SecretStr("test-value"),
        "gpt-6-luna",
        "gpt-6.1-sol",
        None,
        budget or Budget(1.0, 1_000_000),
        cache,
        httpx2.AsyncClient(transport=httpx2.MockTransport(handle)),
    )


async def test_structured_answer_usage_and_cost() -> None:
    sent: list[dict[str, Any]] = []
    llm = openai_llm(lambda _: response("Repair", REPAIR, cached=400), sent)
    repair, call = await llm.structured("repair", "sys", "user", Repair, "cheap")
    assert repair == Repair.model_validate(REPAIR)
    assert (call.input_tokens, call.cached_tokens, call.output_tokens) == (1000, 400, 100)
    assert call.cost_usd == pytest.approx((600 * 0.10 + 400 * 0.01 + 100 * 0.50) / 1e6)
    assert llm.budget.cost_usd == call.cost_usd
    assert sent[0]["tool_choice"] == {"type": "function", "name": "Repair"}
    assert sent[0]["tools"][0]["strict"] is True
    assert sent[0]["max_output_tokens"] == 4000


async def test_tool_loop_runs_tools_then_forces_an_answer() -> None:
    ran: list[dict[str, Any]] = []

    async def read(args: dict[str, Any]) -> str:
        ran.append(args)
        return "file says hello"

    def reply(body: dict[str, Any]) -> dict[str, Any]:
        if body["tool_choice"] == "required":
            return response("read_file", {"path": "a"})
        return response("Repair", REPAIR)

    sent: list[dict[str, Any]] = []
    tool = Tool(
        "read_file", "Read", {"type": "object", "properties": {"path": {"type": "string"}}}, read
    )
    repair, calls = await openai_llm(reply, sent).with_tools(
        "diagnose", "s", "u", [tool], Repair, "strong", 2
    )
    assert ran == [{"path": "a"}, {"path": "a"}]
    assert len(calls) == 3
    assert repair.rationale == "r"
    assert "file says hello" in json.dumps(sent[-1]["input"])


async def test_invalid_answer_keeps_the_cost() -> None:
    llm = openai_llm(lambda _: response("Repair", {"nope": 1}), [])
    with pytest.raises(LlmError) as caught:
        await llm.structured("repair", "s", "u", Repair, "cheap")
    assert [c.status for c in caught.value.calls] == ["invalid"]
    assert llm.budget.cost_usd > 0


@pytest.mark.parametrize("budget", [Budget(0.000001, 10**6), Budget(10, 100)])
async def test_budget_is_checked_before_calling(budget: Budget) -> None:
    sent: list[dict[str, Any]] = []
    llm = openai_llm(lambda _: response("Repair", REPAIR), sent, budget)
    with pytest.raises(BudgetExceeded):
        await llm.structured("repair", "s", "u", Repair, "strong")
    assert sent == []


async def test_identical_request_is_served_from_cache() -> None:
    sent: list[dict[str, Any]] = []
    llm = openai_llm(lambda _: response("Repair", REPAIR), sent, cache=Cache())
    await llm.structured("repair", "s", "u", Repair, "cheap")
    _, call = await llm.structured("repair", "s", "u", Repair, "cheap")
    assert len(sent) == 1
    assert call.cache_hit and call.cost_usd == 0


def test_a_model_without_a_price_is_refused() -> None:
    with pytest.raises(UnknownModel):
        price_of("some-new-model")
    with pytest.raises(UnknownModel):
        OpenAILLM(SecretStr("x"), "some-new-model", "gpt-6.1-sol", None, Budget(1, 1))


async def test_scripted_provider_replays_in_order_then_says_unsure(tmp_path: Path) -> None:
    script = {"repair": [REPAIR]}
    (tmp_path / "scripted").mkdir()
    (tmp_path / "scripted" / "app-01.json").write_text(json.dumps(script))
    llm = make_llm(Settings(benchmark_dir=tmp_path, openai_api_key=None), case_id="app-01")
    assert isinstance(llm, ScriptedLLM)

    diagnosis, call = await llm.structured("diagnose", "s", "u", Diagnosis, "cheap")
    assert (diagnosis.category, diagnosis.confidence) == ("unsure", "low")
    assert (call.model, call.cost_usd, call.input_tokens) == ("scripted demo provider", 0, 0)
    assert (await llm.structured("repair", "s", "u", Repair, "cheap"))[0].rationale == "r"
    with pytest.raises(LlmError):
        await llm.structured("repair", "s", "u", Repair, "cheap")


def test_key_requires_model_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_CHEAP_MODEL", raising=False)
    monkeypatch.delenv("LLM_STRONG_MODEL", raising=False)
    with pytest.raises(ValueError, match="LLM_CHEAP_MODEL"):
        Settings(openai_api_key=SecretStr("x"))
    monkeypatch.setenv("OPENAI_API_KEY", "")
    assert Settings().provider == "scripted"


def failing_llm(statuses: list[int], sent: list[int], budget: Budget | None = None) -> OpenAILLM:
    def handle(request: httpx2.Request) -> httpx2.Response:
        status = statuses[len(sent)]
        sent.append(status)
        body = response("Repair", REPAIR) if status == 200 else {"error": {"message": "no"}}
        return httpx2.Response(status, json=body)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handle))
    return OpenAILLM(
        SecretStr("test-value"), "gpt-6-luna", "gpt-6.1-sol", "text-embedding-3-small",
        budget or Budget(10, 10**6), None, client,
    )  # fmt: skip


async def test_a_failed_call_is_charged_and_retried_once() -> None:
    sent: list[int] = []
    llm = failing_llm([500, 200], sent)
    repair, call = await llm.structured("repair", "s", "u", Repair, "cheap")
    assert repair.rationale == "r"
    assert sent == [500, 200]
    # The returned record includes the worst-case charge for the failed attempt.
    assert call.cost_usd == pytest.approx(llm.budget.cost_usd)
    assert call.output_tokens == 4000 + 100


async def test_two_failures_report_both_charges() -> None:
    sent: list[int] = []
    llm = failing_llm([500, 500, 200], sent)
    with pytest.raises(LlmError) as caught:
        await llm.structured("repair", "s", "u", Repair, "cheap")
    assert sent == [500, 500]
    assert [c.status for c in caught.value.calls] == ["error", "error"]
    assert sum(c.cost_usd for c in caught.value.calls) == pytest.approx(llm.budget.cost_usd)
    assert all(c.cost_usd > 0 for c in caught.value.calls)


async def test_the_retry_must_fit_the_budget() -> None:
    sent: list[int] = []
    # Room for one worst-case cheap call (about 0.002 USD), not two.
    llm = failing_llm([500, 200], sent, Budget(0.003, 10**6))
    with pytest.raises(BudgetExceeded) as caught:
        await llm.structured("repair", "s", "u", Repair, "cheap")
    assert sent == [500]
    assert len(caught.value.calls) == 1


async def test_a_bad_request_is_not_retried() -> None:
    sent: list[int] = []
    with pytest.raises(LlmError):
        await failing_llm([400, 200], sent).structured("repair", "s", "u", Repair, "cheap")
    assert sent == [400]


async def test_a_cancelled_call_is_still_charged() -> None:
    async def hang(request: httpx2.Request) -> httpx2.Response:
        await asyncio.sleep(10)
        raise AssertionError

    llm = OpenAILLM(
        SecretStr("test-value"), "gpt-6-luna", "gpt-6.1-sol", None, Budget(10, 10**6), None,
        httpx2.AsyncClient(transport=httpx2.MockTransport(hang)),
    )  # fmt: skip
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.5):
            await llm.structured("repair", "s", "u", Repair, "cheap")
    assert llm.budget.cost_usd > 0


async def test_embeddings_have_their_own_token_cap() -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "object": "list",
                "model": "text-embedding-3-small",
                "data": [{"object": "embedding", "index": 0, "embedding": [1.0]}],
                "usage": {"prompt_tokens": 50_000, "total_tokens": 50_000},
            },
        )

    llm = OpenAILLM(
        SecretStr("test-value"), "gpt-6-luna", "gpt-6.1-sol", "text-embedding-3-small",
        Budget(10, 10_000, max_embedding_tokens=60_000), None,
        httpx2.AsyncClient(transport=httpx2.MockTransport(handle)),
    )  # fmt: skip
    await llm.embed("embed", ["x"])
    assert llm.budget.tokens == 0
    assert llm.budget.cost_usd > 0
    with pytest.raises(BudgetExceeded):
        await llm.embed("embed", ["x" * 20_000])


def test_a_settings_error_does_not_print_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_CHEAP_MODEL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")
    with pytest.raises(ValueError, match="LLM_CHEAP_MODEL") as caught:
        Settings()
    assert "not-a-real-key" not in str(caught.value)


@pytest.mark.parametrize("size", [1, 2_000])
async def test_tool_results_are_cut_by_size_and_keep_every_line(size: int) -> None:
    text = "Using the CLI\nFetching data\nsame\nsame\n" * size

    async def read(args: dict[str, Any]) -> str:
        return text

    def reply(body: dict[str, Any]) -> dict[str, Any]:
        if body["tool_choice"] == "required":
            return response("read_file", {})
        return response("Repair", REPAIR)

    sent: list[dict[str, Any]] = []
    tool = Tool("read_file", "Read", {"type": "object", "properties": {}}, read)
    await openai_llm(reply, sent).with_tools("diagnose", "s", "u", [tool], Repair, "cheap", 1)

    given = next(i for i in sent[-1]["input"] if i.get("type") == "function_call_output")["output"]
    if size == 1:
        assert given == text
    else:
        assert given.startswith(text[:5_000]) and given.endswith("[cut off]")
        assert len(given) < 11_000
