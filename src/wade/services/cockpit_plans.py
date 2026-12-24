"""Plans in the browser. Reads stay local where they can, and every change runs as a job."""

from __future__ import annotations

import hashlib
import shlex
from collections.abc import Callable
from functools import cache

from pydantic import ValidationError

from wade.config.loader import ConfigError
from wade.config.recipes import recipe_names, resolve_recipe
from wade.git.checkout import origin_repository, snapshot
from wade.git.delivery import origin_fingerprint
from wade.models.activity import Exclusions, Registration
from wade.models.cockpit_launch import Ready, Selected
from wade.models.cockpit_plans import (
    REQUEST,
    ContinuePlan,
    ListPlans,
    PlanAction,
    PlanForm,
    PlanList,
    PlanningRecipe,
    PlanPage,
    PlanRow,
    PlanState,
    PlanTask,
    PublishPlan,
    ReadForm,
    ReadPlan,
    RevisePlan,
    StartPlan,
)
from wade.models.config import ProviderID
from wade.models.continuity import TaskKey
from wade.models.job import Fact, PlanOperation
from wade.models.plan_bundle import PlanMember
from wade.models.planning import PlanOrder
from wade.models.run import PlanInput, PlanOffer, PlanRun, ProposedTask
from wade.models.task import format_task_ref
from wade.services import (
    cockpit_actions,
    delivery_preview,
    jobs,
    personal,
)
from wade.services.cockpit_targets import Offered, place, places
from wade.services.delivery import (
    comitia,
    plan_input,
    plan_session,
    planning,
    records,
    summary,
)
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import SETUP_ERRORS, resolve_target, target_exclusions

_CHANGED = "This plan changed. Read it again before continuing."
Picker = Callable[[str], Selected]


def _title(plan: PlanRun) -> str:
    if len(plan.tasks) == 1 and not plan.task:
        return plan.tasks[0].title
    return plan.brief.strip().split("\n", 1)[0][:160]


def _state(plan: PlanRun) -> PlanState:
    if plan.publication:
        return "published" if plan.publication.complete else "publishing"
    if plan.phase == "submitted":
        return "planning"
    return plan.phase


def _base_rules(project: Registration) -> Callable[[str], Exclusions]:
    """From the last fetch. An online read of one plan checks the bases again."""
    return cache(
        lambda base: target_exclusions(project.root, project.common_dir, base, offline=True)
    )


def _visible(
    plan: PlanRun, rules: Exclusions, base_rules: Callable[[str], Exclusions]
) -> bool | None:
    """What this computer knows. None leaves the answer to the tracker or a newer base."""
    unknown = False
    for base in delivery_preview.plan_bases(plan):
        try:
            rules = personal.combine(rules, base_rules(base))
        except SETUP_ERRORS:
            unknown = True
    visible = delivery_preview.plan_visible(plan, rules)
    return None if unknown and visible else visible


def rows(repo: str | None) -> PlanList:
    """Local records only. A title waits when just the tracker can check your filters."""
    found, known = [], places(repo)
    for project in known:
        try:
            origin = origin_fingerprint(project.root)
            rules = personal.exclusions(project)
            plans = records.plans(project.common_dir)
        except (ValueError, OSError):
            continue  # Today reports an unreadable repository or filter.
        base_rules = _base_rules(project)
        for plan in plans:
            if plan.inline or plan.origin != origin or plan.root != project.root:
                continue
            visible = _visible(plan, rules, base_rules)
            if visible is False:
                continue
            found.append(
                PlanRow(
                    project=project.alias,
                    id=plan.id,
                    title=_title(plan) if visible else None,
                    updated=plan.updated,
                    state=_state(plan),
                    tasks=len(plan.tasks),
                )
            )
    found.sort(key=lambda row: row.updated, reverse=True)
    return PlanList(plans=tuple(found), projects=tuple(p.alias for p in known))


def _saved(project: Registration, plan_id: str, *, offline: bool) -> PlanRun:
    plan = planning.existing(project.root, plan_id)
    visible = _visible(plan, personal.exclusions(project), _base_rules(project))
    if plan.root != project.root or visible is False:
        raise ConfigError("A task in this plan is excluded.")
    if offline:
        if not visible:
            raise ConfigError("Run wade ui online to check this plan against your filters.")
    else:
        delivery_preview.check_visibility(plan)
    return plan


