import pytest

from docs_medic.guide import GuideError, build_plan, choose_guide, parse_guide


def steps(markdown: str, repo: str = "tally") -> list[tuple[str, str, str | None]]:
    plan = parse_guide("README.md", markdown, repo=repo)
    return [(s.kind, s.command, s.skip) for s in plan.steps]


def test_one_step_per_logical_command_with_file_lines() -> None:
    markdown = """\
# Title

```bash
# set up
python -m venv .venv   # once
pip install \\
  -r requirements.txt

cat > app.cfg <<'EOF'
# kept: heredoc body
EOF
for name in a b; do
  echo "$name # not a comment"
done
```
"""
    plan = parse_guide("README.md", markdown, repo="x")
    assert [(s.command, s.line_start, s.line_end) for s in plan.steps] == [
        ("python -m venv .venv", 5, 5),
        ("pip install \\\n  -r requirements.txt", 6, 7),
        ("cat > app.cfg <<'EOF'\n# kept: heredoc body\nEOF", 9, 11),
        ('for name in a b; do\n  echo "$name # not a comment"\ndone', 12, 14),
    ]


def test_console_output_becomes_expected_text() -> None:
    markdown = "```console\n$ make check\nall good\n2 passed\n$ make run\n```\n"
    plan = parse_guide("README.md", markdown, repo="x")
    assert [(s.command, s.expected) for s in plan.steps] == [
        ("make check", "all good\n2 passed"),
        ("make run", None),
    ]


def test_output_block_attaches_to_preceding_command() -> None:
    plan = parse_guide(
        "README.md",
        "```sh\ncurl localhost:8000\n```\n\nYou should see:\n\n```\nok\n```\n",
        repo="x",
    )
    assert plan.steps[0].expected == "ok"


@pytest.mark.parametrize(
    "markdown",
    [
        "```\nnpm test\n```\n",
        "Run:\n\n    npm test\n",
        "```\n$ npm test\n```\n",
    ],
)
def test_unmarked_blocks_of_commands_are_read(markdown: str) -> None:
    plan = parse_guide("README.md", markdown, repo="x")
    assert [s.command for s in plan.steps] == ["npm test"]
    assert plan.ignored == []


def test_blocks_that_are_not_understood_are_reported() -> None:
    markdown = "Layout:\n\n```\nsrc/\n  app.py\n```\n\n    GET /users\n    200 OK\n"
    plan = parse_guide("README.md", markdown, repo="x")
    assert plan.steps == []
    assert plan.ignored == ["README.md:3-6", "README.md:8-9"]
    error_text = "```\nnpm ERR! missing script: test\n```\n"
    assert parse_guide("README.md", error_text, repo="x").ignored == ["README.md:1-3"]


def test_output_blocks_are_neither_steps_nor_ignored() -> None:
    markdown = "```sh\nmake\n```\nYou should see:\n\n```\nmake done\n```\n"
    plan = parse_guide("README.md", markdown, repo="x")
    assert [(s.command, s.expected) for s in plan.steps] == [("make", "make done")]
    assert plan.ignored == []


def test_should_read_introduces_output_only_at_the_end_of_the_sentence() -> None:
    ends = parse_guide(
        "README.md",
        "```sh\nmake\n```\n\nThe last line should read:\n\n```\nbuilt 3 pages\n```\n",
        repo="x",
    )
    assert [s.expected for s in ends.steps] == ["built 3 pages"]
    assert ends.ignored == []

    advice = parse_guide(
        "README.md",
        "```sh\nmake\n```\n\nYou should read the notes first.\n\n```\nsome notes\n```\n",
        repo="x",
    )
    assert [s.expected for s in advice.steps] == [None]


def test_an_or_comment_skips_one_command() -> None:
    assert steps("```sh\nnpm ci\n# or\nyarn\nnpm test\n```\n") == [
        ("command", "npm ci", None),
        ("command", "yarn", "alternative"),
        ("command", "npm test", None),
    ]


