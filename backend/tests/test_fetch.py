import gzip
import io
import tarfile
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from docs_medic import fetch
from docs_medic.fetch import FetchError, fetch_github, from_tar, load_fixture, to_tar, unpack

SHA = "a" * 40


def archive(
    *members: tuple[str, bytes], extra: Callable[[tarfile.TarFile], None] | None = None
) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, content in members:
            member = tarfile.TarInfo(f"o-r-abc/{name}")
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
        if extra:
            extra(tar)
    return buffer.getvalue()


def link(kind: bytes, target: str) -> Callable[[tarfile.TarFile], None]:
    def add(tar: tarfile.TarFile) -> None:
        member = tarfile.TarInfo("o-r-abc/link")
        member.type = kind
        member.linkname = target
        tar.addfile(member)

    return add


def github(
    body: bytes, location: str = "https://codeload.github.com/o/r/legacy.tar.gz/x"
) -> httpx.AsyncClient:
    def handle(request: httpx.Request) -> httpx.Response:
        if "/commits/" in request.url.path:
            return httpx.Response(200, text=SHA)
        if request.url.host == "api.github.com":
            return httpx.Response(302, headers={"location": location})
        return httpx.Response(200, stream=httpx.ByteStream(body))

    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


async def test_fetches_a_pinned_commit() -> None:
    body = archive(("README.md", b"hi"), (".gitmodules", b""))
    async with github(body) as client:
        got = await fetch_github("https://github.com/o/r.git/", "main", client=client)
    assert (got.commit_sha, got.repo, got.files["README.md"]) == (SHA, "o/r", b"hi")
    assert got.notes == ["repository has submodules; they are not fetched"]


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/o/r",
        "https://github.com.evil.test/o/r",
        "https://user@github.com/o/r",
        "https://github.com:444/o/r",
        "https://github.com/o",
        "https://github.com/o/..",
        "https://github.com/o/r?x=1",
        "git@github.com:o/r",
    ],
)
async def test_only_plain_github_urls(url: str) -> None:
    with pytest.raises(FetchError):
        await fetch_github(url)


@pytest.mark.parametrize("ref", ["../../x", "-x", "a b", "a?b"])
async def test_ref_is_validated(ref: str) -> None:
    with pytest.raises(FetchError, match="invalid ref"):
        await fetch_github("https://github.com/o/r", ref)


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.test/x.tar.gz",
        "http://codeload.github.com/x",
        "https://codeload.github.com@evil.test/x",
    ],
)
async def test_redirect_must_stay_on_codeload(location: str) -> None:
    async with github(b"", location) as client:
        with pytest.raises(FetchError, match="redirect"):
            await fetch_github("https://github.com/o/r", client=client)


async def test_download_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "MAX_ARCHIVE_BYTES", 100)
    async with github(b"x" * 200) as client:
        with pytest.raises(FetchError, match="larger than"):
            await fetch_github("https://github.com/o/r", client=client)


def test_decompression_bomb_is_stopped() -> None:
    bomb = gzip.compress(b"\0" * (fetch.MAX_TAR_BYTES + 1), compresslevel=1)
    with pytest.raises(FetchError, match="25 MB"):
        unpack(bomb)


@pytest.mark.parametrize("name", ["../escape", "a/../../escape"])
def test_traversal_is_rejected(name: str) -> None:
    with pytest.raises(FetchError, match="unsafe path"):
        unpack(archive((name, b"x")))


def test_absolute_member_is_rejected() -> None:
    def add(tar: tarfile.TarFile) -> None:
        tar.addfile(tarfile.TarInfo("/etc/passwd"))

    with pytest.raises(FetchError, match="unsafe path"):
        unpack(archive(extra=add))


@pytest.mark.parametrize("kind", [tarfile.LNKTYPE, tarfile.CHRTYPE, tarfile.FIFOTYPE])
def test_hard_links_and_devices_are_rejected(kind: bytes) -> None:
    with pytest.raises(FetchError, match="unsupported"):
        unpack(archive(extra=link(kind, "/etc/passwd")))


def test_symlinks_are_skipped_and_lfs_is_noted() -> None:
    pointer = b"version https://git-lfs.github.com/spec/v1\noid sha256:0\n"
    files, notes = unpack(archive(("big.bin", pointer), extra=link(tarfile.SYMTYPE, "/etc/passwd")))
    assert list(files) == ["big.bin"]
    assert notes == [
        "Git LFS pointer, real content not fetched: big.bin",
        "symlink skipped: link",
    ]


def test_file_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "MAX_FILES", 2)
    with pytest.raises(FetchError, match="more than 2 files"):
        unpack(archive(("a", b""), ("b", b""), ("c", b"")))
    monkeypatch.setattr(fetch, "MAX_FILE_BYTES", 3)
    with pytest.raises(FetchError, match="file larger"):
        unpack(archive(("a", b"four")))


def test_snapshot_round_trip_keeps_scripts_executable() -> None:
    files = {"run.sh": b"#!/bin/sh\n", "a/b.txt": b"x"}
    data = to_tar(files)
    assert from_tar(data) == files
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        assert tar.getmember("run.sh").mode == 0o755
        assert tar.getmember("a/b.txt").mode == 0o644


def make_benchmark(root: Path, old: str = "pip install x") -> Path:
    project = root / "projects/dev/demo"
    project.mkdir(parents=True)
    (project / "project.yaml").write_text(
        "name: demo\nlanguage: python\nblurb: A demo.\ngoal: secret\n"
    )
    (project / "README.md").write_text("pip install x\n")
    cases = root / "cases/dev"
    cases.mkdir(parents=True)
    (cases / "demo-01.yaml").write_text(
        "id: demo-01\nproject: demo\ntitle: Demo\nguide: README.md\n"
        f"edits: [{{file: README.md, old: '{old}', new: 'pip install y'}}]\n"
        "truth: {symptom: secret}\n"
    )
    return root


def test_fixture_applies_edits_and_hides_ground_truth(tmp_path: Path) -> None:
    fixture = load_fixture(make_benchmark(tmp_path), "demo-01")
    assert fixture.files == {"README.md": b"pip install y\n"}
    assert "secret" not in repr(fixture)


def test_fixture_edit_must_match(tmp_path: Path) -> None:
    with pytest.raises(FetchError, match="exactly once"):
        load_fixture(make_benchmark(tmp_path, old="absent"), "demo-01")
    with pytest.raises(FetchError, match="invalid"):
        load_fixture(tmp_path, "../x")


async def test_a_renamed_repository_is_explained() -> None:
    moved = httpx.MockTransport(lambda request: httpx.Response(301))
    async with httpx.AsyncClient(transport=moved) as client:
        with pytest.raises(FetchError, match="renamed"):
            await fetch_github("https://github.com/o/r", client=client)


def test_a_file_name_that_is_not_utf8_is_skipped() -> None:
    files, notes = unpack(archive(("caf\udce9", b"x"), ("README.md", b"hi")))
    assert list(files) == ["README.md"]
    assert notes and "UTF-8" in notes[0]
