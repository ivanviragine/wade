"""Local settings editing for registered checkouts and the directory that launched WADE."""

from __future__ import annotations

import shlex
import sys
from contextlib import suppress
from functools import lru_cache
from pathlib import Path

from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.config.recipes import recipe_defaults
from wade.config.status import DEFAULT_NAMES
from wade.git import branch as git_branch
from wade.git.checkout import checkout_locations, primary_checkout
from wade.git.repo import GitError
from wade.models.activity import PersonalChange
from wade.models.cockpit_settings import (
    REQUEST,
    ApplySettings,
    CopyRecipe,
    DrawRecipe,
    Editor,
    Inspect,
    ListProjects,
    LocalProject,
    LookupBoard,
    LookupClickUp,
    PreviewSettings,
    Register,
    SetupOperation,
    TryTask,
    Workspace,
)
from wade.models.job import Fact, Job
from wade.models.preferences import Comparison, Directory, Edit
from wade.models.workflow import RecipeCopy, RecipeView, TaskTrial
from wade.services import (
    ai_choices,
    approval,
    jobs,
    personal,
    preferences,
    project_setup,
    recipe_builder,
    registration,
    repo_groups,
)
from wade.services.delivery import comitia, magoo, workflow

_CHANGED = "Project or registration changed. Refresh Settings and try again."


@lru_cache(maxsize=1)
def _primary(folder: Path, *, end: float | None = None) -> tuple[Path, Path]:
    return checkout_locations(primary_checkout(folder, end=end), end=end)


def opened(*, end: float | None = None) -> tuple[Path, Path] | None:
    """The primary checkout behind this process. A request verifies it again before use."""
    with suppress(GitError, OSError):
        return _primary(Path.cwd(), end=end)
    return None


def projects(repo: str | None) -> Workspace:
    registry = personal.registry()
    selected = (personal.selection(repo, registry),) if repo is not None else registry.projects
    items = [
        LocalProject(
            key=r.alias,
            root=r.root,
            common=r.common_dir,
            alias=r.alias,
            mark=repo_groups.mark([r]),
            hooks=r.hooks,
            chat_tasks=r.chat_tasks,
            personal_tracker=r.provider.name if r.provider else None,
        )
        for r in selected
    ]
    if repo is None and (here := opened()):
        # The current primary checkout is the only path available before registration.
        root, common = here
        if not personal.registration(common, registry):
            items.append(LocalProject(key=".", root=root, common=common, alias=None))
        items.sort(key=lambda p: p.common != common)
    return Workspace(
        projects=tuple(items),
        activity=registry.enabled,
        hooks=tuple(i.host for i in registry.installed),
        skills=tuple(i.host for i in registry.skills),
    )


def verify(root: Path, common: Path, *, end: float | None = None) -> None:
    if (
        checkout_locations(root, end=end) != (root, common)
        or primary_checkout(root, end=end) != root
    ):
        raise ConfigError(_CHANGED)


def reads_a_task(body: bytes) -> bool:
    """A tracker can take minutes to answer. Nothing else on the page should wait for it."""
    try:
        return isinstance(REQUEST.validate_json(body), TryTask)
    except ValidationError:
        return False


