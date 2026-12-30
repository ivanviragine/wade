"""Project settings and the concrete choices agreed before a delivery run."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Annotated, Literal

from crossby.models.ai import AIToolID
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    FieldSerializationInfo,
    StrictInt,
    ValidationInfo,
    field_serializer,
    field_validator,
    model_validator,
)

from wade.models.activity import Exclusions
from wade.models.config import KnowledgeConfig, Tracker
from wade.models.continuity import PullRequestKey, TaskKey
from wade.models.project import GitHubProjectsConfig
from wade.models.skill import BUILTIN_METHODOLOGY_SKILLS, SkillRef, SkillSource
from wade.models.task import Complexity, Task

Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]
BotName = Annotated[Name, AfterValidator(str.lower)]
GitHubReviewer = Annotated[
    str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*(/[A-Za-z0-9][A-Za-z0-9_.-]*)?$")
]
Command = Annotated[str, Field(pattern=r"^[^\s\x00][^\r\n\x00]*$")]
Limit = Annotated[StrictInt, Field(gt=0)]
Timeout = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
Stage = Literal["plan_review", "implementation_review", "pr_review"]
Runner = Literal["wade", "comitia", "magoo", "github"]
Planning = Literal["direct", "if_missing"]


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Project(Settings):
    base_branch: str | None = None
    required_reviews: tuple[Stage, ...] = ()
    automatic_bots: tuple[BotName, ...] = ()
    setup: tuple[Command, ...] = ()
    docs: tuple[Annotated[str, Field(min_length=1)], ...] = ()
    tests: tuple[Annotated[str, Field(min_length=1)], ...] = ()


class Checks(Settings):
    timeout_seconds: Annotated[StrictInt, Field(gt=0, le=86_400)] = 900  # One day at most.
    code: tuple[Command, ...] = ()
    docs: tuple[Command, ...] = ()


class Tools(Settings):
    default_tool: AIToolID | None = None


class ModelChoice(Settings):
    model: str | None = Field(None, min_length=1)
    effort: str | None = Field(None, min_length=1)


class Review(Settings):
    runner: Runner | None = None
    tool: AIToolID | None = None
    profile: Name | None = None
    max_rounds: Limit | None = None
    reviewers: tuple[GitHubReviewer, ...] | None = None
    bots: tuple[BotName, ...] | None = None


class Recipe(Settings):
    """Only specified fields override the defaults. False explicitly skips a stage."""

    planning: Planning | None = None
    planner: AIToolID | None = None
    writer: AIToolID | None = None
    alternatives: tuple[AIToolID, AIToolID] | Literal[False] | None = None
    test_writer: AIToolID | Literal[False] | None = None
    docs_writer: AIToolID | Literal[False] | None = None
    plan_review: Review | Literal[False] | None = None
    implementation_review: Review | Literal[False] | None = None
    pr_review: Review | Literal[False] | None = None
    max_repairs: Limit | None = None
    helper_timeout_seconds: Timeout | None = None
    docs_check: bool | None = None

    @field_validator("plan_review", "implementation_review", "pr_review", mode="before")
    @classmethod
    def validate_review(cls, value: object) -> object:
        if value is not None and value is not False and not isinstance(value, (dict, Review)):
            raise ValueError("provide review settings or false")
        return value


class Recipes(Settings):
    by_complexity: dict[Complexity, Name] = {}
    defaults: Recipe = Recipe()
    definitions: dict[Name, Recipe] = {}


class Methods(Settings):
    planner: SkillRef = SkillRef.model_validate("builtin:planning")
    plan_cleanup: SkillRef = SkillRef.model_validate("builtin:plan-cleanup")
    writer: SkillRef = SkillRef.model_validate("builtin:implementation")
    implementation_cleanup: SkillRef = SkillRef.model_validate("builtin:code-cleanup")
    plan_review: SkillRef = SkillRef.model_validate("builtin:plan-review")
    implementation_review: SkillRef = SkillRef.model_validate("builtin:code-review")

    @model_validator(mode="after")
    def validate_builtins(self) -> Methods:
        for _, method in self:
            if (
                method.source == SkillSource.BUILTIN
                and method.value not in BUILTIN_METHODOLOGY_SKILLS
            ):
                raise ValueError(f"Unknown built-in method {method.canonical!r}.")
        return self


class DeliveryConfig(Settings):
    version: Literal[3]
    exclude: Exclusions | None = None
    project: Project = Project()
    provider: Tracker = Tracker()
    github_projects: GitHubProjectsConfig | None = None
    knowledge: KnowledgeConfig = KnowledgeConfig()
    checks: Checks = Checks()
    ai: Tools = Tools()
    models: dict[AIToolID, dict[Complexity, ModelChoice]] = {}
    recipes: Recipes = Recipes()
    methods: Methods = Methods()

    @field_serializer("github_projects", when_used="unless-none")
    def _board(self, value: GitHubProjectsConfig) -> dict[str, object]:
        # Board settings distinguish an omitted target or WIP rule from an invalid null.
        return value.model_dump(mode="json", exclude_none=True)


class Participant(Settings):
    tool: AIToolID
    model: str | None = None
    effort: str | None = None


class ReviewChoice(Settings):
    runner: Runner
    max_rounds: Limit
    reviewer: Participant | None = None
    profile: Name | None = None
    reviewers: tuple[GitHubReviewer, ...] = ()
    bots: tuple[Name, ...] = ()
    automatic: tuple[Name, ...] = ()
    required: bool = True
    optional: bool = False


class ResolvedRecipe(Settings):
    name: Name
    reason: str
    complexity: Complexity | None
    planning: Literal["direct", "reuse", "new", "brief"]
    planner: Participant | None
    writer: Participant
    alternatives: tuple[Participant, Participant] | None = None
    test_writer: Participant | None = None
    docs_writer: Participant | None = None
    plan_review: ReviewChoice | None
    implementation_review: ReviewChoice | None
    pr_review: ReviewChoice | None
    max_repairs: Limit
    helper_timeout_seconds: Timeout = 900
    docs_check: bool = True


class Scaffold(Settings):
    pr: PullRequestKey
    repository_id: str
    node_id: str
    branch: str
    base: str
    head: str
    body_digest: str


class Requirement(Settings):
    """One explicitly linked document, or the reason its contents are missing."""

    source: str
    version: str | None = None
    path: Path | None = Field(None, exclude_if=lambda x: x is None)
    content: str = Field(default="", repr=False, validate_default=True)
    gap: str | None = None

    @field_validator("content")
    @classmethod
    def _saved_text(cls, value: str, info: ValidationInfo) -> str:
        if isinstance(info.context, dict) and (version := info.data.get("version")):
            text = info.context.get(version)
            if info.data.get("path") and not text:
                return ""
            if not isinstance(text, str) or hashlib.sha256(text.encode()).hexdigest() != version:
                raise ValueError("Missing or changed saved document")
            return text
        return value

    @field_serializer("content")
    def _contents(self, value: str, info: FieldSerializationInfo) -> str:
        # Keep the comparison text in local records, including nested accepted plans.
        return "" if info.context == "preview" else value


Requirements = tuple[Requirement, ...]


class AcceptedPlan(Settings):
    """Only a previously accepted plan for the current scope can supply a target."""

    task: TaskKey
    scope_digest: str
    requirements: Requirements = ()
    content: str = Field(min_length=1)
    base_branch: str | None = None
    reviewed: bool = False
    plan_id: str | None = None
    custom_id: str | None = None
    estimate: Complexity | None = None


class PlanMatch(Settings):
    task: TaskKey
    base: str | None
    plan: AcceptedPlan | None = None
    scaffold: Scaffold | None = None


class ReferenceBase(Settings):
    """A source for reading requirements, including a personal tracker connection."""

    base: str
    revision: str
    config: DeliveryConfig


class DeliveryTarget(ReferenceBase):
    default_branch: str
    reason: str
    source: Literal["base", "init", "local"]
    external: bool = Field(False, exclude_if=lambda x: not x)
    config_digest: str


class SetupApproval(Settings):
    origin: str
    digest: str
    base_branch: str | None
    base_configured: bool = False


class Setup(Settings):
    root: Path
    existing: bool
    content: bytes
    origin: str
    default_branch: str | None
    hints: tuple[str, ...]
    defaults_revision: str | None = None


class Preview(Settings):
    warnings: tuple[str, ...] = Field((), exclude_if=lambda x: not x)
    plan_change: str = Field("", exclude_if=lambda x: not x)
    unavailable_reviewers: tuple[str, ...] = Field((), exclude_if=lambda x: not x)
    key: TaskKey
    custom_id: str | None = None
    list_id: str | None = None
    task: Task
    scope_digest: str
    requirements: Requirements = ()
    plan: AcceptedPlan | None
    scaffold: Scaffold | None = None
    target: DeliveryTarget
    recipe: ResolvedRecipe
