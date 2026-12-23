"""Local settings editing for registered checkouts and the directory that launched WADE."""

from __future__ import annotations

import shlex
import sys
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.config.recipes import recipe_defaults
from wade.config.status import DEFAULT_NAMES
from wade.git.checkout import checkout_locations, primary_checkout
from wade.git.repo import GitError
from wade.models.activity import PersonalChange
from wade.models.cockpit import Outcome
from wade.models.cockpit_settings import (
    REQUEST,
    ApplySettings,
    ChooseOracle,
    Editor,
    Inspect,
    InspectOracle,
    ListProjects,
    LocalProject,
    LookupBoard,
    LookupClickUp,
    OracleOperation,
    OraclePanel,
    PreviewSettings,
    SetupOperation,
    Workspace,
)
from wade.models.preferences import Comparison, Directory, Edit
from wade.services import (
    approval,
    daily,
    oracle,
    personal,
    preferences,
    project_setup,
    registration,
)

_CHANGED = "Project or registration changed. Refresh Settings and try again."


def projects(repo: str | None) -> Workspace:
    registry = personal.registry()
    selected = (daily.selection(repo, registry),) if repo is not None else registry.projects
    items = [
        LocalProject(
            key=r.alias,
            root=r.root,
            common=r.common_dir,
            alias=r.alias,
            hooks=r.hooks,
            personal_tracker=r.provider.name if r.provider else None,
        )
        for r in selected
    ]
    if repo is None:
        # The current primary checkout is the only path available before registration.
        with suppress(GitError, OSError):
            root, common = checkout_locations(primary_checkout(Path.cwd()))
            if not personal.registration(common, registry):
                items.append(LocalProject(key=".", root=root, common=common, alias=None))
            items.sort(key=lambda p: p.common != common)
    return Workspace(
        projects=tuple(items),
        activity=registry.enabled,
        hooks=tuple(i.host for i in registry.installed),
        skills=tuple(i.host for i in registry.skills),
    )


def _verify(project: LocalProject) -> None:
    if (
        checkout_locations(project.root) != (project.root, project.common)
        or primary_checkout(project.root) != project.root
    ):
        raise ConfigError(_CHANGED)


def respond(
    repo: str | None, body: bytes, *, offline: bool
) -> Workspace | Editor | Comparison | Directory | SetupOperation | OraclePanel | OracleOperation:
    try:
        request = REQUEST.validate_json(body)
    except ValidationError:
        raise ConfigError("Check the project name, tracker IDs and required fields.") from None
    if isinstance(request, (InspectOracle, ChooseOracle)):
        alias = daily.selection(repo).alias if repo else None
        if isinstance(request, InspectOracle):
            return OraclePanel(settings=oracle.settings(), repo=alias)
        save = request.action == "oracle-save"
        if not save and offline:
            raise ConfigError("Start wade ui online to launch Oracle.")
        if request.repo:
            if save or (alias and request.repo != alias):
                raise ConfigError("Choose a registered project in this view.")
            alias = daily.selection(request.repo).alias
        try:
            oracle.adapter_for(request.choice)
        except ValueError as exc:
            raise ConfigError(str(exc)) from None
        return OracleOperation(choice=request.choice, repo=None if save else alias, save=save)
    scope = projects(repo)
    if isinstance(request, ListProjects):
        return scope
    project = next((item for item in scope.projects if item.key == request.project), None)
    if not project:
        raise ConfigError(_CHANGED)
    _verify(project)
    root = project.root
    if isinstance(request, Inspect):
        return Editor(
            config=preferences.inspect(root),
            confirmed=project_setup.confirmed_settings(root, project.common) is not None,
            defaults=recipe_defaults(),
            stages=DEFAULT_NAMES,
        )
    if isinstance(request, (LookupClickUp, LookupBoard)):
        if offline:
            raise ConfigError("Run wade ui online to browse your tracker.")
        try:
            if isinstance(request, LookupBoard):
                return preferences.board_options(root, request.board)
            return preferences.discover(request.query, path=root)
        except ValidationError:
            raise ConfigError("Check the selected tracker and try again.") from None
        except ValueError as exc:
            # Both discovery services expose bounded errors without provider payloads.
            raise ConfigError(str(exc)) from None
    if isinstance(request, PreviewSettings):
        return preferences.propose(
            root, Edit(revision=request.revision, patch=request.patch), from_editor=True
        )
    if isinstance(request, ApplySettings):
        return SetupOperation(
            project=project, key=request.key, arguments=("config", "apply", request.key)
        )
    if project.alias and request.alias != project.alias:
        raise ConfigError(_CHANGED)
    preferences.validate_revision(root, request.revision)
    change = registration.add(
        root,
        alias=request.alias,
        hooks=request.hooks,
        exclude=(),
        use_project_tracker=request.use_project_tracker,
    )
    args: tuple[str, ...] = (
        "repo",
        "add",
        ".",
        "--as",
        request.alias,
        "--hooks" if request.hooks else "--no-hooks",
    )
    if request.use_project_tracker:
        args += ("--use-project-tracker",)
    return SetupOperation(project=project, arguments=args, change=change, revision=request.revision)


def continuation(op: SetupOperation | OracleOperation) -> str:
    if isinstance(op, OracleOperation):
        return oracle.command(op.choice, save=op.save, repo=op.repo)
    return (
        shlex.join(["cd", "--", str(op.project.root)])
        + " && "
        + shlex.join([sys.executable, "-I", "-m", "wade", *op.arguments])
    )


def foreground(
    op: SetupOperation | OracleOperation,
    show: Callable[[str], None],
    install: Callable[[PersonalChange, list[str]], None],
) -> Outcome:
    if isinstance(op, OracleOperation):
        if op.save:
            if oracle.configure(op.choice):
                return Outcome(message="Saved your personal Oracle default.")
            return Outcome(message="Cancelled. Oracle settings unchanged.")
        target = op.repo or "all registered projects"
        if not approval.confirm_action(
            f"Open Oracle with {oracle.describe(op.choice)} for {target}?", continuation(op)
        ):
            return Outcome(message="Cancelled. No Oracle session started.")
        try:
            code = oracle.launch(op.choice, op.repo)
        except KeyboardInterrupt:
            code = 130
        if code in (-2, 130):
            return Outcome(message="Oracle interrupted. The cockpit is still running.")
        return Outcome(
            message=f"Oracle exited with code {code}." if code else "Oracle session ended."
        )
    _verify(op.project)
    if op.key:
        if not preferences.apply(op.project.root, op.key, show):
            return Outcome(message="Cancelled. Local settings unchanged.")
        return Outcome(
            message="Settings confirmed. Commit .wade.yml to share it with the team.",
            refresh=True,
        )
    assert op.change and op.revision
    preferences.validate_revision(op.project.root, op.revision)
    install(op.change, list(op.arguments))
    return Outcome(
        message="Personal setup saved. Check host coverage in the terminal and reload your tools.",
        refresh=True,
    )
