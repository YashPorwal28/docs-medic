"""Fails when a result is worse than the thresholds, or cannot be trusted."""

import json
import tomllib
from pathlib import Path

from docs_medic.llm import PROVIDER_LABEL

from .grade import metrics
from .run import SPLITS, Refused, case_ids, result_name, source_sha256
from .systems import SYSTEMS

# For these the threshold is a ceiling on hit/of; for every other metric it is a floor.
LOWER_IS_BETTER = {"false_alarm", "false_verified", "no_answer"}


def check(result_file: Path, thresholds_file: Path, benchmark_dir: Path) -> list[str]:
    """Everything wrong with the result; empty means it passes. The system, split, provider,
    completeness and error count are read from the file; what its rows cover, what they add up
    to and what code made them are checked here rather than taken on trust."""
    result = json.loads(result_file.read_text())
    system, split = str(result.get("system")), str(result.get("split"))
    if system not in SYSTEMS or split not in SPLITS:
        return [f"not a result of a known system and split: {system}, {split}"]
    rows = result.get("rows") or []
    problems = []
    if result.get("complete") is not True:
        problems.append("the result is incomplete")
    errors = sum(row["outcome"] == "error" for row in rows)
    if errors or result.get("errors") != 0:
        problems.append(f"cases with errors: {errors or result.get('errors')}")
    covered = sorted(row["case"] for row in rows)
    if covered != case_ids(benchmark_dir, split) or result.get("cases") != len(rows):
        problems.append(f"the rows do not cover every {split} case exactly once")
    try:
        current = source_sha256(benchmark_dir.resolve().parent, split)
    except Refused as error:
        problems.append(str(error))
    else:
        if result.get("source_sha256") != current:
            problems.append("the result was made from other sources than these; run it again")
    computed = metrics(rows, system=system)
    if result.get("metrics") != computed:
        problems.append("the metrics do not follow from the rows")

    provider = str(result.get("provider"))
    name = result_name(system, split, provider)
    thresholds = tomllib.loads(thresholds_file.read_text()).get(name)
    if not thresholds:
        label = f" ({PROVIDER_LABEL})" if provider == PROVIDER_LABEL else ""
        return [*problems, f"no thresholds for [{name}]{label} in {thresholds_file}"]
    for metric, limit in thresholds.items():
        if not isinstance(limit, int | float):
            problems.append(f"{metric}: threshold not set")
            continue
        value = computed.get(metric)
        if not value or not value["of"]:
            problems.append(f"{metric}: missing from the result")
            continue
        rate = value["hit"] / value["of"]
        worse = rate > limit if metric in LOWER_IS_BETTER else rate < limit
        if worse:
            bound = "at most" if metric in LOWER_IS_BETTER else "at least"
            shown = f"{value['hit']}/{value['of']} = {rate:.3f}"
            problems.append(f"{metric}: {shown}, needs {bound} {limit}")
    return problems
