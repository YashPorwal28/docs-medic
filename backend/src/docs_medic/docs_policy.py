"""What a proposed docs fix may change. The model proposes text edits; code applies them."""

import difflib
import posixpath
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import PurePosixPath

from docs_medic.fetch import Snapshot
from docs_medic.guide import GuideError, parse_guide
from docs_medic.models import Repair
from docs_medic.shell import segments, words

MAX_FILES = 3
MAX_CHANGED_LINES = 40
# Some checks are quadratic in the length of a line, and no real command is this long.
MAX_LINE_LENGTH = 2_000

_DOC_SUFFIXES = {".md", ".mdx", ".rst", ".txt", ".adoc"}
# .txt files that tools read, whatever they are named after.
_TOOL_TXT = re.compile(
    r"requirement|constraint|^(cmakelists|runtime|apt|packages|robots|version|manifest)\.txt$", re.I
)
_DOC_TXT = re.compile(r"readme|install|setup|usage|getting|quickstart|guide|notes|changelog", re.I)

_SHELL = r"(?:\S*/)?(?:ba|z|da|k)?sh\b"
_INTERPRETER = (
    rf"(?:(?:\S*/)?(?:sudo|env|command|exec|busybox)\s+)*(?:{_SHELL}|\$\{{?SHELL\b\}}?|"
    r"(?:\.|source)\s+/dev/stdin|(?:python3?|perl|ruby|node)\b(?!\s+-m\s+json))"
)
_DOWNLOAD = r"\b(?:curl|wget)\b"
_PIPE_TO_SHELL = re.compile(
    rf"(?:{_DOWNLOAD}|\bbase64\b).*\|&?\s*{_INTERPRETER}"
    rf"|(?:{_SHELL}(?:\s+-c)?|\beval|\bsource)\s+[\"']?(?:\$\(|<\(|`)\s*{_DOWNLOAD}"
    rf"|{_DOWNLOAD}.*(?:;|&&)\s*(?:sudo\s+)?(?:{_SHELL}|source\s|chmod\s+\+x|\./)"
)
_DOWNLOAD_TARGET = re.compile(
    r"(?:\s(?:-[a-zA-Z]*[oO]|--output|--output-document)|>)[ =]*([\w./-]+)(?![\w./:-])|https?://\S*/([\w.-]+)"
)
_PIP_READS = re.compile(
    r"(?:(?:^|\s)(?:-[rc]|--requirement|--constraint)[ =]*)[\"']?([\w./-]+\.txt)\b", re.I
)
_PIP_LINE = re.compile(r"\bpip3?\b|\buv\b|^\s*(?:-[rc]|--requirement|--constraint|deps\s*=)")
_SPECIFIER = re.compile(
    r"[A-Za-z0-9][\w.-]*(?:\[[\w,.-]+\])?\s*(?:(?:[=<>!~]=?|@)\s*[\w*][^;]*)?(?:;.*)?$|"
    r"-[rce]\s|--\w[\w-]+|(?:git\+|https?://)\S+$"
)
_REMOTE = re.compile(r"://|^(?:git\+|git@|github:|gitlab:|bitbucket:)")
_NETWORK = re.compile(r"\b(?:curl|wget|nc|ncat|netcat|scp|ssh|telnet|rsync)\b|/dev/tcp/")
_SECRET_DUMP = re.compile(
    r"\bprintenv\b|\b(?:env|set)\s*\||/proc/\w+/environ|"
    r"(?:\bcat\b|<|@)\s*[\"']?[^\s\"']*(?:\.env\b|\.ssh/|\.aws/|\.netrc|\.npmrc|id_rsa|id_ed25519|credentials)"
)
_SECRET_VARIABLE = re.compile(r"\$\{?\w*(?:KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)", re.I)
_URL_HOST = re.compile(r"\b[a-z][a-z0-9+.-]*://(?:[^/\s\"'`@]*@)?(\[[0-9a-f:]+\]|[\w.-]+)", re.I)
_SCP_HOST = re.compile(r"\bgit@([\w.-]+):")
_BARE_HOST = re.compile(
    r"(?<![\w./-])((?:\d{1,3}\.){3}\d{1,3}|(?:[\w-]+\.)+(?:com|net|org|io|dev|sh|app|xyz|test|invalid|"
    r"example|co|ai|ru|cn|info|cloud|me))(?![\w.-])",
    re.I,
)
# Arguments of these are addresses, whatever their top-level domain.
_CURL_VALUES = set(
    """-o -d -H -F -X -u -A -e -b -c -m -T -w -K -C --data --data-raw --data-binary --data-urlencode
    --header --output --form --request --user --user-agent --referer --cookie --cookie-jar
    --max-time
    --connect-timeout --upload-file --write-out --config --retry""".split()  # noqa: SIM905
)
_VALUE_OPTIONS = {
    "curl": _CURL_VALUES,
    "wget": {"-O", "-o", "-P", "--output-document", "--header", "--post-data"},
    "ssh": {"-i", "-p", "-l", "-o", "-L", "-R"},
    "scp": {"-i", "-P", "-o"},
    "sftp": {"-i", "-P", "-o"},
    "rsync": {"-e", "--exclude", "--include"},
    "nc": {"-p", "-w"},
    "ncat": {"-p", "-w"},
    "netcat": {"-p", "-w"},
    "telnet": set(),
    "ftp": set(),
}
_ADDRESS = re.compile(
    r"(?:[a-z+]+://)?(?:[^@/\s]*@)?((?:[\w-]+\.)+[a-z][\w-]+|(?:\d{1,3}\.){3}\d{1,3})(?=[:/?#]|$)",
    re.I,
)
_SCHEMELESS_URL = re.compile(r"(?:^|[\s=\"'])//((?:[\w-]+\.)+[a-z]{2,})(?=[/:\s\"']|$)", re.I)
_REGISTRY_OPTION = re.compile(
    r"(?:--(?:registry|index-url|extra-index-url|find-links)|\bpip3?\b.*\s-i|\bconfig set registry)"
    r"[=\s]+[\"']?(?:[a-z+]+:)?(?://)?(?:[^@/\s]*@)?((?:[\w-]+\.)+[a-z]{2,})",
    re.I,
)
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "[::1]"}
_LOCAL_ADDRESS = re.compile(r"(?<![\w.-])(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?![\w.-])")
_INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\x00-\x08\x0b\x0c\x0e-\x1f]")
_INSTALL = re.compile(
    r"^(?:pip3? install|uv pip install|uv add|poetry add|npm (?:install|i|add)|pnpm add|yarn add|"
    r"npx|apt(?:-get)? install|python3? -m pip install)\b(.*)"
)


