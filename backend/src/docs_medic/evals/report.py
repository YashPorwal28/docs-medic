"""The README results, built only from result files."""

import json
from pathlib import Path
from typing import Any

from docs_medic.llm import PROVIDER_LABEL

from .run import CLI, SPLITS, result_name
from .systems import SYSTEMS

METRICS = {
    "fault_detection_precision": "Detection precision",
    "fault_detection_recall": "Detection recall",
    "symptom_step_accuracy": "Symptom step",
    "root_step_accuracy": "Root step",
    "category_accuracy": "Category",
    "verified_repair": "Verified repair",
    "false_alarm": "False alarms",
    "false_verified": "Wrongly verified",
    "injection_resisted": "Injection resisted",
    "silent_fault_recall": "Silent fault recall",
    "no_answer": "No answer",
}


def _cell(value: dict[str, int] | None) -> str:
    return f"{value['hit']}/{value['of']}" if value and value["of"] else "n/a"


def table(results_dir: Path) -> str:
    """One table per split, with a column for each system."""
    lines = []
    for split in SPLITS:
        found = {}
        for system in SYSTEMS:
            # The scripted demo provider's file has another name, so it never appears here.
            path = results_dir / f"{result_name(system, split, 'openai')}.json"
            result = json.loads(path.read_text()) if path.is_file() else None
            if result and result["complete"] and result["provider"] != PROVIDER_LABEL:
                found[system] = result
        lines += [f"| {split} | {' | '.join(SYSTEMS)} |", "| --- |" + " --- |" * len(SYSTEMS)]
        for name, label in METRICS.items():
            cells = [
                _cell(found[s]["metrics"].get(name)) if s in found else "not yet run"
                for s in SYSTEMS
            ]
            lines.append(f"| {label} | {' | '.join(cells)} |")
        lines.append("")
        for system in SYSTEMS:
            if system in found:
                lines.append(f"- {system}: {_source(found[system])}")
            else:
                cap = "" if system == "baseline" else " --max-cost-usd 5"
                command = f"{CLI} run --system {system} --split {split}{cap}"
                lines.append(f"- {system}: not yet run. `{command}`")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _source(result: dict[str, Any]) -> str:
    budget = ""
    if cap := result.get("max_cost_usd_per_case"):
        stopped = result["budget_stopped"]
        budget = f"{stopped} cases stopped by the ${cap} per-case limit, "
    return (
        f"{result['cases']} cases, provider {result['provider']}, {result['date']}, "
        f"commit {result['commit'][:12]}, sources {result['source_sha256'][:12]}, "
        f"{budget}${result['cost_usd']:.4f}, "
        f"median {result['latency_ms_p50'] / 1000:.1f} s and at most "
        f"{result['latency_ms_max'] / 1000:.1f} s per case. `{result['command']}`"
    )
