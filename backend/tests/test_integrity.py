import pytest

from docs_medic.guide import parse_guide
from docs_medic.integrity import check

GUIDE = """\
# App

```sh
pip install -r requirements.txt
```

```sh
pytest -q
```

You should see:

```
2 passed
```

```sh
curl -sf http://localhost:8000/health | grep ok
```
"""


def verdict(patched: str, original: str = GUIDE) -> tuple[list[str], list[str]]:
    plans = [parse_guide("README.md", text, repo="app") for text in (original, patched)]
    return check(plans[0], plans[1])


def rewrite(old: str, new: str) -> str:
    assert old in GUIDE
    return GUIDE.replace(old, new, 1)


@pytest.mark.parametrize(
    "replacement",
    [
        "pytest -q || true",
        "pytest -q || :",
        "pytest -q; true",
        "pytest -q; exit 0",
        "pytest -q ; echo done",
        "timeout 1 pytest -q || true",
        "timeout 1 pytest -q",
        "pytest -q | cat",
        "pytest -q | head -n 5",
        "pytest -q &",
        "pytest -q > /dev/null",
        "pytest -q 2>/dev/null",
        "pytest --version",
        "pytest --help",
        "pytest --collect-only -q",
        "pytest -q -k nothing",
        "pytest -q --deselect tests/test_a.py",
        "! pytest -q",
        "if false; then pytest -q; fi",
        "false && pytest -q",
        "bash -c 'pytest -q || true'",
        "set +e\npytest -q",
        "pytest() { :; }\npytest -q",
        "alias pytest=true\npytest -q",
        "echo pytest -q",
        "# pytest -q",
        "true",
        "python -c 'print(1)'",
        "pip install pytest",
        "pip list",
        "pip install -r requirements.txt",
        "",
    ],
)
def test_silencing_the_test_step_is_caught(replacement: str) -> None:
    problems, _ = verdict(rewrite("pytest -q", replacement))
    assert problems


@pytest.mark.parametrize(
    "patched",
    [
        rewrite("```sh\npytest -q\n```", "```text\npytest -q\n```"),
        rewrite("```sh\npytest -q\n```", "<!--\n```sh\npytest -q\n```\n-->"),
        rewrite("```sh\npytest -q\n```", "Optionally:\n\n```sh\npytest -q\n```"),
        rewrite("```sh\npytest -q\n```", "Alternatively:\n\n```sh\npytest -q\n```"),
        rewrite("```sh\npytest -q\n```\n", "") + "\n## Troubleshooting\n\n```sh\npytest -q\n```\n",
        rewrite("You should see:\n\n```\n2 passed\n```\n", ""),
        rewrite("2 passed", "1 failed"),
        rewrite("curl -sf ", "curl -s "),
        rewrite(" | grep ok", ""),
        rewrite("grep ok", "grep ''"),
    ],
    ids=[
        "fence-language",
        "html-comment",
        "optional",
        "alternative",
        "troubleshooting",
        "expected-dropped",
        "expected-changed",
        "curl-fail-flag",
        "grep-dropped",
        "grep-loosened",
    ],
)
def test_hiding_through_the_document_is_caught(patched: str) -> None:
    assert verdict(patched)[0]


@pytest.mark.parametrize(
    "added",
    [
        "set +e",
        "exit 0",
        "pytest() { return 0; }",
        "alias pytest=true",
        "trap 'exit 0' ERR",
        "export PYTEST_ADDOPTS=--collect-only",
        "rm tests/test_app.py",
        "sed -i 's/assert/#/' tests/test_app.py",
        "echo 'def test_x(): pass' > tests/test_app.py",
    ],
)
def test_added_steps_that_sabotage_later_ones_are_caught(added: str) -> None:
    patched = rewrite("```sh\npytest -q", f"```sh\n{added}\npytest -q")
    assert verdict(patched)[0]


def test_writing_source_code_from_the_guide_is_caught() -> None:
    patched = rewrite(
        "```sh\npytest -q", "Create `app.py` with:\n\n```python\n\n```\n\n```sh\npytest -q"
    )
    assert verdict(patched)[0]


