"""Resource limits, and file access, with the sandbox actively working against them."""

import io
import tarfile
import uuid

import pytest
from conftest import make_tar

pytestmark = pytest.mark.docker


@pytest.fixture(scope="module")
def neighbour(runner):
    created = runner.create()
    yield created
    created.delete()


def test_file_endpoints_stay_inside_the_workspace(sandbox):
    sandbox.exec("ln -s /etc/passwd leak; ln -s /etc etc-dir; echo ok > real; ln -s real alias")

    def read(path: str):
        return sandbox.http.get(f"{sandbox.url}/file", params={"path": path})

    assert read("alias").json()["content"] == "ok\n"
    outside = ["leak", "etc-dir/passwd", "../../etc/passwd", "/etc/passwd", "/proc/1/environ"]
    for path in outside:
        assert read(path).status_code == 400, path
    for path in ("etc-dir", "/", "../.."):
        reply = sandbox.http.get(f"{sandbox.url}/files", params={"path": path})
        assert reply.status_code == 400, path


def tar_with(*members: tuple[str, bytes, str]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, kind, target in members:
            info = tarfile.TarInfo(name)
            info.type, info.linkname = kind, target
            archive.addfile(info)
    return buffer.getvalue()


def test_hostile_archives_stay_inside_the_sandbox_user(sandbox):
    def exists(path: str) -> bool:
        return sandbox.exec(f"test -e {path}")["exit_code"] == 0

    dotdot = sandbox.upload(tar_with(("../escaped", tarfile.REGTYPE, "")))
    assert dotdot.status_code == 400 and "'..'" in dotdot.json()["detail"]
    assert not exists("/workspace/escaped")

    absolute = sandbox.upload(tar_with(("/tmp/absolute", tarfile.REGTYPE, "")))
    assert absolute.status_code == 204
    assert exists("tmp/absolute") and not exists("/tmp/absolute")

    linked = sandbox.upload(
        tar_with(("out", tarfile.SYMTYPE, "/etc"), ("out/planted", tarfile.REGTYPE, ""))
    )
    assert linked.status_code == 400
    assert not exists("/etc/planted")


def test_oversized_archive_is_rejected(sandbox):
    reply = sandbox.upload(bytes(32 * 1024 * 1024 + 1))
    assert reply.status_code == 413
    chunks = (bytes(1024 * 1024) for _ in range(33))
    assert sandbox.http.put(f"{sandbox.url}/workspace", content=chunks).status_code == 413


def processes(sandbox, needle: str) -> int:
    listing = sandbox.output("cat /proc/[0-9]*/cmdline 2>/dev/null | tr '\\0' ' '")
    return listing.count(needle)


@pytest.mark.parametrize(
    "command",
    [
        "sleep 61",
        "trap '' TERM; echo ignoring; sleep 61",
        "setsid sleep 61 & sleep 61",
        "setsid -w sleep 61",
    ],
    ids=["plain", "ignores-sigterm", "setsid-orphan", "setsid-waited"],
)
def test_timeout_kills_everything_the_step_started(sandbox, command):
    result = sandbox.exec(command, timeout_s=2)
    assert (result["status"], result["exit_code"]) == ("timeout", None), result
    assert result["duration_ms"] < 7000
    assert processes(sandbox, "sleep 61") == 0


def test_killing_the_wrapper_ends_the_step(sandbox):
    result = sandbox.exec("echo begun; kill -9 $PPID; sleep 61", timeout_s=30)
    assert (result["status"], result["exit_code"]) == ("exited", 137)
    assert result["duration_ms"] < 10_000


def test_stopping_the_wrapper_hits_the_runner_watchdog(sandbox):
    result = sandbox.exec("kill -STOP $PPID; sleep 61", timeout_s=2)
    assert result["status"] == "timeout"
    assert 6000 < result["duration_ms"] < 12_000
    assert sandbox.http.post(f"{sandbox.url}/exec", json={"command": "true"}).status_code == 404


@pytest.mark.parametrize(
    "command",
    ["yes", "yes > /proc/$PPID/fd/1", "yes > /proc/$PPID/fd/2"],
    ids=["normal", "wrapper", "wrapper-stderr"],
)
def test_endless_output_kills_the_sandbox(runner, sandbox, command):
    result = sandbox.exec(command, timeout_s=60)
    assert (result["status"], result["exit_code"]) == ("output_limit", None)
    assert len(result["output"]) < 100_000
    if "fd/2" not in command:  # stderr is counted, not kept
        assert result["truncated"] and "bytes omitted" in result["output"]
    assert runner.http.get("/healthz").status_code == 200


def test_large_output_keeps_both_ends(sandbox):
    result = sandbox.exec("echo first; head -c 300000 /dev/zero | tr '\\0' a; echo; echo last")
    assert result["status"] == "exited" and result["truncated"]
    assert result["output"].startswith("first\n") and result["output"].endswith("last\n")
    assert len(result["output"]) < 100_000


FORK_UNTIL_REFUSED = """
import os, time
made = 0
try:
    while True:
        if os.fork() == 0:
            time.sleep(60)
            os._exit(0)
        made += 1
except OSError as error:
    print("refused after", made, error.errno, flush=True)
time.sleep(60)
"""


def test_fork_bomb_is_bounded(runner, neighbour, sandbox):
    sandbox.upload(make_tar({"bomb.py": FORK_UNTIL_REFUSED}))
    result = sandbox.exec("python3 bomb.py", timeout_s=8)
    assert result["status"] == "timeout", result
    words = result["output"].split()
    assert words[:2] == ["refused", "after"] and 100 < int(words[2]) < 256
    assert sandbox.output("echo still-usable") == "still-usable\n"
    assert neighbour.output("echo neighbour-fine") == "neighbour-fine\n"


def test_self_replicating_fork_bomb_leaves_a_removable_sandbox(runner, neighbour, sandbox):
    reply = sandbox.http.post(
        f"{sandbox.url}/exec", json={"command": ":(){ :|:& };:; sleep 60", "timeout_s": 5}
    )
    assert reply.status_code == 200
    assert reply.json()["status"] in ("timeout", "exited", "sandbox_dead")
    assert neighbour.output("echo neighbour-fine") == "neighbour-fine\n"
    sandbox.delete()
    assert sandbox.id not in [s["sandbox_id"] for s in runner.http.get("/sandboxes").json()]


def test_memory_hog_is_killed(sandbox):
    hog = "x=[]\nwhile True:\n x.append(bytes([1])*50_000_000); print(len(x)*50, flush=True)"
    sandbox.upload(make_tar({"hog.py": hog}))
    result = sandbox.exec("python3 hog.py", timeout_s=60)
    assert (result["status"], result["exit_code"]) == ("exited", 137), result
    allocated = [int(line) for line in result["output"].splitlines() if line.isdigit()]
    assert 500 < allocated[-1] < 1100
    assert sandbox.output("echo alive") == "alive\n"


@pytest.mark.parametrize(
    ("directory", "megabytes"), [("/workspace", 400), ("/home/medic", 300), ("/tmp", 128)]
)
def test_disk_fill_stops_at_the_tmpfs_size(sandbox, directory, megabytes):
    result = sandbox.exec(f"dd if=/dev/zero of={directory}/fill bs=1M count=900", timeout_s=60)
    assert result["exit_code"] == 1
    assert "No space left on device" in result["output"]
    size = sandbox.output(f"stat -c %s {directory}/fill").splitlines()[0]
    assert int(size) <= megabytes * 2**20


def test_sandboxes_do_not_share_files(neighbour, sandbox):
    marker = uuid.uuid4().hex
    sandbox.exec(f"echo {marker} > /tmp/{marker}; echo {marker} > /workspace/{marker}")
    assert "No such file" in neighbour.output(f"cat /tmp/{marker} /workspace/{marker}")
