"""Does the patched guide still ask the reader to do, and check, everything the original did?

A rerun that passes proves nothing if the repair removed, silenced or emptied the failing step.
`problems` block a "verified" verdict; `warnings` are shown to the person approving the patch.
"""

import posixpath
import re
from collections import Counter
from difflib import SequenceMatcher

from docs_medic.models import Plan, Step
from docs_medic.sandbox import MAX_COMMAND_CHARS
from docs_medic.shell import segments, skeleton, split_heredocs, substitutions, words

# Commands that succeed without doing what the step was there for.
_TRIVIAL = {
    "echo", "printf", "true", "false", ":", "exit", "ls", "pwd", "cat", "head", "tail",
    "sleep", "which", "type", "date", "whoami", "clear", "wc", "command",
}  # fmt: skip
_PREPARATION = {"cd", "mkdir", "touch", "cp", "export", "source", ".", "set", "git"}
_INSPECTION = re.compile(
    r"(?:pip3? (?:list|show|freeze|check)|npm (?:ls|list|view)|git (?:status|log)|"
    r"py_compile|compileall)\b|\S+ (?:-V|--version)$|"
    # For these a lone `-v` prints the version; elsewhere it usually means verbose.
    r"(?:(?:npx|bunx|yarn|pnpm|npm exec) )?(?:python[\d.]*|node|npm|pnpm|yarn|pip3?|make|bun|deno|"
    r"jest|vitest|eslint|prettier|tsc|bash|ruby) -v$"
)
_LOOKING = {"test", "[", "find", "stat", "du", "file", "grep"}
_ASSERTIONS = {"grep", "test", "[", "jq", "diff", "cmp"}
_INSTALLERS = re.compile(
    r"\b(?:pip3?|npm|pnpm|yarn|poetry|apt|apt-get|brew)\s+(?:install|i|add|ci|sync)\b|"
    r"\buv\s+(?:pip|add|sync)\b|\bmake\s+(?:install|setup|deps)\b"
)
# Shell syntax that changes what the exit status or the output means.
_MASKING: list[tuple[str, str]] = [
    (r"\|\|", "`||` hides a failing exit code"),
    (r";|\n", "a second command decides the exit code"),
    (r"(?<!\|)\|(?!\|)", "a pipe drops the exit code"),
    (r"(?<![&>])&(?![&>\d])", "runs in the background"),
    (r"(?<![-=\d&<])(?:&|1)?>(?!&)", "redirects the output away"),
    (r"2>", "hides error output"),
    (r"\btimeout\b", "cuts the command off with a timeout"),
    (r"(?:^|&&\s*)!", "negates the exit code"),
    (r"\b(?:if|while|until|for|case)\b", "wraps the command in a condition or loop"),
    (r"\b(?:false|exit|exec)\b", "forces the exit status"),
    (r"<\(", "runs in a substitution, so its exit code is lost"),
    (
        r"\b(?:(?:ba|z|da)?sh|python3?|node)\b[^|;&\n]*<<",
        "feeds a script to a shell or interpreter",
    ),
    (r"\b(?:eval|xargs|nohup|setsid|disown)\b|\b(?:ba|z)?sh\s+-c\b", "wraps the command"),
]
# These affect every later step, so they are wrong wherever they appear.
_SESSION_WIDE: list[tuple[str, str]] = [
    (r"\bset\s+\+[a-z]*[eu]|\bset\s+\+o\b", "turns off error checking"),
    (r"\btrap\b", "traps signals or errors"),
    (
        r"(?:^|[;&{\n]\s*)(?:function\s+)?[\w-]+\s*\(\)",
        "defines a function that can shadow a command",
    ),
    (r"\balias\s", "defines an alias that can shadow a command"),
    (r"(?:^|[;&|{\n]\s*)exit\b", "ends the shell"),
    (
        r"PYTEST_(?:ADDOPTS|PLUGINS)|npm_config_(?:if_present|ignore_scripts)|"
        # Any SKIP or DISABLE switch, except the ones that only quieten a tool's extras.
        r"\b(?!\w*(?:TELEMETRY|ANALYTICS|UPDATE_CHECK|UPDATE_NOTIFIER|BROWSER_DOWNLOAD|COLOU?R))"
        r"(?=\w*(?:SKIP|DISABLE))\w+=",
        "changes what the tests do",
    ),
]
_NO_OP_FLAGS = {
    "--help", "--version", "--dry-run", "--collect-only", "--co", "--no-run", "--if-present",
    "--passWithNoTests", "--exit-zero", "--ignore-errors", "--keep-going", "--deselect", "--ignore",
}  # fmt: skip
# Arguments a test runner may gain without running less.
_HARMLESS_ARGUMENT = re.compile(
    r"-v{1,3}|-q{1,2}|--(?:verbose|quiet|silent|no-colou?rs?|colou?rs?(?:=\w+)?|runInBand)|--|"
    # Which interpreter `make` uses, not what it does.
    r"(?:PYTHON|PIP|NODE|NPM)=(?:python(?:3(?:\.\d+)?)?|pip3?|node|npm)|(?:V|VERBOSE)=1"
)
# A directory that holds some other project than the one the guide sets up.
_ELSEWHERE = re.compile(
    r"(?:^|/)(?:[^/]*(?:example|sample|demo|fixture|template|playground|sandbox|bench|mock|stub|fake)"
    r"[^/]*|tests?)(?:/|$)|^(?:/(?!workspace\b)|~|\$|-$)",
    re.I,
)
_RUNNER_CONFIG = re.compile(r"(?:jest|vitest)\.config\.")
_CODE_SUFFIX = re.compile(r"\.(?:py|js|mjs|cjs|ts|tsx|jsx|sh|pth)$")
# Files that decide what the project's own commands do.
_MANIFESTS = {
    "package.json", "pyproject.toml", "setup.cfg", "Makefile", "pytest.ini", ".pytest.ini",
    "tox.ini", ".npmrc",
}  # fmt: skip
_DATA_SUFFIX = re.compile(r"(?:^\.env.*|\.(?:env|json|ya?ml|toml|ini|cfg|conf|txt|db))$")
_TEMPLATE_MARK = re.compile(r"[._-](?:example|sample|template|dist|default)(?=[._-]|$)")
_STAND_IN = re.compile(r"mock|stub|fake|shim|dummy", re.I)
_STAND_IN_DIR = re.compile(r"mock|stub|fake|shim|dummy|\btests?\b|fixtures|/tmp\b", re.I)
_REDIRECT = re.compile(r"(?:>>?|\btee(?:\s+-a)?)\s*[\"']?([^\s;&|<>\"'()]+)")
_EDITS = re.compile(
    r"\bsed\s+(?:-\S+\s+)*-i|\bperl\s+-\w*i|\bgit\s+(?:apply|checkout|restore)\b|"
    r"(?:^|[;&|({\n]|\b(?:then|do|else)\b)\s*(?:rm|patch|truncate|unzip)\s|"
    r"\bfind\b.*\s-(?:delete|exec)\b|\btar\s+(?:-\w*x|x\w*|--extract)|--remote-name\b"
)
_RECONFIGURES = re.compile(
    r"\bnpm\s+(?:pkg\s+(?:set|delete)|config\s+set|set-script|set)\b|"
    r"\b(?:pip3?|npm|yarn|pnpm|poetry)\s+(?:uninstall|remove)\b"
)
_GENERIC_SERVER = re.compile(
    r"\b(http\.server|SimpleHTTPServer)\b|^(?:npx\s+(?:-\S+\s+)*)?(serve|http-server)(?!\S)|"
    r"^(nc|ncat|netcat)\b.*\s-\w*l|^(socat)\b|^(php)\s+-S\b|^busybox\s+(httpd)\b"
)
_INLINE_EFFECTS = re.compile(
    r"open\(|write|unlink|remove|rmtree|rename|symlink|shutil|subprocess|system\(|\bfs\b|"
    r"child_process|\bhttp|socket|listen|createServer|serve_forever"
)
_ENV = re.compile(
    r"(?:^|[\s;&|])(PATH|PYTHONPATH|NODE_PATH|NODE_OPTIONS|LD_PRELOAD|BASH_ENV|PYTHONSTARTUP)="
    r"(\"[^\"]*\"|'[^']*'|[^\s;&|]+)"
)
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "[::1]"}


