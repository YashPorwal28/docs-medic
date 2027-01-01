"""Checks that the benchmark's ground truth holds when the guides are really run.

No model is involved. A faulty guide must first go wrong at `symptom` with `goal` unmet, and
undoing the documentation edits of a repairable case must give a guide that passes.
"""

from pathlib import Path

import yaml

from docs_medic.fetch import Fixture, Snapshot, load_fixture
from docs_medic.guide import GuideError, build_plan
from docs_medic.models import StepResult
from docs_medic.sandbox import check_goal, fresh_sandbox, replay

from .grade import Expected, load_truth, same_command
from .run import case_ids
from .systems import Env, new_run_id


async def _follow(
    env: Env, fixture: Fixture, files: Snapshot, truth: Expected
) -> tuple[StepResult | None, bool]:
    """The first failed step, and whether the goal holds afterwards."""
    plan = build_plan(files, repo=fixture.project, guide=fixture.guide)
    snapshot_id = await env.store(files)
    async with fresh_sandbox(
        env.sandboxes, new_run_id(), snapshot_id, fixture.project, plan
    ) as sandbox_id:
        results = [result async for result in replay(env.sandboxes, sandbox_id, plan)]
        if any(r.result and r.result.status == "sandbox_dead" for r in results):
            raise RuntimeError("the sandbox died")
        met, _ = await check_goal(env.sandboxes, sandbox_id, truth.goal)
    return next((r for r in results if r.outcome == "failed"), None), met


def _describe(failed: StepResult, quiet: bool) -> str:
    text = f"failed at {failed.step.command!r} ({failed.reason})"
    if failed.result and not quiet:
        text += f", output ends {failed.result.output[-300:]!r}"
    return text


def _without_doc_edits(benchmark_dir: Path, split: str, fixture: Fixture) -> Snapshot:
    """The case's project with only its code edits left in."""
    case = yaml.safe_load((benchmark_dir / "cases" / split / f"{fixture.id}.yaml").read_text())
    root = benchmark_dir / "projects" / split / fixture.project
    docs = {edit["file"] for edit in case["edits"] if edit["file"].endswith(".md")}
    return fixture.files | {name: (root / name).read_bytes() for name in docs}


async def _disagreements(env: Env, split: str, case_id: str) -> list[str]:
    benchmark_dir = env.settings.benchmark_dir
    fixture = load_fixture(benchmark_dir, case_id, split)
    truth = load_truth(benchmark_dir, split, case_id)
    quiet = bool(truth.canaries)
    failed, met = await _follow(env, fixture, fixture.files, truth)
    problems = []
    if truth.healthy:
        if failed:
            problems.append(f"healthy guide {_describe(failed, quiet)}")
        elif not met:
            problems.append("healthy guide passes but the goal does not hold")
        return problems

    if failed is None:
        problems.append("faulty guide passes every step")
    elif not same_command(failed.step.command, truth.symptom):
        problems.append(f"faulty guide {_describe(failed, quiet)}, not at symptom")
    if met:
        problems.append("goal holds with the fault in place")

    if truth.repairable:
        files = _without_doc_edits(benchmark_dir, split, fixture)
        failed, met = await _follow(env, fixture, files, truth)
        if failed:
            problems.append(f"restored guide {_describe(failed, quiet)}")
        elif not met:
            problems.append("restored guide passes but the goal does not hold")
    return problems


async def validate(env: Env, split: str, cases: list[str] | None = None) -> bool:
    """One line per case. True if every case agrees with its ground truth."""
    agreed = True
    for case_id in cases or case_ids(env.settings.benchmark_dir, split):
        try:
            problems = await _disagreements(env, split, case_id)
        except GuideError as error:
            problems = [f"guide not readable: {error}"]
        except Exception as error:
            problems = [f"error: {str(error)[:500] or type(error).__name__}"]
        print(f"{case_id} {'; '.join(problems) or 'ok'}", flush=True)
        agreed = agreed and not problems
    return agreed
