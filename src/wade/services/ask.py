"""Read personal evidence or start an ordinary interactive Crossby conversation."""

from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path

from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID
from crossby.utils.process import run_with_transcript
from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.git.checkout import checkout_locations, snapshot
from wade.git.repo import GitError
from wade.models.ask import AskChoice, AskSettings, Briefing, Candidate
from wade.models.daily import Action, Daily, Work
from wade.models.repo_groups import UNGROUPED, Scope
from wade.services import (
    ai_choices,
    approval,
    daily,
    daily_views,
    personal,
    personal_skills,
    repo_groups,
    user_defaults,
)
from wade.services.delivery import runtime
from wade.utils import safe_state
from wade.utils.templates import load_prompt_template

_PREFERENCE = "ask.json"
_EARLIER = "oracle.json"  # Saved before the rename. The next save writes the new name.
_LIMIT = 12
OPENING = "Start an idle session"
_PAGE = ("ask", "pages")
PAGE_ENV = "WADE_ASK_SESSION"


def _reason(action: Action, work: Work | None) -> str:
    """Today adds a command to run and a checkpoint's own words. Read those on request."""
    reason = action.reason
    if not work:
        return reason
    for note in daily_views.local_feedback(work):
        reason = reason.replace(note, "Review local findings")
    for row in work.local:
        if row.checkpoint and row.checkpoint.next_action:
            reason = reason.replace(row.checkpoint.next_action, "parked checkout")
        if row.delivery and row.delivery.question_action:
            reason = reason.replace(row.delivery.question_action, "an open question")
    return reason


def briefing(
    scope: Scope | str | None, *, offline: bool, registered: str | None = None
) -> Briefing:
    """Keep raw bodies, local paths and launch commands out of the first response."""
    return summarize(daily.collect(scope, offline=offline, expected_registry=registered))


def summarize(view: Daily) -> Briefing:
    candidates = []
    for action in view.attention[:_LIMIT]:
        work = view.work[action.work_index] if action.work_index is not None else None
        task = work.task if work else None
        candidates.append(
            Candidate(
                project=action.project,
                subject=action.subject,
                reason=_reason(action, work),
                actionable=action.actionable,
                unverified_prerequisites=action.unverified_prerequisites,
                provider=action.task.provider if action.task else None,
                task_id=action.task.task_id if action.task else None,
                pr=action.pr.number if action.pr else None,
                estimate_minutes=action.estimate_minutes,
                due=task.due if task else None,
                status=task.current_status if task else None,
            )
        )
    return Briefing(
        date=view.date,
        candidates=tuple(candidates),
        omitted=len(view.attention) - len(candidates),
        coverage=view.coverage,
    )


def preference() -> AskChoice | None:
    """The saved assistant, without probing installed tools or models."""
    for name in (_PREFERENCE, _EARLIER):
        try:
            data = safe_state.read_state_file_strict(Path.home(), personal.PERSONAL, name)
            return AskChoice.model_validate_json(data)
        except safe_state.StateFileError as exc:
            if not isinstance(exc.__cause__, FileNotFoundError):
                raise personal.PersonalError(f"Cannot read ~/.wade/personal/{name}.") from exc
        except ValidationError:
            raise personal.PersonalError(
                f"Invalid default assistant. Check ~/.wade/personal/{name}."
            ) from None
    try:
        return user_defaults.read().everywhere.assistant
    except ConfigError as exc:
        raise personal.PersonalError(str(exc)) from None


def settings() -> AskSettings:
    default = preference()
    catalog = ai_choices.catalog()
    return AskSettings(
        default=default, tools={tool: catalog[tool] for tool in ai_choices.interactive()}
    )


def select(
    tool: AIToolID | None,
    model: str | None,
    effort: str | None,
    default: AskChoice | None = None,
) -> AskChoice:
    """An override of the tool must never inherit another adapter's model or effort."""
    if default and tool is None:
        tool = default.tool
        model = model if model is not None else default.model
        effort = effort if effort is not None else default.effort
    if tool is None:
        raise personal.PersonalError("Choose a tool with wade config ask --tool TOOL.")
    try:
        return AskChoice(tool=tool, model=model, effort=effort)
    except ValidationError:
        raise personal.PersonalError("Use a valid model ID and effort level.") from None


def adapter_for(choice: AskChoice) -> AbstractAITool:
    if choice.tool not in ai_choices.interactive():
        raise personal.PersonalError(
            f"Install the interactive {choice.tool} CLI or choose another tool with --tool."
        )
    adapter = AbstractAITool.get(choice.tool)
    runtime.check_choice(choice, adapter)
    return adapter


def describe(choice: AskChoice) -> str:
    return " · ".join(item for item in (choice.tool, choice.model, choice.effort) if item)