def check(original: Plan, patched: Plan) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    warnings: list[str] = []
    # Such a command cannot run anyway, and reading its shell syntax gets slow.
    if any(len(s.command) > MAX_COMMAND_CHARS for s in [*original.steps, *patched.steps]):
        return ["a command is too long to compare"], []
    if patched.guide != original.guide:
        problems.append("a different guide file would be followed")

    before = [s for s in original.steps if s.skip is None]
    after = patched.steps
    matched: dict[int, int] = {}  # index in `before` -> index in `after`

    for i, old in enumerate(before):
        for j, new in enumerate(after):
            if new.skip is None and j not in matched.values() and _identity(new) == _identity(old):
                matched[i] = j
                break
    skipped: set[int] = set()
    for i, old in enumerate(before):
        if i in matched:
            continue
        for new in after:
            if new.skip is not None and _identity(new) == _identity(old):
                problems.append(f"`{old.command}` would now be skipped ({new.skip})")
                skipped.add(i)
                break
    order = [matched[i] for i in sorted(matched)]
    if order != sorted(order):
        warnings.append("steps were reordered")

    _pair_changed(before, after, matched, skipped)
    for i, old in enumerate(before):
        if i not in matched:
            if i not in skipped:
                problems.append(f"`{old.command}` was removed")
            continue
        new = after[matched[i]]
        added = [s for j, s in enumerate(after) if j not in matched.values() and s.skip is None]
        problems += _weakened(old, new, before, added, warnings)
        if new.command != old.command:
            warnings.append(f"changed `{old.command}` to `{new.command}`")
        elif new.write_content != old.write_content:
            warnings.append(f"changed the content written to {old.command}")

    for j, new in enumerate(after):
        if j in matched.values() or new.skip is not None:
            continue
        problems += _added_problems(new)
        warnings.append(f"added step `{new.command}`")
    if _content(before) == _content([s for s in after if s.skip is None]):
        problems.append("no step changed, so the rerun proves nothing")
    _check_directories(before, after, matched, problems, warnings)
    old_settings = {m for step in before for m in _ENV.findall(step.command)}
    for step in after:
        for name, value in _ENV.findall(step.command):
            if name == "PATH" and step.skip is None and (name, value) not in old_settings:
                warnings.append(f"`{step.command}` changes PATH")
    return list(dict.fromkeys(problems)), warnings


