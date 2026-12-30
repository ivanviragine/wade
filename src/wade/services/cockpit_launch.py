"""Start a task or deliver existing work from the page. The job decides everything again."""

from __future__ import annotations

import shlex
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.config.recipes import recipe_names
from wade.git.checkout import checkout_locations, origin_repository
from wade.models.activity import Registration
from wade.models.cockpit import Operation, Overview
from wade.models.cockpit_launch import (
    LAUNCH,
    Adoption,
    AdoptionHelp,
    AdoptionView,
    LaunchView,
    Listed,
    Move,
    NewTask,
    ReadAdoption,
    ReadChanges,
    ReadLaunch,
    Ready,
    Selected,
    StartAdoption,
    StartTask,
)
from wade.models.job import Fact, JobRequest
from wade.models.launch import ExistingWork, LaunchChoice
from wade.models.reading import Patches
from wade.models.recipe import DeliveryTarget, Preview, ResolvedRecipe
from wade.models.run import Reply
from wade.services import (
    associations,
    cockpit_actions,
    cockpit_targets,
    daily_views,
    delivery_preview,
    jobs,
    launch_options,
    patches,
    personal,
    task_status,
)
from wade.services.cockpit_targets import Offered
from wade.services.delivery import adoption, flow, gates, summary, workflow
from wade.services.delivery.records import DeliveryError
from wade.services.personal import PersonalError
from wade.services.project_setup import resolve_target
from wade.ui.console import literal

_CHANGED = "This work changed since you read it. Read it again before delivering it."
_SHOWN = 200  # Longer lists stay in the patch command.


def _view(target: DeliveryTarget, recipe: ResolvedRecipe, preview: Preview | None) -> LaunchView:
    """`preview` is missing while adoption still has to create the task."""
    offer = launch_options.offered(target, recipe)
    names = (recipe.name, *recipe_names(target.config))
    label = (preview.custom_id or preview.key.task_id) if preview else None
    return LaunchView(
        recipe=recipe.name,
        recipes=tuple(dict.fromkeys(names)),
        use_brief=recipe.planning == "brief",
        may_skip_plan=offer.may_skip_plan,
        moves=tuple(
            Move(
                action=action,
                text=literal(task_status.describe_move(target, action, label)),
                automatic=action in offer.automatic,
            )
            for action in offer.moves
        ),
        reviewers=offer.reviewers,
        warnings=offer.warnings,
        stages=workflow.draw(target.config, recipe),
        facts=summary.facts(preview) if preview else (),
    )


def _preview(task: Selected, choice: ReadLaunch | LaunchChoice) -> Preview:
    preview = delivery_preview.preview(
        task.project.root, task.key.task_id, recipe=choice.recipe, use_brief=choice.use_brief
    )
    if preview.key != task.key or (task.list_id and preview.list_id != task.list_id):
        raise DeliveryError(
            "The project and daily trackers disagree. Check the task before starting."
        )
    planned = None if choice.use_brief else task.accepted
    if planned and cockpit_actions.plan_digest(preview.plan) != planned:
        raise DeliveryError("Another plan for this task is newer. Start from that one, or Today.")
    return preview


def _flags(choice: LaunchChoice) -> list[str]:
    """What the terminal needs to offer the same launch. Optional actions are chosen there."""
    args = ["--recipe", choice.recipe] if choice.recipe else []
    if choice.use_brief:
        args.append("--use-brief")
    if choice.reviewers or choice.moves is not None:
        args.append("--edit")
    return args


def _first(choice: LaunchChoice) -> str:
    """A command cannot carry these. Its own list starts from the project's rules."""
    if not choice.reviewers and choice.moves is None:
        return ""
    return "Choose the optional actions again there."


def _start(task: Selected, choice: LaunchChoice) -> Ready:
    plain = choice == LaunchChoice()
    return Ready(
        request=JobRequest(
            kind="start",
            registration=task.project,
            task=task.key,
            custom_id=task.custom_id,
            list_id=task.list_id,
            choice=None if plain else choice,
            accepted=task.accepted,
        ),
        label="Start task",
        subject=task.subject,
        work=task.work,
        command=shlex.join(["cd", "--", str(task.project.root)])
        + " && "
        + shlex.join(["wade", "implement", *_flags(choice), "--", task.key.task_id]),
        first=_first(choice),
    )


def _existing(views: tuple[Overview, ...], name: str) -> Operation:
    """Only the checkout or the PR on a card that offered this."""
    op = cockpit_targets.clicked(views, name)
    if not op or op.control.kind != "adopt":
        raise PersonalError("Work changed. Refresh before delivering it.")
    return op


