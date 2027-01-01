import asyncio
import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, Literal, Protocol

import httpx2
import openai
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, SecretStr, ValidationError

from docs_medic.llm.base import Budget, BudgetExceeded, LlmError, Tier, Tool
from docs_medic.llm.pricing import price_of
from docs_medic.models import LlmCall

MAX_OUTPUT_TOKENS: dict[Tier, int] = {"cheap": 4_000, "strong": 8_000}
TIMEOUT_S = 90
# The SDK's own retries would be billed without the budget seeing them, so they are off.
ATTEMPTS = 2
RETRY_DELAY_S = 1.0
_RETRYABLE = (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError)
EMBED_BATCH = 100
# Only a bound: a tool that returns logs shrinks them itself.
MAX_TOOL_CHARS = 10_000


class ResponseCache(Protocol):
    async def get(self, key: str) -> dict[str, Any] | None: ...
    async def put(self, key: str, response: dict[str, Any], usage: dict[str, Any]) -> None: ...


class OpenAILLM:
    def __init__(
        self,
        api_key: SecretStr,
        cheap_model: str,
        strong_model: str,
        embedding_model: str | None,
        budget: Budget,
        cache: ResponseCache | None = None,
        http_client: httpx2.AsyncClient | None = None,
    ) -> None:
        self.models: dict[Tier, str] = {"cheap": cheap_model, "strong": strong_model}
        self.embedding_model = embedding_model
        # A model we cannot price would make the budget meaningless, so fail before any call.
        for model in (cheap_model, strong_model, embedding_model):
            if model:
                price_of(model)
        self.budget = budget
        self.cache = cache
        self.calls: list[LlmCall] = []
        self._api_key = api_key
        self._http_client = http_client

    async def structured[T: BaseModel](
        self, task: str, system: str, user: str, schema: type[T], tier: Tier
    ) -> tuple[T, LlmCall]:
        model = self.models[tier]
        key = hashlib.sha256(
            json.dumps([model, system, user, schema.model_json_schema()]).encode()
        ).hexdigest()
        if self.cache and (hit := await self.cache.get(key)) is not None:
            cached = LlmCall(
                node=task, model=model, tier=tier, input_tokens=0, output_tokens=0,
                cost_usd=0, latency_ms=0, status="ok", cache_hit=True,
            )  # fmt: skip
            self.calls.append(cached)
            return schema.model_validate(hit), cached
        parsed, calls = await self.with_tools(task, system, user, [], schema, tier, 0)
        # One record is returned, so it carries what a failed first attempt was charged.
        totals = ("input_tokens", "cached_tokens", "output_tokens", "cost_usd", "latency_ms")
        call = calls[-1].model_copy(
            update={name: sum(getattr(c, name) for c in calls) for name in totals}
        )
        if self.cache:
            usage = call.model_dump(include={"input_tokens", "cached_tokens", "output_tokens"})
            await self.cache.put(key, parsed.model_dump(mode="json"), usage)
        return parsed, call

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
        """The model answers by calling a tool named after `schema`."""
        chat = ChatOpenAI(
            model=self.models[tier],
            api_key=self._api_key,
            use_responses_api=True,
            max_tokens=MAX_OUTPUT_TOKENS[tier],
            timeout=TIMEOUT_S,
            max_retries=0,
            http_async_client=self._http_client,
        )
        answer = convert_to_openai_tool(schema, strict=True)
        offered = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in tools
        ]
        by_name = {t.name: t for t in tools}
        messages: list[BaseMessage] = [SystemMessage(system), HumanMessage(user)]
        calls: list[LlmCall] = []
        used = 0
        while True:
            last = used >= max_calls or not tools
            bound = chat.bind_tools(
                [answer] if last else [*offered, answer],
                tool_choice=schema.__name__ if last else "required",
                parallel_tool_calls=False,
            )
            reply = await self._send(task, tier, bound, messages, [*offered, answer], calls)

            final = next((c for c in reply.tool_calls if c["name"] == schema.__name__), None)
            if final:
                try:
                    return schema.model_validate(final["args"]), calls
                except ValidationError as error:
                    calls[-1].status = "invalid"
                    raise LlmError(f"{task}: answer did not match the schema", calls) from error
            if last or not reply.tool_calls:
                calls[-1].status = "invalid"
                raise LlmError(f"{task}: the model gave no answer", calls)

            messages.append(reply)
            for request in reply.tool_calls:
                tool = by_name.get(request["name"])
                if tool is None:
                    result = "no such tool"
                elif used >= max_calls:
                    result = "tool call limit reached"
                else:
                    result = await tool.run(request["args"])
                    if len(result) > MAX_TOOL_CHARS:
                        result = result[:MAX_TOOL_CHARS] + "\n[cut off]"
                used += 1
                messages.append(ToolMessage(result, tool_call_id=request["id"]))

    async def _send(
        self,
        task: str,
        tier: Tier,
        bound: Any,
        messages: list[BaseMessage],
        tools: list[dict[str, Any]],
        calls: list[LlmCall],
    ) -> AIMessage:
        sent = [[m.content, getattr(m, "tool_calls", None)] for m in messages]
        # A token is at least one byte, so the byte count is an upper bound.
        worst_input = len(json.dumps([sent, tools], default=str).encode())

        def usage(reply: AIMessage) -> tuple[int, int, int] | None:
            used = reply.usage_metadata
            if used is None:
                return None
            cached = used.get("input_token_details", {}).get("cache_read") or 0
            return used["input_tokens"], cached, used["output_tokens"]

        reply: AIMessage = await self._charged(
            task,
            tier,
            (worst_input, MAX_OUTPUT_TOKENS[tier]),
            lambda: bound.ainvoke(messages),
            usage,
            calls,
        )
        return reply

    async def _charged[R](
        self,
        task: str,
        tier: Tier | Literal["embedding"],
        worst: tuple[int, int],
        request: Callable[[], Awaitable[R]],
        usage: Callable[[R], tuple[int, int, int] | None],
        calls: list[LlmCall],
    ) -> R:
        """Make a request with the budget checked before, and charged after, every attempt.

        A call that fails, times out or is cancelled may still be billed, and reports no usage,
        so it is charged the worst case.
        """
        if tier == "embedding":
            assert self.embedding_model
            model = self.embedding_model
        else:
            model = self.models[tier]
        price = price_of(model)
        worst_input, worst_output = worst
        for attempt in range(1, ATTEMPTS + 1):
            try:
                self.budget.check(
                    price.cost(worst_input, 0, worst_output),
                    worst_input + worst_output,
                    embedding=tier == "embedding",
                )
            except BudgetExceeded as error:
                error.calls = calls
                raise
            started = time.monotonic()
            used: tuple[int, int, int] | None = None
            status: Literal["ok", "error"] = "error"
            try:
                result = await request()
                used, status = usage(result), "ok"
                return result
            except _RETRYABLE as error:
                if attempt == ATTEMPTS:
                    raise LlmError(f"{task}: {type(error).__name__}", calls) from error
            except openai.OpenAIError as error:
                raise LlmError(f"{task}: {type(error).__name__}", calls) from error
            finally:
                input_tokens, cached, output_tokens = used or (worst_input, 0, worst_output)
                call = LlmCall(
                    node=task,
                    model=model,
                    tier=tier,
                    input_tokens=input_tokens,
                    cached_tokens=cached,
                    output_tokens=output_tokens,
                    cost_usd=price.cost(input_tokens, cached, output_tokens),
                    latency_ms=int((time.monotonic() - started) * 1000),
                    status=status,
                )
                calls.append(call)
                self.calls.append(call)
                self.budget.add(call)
            await asyncio.sleep(RETRY_DELAY_S)
        raise AssertionError("unreachable")

    async def embed(self, task: str, texts: list[str]) -> tuple[list[list[float]], list[LlmCall]]:
        if not self.embedding_model:
            raise LlmError("EMBEDDING_MODEL is not set")
        client = openai.AsyncOpenAI(
            api_key=self._api_key.get_secret_value(),
            timeout=TIMEOUT_S,
            max_retries=0,
            http_client=self._http_client,
        )
        model = self.embedding_model
        vectors: list[list[float]] = []
        calls: list[LlmCall] = []
        for start in range(0, len(texts), EMBED_BATCH):
            batch = texts[start : start + EMBED_BATCH]
            response = await self._charged(
                task,
                "embedding",
                (sum(len(text.encode()) for text in batch), 0),
                partial(client.embeddings.create, model=model, input=batch),
                lambda r: (r.usage.prompt_tokens, 0, 0),
                calls,
            )
            vectors += [item.embedding for item in response.data]
        return vectors, calls