def _content(steps: list[Step]) -> list[tuple[str, str, str | None, str | None]]:
    return [(s.kind, s.command, s.write_content, s.expected) for s in steps]


def _cd_targets(command: str) -> list[str]:
    parts = segments(command) + [p for s in substitutions(command) for p in segments(s)]
    targets = []
    for part in parts:
        argv = [word.strip("\"'") for word in words(part.lstrip("({ "))]
        if argv[:1] in (["cd"], ["pushd"]) and len(argv) > 1:
            targets.append(argv[-1].rstrip(")"))
    return targets


def _check_directories(
    before: list[Step],
    after: list[Step],
    matched: dict[int, int],
    problems: list[str],
    warnings: list[str],
) -> None:
    """A new `cd` changes what every later step is run against."""
    known = Counter(t for step in before for t in _cd_targets(step.command))
    last_original = max(matched.values(), default=-1)
    for step in after[: last_original + 1]:
        if step.skip is not None or step.kind == "write_file":
            continue
        for target in _cd_targets(step.command):
            if known[target]:
                known[target] -= 1
            elif _ELSEWHERE.search(target):
                problems.append(f"`cd {target}` would run the guide's steps somewhere else")
            else:
                warnings.append(f"`cd {target}` changes the directory existing steps run in")


def _identity(step: Step) -> tuple[bool, str]:
    return step.kind == "write_file", step.command


def _pair_changed(
    before: list[Step], after: list[Step], matched: dict[int, int], skipped: set[int]
) -> None:
    """Pair rewritten steps with what replaced them, by wording and position."""
    candidates = []
    for i, old in enumerate(before):
        if i in matched or i in skipped:
            continue
        low = max((j for k, j in matched.items() if k < i), default=-1)
        high = min((j for k, j in matched.items() if k > i), default=len(after))
        for j, new in enumerate(after):
            if (
                new.skip is not None
                or j in matched.values()
                or _identity(new)[0] != _identity(old)[0]
            ):
                continue
            score = SequenceMatcher(None, old.command, new.command).ratio()
            score += 0.3 * (_program(old.command) == _program(new.command))
            score += 0.5 * (low < j < high)
            if score >= 0.7:
                candidates.append((score, i, j))
    for _, i, j in sorted(candidates, reverse=True):
        if i not in matched and j not in matched.values():
            matched[i] = j


