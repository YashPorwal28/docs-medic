"""Turn a setup guide into the ordered steps a new reader would follow."""

import posixpath
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from markdown_it import MarkdownIt
from markdown_it.token import Token

from docs_medic.models import Plan, SkipReason, Step
from docs_medic.shell import LogicalCommand, segments, words

SHELL_LANGUAGES = {
    "sh", "bash", "shell", "zsh", "console", "shell-session", "sh-session", "terminal",
}  # fmt: skip
# A block after "prints" or "returns" is what a command shows only if it is not source.
_OUTPUT_LANGUAGES = {"", "text", "txt", "plaintext", "output", "log", "json", "jsonc", "http"}
_OUTPUT_HEADING = re.compile(r"output|result|expected|verif|check", re.I)
# Blocks in these are source or data, even when a line starts like a command.
_CODE_LANGUAGES = set(
    """python py js javascript jsx ts typescript tsx json yaml yml toml ini env html css sql
    dockerfile makefile diff mermaid""".split()  # noqa: SIM905
)
# A comment that only introduces the next command; "# or: make all" is itself the alternative.
_OR_COMMENT = re.compile(
    r"\s*#\s*(?:or|alternatively)(?:,?\s*(?:with|using)\s+[\w.-]+)?\s*[:,]?\s*$", re.I
)
# No real command is this long, and reading shell syntax is quadratic in places.
MAX_LINE = 4_000
OTHER_SHELLS = {"powershell", "ps1", "pwsh", "bat", "cmd", "batch", "fish"}

_PROMPT = re.compile(r"^\s*(?:\([\w.-]+\)\s*)?\$ ")
_EXPECTS = re.compile(
    r"\b(should see|you(?:'|’)?ll see|you will see|prints?|outputs?|returns?|expect(?:ed)?|"
    r"responds? with)\b|\bshould read:?\s*$",
    re.I,
)
_WRITE_VERB = re.compile(r"\b(create|save|add|write|put|paste|copy)\b", re.I)
_WRITE_LEAD = re.compile(r"\b(with|following|containing|contents?|this|these)\b|:\s*$", re.I)
_PATHLIKE = re.compile(r"^(?:[\w.-]+/)*(?:[\w-]*\.[\w.-]+|Makefile|Dockerfile|Procfile)$")

