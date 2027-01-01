"""Get a repository or a bundled fixture as an in-memory snapshot. Archives are untrusted."""

import io
import re
import tarfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit

import httpx
import yaml

Snapshot = dict[str, bytes]

MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
# With tar headers this stays under the runner's 32 MiB upload limit.
MAX_UNPACKED_BYTES = 25 * 1024 * 1024
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_FILES = 3000
# Tar headers and padding on top of the file contents.
MAX_TAR_BYTES = MAX_UNPACKED_BYTES + MAX_FILES * 2048

_GITHUB_URL = re.compile(
    r"https://github\.com/(?P<owner>[A-Za-z0-9][A-Za-z0-9-]{0,38})/"
    r"(?P<repo>[A-Za-z0-9._-]{1,100}?)(?:\.git)?(?:/tree/(?P<ref>[^?#]+?))?/?"
)
_REF = re.compile(r"(?!-)(?!.*\.\.)[A-Za-z0-9._/+-]{1,200}")
_ID = re.compile(r"[a-z0-9-]{1,64}")
_LFS_POINTER = b"version https://git-lfs.github.com/spec/"
_LOCAL_JUNK = {"__pycache__", "node_modules", ".venv", ".git", ".DS_Store", ".pytest_cache"}


class FetchError(Exception):
    pass


@dataclass
class Fetched:
    files: Snapshot
    commit_sha: str
    repo: str  # owner/name
    notes: list[str]


@dataclass
class Fixture:
    id: str
    title: str
    project: str
    language: str
    blurb: str
    guide: str
    files: Snapshot


def parse_github_url(url: str) -> tuple[str, str, str | None]:
    found = _GITHUB_URL.fullmatch(url.strip())
    if not found or found["repo"] in (".", ".."):
        raise FetchError("expected https://github.com/<owner>/<repo>, optionally /tree/<ref>")
    return found["owner"], found["repo"], found["ref"]


async def fetch_github(
    url: str, ref: str | None = None, *, client: httpx.AsyncClient | None = None
) -> Fetched:
    owner, repo, url_ref = parse_github_url(url)
    ref = ref or url_ref or "HEAD"
    if not _REF.fullmatch(ref):
        raise FetchError("invalid ref")
    if client is None:
        async with httpx.AsyncClient(timeout=30) as own_client:
            return await _download(own_client, owner, repo, ref)
    return await _download(client, owner, repo, ref)


async def _download(client: httpx.AsyncClient, owner: str, repo: str, ref: str) -> Fetched:
    api = f"https://api.github.com/repos/{owner}/{repo}"
    response = await client.get(
        f"{api}/commits/{quote(ref)}",
        headers={"Accept": "application/vnd.github.sha"},
        follow_redirects=False,
    )
    _require_ok(response)
    sha = response.text.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise FetchError("GitHub did not return a commit id")

    archive_url = f"{api}/tarball/{sha}"
    redirect = await client.get(archive_url, follow_redirects=False)
    if redirect.is_redirect:
        target = urlsplit(redirect.headers.get("location", ""))
        if target.scheme != "https" or target.netloc != "codeload.github.com":
            raise FetchError("refusing a redirect away from codeload.github.com")
        archive_url = target.geturl()

    data = bytearray()
    async with client.stream("GET", archive_url, follow_redirects=False) as archive:
        _require_ok(archive)
        async for chunk in archive.aiter_raw():
            data += chunk
            if len(data) > MAX_ARCHIVE_BYTES:
                raise FetchError("archive is larger than 20 MB")
    files, notes = unpack(bytes(data))
    return Fetched(files, sha, f"{owner}/{repo}", notes)


def _require_ok(response: httpx.Response) -> None:
    if response.status_code == 200:
        return
    if response.status_code in (301, 307, 308):
        raise FetchError("the repository was renamed or moved; use its current URL")
    if response.status_code in (403, 429):
        raise FetchError("GitHub rate limit reached; try again later")
    if response.status_code in (404, 422):
        raise FetchError("repository or ref not found (private repositories are not supported)")
    raise FetchError(f"GitHub returned HTTP {response.status_code}")


