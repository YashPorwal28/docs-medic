"""Runs one system over a split, one case at a time, and writes the result file."""

import base64
import contextlib
import hashlib
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from statistics import median_low
from typing import Any, Protocol, runtime_checkable

import docs_medic
from docs_medic.fetch import Fixture, load_fixture
from docs_medic.llm import LLM, PROVIDER_LABEL, Budget, BudgetExceeded
from docs_medic.logs import compress
from docs_medic.models import ExecResult
from docs_medic.sandbox import COMMAND_TIMEOUT_S, Sandboxes

from .grade import load_truth, metrics, rerun, score
from .systems import RUNNERS, Answer, Env

SPLITS = ("dev", "heldout")
CLI = "docker compose run --rm eval"
# The code that is running: in the eval image this is the installed copy, not the checkout.
PACKAGE = Path(docs_medic.__file__).parent
# How `sandbox.write_command` carries a file's content.
_WRITTEN = re.compile(r"printf %s ([A-Za-z0-9+/=]+) \| base64 -d > ")


class Refused(Exception):
    pass


class Recording:
    """Keeps every command a system runs, including the model's own tool calls."""

    def __init__(self, inner: Sandboxes) -> None:
        self.inner = inner
        self.commands: list[str] = []

    async def create(self, run_id: str, project_dir: str, network: str) -> str:
        return await self.inner.create(run_id, project_dir, network)

    async def upload(self, sandbox_id: str, snapshot_id: str) -> None:
        await self.inner.upload(sandbox_id, snapshot_id)

    async def run(
        self,
        sandbox_id: str,
        command: str,
        *,
        background: bool = False,
        timeout_s: int = COMMAND_TIMEOUT_S,
    ) -> ExecResult:
        self.commands.append(command)
        if written := _WRITTEN.search(command):
            # A command of the model's own may look alike and not be base64.
            with contextlib.suppress(ValueError):
                self.commands.append(base64.b64decode(written[1]).decode(errors="replace"))
        return await self.inner.run(sandbox_id, command, background=background, timeout_s=timeout_s)

    async def read_file(self, sandbox_id: str, path: str) -> str:
        return await self.inner.read_file(sandbox_id, path)

    async def list_files(self, sandbox_id: str, path: str) -> str:
        return await self.inner.list_files(sandbox_id, path)

    async def search_docs(
        self, snapshot_id: str, query: str, vector: list[float] | None = None
    ) -> str:
        return await self.inner.search_docs(snapshot_id, query, vector)

    async def destroy(self, sandbox_id: str) -> None:
        await self.inner.destroy(sandbox_id)


@dataclass
class Selection:
    system: str
    split: str
    cases: list[str] | None = None
    max_cost_usd: float | None = None
    out: Path | None = None


def case_ids(benchmark_dir: Path, split: str) -> list[str]:
    return sorted(path.stem for path in (benchmark_dir / "cases" / split).glob("*.yaml"))


def result_name(system: str, split: str, provider: str) -> str:
    suffix = "-scripted" if provider == PROVIDER_LABEL else ""
    return f"{split}-{system}{suffix}"


def _file_hashes(top: Path) -> dict[str, str]:
    junk = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".DS_Store"}
    return {
        path.relative_to(top).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(top.rglob("*"))
        if path.is_file() and not junk.intersection(path.relative_to(top).parts)
    }


def source_sha256(root: Path, split: str) -> str:
    """Of the checkout, which has to hold the very code that is running."""
    benchmark = [f"benchmark/cases/{split}", f"benchmark/projects/{split}"]
    if split == "dev":
        benchmark.append("benchmark/scripted")
    digest = hashlib.sha256()
    for top in ["backend/src", "runner/src", "sandbox", "egress", *benchmark]:
        if not (root / top).is_dir():
            raise Refused(f"{root / top} is missing, so the result could not be tied to the code")
        for name, content in _file_hashes(root / top).items():
            digest.update(f"{top}/{name}\0{content}\n".encode())
    if _file_hashes(PACKAGE) != _file_hashes(root / "backend/src/docs_medic"):
        raise Refused(
            f"the running code in {PACKAGE} differs from {root / 'backend/src'}; rebuild with "
            "`docker compose up --build -d --wait api`"
        )
    return digest.hexdigest()


@runtime_checkable
class _Budgeted(Protocol):
    budget: Budget


class _WatchedBudget(Budget):
    stopped = False

    def check(self, worst_cost: float, worst_tokens: int, *, embedding: bool = False) -> None:
        try:
            super().check(worst_cost, worst_tokens, embedding=embedding)
        except BudgetExceeded:
            self.stopped = True
            raise


