"""What a paid run would roughly cost, from real prompts and no model calls."""

import json
from pathlib import Path

from docs_medic import prompts
from docs_medic.fetch import load_fixture
from docs_medic.guide import build_plan
from docs_medic.llm.openai import MAX_OUTPUT_TOKENS
from docs_medic.llm.pricing import price_of
from docs_medic.models import Diagnosis, Evidence, StepResult
from docs_medic.settings import Settings

from .run import CLI, Refused
from .systems import SINGLE_PROMPT, single_prompt_input

CHARS_PER_TOKEN = 4
# Assumed answer sizes, in tokens.
ANNOTATE_OUT = 300
DIAGNOSE_OUT = 500
REPAIR_OUT = 500
SINGLE_OUT = 800
# Assumed shape of a diagnosis: requests in the tool loop and what each tool result adds.
DIAGNOSE_REQUESTS = 3
TOOL_RESULT_TOKENS = 500
SCHEMA_TOKENS = 400


def _tokens(*texts: str) -> int:
    return sum(len(text) for text in texts) // CHARS_PER_TOKEN + SCHEMA_TOKENS


def estimate(settings: Settings, split: str, system: str, results_dir: Path) -> str:
    if system == "baseline":
        return "baseline makes no model calls: 0 tokens, $0.\n"
    if not (settings.llm_cheap_model and settings.llm_strong_model):
        raise Refused("set LLM_CHEAP_MODEL and LLM_STRONG_MODEL to price the estimate")
    outcomes = results_dir / f"{split}-baseline.json"
    if not outcomes.is_file():
        raise Refused(f"run `{CLI} run --system baseline --split {split}` first")
    models = {"cheap": settings.llm_cheap_model, "strong": settings.llm_strong_model}
    totals = {tier: [0, 0] for tier in models}

    def add(tier: str, input_tokens: int, output_tokens: int) -> None:
        totals[tier][0] += input_tokens
        totals[tier][1] += output_tokens

    rows = json.loads(outcomes.read_text())["rows"]
    failing = 0
    for row in rows:
        fixture = load_fixture(settings.benchmark_dir, row["case"], split)
        plan = build_plan(fixture.files, repo=fixture.project, guide=fixture.guide)
        guide_text = fixture.files[plan.guide].decode("utf-8", "replace")
        results = [StepResult.model_validate(step) for step in row["steps"]]
        if system == "single_prompt":
            user = single_prompt_input(plan, guide_text, results)
            add("strong", _tokens(SINGLE_PROMPT, user), SINGLE_OUT)
            continue
        add("cheap", _tokens(prompts.ANNOTATE, prompts.annotate(plan, guide_text)), ANNOTATE_OUT)
        failed = next((r for r in results if r.outcome == "failed"), None)
        if failed is None:
            continue
        failing += 1
        failure = f"Step {failed.step.ordinal} failed: {failed.reason}."
        first = _tokens(prompts.DIAGNOSE, prompts.diagnose(plan, guide_text, results, failure, []))
        for request in range(DIAGNOSE_REQUESTS):
            add("cheap", first + request * TOOL_RESULT_TOKENS, DIAGNOSE_OUT)
        diagnosis = Diagnosis(
            category="docs_bug",
            summary=failure,
            explanation=failure,
            failing_step=failed.step.ordinal,
            root_step=failed.step.ordinal,
            evidence=[Evidence(source="output", quote=failure)],
            confidence="medium",
        )
        user = prompts.repair(diagnosis, plan, results, {plan.guide: guide_text}, "")
        add("cheap", _tokens(prompts.REPAIR, user), REPAIR_OUT)

    lines = [f"{system} on {split}: {len(rows)} cases (estimate, no model calls made)"]
    total = 0.0
    for tier, (input_tokens, output_tokens) in totals.items():
        if input_tokens:
            cost = price_of(models[tier]).cost(input_tokens, 0, output_tokens)
            total += cost
            used = f"{input_tokens} input, {output_tokens} output tokens"
            lines.append(f"  {models[tier]}: {used}, ${cost:.4f}")
    lines.append(f"  total: ${total:.4f}")
    lines.append(
        f"  ceiling: ${len(rows) * settings.max_cost_usd:.2f} (MAX_COST_USD "
        f"{settings.max_cost_usd} per case, enforced before every call)"
    )
    lines.append(f"Assumptions: {CHARS_PER_TOKEN} characters per token, no cached input.")
    lines.append("Embeddings are not counted.")
    if system == "single_prompt":
        lines.append(f"One strong-model call per case answering {SINGLE_OUT} tokens.")
        limit = MAX_OUTPUT_TOKENS["strong"]
        lines.append(f"An answer may use up to {limit} tokens.")
    else:
        lines.append(
            f"{failing} cases failed in the stored baseline run; only those are diagnosed, so "
            f"faults that exit 0 are not counted. Each takes {DIAGNOSE_REQUESTS} diagnosis "
            f"requests (+{TOOL_RESULT_TOKENS} tokens per tool result) and one repair, all on the "
            "cheap model: no strong-model escalation and no second repair."
        )
    return "\n".join(lines) + "\n"