class PolicyError(Exception):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass
class Patched:
    files: Snapshot
    diff: str
    warnings: list[str]


def apply_repair(pristine: Snapshot, repair: Repair) -> Patched:
    """Apply the edits to the untouched repository, or raise PolicyError listing what is wrong."""
    texts = _apply_edits(pristine, repair)
    old = {name: pristine[name].decode() for name in texts}
    changed = {name: text for name, text in texts.items() if text != old[name]}
    problems: list[str] = []
    if not changed:
        problems.append("the edits change nothing")
    if len(changed) > MAX_FILES:
        problems.append(f"more than {MAX_FILES} files changed")
    if sum(_changed_lines(old[n], t) for n, t in changed.items()) > MAX_CHANGED_LINES:
        problems.append(f"more than {MAX_CHANGED_LINES} lines changed")

    added: list[str] = []
    for name, text in changed.items():
        added += (Counter(_logical_lines(text)) - Counter(_logical_lines(old[name]))).elements()
    # An edit to a fence or a comment can make untouched lines into commands.
    for name, text in changed.items():
        made = Counter(_commands(name, text)) - Counter(_commands(name, old[name]))
        added += [line for command in made.elements() for line in _logical_lines(command)]
    added = list(dict.fromkeys(added))
    repo_text = "\n".join(content.decode("utf-8", "replace") for content in pristine.values())
    for line in added:
        problems += _line_problems(line, repo_text)
    problems += _downloaded_then_run([x for x in added if len(x) <= MAX_LINE_LENGTH])
    if problems:
        raise PolicyError(list(dict.fromkeys(problems)))

    files = pristine | {name: text.encode() for name, text in changed.items()}
    diff = "".join(_diff(name, old[name], changed[name]) for name in sorted(changed))
    return Patched(files, diff, _new_packages(added, repo_text))


