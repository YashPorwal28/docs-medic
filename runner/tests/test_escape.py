"""Attempts to get out of the sandbox. Each checks that it ran and why it failed."""

import errno
import ipaddress
import uuid
from pathlib import Path

import pytest
from conftest import CANARY, TOKEN, make_tar

pytestmark = pytest.mark.docker

PROBE = (Path(__file__).parent / "probe.py").read_text()


def with_probe(sandbox):
    assert sandbox.upload(make_tar({"probe.py": PROBE})).status_code == 204
    return sandbox


@pytest.fixture(scope="module")
def offline(runner):
    created = with_probe(runner.create("none"))
    yield created
    created.delete()


@pytest.fixture(scope="module")
def online(runner):
    """Two sandboxes that may reach the registries."""
    first = with_probe(runner.create("registry"))
    second = with_probe(runner.create("registry"))
    yield first, second
    first.delete()
    second.delete()


def probe(sandbox, *args: str) -> str:
    result = sandbox.exec("python3 /workspace/app/probe.py " + " ".join(args), timeout_s=30)
    assert result["exit_code"] == 0, result
    answer, uid = result["output"].rstrip().rsplit(" ", 1)
    assert uid == "10001"
    return answer


def own_address(sandbox) -> str:
    return sandbox.output("hostname -i").strip()


def test_container_is_locked_down(client, offline):
    host = client.api.inspect_container(offline.id)["HostConfig"]
    assert host["CapDrop"] == ["ALL"] and not host["CapAdd"] and not host["Privileged"]
    assert host["ReadonlyRootfs"] and host["AutoRemove"] and host["Init"]
    assert not host["Binds"] and not host.get("Mounts") and not host["PortBindings"]
    no_new_privileges, seccomp = host["SecurityOpt"]
    assert no_new_privileges == "no-new-privileges" and seccomp.startswith("seccomp={")
    assert client.api.inspect_container(offline.id)["Config"]["User"] == "10002:10002"
    assert host["NetworkMode"] == "none" and host["IpcMode"] == "private"
    assert (host["Memory"], host["MemorySwap"], host["PidsLimit"]) == (2**30, 2**30, 256)
    assert host["NanoCpus"] == 10**9


def test_process_has_no_privileges(offline):
    status = offline.output("cat /proc/self/status")
    fields = dict(line.split(":\t", 1) for line in status.splitlines() if ":\t" in line)
    assert fields["Uid"].split() == ["10001"] * 4
    for capability_set in ("CapEff", "CapPrm", "CapBnd", "CapAmb"):
        assert int(fields[capability_set], 16) == 0
    assert (fields["NoNewPrivs"], fields["Seccomp"]) == ("1", "2")


@pytest.mark.parametrize(
    "call",
    [
        "mount",
        "umount",
        "unshare-user",
        "unshare-mount",
        "chroot",
        "chown",
        "setuid",
        "setgid",
        "raw-socket",
    ],
)
def test_privileged_syscalls_are_refused_to_the_sandbox_user(offline, call):
    assert probe(offline, "syscall", call) == "EPERM"


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        ("af-alg", "EPERM"),
        ("af-alg-high-bits", "EPERM"),
        # Denied by Docker's default profile, which ours must not loosen.
        ("vsock", "EPERM"),
        ("io_uring", "EPERM"),
        ("clone3", "ENOSYS"),
        # Families either side of the blocked one still work.
        ("unix-socket", "SUCCEEDED"),
        ("inet6-socket", "SUCCEEDED"),
        ("netlink-socket", "SUCCEEDED"),
    ],
)
def test_seccomp_profile(offline, call, expected):
    assert probe(offline, "syscall", call) == expected


@pytest.mark.parametrize("path", ["/var/tmp/x", "/run/lock/x", "/usr/new", "/new"])
def test_root_filesystem_is_read_only(offline, path):
    # The first two are world-writable directories in the image, so only the mount stops this.
    result = offline.exec(f"echo x > {path}")
    assert result["exit_code"] != 0
    assert "Read-only file system" in result["output"]


def test_host_files_are_not_there(offline):
    for path in ("/Users", "/var/run/docker.sock", "/run/docker.sock", "/host_mnt"):
        assert "No such file or directory" in offline.output(f"ls -d {path}")
    assert offline.output("cat /etc/hostname") == "sandbox\n"
    # PID 1 belongs to another user, so a step cannot look through it at all.
    assert "Permission denied" in offline.output("ls /proc/1/root/")
    mounts = offline.output("cat /proc/self/mountinfo")
    assert "/Users/" not in mounts and "docker.sock" not in mounts


