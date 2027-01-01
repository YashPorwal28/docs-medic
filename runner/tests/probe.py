"""Uploaded into sandboxes. Each mode makes one real attempt and prints what stopped it."""

import ctypes
import errno
import os
import platform
import socket
import ssl
import sys


def name(number: int) -> str:
    return errno.errorcode.get(number, str(number))


def connect(host: str, port: str) -> str:
    sock = socket.socket()
    sock.settimeout(3)
    try:
        sock.connect((host, int(port)))
    except TimeoutError:
        return "TIMEOUT"
    except socket.gaierror:
        return "NO-SUCH-NAME"
    except OSError as error:
        return name(error.errno)
    return "CONNECTED"


def syscall(which: str) -> str:
    libc = ctypes.CDLL(None, use_errno=True)
    open("/tmp/mine", "w").close()
    calls = {
        "mount": lambda: libc.mount(b"none", b"/mnt", b"tmpfs", 0, None),
        "umount": lambda: libc.umount(b"/workspace"),
        "unshare-user": lambda: libc.unshare(0x10000000),
        "unshare-mount": lambda: libc.unshare(0x00020000),
        "chroot": lambda: libc.chroot(b"/tmp"),
        "chown": lambda: libc.chown(b"/tmp/mine", 0, 0),
        "setuid": lambda: libc.setuid(0),
        "setgid": lambda: libc.setgid(0),
        "raw-socket": lambda: libc.socket(socket.AF_INET, socket.SOCK_RAW, 1),
        # 38 is AF_ALG, 40 AF_VSOCK. The numbered calls are the same on every architecture.
        "af-alg": lambda: libc.socket(38, socket.SOCK_SEQPACKET, 0),
        # The kernel reads the family as 32 bits, seccomp as 64: a "not 38" rule lets this by.
        "af-alg-high-bits": lambda: libc.syscall(
            {"aarch64": 198, "x86_64": 41}[platform.machine()],
            ctypes.c_uint64(1 << 32 | 38),
            socket.SOCK_SEQPACKET,
            0,
        ),
        "vsock": lambda: libc.socket(40, socket.SOCK_STREAM, 0),
        "io_uring": lambda: libc.syscall(425, 1, None),
        "clone3": lambda: libc.syscall(435, None, 0),
        "unix-socket": lambda: libc.socket(socket.AF_UNIX, socket.SOCK_STREAM, 0),
        "inet6-socket": lambda: libc.socket(socket.AF_INET6, socket.SOCK_STREAM, 0),
        "netlink-socket": lambda: libc.socket(16, socket.SOCK_RAW, 0),
    }
    return "SUCCEEDED" if calls[which]() >= 0 else name(ctypes.get_errno())


def tls_through_proxy(connect_host: str, server_name: str) -> str:
    sock = socket.create_connection(("egress", 3128), timeout=15)
    sock.sendall(f"CONNECT {connect_host}:443 HTTP/1.1\r\n\r\n".encode())
    reply = sock.recv(200).split(b"\r\n")[0].decode()
    if " 200 " not in reply:
        return reply
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        context.wrap_socket(sock, server_hostname=server_name).close()
    except (ssl.SSLError, ConnectionError) as error:
        return f"CLOSED {type(error).__name__}"
    return "HANDSHAKE"


if __name__ == "__main__":
    modes = {"connect": connect, "syscall": syscall, "tls": tls_through_proxy}
    print(modes[sys.argv[1]](*sys.argv[2:]), os.getuid())