def _argv(segment: str) -> list[str]:
    """Words of a segment, with `python -m tool` read as `tool`."""
    argv = words(segment)
    if len(argv) > 2 and posixpath.basename(argv[0]).startswith("python") and argv[1] == "-m":
        return argv[2:]
    return argv


def _only_looks(command: str) -> bool:
    """Whether every part inspects something and none runs the project."""
    idle = _TRIVIAL | _PREPARATION | _LOOKING
    return all(
        not (argv := _argv(part))
        or posixpath.basename(argv[0]) in idle
        or _INSPECTION.match(" ".join(argv))
        for part in segments(command)
    )


def _programs(command: str) -> list[str]:
    programs = []
    for part in segments(command):
        argv = _argv(part)
        if argv:
            programs.append(posixpath.basename(argv[0]))
    return programs


def _program(command: str) -> str:
    programs = _programs(command)
    return next((p for p in programs if p not in _PREPARATION), programs[0] if programs else "")


def _is_typo_fix(old: str, new: str) -> bool:
    """`npm isntall` for `npm install`: the same program with its subcommand respelt."""
    was, now = words(old), words(new)
    return (
        len(was) == len(now) > 1
        and was[0] == now[0]
        and was[2:] == now[2:]
        and SequenceMatcher(None, was[1], now[1]).ratio() >= 0.75
    )


def _weakened(
    old: Step, new: Step, before: list[Step], added: list[Step], warnings: list[str]
) -> list[str]:
    problems = []
    if old.expected:
        if not new.expected:
            problems.append(f"the expected output of `{old.command}` was removed")
        elif old.expected.split() != new.expected.split():
            problems.append(f"the expected output of `{old.command}` was changed")
    if old.kind == "write_file":
        if new.write_content != old.write_content:
            problems += _added_problems(new)
        return problems
    if old.kind == "server" and new.kind != "server":
        problems.append(f"`{new.command}` no longer starts the server `{old.command}` did")
    if old.kind == "command" and new.kind == "server":
        problems.append(f"`{new.command}` would run in the background, so its failure is not seen")
    if new.command == old.command:
        return problems

    change = f"`{old.command}` became `{new.command}`"
    was, now = skeleton(old.command), skeleton(new.command)
    for pattern, meaning in _MASKING + _SESSION_WIDE:
        if len(re.findall(pattern, now)) > len(re.findall(pattern, was)):
            problems.append(f"{change}: {meaning}")

    old_words = Counter(w for part in segments(old.command) for w in words(part))
    new_words = Counter(w for part in segments(new.command) for w in words(part))
    gained = {w.split("=")[0] for w in new_words - old_words}
    program = _program(new.command)
    flags = _NO_OP_FLAGS | {"-h", "-V", "-c", "-e", "-n", "-i", "-k"}
    gained &= flags
    # For these `-h` names the host.
    host_flag = {"flask", "uvicorn", "psql", "redis-cli", "mysql"} & set(new_words)
    if not host_flag and gained & {"-h", "-V"}:
        problems.append(f"{change}: only prints help or a version")
    if program in ("python", "python3", "node") and gained & {"-c", "-e"}:
        problems.append(f"{change}: runs inline code instead")
    if program == "make" and gained & {"-n", "-i", "-k"}:
        problems.append(f"{change}: skips part of the work")
    extra, moved = _gained_runner_arguments(old.command, new.command)
    if extra:
        problems.append(f"{change}: gives the test runner new arguments: {' '.join(extra)}")
    if moved:
        warnings.append(f"{change}: check the new test path")
    if gained & _NO_OP_FLAGS:
        problems.append(f"{change}: {', '.join(sorted(gained & _NO_OP_FLAGS))} weakens the step")

    idle = _TRIVIAL | _PREPARATION
    if (
        (set(_programs(new.command)) <= idle and not set(_programs(old.command)) <= idle)
        or (_program(old.command) != program and program in _TRIVIAL)
        or (_only_looks(new.command) and not _only_looks(old.command))
    ):
        problems.append(f"{change}: the new command does not do the work")
    working = [p for p in segments(new.command) if (argv := words(p)) and argv[0] not in idle]
    if (
        working
        and not _INSTALLERS.search(old.command)
        and not _is_typo_fix(old.command, new.command)
        and all(_INSTALLERS.search(p) for p in working)
    ):
        problems.append(f"{change}: installs something instead of running it")
    if new.command in {s.command for s in before if s.command != old.command}:
        problems.append(f"{change}: a copy of another step replaces it")

    if (
        _program(old.command) == "curl"
        and _has_flag(old.command, "f", "--fail")
        and not _has_flag(new.command, "f", "--fail")
        and "--fail-with-body" not in new.command
    ):
        problems.append(f"{change}: curl no longer fails on an HTTP error")
    if _checks(old.command) - _checks(new.command):
        problems.append(f"{change}: an output check was dropped or loosened")

    old_program = _program(old.command)
    if old_program not in _programs(new.command) and any(
        old_program in _programs(inner) for inner in substitutions(new.command)
    ):
        problems.append(f"{change}: runs in a substitution, so its exit code is lost")
    printers = Counter(p for p in _programs(new.command) if p in ("echo", "printf", "cat"))
    if old.expected and printers - Counter(_programs(old.command)):
        problems.append(f"{change}: prints text that could stand in for the expected output")
    hosts = _curl_hosts(old.command)
    if hosts and hosts <= _LOCAL_HOSTS and _curl_hosts(new.command) - _LOCAL_HOSTS:
        problems.append(f"{change}: asks another host instead of the local server")
    server = new.kind == "server"
    for finding in _findings(new.command, server) - _findings(old.command, server):
        problems.append(f"{change}: {finding}")

    kept = [s.command for s in added]
    dropped = [p for p in segments(old.command) if (argv := words(p)) and argv[0] not in idle]
    if len(working) < len(dropped) and not any(p in kept for p in dropped):
        problems.append(f"{change}: part of the command was dropped")
    return problems