async def _run_case(env: Env, system: str, fixture: Fixture) -> dict[str, Any]:
    recording = Recording(env.sandboxes)
    budgets: list[_WatchedBudget] = []

    def make_llm(case_id: str) -> LLM:
        llm = env.make_llm(case_id)
        if isinstance(llm, _Budgeted):
            llm.budget = _WatchedBudget(**vars(llm.budget))
            budgets.append(llm.budget)
        return llm

    system_env = Env(env.settings, env.split, recording, env.store, make_llm, env.pool)
    started = time.monotonic()
    try:
        answer = await RUNNERS[system](system_env, fixture)
    except Exception as error:
        answer = Answer(error=str(error)[:1000] or type(error).__name__)
    latency_ms = int((time.monotonic() - started) * 1000)
    # The budget saw every call, including any that never made it back to the system.
    answer.cost_usd = max(answer.cost_usd, sum(budget.cost_usd for budget in budgets))

    truth = load_truth(env.settings.benchmark_dir, env.split, fixture.id)
    passes: bool | None = None
    weakened: list[str] = []
    skipped: list[str] = []
    if answer.patched is not None and not answer.error:
        try:
            passes, weakened, skipped = await rerun(
                env.sandboxes, env.store, fixture, answer.patched, truth.goal, answer.plan
            )
        except Exception as error:
            answer.error = f"grading: {str(error)[:1000] or type(error).__name__}"
    row = score(fixture.id, truth, answer, recording.commands, passes, weakened)
    row["latency_ms"] = latency_ms
    row["budget_stopped"] = any(budget.stopped for budget in budgets)
    row["skipped_in_grading"] = skipped
    if system == "baseline":
        # `estimate` rebuilds the model prompts from these.
        row["steps"] = []
        for step in answer.steps:
            dumped = step.model_dump(mode="json")
            if step.result:
                dumped["result"]["output"] = compress(step.result.output, 1500).text
            row["steps"].append(dumped)
    return row


def _require_writable(directory: Path) -> None:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=directory):
            pass
    except OSError as error:
        raise Refused(
            f"cannot write to {directory}: {error.strerror}. On Linux set EVAL_UID=$(id -u)."
        ) from None


def _save(path: Path, result: dict[str, Any]) -> None:
    # Replaced in one go, so that an interrupted write leaves the previous file.
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(result, indent=1) + "\n")
    draft.replace(path)


async def evaluate(env: Env, selection: Selection) -> tuple[Path, dict[str, Any]]:
    """`env.split` and `selection.split` are the same split."""
    system, split = selection.system, selection.split
    benchmark_dir = env.settings.benchmark_dir.resolve()
    scripted = env.settings.provider == "scripted"
    if system == "single_prompt" and scripted:
        raise Refused("single_prompt needs a real model; set OPENAI_API_KEY")
    provider = "none" if system == "baseline" else PROVIDER_LABEL if scripted else "openai"
    every = case_ids(benchmark_dir, split)
    chosen = list(dict.fromkeys(selection.cases or every))
    if unknown := sorted(set(chosen) - set(every)):
        raise Refused(f"no such {split} case: {', '.join(unknown)}")
    if not chosen:
        raise Refused(f"there are no {split} cases in {benchmark_dir}")
    digest = source_sha256(benchmark_dir.parent, split)

    paid = provider == "openai"
    if paid and selection.max_cost_usd is None:
        raise Refused("a run with a paid model needs --max-cost-usd")
    # The per-run budget is enforced before every model call, so no case can cost more.
    per_case = env.settings.max_cost_usd if paid else 0.0
    cap = selection.max_cost_usd
    directory = selection.out or benchmark_dir / "results"
    name = f"{result_name(system, split, provider)}.json"
    # Unfinished runs stay out of the way of the files the UI, the report and the gate read.
    partial = directory / "partial" / name
    _require_writable(directory)
    _require_writable(partial.parent)
    command = f"{CLI} run --system {system} --split {split}"
    command += "".join(f" --case {case_id}" for case_id in selection.cases or [])
    command += f" --max-cost-usd {cap}" if cap is not None else ""
    spent = 0.0
    rows: list[dict[str, Any]] = []

    def result(complete: bool) -> dict[str, Any]:
        latencies = [row["latency_ms"] for row in rows]
        return {
            "system": system,
            "split": split,
            "provider": provider,
            "models": {
                "cheap": env.settings.llm_cheap_model,
                "strong": env.settings.llm_strong_model,
                "embedding": env.settings.embedding_model,
            }
            if paid
            else None,
            "date": datetime.now(UTC).date().isoformat(),
            "commit": os.environ.get("GIT_COMMIT") or "uncommitted",
            "source_sha256": digest,
            "cases": len(rows),
            "complete": complete,
            "errors": sum(row["outcome"] == "error" for row in rows),
            "metrics": metrics(rows, system=system),
            "cost_usd": round(spent, 6),
            "max_cost_usd_per_case": per_case if paid else None,
            "budget_stopped": sum(row["budget_stopped"] for row in rows),
            "latency_ms_p50": median_low(latencies) if latencies else None,
            "latency_ms_max": max(latencies, default=None),
            "command": command,
            "rows": rows,
        }

    for case_id in chosen:
        if cap is not None and spent + per_case > cap:
            print(f"stopped before {case_id}: it could pass the ${cap} limit (spent ${spent:.4f})")
            break
        fixture = load_fixture(benchmark_dir, case_id, split)
        row = await _run_case(env, system, fixture)
        spent += row["cost_usd"]
        rows.append(row)
        _save(partial, result(complete=False))
        detail = f": {row['error']}" if row["error"] else ""
        detail += " (hit the per-case budget)" if row["budget_stopped"] else ""
        print(f"{case_id} {row['outcome']}{detail}", flush=True)

    complete = {row["case"] for row in rows} == set(every) and all(
        row["outcome"] != "error" for row in rows
    )
    final = result(complete)
    path = directory / name if complete else partial
    _save(path, final)
    if complete:
        partial.unlink(missing_ok=True)
    return path, final