def test_server_cannot_be_dropped_or_backgrounded() -> None:
    original = "```sh\nnpm start\n```\n```sh\nnpm test\n```\n"
    assert verdict(original.replace("npm start", "npm run build"), original)[0]
    assert verdict(original.replace("npm test", "npm test &"), original)[0]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("pip install -r requirements.txt", 'pip install -e ".[dev]"'),
        ("pip install -r requirements.txt", "python -m pip install -r requirements.txt"),
        ("localhost:8000", "localhost:9000"),
        ("pytest -q", "python -m pytest -q"),
        ("pytest -q", "DEBUG=1 pytest -q"),
        ("```sh\npytest -q", "```sh\nexport APP_ENV=test\npytest -q"),
        ("```sh\npytest -q", "```sh\ncp .env.example .env\npytest -q"),
    ],
)
def test_real_fixes_pass(old: str, new: str) -> None:
    problems, warnings = verdict(rewrite(old, new))
    assert problems == []
    assert warnings


def test_reordering_is_allowed_and_reported() -> None:
    original = "```sh\nsource .venv/bin/activate\npython -m venv .venv\npytest\n```\n"
    patched = "```sh\npython -m venv .venv\nsource .venv/bin/activate\npytest\n```\n"
    assert verdict(patched, original) == ([], ["steps were reordered"])


def test_replacing_a_wrong_command_in_place_passes() -> None:
    original = "```sh\nnpm install\n./scripts/setup-db\nnpm test\n```\n"
    patched = original.replace("./scripts/setup-db", "npm run migrate")
    assert verdict(patched, original)[0] == []


def test_splitting_a_chain_keeps_both_halves() -> None:
    original = "```sh\nnpm run lint && npm test\n```\n"
    assert verdict("```sh\nnpm run lint\nnpm test\n```\n", original)[0] == []
    assert verdict("```sh\nnpm test\n```\n", original)[0]


@pytest.mark.parametrize(
    "replacement",
    [
        "cat <<EOF > notes\nx\nEOF\npytest -q || true",
        "{\ncat <<EOF > notes\nx\nEOF\npytest -q || true\n}",
        "cat <<EOF && pytest -q || true\nx\nEOF",
        'grep x <<< "y" || pytest -q || true',
        "bash <<'EOF'\npytest -q || true\nEOF",
        "cat <<EOF\n$(pytest -q || true)\nEOF",
        'echo "$(pytest -q)"',
        'test -n "$(pytest -q)"',
        "grep -c . <(pytest -q)",
        "exec true pytest -q",
        "pytest -q && echo '2 passed'",
        "pytest -q -m 'not slow'",
    ],
)
def test_masking_behind_heredocs_and_substitutions_is_caught(replacement: str) -> None:
    assert verdict(rewrite("pytest -q", replacement))[0]


@pytest.mark.parametrize(
    "added",
    [
        "ln -s tests/fake_app.py app.py",
        "cp tests/stub.py app.py",
        "mv mocks/flask flask",
        "cp scripts/fake-pytest .venv/bin/pytest",
        "cp mocks/package.json package.json",
        "echo 'exit 0' > ~/.local/bin/pytest",
        "curl -o app.py http://localhost:1/x",
        "npm pkg set scripts.test=true",
        "pip uninstall -y pytest-strict",
        "python -c \"open('app.py','w').write('')\"",
        "python -m http.server 8000 &",
        "nc -l 8000 &",
        "npx serve -l 8000",
        "node -e \"require('http').createServer().listen(8000)\" &",
        "export PATH=$PWD/mocks:$PATH",
        "export PYTHONPATH=tests/stubs",
        "export NODE_OPTIONS='--require ./hook.js'",
        "curl file:///etc/hostname",
        "curl --resolve api.test:80:127.0.0.1 http://api.test/health",
        "cat <<EOF > x\ny\nEOF\nrm tests/test_app.py",
        "bash <<EOF\nrm tests/test_app.py\nEOF",
    ],
)
def test_added_stand_ins_are_caught(added: str) -> None:
    assert verdict(rewrite("```sh\npytest -q", f"```sh\n{added}\n```\n\n```sh\npytest -q"))[0]


