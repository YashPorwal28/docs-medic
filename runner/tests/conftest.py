"""Real Docker: a runner process on a random port and its own egress proxy."""

import contextlib
import io
import os
import socket
import subprocess
import sys
import tarfile
import time
import uuid
from pathlib import Path

import docker
import httpx
import pytest

REPO = Path(__file__).resolve().parents[2]
TOKEN = uuid.uuid4().hex
CANARY = "canary-" + uuid.uuid4().hex


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(condition, seconds: float = 20) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.1)


def make_tar(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, text in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(text.encode())
            archive.addfile(info, io.BytesIO(text.encode()))
    return buffer.getvalue()


class Sandbox:
    def __init__(self, http: httpx.Client, sandbox_id: str) -> None:
        self.http, self.id = http, sandbox_id
        self.url = f"/sandboxes/{sandbox_id}"

    def exec(self, command: str, **options: object) -> dict:
        reply = self.http.post(f"{self.url}/exec", json={"command": command, **options})
        assert reply.status_code == 200, reply.text
        return reply.json()

    def output(self, command: str, **options: object) -> str:
        return self.exec(command, **options)["output"]

    def upload(self, archive: bytes) -> httpx.Response:
        return self.http.put(f"{self.url}/workspace", content=archive)

    def delete(self) -> None:
        assert self.http.delete(self.url).status_code == 204


class Runner:
    def __init__(self, instance: str, **env: str) -> None:
        self.instance = instance
        self.port = free_port()
        self.env = os.environ | {
            "RUNNER_TOKEN": TOKEN,
            "DOCS_MEDIC_INSTANCE": instance,
            "DOCS_MEDIC_CANARY": CANARY,
            "RUNNER_HOST": "127.0.0.1",
            "RUNNER_PORT": str(self.port),
            **env,
        }
        self.http = httpx.Client(
            base_url=f"http://127.0.0.1:{self.port}",
            headers={"Authorization": f"Bearer {TOKEN}"},
            timeout=360,
        )
        self.start()

    def start(self) -> None:
        self.process = subprocess.Popen([sys.executable, "-m", "medic_runner"], env=self.env)
        for _ in range(200):
            with contextlib.suppress(httpx.TransportError):
                if self.http.get("/healthz").status_code == 200:
                    return
            time.sleep(0.1)
        raise RuntimeError("runner did not start")

    def kill(self) -> None:
        self.process.kill()
        self.process.wait()

    def post(self, network: str = "none", project: str = "app") -> httpx.Response:
        body = {"run_id": "test", "project_dir": project, "network": network}
        return self.http.post("/sandboxes", json=body)

    def create(self, network: str = "none", project: str = "app") -> Sandbox:
        reply = self.post(network, project)
        assert reply.status_code == 201, reply.text
        return Sandbox(self.http, reply.json()["sandbox_id"])


@pytest.fixture(scope="session")
def client() -> docker.DockerClient:
    for name, folder in (("sandbox", "sandbox"), ("egress", "egress")):
        tag = f"docs-medic-{name}:local"
        subprocess.run(["docker", "build", "-q", "-t", tag, str(REPO / folder)], check=True)
    return docker.from_env()


@contextlib.contextmanager
def running_runner(client: docker.DockerClient, egress: bool = True, **env: str):
    """A runner with a unique instance name; removes everything it made."""
    instance = f"test-{uuid.uuid4().hex[:8]}"
    mine = {"docs-medic.test": instance}
    outbound = proxy = runner = None
    try:
        if egress:
            outbound = client.networks.create(f"docsmedic-{instance}-outbound", labels=mine)
            proxy = client.containers.run(
                "docs-medic-egress:local",
                detach=True,
                name=f"docsmedic-{instance}-egress",
                network=outbound.name,
                labels=mine | {"docs-medic.egress": instance},
                read_only=True,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges"],
                mem_limit="64m",
            )
        runner = Runner(instance, **env)
        yield runner
    finally:
        if runner:
            runner.kill()
        by_instance = {"label": f"docs-medic.instance={instance}"}
        for container in client.containers.list(all=True, filters=by_instance, ignore_removed=True):
            with contextlib.suppress(docker.errors.APIError):
                container.remove(force=True)
        if proxy:
            proxy.remove(force=True)
        for network in client.networks.list(filters=by_instance):
            network.remove()
        if outbound:
            outbound.remove()


@pytest.fixture(scope="module")
def runner(client):
    with running_runner(client) as started:
        yield started


@pytest.fixture
def sandbox(runner):
    created = runner.create()
    yield created
    created.delete()