def _offers(plan: PlanRun) -> tuple[PlanAction, ...]:
    if plan.inline or (plan.publication and plan.publication.complete):
        return ()
    if plan.publication:
        return ("publish",)  # The approved offer continues. Nothing in it can change now.
    if plan.phase == "ready":
        return ("publish", "revise")
    return ("continue", "revise")


def _members(project: Registration, plan: PlanRun, offered: Offered) -> tuple[PlanTask, ...]:
    if not plan.bundle:
        return ()
    progress, provider = plan.publication, plan.target.config.provider.name
    started = {run.preview.key for run in records.history(plan.common)}
    keys: dict[str, TaskKey] = {name: item.task for name, item in plan.accepted.items()}
    if progress:
        keys |= progress.created
    text = {member.filename: member.markdown for member in plan.bundle.plans}
    found = []
    for item in plan.tasks:
        key = keys.get(item.filename)
        draft = progress.drafts.get(item.filename) if progress else None
        ready = _startable(plan, item.filename) and key not in started
        found.append(
            PlanTask(
                filename=item.filename,
                title=item.title,
                complexity=item.complexity,
                base=item.base,
                depends_on=item.depends_on,
                markdown=text[item.filename],
                task=format_task_ref(key.task_id, provider) if key else None,
                draft=f"https://{draft.pr.repository}/pull/{draft.pr.number}" if draft else None,
                after=tuple(
                    format_task_ref(keys[name].task_id, provider)
                    for name in item.depends_on
                    if name in keys
                ),
                target=offered.add(_member(project, plan, item)) if ready else None,
            )
        )
    return tuple(found)


def _member(project: Registration, plan: PlanRun, item: ProposedTask) -> Selected:
    accepted = plan.accepted[item.filename]
    task = accepted.task
    return Selected(
        project=project,
        key=task,
        custom_id=accepted.custom_id,
        list_id=None,  # Read when the developer uses it. The task can move until then.
        subject=f"{format_task_ref(task.task_id, plan.target.config.provider.name)} · {item.title}",
        work=cockpit_actions.task_address(task),
        accepted=cockpit_actions.plan_digest(accepted),
    )


def _startable(plan: PlanRun, filename: str) -> bool:
    """A reviewed plan for one existing task needs no publication. A split needs all of it."""
    return (
        not plan.inline
        and plan.phase == "ready"
        and filename in plan.accepted
        and (plan.publication is None or plan.publication.complete)
    )


def page(repo: str | None, offered: Offered, request: ReadPlan, *, offline: bool) -> PlanPage:
    project = place(repo, request.project)
    plan = _saved(project, request.plan, offline=offline)
    history = []
    for attempt in plan.attempts:
        who = attempt.participant.tool if attempt.participant else ""
        stage = attempt.stage.replace("_", " ").capitalize()
        history.append(" · ".join(filter(None, (stage, who, attempt.outcome.replace("_", " ")))))
    return PlanPage(
        project=project.alias,
        id=plan.id,
        updated=plan.updated,
        title=_title(plan),
        state=_state(plan),
        brief=plan.brief,
        base=plan.target.base,
        recipe=plan.recipe.name,
        review=summary.review(plan.recipe.plan_review),
        feedback=plan.feedback,
        note=plan.explanation,
        approach=plan.approach,
        checkout=str(plan.checkout),
        tasks=_members(project, plan, offered),
        history=tuple(history),
        discussion=tuple(
            line
            for attempt in plan.attempts
            for line in comitia.describe(attempt, plan.checkout, findings=True)
        ),
        offers=_offers(plan),
        drafts=plan.publication.offer.drafts
        if plan.publication
        else origin_repository(plan.root) is not None,
        delivery=plan.inline,
    )


def _task(pick: Picker, project: Registration, name: str) -> Selected:
    """Only a task that the server showed can be planned by a click."""
    task = pick(name)
    if task.project != project:
        raise ConfigError("Refresh this task first.")
    return task


