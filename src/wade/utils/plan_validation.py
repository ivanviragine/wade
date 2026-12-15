"""Lean plan-file validation core — pure, import-cheap, no UI/crossby deps.

Extracted from :mod:`wade.services.plan_service` so the lean ``wade-hook`` entry
point (:mod:`wade.hooks.cli`) can reuse the strict validator on the Stop path
**without** importing ``plan_service`` — which eagerly pulls in
``crossby.ai_tools`` (~450ms cold start). Everything here imports only stdlib +
pydantic + :class:`wade.models.task.PlanFile` (itself stdlib + pydantic), so
importing it adds negligible cost on top of pydantic, which is already loaded.

``plan_service`` re-exports these names for back-compat, so existing
``from wade.services.plan_service import validate_plan_dir, plan_done, …`` imports
keep working. The one validator that stays in ``plan_service`` is
``validate_plan_files`` — it calls ``console.warn`` (a UI dependency that must not
leak into ``utils/``).

Layering: ``utils/`` may import ``models/``; ``hooks/policies.py`` already imports
``wade.utils.markers``, so a second lean ``wade.utils`` module on the hook path is
consistent.
"""

from __future__ import annotations

import re
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel

from wade.models.task import PlanFile
from wade.utils.conventional import (
    CONVENTIONAL_COMMIT_RE as _CONVENTIONAL_COMMIT_RE,
)
from wade.utils.conventional import (
    conventional_title_error,
)
from wade.utils.gitref import is_valid_git_ref
from wade.utils.safe_state import read_state_file, read_state_file_strict


def load_plan_file(path: Path, *, strict: bool = False) -> PlanFile:
    """Read canonical artifacts without following links; require one task title."""
    if path.parent.name == "plans" and path.parent.parent.name == ".wade":
        reader = read_state_file_strict if strict else read_state_file
        data = reader(path.parent.parent.parent, ("plans",), path.name)
        if data is None:
            raise ValueError("Plan artifact is unsafe, unreadable, or too large")
        content = data.decode("utf-8")
    else:
        if path.is_symlink():
            raise ValueError("Plan files must not be symlinks")
        content = path.read_text(encoding="utf-8")
    return parse_plan_file(path, content)


def parse_plan_file(path: Path, content: str) -> PlanFile:
    """Validate the same explicit file or collected text without temporary files."""
    fence: str | None = None
    titles = 0
    title_line_index: int | None = None
    for index, line in enumerate(content.splitlines()):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if marker:
            if fence is None:
                fence = marker[1]
            elif marker[1][0] == fence[0] and len(marker[1]) >= len(fence):
                fence = None
        elif fence is None and re.match(r"^ {0,3}#\s+\S", line):
            titles += 1
            title_line_index = index
    if titles != 1:
        raise ValueError("Each WADE plan must contain exactly one '# Title' H1 heading")
    assert title_line_index is not None
    title_and_body = "".join(content.splitlines(keepends=True)[title_line_index:])
    return PlanFile.from_text(path, title_and_body)


# ---------------------------------------------------------------------------
# Plan file discovery
# ---------------------------------------------------------------------------


def discover_plan_files(plan_dir: Path) -> list[Path]:
    """Find PLAN*.md files in the plan directory, sorted by name."""
    if not plan_dir.is_dir():
        return []
    return sorted(plan_dir.glob("PLAN*.md"))


# ---------------------------------------------------------------------------
# Plan-done validation (deterministic gate for planning sessions)
# ---------------------------------------------------------------------------

_RECOMMENDED_SECTIONS = ("tasks", "acceptance criteria")


class PlanDiagnosticLevel(StrEnum):
    ERROR = "error"
    WARNING = "warning"


class PlanDiagnostic(BaseModel):
    """A single diagnostic message for a plan file."""

    file: str
    level: PlanDiagnosticLevel
    message: str


class PlanValidationResult(BaseModel):
    """Aggregated validation result for all plan files in a directory."""

    diagnostics: list[PlanDiagnostic] = []

    @property
    def errors(self) -> list[PlanDiagnostic]:
        return [d for d in self.diagnostics if d.level == PlanDiagnosticLevel.ERROR]

    @property
    def warnings(self) -> list[PlanDiagnostic]:
        return [d for d in self.diagnostics if d.level == PlanDiagnosticLevel.WARNING]

    @property
    def has_errors(self) -> bool:
        return bool(self.errors)