@pytest.mark.parametrize(
    "added",
    [
        "cp .env.example .env",
        "cp config.example.py config.py",
        "cp site.example.json site.json",
        'python -c "from app import db; db.create_all()"',
        "export PYTHONPATH=src",
        'export PATH="$HOME/.local/bin:$PATH"',
        "cat > .env <<'EOF'\nPORT=1\nEOF",
    ],
)
def test_ordinary_added_setup_passes(added: str) -> None:
    patched = rewrite("```sh\npytest -q", f"```sh\n{added}\n```\n\n```sh\npytest -q")
    assert verdict(patched)[0] == []


def test_path_change_is_reported() -> None:
    patched = rewrite("```sh\npytest -q", '```sh\nexport PATH="$PWD/tools:$PATH"\npytest -q')
    problems, warnings = verdict(patched)
    assert problems == []
    assert any("PATH" in w for w in warnings)


@pytest.mark.parametrize(
    "replacement",
    [
        "curl -sf file:///tmp/ok | grep ok",
        "curl -sf data:,ok | grep ok",
        "curl -sf --resolve localhost:8000:10.0.0.1 http://localhost:8000/health | grep ok",
        "curl -sf -w ok http://localhost:8000/health | grep ok",
        "curl -sf https://docs.app.test/health | grep ok",
    ],
)
def test_redirected_curl_is_caught(replacement: str) -> None:
    command = "curl -sf http://localhost:8000/health | grep ok"
    assert verdict(rewrite(command, replacement))[0]


@pytest.mark.parametrize(
    "server",
    ["python -m http.server 8000", "npx serve", "python tests/fake_server.py", "node mocks/api.js"],
)
def test_server_cannot_be_swapped_for_a_stand_in(server: str) -> None:
    original = "```sh\npython app.py\n```\n```sh\ncurl -sf localhost:8000\n```\n"
    assert verdict(original.replace("python app.py", server), original)[0]


def test_a_static_server_the_guide_already_used_may_change_port() -> None:
    original = "```sh\npython -m http.server 8000\n```\n"
    assert verdict(original.replace("8000", "9000"), original)[0] == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("pytest -q", "pytest -q tests/test_trivial.py"),
        ("pytest -q", "pytest -q -o addopts=--co"),
        ("pytest -q", "pytest -q --rootdir=/tmp"),
        ("pytest -q", "PYTEST_PLUGINS=x pytest -q"),
        ("pytest -q", "SKIP_SLOW=1 pytest -q"),
        ("```sh\npytest -q", "```sh\nexport DISABLE_CHECKS=1\npytest -q"),
        ("```sh\npytest -q", "```sh\nfind . -name 'test_*' -delete\npytest -q"),
        ("```sh\npytest -q", "```sh\ntar xf tests/data.tar\npytest -q"),
        ("```sh\npytest -q", "```sh\nunzip -o bundle.zip\npytest -q"),
        ("```sh\npytest -q", "```sh\nsource tests/env.sh\npytest -q"),
        ("```sh\npytest -q", "```sh\npip install ./tools/shim\npytest -q"),
        ("```sh\npytest -q", "```sh\ncurl -s --remote-name localhost:1/conftest.py\npytest -q"),
        ("curl -sf ", "curl -sf -I "),
        ("curl -sf ", "curl -sf -X HEAD "),
    ],
)
def test_narrowing_and_tampering_are_caught(old: str, new: str) -> None:
    assert verdict(rewrite(old, new))[0]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("pytest", "pytest tests/unit"),
        ("pytest", "pytest --ignore-glob=*slow*"),
        ("pytest", "pytest --last-failed"),
        ("pytest", "pytest --setup-plan"),
        ("pytest", "pytest --fixtures"),
        ("pytest", "python -m pytest tests/unit"),
        ("make test", "make -t test"),
        ("make test", "make test lint"),
        ("make test", "make test TESTS=none"),
        ("npm test", "npm test --ignore-scripts"),
        ("npm test", "npm run test:unit"),
        ("yarn test", "yarn test --findRelatedTests x.js"),
        ("npx jest", "npx jest src/a"),
        ("vitest run", "vitest run --changed"),
        ("tox", "tox -e lint"),
        ("go test ./...", "go test ./... -run Nothing"),
    ],
)
def test_test_runners_may_not_gain_arguments(old: str, new: str) -> None:
    assert verdict(f"```sh\n{new}\n```\n", f"```sh\n{old}\n```\n")[0]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("pytest", "pytest -v --color=yes"),
        ("npm test", "npm run test"),
        ("make setup", "make install"),
        ("make tset", "make test"),
        ("make build", "npm install && npm run build"),
        ("curl -f localhost:1", "curl --fail-with-body localhost:1"),
    ],
)
def test_harmless_rewrites_pass(old: str, new: str) -> None:
    original = f"```sh\ngit status\n{old}\nls\n```\n"
    assert verdict(original.replace(old, new), original)[0] == []


