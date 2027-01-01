import pytest

from docs_medic.shell import segments


@pytest.mark.parametrize(
    ("command", "parts"),
    [
        ("cat <<EOF && npm test\nbody || x\nEOF", ["cat <<EOF", "npm test"]),
        ("{\ncat <<EOF > f\na; b\nEOF\nmake || true\n}", ["{", "cat <<EOF > f", "make", "true\n}"]),
        ('grep x <<< "$y" || true', ['grep x <<< "$y"', "true"]),
        ('echo "<<" && make', ['echo "<<"', "make"]),
        ("echo $((1<<n)) && make", ["echo $((1<<n))", "make"]),
        ("cat <<A <<B; make\n1\nA\n2\nB", ["cat <<A <<B", "make"]),
        ("cat <<-EOF; make\n\tx\n\tEOF", ["cat <<-EOF", "make"]),
        ("echo \\' && make", ["echo \\'", "make"]),
        ("echo a\\;b; make", ["echo a\\;b", "make"]),
        ('echo "a\\"; b" && make', ['echo "a\\"; b"', "make"]),
        ('echo "$(echo ")" && x)" && make', ['echo "$(echo ")" && x)"', "make"]),
        ("v=`a; b` && make", ["v=`a; b`", "make"]),
    ],
)
def test_segments(command: str, parts: list[str]) -> None:
    got = segments(command)
    assert [p.removesuffix("\n}") for p in got if p != "}"] == [
        p.removesuffix("\n}") for p in parts
    ]
