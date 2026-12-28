"""Preview personal registration, then reconcile shared host entries just once."""

from __future__ import annotations

import shlex
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager, nullcontext, suppress
from pathlib import Path

from pydantic import ValidationError

from wade.git.activity import locate
from wade.git.checkout import checkout_locations, primary_checkout
from wade.git.repo import GitError
from wade.models.activity import Exclusions, HostInstall, PersonalChange, Registration, Registry
from wade.models.config import ProviderID, Tracker
from wade.models.repo_groups import Group
from wade.services import jobs, personal_hooks, personal_skills, repo_groups
from wade.services.approval import confirm_action
from wade.services.personal import (
    PersonalError,
    by_alias,
    exclusions,
    registration,
    registry,
    registry_lock,
    save_registry,
    tracker,
)
from wade.utils.safe_state import StateFileUnsafeError

PERSONAL_ERRORS = (ValueError, GitError, OSError)


def _change(
    before: Registry, after: Registry, *, discover: bool = False, enroll: bool = False
) -> PersonalChange:
    active = after.enabled and any(p.hooks for p in after.projects)
    hosts = personal_hooks.detected() if enroll or (discover and active) else ()
    desired = before.installed if active else ()
    if discover and active:
        desired = hosts
    skills = personal_skills.targets(hosts) if enroll else None
    notices = (
        ()
        if hosts or desired or (not active and not enroll)
        else ("No supported coding tools detected. Repeat wade repo add after installation.",)
    )
    return PersonalChange(
        before=before,
        after=after.model_copy(update={"installed": desired}),
        refresh_hosts=discover and active,
        skill_targets=() if before.projects and not after.projects else skills,
        notices=notices,
    )


def connection(
    name: ProviderID | None,
    team_id: str | None,
    list_id: str | None,
    token_env: str | None,
    tasks_file: str | None,
) -> Tracker | None:
    """Validate credential references before including anything in the preview."""
    if name != ProviderID.CLICKUP and any(v is not None for v in (team_id, list_id, token_env)):
        raise PersonalError("Use --provider clickup with --team-id, --list-id and --token-env.")
    if tasks_file is not None and name != ProviderID.MARKDOWN:
        raise PersonalError("Use --tasks-file with --provider markdown.")
    if not name:
        return None
    settings = {
        k: v
        for k, v in (("team_id", team_id), ("list_id", list_id), ("path", tasks_file))
        if v is not None
    }
    try:
        return Tracker(name=name, settings=settings, api_token_env=token_env)
    except ValidationError:
        raise PersonalError(
            "ClickUp needs --team-id and --list-id. --token-env names an environment variable."
        ) from None


def add(
    path: Path,
    *,
    alias: str | None,
    hooks: bool | None,
    exclude: tuple[str, ...],
    chat_tasks: bool | None = None,
    provider: Tracker | None = None,
    exclude_tasks: tuple[str, ...] = (),
    exclude_lists: tuple[str, ...] = (),
    use_project_tracker: bool = False,
) -> PersonalChange:
    if use_project_tracker and provider:
        raise PersonalError("Choose either --provider or --use-project-tracker.")
    state = registry()
    after, project = _with(
        state,
        path,
        alias=alias,
        hooks=hooks,
        exclude=exclude,
        chat_tasks=chat_tasks,
        provider=provider,
        exclude_tasks=exclude_tasks,
        exclude_lists=exclude_lists,
        use_project_tracker=use_project_tracker,
    )
    return _change(state, after, discover=project.hooks, enroll=True)


def _with(
    state: Registry,
    path: Path,
    *,
    alias: str | None,
    hooks: bool | None,
    exclude: tuple[str, ...] = (),
    chat_tasks: bool | None = None,
    provider: Tracker | None = None,
    exclude_tasks: tuple[str, ...] = (),
    exclude_lists: tuple[str, ...] = (),
    use_project_tracker: bool = False,
    end: float | None = None,
) -> tuple[Registry, Registration]:
    """The registry with this repository in it. Nothing is written or looked for yet."""
    checkout, common = checkout_locations(path, end=end)
    previous = registration(common, state)
    root = primary_checkout(previous.root if previous and previous.root.exists() else path, end=end)
    if checkout_locations(root, end=end) != (root, common):
        raise PersonalError("Registered checkout has changed. Check its location.")
    name = alias if alias is not None else previous.alias if previous else root.name
    if any(p.alias == name and p != previous for p in state.projects):
        raise PersonalError("That alias belongs to another repository. Choose another --as NAME.")
    local = previous.exclude if previous else Exclusions()
    if hooks is None:
        hooks = previous.hooks if previous else True
    if chat_tasks is None:
        chat_tasks = previous.chat_tasks if previous else True
    try:
        filters = Exclusions(
            paths=tuple(dict.fromkeys((*local.paths, *exclude))),
            branches=local.branches,
            tasks=tuple(dict.fromkeys((*local.tasks, *exclude_tasks))),
            lists=tuple(dict.fromkeys((*local.lists, *exclude_lists))),
        )
    except ValidationError:
        raise PersonalError(
            "Use relative paths or globs without negation with --exclude."
        ) from None
    try:
        project = Registration(
            root=root,
            common_dir=common,
            alias=name,
            chat_tasks=chat_tasks,
            exclude=filters,
            provider=provider
            or (previous.provider if previous and not use_project_tracker else None),
            hooks=hooks,
        )
    except ValidationError:
        raise PersonalError(
            "Choose a short alias with --as NAME, for example --as payments."
        ) from None
    for folder in {checkout, root}:
        location = locate(folder, (project,))
        if not location or location.common_dir != common or location.path != folder:
            raise PersonalError("Cannot observe this checkout. Check its Git directory.")
    exclusions(project)
    others = tuple(p for p in state.projects if p != previous)
    return state.model_copy(update={"projects": (*others, project)}), project