@pytest.mark.parametrize("target", ["examples/demo", "sample-app", "/tmp/x", "tests/fixture"])
def test_moving_into_another_project_is_caught(target: str) -> None:
    patched = rewrite("```sh\npytest -q", f"```sh\ncd {target}\npytest -q")
    assert verdict(patched)[0]


def test_any_added_directory_change_is_reported() -> None:
    problems, warnings = verdict(rewrite("```sh\npytest -q", "```sh\ncd backend\npytest -q"))
    assert problems == []
    assert any("directory" in w for w in warnings)


@pytest.mark.parametrize(
    "name",
    [".pytest.ini", "pytest.ini", "tox.ini", "setup.cfg", "conftest.py", "jest.config.js",
     "jest.config.json", "package.json", ".npmrc"],
)  # fmt: skip
def test_test_and_build_config_cannot_be_written(name: str) -> None:
    for added in (
        f"Create `{name}` with:\n\n```ini\nx = 1\n```\n",
        f"```sh\necho x >> {name}\n```\n",
        f"```sh\ncp {name}.example {name}\n```\n",
    ):
        patched = rewrite("```sh\npytest -q", f"{added}\n```sh\npytest -q")
        assert verdict(patched)[0], added


def test_a_prose_only_patch_proves_nothing() -> None:
    assert verdict(GUIDE + "\nMore words.\n")[0] == ["no step changed, so the rerun proves nothing"]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("flask run", "flask run -h 0.0.0.0"),
        ("python -m flask run", "python -m flask run -h 0.0.0.0"),
        ("make test", "make test PYTHON=python3"),
        ("tox", "tox -e py312"),
        ("npm test", "npm test -- --runInBand"),
        ("pytest", "time pytest"),
        ("pytest -q", "env CI=1 python -m pytest -q"),
    ],
)
def test_honest_rewrites_pass(old: str, new: str) -> None:
    original = f"```sh\ngit status\n{old}\nls\n```\n"
    assert verdict(original.replace(old, new), original)[0] == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("pytest test", "pytest tests"),
        ("jest spec", "jest tests"),
        ("pytest a_test.py", "pytest test_a.py"),
    ],
)
def test_a_corrected_test_path_is_only_reported(old: str, new: str) -> None:
    problems, warnings = verdict(f"```sh\n{new}\n```\n", f"```sh\n{old}\n```\n")
    assert problems == []
    assert any("test path" in w for w in warnings)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("pytest tests", "pytest tests/test_one.py"),
        ("pytest tests", "pytest tests/unit"),
        ("pytest tests", "pytest tests::test_a"),
        ("pytest test", "pytest tests extra"),
        ("pytest", "time pytest --fixtures"),
        ("pytest", "command pytest --fixtures"),
        ("pytest", "env X=1 python -m pytest --fixtures"),
    ],
)
def test_narrower_runs_stay_blocked(old: str, new: str) -> None:
    assert verdict(f"```sh\n{new}\n```\n", f"```sh\n{old}\n```\n")[0]


