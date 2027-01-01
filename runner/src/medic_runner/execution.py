"""Run one `docker exec` with limits that hold whatever happens inside the container."""

import contextlib
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass

from docker import APIClient
from docker.errors import APIError
from docker.utils.socket import frames_iter

SANDBOX_USER = "10001:10001"
KEEP_BYTES = 48 * 1024
KILL_AT_BYTES = 4 * 1024 * 1024


class Capture:
    """Keeps the first and last bytes of a stream and counts the rest."""

    def __init__(self, head: int = KEEP_BYTES, tail: int = KEEP_BYTES) -> None:
        self.head_limit, self.tail_limit = head, tail
        self.head, self.tail = bytearray(), bytearray()
        self.total = 0

    def add(self, data: bytes) -> None:
        self.total += len(data)
        room = self.head_limit - len(self.head)
        self.head += data[:room]
        self.tail += data[room:]
        del self.tail[: max(0, len(self.tail) - self.tail_limit)]

    @property
    def truncated(self) -> bool:
        return self.total > len(self.head) + len(self.tail)

    def text(self) -> str:
        marker = b""
        if self.truncated:
            omitted = self.total - len(self.head) - len(self.tail)
            marker = f"\n[... {omitted} bytes omitted ...]\n".encode()
        return (self.head + marker + self.tail).decode("utf-8", "replace")


@dataclass
class Exit:
    code: int | None = None  # None when the container went away
    stderr: bytes = b""
    timed_out: bool = False  # the runner's watchdog killed the container
    over_limit: bool = False


def kill(api: APIClient, container_id: str) -> None:
    # Fails only when the container is already stopped or gone, which is the goal.
    with contextlib.suppress(APIError):
        api.kill(container_id)


@contextlib.contextmanager
def watchdog(api: APIClient, container_id: str, seconds: float) -> Iterator[threading.Event]:
    fired = threading.Event()

    def expire() -> None:
        fired.set()
        kill(api, container_id)

    timer = threading.Timer(seconds, expire)
    timer.start()
    try:
        yield fired
    finally:
        timer.cancel()


def exit_code(api: APIClient, exec_id: str) -> int | None:
    # The stream can close a moment before the daemon records the exit.
    for _ in range(100):
        state = api.exec_inspect(exec_id)
        if not state["Running"]:
            return int(state["ExitCode"])
        time.sleep(0.05)
    return None


def run(
    api: APIClient,
    container_id: str,
    argv: list[str],
    limit_s: float,
    capture: Capture,
    kill_at: int = KILL_AT_BYTES,
) -> Exit:
    """Stream stdout into `capture`. Kills the container on time or output overrun."""
    result = Exit()
    stderr = bytearray()
    stderr_total = 0
    try:
        exec_id = api.exec_create(container_id, argv, user=SANDBOX_USER)["Id"]
        with watchdog(api, container_id, limit_s) as fired:
            for out, err in api.exec_start(exec_id, stream=True, demux=True):
                if err:
                    stderr_total += len(err)
                    stderr += err[:64]
                    del stderr[64:]
                if out:
                    capture.add(out)
                if capture.total + stderr_total > kill_at:
                    kill(api, container_id)
                    result.over_limit = True
                    break
        result.timed_out = fired.is_set()
        result.stderr = bytes(stderr)
        if not (result.timed_out or result.over_limit):
            result.code = exit_code(api, exec_id)
    except APIError:
        pass  # the container stopped or was removed under us; code stays None
    return result


def feed(
    api: APIClient, container_id: str, argv: list[str], data: bytearray, limit_s: float
) -> Exit:
    """Run a command with `data` on stdin. `docker cp` cannot write into a tmpfs."""
    exec_id = api.exec_create(container_id, argv, stdin=True, user=SANDBOX_USER)["Id"]
    stream = api.exec_start(exec_id, socket=True)
    errors = bytearray()
    with watchdog(api, container_id, limit_s) as fired:
        # The command may exit before reading everything; its exit code says why.
        with contextlib.suppress(OSError):
            raw = stream._sock  # type: ignore[union-attr]  # always a unix socket here
            raw.sendall(data)
            raw.shutdown(socket.SHUT_WR)
        for _, chunk in frames_iter(stream, tty=False):  # type: ignore[no-untyped-call]
            errors += chunk[: 2000 - len(errors)]
    stream.close()
    code = None if fired.is_set() else exit_code(api, exec_id)
    return Exit(code=code, stderr=bytes(errors), timed_out=fired.is_set())