def add_all(
    checkouts: Sequence[tuple[Path, str]],
    *,
    hooks: bool,
    chat_tasks: bool,
    end: float,
) -> PersonalChange:
    """Several at once, with the checks that each would get alone and one approval."""
    before = state = registry()
    for path, alias in checkouts:
        state, _ = _with(state, path, alias=alias, hooks=hooks, chat_tasks=chat_tasks, end=end)
    change = _change(before, state, discover=hooks, enroll=True)
    if time.monotonic() >= end:
        raise PersonalError("Repository validation took too long. Try a smaller selection.")
    return change


def _check_idle(common: Path) -> None:
    here = jobs.history([common])
    # A conversation knows this repository by an alias that another one could take.
    here += [job for job in jobs.history([Path.home()]) if common in jobs.reads(job)]
    if any(jobs.live(job) for job in here):
        # Afterwards neither the page nor `wade jobs` could find them to stop.
        raise PersonalError("Browser actions are still running here. Stop them with wade jobs.")

    if _busy_delivery(common):
        raise PersonalError(
            "A delivery is still running here. Finish it before removing this repository."
        )


def _busy_delivery(common: Path) -> bool:
    from wade.services.delivery import records

    return common.is_dir() and any(records.busy(run) for run in records.history(common))


def remove(alias: str) -> PersonalChange:
    state = registry()
    target = by_alias(alias, state)
    _check_idle(target.common_dir)
    return _change(
        state,
        state.model_copy(update={"projects": tuple(p for p in state.projects if p != target)}),
    )


def toggle(enabled: bool, alias: str | None) -> PersonalChange:
    state = registry()
    if alias is None:
        return _change(state, state.model_copy(update={"enabled": enabled}), discover=enabled)
    target = by_alias(alias, state)
    projects = tuple(
        p.model_copy(update={"hooks": enabled}) if p == target else p for p in state.projects
    )
    return _change(state, state.model_copy(update={"projects": projects}), discover=enabled)


def describe(
    change: PersonalChange,
    *,
    only: Collection[Path] | None = None,
    end: float | None = None,
    trackers: Mapping[Path, Tracker | None] | None = None,
) -> list[str]:
    """Everything one approval covers. A page for one repository names no others."""
    lines = ["Personal setup · applies to all linked worktrees of each registered checkout."]
    for project in change.after.projects:
        if only is not None and project.common_dir not in only:
            continue
        mode = "hooks on" if change.after.enabled and project.hooks else "hooks off"
        lines.append(f"  {project.alias} · {project.root} · {mode}")
        if project.chat_tasks:
            lines.append(
                "  Allow assistants to create tasks on the project tracker. "
                "WADE trusts the assistant to ask for your approval in chat."
            )
        else:
            lines.append("  Approve new tasks only in the browser or terminal.")
        if project.exclude.paths:
            lines.append("  Excluding " + ", ".join(project.exclude.paths))
        try:
            if trackers is not None and project.common_dir in trackers:
                provider = trackers[project.common_dir]
            else:
                provider = tracker(project, end=end) if project.root.is_dir() else project.provider
        except PERSONAL_ERRORS:
            lines.append("  Daily provider unavailable. Check .wade.yml.")
            provider = None
        if provider:
            scope = " ".join(f"{k}={v}" for k, v in provider.settings.items())
            ref = provider.api_token_env or ""
            lines.append(f"  Daily reads · {provider.name} {scope} {ref}".rstrip())
        if project.exclude.tasks or project.exclude.lists:
            lines.append(f"  Exclude tasks {project.exclude.tasks} · lists {project.exclude.lists}")
    if change.skill_targets is not None:
        requested = {s.directory for s in change.skill_targets}
        lines += [
            f"Remove unchanged WADE skills from {old.directory}"
            for old in change.before.skills
            if old.directory not in requested
        ]
    if change.skill_targets:
        lines.append("Personal WADE skill · ask, status, today, next and standup across projects.")
        lines += [f"  {target.host} · {target.directory}" for target in change.skill_targets]
        lines.append("Works with hooks off. The tool sees requested task and PR details.")
    if change.refresh_hosts:
        wanted = {item.file for item in change.after.installed}
        lines.extend(
            f"Remove WADE activity hooks from {item.file}"
            for item in change.before.installed
            if item.file not in wanted
        )
    if change.refresh_hosts and change.after.installed:
        lines += [
            "Tools send local events to WADE. Only registered work is recorded.",
            "~/.wade/personal stores times, Git identity, paths, task and PR metadata. "
            "No file contents or commands.",
            *(f"  {item.host} · {item.file}" for item in change.after.installed),
            "Reload your tools and check host permissions. Use wade activity off to stop.",
        ]
        if any(item.host == "codex" for item in change.after.installed):
            lines.append("Review new or changed WADE hooks in Codex Settings → Hooks or /hooks.")
    return lines


