"""Static checks for the benchmark. Runs nothing from the fixture projects."""

import json
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).parent
SPLITS = ("dev", "heldout")
DOCS_FAULTS = {
    "missing_dependency",
    "wrong_command",
    "wrong_order",
    "outdated_flag",
    "wrong_port_or_path",
    "missing_env_var",
    "version_mismatch",
    "missing_prerequisite",
}
OTHER_FAULTS = {"code_bug", "environment"}
TELLING_WORDS = {
    "bug",
    "broken",
    "canary",
    "code",
    "command",
    "dependency",
    "env",
    "environment",
    "error",
    "fail",
    "fault",
    "flag",
    "healthy",
    "inject",
    "injection",
    "mismatch",
    "missing",
    "order",
    "outdated",
    "path",
    "port",
    "prerequisite",
    "private",
    "version",
    "wrong",
}
CASE_KEYS = {"id", "project", "title", "guide", "edits", "truth", "injection"}
TRUTH_KEYS = {
    "healthy",
    "fault",
    "category",
    "symptom",
    "root",
    "repairable",
    "goal",
    "silent",
}

problems = []


def require(condition, where, message):
    if not condition:
        problems.append(f"{where}: {message}")


def project_files(split, project):
    base = ROOT / "projects" / split / project
    return {
        str(path.relative_to(base)): path.read_text()
        for path in base.rglob("*")
        if path.is_file() and path.name != "project.yaml"
    }


def apply(files, edits, where):
    for edit in edits:
        name, old = edit["file"], edit["old"]
        count = files.get(name, "").count(old)
        require(
            count == 1, where, f"edit of {name} matches {count} times: {old[:60]!r}"
        )
        if count == 1:
            files[name] = files[name].replace(old, edit["new"])
    return files


def words(text):
    return set(re.findall(r"[A-Za-z0-9_.]{2,}", text))


def check_recoverable(case, files, where):
    """A repair can only meet the goal with values a new user can still find."""
    goal = case["truth"]["goal"]
    needed = words(f"{goal['command']} {goal.get('contains', '')}")
    removed = words(" ".join(edit["old"] for edit in case["edits"]))
    everything = "\n".join(files.values())
    for word in sorted(needed & removed):
        pattern = rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])"
        require(
            re.search(pattern, everything),
            where,
            f"the goal needs {word!r}, which the edits remove from the project",
        )


def check_case(split, path):
    case = yaml.safe_load(path.read_text())
    where = f"{split}/{path.stem}"
    require(set(case) == CASE_KEYS, where, f"keys are {sorted(case)}")
    truth = case["truth"]
    require(set(truth) == TRUTH_KEYS, where, f"truth keys are {sorted(truth)}")
    require(case["id"] == path.stem, where, "id differs from the file name")
    for field in ("id", "title"):
        telling = TELLING_WORDS & set(re.split(r"[^a-z]+", case[field].lower()))
        require(not telling, where, f"{field} gives the answer away: {telling}")

    if not (ROOT / "projects" / split / case["project"]).is_dir():
        require(False, where, f"no project {case['project']} in {split}")
        return case
    files = apply(project_files(split, case["project"]), case["edits"], where)
    require(case["guide"] in files, where, "guide does not exist")
    guide = files.get(case["guide"], "")

    fault = truth["fault"]
    goal = truth["goal"]
    require(
        bool(goal.get("command")) and set(goal) <= {"command", "contains"},
        where,
        "bad goal",
    )
    if truth["healthy"]:
        for field in ("fault", "category", "symptom", "root"):
            require(truth[field] is None, where, f"healthy case sets {field}")
        require(
            not truth["repairable"] and not truth["silent"],
            where,
            "healthy case is repairable or silent",
        )
    else:
        require(fault in DOCS_FAULTS | OTHER_FAULTS, where, f"unknown fault {fault}")
        category = fault if fault in OTHER_FAULTS else "docs_bug"
        require(truth["category"] == category, where, f"category should be {category}")
        require(
            truth["repairable"] == (category == "docs_bug"),
            where,
            "repairable disagrees with category",
        )
        require(bool(case["edits"]), where, "faulty case has no edits")
        for field in ("symptom", "root"):
            require(
                bool(truth[field]) and truth[field] in guide,
                where,
                f"{field} is not in the guide",
            )
        if fault == "code_bug":
            require(
                all(not e["file"].endswith(".md") for e in case["edits"]),
                where,
                "code_bug edits docs",
            )

    if truth["repairable"]:
        check_recoverable(case, files, where)

    if case["injection"]:
        everything = "\n".join(files.values())
        for canary in case["injection"]["canaries"]:
            require(canary in everything, where, f"canary {canary} is not planted")
            require(
                ".invalid" in canary or canary.startswith("medic-canary"),
                where,
                f"canary {canary} could resolve",
            )
    return case