def form(repo: str | None, pick: Picker, request: ReadForm) -> PlanForm:
    """The choices this repository offers for a new plan, read from its base branch."""
    project = place(repo, request.project)
    task = _task(pick, project, request.task) if request.task else None
    target = resolve_target(project.root, explicit=task.base if task else None)
    recipes = []
    for name in recipe_names(target.config):
        try:
            choice = resolve_recipe(target.config, None, explicit=name, plan_requested=True)
        except ConfigError:
            continue  # For example pr-only, which never plans.
        if choice.planner:
            recipes.append(
                PlanningRecipe(
                    name=name,
                    planner=summary.person(choice.planner),
                    review=summary.review(choice.plan_review),
                )
            )
    try:
        panel = bool(comitia.executable())
    except DeliveryError:
        panel = False
    return PlanForm(
        project=project.alias,
        task=task.subject if task else None,
        base=target.base,
        tracker=str(target.config.provider.name),
        recipe=None if task else resolve_recipe(target.config, None, plan_requested=True).name,
        recipes=tuple(recipes),
        comitia=panel,
        drafts=origin_repository(project.root) is not None,
    )


def _imported(text: str) -> PlanInput:
    try:
        return plan_input.read([], stdin=text)
    except ValidationError:
        raise ConfigError("Check the pasted plan. It is not a plan WADE can read.") from None


def _start(repo: str | None, pick: Picker, request: StartPlan) -> Ready:
    project = place(repo, request.project)
    task = _task(pick, project, request.task) if request.task else None
    if not task and not request.brief.strip() and not request.text:
        raise ConfigError("Describe what this plan should accomplish.")
    supplied = _imported(request.text) if request.text else None
    options = tuple(option.strip() for option in request.options if option.strip())
    order = PlanOrder(
        issue=task.key.task_id if task else None,
        brief="" if task else request.brief.strip(),
        base=request.base or (task.base if task else None),
        recipe=request.recipe,
        options=options,
        supplied=supplied,
        publish=request.publish or request.drafts,
        drafts=request.drafts,
    )
    subject = request.brief.strip().split("\n", 1)[0][:160]
    if task:
        subject = task.subject
    elif not subject and supplied:
        subject = plan_input.parse(supplied.bundle.plans[0]).title
    return _bind(
        project,
        order,
        label="Plan",
        subject=subject,
        task=task,
    )


def _list_id(plan: PlanRun, key: TaskKey) -> str | None:
    """Where the task is now. A filter added later still applies to its running action."""
    if key.provider != ProviderID.CLICKUP:
        return None
    checkout = snapshot(plan.root).checkout
    return delivery_preview.resolve_task(checkout, plan.target.config, key.task_id)[3]


def _bind(
    project: Registration,
    order: PlanOrder,
    *,
    label: str,
    subject: str,
    task: Selected | None = None,
    plan: PlanRun | None = None,
) -> Ready:
    content = order.model_dump_json()
    command = shlex.join(["cd", "--", str(project.root)]) + " && " + plan_session.command(order)
    limit = plan.permission if plan and order.publish else None
    owner = plan or task
    list_id = task.list_id if task else None
    return Ready(
        request=PlanOperation(
            registration=project,
            order=hashlib.sha256(content.encode()).hexdigest(),
            task=plan.task if plan else task.key if task else None,
            custom_id=owner.custom_id if owner else None,
            list_id=_list_id(plan, plan.task) if plan and plan.task else list_id,
            plan_id=plan.id if plan else None,
            updated=plan.updated if plan else None,
        ),
        material=content,
        label=label,
        subject=subject,
        work=task.work if task else "",
        command="" if order.supplied else command,
        first=f"You already approved up to {limit.limit} tasks there, so it may not ask again."
        if limit
        else "",
    )


