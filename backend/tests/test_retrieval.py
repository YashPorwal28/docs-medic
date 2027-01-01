from docs_medic.retrieval import CHUNK_LINES, chunk_files


def test_chunks_carry_line_ranges() -> None:
    markdown = "# A\ntext\n\n## B\n```sh\n# not a heading\n```\n"
    chunks = chunk_files({"README.md": markdown.encode()})
    assert [(c.start_line, c.end_line) for c in chunks] == [(1, 3), (4, 7)]


def test_long_code_is_split_and_junk_is_left_out() -> None:
    files = {
        "app.py": ("x = 1\n" * 150).encode(),
        "package-lock.json": b"{}",
        "logo.png": b"\x89PNG\x00",
    }
    chunks = chunk_files(files)
    assert {c.path for c in chunks} == {"app.py"}
    assert [c.start_line for c in chunks] == [1, 1 + CHUNK_LINES, 1 + 2 * CHUNK_LINES]
    assert chunks[-1].end_line == 150