def _source(op: Operation, request: Adoption, seen: str = "") -> ExistingWork:
    """The checkout's own path, or the project with an exact PR. Neither comes from the page."""
    project = op.work.registrations[op.control.project]
    path: Path = project.root
    number = None
    key = None
    if op.control.row is not None:
        # Adoption finds an open PR for this branch by itself.
        row = op.work.local[op.control.row]
        if not personal.visible_worktree(project, row.location):
            raise PersonalError(_CHANGED)
        path = row.location.path
    else:
        pull = cockpit_actions.adoption_pull(op.work, op.control.project)
        if not pull:
            raise PersonalError(_CHANGED)
        if pull.key.repository != origin_repository(path):
            raise PersonalError("This PR belongs to another repository.")
        number, key = pull.key.number, pull.key
    return ExistingWork(
        path=path, pr=number, pull=key, task=request.task, title=request.title, seen=seen
    )


def _permit(project: Registration, preview: Preview) -> None:
    """The page also honors filters in this checkout that its base does not have yet."""
    rules = personal.exclusions(project)
    if not associations.allowed(preview.key, preview.custom_id, preview.list_id, rules):
        raise DeliveryError("This task is excluded.")


def _inspect(
    project: Registration,
    source: ExistingWork,
    recipe: str | None,
    use_brief: bool,
    *,
    diff: bool = False,
) -> adoption.Offer:
    return adoption.inspect(
        source.path,
        source.task,
        pr=source.pr,
        base=None,
        title=source.title,
        recipe=recipe,
        use_brief=use_brief,
        diff=diff,
        extra=personal.exclusions(project),
    )


def _seen(offer: adoption.Offer) -> str:
    """The commits, files, base and task the developer read. The recipe can still change."""
    return gates.digest(
        offer.origin,
        offer.changes.material.model_dump_json(),
        offer.pull.key.model_dump_json() if offer.pull else None,
        offer.pull.head if offer.pull else None,
        offer.target.base,
        offer.target.revision,
        offer.task.scope_digest if offer.task else None,
        offer.task.key.model_dump_json() if offer.task else None,
        offer.proposed.model_dump_json() if offer.proposed else None,
    )


def _adopt_command(source: ExistingWork, *flags: str) -> str:
    args = ["wade", "adopt", *flags]
    if source.pr:
        args += ["--pr", str(source.pr)]
    if source.title:
        args += ["--title", source.title]
    if source.task:
        args += ["--", source.task]
    return shlex.join(["cd", "--", str(source.path)]) + " && " + shlex.join(args)


def _listed(entries: Sequence[str]) -> Listed:
    return Listed(total=len(entries), shown=tuple(entries[:_SHOWN]))


def _read_adoption(op: Operation, request: ReadAdoption) -> AdoptionView | AdoptionHelp:
    source = _source(op, request)
    project = op.work.registrations[op.control.project]
    try:
        offer = _inspect(project, source, request.recipe, request.use_brief)
    except (DeliveryError, ConfigError) as exc:
        # For example a PR that closes an issue, or a default recipe that needs a test writer.
        names = recipe_names(resolve_target(source.path).config)
        return AdoptionHelp(problem=str(exc)[:1200], recipes=tuple(names))
    changes, item = offer.changes, offer.proposed
    place = changes.material.source
    task = offer.task
    return AdoptionView(
        seen=_seen(offer),
        project=op.control.project,
        branch=place.branch,
        head=place.head or "",
        base=offer.target.base,
        pr=offer.pull.url if offer.pull else None,
        published_only=changes.material.remote_only,
        commits=_listed(changes.commits),
        paths=_listed(changes.paths),
        uncommitted=_listed(changes.working),
        stat=changes.stat.splitlines()[-1].strip() if changes.stat else "",
        task=f"{task.custom_id or task.key.task_id} · {task.task.title}" if task else None,
        proposed=NewTask(destination=item.destination, title=item.title, body=item.body)
        if item
        else None,
        launch=_view(offer.target, offer.recipe, task),
    )


def _read_changes(op: Operation, request: ReadChanges) -> Patches:
    source = _source(op, request)
    project = op.work.registrations[op.control.project]
    offer = _inspect(project, source, request.recipe, request.use_brief, diff=True)
    return patches.parse(offer.changes.patch or "")


def _adopt(op: Operation, request: StartAdoption) -> Ready:
    source = _source(op, request, request.seen)
    project = op.work.registrations[op.control.project]
    offer = _inspect(project, source, request.choice.recipe, request.choice.use_brief)
    if offer.pull:
        source = source.model_copy(update={"pull": offer.pull.key})
    task = offer.task
    return Ready(
        request=JobRequest(
            kind="adopt",
            registration=project,
            task=task.key if task else None,
            custom_id=task.custom_id if task else None,
            list_id=task.list_id if task else None,
            source=source,
            choice=request.choice,
        ),
        label="Deliver this work",
        subject=daily_views.subject(op.work.only(project.alias)),
        work=cockpit_actions.address(op.work),
        command=_adopt_command(source, *_flags(request.choice)),
        first=_first(request.choice),
    )