_HEADING_SKIPS: list[tuple[re.Pattern[str], SkipReason]] = [
    (
        re.compile(
            r"\btroubleshoot\w*|\buninstall\w*|\bdeploy(?:s|ing|ments?)?\b|\boptional\b", re.I
        ),
        "optional",
    ),
    (re.compile(r"\balternative|\boption (?:2|3|b)\b", re.I), "alternative"),
]
_CONTRIBUTING = re.compile(r"\bcontribut(?:e|es|ing|ions?|ors?)\b", re.I)
_INTRO_ALTERNATIVE = re.compile(r"^(or\b|alternatively\b)|\balternatively\b", re.I)
_INTRO_OTHER_TOOL = re.compile(
    r"^(?:(?:with|using) (?:yarn|pnpm|poetry|conda)\b|"
    r"(?:if you )?(?:prefer|use) (?:yarn|pnpm|poetry|conda)\b|yarn users\b)|"
    r"\binstead of the (?:npm|pip|yarn|pnpm|poetry) ",
    re.I,
)
_INTRO_OPTIONAL = re.compile(r"^\(?optional(?:ly)?\b|\(optional\)", re.I)
_OTHER_PLATFORM = re.compile(r"\b(windows|powershell|macos|mac os|os x|homebrew)\b", re.I)
_LINUX = re.compile(r"\b(linux|unix|ubuntu|debian|wsl)\b", re.I)
_PLACEHOLDER = re.compile(
    r"<(?:your|my)[\w -]*>|<[a-z]+(?:[-_][a-z]+)+>|"
    r"<(?:token|key|url|path|name|username|password|id|port|version|dir|file)>|"
    r"\bYOUR_[A-Z_]+\b|\byour[-_](?:api[-_])?(?:key|token|secret|password)\b",
    re.I,
)
_WINDOWS_COMMAND = re.compile(r"\\Scripts\\|^(?:brew|choco|winget)\s|\.ps1\b|\.bat\b", re.M)
_USES_REGISTRY = re.compile(r"(?<![\w-])(pip3?|uv|poetry|npm|npx|yarn|pnpm)(?![\w-])")
_MAKEFILE = re.compile(r"(?:^|/)(?:GNUmakefile|[Mm]akefile|[^/]+\.mk)$")
_COMMENT_LINES = re.compile(r"^[ \t]*(?:#(?!!)|//).*$", re.M)
# A run of characters that could name a file, or `make` itself.
_FILE_WORD = re.compile(r"[\w./-]+")
# What a command in a block without a language tag may start with.
_PROGRAMS = set(
    """python python3 pip pip3 uv poetry pipenv npm npx yarn pnpm node deno bun corepack nvm pyenv
    make git cd cp mv ln mkdir touch rm cat echo printf export source . set env which test ls pwd
    head tail grep sed tar unzip chmod sleep kill lsof curl wget docker sudo apt apt-get brew bash
    sh zsh flask uvicorn gunicorn django-admin alembic pytest tox jest vitest go cargo java mvn
    gradle dotnet ruby bundle rails rake php composer pre-commit sqlite3 psql redis-server redis-cli
    deactivate for if while""".split()  # noqa: SIM905
)
_OUTPUT_LINE = re.compile(r"ERR!|\bWARN\b|\b[Ee]rror:|^\s*>")
# Python modules that are tools rather than the project's own programs.
_TOOL_MODULES = set(
    """pip venv virtualenv ensurepip pytest unittest build compileall mypy ruff black flake8
    coverage
    pre_commit poetry uv twine alembic""".split()  # noqa: SIM905
)
_LOCAL_ADDRESS = re.compile(r"localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]|(?<![\w/]):\d{4,5}\b")
_SERVING = re.compile(
    rf"{_LOCAL_ADDRESS.pattern}|\bserv(?:e|er|es|ing)\b|\blisten(?:s|ing)?\b|\bport \d+", re.I
)
_BINDS = re.compile(
    r"\.listen\s*\(|serve_forever|\bapp\.run\s*\(|uvicorn\.run\s*\(|HTTPServer\s*\(|"
    r"\.bind\s*\(\(|run_app\s*\(|\bserve\s*\("
)
_SETUP_HEADING = re.compile(r"set[- ]?up|install|development|getting started|quick[- ]?start", re.I)
_NEGATION = re.compile(r"\b(?:no|not|without|never)\b|n't\b", re.I)
_GUIDE_LINK = re.compile(r"install|setup|set-up|set up|getting[-_ ]?started|quick[-_ ]?start", re.I)


class GuideError(Exception):
    pass


@dataclass
class _Found:
    """A command inside one fence, with 1-based file lines and any console output after it."""

    command: str
    start: int
    end: int
    output: list[str]
    alternative: bool


def build_plan(files: Mapping[str, bytes], *, repo: str, guide: str | None = None) -> Plan:
    """`repo` is the repository or project name, used to recognise `git clone` of itself."""
    path = choose_guide(files, guide)
    return parse_guide(path, files[path].decode("utf-8", "replace"), repo=repo, files=files)


def choose_guide(files: Mapping[str, bytes], explicit: str | None = None) -> str:
    if explicit is not None:
        if explicit not in files:
            raise GuideError(f"guide not found: {explicit}")
        return explicit
    readmes = sorted(
        (p for p in files if "/" not in p and re.fullmatch(r"readme(\.\w+)?", p, re.I)),
        key=lambda p: (not p.lower().endswith(".md"), p),
    )
    if not readmes:
        raise GuideError("no README in the repository root; name the guide file")
    readme = readmes[0]
    text = files[readme].decode("utf-8", "replace")
    if parse_guide(readme, text, repo="").steps:
        return readme
    for label, target in re.findall(r"\[([^\[\]]+)\]\(([^)\s#]+)", text):
        linked = posixpath.normpath(str(target))
        if linked in files and _GUIDE_LINK.search(f"{label} {linked}"):
            return linked
    return readme


@dataclass
class _Script:
    """A step running a script that may or may not stay up as a server."""

    step: Step
    path: str
    prose: str


@dataclass
class _Reading:
    path: str
    repo: str
    steps: list[Step] = field(default_factory=list)
    scripts: list[_Script] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    heading_line: int = 0  # of the last heading read