def command(
    choice: AskChoice,
    *,
    save: bool,
    scope: Scope | None = None,
    question: str | None = None,
    registered: str | None = None,
    checkout: Path | None = None,
    pointers: dict[str, str] | None = None,
) -> str:
    args = [sys.executable, "-I", "-m", "wade"]
    if save:
        args.append("config")
    args += ["ask", "--tool", choice.tool]
    if choice.model:
        args += ["--model", choice.model]
    if choice.effort:
        args += ["--effort", choice.effort]
    if not save:
        args += _options(scope)
        if pointers is not None:
            args += ["--context", json.dumps(pointers, ensure_ascii=False)]
        if checkout is not None:
            args += ["--worktree", str(checkout)]
        if registered is not None:
            args += ["--registered", registered]
    if question and not save:
        args += ["--", question]
    return shlex.join(args)


def configure(choice: AskChoice) -> bool:
    adapter_for(choice)
    if not approval.confirm_action(
        f"Use {describe(choice)} as your default assistant?", command(choice, save=True)
    ):
        return False
    if not safe_state.atomic_write_state_file(
        Path.home(), personal.PERSONAL, _PREFERENCE, choice.model_dump_json().encode()
    ):
        raise personal.PersonalError("Cannot save ~/.wade/personal/ask.json.")
    return True


def _options(scope: Scope | None) -> list[str]:
    if scope and scope.repo is not None:
        return ["--repo", scope.repo]
    return ["--project", scope.project] if scope and scope.project is not None else []


def name_of(scope: Scope | None) -> str:
    if not scope:
        return "All registered repositories"
    if scope.project is None:
        return (scope.repo or "").partition("@")[0]
    loose = repo_groups.key(scope.project) == UNGROUPED
    return "No project" if loose else repo_groups.find(scope.project).name


def launch_scope(
    scope: Scope | None, *, checkout: Path | None = None, wide: bool = False
) -> tuple[Scope | None, Path | None]:
    """Resolve the current worktree before changing directory or binding an alias."""
    if wide or (scope and scope.project):
        return named(scope), checkout
    if scope and scope.repo and scope.repo != ".":
        project = personal.selection(scope.repo)
        return named(scope), checkout or project.root
    try:
        root, common = checkout_locations(checkout or Path.cwd())
    except GitError:
        if checkout or scope:
            raise
        return None, Path.cwd()
    owner = personal.registration(common)
    return (Scope(repo=owner.alias) if owner else None), root


def folder(scope: Scope | None, checkout: Path | None) -> Path:
    """A checkout must still belong to the repository the developer picked."""
    if scope and scope.repo:
        project = personal.selection(scope.repo)
        root, common = checkout_locations(checkout or project.root)
        if common != project.common_dir:
            raise personal.PersonalError("Choose a worktree of the selected repository.")
        return root
    if scope and scope.project:
        members = repo_groups.covered(scope)
        if checkout:
            root, common = checkout_locations(checkout)
            if not any(p.common_dir == common for p in members):
                raise personal.PersonalError("Choose a worktree of the selected project.")
            return root
        if not members:
            raise personal.PersonalError("This project has no registered repositories.")
        return members[0].root
    if checkout:
        return checkout
    return Path.home() / ".wade" / "ask"


def context(root: Path, scope: Scope | None) -> dict[str, str]:
    details = {"Folder": str(root)}
    if scope is not None:
        details["Repository" if scope.repo else "Project"] = name_of(scope)
    if root != Path.home() / ".wade" / "ask":
        try:
            state = snapshot(root)
        except GitError:
            return details
        details["Branch"] = state.checkout.branch or state.checkout.head or "detached"
        details["Changes"] = "uncommitted" if state.changes else "clean"
    return details


def update_page(job_id: str, pointers: dict[str, str], *, initial: bool = False) -> None:
    home, name = Path.home(), job_id + ".json"
    with safe_state.hold_state_file(home, _PAGE, "lock"):
        if initial and safe_state.read_state_file(home, _PAGE, name):
            return
        if not safe_state.atomic_write_state_file(home, _PAGE, name, json.dumps(pointers).encode()):
            raise personal.PersonalError("Could not save the current page for this session.")


def current_page() -> str:
    session = os.environ.get(PAGE_ENV)
    raw = safe_state.read_state_file(Path.home(), _PAGE, session + ".json") if session else None
    if not raw:
        raise personal.PersonalError("No page is attached to this session.")
    return raw.decode()


def named(scope: Scope | None) -> Scope | None:
    """An unknown one never becomes all of them. A project keeps its ID if its name changes.

    A reference to exact repositories stays one, so a copied command cannot read others.
    """
    if scope and scope.repo is not None:
        project = personal.selection(scope.repo)
        return Scope(repo=scope.repo if "@" in scope.repo else project.alias)
    if scope and scope.project is not None:
        return Scope(project=repo_groups.reference(scope.project))
    return None