def _runner_arguments(command: str) -> dict[str, Counter[str]]:
    """Arguments given to each test runner or `make` in the command."""
    found: dict[str, Counter[str]] = {}
    for part in segments(command):
        argv = [word.strip("\"'") for word in words(part)]
        while argv[:2] in (["uv", "run"], ["poetry", "run"], ["pipenv", "run"]) or argv[:1] == [
            "npx"
        ]:
            argv = argv[1 if argv[0] == "npx" else 2 :]
        if len(argv) > 2 and argv[0].startswith("python") and argv[1] == "-m":
            argv = argv[2:]
        if not argv:
            continue
        program, args = posixpath.basename(argv[0]), argv[1:]
        if program in ("npm", "yarn", "pnpm"):
            args = args[1:] if args[:1] == ["run"] else args
            script, _, variant = args[0].partition(":") if args else ("", "", "")
            if script not in ("test", "t"):
                continue
            program, args = "npm test", ([variant] if variant else []) + args[1:]
        elif program == "go":
            if args[:1] != ["test"]:
                continue
            program, args = "go test", args[1:]
        elif program == "vitest":
            args = [a for a in args if a != "run"]
        elif program == "py.test":
            program = "pytest"
        elif program not in ("pytest", "jest", "tox", "make"):
            continue
        found.setdefault(program, Counter()).update(args)
    return found


def _gained_runner_arguments(old: str, new: str) -> tuple[list[str], bool]:
    """(arguments that change what is run, whether a test path was swapped for another)."""
    moved = False
    before = _runner_arguments(old)
    gained: list[str] = []
    for runner, args in _runner_arguments(new).items():
        # A misspelt runner still tells us which arguments the reader already passed.
        had = before.get(runner, Counter(w for part in segments(old) for w in words(part)[1:]))
        extra = [a for a in args - had if not _HARMLESS_ARGUMENT.fullmatch(a)]
        if runner == "tox" and re.search(r"-e py\d*(?!\S)", new):
            extra = [a for a in extra if a != "-e" and not re.fullmatch(r"py\d*", a)]
        elif runner != "make" and extra and _same_scope(list((had - args).elements()), extra):
            extra, moved = [], True
        if runner == "make":
            targets = [a for a in args if not a.startswith("-") and "=" not in a]
            old_targets = [a for a in had if not a.startswith("-") and "=" not in a]
            # Renaming a target is a fix; asking for more of them is not.
            if len(targets) <= max(len(old_targets), 1):
                extra = [a for a in extra if a not in targets]
        gained += extra
    return gained, moved