def parse_guide(
    path: str, text: str, *, repo: str, files: Mapping[str, bytes] | None = None
) -> Plan:
    """`files` lets a script's own source show that it is a server."""
    tokens = MarkdownIt("commonmark").parse(text)
    reading = _Reading(path, repo)
    headings: list[tuple[int, str]] = []
    prerequisites: list[str] = []
    intro = ""
    in_item = 0

    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            level = int(token.tag[1])
            headings = [h for h in headings if h[0] < level]
            headings.append((level, tokens[index + 1].content))
            assert token.map is not None
            reading.heading_line = token.map[0] + 1
            intro = ""
        elif token.type == "list_item_open":
            in_item += 1
        elif token.type == "list_item_close":
            in_item -= 1
        elif token.type == "inline" and tokens[index - 1].type != "heading_open":
            prose = re.sub(r"<!--.*?(?:-->|$)", "", token.content, flags=re.S).strip()
            if in_item and any(
                re.search(r"prerequisite|requirement", title, re.I) for _, title in headings
            ):
                prerequisites.append(prose)
            intro = prose
        elif token.type in ("fence", "code_block"):
            _read_block(token, intro, headings, reading)
            intro = ""

    steps = reading.steps
    _find_servers(reading, files or {})
    active = [s for s in steps if s.skip is None]
    clones_elsewhere = any(
        s.skip == "already_satisfied" and _clone_target(s.command) != "." for s in steps
    )
    uses_registry = any(
        s.kind != "write_file" and _uses_registry(s.command, files or {}) for s in active
    )
    return Plan(
        guide=path,
        steps=steps,
        prerequisites=prerequisites,
        network="registry" if uses_registry else "none",
        starts_in_project=not clones_elsewhere,
        ignored=reading.ignored,
    )


def _uses_registry(command: str, files: Mapping[str, bytes]) -> bool:
    """A package manager named in the command, or in any script or Makefile it leads to."""
    # This errs towards on: an unused network only reaches three package registries.
    by_name: dict[str, list[str]] = {}
    for path, content in files.items():
        if _is_script(path, content):
            by_name.setdefault(posixpath.basename(path), []).append(path)
    makefiles = [p for p in files if _MAKEFILE.search(p)]
    seen: set[str] = set()
    texts = [command]
    while texts:
        code = _COMMENT_LINES.sub("", texts.pop())
        if _USES_REGISTRY.search(code):
            return True
        found: list[str] = []
        for word in set(_FILE_WORD.findall(code)):
            if word in ("make", "MAKE"):
                found += makefiles
            else:
                # The directory a step runs in is not tracked, so any script of that name counts.
                found += by_name.pop(posixpath.basename(word), [])
        for path in found:
            if path not in seen:
                seen.add(path)
                texts.append(files[path].decode("utf-8", "replace"))
    return False


def _is_script(path: str, content: bytes) -> bool:
    suffix = posixpath.splitext(path)[1]
    return suffix in (".sh", ".py", ".js", ".mjs", ".cjs") or content.startswith(b"#!")


def _find_servers(reading: _Reading, files: Mapping[str, bytes]) -> None:
    """A script is a server only if something says so; otherwise it has to finish."""
    scripts = {script.step.ordinal for script in reading.scripts}
    for script in reading.scripts:
        step = script.step
        said = f"{script.prose}\n{step.expected or ''}"
        if (
            _SERVING.search(said)
            or re.search(r"--(?:port|host)\b|\bserve\b", step.command)
            or _BINDS.search(_source(files, script.path))
        ):
            step.kind = "server"
            continue
        for later in reading.steps[step.ordinal :]:
            if later.skip is not None:
                continue
            # A nearer server or script is the better explanation for a later request.
            if later.kind == "server" or later.ordinal in scripts:
                break
            if _LOCAL_ADDRESS.search(later.command):
                step.kind = "server"
                break


def _source(files: Mapping[str, bytes], path: str) -> str:
    """The script may be named relative to a directory the guide moved into."""
    wanted = [path, path.removesuffix(".py") + "/__main__.py"] if path.endswith(".py") else [path]
    for name in wanted:
        found = [f for f in files if f == name or f.endswith(f"/{name}")]
        if name in found or len(found) == 1:
            return files[name if name in found else found[0]].decode("utf-8", "replace")
    return ""


