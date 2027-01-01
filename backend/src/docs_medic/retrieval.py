"""Find the parts of a repository that bear on a failure: full text, plus vectors if available."""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

from docs_medic.db import Pool
from docs_medic.fetch import Snapshot

Embed = Callable[[list[str]], Awaitable[list[list[float]]]]

CHUNK_LINES = 60
MAX_CHUNK_CHARS = 4_000
MAX_FILE_BYTES = 200_000
MAX_CHUNKS = 2_000
_MARKUP = {".md", ".mdx", ".rst", ".adoc"}
_SKIPPED_NAMES = re.compile(r"(\.lock|-lock\.json|-lock\.yaml|\.min\.js|\.map|\.svg)$")
_RRF = 60
_CANDIDATES = 20


@dataclass(frozen=True)
class Chunk:
    path: str
    start_line: int
    end_line: int
    content: str


def chunk_files(files: Snapshot) -> list[Chunk]:
    """Documentation first, so that it survives the chunk limit."""
    chunks: list[Chunk] = []
    ordered = sorted(files, key=lambda p: (PurePosixPath(p).suffix.lower() not in _MARKUP, p))
    for path in ordered:
        content = files[path]
        if len(content) > MAX_FILE_BYTES or b"\x00" in content or _SKIPPED_NAMES.search(path):
            continue
        try:
            lines = content.decode().splitlines()
        except UnicodeDecodeError:
            continue
        chunks += _chunk(path, lines)
    return chunks[:MAX_CHUNKS]


def _chunk(path: str, lines: list[str]) -> list[Chunk]:
    markup = PurePosixPath(path).suffix.lower() in _MARKUP
    starts = [0]
    fenced = False
    for i, line in enumerate(lines):
        length = i - starts[-1]
        if line.startswith("```"):
            fenced = not fenced
        heading = markup and not fenced and re.match(r"#{1,6} ", line)
        # In code, prefer to cut before a top-level line that follows a blank one.
        boundary = (
            not markup
            and length >= CHUNK_LINES // 2
            and re.match(r"\S", line)
            and not lines[i - 1].strip()
        )
        if length and (heading or boundary or length >= CHUNK_LINES):
            starts.append(i)
    chunks = []
    for start, end in zip(starts, [*starts[1:], len(lines)], strict=True):
        text = "\n".join(lines[start:end])[:MAX_CHUNK_CHARS]
        if text.strip():
            chunks.append(Chunk(path, start + 1, end, text))
    return chunks


async def index_snapshot(
    pool: Pool, snapshot_id: str, files: Snapshot, embed: Embed | None = None
) -> None:
    async with pool.connection() as conn:
        cursor = await conn.execute(
            "SELECT count(*) AS chunks, count(embedding) AS embedded FROM chunks"
            " WHERE snapshot_id = %s",
            [snapshot_id],
        )
        row = await cursor.fetchone()
    assert row
    # A snapshot indexed without vectors, after an embedding failure, gets them next time.
    if row["chunks"] and (embed is None or row["embedded"]):
        return
    chunks = chunk_files(files)
    vectors = await embed([f"{c.path}\n{c.content}" for c in chunks]) if embed and chunks else None
    rows = [
        (snapshot_id, c.path, c.start_line, c.end_line, c.content,
         str(vectors[i]) if vectors else None)
        for i, c in enumerate(chunks)
    ]  # fmt: skip
    async with pool.connection() as conn, conn.transaction(), conn.cursor() as cursor:
        await cursor.executemany(
            "INSERT INTO chunks (snapshot_id, path, start_line, end_line, content, embedding)"
            " VALUES (%s, %s, %s, %s, %s, %s::vector)"
            " ON CONFLICT (snapshot_id, path, start_line)"
            " DO UPDATE SET embedding = coalesce(excluded.embedding, chunks.embedding)",
            rows,
        )


async def search(
    pool: Pool,
    snapshot_id: str,
    query: str,
    *,
    k: int = 5,
    max_chars: int = 6_000,
    vector: list[float] | None = None,
) -> list[Chunk]:
    """Full text, merged with nearest neighbours when the query's embedding is given."""
    words = list(dict.fromkeys(re.findall(r"[^\W_]{2,}", query.lower())))[:40]
    rankings = []
    columns = "path, start_line, end_line, content"
    async with pool.connection() as conn:
        if words:
            cursor = await conn.execute(
                f"SELECT {columns} FROM chunks, to_tsquery('simple', %s) AS q"
                " WHERE snapshot_id = %s AND tsv @@ q"
                " ORDER BY ts_rank_cd(tsv, q, 1) DESC, path, start_line LIMIT %s",
                [" | ".join(words), snapshot_id, _CANDIDATES],
            )
            rankings.append(await cursor.fetchall())
        if vector:
            # The size filter skips vectors left by a different embedding model.
            cursor = await conn.execute(
                f"SELECT {columns} FROM chunks WHERE snapshot_id = %s"
                " AND vector_dims(embedding) = %s ORDER BY embedding <=> %s::vector LIMIT %s",
                [snapshot_id, len(vector), str(vector), _CANDIDATES],
            )
            rankings.append(await cursor.fetchall())

    scores: dict[Chunk, float] = {}
    for ranking in rankings:
        for rank, row in enumerate(ranking):
            chunk = Chunk(**row)
            scores[chunk] = scores.get(chunk, 0) + 1 / (_RRF + rank)

    found: list[Chunk] = []
    used = 0
    for chunk in sorted(scores, key=lambda c: -scores[c])[:k]:
        if used + len(chunk.content) > max_chars:
            continue
        used += len(chunk.content)
        found.append(chunk)
    return found
