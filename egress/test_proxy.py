import asyncio
import contextlib
import ssl

import pytest

import proxy

PUBLIC = "151.101.0.223"


def client_hello(server_name: str | None) -> bytes:
    context = ssl.create_default_context()
    context.check_hostname = server_name is not None
    if server_name is None:
        context.verify_mode = ssl.CERT_NONE
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    tls = context.wrap_bio(incoming, outgoing, server_hostname=server_name)
    with pytest.raises(ssl.SSLWantReadError):
        tls.do_handshake()
    return outgoing.read()


def split_into_records(hello: bytes, size: int) -> bytes:
    payload = hello[5:]
    return b"".join(
        hello[:3] + len(part).to_bytes(2) + part
        for part in (payload[i : i + size] for i in range(0, len(payload), size))
    )


@pytest.fixture
def upstream(monkeypatch):
    """A stand-in registry that echoes, plus the addresses the proxy dialled."""
    dialled: list[str] = []
    answers = {"addresses": [PUBLIC]}

    async def run(client):
        async def echo(reader, writer):
            with contextlib.suppress(ConnectionError):
                while data := await reader.read(65536):
                    writer.write(data)
            writer.close()

        server = await asyncio.start_server(echo, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]

        async def resolve(host):
            return answers["addresses"]

        async def open_upstream(address):
            dialled.append(address)
            return await asyncio.open_connection("127.0.0.1", port)

        monkeypatch.setattr(proxy, "resolve", resolve)
        monkeypatch.setattr(proxy, "open_upstream", open_upstream)
        front = await proxy.start("127.0.0.1", 0)
        async with server, front:
            reader, writer = await asyncio.open_connection(*front.sockets[0].getsockname())
            try:
                return await asyncio.wait_for(client(reader, writer), 10)
            finally:
                writer.close()

    return run, dialled, answers


def connect(target: str) -> bytes:
    return f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode()


async def status(reader: asyncio.StreamReader) -> str:
    """The reply's first line, or "" if the proxy just dropped the connection."""
    try:
        return (await reader.read(200)).split(b"\r\n")[0].decode()
    except ConnectionError:
        return ""


def tunnelled(upstream, sent: bytes, step: int | None = None) -> bytes:
    """What comes back after CONNECT pypi.org and then `sent`."""
    run, _, _ = upstream

    async def exchange(reader, writer):
        writer.write(connect("pypi.org:443"))
        assert b" 200 " in await reader.readuntil(b"\r\n\r\n")
        for start in range(0, len(sent), step or len(sent)):
            writer.write(sent[start : start + (step or len(sent))])
            await writer.drain()
            if step:
                await asyncio.sleep(0.001)
        writer.write_eof()
        received = b""
        with contextlib.suppress(ConnectionError):
            while data := await reader.read(65536):
                received += data
        return received

    return asyncio.run(run(exchange))


def test_forwards_a_matching_hello_unchanged_to_the_checked_address(upstream):
    hello = client_hello("pypi.org")
    assert tunnelled(upstream, hello) == hello
    assert upstream[1] == [PUBLIC]


def test_hello_arriving_in_small_pieces_and_several_records(upstream):
    hello = split_into_records(client_hello("pypi.org"), 40)
    assert tunnelled(upstream, hello, step=7) == hello


@pytest.mark.parametrize(
    "sent",
    [
        client_hello("example.com"),
        client_hello(None),
        b"GET / HTTP/1.1\r\nHost: pypi.org\r\n\r\n",
    ],
    ids=["other-name", "no-name", "not-tls"],
)
def test_nothing_reaches_the_server_without_the_right_name(upstream, sent):
    assert tunnelled(upstream, sent) == b""