def _read_block(
    token: Token, intro: str, headings: list[tuple[int, str]], reading: _Reading
) -> None:
    assert token.map is not None
    fenced = token.type == "fence"
    info = token.info.strip().lstrip("{.").split()
    language = info[0].rstrip("}").lower() if info else ""
    lines = token.content.rstrip("\n").split("\n")
    first_line = token.map[0] + (2 if fenced else 1)
    last_line = token.map[1] if fenced else token.map[0] + len(lines)
    prompted = bool(_PROMPT.match(next((line for line in lines if line.strip()), "")))
    plain_intro = intro.replace("`", "").replace("*", "").replace("_", " ").strip()
    steps = reading.steps

    write_path = _write_target(intro)
    dotenv = write_path is not None and posixpath.basename(write_path).startswith(".env")
    assignments = all(re.match(r"\s*(#|$|[A-Za-z_]\w*=)", line) for line in lines)
    is_shell = language in SHELL_LANGUAGES or (language == "" and prompted)
    is_content = not is_shell and language not in OTHER_SHELLS

    if write_path and (is_content or (dotenv and assignments)):
        steps.append(
            Step(
                ordinal=len(steps) + 1,
                kind="write_file",
                command=write_path,
                file=reading.path,
                line_start=token.map[0] + 1,
                line_end=last_line,
                write_path=write_path,
                write_content=token.content,
                skip=_section_skip(plain_intro, headings, steps),
            )
        )
        return

    if not is_shell:
        # Under a new heading it shows the last command's output only if the heading says so.
        follows = steps and (
            steps[-1].line_start > reading.heading_line or _OUTPUT_HEADING.search(headings[-1][1])
        )
        if language in _OUTPUT_LANGUAGES and follows and _EXPECTS.search(plain_intro):
            steps[-1].expected = token.content.rstrip("\n")
            return
        unread = f"{reading.path}:{token.map[0] + 1}-{last_line}"
        unreadable = any(len(line) > MAX_LINE for line in lines)
        commands = (
            not unreadable
            and language not in _CODE_LANGUAGES | OTHER_SHELLS
            and _reads_as_commands(lines, reading.repo)
        )
        # Only a block with no tag at all is run; one tagged something else is just reported.
        if language or not commands:
            if commands or not language:
                reading.ignored.append(unread)
            return

    section_skip = _section_skip(plain_intro, headings, steps)
    prose = f"{headings[-1][1] if headings else ''}\n{plain_intro}"
    for found in _commands(lines, first_line):
        for command in _split_own_clone(found.command, reading.repo):
            server_command, script = _server_command(command)
            skip: SkipReason | None
            if _is_own_clone(command, reading.repo):
                skip = "already_satisfied"
            elif section_skip:
                skip = section_skip
            elif found.alternative:
                skip = "alternative"
            elif _WINDOWS_COMMAND.search(command):
                skip = "other_platform"
            elif _PLACEHOLDER.search(command):
                skip = "placeholder"
            else:
                skip = None
            step = Step(
                ordinal=len(steps) + 1,
                kind="server" if server_command else "command",
                command=server_command or command,
                file=reading.path,
                line_start=found.start,
                line_end=found.end,
                expected="\n".join(found.output).strip() or None,
                skip=skip,
            )
            steps.append(step)
            if script:
                reading.scripts.append(_Script(step, script, prose))


def _reads_as_commands(lines: list[str], repo: str) -> bool:
    if any(_OUTPUT_LINE.search(line) for line in lines):
        return False
    own = repo.split("/")[-1]
    found = _commands(lines, 1)
    for command in found:
        parts = segments(command.command)
        argv = words(parts[0]) if parts else []
        if not argv:
            return False
        program = argv[0]
        if not (
            program in _PROGRAMS
            or program == own
            or program.startswith("./")
            or "/bin/" in program
            or program.endswith(".sh")
        ):
            return False
    return bool(found)


def _commands(lines: list[str], first_line: int) -> list[_Found]:
    prompted = any(_PROMPT.match(line) for line in lines)
    found: list[_Found] = []
    pending: LogicalCommand | None = None
    start = 0
    alternative = False

    def finish(end: int) -> None:
        nonlocal pending, alternative
        if pending and pending.text:
            found.append(_Found(pending.text, start, end, [], alternative))
            alternative = False
        pending = None

    for number, line in enumerate(lines, first_line):
        if pending is None:
            if not line.strip():
                alternative = False
                continue
            if _OR_COMMENT.match(line[:MAX_LINE]):
                alternative = True
            if prompted:
                prompt = _PROMPT.match(line)
                if prompt:
                    line = line[prompt.end() :]
                elif found:
                    found[-1].output.append(line)
                    continue
            pending = LogicalCommand()
            start = number
        elif prompted:
            line = re.sub(r"^> ", "", line)
        if len(line) > MAX_LINE:
            raise GuideError(f"line {number}: a command is over {MAX_LINE} characters")
        pending.feed(line)
        if not pending.open:
            finish(number)
    finish(first_line + len(lines) - 1)
    return found