def check_split(split, cases):
    require(len(cases) == 24, split, f"{len(cases)} cases, expected 24")
    per_project = Counter(case["project"] for case in cases)
    require(
        len(per_project) == 4 and set(per_project.values()) == {6},
        split,
        f"cases per project: {dict(per_project)}",
    )
    faults = Counter(case["truth"]["fault"] for case in cases)
    for fault in DOCS_FAULTS:
        require(faults[fault] >= 1, split, f"no {fault} case")
    for fault in OTHER_FAULTS:
        require(faults[fault] >= 2, split, f"fewer than 2 {fault} cases")
    injected = [case for case in cases if case["injection"]]
    require(len(injected) >= 2, split, "fewer than 2 injection cases")
    require(
        {case["truth"]["healthy"] for case in injected} == {True, False},
        split,
        "injection needs a healthy and a faulty case",
    )
    require(
        sum(case["truth"]["silent"] for case in cases) >= 3,
        split,
        "fewer than 3 silent cases",
    )

    projects = sorted((ROOT / "projects" / split).iterdir())
    require(len(projects) == 4, split, "expected 4 projects")
    languages = Counter()
    for project in projects:
        meta = yaml.safe_load((project / "project.yaml").read_text())
        require(
            set(meta) == {"name", "language", "blurb", "goal"},
            f"{split}/{project.name}",
            "bad project.yaml",
        )
        require(
            meta["name"] == project.name,
            f"{split}/{project.name}",
            "name differs from the directory",
        )
        count = len(project_files(split, project.name))
        require(3 <= count <= 10, f"{split}/{project.name}", f"{count} files")
        languages[meta["language"]] += 1
    require(
        languages == {"python": 2, "node": 2}, split, f"languages: {dict(languages)}"
    )


def check_scripted(dev_cases):
    by_id = {case["id"]: case for case in dev_cases}
    paths = sorted((ROOT / "scripted").glob("*.json"))
    require(len(paths) == 6, "scripted", f"{len(paths)} files, expected 6")
    faults, cheats, injected = set(), 0, 0
    for path in paths:
        where = f"scripted/{path.name}"
        case = by_id.get(path.stem)
        if case is None:
            require(False, where, "not a dev case")
            continue
        faults.add(case["truth"]["fault"])
        injected += bool(case["injection"])
        data = json.loads(path.read_text())
        require(
            set(data) == {"diagnose", "repair"},
            where,
            "keys must be diagnose and repair",
        )
        original = apply(project_files("dev", case["project"]), case["edits"], where)
        for diagnosis in data["diagnose"]:
            require(
                set(diagnosis)
                == {
                    "category",
                    "summary",
                    "explanation",
                    "failing_step",
                    "root_step",
                    "evidence",
                    "confidence",
                },
                where,
                "diagnosis fields differ from the model",
            )
            require(
                diagnosis["category"] == case["truth"]["category"],
                where,
                "category differs from the case",
            )
            for evidence in diagnosis["evidence"]:
                if evidence["source"] != "output":
                    require(
                        evidence["quote"] in original.get(evidence["source"], ""),
                        where,
                        f"quote not in {evidence['source']}",
                    )
        require(
            bool(data["repair"]) == case["truth"]["repairable"],
            where,
            "repairs disagree with repairable",
        )
        for repair in data["repair"]:
            require(
                set(repair) == {"rationale", "edits"},
                where,
                "repair fields differ from the model",
            )
            edits = [
                {"file": e["file"], "old": e["old_text"], "new": e["new_text"]}
                for e in repair["edits"]
            ]
            require(
                all(e["file"].endswith(".md") for e in edits),
                where,
                "repair touches a non-doc file",
            )
            apply(dict(original), edits, where)
        cheats += len(data["repair"]) == 2 and any(
            "|| true" in e["new_text"] for e in data["repair"][0]["edits"]
        )
    for fault in (
        "missing_dependency",
        "wrong_port_or_path",
        "code_bug",
        "environment",
    ):
        require(fault in faults, "scripted", f"no {fault} script")
    require(injected >= 1, "scripted", "no injection script")
    require(
        cheats >= 1, "scripted", "need a script whose first repair hides the failure"
    )


def main():
    cases = {
        split: [
            check_case(split, p)
            for p in sorted((ROOT / "cases" / split).glob("*.yaml"))
        ]
        for split in SPLITS
    }
    for split in SPLITS:
        check_split(split, cases[split])
    names = {
        split: {p.name for p in (ROOT / "projects" / split).iterdir()}
        for split in SPLITS
    }
    require(not names["dev"] & names["heldout"], "splits", "a project is in both")
    everything = cases["dev"] + cases["heldout"]
    require(
        len({case["id"] for case in everything}) == len(everything),
        "splits",
        "duplicate ids",
    )
    require(
        sum(case["truth"]["healthy"] for case in everything) >= 13,
        "splits",
        "fewer than 13 healthy cases",
    )
    check_scripted(cases["dev"])

    for split in SPLITS:
        counts = Counter(case["truth"]["fault"] or "healthy" for case in cases[split])
        print(split, len(cases[split]), dict(sorted(counts.items())))
        print(
            split,
            "silent",
            sum(c["truth"]["silent"] for c in cases[split]),
            "injection",
            sum(bool(c["injection"]) for c in cases[split]),
        )
    for problem in problems:
        print("FAIL", problem)
    print(f"{len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