def unpack(archive: bytes) -> tuple[Snapshot, list[str]]:
    """Read a GitHub .tar.gz, dropping its single top-level directory."""
    inflate = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        data = inflate.decompress(archive, MAX_TAR_BYTES + 1)
    except zlib.error as error:
        raise FetchError("archive is not gzip data") from error
    if len(data) > MAX_TAR_BYTES:
        raise FetchError("archive unpacks to more than 25 MB")
    if not inflate.eof:
        raise FetchError("archive is cut short")
    return _read_tar(data, strip=1)


def _read_tar(data: bytes, *, strip: int) -> tuple[Snapshot, list[str]]:
    files: Snapshot = {}
    notes: list[str] = []
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
            for member in tar:
                parts = PurePosixPath(member.name).parts
                if member.name.startswith("/") or ".." in parts or "\\" in member.name:
                    raise FetchError(f"unsafe path in archive: {member.name!r}")
                path = "/".join(parts[strip:])
                if member.isdir() or not path:
                    continue
                try:
                    path.encode()
                except UnicodeEncodeError:
                    notes.append(
                        f"file name is not UTF-8, skipped: {path.encode(errors='replace')!r}"
                    )
                    continue
                if member.issym():
                    notes.append(f"symlink skipped: {path}")
                    continue
                if not member.isreg() or member.issparse():
                    raise FetchError(f"unsupported entry in archive: {path}")
                total += member.size
                if member.size > MAX_FILE_BYTES:
                    raise FetchError(f"file larger than 5 MB: {path}")
                if total > MAX_UNPACKED_BYTES:
                    raise FetchError("archive unpacks to more than 25 MB")
                if len(files) >= MAX_FILES:
                    raise FetchError(f"more than {MAX_FILES} files")
                content = tar.extractfile(member)
                assert content is not None
                files[path] = content.read()
                if files[path].startswith(_LFS_POINTER):
                    notes.append(f"Git LFS pointer, real content not fetched: {path}")
    except tarfile.TarError as error:
        raise FetchError("archive is not a readable tar file") from error
    if ".gitmodules" in files:
        notes.append("repository has submodules; they are not fetched")
    return files, notes


def to_tar(files: Snapshot) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path, content in sorted(files.items()):
            member = tarfile.TarInfo(path)
            member.size = len(content)
            # A snapshot has no modes; scripts keep working if the shebang ones are executable.
            member.mode = 0o755 if content.startswith(b"#!") else 0o644
            tar.addfile(member, io.BytesIO(content))
    return buffer.getvalue()


def from_tar(data: bytes) -> Snapshot:
    return _read_tar(data, strip=0)[0]


def load_fixture(benchmark_dir: Path, case_id: str, split: str = "dev") -> Fixture:
    """The project with the case's edits applied. The case's `truth` is never read."""
    if not _ID.fullmatch(case_id):
        raise FetchError("invalid fixture id")
    case_file = benchmark_dir / "cases" / split / f"{case_id}.yaml"
    if not case_file.is_file():
        raise FetchError(f"no such fixture: {case_id}")
    case = yaml.safe_load(case_file.read_text())
    project = case["project"]
    if not _ID.fullmatch(project):
        raise FetchError("invalid project name")
    root = benchmark_dir / "projects" / split / project
    info = yaml.safe_load((root / "project.yaml").read_text())

    files: Snapshot = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if _LOCAL_JUNK.intersection(relative.parts) or path.is_symlink() or not path.is_file():
            continue
        if relative.as_posix() != "project.yaml":
            files[relative.as_posix()] = path.read_bytes()

    for edit in case.get("edits") or []:
        name, old = edit["file"], edit["old"].encode()
        if name not in files or files[name].count(old) != 1:
            raise FetchError(f"{case_id}: edit must match {name} exactly once")
        files[name] = files[name].replace(old, edit["new"].encode())

    return Fixture(
        id=case["id"],
        title=case["title"],
        project=project,
        language=info["language"],
        blurb=info["blurb"],
        guide=case["guide"],
        files=files,
    )


def list_fixtures(benchmark_dir: Path, split: str = "dev") -> list[Fixture]:
    cases = sorted((benchmark_dir / "cases" / split).glob("*.yaml"))
    return [load_fixture(benchmark_dir, case.stem, split) for case in cases]
