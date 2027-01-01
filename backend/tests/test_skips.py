import pytest

from docs_medic.guide import parse_guide
from docs_medic.models import SkipReason
from docs_medic.skips import justified


@pytest.mark.parametrize(
    ("reason", "prose", "command", "expected"),
    [
        ("optional", "You can optionally build the docs:", "make docs", True),
        ("optional", "If you want coverage:", "pytest --cov", True),
        ("optional", "Run the tests:", "pytest", False),
        ("alternative", "Alternatively, use the script:", "./run.sh", True),
        ("alternative", "Or with Docker:", "docker compose up", True),
        ("alternative", "Node 20 or newer is needed. Run the tests:", "npm test", False),
        ("other_platform", "On Windows, activate it with:", ".venv/activate", True),
        ("other_platform", "Install it:", "brew install jq", True),
        ("other_platform", "Run the tests:", "pytest", False),
        ("placeholder", "Set your key:", "export KEY=<your-key>", True),
        ("placeholder", "Replace the name with your own:", "init demo", True),
        ("placeholder", "Run the tests:", "sort < in.txt > out.txt", False),
    ],
)
def test_a_skip_needs_support_in_the_guide(
    reason: SkipReason, prose: str, command: str, expected: bool
) -> None:
    text = f"# App\n\n## Step\n\n{prose}\n\n```sh\n{command}\n```\n"
    step = parse_guide("README.md", text, repo="").steps[0]

    assert justified(reason, step, text) is expected


def test_a_cue_in_another_section_does_not_count() -> None:
    text = (
        "# App\n\n## Extras\n\nThis part is optional.\n\n"
        "## Test\n\nRun:\n\n```sh\npytest\n```\n"
        "<!-- optional -->\n"
    )
    step = parse_guide("README.md", text, repo="").steps[0]

    assert not justified("optional", step, text)