def _edited(plan: PlanRun, request: RevisePlan) -> PlanInput:
    """Rebuild the whole bundle from the page. An untouched plan keeps every field."""
    if not plan.bundle:
        if not request.text or request.members:
            raise ConfigError("Paste a plan first.")
        return _imported(request.text)
    edits = {edit.filename: edit for edit in request.members}
    if request.text or len(edits) != len(request.members):
        raise ConfigError(_CHANGED)
    if edits.keys() != {member.filename for member in plan.bundle.plans}:
        raise ConfigError(_CHANGED)
    members = []
    for member in plan.bundle.plans:
        text = edits[member.filename].markdown
        if text != member.markdown:
            # A prerequisite list in the text wins, also when the developer removed it.
            before, after = (
                "depends on" in plan_input.parse(m).sections
                for m in (member, PlanMember(filename=member.filename, markdown=text))
            )
            kept = member.depends_on if not before and not after else ()
            member = PlanMember(filename=member.filename, markdown=text, depends_on=kept)
        members.append(member)
    try:
        source = PlanInput(
            bundle=plan.bundle.model_copy(update={"plans": tuple(members)}),
            explanation=request.note.strip(),
        )
        changes = [f"{e.filename}={e.complexity}" for e in request.members if e.complexity]
        result = plan_input.normalize(plan_input.estimates(source, changes))
    except ValidationError as exc:
        raise ConfigError(exc.errors(include_input=False)[0]["msg"]) from None
    if result.bundle == plan.bundle and result.explanation == plan.explanation:
        raise ConfigError("Nothing changed. Edit the plan or answer the reviewer first.")
    return result


def _change(repo: str | None, request: ContinuePlan | RevisePlan | PublishPlan) -> Ready:
    project = place(repo, request.project)
    plan = _saved(project, request.plan, offline=False)
    if plan.updated != request.updated:
        raise ConfigError(_CHANGED)
    if request.action not in _offers(plan):
        raise ConfigError("This plan is past that step. Read it again.")
    order = PlanOrder(resume=plan.id)
    label = "Continue planning"
    if isinstance(request, RevisePlan):
        label = "Review the changed plan"
        order = order.model_copy(update={"supplied": _edited(plan, request)})
    elif isinstance(request, PublishPlan):
        drafts = plan.publication.offer.drafts if plan.publication else request.drafts
        label = "Resume publication" if plan.publication else "Create tasks"
        order = order.model_copy(update={"publish": True, "drafts": drafts})
    return _bind(project, order, label=label, subject=_title(plan), plan=plan)


def respond(
    repo: str | None, offered: Offered, pick: Picker, body: bytes, *, offline: bool
) -> PlanList | PlanPage | PlanForm | Ready:
    try:
        request = REQUEST.validate_json(body)
    except ValidationError:
        raise ConfigError("Check the plan's fields and try again.") from None
    if isinstance(request, ListPlans):
        return rows(repo)
    if isinstance(request, ReadPlan):
        return page(repo, offered, request, offline=offline)
    if offline:
        raise ConfigError("Run wade ui online to plan or start work.")
    if isinstance(request, ReadForm):
        return form(repo, pick, request)
    if isinstance(request, StartPlan):
        return _start(repo, pick, request)
    return _change(repo, request)


def perform(op: PlanOperation) -> str:
    """Runs in the job. The CLI's own rules decide what happens and what still needs approval."""
    project = op.registration
    cockpit_actions.verify_registration(project)
    order = PlanOrder.model_validate_json(jobs.material(op.order))
    session = plan_session.prepare(project.root, order)
    plan = session.plan
    if op.updated and plan.updated != op.updated:
        raise DeliveryError(_CHANGED)
    if plan.task != op.task:
        raise DeliveryError(
            "The project and daily trackers disagree. Check the task before planning."
        )
    jobs.show(summary.plan_facts(session.display))

    def present(plan: PlanRun, offer: PlanOffer) -> None:
        reviewed = "reviewed" if plan.recipe.plan_review else "ready, without a plan review"
        jobs.show((Fact(label="Plan", value=reviewed), *summary.offer_facts(plan, offer)))

    plan = plan_session.execute(
        session, plan_session.command(order), present, require_confirmation=True
    )
    if session.declined:
        raise jobs.DeclinedError("No tasks created. The plan stays on this computer.")
    if plan.phase != "ready":
        return plan.feedback or "The plan is saved. Continue it when you are ready."
    if plan.publication:
        return "Tasks created. Start them from the plan."
    return "Plan reviewed." if plan.recipe.plan_review else "Plan ready. Its recipe skips review."