def validate_plan_dir(plan_dir: Path) -> PlanValidationResult:
    """Validate all plan files in the directory.

    Collects all errors and warnings across every discovered ``PLAN*.md`` file.

    Errors (exit 1):
    - No plan files found
    - Missing ``# Title`` heading
    - Missing or invalid ``## Complexity`` section
    - Empty ``## Base Branch`` section (present heading with no value)
    - Malformed ``## Base Branch`` value (present but not a well-formed git ref)

    Warnings (exit 0):
    - Missing recommended sections (``## Tasks``, ``## Acceptance Criteria``)

    A ``## Base Branch`` section is optional; when absent the work targets the
    configured main branch. When present, its value must be a single well-formed
    git branch name (existence is checked later, when the draft PR is created).
    """
    result = PlanValidationResult()
    md_files = discover_plan_files(plan_dir)

    if not md_files:
        result.diagnostics.append(
            PlanDiagnostic(
                file="(none)",
                level=PlanDiagnosticLevel.ERROR,
                message="No plan files (PLAN*.md) found in the plan directory.",
            )
        )
        return result

    for md_file in md_files:
        try:
            plan = load_plan_file(md_file)
        except (ValueError, OSError) as e:
            result.diagnostics.append(
                PlanDiagnostic(file=md_file.name, level=PlanDiagnosticLevel.ERROR, message=str(e))
            )
            continue

        if plan.complexity is None:
            result.diagnostics.append(
                PlanDiagnostic(
                    file=md_file.name,
                    level=PlanDiagnosticLevel.ERROR,
                    message=(
                        "Missing or invalid '## Complexity' section. "
                        "Must be one of: easy, medium, complex, very_complex."
                    ),
                )
            )

        if not _CONVENTIONAL_COMMIT_RE.match(plan.title):
            result.diagnostics.append(
                PlanDiagnostic(
                    file=md_file.name,
                    level=PlanDiagnosticLevel.ERROR,
                    message=conventional_title_error(plan.title),
                )
            )

        # ``plan.base_branch is None`` conflates an omitted section (valid — defaults
        # to main) with a present-but-empty one (malformed). The parsed section map
        # tells them apart: a ``## Base Branch`` heading always registers a
        # ``"base branch"`` key, so a present key with no parsed value is the empty
        # case, which the documented rule forbids (#376 review).
        if "base branch" in plan.sections and plan.base_branch is None:
            result.diagnostics.append(
                PlanDiagnostic(
                    file=md_file.name,
                    level=PlanDiagnosticLevel.ERROR,
                    message=(
                        "Empty '## Base Branch' section. A present section must name a "
                        "single git branch; remove the section to default to main."
                    ),
                )
            )
        elif plan.base_branch is not None and not is_valid_git_ref(plan.base_branch):
            result.diagnostics.append(
                PlanDiagnostic(
                    file=md_file.name,
                    level=PlanDiagnosticLevel.ERROR,
                    message=(
                        f"Invalid '## Base Branch' value {plan.base_branch!r}. "
                        "Must be a single well-formed git branch name "
                        "(no whitespace or special characters)."
                    ),
                )
            )

        for section in _RECOMMENDED_SECTIONS:
            if section not in plan.sections:
                heading = section.title()
                result.diagnostics.append(
                    PlanDiagnostic(
                        file=md_file.name,
                        level=PlanDiagnosticLevel.WARNING,
                        message=f"Missing recommended section: '## {heading}'.",
                    )
                )

    return result


def plan_done(plan_dir: Path) -> PlanValidationResult:
    """Validate plan files and return aggregated diagnostics.

    The caller is responsible for rendering results and determining the exit code.
    Use ``result.has_errors`` to check whether validation passed.
    """
    return validate_plan_dir(plan_dir)


def has_valid_plan(plan_dir: Path) -> bool:
    """True iff at least one ``PLAN*.md`` file has **no error-level** diagnostics.

    This is the per-file notion the plan Stop guard needs: a single parseable
    title (with a conventional-commit prefix) **and** a valid ``## Complexity`` is
    enough to say "the session produced something wade can turn into an issue".

    Note this differs from ``validate_plan_dir(...).has_errors``, which is ``True``
    if *any* file is invalid even when a valid one also exists — that aggregate is
    the right gate for ``plan-session done`` (fix everything), but the wrong one
    for the Stop nudge (did the session produce *anything* usable).
    """
    md_files = discover_plan_files(plan_dir)
    if not md_files:
        return False
    files_with_errors = {d.file for d in validate_plan_dir(plan_dir).errors}
    return any(md_file.name not in files_with_errors for md_file in md_files)
