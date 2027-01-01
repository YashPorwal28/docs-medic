"""Offline stand-in for the model: replays answers written per benchmark case.

Its output says nothing about how good any real model is, and is labelled as such everywhere.
"""

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from docs_medic.llm.base import LlmError, Tier, Tool
from docs_medic.models import Diagnosis, LlmCall

PROVIDER_LABEL = "scripted demo provider"


class ScriptedLLM:
    """Reads `<directory>/<case_id>.json`: `{task: [answer, ...]}`, each list used in order.

    The case id only selects the file.
    """

    def __init__(self, directory: Path, case_id: str | None) -> None:
        self.calls: list[LlmCall] = []
        self._answers: dict[str, list[dict[str, Any]]] = {}
        if case_id and re.fullmatch(r"[a-z0-9-]{1,64}", case_id):
            script = directory / f"{case_id}.json"
            if script.is_file():
                self._answers = json.loads(script.read_text())

    async def structured[T: BaseModel](
        self, task: str, system: str, user: str, schema: type[T], tier: Tier
    ) -> tuple[T, LlmCall]:
        answer, calls = await self.with_tools(task, system, user, [], schema, tier, 0)
        return answer, calls[0]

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
        call = LlmCall(
            node=task, model=PROVIDER_LABEL, tier=tier, input_tokens=0, output_tokens=0,
            cost_usd=0, latency_ms=0, status="ok",
        )  # fmt: skip
        self.calls.append(call)
        if answers := self._answers.get(task):
            return schema.model_validate(answers.pop(0)), [call]
        if issubclass(schema, Diagnosis):
            unsure = {
                "category": "unsure",
                "summary": "The scripted demo provider has no diagnosis for this run.",
                "explanation": "Set OPENAI_API_KEY to diagnose failures with a model.",
                "failing_step": 0,
                "root_step": 0,
                "evidence": [],
                "confidence": "low",
            }
            return schema.model_validate(unsure), [call]
        raise LlmError(f"the scripted demo provider has no answer for {task}", [call])