@pytest.mark.parametrize(
    "markdown",
    [
        "```sh\npython app.py\n```\n```sh\ncurl localhost:8000\n```\n",
        "Start the server:\n```sh\npython app.py\n```\n",
        "```console\n$ python app.py\nListening on port 8000\n```\n",
        "```sh\nnode api.js\n```\nThen open http://localhost:3000.\n```sh\ncurl -s :3000\n```\n",
        "```sh\npython -m app\n```\n```sh\ncurl http://127.0.0.1:5000/\n```\n",
        "```sh\nflask run -h 0.0.0.0\n```\n",
        "```sh\nuvicorn app:app -h 0.0.0.0\n```\n",
    ],
)
def test_server_evidence(markdown: str) -> None:
    assert parse_guide("README.md", markdown, repo="x").steps[0].kind == "server"


@pytest.mark.parametrize(
    "markdown",
    [
        "```sh\npython report.py\n```\n",
        "```sh\nnode build.js\n```\n```sh\nnpm test\n```\n",
        "```sh\npython -m app\n```\n",
        "```sh\npython -m pip install x\n```\n```sh\ncurl localhost:8000\n```\n",
    ],
)
def test_a_script_without_server_evidence_must_finish(markdown: str) -> None:
    assert parse_guide("README.md", markdown, repo="x").steps[0].kind == "command"


def test_only_the_script_nearest_the_request_is_the_server() -> None:
    markdown = "```sh\npython seed.py\npython app.py\ncurl localhost:8000\n```\n"
    assert [s[0] for s in steps(markdown)] == ["command", "server", "command"]


def test_the_script_source_can_show_it_is_a_server() -> None:
    files = {
        "README.md": b"```sh\ncd web\nnode main.js\npython job.py\n```\n",
        "web/main.js": b"http.createServer(h).listen(3000)",
        "job.py": b"print('done')",
    }
    assert [s.kind for s in build_plan(files, repo="x").steps] == ["command", "server", "command"]


@pytest.mark.parametrize(
    "markdown",
    [
        "# Deploybot\n```sh\nmake\n```\n",
        "## Contributing\n### Development setup\n```sh\nmake\n```\n",
        "No Homebrew needed:\n```sh\nmake\n```\n",
        "## Works without Windows tools\n```sh\nmake\n```\n",
    ],
)
def test_headings_and_prose_do_not_skip_by_substring(markdown: str) -> None:
    assert steps(markdown) == [("command", "make", None)]


def test_create_file_instruction_becomes_write_step() -> None:
    plan = parse_guide("README.md", "Create `.env` with:\n\n```\nPORT=1\n```\n", repo="x")
    step = plan.steps[0]
    assert (step.kind, step.write_path, step.write_content) == ("write_file", ".env", "PORT=1\n")


def test_write_target_cannot_leave_the_project() -> None:
    assert steps("Create `../../etc/profile.sh` with:\n\n```\nx\n```\n") == []


@pytest.mark.parametrize(
    "command",
    [
        "npm start",
        "npm run dev",
        "flask --app web run --port 5",
        "uvicorn app:app",
        "PORT=3 python3 -m http.server",
        "cd web && npm run serve",
    ],
)
def test_servers_are_started_in_the_background(command: str) -> None:
    assert steps(f"```sh\n{command}\n```\n")[0][0] == "server"


@pytest.mark.parametrize(
    "command",
    ["npm run build", "python setup.py install", "python -m venv .venv", "node --version",
     "python manage.py migrate", "pip install gunicorn"],
)  # fmt: skip
def test_ordinary_commands_are_not_servers(command: str) -> None:
    assert steps(f"```sh\n{command}\n```\n")[0][0] == "command"


def test_trailing_ampersand_is_stripped() -> None:
    assert steps("```sh\n./serve &\n```\n") == [("server", "./serve", None)]


def test_cloning_the_repository_itself_is_already_done() -> None:
    plan = parse_guide(
        "README.md",
        "```sh\ngit clone https://github.com/a/tally.git && cd tally\n```\n",
        repo="a/tally",
    )
    assert [(s.command, s.skip) for s in plan.steps] == [
        ("git clone https://github.com/a/tally.git", "already_satisfied"),
        ("cd tally", None),
    ]
    assert not plan.starts_in_project
    assert steps("```sh\ngit clone https://github.com/a/other.git\n```\n")[0][2] is None


