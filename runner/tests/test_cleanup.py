"""Nothing is left behind, and nothing that is not ours is touched."""

import time

import docker
import pytest
from conftest import make_tar, running_runner, wait_for

pytestmark = pytest.mark.docker


def ours(client, instance: str) -> tuple[list, list]:
    labels = {"label": f"docs-medic.instance={instance}"}
    return (
        client.containers.list(all=True, filters=labels, ignore_removed=True),
        client.networks.list(filters=labels),
    )


def test_restart_after_a_crash_removes_only_its_own_orphans(client):
    with running_runner(client) as runner:
        first, second = runner.create("registry"), runner.create("none")
        other = {"docs-medic.instance": runner.instance + "-other", "docs-medic.sandbox": "sbx-x"}
        bystander = client.containers.run(
            "docs-medic-sandbox:local",
            ["sleep", "120"],
            detach=True,
            network_mode="none",
            labels=other,
        )
        bystander_net = client.networks.create(
            f"docsmedic-{runner.instance}-bystander", internal=True, labels=other
        )
        try:
            runner.kill()
            containers, networks = ours(client, runner.instance)
            assert {c.name for c in containers} == {first.id, second.id}
            assert [n.name for n in networks] == [first.id]

            runner.start()

            assert ours(client, runner.instance) == ([], [])
            bystander.reload()
            assert bystander.status == "running"
            client.networks.get(bystander_net.id)
            proxy = client.containers.get(f"docsmedic-{runner.instance}-egress")
            assert proxy.status == "running"
        finally:
            bystander.remove(force=True)
            bystander_net.remove()


def test_sandbox_expires_even_if_the_runner_is_gone(client):
    with running_runner(client, egress=False, SANDBOX_MAX_AGE_S="5") as runner:
        sandbox = runner.create()
        runner.kill()
        assert client.containers.get(sandbox.id).status == "running"
        time.sleep(5)

        def gone() -> bool:
            try:
                client.containers.get(sandbox.id)
            except docker.errors.NotFound:
                return True
            return False

        wait_for(gone)


STOP_THE_TIMER = """
import os, signal
for pid in filter(str.isdigit, os.listdir("/proc")):
    with open(f"/proc/{pid}/cmdline", "rb") as cmdline:
        if b"sleep" not in cmdline.read().split(bytes(1)):
            continue
    try:
        os.kill(int(pid), signal.SIGSTOP)
        print("stopped", pid)
    except PermissionError:
        print("refused", pid)
"""


def test_a_step_cannot_stop_the_expiry_timer(client):
    with running_runner(client, egress=False, SANDBOX_MAX_AGE_S="8") as runner:
        sandbox = runner.create()
        sandbox.upload(make_tar({"stop.py": STOP_THE_TIMER}))
        attempt = sandbox.output("python3 stop.py")
        runner.kill()
        # Both the init process and the sleep it runs.
        assert attempt.count("refused") == 2 and "stopped" not in attempt, attempt

        def gone() -> bool:
            try:
                client.containers.get(sandbox.id)
            except docker.errors.NotFound:
                return True
            return False

        wait_for(gone)


@pytest.mark.parametrize(
    ("egress", "env", "status"),
    [(False, {}, 503), (True, {"SANDBOX_IMAGE": "docs-medic-no-such-image:local"}, 500)],
    ids=["no-proxy", "no-image"],
)
def test_failed_create_leaves_nothing(client, egress, env, status):
    with running_runner(client, egress=egress, **env) as runner:
        reply = runner.post("registry")
        assert reply.status_code == status, reply.text
        assert ours(client, runner.instance) == ([], [])