@contextmanager
def _idle(change: PersonalChange) -> Iterator[None]:
    """No browser action can start while its repository leaves the registry."""
    kept = {p.common_dir for p in change.after.projects}
    gone = sorted({p.common_dir for p in change.before.projects} - kept)
    with ExitStack() as held:
        home = Path.home()
        if gone:
            held.enter_context(jobs.launching(home))
        for common in gone:
            if common != home and common.is_dir():
                # Where WADE cannot write a lock, it cannot start an action either.
                with suppress(StateFileUnsafeError):
                    held.enter_context(jobs.launching(common))
            if common.is_dir():
                _check_idle(common)
        yield


def apply(
    change: PersonalChange,
    *,
    command: list[str],
    confirm: bool,
    group: Group | None = None,
    report_coverage_failure: bool = False,
    verify: Callable[[], None] | None = None,
) -> tuple[str, ...]:
    """`group` is an approved project that the new repositories join at the same moment."""
    if confirm and not confirm_action("Apply this personal setup?", shlex.join(["wade", *command])):
        raise PersonalError("No changes made.")
    notices = list(change.notices)
    before, after = ({p.common_dir for p in r.projects} for r in (change.before, change.after))
    with _idle(change), registry_lock(), ExitStack() as enrolling:
        if change.before != registry():
            raise PersonalError("Registration changed. Repeat the command.")
        from wade.services.delivery.records import claim_lock

        for common in sorted(after - before):
            enrolling.enter_context(claim_lock(common))
            if _busy_delivery(common):
                raise PersonalError(
                    "A delivery is still running here. Finish it before registering the checkout."
                )
        with jobs.uninterrupted():
            # An earlier attempt could have failed to clear these. They must not come back.
            repo_groups.forget(after - before)
            new = [p.common_dir for p in change.after.projects if p.common_dir not in before]
            if verify and not group:
                verify()
            with repo_groups.joining(group, new, verify=verify) if group else nullcontext():
                # Stop observing immediately on opt-out even if a host file is unreadable.
                published = change.after.model_copy(update={"installed": change.before.installed})
                try:
                    save_registry(published)
                except PersonalError:
                    if not report_coverage_failure or registry() != published:
                        raise
                    notices.append(
                        "Registration is visible. The directory sync could not be confirmed."
                    )
            try:
                _install(change, notices)
            except (ValueError, OSError):
                if not report_coverage_failure:
                    raise
                notices.append(
                    "Registration was saved, but activity or skill setup could not finish. "
                    "Repeat wade repo add for the affected repositories to repair coverage."
                )
            try:
                repo_groups.forget(before - after)
            except (ValueError, OSError) as exc:
                # A damaged list of projects must not keep a repository registered.
                notices.append(str(exc))
    return tuple(notices)


def _install(change: PersonalChange, notices: list[str]) -> None:
    before = {row.file: row for row in change.before.installed}
    after = {row.file: row for row in change.after.installed}
    installed: list[HostInstall] = []
    for file in sorted(before.keys() | after.keys()):
        old, new = before.get(file), after.get(file)
        try:
            if old != new or change.refresh_hosts:
                personal_hooks.update_host(old, new)
            if new:
                installed.append(new)
        except (ValueError, OSError) as exc:
            notices.append(f"{file} · {exc}")
            if old:
                installed.append(old)
    skills = change.before.skills
    if change.skill_targets is not None:
        skills = personal_skills.reconcile(skills, change.skill_targets, notices)
    save_registry(change.after.model_copy(update={"installed": tuple(installed), "skills": skills}))