@pytest.mark.parametrize(
    ("markdown", "reason"),
    [
        ("## Troubleshooting\n```sh\nmake clean\n```\n", "optional"),
        ("## Deploy\n### Steps\n```sh\nmake ship\n```\n", "optional"),
        ("Alternatively:\n```sh\nmake other\n```\n", "alternative"),
        ("```sh\nnpm i\n```\nPrefer yarn? Use these:\n```sh\nyarn\n```\n", "alternative"),
        ("## Windows\n```sh\ndir\n```\n", "other_platform"),
        ("```sh\nexport KEY=<your-api-key>\n```\n", "placeholder"),
    ],
)
def test_steps_a_reader_would_not_run_are_skipped(markdown: str, reason: str) -> None:
    assert steps(markdown)[-1][2] == reason


def test_html_comments_are_ignored() -> None:
    assert steps("<!--\n```sh\nmake hidden\n```\n-->\n") == []


def test_network_and_prerequisites() -> None:
    plan = parse_guide(
        "README.md",
        "## Prerequisites\n- Python 3.12\n- make\n\n## Install\n```sh\npip install x\n```\n",
        repo="x",
    )
    assert plan.network == "registry"
    assert plan.prerequisites == ["Python 3.12", "make"]
    assert parse_guide("README.md", "```sh\nmake\n```\n", repo="x").network == "none"


def test_readme_link_is_followed_only_when_readme_has_no_commands() -> None:
    files = {
        "README.md": b"See the [installation guide](docs/install.md).",
        "docs/install.md": b"```sh\nmake\n```\n",
    }
    assert choose_guide(files) == "docs/install.md"
    files["README.md"] += b"\n```sh\nmake all\n```\n"
    assert choose_guide(files) == "README.md"
    assert build_plan(files, repo="x", guide="docs/install.md").guide == "docs/install.md"
    with pytest.raises(GuideError):
        choose_guide(files, "missing.md")


@pytest.mark.parametrize("comment", ["# or", "# alternatively, with yarn:"])
def test_a_bare_or_comment_skips_the_next_command(comment: str) -> None:
    assert [s[2] for s in steps(f"```sh\n{comment}\nyarn\n```\n")] == ["alternative"]


def test_an_alternative_written_in_the_comment_skips_nothing() -> None:
    markdown = "```sh\n# or: python3 -m venv .venv\npip install x\n```\n"
    assert steps(markdown) == [("command", "pip install x", None)]


@pytest.mark.parametrize("language", ["terminal", "sh-session"])
def test_other_names_for_shell_blocks(language: str) -> None:
    assert steps(f"```{language}\n$ make\n```\n") == [("command", "make", None)]
    assert steps(f"```{language}\nmake\n```\n") == [("command", "make", None)]


@pytest.mark.parametrize("language", ["text", "cmdline"])
def test_commands_under_an_unknown_tag_are_reported(language: str) -> None:
    plan = parse_guide("README.md", f"```{language}\nnpm test\n```\n", repo="x")
    assert (plan.steps, plan.ignored) == ([], ["README.md:1-3"])


@pytest.mark.parametrize("markdown", ["```json\n{}\n```\n", "```text\nall good\n```\n"])
def test_blocks_that_are_not_commands_are_not_reported(markdown: str) -> None:
    assert parse_guide("README.md", markdown, repo="x").ignored == []


@pytest.mark.parametrize(
    ("command", "files"),
    [
        ("make install", {"Makefile": b"install:\n\tpip install .\n"}),
        ("make", {"Makefile": b"PIP ?= pip\nall: deps\ndeps:\n\t$(PIP) install .\n"}),
        ("make setup", {"Makefile": b"setup:\n\t$(MAKE) deps\ndeps:\n\tnpm ci\n"}),
        ("make -C web", {"web/Makefile": b"all:\n\tnpm ci\n"}),
        ("make deps", {"Makefile": b"include x.mk\n", "x.mk": b"deps:\n\tpip install x\n"}),
        ("make deps", {"Makefile": b"deps: ; pip install x\n"}),
        ("./scripts/setup.sh", {"scripts/setup.sh": b"#!/bin/sh\npip install .\n"}),
        ("bash setup.sh", {"setup.sh": b"make deps\n", "Makefile": b"deps:\n\tpoetry install\n"}),
        ("python boot.py", {"boot.py": b"run([sys.executable, '-m', 'pip', 'install'])\n"}),
        ("node setup.js", {"setup.js": b"execSync('npm ci')\n"}),
        ("sh a.sh", {"a.sh": b"sh b.sh\n", "b.sh": b"sh a.sh\nuv sync\n"}),
    ],
)
def test_a_package_manager_behind_make_or_a_script_needs_the_registry(
    command: str, files: dict[str, bytes]
) -> None:
    plan = parse_guide("README.md", f"```sh\n{command}\n```\n", repo="app", files=files)
    assert plan.network == "registry"