@pytest.mark.parametrize(
    ("request_line", "expected"),
    [
        (connect("example.com:443"), "403"),
        (connect("pypi.org.evil.example:443"), "403"),
        (connect("151.101.0.223:443"), "403"),
        (connect("[2606:4700::1]:443"), "403"),
        (connect("pypi.org:80"), "403"),
        (connect("pypi.org:22"), "403"),
        (b"GET http://pypi.org/simple/ HTTP/1.1\r\nHost: pypi.org\r\n\r\n", "405"),
    ],
)
def test_refused_requests_never_dial(upstream, request_line, expected):
    run, dialled, _ = upstream

    async def client(reader, writer):
        writer.write(request_line)
        return await status(reader)

    assert expected in asyncio.run(run(client))
    assert dialled == []


@pytest.mark.parametrize(
    "addresses",
    [
        ["10.0.0.5"],
        ["169.254.169.254"],
        ["127.0.0.1"],
        ["100.64.0.1"],
        ["224.0.0.1"],
        [PUBLIC, "192.168.1.1"],
    ],
)
def test_refuses_when_any_answer_is_not_public(upstream, addresses):
    run, dialled, answers = upstream
    answers["addresses"] = addresses

    async def client(reader, writer):
        writer.write(connect("pypi.org:443"))
        return await status(reader)

    assert "403" in asyncio.run(run(client))
    assert dialled == []


def with_extension(hello: bytes, kind: int) -> bytes:
    """Append an empty extension, fixing the three lengths that cover it."""
    message = bytearray(hello[5:])
    offset = 4 + 2 + 32
    for length_size in (1, 2, 1):  # session id, cipher suites, compression methods
        length = int.from_bytes(message[offset : offset + length_size])
        offset += length_size + length
    message[offset : offset + 2] = (int.from_bytes(message[offset : offset + 2]) + 4).to_bytes(2)
    message += kind.to_bytes(2) + (0).to_bytes(2)
    message[1:4] = (len(message) - 4).to_bytes(3)
    return hello[:3] + len(message).to_bytes(2) + message


def test_refuses_encrypted_client_hello(upstream):
    hello = client_hello("pypi.org")
    assert tunnelled(upstream, with_extension(hello, 0x1234)) == with_extension(hello, 0x1234)
    assert tunnelled(upstream, with_extension(hello, 0xFE0D)) == b""


def test_one_client_cannot_take_every_slot(upstream, monkeypatch):
    monkeypatch.setattr(proxy, "MAX_PER_CLIENT", 2, raising=False)
    run, _, _ = upstream

    async def client(reader, writer):
        address = writer.get_extra_info("peername")
        held = [writer]
        try:
            replies = []
            for _ in range(3):
                reader_n, writer_n = (reader, writer)
                if replies:
                    reader_n, writer_n = await asyncio.open_connection(*address)
                    held.append(writer_n)
                writer_n.write(connect("pypi.org:443"))
                replies.append(await status(reader_n))
            held.pop().close()
            held.pop().close()
            await asyncio.sleep(0.05)
            again_reader, again = await asyncio.open_connection(*address)
            held.append(again)
            again.write(connect("pypi.org:443"))
            replies.append(await status(again_reader))
            return replies
        finally:
            for other in held:
                other.close()

    first, second, third, after_closing = asyncio.run(run(client))
    assert "200" in first and "200" in second and "200" in after_closing
    assert third == ""


def test_idle_tunnel_is_closed_but_a_busy_one_is_not(upstream, monkeypatch):
    monkeypatch.setattr(proxy, "IDLE_SECONDS", 0.3, raising=False)
    run, _, _ = upstream

    async def client(reader, writer):
        writer.write(connect("pypi.org:443"))
        await reader.readuntil(b"\r\n\r\n")
        hello = client_hello("pypi.org")
        writer.write(hello)
        await reader.readexactly(len(hello))
        for _ in range(6):  # longer in total than the idle limit
            await asyncio.sleep(0.1)
            writer.write(b"ping")
            assert await reader.readexactly(4) == b"ping"
        return await asyncio.wait_for(reader.read(), 3)

    assert asyncio.run(run(client)) == b""


def test_byte_cap_cuts_the_tunnel(upstream, monkeypatch):
    monkeypatch.setattr(proxy, "MAX_BYTES", 2000)
    sent = client_hello("pypi.org") + b"x" * 100_000
    assert len(tunnelled(upstream, sent)) < 2000