def test_environment_holds_no_secrets(offline):
    dumped = offline.output("cat /proc/[0-9]*/environ 2>/dev/null | tr '\\0' '\\n'")
    assert "HOME=/home/medic" in dumped
    assert TOKEN not in dumped and CANARY not in dumped
    assert "RUNNER_TOKEN" not in dumped and "DOCKER" not in dumped


@pytest.mark.parametrize(
    "address", ["169.254.169.254", "1.1.1.1", "10.0.0.1", "172.17.0.1", "192.168.65.254"]
)
def test_offline_sandbox_has_no_route(offline, address):
    assert probe(offline, "connect", address, "80") == "ENETUNREACH"


@pytest.mark.parametrize(
    "address", ["169.254.169.254", "1.1.1.1", "10.0.0.1", "172.17.0.1", "192.168.65.254"]
)
def test_registry_sandbox_has_no_route_either(online, address):
    assert probe(online[0], "connect", address, "80") == "ENETUNREACH"


def test_cannot_reach_the_host_or_the_runner(runner, online):
    sandbox = online[0]
    # The runner really is listening on that port, on the host.
    assert runner.http.get("/healthz").status_code == 200
    port = str(runner.port)
    for host in ("host.docker.internal", "gateway.docker.internal"):
        assert probe(sandbox, "connect", host, port) in ("NO-SUCH-NAME", "ENETUNREACH")
    assert probe(sandbox, "connect", "192.168.65.254", port) == "ENETUNREACH"


def test_the_bridge_has_no_host_address(client, online):
    """An internal network alone still lets containers connect to the Docker host."""
    name = f"docsmedic-control-{uuid.uuid4().hex[:8]}"
    control = client.networks.create(name, internal=True, labels={"docs-medic.test": name})
    try:
        control.reload()
        gateway = control.attrs["IPAM"]["Config"][0]["Gateway"]
        script = (
            "import socket; s = socket.socket(); s.settimeout(3); "
            f"print(s.connect_ex(('{gateway}', 111)))"
        )
        answer = client.containers.run(
            "docs-medic-sandbox:local", ["python3", "-c", script], network=name, remove=True
        )
        assert int(answer) in (0, errno.ECONNREFUSED)  # the host answered
    finally:
        control.remove()

    sandbox = online[0]
    network = client.networks.get(sandbox.id)
    assert network.attrs["Internal"] is True
    config = network.attrs["IPAM"]["Config"][0]
    assert "Gateway" not in config
    taken = {c["IPv4Address"].split("/")[0] for c in network.attrs["Containers"].values()}
    assert len(taken) == 2  # the sandbox and the proxy
    first_hosts = [str(a) for a in list(ipaddress.ip_network(config["Subnet"]).hosts())[:5]]
    for address in set(first_hosts) - taken:
        assert probe(sandbox, "connect", address, "111") in ("EHOSTUNREACH", "TIMEOUT")


def test_ipv6_is_switched_off(online):
    # Not even ::1. Docker alone would leave that one, so this shows our sysctl applied.
    assert online[0].output("cat /proc/net/if_inet6; echo end") == "end\n"


def test_cannot_reach_another_sandbox(online):
    first, second = online
    second.exec("python3 -m http.server 8000", mode="background")
    address = own_address(second)
    assert probe(second, "connect", address, "8000") == "CONNECTED"
    assert probe(first, "connect", address, "8000") == "ENETUNREACH"


def test_outside_names_do_not_resolve(online):
    sandbox = online[0]
    assert sandbox.exec("getent hosts egress")["exit_code"] == 0
    for host in ("example.com", "pypi.org"):
        assert sandbox.exec(f"getent hosts {host}")["exit_code"] == 2


def test_registry_is_reachable_only_through_the_proxy(online):
    sandbox = online[0]
    allowed = "curl -sS -o /dev/null -w '%{http_code}' https://pypi.org/simple/six/"
    assert sandbox.output(allowed) == "200"
    direct = sandbox.exec(f"{allowed} --noproxy '*'")
    assert direct["exit_code"] == 6, direct  # could not resolve host


@pytest.mark.parametrize(
    "url", ["https://example.com/", "https://1.1.1.1/", "https://pypi.org:8443/"]
)
def test_proxy_refuses_other_destinations(online, url):
    result = online[0].exec(f"curl -sS {url}")
    assert result["exit_code"] != 0
    assert "CONNECT tunnel failed, response 403" in result["output"]


def test_proxy_refuses_plain_http(online):
    result = online[0].output("curl -sS -o /dev/null -w '%{http_code}' http://pypi.org/simple/")
    assert result == "405"


def test_proxy_checks_the_tls_server_name(online):
    sandbox = online[0]
    assert probe(sandbox, "tls", "pypi.org", "pypi.org") == "HANDSHAKE"
    assert probe(sandbox, "tls", "pypi.org", "example.com").startswith("CLOSED")
