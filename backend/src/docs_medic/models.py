from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Category = Literal["docs_bug", "environment", "code_bug", "agent_mistake", "unsure"]
SkipReason = Literal[
    "already_satisfied", "alternative", "optional", "other_platform", "placeholder"
]
RunStatus = Literal[
    "queued",
    "running",
    "awaiting_approval",
    "healthy",
    "diagnosed",
    "approved",
    "rejected",
    "failed",
    "cancelled",
]
TERMINAL: frozenset[str] = frozenset(
    {"healthy", "diagnosed", "approved", "rejected", "failed", "cancelled"}
)


class Step(BaseModel):
    """One thing the guide asks the reader to do. `command` is copied from the guide, never generated."""

    ordinal: int
    kind: Literal["command", "server", "write_file"]
    command: str
    file: str
    line_start: int
    line_end: int
    write_path: str | None = None
    write_content: str | None = None
    expected: str | None = None
    skip: SkipReason | None = None


class Plan(BaseModel):
    guide: str
    steps: list[Step]
    prerequisites: list[str] = []
    network: Literal["none", "registry"] = "none"
    starts_in_project: bool = True
    ignored: list[str] = []  # "README.md:41-44": unmarked blocks that were not read as commands


class ExecResult(BaseModel):
    status: Literal["exited", "running", "timeout", "output_limit", "sandbox_dead"]
    exit_code: int | None
    output: str
    truncated: bool
    duration_ms: int


class StepResult(BaseModel):
    step: Step
    outcome: Literal["passed", "failed", "skipped"]
    reason: str | None = None  # why it failed, in words: "exit code 1", "expected text missing"
    result: ExecResult | None = None


class Evidence(BaseModel):
    source: str  # "output" or a repo path
    quote: str
    line: int | None = None


class Diagnosis(BaseModel):
    category: Category
    summary: str
    explanation: str
    failing_step: int
    root_step: int
    evidence: list[Evidence]
    confidence: Literal["low", "medium", "high"]


class DocEdit(BaseModel):
    file: str
    old_text: str
    new_text: str


class Repair(BaseModel):
    rationale: str
    edits: list[DocEdit]


class GoalCheck(BaseModel):
    command: str = Field(max_length=500)
    contains: str | None = Field(default=None, max_length=500)


class Verification(BaseModel):
    attempt: int
    diff: str
    rationale: str
    verdict: Literal[
        "verified", "still_failing", "goal_not_met", "hides_failure", "rejected_by_policy"
    ]
    problems: list[str] = []
    warnings: list[str] = []  # for the human reviewer, e.g. a package the repo never mentioned


class FixtureSource(BaseModel):
    kind: Literal["fixture"]
    fixture_id: str = Field(pattern=r"^[a-z0-9-]{1,64}$")


class GitHubSource(BaseModel):
    kind: Literal["github"]
    url: str = Field(max_length=300)
    ref: str | None = Field(default=None, max_length=200)


class RunRequest(BaseModel):
    source: FixtureSource | GitHubSource = Field(discriminator="kind")
    guide_path: str | None = Field(default=None, max_length=300)
    goal: GoalCheck | None = None


class RunSummary(BaseModel):
    id: str
    title: str
    source: FixtureSource | GitHubSource
    commit_sha: str | None = None
    status: RunStatus
    provider: Literal["scripted", "openai"]
    cost_usd: float = 0
    created_at: datetime
    finished_at: datetime | None = None


class LlmCall(BaseModel):
    node: str
    model: str
    tier: Literal["cheap", "strong", "embedding"]
    input_tokens: int
    cached_tokens: int = 0
    output_tokens: int
    cost_usd: float
    latency_ms: int
    status: Literal["ok", "invalid", "error"]
    cache_hit: bool = False


class NodeTrace(BaseModel):
    node: str
    started_at: datetime
    duration_ms: int
    status: Literal["ok", "error"]
    calls: list[LlmCall] = []


class RunDetail(RunSummary):
    guide: str | None = None
    guide_text: str | None = None
    goal: GoalCheck | None = None
    goal_output: str | None = (
        None  # set when every step of the first run passed but the goal failed
    )
    plan: Plan | None = None
    attempts: list[list[StepResult]] = []  # [0] is the first run, later entries are verify reruns
    diagnosis: Diagnosis | None = None
    verifications: list[Verification] = []
    trace: list[NodeTrace] = []
    error: str | None = None


class RunEvent(BaseModel):
    seq: int
    type: Literal[
        "status",
        "node",
        "plan",
        "step_started",
        "step_finished",
        "diagnosis",
        "verification",
        "done",
    ]
    at: datetime
    data: dict[str, object]