@pytest.mark.parametrize(
    ("command", "files"),
    [
        ("make test", {"Makefile": b"# needs pip\ntest:\n\tpytest\n"}),
        ("./run.sh", {"run.sh": b"#!/bin/sh\n# needs pip\npython app.py\n"}),
        ("python app.py", {"app.py": b"print()\n", "Makefile": b"x:\n\tpip install x\n"}),
    ],
)
def test_make_and_scripts_without_a_package_manager_stay_offline(
    command: str, files: dict[str, bytes]
) -> None:
    plan = parse_guide("README.md", f"```sh\n{command}\n```\n", repo="app", files=files)
    assert plan.network == "none"


def test_a_hostile_makefile_is_read_in_linear_time() -> None:
    doubling = "".join(f"V{i}=$(V{i + 1})$(V{i + 1})\n" for i in range(60))
    chain = "".join(f"t{i}:\n\tmake t{i + 1}\n" for i in range(5000))
    files = {"Makefile": (doubling + chain).encode()}
    plan = parse_guide("README.md", "```sh\nmake t0\n```\n", repo="app", files=files)
    assert plan.network == "none"


@pytest.mark.parametrize(
    "after",
    [
        "The `add` function returns the sum:\n\n```python\nadd(1, 2)\n```\n",
        "## API\n\n`GET /items` returns:\n\n```json\n[]\n```\n",
    ],
)
def test_an_illustration_is_not_expected_output(after: str) -> None:
    plan = parse_guide("README.md", f"```sh\npip install .\n```\n\n{after}", repo="app")
    assert plan.steps[0].expected is None


def test_an_output_section_still_belongs_to_the_command_above_it() -> None:
    text = "```sh\nmake run\n```\n\n## Expected output\n\nIt prints:\n\n```\nOK\n```\n"
    assert parse_guide("README.md", text, repo="app").steps[0].expected == "OK"


def test_a_command_before_the_first_prompt_is_kept() -> None:
    assert [s[1] for s in steps("```sh\ncd src\n$ make b\n```\n")] == ["cd src", "make b"]


def test_many_unclosed_comments_are_read_in_linear_time() -> None:
    text = "<!--" * 100_000
    plan = parse_guide("README.md", f"Run {text}\n\n```sh\nls\n```\n", repo="app")
    assert [step.command for step in plan.steps] == ["ls"]


@pytest.mark.parametrize("language", ["sh", "console"])
def test_a_huge_command_line_makes_the_guide_unreadable(language: str) -> None:
    text = f"```{language}\n{'$ ' if language == 'console' else ''}{'((a ' * 125_000}\n```\n"
    with pytest.raises(GuideError, match="characters"):
        parse_guide("README.md", text, repo="app")


def test_a_huge_line_that_is_not_a_command_is_read_past() -> None:
    long = "x" * 500_000
    text = f"```\n{long}\n```\n\n```console\n$ ls\n{long}\n```\n"
    plan = parse_guide("README.md", text, repo="app")
    assert [step.command for step in plan.steps] == ["ls"]
    assert plan.ignored == ["README.md:1-3"]


def test_huge_lines_in_the_repository_do_not_stall_planning() -> None:
    files = {
        "README.md": ("[" * 500_000 + "\n").encode(),
        "a.sh": ("a" * 500_000 + "\n" + " " * 500_000 + "x\n").encode(),
    }
    assert choose_guide(files) == "README.md"
    plan = parse_guide("README.md", "```sh\n./a.sh\n```\n", repo="app", files=files)
    assert plan.network == "none"
