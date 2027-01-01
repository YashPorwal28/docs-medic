"""Whether the guide itself supports a skip the model proposed.

Repository text can try to talk the model into skipping the step that fails, so a skip is only
accepted when the command or the words around it give a reason for it.
"""

import re

from markdown_it import MarkdownIt

from docs_medic.models import SkipReason, Step

# Looked for anywhere in the prose of the step's section.
_SECTION_CUES: dict[SkipReason, re.Pattern[str]] = {
    "optional": re.compile(
        r"\boptional|\bonly if\b|\bif you(?:'d| would)? (?:want|like|wish|need)\b|"
        r"\bnot required\b|\b(?:can|may) (?:be )?skip",
        re.I,
    ),
    "alternative": re.compile(
        r"\balternativ|\binstead\b|\beither\b|\banother (?:way|option)\b|"
        r"\bif you (?:prefer|use|would rather)\b|\boption (?:\d|[ab])\b|"
        r"(?:^|[.:;]\s+)or\b|\bor (?:you can|run|use|with)\b",
        re.I | re.M,
    ),
}
# Looked for in the command and in the prose next to its block.
_COMMAND_CUES: dict[SkipReason, re.Pattern[str]] = {
    "other_platform": re.compile(
        r"\b(?:windows|powershell|mac ?os|os x|mac|homebrew|brew|choco|winget|scoop|freebsd)\b|"
        r"\.(?:ps1|bat)\b|\\Scripts\\",
        re.I,
    ),
    "placeholder": re.compile(
        r"<[A-Za-z][\w .-]*>|\bYOUR_|\byour[-_]|x{4,}|changeme|placeholder|\breplace\b|"
        r"\bsubstitute\b|\bfill in\b|"
        r"\byour (?:own )?(?:api )?(?:key|token|secret|password|username|name|url|domain|id)\b",
        re.I,
    ),
}
_COMMENT = re.compile(r"<!--.*?(?:-->|$)", re.S)


def justified(reason: SkipReason, step: Step, guide_text: str) -> bool:
    nearby, section = _around(step, guide_text)
    if pattern := _SECTION_CUES.get(reason):
        return bool(pattern.search(section))
    if pattern := _COMMAND_CUES.get(reason):
        return bool(pattern.search(f"{step.command}\n{step.write_content or ''}\n{nearby}"))
    return False


def _around(step: Step, guide_text: str) -> tuple[str, str]:
    """The prose next to the step's code block, and all the prose of its section."""
    headings: list[int] = []
    blocks: list[tuple[int, int]] = []
    for token in MarkdownIt("commonmark").parse(guide_text):
        if token.map is None:
            continue
        if token.type == "heading_open":
            headings.append(token.map[0])
        elif token.type in ("fence", "code_block"):
            blocks.append((token.map[0], token.map[1]))
    lines = guide_text.split("\n")
    at = step.line_start - 1
    start = max((line for line in headings if line <= at), default=0)
    end = min((line for line in headings if line > at), default=len(lines))
    code = {line for first, last in blocks for line in range(first, last)}

    def prose(first: int, last: int) -> str:
        text = "\n".join(lines[i] for i in range(first, last) if i not in code)
        return _COMMENT.sub("", text)

    own = next((b for b in blocks if b[0] <= at < b[1]), (at, at + 1))
    before = max((last for _, last in blocks if start <= last <= own[0]), default=start)
    after = min((first for first, _ in blocks if own[1] <= first <= end), default=end)
    # Comment lines directly above the command, inside its block.
    comments: list[str] = []
    line = at - 1
    while line > own[0] and lines[line].lstrip().startswith("#"):
        comments.append(lines[line])
        line -= 1
    heading = lines[start] if start in headings else ""
    nearby = "\n".join([heading, prose(before, own[0]), prose(own[1], after), *comments])
    return nearby, "\n".join([prose(start, end), *comments])
