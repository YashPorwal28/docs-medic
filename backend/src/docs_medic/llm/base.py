from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from docs_medic.models import LlmCall

Tier = Literal["cheap", "strong"]


class LlmError(Exception):
    """`calls` are the model calls already made, so their cost can still be recorded."""

    def __init__(self, message: str, calls: list[LlmCall] | None = None) -> None:
        super().__init__(message)
        self.calls = calls or []


class BudgetExceeded(LlmError):
    pass


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema of the arguments
    run: Callable[[dict[str, Any]], Awaitable[str]]


@dataclass
class Budget:
    """What one run may spend. Checked against the worst case before each call."""

    max_cost_usd: float
    max_tokens: int
    cost_usd: float = 0
    tokens: int = 0
    # Indexing a repository must not use up what diagnosis needs.
    max_embedding_tokens: int = 2_500_000
    embedding_tokens: int = 0

    def check(self, worst_cost: float, worst_tokens: int, *, embedding: bool = False) -> None:
        if self.cost_usd + worst_cost > self.max_cost_usd:
            raise BudgetExceeded(f"the next call could pass the ${self.max_cost_usd} cost limit")
        used, limit = (
            (self.embedding_tokens, self.max_embedding_tokens)
            if embedding
            else (self.tokens, self.max_tokens)
        )
        if used + worst_tokens > limit:
            raise BudgetExceeded(f"the next call could pass the {limit} token limit")

    def add(self, call: LlmCall) -> None:
        self.cost_usd += call.cost_usd
        if call.tier == "embedding":
            self.embedding_tokens += call.input_tokens
        else:
            self.tokens += call.input_tokens + call.output_tokens


class LLM(Protocol):
    calls: list[LlmCall]
    """Every call made so far, added as it ends, so that none is lost if the caller is cancelled."""

    async def structured[T: BaseModel](
        self, task: str, system: str, user: str, schema: type[T], tier: Tier
    ) -> tuple[T, LlmCall]: ...

    async def with_tools[T: BaseModel](
        self,
        task: str,
        system: str,
        user: str,
        tools: list[Tool],
        schema: type[T],
        tier: Tier,
        max_calls: int,
    ) -> tuple[T, list[LlmCall]]: ...
