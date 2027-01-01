"""Things a setup guide legitimately does."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import make_tar, wait_for

pytestmark = pytest.mark.docker


def test_state_carries_over_between_steps(sandbox):
    assert sandbox.exec("mkdir -p sub && cd sub && export GREETING='two words'")["exit_code"] == 0
    assert sandbox.output('pwd; echo "$GREETING"') == "/workspace/app/sub\ntwo words\n"
    assert sandbox.exec("cd .. && export KEPT=1; exit 3")["exit_code"] == 3
    assert sandbox.output("pwd; echo $KEPT") == "/workspace/app\n1\n"
    failed = sandbox.exec("set -e\nexport BEFORE=yes\nfalse\necho unreachable")
    assert (failed["status"], failed["exit_code"], failed["output"]) == ("exited", 1, "")
    assert sandbox.output("echo $BEFORE; false; echo still-going") == "yes\nstill-going\n"


def test_venv_heredoc_and_multiline(sandbox):
    assert sandbox.exec("python3 -m venv .venv\nsource .venv/bin/activate")["exit_code"] == 0
    assert sandbox.output("which python") == "/workspace/app/.venv/bin/python\n"
    sandbox.exec("cat > hello.py <<'END'\nprint('$HOME stays literal')\nEND")
    assert sandbox.output("python hello.py") == "$HOME stays literal\n"


def test_exit_codes_and_syntax_errors(sandbox):
    assert sandbox.exec("no-such-program")["exit_code"] == 127
    assert sandbox.exec("if then")["exit_code"] == 2
    assert sandbox.exec("exit 124")["status"] == "exited"
    assert sandbox.exec("-x; echo after")["output"].endswith("after\n")
    assert sandbox.output("cat; echo after-stdin") == "after-stdin\n"


def test_background_server_then_request(sandbox):
    server = sandbox.exec("echo up; python3 -m http.server 8000", mode="background")
    assert (server["status"], server["exit_code"]) == ("running", None)
    assert server["duration_ms"] < 5000
    # The server logs this request after its exec has ended; that write must not break it.
    for _ in range(2):
        assert "200" in sandbox.output("curl -sS -I localhost:8000 | head -1")
    died = sandbox.exec("echo oops; exit 7", mode="background")
    assert (died["status"], died["exit_code"], died["output"]) == ("exited", 7, "oops\n")


@pytest.mark.parametrize("mode", ["foreground", "background"])
def test_a_failing_step_is_not_reported_as_running(sandbox, mode):
    result = sandbox.exec("printf running >/proc/$PPID/fd/2; exit 1", mode=mode)
    assert (result["status"], result["exit_code"]) == ("exited", 1)


def test_ampersand_in_a_foreground_step_does_not_hang_it(sandbox):
    result = sandbox.exec("python3 -m http.server 8001 & sleep 1; echo started", timeout_s=20)
    assert (result["status"], result["exit_code"]) == ("exited", 0)
    assert result["duration_ms"] < 5000
    assert "200" in sandbox.output("curl -sS -I localhost:8001 | head -1")


def test_upload_read_and_list(sandbox):
    files = {"README.md": "# hi\n", "node_modules/x.js": "", "big.txt": "a" * 5_000_000}
    assert sandbox.upload(make_tar(files)).status_code == 204
    listed = sandbox.http.get(f"{sandbox.url}/files").json()["files"]
    assert listed == ["README.md", "big.txt"]
    read = sandbox.http.get(f"{sandbox.url}/file", params={"path": "README.md"}).json()
    assert read == {"path": "README.md", "content": "# hi\n", "truncated": False}
    big = sandbox.http.get(f"{sandbox.url}/file", params={"path": "big.txt"}).json()
    assert big["truncated"] and len(big["content"]) == 64 * 1024
    missing = sandbox.http.get(f"{sandbox.url}/file", params={"path": "nope"})
    assert missing.status_code == 404
    sandbox.exec("mkfifo pipe")
    assert sandbox.http.get(f"{sandbox.url}/file?path=pipe").status_code == 400


def test_the_largest_replies_fit_the_cap(sandbox):
    # Control characters are the longest once escaped.
    sandbox.exec("head -c 70000 /dev/zero | tr '\\0' '\\1' > worst")
    read = sandbox.http.get(f"{sandbox.url}/file?path=worst")
    assert read.status_code == 200 and len(read.json()["content"]) == 64 * 1024
    sandbox.exec(
        "d=$(printf 'd%.0s' {1..200}); mkdir -p $d/$d/$d/$d; cd $d/$d/$d/$d; "
        "for i in {1..500}; do : > $(printf 'f%.0s' {1..200})$i; done"
    )
    listed = sandbox.http.get(f"{sandbox.url}/files")
    assert listed.status_code == 200 and 300 < len(listed.json()["files"]) <= 500
    assert sandbox.output("echo alive") == "alive\n"


def test_ids_limit_and_idempotent_delete(runner):
    with ThreadPoolExecutor(6) as pool:
        replies = list(pool.map(lambda _: runner.post(), range(6)))
    created = [r.json()["sandbox_id"] for r in replies if r.status_code == 201]
    try:
        assert sorted(r.status_code for r in replies) == [201, 201, 201, 429, 429, 429]
        listed = runner.http.get("/sandboxes").json()
        assert sorted(s["sandbox_id"] for s in listed) == sorted(created)
    finally:
        for sandbox_id in created:
            assert runner.http.delete(f"/sandboxes/{sandbox_id}").status_code == 204
    gone = f"/sandboxes/{created[0]}"
    assert runner.http.delete(gone).status_code == 204
    assert runner.http.post(f"{gone}/exec", json={"command": "true"}).status_code == 404
    assert runner.http.get("/sandboxes/sbx-nope/files").status_code == 404


def test_delete_during_a_command(runner):
    sandbox = runner.create()
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(sandbox.exec, "touch begun; sleep 60")
        wait_for(lambda: sandbox.http.get(f"{sandbox.url}/file?path=begun").status_code == 200)
        second = sandbox.http.post(f"{sandbox.url}/exec", json={"command": "true"})
        sandbox.delete()
        assert second.status_code == 409
        assert running.result(timeout=20)["status"] == "sandbox_dead"
    assert runner.http.get("/sandboxes").json() == []


@pytest.fixture(scope="module")
def pair(runner):
    first, second = runner.create("registry"), runner.create("registry")
    yield first, second
    first.delete()
    second.delete()


def test_pip_install_through_the_proxy(pair):
    first, second = pair
    installed = first.exec("pip install six==1.17.0 && python -c 'import six; print(six.__file__)'")
    assert installed["exit_code"] == 0, installed["output"]
    assert "/home/medic/.local/" in installed["output"]
    assert "No module named 'six'" in second.output("python -c 'import six'")


def test_npm_install_local_and_global(pair):
    first, _ = pair
    local = first.exec("npm install is-number@7.0.0 && node -e 'require(\"is-number\")'")
    assert local["exit_code"] == 0, local["output"]
    installed = first.exec("npm install -g semver@7.7.2 && semver 1.2.3 && which semver")
    assert installed["exit_code"] == 0, installed["output"]
    assert "/home/medic/.npm-global/bin/semver" in installed["output"]
