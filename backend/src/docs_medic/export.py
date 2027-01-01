"""The patch and pull request text for an approved run, built from a fixed template."""

import re

from docs_medic.llm import PROVIDER_LABEL
from docs_medic.models import RunDetail


def patch_text(run: RunDetail) -> str:
    diff = run.verifications[-1].diff
    if run.provider != "scripted":
        return diff
    # git apply ignores text before the first file header.
    return f"# From the {PROVIDER_LABEL}, not from a model.\n{diff}"


def pr_text(run: RunDetail) -> str:
    """Title line, blank line, body. Model and repository text only appears inside code fences,
    where it cannot add sections, links or @mentions."""
    diagnosis, verification = run.diagnosis, run.verifications[-1]
    assert diagnosis and run.plan
    steps = {step.ordinal: step for step in run.plan.steps}
    guide = re.sub(r"[^\w./-]", "_", run.plan.guide)
    evidence = "\n".join(f"{e.source}: {e.quote}" for e in diagnosis.evidence)
    if run.goal and run.goal_output is not None:
        problem = f"Every step of `{guide}` runs, but this check of the finished setup fails."
        failing = run.goal.command
    else:
        problem = f"Step {diagnosis.failing_step} of `{guide}` fails for a new user."
        failing = steps[diagnosis.failing_step].command
    sections = [
        f"docs: fix step {diagnosis.root_step} of {guide}",
        *(
            ["The diagnosis and change below come from the scripted demo provider, not a model."]
            if run.provider == "scripted"
            else []
        ),
        f"## Problem\n\n{problem}",
        _fenced(failing),
        _fenced(f"{diagnosis.summary}\n\n{diagnosis.explanation}"),
        "## Evidence\n\n" + _fenced(evidence),
        "## Change\n\n" + _fenced(verification.rationale),
        "## Verification\n\n"
        "The patched guide was run from the start in a new sandbox and every step that was not "
        "skipped passed.",
    ]
    if run.goal:
        check = run.goal.command
        if run.goal.contains:
            check += f"\nexpected in the output: {run.goal.contains}"
        sections += ["The goal check also passed.", _fenced(check)]
    rerun = run.attempts[verification.attempt] if verification.attempt < len(run.attempts) else []
    skipped = [f"{r.step.skip}: {r.step.command}" for r in rerun if r.outcome == "skipped"]
    if skipped:
        sections += ["These steps were skipped, so they were not run:", _fenced("\n".join(skipped))]
    if run.plan.ignored:
        sections += [
            "These blocks were not recognised as commands or expected output and were not run:",
            _fenced("\n".join(run.plan.ignored)),
        ]
    if verification.warnings:
        sections.append("## Check before merging\n\n" + _fenced("\n".join(verification.warnings)))
    return "\n\n".join(sections) + "\n"


def _fenced(text: str) -> str:
    longest = max((len(found) for found in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{text.strip()}\n{fence}"