def respond(
    repo: str | None, body: bytes, *, offline: bool
) -> (
    Workspace
    | Editor
    | Comparison
    | Directory
    | RecipeView
    | RecipeCopy
    | TaskTrial
    | SetupOperation
):
    try:
        request = REQUEST.validate_json(body)
    except ValidationError:
        raise ConfigError("Check the project name, tracker IDs and required fields.") from None
    scope = projects(repo)
    if isinstance(request, ListProjects):
        return scope
    project = next((item for item in scope.projects if item.key == request.project), None)
    if not project or (request.mark is not None and request.mark != project.mark):
        raise ConfigError(_CHANGED)
    verify(project.root, project.common)
    root = project.root
    if isinstance(request, Inspect):
        return Editor(
            config=preferences.inspect(root),
            choices=ai_choices.catalog(),
            branches=git_branch.branch_names(root),
            profiles=comitia.profiles(root),
            magoo_recipes=magoo.recipes(root),
            confirmed=project_setup.confirmed_settings(root, project.common) is not None,
            defaults=recipe_defaults(),
            outline=workflow.outline(),
            stages=DEFAULT_NAMES,
        )
    if isinstance(request, (LookupClickUp, LookupBoard)):
        if offline:
            raise ConfigError("Run wade ui online to browse your tracker.")
        try:
            if isinstance(request, LookupBoard):
                return preferences.board_options(root, request.board)
            return preferences.discover(request.query, path=root, token=request.token)
        except ValidationError:
            raise ConfigError("Check the selected tracker and try again.") from None
        except ValueError as exc:
            # Both discovery services expose bounded errors without provider payloads.
            raise ConfigError(str(exc)) from None
    if isinstance(request, PreviewSettings):
        return preferences.propose(
            root, Edit(revision=request.revision, patch=request.patch), from_editor=True
        )
    if isinstance(request, (DrawRecipe, CopyRecipe)):
        return recipe_builder.respond(root, request)
    if isinstance(request, TryTask):
        if offline:
            raise ConfigError("Run wade ui online to preview a task.")
        return recipe_builder.try_task(root, request)
    if isinstance(request, Register):
        if project.alias and request.alias != project.alias:
            raise ConfigError(_CHANGED)
        _registering(root, request)  # Report a bad name before asking for approval.
    return SetupOperation(
        root=root, common_dir=project.common, alias=project.alias, request=request
    )


def _registering(root: Path, request: Register) -> PersonalChange:
    preferences.validate_revision(root, request.revision)
    return registration.add(
        root,
        alias=request.alias,
        hooks=request.hooks,
        chat_tasks=request.chat_tasks,
        exclude=(),
        use_project_tracker=request.use_project_tracker,
    )


def _arguments(request: ApplySettings | Register) -> list[str]:
    if isinstance(request, ApplySettings):
        return ["config", "apply", request.key]
    hooks = "--hooks" if request.hooks else "--no-hooks"
    args = ["repo", "add", ".", "--as", request.alias, hooks]
    if request.chat_tasks is not None:
        args.append("--chat-tasks" if request.chat_tasks else "--no-chat-tasks")
    return [*args, "--use-project-tracker"] if request.use_project_tracker else args


def continuation(op: SetupOperation) -> str:
    return (
        shlex.join(["cd", "--", str(op.root)])
        + " && "
        + shlex.join([sys.executable, "-I", "-m", "wade", *_arguments(op.request)])
    )


def launch(op: SetupOperation) -> Job:
    label = "Save settings" if isinstance(op.request, ApplySettings) else "Set up activity"
    return jobs.launch(op, label=label, subject=op.root.name)


def perform(op: SetupOperation) -> str:
    """Runs in the job. Show the developer exactly what the one approval covers."""
    verify(op.root, op.common_dir)
    if op.alias and not personal.registration(op.common_dir):
        raise ConfigError(_CHANGED)  # Removed since the click. No page could find this action.
    if isinstance(op.request, ApplySettings):
        facts: list[Fact] = []

        def show(text: str) -> None:
            facts.append(Fact(label="Changes" if facts else "Settings", value=text))
            jobs.show(tuple(facts))

        if not preferences.apply(op.root, op.request.key, show):
            raise jobs.DeclinedError("Cancelled. Local settings unchanged.")
        return "Settings confirmed. Commit .wade.yml to share it with the team."
    change = _registering(op.root, op.request)
    lines = registration.describe(change, only={op.common_dir})
    jobs.show((Fact(label="Setup", value="\n".join(lines)),))
    command = _arguments(op.request)
    if not approval.confirm_action("Apply this personal setup?", shlex.join(["wade", *command])):
        raise jobs.DeclinedError("Cancelled. Personal setup unchanged.")
    notices = registration.apply(change, command=command, confirm=False)
    return "\n".join(
        ("Personal setup saved. Reload your tools.", *(f"Coverage · {n}" for n in notices))
    )