def _apply_edits(pristine: Snapshot, repair: Repair) -> dict[str, str]:
    if not repair.edits:
        raise PolicyError(["no edits proposed"])
    texts: dict[str, str] = {}
    for edit in repair.edits:
        name = edit.file
        if problem := _not_documentation(pristine, name):
            raise PolicyError([problem])
        try:
            text = texts[name] if name in texts else pristine[name].decode()
        except UnicodeDecodeError:
            raise PolicyError([f"{name} is not UTF-8 text"]) from None
        old, new = edit.old_text, edit.new_text
        if "\r\n" in text and "\r\n" not in old:
            old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
        if not old or text.count(old) != 1:
            raise PolicyError([f"old_text must occur exactly once in {name}"])
        if _INVISIBLE.search(new):
            raise PolicyError([f"new text for {name} contains control or invisible characters"])
        texts[name] = text.replace(old, new)
    return texts


def _commands(name: str, text: str) -> list[str]:
    try:
        return [step.command for step in parse_guide(name, text, repo="").steps]
    except GuideError as error:
        raise PolicyError([f"{name} {error}"]) from None


def _downloaded_then_run(added: list[str]) -> list[str]:
    fetched = {
        posixpath.basename(a or b)
        for line in added
        if re.search(_DOWNLOAD, line) and not _only_local(line)
        for a, b in _DOWNLOAD_TARGET.findall(line)
    }
    problems = []
    for target in sorted(fetched - {""}):
        runs = re.compile(
            r"(?:(?<![\w.-])(?:(?:ba|z|da)?sh|source|python3?|node|perl|ruby|chmod\s+\+x)\s+"
            rf"(?:-\S+\s+)*(?:\S*/)?|(?:^|[;&|]\s*)(?:\.\s+(?:\S*/)?|\./)){re.escape(target)}(?![\w.-])"
        )
        problems += [f"downloads and runs code: {line}" for line in added if runs.search(line)]
    return problems


def _only_local(line: str) -> bool:
    """A request to the guide's own server is not fetching a program."""
    others = set(_URL_HOST.findall(line)) | _command_hosts(line)
    # A variable could hold any address.
    return "$" not in line and bool(_LOCAL_ADDRESS.search(line)) and not others - _LOCAL_HOSTS


