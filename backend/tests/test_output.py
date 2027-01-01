import time

import pytest

from docs_medic.expectations import matches
from docs_medic.logs import compress, quote_in


@pytest.mark.parametrize(
    ("expected", "output"),
    [
        ("Python 3.12", "Python 3.12.4"),
        ("v20", "v20.11.1"),
        ("Python 3.12 ready", "Python 3.12.4 ready"),
        ("groceries 86.40", "  groceries       86.40\ntransport 31.00\n"),
        ("Ready\nDone", "starting\nReady\nmore\nDone.\n"),
        ('{"id": 1, "name": "a"}', 'HTTP/1.1 201\n{"name":"a","id":1}\n'),
        ('{"at": "2026-01-01T10:00:00Z"}', '{"at":"2026-12-31T23:59:59Z"}'),
        ("tool 2.4.0 in /home/me/app", "tool 2.4.7 in /workspace/app"),
        ("Server ... listening", "Server (pid 7) listening"),
        ("built in 0.31s\n...\nok", "built in 12.5s\nstuff\nok"),
    ],
)
def test_expected_output_is_found(expected: str, output: str) -> None:
    assert matches(expected, output)


@pytest.mark.parametrize(
    ("expected", "output"),
    [
        ("1 passed", "11 passed"),
        ('{"id": 1}', '{"id":2}'),
        ("Python 3.12.1", "Python 3.10.1"),
        ("first\nsecond", "second\nfirst"),
        ("http://localhost:8000/a/b", "http://localhost:9000/a/b"),
        ("ok", ""),
        ("GET /api/users 200", "GET /wrong/route 200"),
        ("OK", "NOT OK"),
        ("total 1", "total 1.5"),
        ("Python 3.1", "Python 3.12.4"),
        ("v2", "v20.1"),
        ("5", "-5"),
    ],
)
def test_wrong_output_is_not_accepted(expected: str, output: str) -> None:
    assert not matches(expected, output)


def test_compression_keeps_errors_and_both_ends() -> None:
    noisy = [f"step {i} compiling module number {i}" for i in range(2000)]
    noisy[900] = "ModuleNotFoundError: No module named 'flask'"
    result = compress("\n".join(["$ start", *noisy, "the end"]), max_tokens=300)
    assert "ModuleNotFoundError: No module named 'flask'" in result.text
    assert result.text.startswith("$ start")
    assert result.text.endswith("the end")
    assert len(result.text) < 300 * 4 + 200
    assert result.omitted_lines > 1900
    assert "lines omitted" in result.text


def test_compression_strips_noise_and_repeats() -> None:
    output = "\x1b[31mError: bad\x1b[0m\nCollecting flask\n10%\rdone\n" + "waiting\n" * 4
    result = compress(output)
    assert result.text == "Error: bad\ndone\nwaiting\n[previous line repeated 3 more times]"
    assert result.noise_lines == 1


def test_quotes_must_really_occur() -> None:
    output = "Traceback:\n  ModuleNotFoundError:   No module named 'x'\n"
    assert quote_in(output, "ModuleNotFoundError: No module named 'x'")
    assert not quote_in(output, "No module named 'y'")
    assert not quote_in(output, "No")


@pytest.mark.parametrize(
    ("expected", "output"),
    [
        ("Created user <id>", "Created user 42"),
        ("token <your-token> saved", "token abc saved"),
        ("id: 550e8400-e29b-41d4-a716-446655440000", "id: 123e4567-e89b-12d3-a456-426614174000"),
    ],
)
def test_placeholders_and_generated_ids_may_differ(expected: str, output: str) -> None:
    assert matches(expected, output)


@pytest.mark.parametrize(
    ("error", "max_tokens"), [("npm ERR! code ERESOLVE", 500), ("Segmentation fault", 200)]
)
def test_an_error_outlasts_a_crowd_of_warnings(error: str, max_tokens: int) -> None:
    before = [f"warning: deprecated {i}" for i in range(500)]
    after = [f"warning: unused {i}" for i in range(500)]
    assert error in compress("\n".join([*before, error, *after]), max_tokens).text


def test_a_different_checksum_is_not_accepted() -> None:
    expected = "checksum d41d8cd98f00b204e9800998ecf8427e"
    assert not matches(expected, "checksum 0cc175b9c0f1b6a831c399e269772661")


@pytest.mark.parametrize("wildcard", ["<id> ", "... a "])
def test_many_wildcards_do_not_stall(wildcard: str) -> None:
    assert not matches(wildcard * 40 + "zz", "a " * 2000)


@pytest.mark.parametrize("unit", [" ", "a", "-", "[\n", "{", "a.1 "])
def test_huge_output_lines_do_not_stall(unit: str) -> None:
    output = unit * (500_000 // len(unit)) + "x"
    compress(output)
    assert not matches("all <id> done", output)


def test_long_broken_json_output_is_given_up_on() -> None:
    # Without a limit each of these lines is parsed to the end again, for several seconds.
    output = "[\n" * 900 + "1,\n" * 30_000
    started = time.monotonic()
    assert not matches('{"a": 1}', output)
    assert not matches('{"a": 1}', "[\n" * 24_000 + "1,\n" * 16_000)
    assert time.monotonic() - started < 2
