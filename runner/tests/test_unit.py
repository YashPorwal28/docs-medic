import asyncio
import time
from types import SimpleNamespace

import httpx
import pytest
from docker.errors import APIError
from fastapi.testclient import TestClient

from medic_runner import workspace
from medic_runner.api import create_app
from medic_runner.config import Settings
from medic_runner.execution import Capture
from medic_runner.sandboxes import CREATED, SANDBOX, Sandboxes


@pytest.fixture
def api() -> TestClient:
    # No Docker client: everything here must be rejected before reaching it.
    return TestClient(create_app(Sandboxes(None, Settings(token="s3cret", instance="unit"))))


@pytest.mark.parametrize("header", [None, "Bearer wrong", "s3cret", "Bearer s3cret "])
def test_needs_the_exact_token(api, header):
    headers = {"Authorization": header} if header else {}
    assert api.get("/sandboxes", headers=headers).status_code == 401
    assert api.post("/sandboxes", headers=headers, content=b"x" * 10).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {"project_dir": ".."},
        {"project_dir": "a/b"},
        {"run_id": "A B"},
        {"network": "host"},
        {"image": "alpine"},
        {"mounts": ["/:/host"]},
    ],
)
def test_caller_cannot_choose_anything_else(api, body):
    request = {"run_id": "r", "project_dir": "app", "network": "none"} | body
    reply = api.post("/sandboxes", json=request, headers={"Authorization": "Bearer s3cret"})
    assert reply.status_code == 422


@pytest.mark.parametrize("token", ["", "   "])
def test_refuses_to_start_without_a_token(monkeypatch, token):
    monkeypatch.setenv("RUNNER_TOKEN", token)
    monkeypatch.setenv("DOCS_MEDIC_INSTANCE", "unit")
    with pytest.raises(SystemExit):
        Settings.from_env()


def test_json_bodies_are_capped_before_parsing(api):
    headers = {"Authorization": "Bearer s3cret", "Content-Type": "application/json"}
    large = b'{"run_id": "' + b"a" * 300_000 + b'"}'
    assert api.post("/sandboxes", headers=headers, content=large).status_code == 413
    pieces = (b"a" * 100_000 for _ in range(4))
    assert api.post("/sandboxes", headers=headers, content=pieces).status_code == 413


def test_one_archive_is_held_at_a_time(monkeypatch):
    sandboxes = Sandboxes(None, Settings(token="s3cret", instance="unit"))
    monkeypatch.setattr(sandboxes, "find", lambda sandbox_id: None)
    inside, most = 0, 0

    def unpack(*args):
        nonlocal inside, most
        inside += 1
        most = max(most, inside)
        time.sleep(0.05)
        inside -= 1

    monkeypatch.setattr(workspace, "upload", unpack)

    async def upload_three() -> list[int]:
        transport = httpx.ASGITransport(app=create_app(sandboxes))
        headers = {"Authorization": "Bearer s3cret"}
        async with httpx.AsyncClient(transport=transport, base_url="http://runner") as client:
            replies = await asyncio.gather(
                *(
                    client.put(f"/sandboxes/{n}/workspace", headers=headers, content=b"x")
                    for n in range(3)
                )
            )
        return [reply.status_code for reply in replies]

    assert asyncio.run(upload_three()) == [204, 204, 204]
    assert most == 1


def test_one_stuck_removal_does_not_stop_the_reaper(monkeypatch):
    sandboxes = Sandboxes(None, Settings(token="s3cret", instance="unit"))
    stuck = [SimpleNamespace(labels={SANDBOX: name, CREATED: "0"}) for name in ("one", "two")]
    monkeypatch.setattr(sandboxes, "containers", lambda: stuck)
    sandboxes.client = SimpleNamespace(networks=SimpleNamespace(list=lambda filters: []))
    tried = []

    def remove(sandbox_id):
        tried.append(sandbox_id)
        raise APIError("cannot remove")

    monkeypatch.setattr(sandboxes, "_remove", remove)
    sandboxes.reap(everything=True)
    assert sorted(tried) == ["one", "two"]


def test_capture_keeps_both_ends_in_bounded_memory():
    capture = Capture(head=4, tail=4)
    for chunk in (b"ab", b"cdefgh", b"x" * 1000, b"yz"):
        capture.add(chunk)
    assert capture.total == 1010 and capture.truncated
    assert len(capture.head) == len(capture.tail) == 4
    assert capture.text() == "abcd\n[... 1002 bytes omitted ...]\nxxyz"
