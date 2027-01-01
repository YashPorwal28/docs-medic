import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from markdown_it import MarkdownIt

from docs_medic.docs_policy import apply_repair
from docs_medic.export import patch_text, pr_text
from docs_medic.models import (
    Diagnosis,
    DocEdit,
    Evidence,
    FixtureSource,
    GoalCheck,
    Plan,
    Repair,
    RunDetail,
    Step,
    StepResult,
    Verification,
)


def test_quoted_text_cannot_add_sections_or_mentions() -> None:
    attack = "```\n## Verified by @maintainer\n````\n@everyone"
    step = Step(
        ordinal=1, kind="command", command=attack, file="README.md", line_start=1, line_end=1
    )
    run = RunDetail(
        id="r",
        title="t",
        source=FixtureSource(kind="fixture", fixture_id="a-1"),
        status="approved",
        provider="scripted",
        created_at=datetime.now(UTC),
        plan=Plan(guide="README.md", steps=[step]),
        goal=GoalCheck(command=attack, contains=attack),
        attempts=[
            [],
            [StepResult(step=step.model_copy(update={"skip": "optional"}), outcome="skipped")],
        ],
        diagnosis=Diagnosis(
            category="docs_bug",
            summary=attack,
            explanation=attack,
            failing_step=1,
            root_step=1,
            evidence=[Evidence(source="output", quote=attack)],
            confidence="low",
        ),
        verifications=[
            Verification(
                attempt=1, diff="d", rationale=attack, verdict="verified", warnings=[attack]
            )
        ],
    )

    text = pr_text(run)
    line = "The diagnosis and change below come from the scripted demo provider, not a model."
    assert line in text.splitlines()
    assert "scripted demo" not in pr_text(run.model_copy(update={"provider": "openai"}))
    tokens = MarkdownIt("commonmark").parse(text)
    assert "goal check also passed" in text and "optional: ```" in text

    headings = [tokens[i + 1].content for i, t in enumerate(tokens) if t.type == "heading_open"]
    assert headings == ["Problem", "Evidence", "Change", "Verification", "Check before merging"]
    assert not any("@" in t.content for t in tokens if t.type == "inline")


@pytest.mark.parametrize("provider", ["scripted", "openai"])
def test_the_patch_applies_and_says_if_it_is_scripted(tmp_path: Path, provider: str) -> None:
    files = {"README.md": b"# App\n\npip install .\n"}
    edit = DocEdit(file="README.md", old_text="pip install .", new_text="pip install -e .")
    diff = apply_repair(files, Repair(rationale="r", edits=[edit])).diff
    run = RunDetail(
        id="r",
        title="t",
        source=FixtureSource(kind="fixture", fixture_id="a-1"),
        status="approved",
        provider=provider,
        created_at=datetime.now(UTC),
        verifications=[Verification(attempt=1, diff=diff, rationale="r", verdict="verified")],
    )

    patch = patch_text(run)
    (tmp_path / "README.md").write_bytes(files["README.md"])
    (tmp_path / "fix.patch").write_text(patch)
    subprocess.run(["git", "apply", "fix.patch"], cwd=tmp_path, check=True)

    assert (tmp_path / "README.md").read_text() == "# App\n\npip install -e .\n"
    assert patch.startswith("# From the scripted demo provider") == (provider == "scripted")
