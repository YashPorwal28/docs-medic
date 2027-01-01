"""Sandbox lifecycle. Everything is found by our labels, never by a caller's docker id."""

import contextlib
import logging
import re
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

from docker import DockerClient
from docker.errors import APIError, DockerException, NotFound
from docker.models.containers import Container
from docker.types import LogConfig, Ulimit
from fastapi import HTTPException

from medic_runner import execution
from medic_runner.config import Settings

SANDBOX = "docs-medic.sandbox"
INSTANCE = "docs-medic.instance"
CREATED = "docs-medic.created"
RUN = "docs-medic.run"
PROJECT = "docs-medic.project"
EGRESS = "docs-medic.egress"
ID_PATTERN = re.compile(r"sbx-[0-9a-f]{32}")

# Without this the host side of the bridge has an address the sandbox can connect to.
ISOLATED_GATEWAY = {"com.docker.network.bridge.gateway_mode_ipv4": "isolated"}
ISOLATED_GATEWAY_API = (1, 48)

# Init and the expiry timer run as another user than the steps, which therefore
# cannot stop, kill or trace them.
INIT_USER = "10002:10002"
# See seccomp.NOTICE beside it.
SECCOMP = (Path(__file__).parent / "seccomp.json").read_text()

PATH = (
    "/home/medic/.local/bin:/home/medic/.npm-global/bin:"
    "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
)
TMPFS = {
    path: f"rw,nosuid,nodev,exec,size={size},uid=10001,gid=10001,mode=0755"
    for path, size in {"/workspace": "400m", "/home/medic": "300m", "/tmp": "128m"}.items()
}

log = logging.getLogger(__name__)
Network = Literal["none", "registry"]


