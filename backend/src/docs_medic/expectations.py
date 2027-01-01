"""Does the output of a step show what the guide said it would?"""

import json
import re
from typing import Any

from docs_medic.logs import strip_ansi

MAX_WASTED_CHARS = 2_000_000  # read by JSON parses that came to nothing, per output

# Values that legitimately differ between two runs of the same working setup.
_VARIABLE = re.compile(
    # <id>, <your-token>: stands for a value. Other tags are left as written.
    r"<(?:id|uuid|hash|sha|name|number|pid|port|time|date|timestamp|path|version|token|key|value|"
    r"[a-z]+(?:[-_][a-z0-9]+)+)>|"
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|"
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?"
    r"|\b\d{2}:\d{2}:\d{2}(?:\.\d+)?"
    r"|\b\d+(?:\.\d+)?\s?(?:ms|s|seconds?)\b"
    r"|\b0x[0-9a-fA-F]+\b"
    # Only filesystem paths vary between machines; a URL path like /api/users does not.
    r"|(?<![\w.:/])/(?:home|Users|tmp|var|usr|opt|workspace|root|private|mnt|srv)(?:/[\w.@+-]+)+/?"
    r"|(?<=\d\.\d\.)\d+|(?<=\d\.\d\d\.)\d+"
    r"|\.\.\.|…"
)

# "Python 3.12" and "v20" name a release line; any release in it will do.
_VERSION = re.compile(
    r"((?:\bv|\b(?:python|node(?:\.js)?|npm|pnpm|yarn|pip|uv|poetry|go|java|ruby|docker|git|flask|"
    r"django|postgresql|redis|sqlite|cargo|rustc|deno|bun|version)\s+v?)\d+(?:\.\d+)*)",
    re.I,
)


def matches(expected: str, output: str) -> bool:
    """Every expected line appears in the output in order, or both are the same JSON."""
    output = strip_ansi(output)
    try:
        wanted = json.loads(expected)
    except (ValueError, RecursionError):
        pass
    else:
        if any(_same_json(wanted, got) for got in _json_values(output)):
            return True
    remaining = iter(_lines(output))
    return all(
        any(_found(pieces, line) for line in remaining)
        for pieces in map(_pattern, _lines(expected))
        if pieces
    )


def _lines(text: str) -> list[str]:
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]


def _pattern(line: str) -> list[re.Pattern[str]]:
    """The fixed pieces of an expected line, to be found in order.

    One expression with a wildcard between them backtracks for minutes on a long line.
    """
    if line in ("...", "…"):
        return []
    pieces = [_literal(part) for part in _VARIABLE.split(line)]
    # "1" is not found in "-1", "11" or "1.5".
    if line[0].isdigit():
        pieces[0] = r"(?<![\w.,-])" + pieces[0]
    elif re.match(r"\w", line):
        pieces[0] = r"(?<!\w)" + pieces[0]
    if re.search(r"\w$", line):
        pieces[-1] += r"(?!\w|[.,]\d)"
    return [re.compile(piece) for piece in pieces]


def _literal(text: str) -> str:
    pieces = _VERSION.split(text)
    return "".join(
        re.escape(piece) + (r"(?:\.\d+)*" if i % 2 else "") for i, piece in enumerate(pieces)
    )


def _found(pieces: list[re.Pattern[str]], line: str) -> bool:
    """A match, unless the line says the opposite ("NOT OK")."""
    for first in pieces[0].finditer(line):
        before = line[max(0, first.start() - 20) : first.start()]
        if not re.search(r"\b(?:not|no|never)[\s:_-]*$", before, re.I):
            # If the rest does not follow the earliest start, it follows no later one.
            return _follow(pieces[1:], line, first.end())
    return False


def _follow(pieces: list[re.Pattern[str]], text: str, at: int) -> bool:
    for piece in pieces:
        found = piece.search(text, at)
        if not found:
            return False
        at = found.end()
    return True


def _whole(pieces: list[re.Pattern[str]], text: str) -> bool:
    """The pieces cover `text` from its first character to its last."""
    if len(pieces) < 2:
        return all(piece.fullmatch(text) for piece in pieces)
    first = pieces[0].match(text)
    last = re.compile(pieces[-1].pattern + r"\Z")
    return first is not None and _follow([*pieces[1:-1], last], text, first.end())


def _json_values(output: str) -> list[Any]:
    decoder = json.JSONDecoder()
    values = []
    wasted = 0
    for found in re.finditer(r"^[ \t]*(?=[\[{\"])", output, re.M):
        try:
            values.append(decoder.raw_decode(output, found.end())[0])
        except RecursionError:
            break
        except json.JSONDecodeError as error:
            # Each line of a long broken document would otherwise be parsed to its end again.
            wasted += error.pos - found.end()
            if wasted > MAX_WASTED_CHARS:
                break
    return values


def _same_json(expected: Any, got: Any) -> bool:
    if expected in ("...", "…"):
        return True
    if isinstance(expected, dict):
        return (
            isinstance(got, dict)
            and expected.keys() == got.keys()
            and all(_same_json(v, got[k]) for k, v in expected.items())
        )
    if isinstance(expected, list):
        return (
            isinstance(got, list)
            and len(expected) == len(got)
            and all(map(_same_json, expected, got))
        )
    if isinstance(expected, str):
        return isinstance(got, str) and (expected == got or _whole(_pattern(expected), got))
    return type(expected) is type(got) and bool(expected == got)