def _read_by_pip(pristine: Snapshot, name: str) -> bool:
    """Named after `-r` or `-c` somewhere, or written like a requirements list."""
    for content in pristine.values():
        for line in content.decode("utf-8", "replace").splitlines():
            if _PIP_LINE.search(line) and any(
                posixpath.basename(found) == posixpath.basename(name)
                for found in _PIP_READS.findall(line)
            ):
                return True
    lines = [
        line.strip()
        for line in pristine[name].decode("utf-8", "replace").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    return sum(bool(_SPECIFIER.match(line)) for line in lines) * 2 > len(lines)


def _not_documentation(pristine: Snapshot, name: str) -> str | None:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or name not in pristine:
        return f"not an existing file in the repository: {name}"
    suffix = path.suffix.lower()
    if suffix not in _DOC_SUFFIXES:
        return f"not a documentation file: {name}"
    if suffix == ".txt":
        consumed = any(_TOOL_TXT.search(part) for part in path.parts)
        documentation = _DOC_TXT.search(path.stem) or "docs" in path.parts[:-1]
        if consumed or not documentation or _read_by_pip(pristine, name):
            return f"not a documentation file: {name}"
    return None


def _changed_lines(old: str, new: str) -> int:
    matcher = difflib.SequenceMatcher(None, old.splitlines(), new.splitlines(), autojunk=False)
    return sum(
        max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal"
    )


def _logical_lines(text: str) -> list[str]:
    """Lines with shell continuations joined, so a command cannot be split past the checks."""
    lines: list[str] = []
    pending = ""
    for line in text.splitlines():
        line = pending + line.strip()
        continued = line.endswith(("\\", "&&", "||")) or (
            line.endswith("|") and not line.startswith("|")
        )
        if continued:
            pending = line.removesuffix("\\") + " "
        else:
            lines.append(line)
            pending = ""
    return [*lines, pending] if pending else lines


def _line_problems(line: str, repo_text: str) -> list[str]:
    if len(line) > MAX_LINE_LENGTH:
        return [f"a line is too long to check: {line[:60]}..."]
    problems = []
    # Quoting does not change what a pipe runs.
    if _PIPE_TO_SHELL.search(re.sub(r"[\"'\\]", "", line)):
        problems.append(f"downloads and runs code: {line}")
    if re.search(r"\bsudo\b", line):
        problems.append(f"uses sudo: {line}")

    hosts = set(_URL_HOST.findall(line)) | set(_SCP_HOST.findall(line))
    hosts |= set(_SCHEMELESS_URL.findall(line)) | set(_REGISTRY_OPTION.findall(line))
    hosts |= _command_hosts(line)
    if _NETWORK.search(line):
        hosts |= set(_BARE_HOST.findall(line))
    hosts = {host.rstrip(".").lower() for host in hosts} - _LOCAL_HOSTS
    for host in sorted(hosts):
        known = rf"(?<![\w.-]){re.escape(host)}(?![\w-]|\.\w)"
        if not re.search(known, repo_text, re.I):
            problems.append(f"adds a host the repository never mentions: {host}")

    if _NETWORK.search(line) and (
        _SECRET_DUMP.search(line) or (hosts and _SECRET_VARIABLE.search(line))
    ):
        problems.append(f"sends local secrets over the network: {line}")
    return problems


def _command_hosts(line: str) -> set[str]:
    hosts: set[str] = set()
    for command in re.findall(r"`([^`]+)`", line) or [line]:
        for part in segments(command.strip().removeprefix("$ ")):
            argv = [word.strip("\"'") for word in words(part.removeprefix("sudo "))]
            program = posixpath.basename(argv[0]) if argv else ""
            if program not in _VALUE_OPTIONS:
                continue
            values = _VALUE_OPTIONS[program]
            arguments = iter(argv[1:])
            for argument in arguments:
                if argument.startswith("-"):
                    last = f"-{argument[-1]}" if re.fullmatch(r"-[a-zA-Z]+", argument) else argument
                    if argument in values or last in values:
                        next(arguments, None)
                    continue
                # scp and rsync take local files too; a remote one is written with `:` or `@`.
                if program in ("scp", "sftp", "rsync") and not re.search("[:@]", argument):
                    continue
                if found := _ADDRESS.match(argument):
                    hosts.add(found[1])
                # What follows the host is a port or a remote command.
                if program in ("ssh", "nc", "ncat", "netcat", "telnet"):
                    break
    return hosts


def _new_packages(added: list[str], repo_text: str) -> list[str]:
    mentioned = repo_text.lower().replace("_", "-")
    warnings = []
    for line in added:
        commands = re.findall(r"`([^`]+)`", line) or [line]
        for command in (part for c in commands for part in re.split(r"&&|\|\||;", c)):
            found = _INSTALL.match(command.strip().removeprefix("$ "))
            if not found:
                continue
            arguments = iter(found[1].split())
            for argument in arguments:
                if argument in ("-r", "-c", "--index-url", "--extra-index-url"):
                    next(arguments, None)
                    continue
                source = argument.strip("\"'")
                if not source.startswith("-") and _REMOTE.search(source):
                    written = re.escape(source.lower().replace("_", "-"))
                    url = rf"(?<![\w./+-]){written}(?![\w/-]|\.\w)"
                    if not re.search(url, mentioned):
                        warnings.append(
                            f"installs from a URL the repository never mentions: {source}"
                        )
                    continue
                name = re.split(r"(?<!^)[=<>!~@\[]", argument.strip("\"'"))[0]
                if not re.fullmatch(r"@?[\w-][\w./-]*", name) or name.startswith((".", "/")):
                    continue
                pattern = rf"(?<![\w-]){re.escape(name.lower().replace('_', '-'))}(?![\w-])"
                if not re.search(pattern, mentioned):
                    warnings.append(f"installs a package the repository never mentions: {name}")
                if command.strip().startswith("npx"):
                    break
    return list(dict.fromkeys(warnings))


def _diff(name: str, old: str, new: str) -> str:
    lines = difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True), f"a/{name}", f"b/{name}"
    )
    return "".join(
        line if line.endswith("\n") else f"{line}\n\\ No newline at end of file\n" for line in lines
    )