class Sandboxes:
    def __init__(self, client: DockerClient, settings: Settings) -> None:
        self.client = client
        self.settings = settings
        # Held while creating and reaping, so the cap holds and the reaper never
        # sees a half-built sandbox.
        self._lock = threading.Lock()
        self._busy: dict[str, threading.Lock] = {}
        self.helper_slots = threading.BoundedSemaphore(2)

    def _labelled(self, sandbox_id: str | None = None) -> dict[str, Any]:
        sandbox = f"{SANDBOX}={sandbox_id}" if sandbox_id else SANDBOX
        return {"label": [sandbox, f"{INSTANCE}={self.settings.instance}"]}

    def containers(self, sandbox_id: str | None = None) -> list[Container]:
        return self.client.containers.list(
            all=True, filters=self._labelled(sandbox_id), ignore_removed=True
        )

    def find(self, sandbox_id: str) -> Container:
        if ID_PATTERN.fullmatch(sandbox_id):
            for container in self.containers(sandbox_id):
                return container
        raise HTTPException(404, "no such sandbox")

    @contextlib.contextmanager
    def exclusive(self, sandbox_id: str) -> Iterator[None]:
        """Steps share shell state, so one command or upload at a time."""
        lock = self._busy.setdefault(sandbox_id, threading.Lock())
        if not lock.acquire(blocking=False):
            raise HTTPException(409, "sandbox is busy")
        try:
            yield
        finally:
            lock.release()

    def create(self, run_id: str, project_dir: str, network: Network) -> str:
        with self._lock:
            if len(self.containers()) >= self.settings.max_sandboxes:
                raise HTTPException(429, "sandbox limit reached")
            sandbox_id = f"sbx-{uuid.uuid4().hex}"
            labels = {
                SANDBOX: sandbox_id,
                INSTANCE: self.settings.instance,
                CREATED: str(int(time.time())),
                RUN: run_id,
                PROJECT: project_dir,
            }
            try:
                self._start(sandbox_id, labels, network)
                self._prepare(sandbox_id, f"/workspace/{project_dir}")
            except BaseException:
                self._remove(sandbox_id)
                raise
        return sandbox_id

    def _start(self, sandbox_id: str, labels: dict[str, str], network: Network) -> None:
        environment = {"HOME": "/home/medic", "PATH": PATH, "LANG": "C.UTF-8", "CI": "1"}
        net: dict[str, Any] = {"network_mode": "none"}
        if network == "registry":
            net = {"network": self._registry_network(sandbox_id, labels)}
            for name in ("HTTP_PROXY", "HTTPS_PROXY"):
                environment[name] = environment[name.lower()] = "http://egress:3128"
            environment["NO_PROXY"] = environment["no_proxy"] = "localhost,127.0.0.1"
        container = self.client.containers.create(
            self.settings.image,
            ["sleep", str(self.settings.max_age_s)],
            name=sandbox_id,
            labels=labels,
            environment=environment,
            user=INIT_USER,
            hostname="sandbox",
            working_dir="/workspace",
            cap_drop=["ALL"],
            security_opt=["no-new-privileges", f"seccomp={SECCOMP}"],
            read_only=True,
            tmpfs=TMPFS,
            init=True,
            ipc_mode="private",
            mem_limit="1g",
            memswap_limit="1g",
            nano_cpus=1_000_000_000,
            pids_limit=256,
            ulimits=[Ulimit(name="nofile", soft=1024, hard=1024)],
            sysctls={"net.ipv6.conf.all.disable_ipv6": "1"},
            log_config=LogConfig(type="none"),
            auto_remove=True,
            **net,
        )
        container.start()

    def _registry_network(self, sandbox_id: str, labels: dict[str, str]) -> str:
        version = tuple(int(part) for part in self.client.api.api_version.split("."))
        if version < ISOLATED_GATEWAY_API:
            raise HTTPException(503, "registry mode needs Docker Engine 28 or newer")
        proxies = self.client.containers.list(
            filters={"label": f"{EGRESS}={self.settings.instance}"}, ignore_removed=True
        )
        if not proxies:
            raise HTTPException(503, "egress proxy is not running")
        network = self.client.networks.create(
            sandbox_id,
            driver="bridge",
            internal=True,
            enable_ipv6=False,
            options=ISOLATED_GATEWAY,
            labels=labels,
        )
        network.connect(proxies[0], aliases=["egress"])
        return sandbox_id

    def _prepare(self, sandbox_id: str, workdir: str) -> None:
        script = 'mkdir -p "$1" /home/medic/.medic && printf %s "$1" > /home/medic/.medic/cwd'
        done = execution.run(
            self.client.api,
            sandbox_id,
            ["sh", "-c", script, "sh", workdir],
            15,
            execution.Capture(),
        )
        if done.code != 0:
            raise HTTPException(503, "sandbox did not start")

    def delete(self, sandbox_id: str) -> None:
        if ID_PATTERN.fullmatch(sandbox_id):
            with self._lock:  # not while the reaper is removing the same objects
                self._remove(sandbox_id)
            self._busy.pop(sandbox_id, None)

    def _remove(self, sandbox_id: str) -> None:
        for container in self.containers(sandbox_id):
            # NotFound: auto_remove got there first.
            with contextlib.suppress(NotFound):
                try:
                    container.remove(force=True)
                except APIError as error:
                    if error.status_code != 409:  # removal already in progress
                        raise
                container.wait(condition="removed", timeout=30)
        api = self.client.api
        for network in self.client.networks.list(filters=self._labelled(sandbox_id)):
            with contextlib.suppress(NotFound):
                network.reload()
                for attached in network.attrs["Containers"] or {}:
                    api.disconnect_container_from_network(attached, str(network.id), force=True)
                network.remove()

    def reap(self, everything: bool = False) -> None:
        """Remove expired sandboxes and networks left by ones that already exited."""
        with self._lock:
            oldest = time.time() - self.settings.max_age_s
            containers = self.containers()
            keep = {
                c.labels[SANDBOX]
                for c in containers
                if not everything and int(c.labels[CREATED]) > oldest
            }
            found = {c.labels[SANDBOX] for c in containers} | {
                n.attrs["Labels"][SANDBOX]
                for n in self.client.networks.list(filters=self._labelled())
            }
            for sandbox_id in found - keep:
                log.info("reaping %s", sandbox_id)
                try:
                    self._remove(sandbox_id)
                except (DockerException, OSError):
                    log.exception("could not remove %s", sandbox_id)
                self._busy.pop(sandbox_id, None)