def bound(scope: Scope | None) -> Scope | None:
    """A conversation keeps the repositories that it began with."""
    if scope and scope.project is not None:
        return Scope(project=repo_groups.bound(scope.project))
    if scope and scope.repo:
        if "@" in scope.repo:
            repo_groups.covered(scope)
            return scope
        return repo_groups.bound_repository(personal.selection(scope.repo))
    return scope


def _tracker_context(scope: Scope | None, registered: str | None = None) -> str:
    if not scope:
        if registered is None:
            return "Work in the current checkout."
        prefix = shlex.join([f"{personal.ASK_REGISTRY_ENV}={registered}", "wade"])
        return (
            "This conversation keeps the approved registered repositories. "
            f"Run every follow-up WADE command as {prefix} followed by its arguments. "
            "If WADE says the repositories changed, ask the developer to start a new conversation."
        )
    options = shlex.join(_options(scope))
    if scope.repo is not None:
        return f"Use {options} for WADE tracker commands by default."
    reference = scope.project or ""
    repositories = repo_groups.covered(scope)
    names = ", ".join(p.alias for p in repositories) or "none yet"
    exact = ", ".join(shlex.join(["--repo", f"{p.alias}@{reference}"]) for p in repositories)
    # A project can have any name, so its ID stands here. The name is data in the project list.
    loose = repo_groups.key(scope.project or "") == UNGROUPED
    about = "everything without a project" if loose else "one project"
    return (
        f"Use {options} by default for the WADE briefing, today, status, next, "
        f"standup, day-plan, week-plan and jobs. That is {about}, "
        f"with these repositories: {names}. "
        "For a command that takes one repository, use its full selection from this list: "
        f"{exact or 'none'}. "
        "This conversation keeps these repositories. If WADE says that they have changed, "
        "stop and tell the developer to start a new conversation."
    )


def verify_registry(registered: str | None) -> None:
    if registered is not None and registered != repo_groups.mark(personal.registry().projects):
        raise personal.PersonalError("Your repositories changed. Refresh, then ask again.")


def converse(
    choice: AskChoice,
    scope: Scope | None,
    question: str | None,
    *,
    registered: str | None = None,
    checkout: Path | None = None,
    pointers: dict[str, str] | None = None,
) -> int:
    """The caller has the developer's approval, at a terminal or in the page."""
    if scope is None and registered is None and checkout is None:
        registered = repo_groups.mark(personal.registry().projects)
    verify_registry(registered)
    scope = bound(scope)
    adapter = adapter_for(choice)
    skill = personal_skills.ask_skill()
    root = folder(scope, checkout)
    if root == Path.home() / ".wade" / "ask":
        root.mkdir(parents=True, exist_ok=True)
    if pointers is None:
        pointers = context(root, scope)
    roots = (
        [str(p.root) for p in repo_groups.covered(scope)]
        if not checkout or registered or (scope and scope.project)
        else []
    )
    args = [sys.executable, "-I", "-m", "wade", "ask", "--json"]
    args += _options(scope)
    if registered is not None:
        args += ["--registered", registered]
    instructions = load_prompt_template("ask.md").format(
        skill=skill,
        briefing=shlex.join(args),
        scope=_tracker_context(scope, registered),
        context=json.dumps(pointers, ensure_ascii=False),
    )
    verify_registry(registered)
    inherited = os.environ.get(personal.ASK_REGISTRY_ENV)
    if registered is not None:
        os.environ[personal.ASK_REGISTRY_ENV] = registered
    try:
        # Codex turns trusted_dirs into a forced workspace-write sandbox.
        # Give it the locations and leave access to the user's own profile.
        if choice.tool == AIToolID.CODEX and roots:
            instructions += "\nRegistered folders:\n" + "\n".join(roots)
            roots = []
        if question and not adapter.session_instruction_args(instructions):
            question = f"{instructions}\n\n{question}"
        command = adapter.build_launch_command(
            trusted_dirs=roots or None,
            initial_message=question or None,
            instructions=instructions,
            model=choice.model,
            effort=runtime.effort(choice),
        )
        env = adapter.build_launch_environment()
        code = run_with_transcript(
            command, None, cwd=root, env={**os.environ, **env} if env else None, owned=True
        )
    finally:
        if registered is not None:
            if inherited is None:
                os.environ.pop(personal.ASK_REGISTRY_ENV, None)
            else:
                os.environ[personal.ASK_REGISTRY_ENV] = inherited
    # Crossby returns a negative signal number. Shells expect 128 + signal.
    return 128 - code if code < 0 else code
