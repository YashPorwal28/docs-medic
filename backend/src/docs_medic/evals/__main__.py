"""`python -m docs_medic.evals`: run, validate, gate, report and estimate."""

import argparse
import asyncio
import contextlib
import hashlib
import math
import sys
from collections.abc import AsyncIterator
from pathlib import Path

from docs_medic import db
from docs_medic.fetch import Snapshot, to_tar
from docs_medic.llm import make_llm
from docs_medic.sandbox import McpSandboxes
from docs_medic.settings import Settings

from . import gate, report
from .estimate import estimate
from .run import SPLITS, Refused, Selection, evaluate
from .systems import SYSTEMS, Env
from .validate import validate


def _cost_cap(text: str) -> float:
    value = float(text)
    if not (math.isfinite(value) and value > 0):
        raise argparse.ArgumentTypeError("must be a positive number")
    return value


def _arguments(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m docs_medic.evals")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run")
    run.add_argument("--system", required=True, choices=SYSTEMS)
    run.add_argument("--split", required=True, choices=SPLITS)
    run.add_argument("--case", nargs="+", action="extend", dest="cases")
    run.add_argument("--max-cost-usd", type=_cost_cap)
    run.add_argument("--out", type=Path)

    validating = commands.add_parser("validate")
    validating.add_argument("--split", required=True, choices=SPLITS)
    validating.add_argument("--case", nargs="+", action="extend", dest="cases")

    gating = commands.add_parser("gate")
    gating.add_argument("--result", required=True, type=Path)
    gating.add_argument("--thresholds", type=Path)

    commands.add_parser("report")

    estimating = commands.add_parser("estimate")
    estimating.add_argument("--system", required=True, choices=SYSTEMS)
    estimating.add_argument("--split", required=True, choices=SPLITS)
    return parser.parse_args(argv)


@contextlib.asynccontextmanager
async def _environment(settings: Settings, split: str) -> AsyncIterator[Env]:
    if not (settings.tools_token and settings.database_url):
        raise Refused("TOOLS_TOKEN and DATABASE_URL must be set")
    pool = await db.open_pool(settings.database_url.get_secret_value())
    try:
        await db.migrate(pool)

        async def store(files: Snapshot) -> str:
            tar = to_tar(files)
            snapshot_id = hashlib.sha256(b"None\0" + tar).hexdigest()
            await db.insert_snapshot(pool, snapshot_id, "eval", None, tar)
            return snapshot_id

        yield Env(
            settings,
            split,
            McpSandboxes(settings.tools_url, settings.tools_token.get_secret_value()),
            store,
            # No response cache: a cached answer would report no cost and no latency.
            lambda case_id: make_llm(settings, case_id=case_id),
            pool,
        )
    finally:
        await pool.close()


async def _run(settings: Settings, args: argparse.Namespace) -> int:
    async with _environment(settings, args.split) as env:
        selection = Selection(args.system, args.split, args.cases, args.max_cost_usd, args.out)
        path, result = await evaluate(env, selection)
    print(f"wrote {path}")
    if result["errors"]:
        print(f"{result['errors']} cases hit sandbox or service errors")
    stopped = not result["complete"] and not args.cases
    return 1 if result["errors"] or stopped else 0


async def _validate(settings: Settings, args: argparse.Namespace) -> int:
    async with _environment(settings, args.split) as env:
        return 0 if await validate(env, args.split, args.cases) else 1


def main(argv: list[str] | None = None) -> int:
    args = _arguments(sys.argv[1:] if argv is None else argv)
    settings = Settings()
    results = settings.benchmark_dir / "results"
    try:
        if args.command == "run":
            return asyncio.run(_run(settings, args))
        if args.command == "validate":
            return asyncio.run(_validate(settings, args))
        if args.command == "gate":
            thresholds = args.thresholds or settings.benchmark_dir / "gate.toml"
            problems = gate.check(args.result, thresholds, settings.benchmark_dir)
            for problem in problems:
                print(f"FAIL {problem}")
            print("gate failed" if problems else "gate passed")
            return 1 if problems else 0
        if args.command == "report":
            print(report.table(results), end="")
        else:
            print(estimate(settings, args.split, args.system, results), end="")
    except Refused as error:
        print(error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
