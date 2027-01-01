"""What can be done inside an existing sandbox."""

import time
from typing import Literal

from docker.errors import APIError, NotFound
from docker.models.containers import Container
from fastapi import HTTPException
from pydantic import BaseModel, ValidationError

from medic_runner import execution
from medic_runner.sandboxes import PROJECT, SANDBOX, Sandboxes

# Time allowed beyond the in-sandbox timeout before the container is killed.
GRACE_S = 5
HELPER_LIMIT_S = 15
UPLOAD_LIMIT_S = 60
# 64 KiB of content, or medic-files' budget for names, fits even when JSON escapes it all.
HELPER_MAX_BYTES = 512 * 1024

Mode = Literal["foreground", "background"]
Status = Literal["exited", "running", "timeout", "output_limit", "sandbox_dead"]


class ExecResult(BaseModel):
    status: Status
    exit_code: int | None = None
    output: str = ""
    truncated: bool = False
    duration_ms: int = 0


class FileContent(BaseModel):
    path: str
    content: str
    truncated: bool


class FileList(BaseModel):
    files: list[str]


def execute(
    sandboxes: Sandboxes, container: Container, command: str, mode: Mode, limit_s: int
) -> ExecResult:
    """`limit_s` is the command timeout, or in background mode the wait for readiness.

    The status comes partly from processes inside the sandbox, so a hostile step can lie
    about its own result (claim "running" or a timeout). Limits do not depend on it.
    """
    short = "fg" if mode == "foreground" else "bg"
    argv = ["/usr/local/bin/medic-exec", short, str(limit_s), command]
    capture = execution.Capture()
    started = time.monotonic()
    done = execution.run(sandboxes.client.api, str(container.id), argv, limit_s + GRACE_S, capture)
    elapsed = time.monotonic() - started
    if done.code == 137:  # SIGKILL: give a dying container a moment to show as such
        time.sleep(0.5)

    status: Status = "exited"
    code = done.code
    if done.over_limit:
        status, code = "output_limit", None
    elif done.timed_out:
        status = "timeout"
    elif code is None or not _is_running(sandboxes, container):
        status, code = "sandbox_dead", None
    elif mode == "background" and code == 0 and done.stderr == b"running":
        status, code = "running", None
    elif mode == "foreground" and code == 124 and elapsed >= limit_s:
        status, code = "timeout", None
    if status in ("output_limit", "sandbox_dead") or done.timed_out:
        sandboxes.delete(container.labels[SANDBOX])  # frees its slot and network now
    return ExecResult(
        status=status,
        exit_code=code,
        output=capture.text(),
        truncated=capture.truncated,
        duration_ms=int(elapsed * 1000),
    )


def _is_running(sandboxes: Sandboxes, container: Container) -> bool:
    try:
        state = sandboxes.client.api.inspect_container(str(container.id))["State"]
    except NotFound:
        return False
    return bool(state["Status"] == "running")


def upload(sandboxes: Sandboxes, container: Container, archive: bytearray) -> None:
    target = f"/workspace/{container.labels[PROJECT]}"
    argv = ["/usr/bin/tar", "-x", "-f", "-", "--no-same-owner", "-C", target]
    try:
        done = execution.feed(
            sandboxes.client.api, str(container.id), argv, archive, UPLOAD_LIMIT_S
        )
    except APIError:
        raise HTTPException(409, "sandbox is not running") from None
    if done.code != 0:
        raise HTTPException(400, f"unpack failed: {done.stderr.decode('utf-8', 'replace')}")


def _helper(sandboxes: Sandboxes, container: Container, op: str, path: str) -> str:
    project = f"/workspace/{container.labels[PROJECT]}"
    argv = ["/usr/local/bin/medic-files", op, project, path]
    # The sandbox can interfere with this process, so its output is bounded and validated.
    capture = execution.Capture(head=HELPER_MAX_BYTES, tail=0)
    if not sandboxes.helper_slots.acquire(timeout=HELPER_LIMIT_S):
        raise HTTPException(503, "too many file requests")
    try:
        done = execution.run(
            sandboxes.client.api,
            str(container.id),
            argv,
            HELPER_LIMIT_S,
            capture,
            kill_at=HELPER_MAX_BYTES,
        )
    finally:
        sandboxes.helper_slots.release()
    if done.code == 3:
        raise HTTPException(400, "path is outside the workspace or the wrong kind")
    if done.code == 4:
        raise HTTPException(404, "no such path")
    if done.code != 0:
        raise HTTPException(503, "sandbox could not run the request")
    return capture.text()


def read_file(sandboxes: Sandboxes, container: Container, path: str) -> FileContent:
    output = _helper(sandboxes, container, "read", path)
    try:
        return FileContent.model_validate_json(output)
    except ValidationError:
        raise HTTPException(503, "sandbox returned an invalid reply") from None


def list_files(sandboxes: Sandboxes, container: Container, path: str) -> FileList:
    output = _helper(sandboxes, container, "list", path)
    try:
        return FileList.model_validate_json(output)
    except ValidationError:
        raise HTTPException(503, "sandbox returned an invalid reply") from None
