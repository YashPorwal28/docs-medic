from docs_medic.llm.base import LLM, Budget, BudgetExceeded, LlmError, Tier, Tool
from docs_medic.llm.openai import OpenAILLM, ResponseCache
from docs_medic.llm.scripted import PROVIDER_LABEL, ScriptedLLM
from docs_medic.settings import Settings

__all__ = [
    "LLM",
    "PROVIDER_LABEL",
    "Budget",
    "BudgetExceeded",
    "LlmError",
    "OpenAILLM",
    "ScriptedLLM",
    "Tier",
    "Tool",
    "make_llm",
]


def make_llm(
    settings: Settings, *, case_id: str | None = None, cache: ResponseCache | None = None
) -> LLM:
    """One per run: it carries that run's budget and, offline, its script."""
    if settings.openai_api_key is None:
        return ScriptedLLM(settings.benchmark_dir / "scripted", case_id)
    assert settings.llm_cheap_model and settings.llm_strong_model
    return OpenAILLM(
        settings.openai_api_key,
        settings.llm_cheap_model,
        settings.llm_strong_model,
        settings.embedding_model,
        Budget(settings.max_cost_usd, settings.max_tokens_per_run),
        cache,
    )
