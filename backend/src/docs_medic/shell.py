"""Just enough shell reading to tell where one guide command ends. Nothing here runs anything."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

_CLOSERS = {
    "if": "fi",
    "for": "done",
    "while": "done",
    "until": "done",
    "select": "done",
    "case": "esac",
    "{": "}",
}
_KEEPS_COMMAND_POSITION = {"if", "then", "do", "else", "elif", "while", "until", "!", "{", "time"}
_HEREDOC = re.compile(r"<<(-?)[ \t]*(\\?)(['\"]?)([A-Za-z_][\w.-]*)\3")
# `<<` in here is a shift, not a heredoc.
_ARITHMETIC = re.compile(r"\$?\(\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)\)")
_PIECE = re.compile(r"&&|\|\||\$\(|<\(|.", re.S)
_SEPARATORS = {"&&", "||", ";", "|", "\n"}


@dataclass
class Heredoc:
    end: str
    strip_tabs: bool
    expands: bool  # an unquoted delimiter: `$(...)` in the body runs
    opener: str
    body: list[str] = field(default_factory=list)


@dataclass
class LogicalCommand:
    """Feed lines until `open` is false; `text` is then one command without its comments."""

    lines: list[str] = field(default_factory=list)
    _quote: str = ""
    _stack: list[str] = field(default_factory=list)
    heredocs: list[Heredoc] = field(default_factory=list)
    _heredocs: list[Heredoc] = field(default_factory=list)  # those still waiting for their end
    _continued: bool = False

    @property
    def open(self) -> bool:
        return bool(self._quote or self._stack or self._heredocs or self._continued)

    @property
    def text(self) -> str:
        return "\n".join(self.lines).strip()

    def feed(self, line: str) -> None:
        if self._heredocs:
            heredoc = self._heredocs[0]
            if (line.lstrip("\t") if heredoc.strip_tabs else line) == heredoc.end:
                self._heredocs.pop(0)
            else:
                heredoc.body.append(line)
            self.lines.append(line)
            return
        code = self._scan(line).rstrip()
        backslashes = len(code) - len(code.rstrip("\\"))
        self._continued = backslashes % 2 == 1 or code.endswith(("&&", "||", "|"))
        if code or self._quote:
            self.lines.append(line if self._quote else code)

    def _end_word(self, word: str, at_command: bool) -> bool:
        """Track compound commands; returns whether the next word is still a command name."""
        if not word or not at_command:
            return at_command and not word
        if word in _CLOSERS:
            self._stack.append(_CLOSERS[word])
        elif self._stack and word == self._stack[-1]:
            self._stack.pop()
        return word in _KEEPS_COMMAND_POSITION

    def _scan(self, line: str) -> str:
        """Returns the line without its comment."""
        word = ""
        at_command = True
        i = 0
        while i < len(line):
            char = line[i]
            if self._quote:
                if char == "\\" and self._quote != "'":
                    i += 1
                elif char == self._quote:
                    self._quote = ""
            elif char == "\\":
                word += line[i : i + 2]
                i += 1
            elif char in "'\"`":
                self._quote = char
                word += char
            elif char == "#" and (i == 0 or line[i - 1] in " \t;&|()"):
                self._end_word(word, at_command)
                return line[:i]
            elif line.startswith("<<<", i):
                i += 2
            elif char in "$(" and (arithmetic := _ARITHMETIC.match(line, i)):
                word += arithmetic[0]
                i = arithmetic.end() - 1
            elif char == "<" and (found := _HEREDOC.match(line, i)):
                heredoc = Heredoc(found[4], found[1] == "-", not (found[2] or found[3]), line)
                self.heredocs.append(heredoc)
                self._heredocs.append(heredoc)
                i = found.end() - 1
            elif char in " \t;&|()":
                at_command = self._end_word(word, at_command)
                word = ""
                if char == "(":
                    self._stack.append(")")
                elif char == ")" and self._stack and self._stack[-1] == ")":
                    self._stack.pop()
                if char not in " \t":
                    at_command = True
            else:
                word += char
            i += 1
        self._end_word(word, at_command)
        return line


def split_heredocs(command: str) -> tuple[str, list[Heredoc]]:
    """The command without heredoc bodies and their end lines, and the heredocs themselves."""
    reader = LogicalCommand()
    code: list[str] = []
    for line in command.split("\n"):
        in_body = bool(reader._heredocs)
        before = len(reader.lines)
        reader.feed(line)
        if not in_body:
            code += reader.lines[before:]
    return "\n".join(code), reader.heredocs


def _nesting(code: str) -> Iterator[tuple[str, tuple[str, ...]]]:
    """Pieces of a command, each with the closers of the quotes and substitutions around it."""
    stack: list[str] = []
    i = 0
    while i < len(code):
        top = stack[-1] if stack else ""
        found = _PIECE.match(code, i)
        assert found
        piece = found[0]
        if piece == "\\" and top != "'":
            piece = code[i : i + 2]
        i += len(piece)
        if piece == top:
            stack.pop()
            yield piece, tuple(stack)
            continue
        yield piece, tuple(stack)
        if top == "'":
            continue
        if piece in ("$(", "<(") or (piece == "(" and top in (")", "`")):
            stack.append(")")
        elif piece in ('"', "`") or (piece == "'" and top != '"'):
            stack.append(piece)


def segments(command: str) -> list[str]:
    """Split on `&&`, `||`, `;`, `|` and newlines outside quotes and substitutions."""
    parts = [""]
    for piece, stack in _nesting(split_heredocs(command)[0].replace("\\\n", " ")):
        if not stack and piece in _SEPARATORS:
            parts.append("")
        else:
            parts[-1] += piece
    return [part.strip() for part in parts if part.strip()]


def skeleton(command: str) -> str:
    """The command without heredoc bodies and quoted text, for looking at shell syntax."""
    code = split_heredocs(command)[0].replace("\\\n", " ")
    return "".join(p for p, stack in _nesting(code) if not stack or stack[-1] not in ("'", '"'))


def substitutions(command: str) -> list[str]:
    """The commands that run inside `$(...)`, backticks, `<(...)` and unquoted heredocs."""
    code, heredocs = split_heredocs(command)
    found = [""]
    for piece, stack in _nesting(code):
        if ")" in stack or "`" in stack:
            found[-1] += piece
        else:
            found.append("")
    for heredoc in heredocs:
        if heredoc.expands:
            body = "\n".join(heredoc.body)
            found += [
                "".join(m) for m in re.findall(r"\$\(((?:[^()]|\([^()]*\))*)\)|`([^`]*)`", body)
            ]
    return [inner for inner in found if inner.strip()]


def words(segment: str) -> list[str]:
    """Words of one segment without leading assignments and prefixes such as `env` or `time`."""
    found: list[str] = re.findall(r"""(?:[^\s'"]|'[^']*'|"[^"]*")+""", segment)
    while found:
        # `command -v x` is a lookup; `command x` only runs x.
        runs_next = found[0] == "command" and len(found) > 1 and not found[1].startswith("-")
        if not (
            runs_next
            or found[0] in ("env", "nohup", "time")
            or re.match(r"[A-Za-z_]\w*=", found[0])
        ):
            break
        found.pop(0)
    return found