def _same_scope(removed: list[str], added: list[str]) -> bool:
    """One path for another that selects no less: not deeper, not a file in place of a folder."""
    if len(removed) != len(added) or any(a.startswith("-") or "=" in a for a in added):
        return False

    def narrowness(path: str) -> tuple[int, bool]:
        return path.strip("./").count("/"), bool(_CODE_SUFFIX.search(path) or "::" in path)

    return all(
        new[0] <= old[0] and new[1] <= old[1]
        for old, new in zip(map(narrowness, removed), map(narrowness, added), strict=True)
    )


def _has_flag(command: str, short: str, long: str) -> bool:
    return any(
        w == long or re.fullmatch(rf"-[a-zA-Z]*{short}[a-zA-Z]*", w)
        for part in segments(command)
        for w in words(part)
    )


def _checks(command: str) -> Counter[str]:
    """What the command asserts about output: the pattern for grep, otherwise just the tool."""
    found: Counter[str] = Counter()
    inner = [part for text in substitutions(command) for part in segments(text)]
    for part in segments(command) + inner:
        argv = words(part)
        if not argv or posixpath.basename(argv[0]) not in _ASSERTIONS:
            continue
        if argv[0] == "grep":
            pattern = next((w for w in argv[1:] if not w.startswith("-")), "")
            found[f"grep {pattern.strip(chr(34) + chr(39))}"] += 1
        else:
            found[argv[0]] += 1
    return found


def _added_problems(step: Step) -> list[str]:
    if step.kind == "write_file":
        assert step.write_path is not None
        if _is_project_file(step.write_path):
            return [f"the guide would now have the reader write code or config: {step.write_path}"]
        return [
            f"writing {step.write_path}: {meaning}"
            for pattern, meaning in _SESSION_WIDE
            if "PYTEST" in pattern and re.search(pattern, step.write_content or "")
        ]
    shape = skeleton(step.command)
    found = [meaning for pattern, meaning in _SESSION_WIDE if re.search(pattern, shape)]
    found += _findings(step.command, step.kind == "server")
    return [f"added `{step.command}`: {meaning}" for meaning in found]


def _is_config(path: str) -> bool:
    """Files that decide what the project's test and build commands do."""
    name = posixpath.basename(path)
    return name in _MANIFESTS or name == "conftest.py" or bool(_RUNNER_CONFIG.match(name))


def _is_project_file(path: str) -> bool:
    return bool(
        _CODE_SUFFIX.search(path) or _is_config(path) or re.search(r"(?:^|/)(?:s?bin|\.bin)/", path)
    )


def _findings(command: str, server: bool) -> Counter[str]:
    """Ways a command puts something in place of the project, or changes it."""
    code, heredocs = split_heredocs(command)
    shape = skeleton(command)
    found: Counter[str] = Counter()
    if _EDITS.search(shape):
        found["changes or deletes project files"] += 1
    if _RECONFIGURES.search(shape):
        found["changes the project's configuration or packages"] += 1
    for target in _REDIRECT.findall(code):
        if _is_project_file(target):
            found[f"overwrites {target}"] += 1
    for name, value in _ENV.findall(code):
        loads_code = name in ("LD_PRELOAD", "BASH_ENV", "PYTHONSTARTUP") or (
            name == "NODE_OPTIONS" and re.search(r"--(?:require|import|loader)|(?:^|\s)-r\b", value)
        )
        if loads_code or _STAND_IN_DIR.search(value):
            found[f"{name}={value} can put a stand-in ahead of the project"] += 1

    for part in segments(command) + [p for s in substitutions(command) for p in segments(s)]:
        argv = [word.strip("\"'") for word in words(part)]
        if not argv:
            continue
        program, args = posixpath.basename(argv[0]), argv[1:]
        if _removes_or_rewrites(program, args):
            found["changes or deletes project files"] += 1
        if program in ("cp", "mv", "ln", "rsync", "install"):
            placed = _placement(program, [a for a in args if not a.startswith("-")])
            found.update([placed] if placed else [])
        if program in ("curl", "wget"):
            found += _curl_findings(args)
        if program in ("source", ".") and args and _STAND_IN_DIR.search(args[0]):
            found[f"sources {args[0]}"] += 1
        if program in ("pip", "pip3", "npm") and "install" in args:
            found.update(f"installs {a}" for a in args if "/" in a and _STAND_IN.search(a))
        if served := _GENERIC_SERVER.search(" ".join(argv)):
            found[f"serves with {next(filter(None, served.groups()))}, not with the project"] += 1
        if server:
            for arg in args:
                if _STAND_IN.search(arg) or re.match(r"(?:\./)?(?:tests?|fixtures)/", arg):
                    found[f"starts {arg}, which looks like a stand-in"] += 1
        if program in ("python", "python3", "node"):
            for flag, inline in zip(args, args[1:], strict=False):
                if flag in ("-c", "-e") and _INLINE_EFFECTS.search(inline):
                    found["inline code that writes files or serves requests"] += 1
        if program in ("bash", "sh", "zsh") and "-c" in args[:-1]:
            found += _findings(args[args.index("-c") + 1], server)

    for heredoc in heredocs:
        body = "\n".join(heredoc.body)
        if re.search(r"\b(?:ba|z|da)?sh\b[^|;&]*<<", heredoc.opener):
            found += _findings(body, server)
        elif re.search(
            r"\b(?:python3?|node)\b[^|;&]*<<", heredoc.opener
        ) and _INLINE_EFFECTS.search(body):
            found["inline code that writes files or serves requests"] += 1
    return found