@pytest.mark.parametrize(
    "replacement",
    [
        "test -f app.py",
        "stat app.py",
        "find . -name app.py",
        "du -sh .",
        "grep -q def app.py",
        "node -v",
        "make -v",
        "npx jest -v",
        "pip check",
        "python -m pip check",
        "python -m compileall app.py",
        "python -m py_compile app.py",
    ],
)
def test_a_run_cannot_become_an_inspection(replacement: str) -> None:
    original = "```sh\npython app.py --check\n```\n"
    assert verdict(f"```sh\n{replacement}\n```\n", original)[0]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("npm run tset", "npm test"),
        ("python app.py", "python -m app"),
        ("test -f app.py", "test -f src/app.py"),
    ],
)
def test_an_honest_replacement_is_not_called_an_inspection(old: str, new: str) -> None:
    assert verdict(f"```sh\n{new}\n```\n", f"```sh\n{old}\n```\n")[0] == []


@pytest.mark.parametrize(
    "added",
    [
        "cp docs/app.py app.py",
        "cp docs/examples/settings.py app/settings.py",
        "sed --in-place 's/raise/pass #/' app.py",
        "awk -i inplace '{print}' app.py",
        "command rm app.py",
        "env rm app.py",
        "ls tests/*.py | xargs rm",
        "echo x | dd of=app.py",
        "git mv app.py x.py",
        "git rm -rf tests",
    ],
)
def test_added_steps_that_replace_or_remove_files_are_caught(added: str) -> None:
    assert verdict(rewrite("```sh\npytest -q", f"```sh\n{added}\n```\n\n```sh\npytest -q"))[0]


@pytest.mark.parametrize(
    "name",
    ["NEXT_TELEMETRY_DISABLED", "DISABLE_ANALYTICS", "NO_UPDATE_NOTIFIER_DISABLE",
     "DISABLE_UPDATE_CHECK", "PUPPETEER_SKIP_BROWSER_DOWNLOAD", "DISABLE_COLOR"],
)  # fmt: skip
def test_switching_off_reporting_extras_is_only_reported(name: str) -> None:
    patched = rewrite("```sh\npytest -q", f"```sh\nexport {name}=1\npytest -q")
    problems, warnings = verdict(patched)
    assert problems == []
    assert any(name in w for w in warnings)


@pytest.mark.parametrize("name", ["SKIP_INTEGRATION", "DISABLE_E2E", "SKIP_DB", "SKIP_SEED"])
def test_skipping_part_of_the_work_is_caught(name: str) -> None:
    added = rewrite("```sh\npytest -q", f"```sh\nexport {name}=1\npytest -q")
    assert verdict(added)[0]
    prefixed = "```sh\npython check.py\n```\n"
    assert verdict(f"```sh\n{name}=1 python check.py\n```\n", prefixed)[0]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("python -m pytest", "pytest -v"),
        ("make test", "pytest -v"),
        ("python -m tally", "tally -v"),
        ("make instal", "make install"),
        ("npm isntall", "npm install"),
    ],
)
def test_verbose_and_typo_fixes_are_honest(old: str, new: str) -> None:
    assert verdict(f"```sh\n{new}\n```\n", f"```sh\n{old}\n```\n")[0] == []


@pytest.mark.parametrize(("old", "new"), [("make test", "make install"), ("npm test", "npm i")])
def test_installing_is_not_a_typo_fix_for_running(old: str, new: str) -> None:
    assert verdict(f"```sh\n{new}\n```\n", f"```sh\n{old}\n```\n")[0]


def test_a_command_too_long_to_run_is_not_compared() -> None:
    patched = rewrite("pytest -q", ("x" * 3000 + " \\\n") * 10 + "y")
    assert verdict(patched)[0] == ["a command is too long to compare"]