def respond(
    views: tuple[Overview, ...], offered: Offered, body: bytes, *, offline: bool
) -> LaunchView | AdoptionView | AdoptionHelp | Patches | Ready:
    try:
        request = LAUNCH.validate_json(body)
    except ValidationError:
        raise ConfigError("Check these choices and try again.") from None
    if offline:
        raise ConfigError("Run wade ui online to start work.")
    if isinstance(request, ReadAdoption):
        return _read_adoption(_existing(views, request.target), request)
    if isinstance(request, ReadChanges):
        return _read_changes(_existing(views, request.target), request)
    if isinstance(request, StartAdoption):
        return _adopt(_existing(views, request.target), request)
    task = cockpit_targets.pick(offered, views, request.target, "start")
    if isinstance(request, StartTask):
        return _start(task, request.choice)
    preview = _preview(task, request)
    return _view(preview.target, preview.recipe, preview)


# Everything below runs in the job.


def _launch(
    target: JobRequest,
    preview: Preview,
    *,
    args: list[str],
    found: tuple[Fact, ...] = (),
    adopted: adoption.Offer | None = None,
) -> Reply:
    """The same approval as the CLI, with the developer's choices beside it."""
    _permit(target.registration, preview)
    choice = target.choice or LaunchChoice()
    moves = launch_options.accept(launch_options.offered(preview.target, preview.recipe), choice)
    extra = launch_options.included(preview, moves, choice.reviewers)
    jobs.show(
        (*found, *summary.facts(preview), *extra),
        workflow.draw(preview.target.config, preview.recipe),
    )
    return flow.start(
        target.source.path if target.source else target.registration.root,
        preview,
        continuation=shlex.join(args),
        status_actions=moves,
        adopted=adopted,
        request_review=bool(choice.reviewers),
    )


def _text(entries: Sequence[str]) -> str:
    more = len(entries) - _SHOWN
    lines = [literal(entry) for entry in entries[:_SHOWN]]
    return "\n".join(lines + ([f"… and {more} more"] if more > 0 else []))


def _found(offer: adoption.Offer) -> tuple[Fact, ...]:
    changes = offer.changes
    place = changes.material.source
    head = (place.head or "")[:10]
    copies = "Use only the published PR. Local edits stay in their checkout."
    if not changes.material.remote_only:
        copies = "Copy the final files. Leave the original checkout and staging as they are."
    lines = {
        "Existing work": f"{place.branch or 'detached work'} at {head} into {offer.target.base}",
        "Copy": copies,
        "Commits": _text(changes.commits),
        "Files": _text(changes.paths),
        "Uncommitted": _text(changes.working),
        "Existing PR": offer.pull.url if offer.pull else "",
    }
    return tuple(Fact(label=label, value=value) for label, value in lines.items() if value)


def _deliver(target: JobRequest) -> Reply:
    source, choice = target.source, target.choice or LaunchChoice()
    assert source
    if checkout_locations(source.path)[1] != target.registration.common_dir:
        raise DeliveryError(_CHANGED)
    offer = _inspect(target.registration, source, choice.recipe, choice.use_brief)
    if source.pull is not None and (not offer.pull or offer.pull.key != source.pull):
        raise DeliveryError(_CHANGED)
    with adoption.reserve_pull(offer):
        if branch := offer.changes.material.source.branch:
            jobs.on_branch(branch)
        found = _found(offer)
        if _seen(offer) != source.seen:
            found += (
                Fact(
                    label="Changed since preview", value=offer.changes.stat or offer.target.revision
                ),
            )
        preview = offer.task
        if item := offer.proposed:
            # Refuse an outdated choice before the tracker gets a task for it.
            launch_options.accept(launch_options.offered(offer.target, offer.recipe), choice)
            new = f"{literal(item.title)}\n{item.body}"
            jobs.show((*found, Fact(label="New task", value=new)))
            key = adoption.create(
                offer, recipe=choice.recipe, use_brief=choice.use_brief, edit=False
            )
            if not key:
                raise jobs.DeclinedError("No task created. Your work stays as it is.")
            preview = adoption.existing_work(
                delivery_preview.preview(
                    source.path,
                    key.task_id,
                    base=offer.target.base,
                    external=offer.target.external,
                    recipe=choice.recipe,
                    use_brief=choice.use_brief,
                )
            )
        assert preview
        pr = ["--pr", str(source.pr)] if source.pr else []
        args = ["wade", "adopt", *pr, *_flags(choice), "--", preview.key.task_id]
        return _launch(target, preview, args=args, found=found, adopted=offer)


def _begin(target: JobRequest) -> Reply:
    assert target.task
    task = Selected(
        project=target.registration,
        key=target.task,
        custom_id=target.custom_id,
        list_id=target.list_id,
        subject="",
        work="",
        accepted=target.accepted,
    )
    choice = target.choice or LaunchChoice()
    args = ["wade", "implement", *_flags(choice), "--", target.task.task_id]
    return _launch(target, _preview(task, choice), args=args)


def perform(target: JobRequest) -> str:
    """Use the same launch checks, confirmations and controller as the CLI."""
    cockpit_actions.verify_registration(target.registration)
    reply = _deliver(target) if target.source else _begin(target)
    return cockpit_actions.settle(target.registration, reply)