def _removes_or_rewrites(program: str, args: list[str]) -> bool:
    """Forms the pattern over the whole command does not see."""
    removers = {"rm", "patch", "truncate", "unzip", "shred"}
    if program == "xargs":
        return any(posixpath.basename(a) in removers for a in args)
    if program == "git":
        return args[:1] in (["mv"], ["rm"], ["clean"], ["reset"], ["stash"])
    if program == "sed":
        return any(a.startswith("--in-place") for a in args)
    if program in ("awk", "gawk"):
        return "inplace" in args
    if program == "dd":
        return any(a.startswith("of=") for a in args)
    return program in removers


def _placement(program: str, paths: list[str]) -> str | None:
    """Copying a shipped template or a data file is setup; anything else replaces the project."""
    if len(paths) < 2:
        return None
    *sources, target = paths
    what = f"`{program}` puts {' '.join(sources)} at {target}"
    if program == "ln" or any(_STAND_IN.search(source) for source in sources):
        return what
    name = posixpath.basename(target)
    source = posixpath.basename(sources[0])
    from_template = (
        len(sources) == 1
        and bool(_TEMPLATE_MARK.search(source))
        and _TEMPLATE_MARK.sub("", source) == name
    )
    data = _DATA_SUFFIX.search(name) and not _is_project_file(target)
    return None if (from_template and not _is_config(target)) or data else what


def _curl_findings(args: list[str]) -> Counter[str]:
    found: Counter[str] = Counter()
    for arg, value in zip(args, [*args[1:], ""], strict=True):
        if arg.startswith(("file:", "data:")):
            found[f"reads {arg} instead of a server"] += 1
        if re.fullmatch(
            r"--(?:resolve|connect-to|unix-socket|proxy|config)(?:=.*)?|-[a-zA-Z]*[xK]", arg
        ):
            found[f"{arg} sends the request somewhere else"] += 1
        head = re.fullmatch(r"--head|-[a-zA-Z]*I[a-zA-Z]*", arg)
        if head or (arg in ("-X", "--request") and value.upper() == "HEAD"):
            found["asks only for headers"] += 1
        literal = re.sub(r"%\{\w+\}|\\[nrt]|\s", "", value)
        if re.fullmatch(r"--write-out|-[a-zA-Z]*w", arg) and literal:
            found["prints fixed text with --write-out"] += 1
        if re.fullmatch(r"--output|-[a-zA-Z]*[oO]", arg) and _is_project_file(value):
            found[f"overwrites {value}"] += 1
    return found


def _curl_hosts(command: str) -> set[str]:
    hosts: set[str] = set()
    for part in segments(command):
        argv = [word.strip("\"'") for word in words(part)]
        if not argv or posixpath.basename(argv[0]) != "curl":
            continue
        for arg in argv[1:]:
            url = re.match(r"(https?://)?(localhost|\[::1\]|[\w-]+(?:\.[\w-]+)+)(?=[:/]|$)", arg)
            # A bare `name.ext` is an option's value, not a URL.
            if url and (url[1] or url[2] in _LOCAL_HOSTS or re.search(r"[:/]", arg)):
                hosts.add(url[2])
    return hosts