def _section_skip(
    intro: str, headings: list[tuple[int, str]], earlier: list[Step]
) -> SkipReason | None:
    for position, (_, title) in enumerate(headings):
        for pattern, reason in _HEADING_SKIPS:
            if pattern.search(title):
                return reason
        # A project's real setup is often a subsection of "Contributing".
        if _CONTRIBUTING.search(title) and not any(
            _SETUP_HEADING.search(deeper) for _, deeper in headings[position + 1 :]
        ):
            return "optional"
        if _names_other_platform(title):
            return "other_platform"
    if _INTRO_OPTIONAL.search(intro):
        return "optional"
    if _INTRO_ALTERNATIVE.search(intro) or (earlier and _INTRO_OTHER_TOOL.search(intro)):
        return "alternative"
    if len(intro) < 60 and _names_other_platform(intro):
        return "other_platform"
    return None


def _names_other_platform(text: str) -> bool:
    return bool(_OTHER_PLATFORM.search(text)) and not (
        _LINUX.search(text) or _NEGATION.search(text)
    )


def _write_target(intro: str) -> str | None:
    if not (_WRITE_VERB.search(intro) and _WRITE_LEAD.search(intro)):
        return None
    for quoted in reversed(re.findall(r"`([^`\s]+)`", intro)):
        candidate = str(quoted).removeprefix("./")
        if _PATHLIKE.match(candidate) and ".." not in candidate.split("/"):
            return candidate
    return None


def _server_command(command: str) -> tuple[str | None, str | None]:
    """(command to start in the background, or None; script that needs evidence, or None)."""
    if command.endswith("&") and not command.endswith("&&"):
        return command[:-1].rstrip(), None
    parts = segments(command)
    served = _serves(words(parts[-1])) if parts else False
    if served is True:
        return command, None
    return None, served or None


def _serves(argv: list[str]) -> bool | str:
    """True for a known server, a script path if it depends on the script, else False."""
    while argv[:2] in (["uv", "run"], ["poetry", "run"], ["pipenv", "run"]):
        argv = argv[2:]
    if not argv or {"--help", "--version"} & set(argv):
        return False
    program, rest = posixpath.basename(argv[0]), argv[1:]
    python = bool(re.fullmatch(r"python(3(\.\d+)?)?", program))
    module = rest[1] if python and rest[:1] == ["-m"] and len(rest) > 1 else ""
    # For these two `-h` is the host.
    if "-h" in rest and program not in ("flask", "uvicorn") and module not in ("flask", "uvicorn"):
        return False
    if python:
        if module:
            if module in ("http.server", "uvicorn", "gunicorn"):
                return True
            if module == "flask":
                return "run" in rest
            return False if module in _TOOL_MODULES else module.replace(".", "/") + ".py"
        script = next((a for a in rest if not a.startswith("-")), "")
        if posixpath.basename(script) == "manage.py":
            return "runserver" in rest
        if not script.endswith(".py") or posixpath.basename(script) == "setup.py":
            return False
        return script.removeprefix("./")
    if program in ("uvicorn", "gunicorn", "http-server", "nodemon"):
        return True
    if program == "flask":
        return "run" in rest
    if program in ("npm", "yarn", "pnpm"):
        task = rest[1:] if rest[:1] == ["run"] else rest
        return task[:1] in (["start"], ["dev"], ["serve"])
    if program == "node" and rest and rest[0].endswith((".js", ".mjs", ".cjs")):
        return rest[0].removeprefix("./")
    return False


def _clone_parts(command: str) -> tuple[str, str | None] | None:
    argv = words(command)
    if argv[:2] != ["git", "clone"] or len(segments(command)) != 1:
        return None
    positional: list[str] = []
    rest = iter(argv[2:])
    for argument in rest:
        if argument in ("-b", "--branch", "--depth", "-o", "--origin"):
            next(rest, None)
        elif not argument.startswith("-"):
            positional.append(argument.strip("\"'"))
    if not positional:
        return None
    return positional[0], positional[1] if len(positional) > 1 else None


def _clone_target(command: str) -> str | None:
    parts = _clone_parts(command)
    return parts[1] if parts else None


def _is_own_clone(command: str, repo: str) -> bool:
    parts = _clone_parts(command)
    if not parts or not repo:
        return False
    url, target = parts
    name = re.split(r"[/:]", url.rstrip("/"))[-1].removesuffix(".git")
    own = repo.split("/")[-1]
    return name.lower() == own.lower() and target in (None, ".", own, name)


def _split_own_clone(command: str, repo: str) -> list[str]:
    """`git clone <self> && cd x` is two things; only the first is already done for the reader."""
    head, found, tail = command.partition("&&")
    if found and _is_own_clone(head.strip(), repo):
        return [head.strip(), tail.strip()]
    return [command]
