"""CONNECT-only proxy that lets sandboxes reach the package registries and nothing else."""

import asyncio
import ipaddress
import logging
import socket
from collections import Counter

ALLOWED_HOSTS = frozenset({"pypi.org", "files.pythonhosted.org", "registry.npmjs.org"})
PORT = 3128
MAX_CONNECTIONS = 128
MAX_PER_CLIENT = 32  # one sandbox cannot take every connection
MAX_BYTES = 512 * 1024 * 1024  # per connection, both directions together
MAX_SECONDS = 300
IDLE_SECONDS = 60  # without a byte in either direction
ENCRYPTED_CLIENT_HELLO = 0xFE0D  # would hide a second, different server name
HANDSHAKE_SECONDS = 10
MAX_HELLO = 32 * 1024

log = logging.getLogger("egress")


class Refused(Exception):
    def __init__(self, reason: str, status: str = "403 Forbidden") -> None:
        super().__init__(reason)
        self.status = status


async def resolve(host: str) -> list[str]:
    found = await asyncio.get_running_loop().getaddrinfo(
        host, 443, family=socket.AF_INET, type=socket.SOCK_STREAM
    )
    return [str(info[4][0]) for info in found]


async def open_upstream(address: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.open_connection(address, 443)


def parse_target(head: bytes) -> str:
    """Return the allowlisted host named by a CONNECT request."""
    words = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")
    if len(words) != 3 or words[0] != "CONNECT":
        raise Refused(f"not a CONNECT request: {words[0][:20]!r}", "405 Method Not Allowed")
    host, _, port = words[1].rpartition(":")
    if port != "443":
        raise Refused(f"port is not 443: {words[1][:80]!r}")
    # An exact name match, so IP literals and look-alike names never pass.
    if host.lower() not in ALLOWED_HOSTS:
        raise Refused(f"host not allowed: {host[:80]!r}")
    return host.lower()


async def checked_address(host: str) -> str:
    addresses = await resolve(host)
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not ip.is_global or ip.is_multicast:
            raise Refused(f"{host} resolves to non-public {address}")
    if not addresses:
        raise Refused(f"{host} does not resolve", "502 Bad Gateway")
    return addresses[0]


def server_name(hello: bytes) -> str:
    """The SNI host name in a ClientHello handshake message (RFC 8446 4.1.2)."""
    offset = 4 + 2 + 32  # message header, version, random

    def take(length_size: int) -> bytes:
        nonlocal offset
        start = offset + length_size
        end = start + int.from_bytes(hello[offset:start])
        if end > len(hello):
            raise Refused("malformed ClientHello")
        offset = end
        return hello[start:end]

    take(1)  # session id
    take(2)  # cipher suites
    take(1)  # compression methods
    extensions = take(2)
    names = []
    while extensions:
        kind = int.from_bytes(extensions[:2])
        size = int.from_bytes(extensions[2:4])
        body, extensions = extensions[4 : 4 + size], extensions[4 + size :]
        if len(body) != size:
            raise Refused("malformed ClientHello")
        if kind == ENCRYPTED_CLIENT_HELLO:
            raise Refused("encrypted ClientHello")
        if kind == 0:
            names.append(body)
    if len(names) != 1:
        raise Refused("ClientHello needs exactly one server name extension")
    # list length (2), name type (1, 0 = host_name), name length (2), name
    body = names[0]
    name = body[5:]
    if (
        len(body) < 5
        or int.from_bytes(body[:2]) != len(body) - 2
        or body[2] != 0
        or int.from_bytes(body[3:5]) != len(name)
    ):
        raise Refused("malformed server name")
    return name.decode("latin-1").lower()


async def read_client_hello(reader: asyncio.StreamReader) -> tuple[bytes, bytes]:
    """Read TLS records until the ClientHello is complete.

    Returns the raw records, to be forwarded unchanged, and the handshake message.
    """
    raw = message = b""
    while len(message) < 4 or len(message) < 4 + int.from_bytes(message[1:4]):
        header = await reader.readexactly(5)
        if header[0] != 22:
            raise Refused("not a TLS handshake")
        record = await reader.readexactly(int.from_bytes(header[3:]))
        raw += header + record
        message += record
        if not record or len(raw) > MAX_HELLO:
            raise Refused("ClientHello is empty or too large")
    if message[0] != 1:
        raise Refused("first handshake message is not a ClientHello")
    return raw, message[: 4 + int.from_bytes(message[1:4])]


async def tunnel(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    server_reader: asyncio.StreamReader,
    server_writer: asyncio.StreamWriter,
) -> None:
    total = 0
    loop = asyncio.get_running_loop()

    async def pump(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
        nonlocal total
        while data := await source.read(65536):
            idle.reschedule(loop.time() + IDLE_SECONDS)
            total += len(data)
            if total > MAX_BYTES:
                raise Refused("byte limit reached")
            sink.write(data)
            await sink.drain()
        sink.write_eof()

    async with asyncio.timeout(IDLE_SECONDS) as idle:
        pumps = [
            asyncio.create_task(pump(client_reader, server_writer)),
            asyncio.create_task(pump(server_reader, client_writer)),
        ]
        try:
            await asyncio.gather(*pumps)
        finally:
            for task in pumps:
                task.cancel()


async def serve_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    upstream = None
    host = "?"
    replied = False
    try:
        async with asyncio.timeout(HANDSHAKE_SECONDS):
            host = parse_target(await reader.readuntil(b"\r\n\r\n"))
            address = await checked_address(host)
            server_reader, upstream = await open_upstream(address)
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            replied = True
            raw, hello = await read_client_hello(reader)
            name = server_name(hello)
            if name != host:
                raise Refused(f"server name {name[:80]!r} does not match {host}")
        log.info("allow %s via %s", host, address)
        upstream.write(raw)
        async with asyncio.timeout(MAX_SECONDS):
            await tunnel(reader, writer, server_reader, upstream)
    except Refused as refused:
        log.warning("deny %s", refused)
        if not replied:
            writer.write(f"HTTP/1.1 {refused.status}\r\nContent-Length: 0\r\n\r\n".encode())
    except (OSError, EOFError, TimeoutError, asyncio.LimitOverrunError) as error:
        log.info("closed %s: %r", host, error)
    finally:
        if upstream:
            upstream.close()
        writer.close()


async def start(address: str = "0.0.0.0", port: int = PORT) -> asyncio.Server:
    open_by_client: Counter[str] = Counter()

    async def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        client = writer.get_extra_info("peername")[0]
        if open_by_client.total() >= MAX_CONNECTIONS or open_by_client[client] >= MAX_PER_CLIENT:
            log.warning("deny %s: too many connections", client)
            writer.close()
            return
        open_by_client[client] += 1
        try:
            await serve_client(reader, writer)
        finally:
            open_by_client[client] -= 1

    return await asyncio.start_server(accept, address, port, limit=8192)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    async with await start() as server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
