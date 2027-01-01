import pytest

from docs_medic.graph import _checked
from docs_medic.models import Evidence

FILES = {
    "package.json": b'{\n  "scripts": {\n    "start": "node server.js",\n  }\n}\n',
    "server.js": b"const port = 3000;\napp.listen(port);\n",
    "README.md": (
        b"## Install\n\n```sh\npip install flask\n```\n\nRun `npm start` to launch.\n"
        b"Then pip install pytest, pip install ruff and pip install mypy.\n"
        b"Also pip install black.\nOr pip install isort.\nOr pip install tox.\n"
    ),
}
OUTPUT = "Error: listen EADDRINUSE: address already in use :::3000\nKilled\n" + "retrying\n" * 5


@pytest.mark.parametrize(
    ("source", "quote", "line"),
    [
        ("package.json", "node server.js", 3),
        ("server.js", "app.listen(port)", 2),
        ("server.js", "port = 3000", 1),
        ("README.md", "npm start", 7),
        ("README.md", "pip install flask", 4),
        ("output", "EADDRINUSE", None),
        ("output", "Killed", None),
        ("output", "retrying", None),
        ("output", "address already in use", None),
    ],
)
def test_a_specific_quote_is_accepted(source: str, quote: str, line: int | None) -> None:
    found = _checked(Evidence(source=source, quote=quote, line=999), [OUTPUT], FILES)

    assert found is not None and found.line == line


@pytest.mark.parametrize(
    ("source", "quote"),
    [
        ("server.js", "port = 8080"),  # invented
        ("server.js", "ort = 3000"),  # starts inside a word
        ("server.js", "const port = 30"),  # ends inside a number
        ("server.js", "const"),  # too short
        ("package.json", "scripts"),  # one plain word
        ("output", "address"),
        ("README.md", "pip install"),  # on many lines
        ("README.md", "## Install"),
        ("README.md", "```sh"),
        ("missing.js", "app.listen(port)"),
        ("output", "node server.js"),  # right text, wrong source
    ],
)
def test_a_trivial_or_invented_quote_is_rejected(source: str, quote: str) -> None:
    assert _checked(Evidence(source=source, quote=quote), [OUTPUT], FILES) is None
