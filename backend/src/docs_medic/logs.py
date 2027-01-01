"""Shrink command output to a token budget without losing the lines a diagnosis would quote."""

import re
from dataclasses import dataclass

CHARS_PER_TOKEN = 4
MAX_LINE = 600

_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-_])")
_NOISE = re.compile(
    r"^\s*(?:(?:Downloading|Collecting|Using cached|Fetching|Resolving deltas|Receiving objects)\b"
    r"|[━╸╺─=#>\-\[\]|. ]{8,}(?:\s|\d|%|/|[kMG]B|eta|:|$)"
    r"|[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]"
    r"|\d{1,3}%\s*(?:\||\[))"
)
_ERRORISH = re.compile(
    r"error|exception|traceback|\bfail|fatal|not found|no such|cannot|can't|could not|denied|"
    r"refused|unable|missing|invalid|unrecognized|unknown|warning|ERR!|exit (?:code|status)|"
    r'segmentation fault|\bkilled\b|^\s*File "[^"]+", line \d+',
    re.I,
)
_WARNING = re.compile(r"warn(?:ing)?\b", re.I)


@dataclass
class Compressed:
    text: str
    omitted_lines: int = 0
    noise_lines: int = 0


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text)


def compress(output: str, max_tokens: int = 1500) -> Compressed:
    kept: list[str] = []
    noise = 0
    for raw in strip_ansi(output).replace("\r\n", "\n").split("\n"):
        line = raw.rstrip("\r").rsplit("\r", 1)[-1].rstrip()
        # Cut first: the patterns below are quadratic on some long lines.
        if len(line) > MAX_LINE:
            line = f"{line[: MAX_LINE // 2]} [...] {line[-MAX_LINE // 2 :]}"
        if _NOISE.match(line) and not _ERRORISH.search(line):
            noise += 1
            continue
        kept.append(line)
    lines = _collapse(kept)

    budget = max_tokens * CHARS_PER_TOKEN
    if sum(len(line) + 1 for line in lines) <= budget:
        return Compressed("\n".join(lines).strip("\n"), noise_lines=noise)

    chosen: set[int] = set()
    used = 0

    def take(indexes: list[int], share: float) -> None:
        nonlocal used
        for i in indexes:
            if i in chosen:
                continue
            if used + len(lines[i]) + 1 > budget * share:
                return
            chosen.add(i)
            used += len(lines[i]) + 1

    flagged = [i for i, line in enumerate(lines) if _ERRORISH.search(line)]
    errors = [i for i in flagged if not _WARNING.search(lines[i])]
    # The first error is usually the cause and the last ones the symptom.
    ends_first = errors[:3] + errors[:2:-1]
    around = [j for i in ends_first for j in (i, i + 1, i - 1, i + 2, i - 2) if 0 <= j < len(lines)]
    last = list(range(len(lines) - 1, -1, -1))
    take(last[:5], 1)
    take(around, 0.7)
    take(flagged[::-1], 0.75)
    take(list(range(min(10, len(lines)))), 0.8)
    take(last, 1)

    result: list[str] = []
    previous = -1
    for i in [*sorted(chosen), len(lines)]:
        if i - previous > 1:
            result.append(f"[... {i - previous - 1} lines omitted ...]")
        if i < len(lines):
            result.append(lines[i])
        previous = i
    return Compressed("\n".join(result), len(lines) - len(chosen), noise)


def _collapse(lines: list[str]) -> list[str]:
    result: list[str] = []
    i = 0
    while i < len(lines):
        j = i + 1
        while j < len(lines) and lines[j] == lines[i]:
            j += 1
        result.append(lines[i])
        if j - i > 1:
            result.append(f"[previous line repeated {j - i - 1} more times]")
        i = j
    return result


def quote_in(text: str, quote: str, min_length: int = 8) -> bool:
    """Whether `quote` really occurs in `text`, ignoring whitespace differences."""
    wanted = " ".join(strip_ansi(quote).split())
    return len(wanted) >= min_length and wanted in " ".join(strip_ansi(text).split())
