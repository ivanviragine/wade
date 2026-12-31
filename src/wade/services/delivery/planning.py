"""Plan a brief or an existing task, with one handoff and one review allowance."""

from __future__ import annotations

import hashlib
import shlex
from pathlib import Path
from uuid import uuid4

from wade.config.recipes import resolve_recipe
from wade.git import candidate, delivery_work
from wade.git.checkout import checkout_locations, primary_checkout, snapshot
from wade.git.delivery import origin_fingerprint
from wade.git.worktree import create_detached_worktree
from wade.models.plan_bundle import PlanBundle, PlanMember
from wade.models.recipe import AcceptedPlan, DeliveryTarget, Preview
from wade.models.run import Attempt, Authorization, PlanInput, PlanRun, Reply, Run
from wade.services import (
    approval,
    delivery_preview,
    jobs,
    knowledge_proposals,
    personal,
    requirements,
)
from wade.services.continuity import task_key
from wade.services.delivery import (
    comitia,
    gates,
    plan_input,
    plan_runtime,
    preparation,
    records,
    refresh,
    runtime,
)
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import SETUP_ERRORS, resolve_target
from wade.utils.filelock import file_lock
from wade.utils.templates import load_prompt_template


def prepare(
    path: Path,
    *,
    issue: str | None,
    brief: str,
    base: str | None,
    recipe: str | None,
    supplied: PlanInput | None,
    options: tuple[str, ...] = (),
) -> PlanRun:
    options = tuple(s.strip() for s in options)
    if options and (
        supplied
        or len(set(options)) < 2
        or len(set(options)) != len(options)
        or any(not s or not s.isprintable() for s in options)
    ):
        raise DeliveryError(
            "Use --discuss for at least two distinct single-line options, without --from."
        )
    root = primary_checkout(path)
    _, common = checkout_locations(root)
    if issue is not None and brief:
        raise DeliveryError("Choose an issue or a new brief.")
    if issue is not None:
        request = delivery_preview.preview(
            path, issue, base=base, recipe=recipe, plan_requested=True
        )
        plan = _existing(root, common, request)
    else:
        target = resolve_target(root, explicit=base)
        chosen = resolve_recipe(target.config, None, explicit=recipe, plan_requested=True)
        brief = brief.strip()
        if not brief and supplied:
            brief = "\n".join(plan_input.parse(p).title for p in supplied.bundle.plans)
        if not brief:
            raise DeliveryError("Give wade plan a brief, --issue or --from PLAN.md.")
        documents = requirements.read(root, target, brief)
        identity = uuid4().hex
        plan = PlanRun(
            id=identity,
            root=root,
            common=common,
            checkout=_location(root, identity),
            origin=origin_fingerprint(root),
            target=target,
            recipe=chosen,
            methods={},
            brief=brief,
            scope_digest=requirements.version(gates.digest(brief), documents),
            requirements=documents,
        )
    plan.options = options
    plan.methods = {
        name: preparation.method_text(root, plan.target.revision, method)
        for name, method in plan.target.config.methods
        if name in ("planner", "plan_cleanup", "plan_review")
        and preparation.needs_method(plan.recipe, name)
    }
    if supplied:
        plan.supplied = True
        plan_input.assign(plan, supplied)
    return plan


def _location(root: Path, identity: str) -> Path:
    return root.parent / f"{root.name}-plan-{identity[:12]}"


def _existing(root: Path, common: Path, request: Preview, run: Run | None = None) -> PlanRun:
    identity = run.id if run else uuid4().hex
    return PlanRun(
        id=identity,
        root=root,
        common=common,
        origin=origin_fingerprint(root),
        checkout=run.checkout if run else _location(root, identity),
        inline=run is not None,
        branch=run.branch if run else None,
        target=request.target,
        recipe=request.recipe,
        methods=run.methods if run else {},
        task=request.key,
        custom_id=request.custom_id,
        scope_digest=request.scope_digest,
        requirements=request.requirements,
        brief=f"{request.task.title}\n\n{request.task.body}",
    )


def existing(path: Path, identity: str) -> PlanRun:
    _, common = checkout_locations(path)
    result = records.plan(common, identity)
    if not result or result.origin != origin_fingerprint(path):
        raise DeliveryError("No saved plan with that ID for this origin.")
    return result


def save_refresh(plan: PlanRun, command: str | None) -> None:
    """Publish reopens the plan for each CLI answer. Keep each accepted change."""
    if not command or records.controller_alive(plan):
        return  # The active planner or publisher saves its own progress.
    with file_lock(plan.common / ".wade" / plan.id, create_parent=False):
        saved = existing(plan.root, plan.id)
        if saved.updated != plan.updated or records.controller_alive(saved):
            raise DeliveryError("The plan changed or is in use. Check progress before retrying.")
        records.save(plan)


def check_documents(plan: PlanRun, target: DeliveryTarget, command: str | None = None) -> None:
    """Refresh only documents on this base and keep the proposal itself."""
    for i, item in enumerate(plan.tasks):
        if item.base != target.base:
            continue
        current = requirements.refresh(plan.root, target, item.requirements)
        if requirements.version("", current) != requirements.version("", item.requirements):
            changes = requirements.changes(item.requirements, current)
            if not approval.confirm_action(
                f"Updated {item.filename} links.\n{changes}\nKeep this plan?",
                command or continuation(plan),
            ):
                raise DeliveryError("Requirements left unchanged. The plan is preserved.")
            updated = item.model_copy(update={"requirements": current})
            plan.tasks = (*plan.tasks[:i], updated, *plan.tasks[i + 1 :])
            plan.permission = None
            save_refresh(plan, command)


def update_brief(plan: PlanRun, target: DeliveryTarget, command: str | None = None) -> bool:
    brief = plan.brief
    if plan.task:
        provider = target.config.provider
        if task_key(snapshot(plan.root).checkout, provider, plan.task.task_id) != plan.task:
            raise DeliveryError("The planning tracker changed. Select the original project.")
        task = delivery_preview.read_task(
            plan.root,
            provider,
            plan.task,
            rules=personal.delivery_rules(plan.common, target.config.exclude),
        )
        brief = f"{task.title}\n\n{task.body}"
        docs = requirements.read(plan.root, target, task.body)
        digest = delivery_preview.scope_digest(task, docs)
    else:
        docs = requirements.refresh(plan.root, target, plan.requirements)
        digest = requirements.version(gates.digest(brief), docs)
    if digest == plan.scope_digest:
        return False
    changes = requirements.changes(plan.requirements, docs)
    if not approval.confirm_action(
        f"Brief or requirements changed.\n{refresh.compare(plan.brief, brief)}\n{changes}"
        "\nKeep this plan with the updated requirements, without previous review credit?",
        command or continuation(plan),
    ):
        raise DeliveryError("Requirements left unchanged. The plan is preserved.")
    plan.brief, plan.requirements, plan.scope_digest = brief, docs, digest
    plan.permission = None
    if plan.publication:
        assert plan.bundle
        plan.publication.offer = plan.publication.offer.model_copy(
            update={"content": gates.digest(plan.bundle.model_dump_json(), digest)}
        )
    save_refresh(plan, command)
    return True


def _verify(plan: PlanRun, *, sync: bool = False) -> None:
    if origin_fingerprint(plan.root) != plan.origin:
        raise DeliveryError("The planning origin changed. Recheck the project.")
    target = resolve_target(plan.root, explicit=plan.target.base, external=plan.target.external)
    update_brief(plan, target)
    check_documents(plan, target)
    for base in {item.base for item in plan.tasks if item.requirements} - {target.base}:
        check_documents(plan, resolve_target(plan.root, explicit=base))
    if target.revision != plan.target.revision or target.config_digest != plan.target.config_digest:
        changes = refresh.base_changes(plan.root, plan.target, target)
        if changes and not approval.confirm_action(
            f"Planning inputs changed.\n{changes}\nUse this version?", continuation(plan)
        ):
            raise DeliveryError("Planning inputs left unchanged. The proposal is preserved.")
        if sync or plan.checkout.exists():
            _unchanged(plan)
            if plan.target.revision != target.revision:
                delivery_work.advance_start(plan.checkout, plan.target.revision, target.revision)
        plan.target = target
        if changes:
            plan.permission = None


def _unchanged(plan: PlanRun) -> None:
    state = snapshot(plan.checkout)
    if (
        state.checkout.head != plan.target.revision
        or state.checkout.branch != plan.branch
        or state.checkout.common_dir != plan.common
        or state.checkout.path != plan.checkout
        or state.changes
    ):
        raise DeliveryError(f"The planning checkout changed. Inspect {plan.checkout}.")


def _can_focus(previous: Attempt, plan: PlanRun, members: dict[str, str]) -> bool:
    if (
        previous.focused
        or not previous.assessment
        or previous.outcome != "succeeded"
        or previous.base != plan.target.revision
        or previous.scope != requirements.plan_scope(plan)
        or members.keys() != plan.reviewed_members.keys()
    ):
        return False
    claims = [f for f in previous.assessment.findings if f.blocking]
    cited = {path for finding in claims for path in finding.paths}
    changed = {p for p in members if members[p] != plan.reviewed_members[p]}
    return bool(claims) and (len(members) == 1 or changed <= cited)


def reviewed(plan: PlanRun) -> bool:
    """Only grant reusable credit for a completed review of this exact bundle."""
    if not plan.bundle or not plan.recipe.plan_review:
        return False
    attempt = next((a for a in reversed(plan.attempts) if a.stage == "plan_review"), None)
    return bool(
        attempt
        and attempt.outcome == "succeeded"
        and attempt.assessment
        and attempt.assessment.covers_task
        and not attempt.incomplete
        and attempt.head == hashlib.sha256(plan.bundle.model_dump_json().encode()).hexdigest()
        and attempt.base == plan.target.revision
        and attempt.scope == requirements.plan_scope(plan)
        and attempt.explanation == plan.explanation
    )


def _requires_review(plan: PlanRun) -> bool:
    bases = {plan.target.base, *(item.base for item in plan.tasks)}
    return any(
        "plan_review" in resolve_target(plan.root, explicit=base).config.project.required_reviews
        for base in bases
    )


def _review(plan: PlanRun) -> str | None:
    """Return blockers, an empty string on success or None while waiting for a round."""
    choice = plan.recipe.plan_review
    if not choice:
        return ""
    assert plan.bundle
    content = plan.bundle.model_dump_json()
    digest = hashlib.sha256(content.encode()).hexdigest()
    brief = requirements.plan_material(plan)
    attempts = [a for a in plan.attempts if a.stage == "plan_review" and a.outcome != "cancelled"]
    previous = attempts[-1] if attempts else None
    members = {p.filename: gates.digest(p.model_dump_json()) for p in plan.bundle.plans}
    if (
        previous
        and previous.head == digest
        and previous.assessment
        and (
            previous.outcome == "succeeded"
            or (previous.incomplete and not previous.retry_requested)
        )
        and previous.explanation == plan.explanation
        and previous.base == plan.target.revision
        and previous.scope == requirements.plan_scope(plan)
    ):
        result = previous.assessment
        attempt = previous
    else:
        previous = next((a for a in reversed(attempts) if a.outcome == "succeeded"), None)
        focused = bool(choice.runner == "wade" and previous and _can_focus(previous, plan, members))
        spent = sum(a.spends_round for a in attempts)
        allowed = choice.max_rounds + sum(a.action == "extend:plan" for a in plan.approvals)
        if not focused and spent >= allowed:
            question = f"Used {spent} plan review rounds. Allow one more for this plan?"
            if not approval.confirm_action(question, continuation(plan)):
                return None
            plan.approvals.append(
                Authorization(
                    action="extend:plan", evidence=gates.digest(digest, spent), description=question
                )
            )
            records.save(plan)
        before = len(plan.attempts)
        try:
            if choice.runner == "comitia":
                result = comitia.review(plan, digest, spent + 1)
            else:
                assert choice.reviewer
                prompt = load_prompt_template("delivery-plan-review.md").format(
                    brief=brief,
                    method=plan.methods["plan_review"],
                    bundle=content,
                    base=plan.target.base,
                    revision=plan.target.revision,
                    previous=previous.assessment.model_dump_json()
                    if focused and previous and previous.assessment
                    else "None. Full review.",
                    response=plan.explanation or "None",
                )
                result = runtime.review(
                    plan,
                    "plan_review",
                    choice.reviewer,
                    prompt,
                    number=spent if focused else spent + 1,
                    focused=focused,
                )
        finally:
            if len(plan.attempts) > before and plan.attempts[-1].outcome == "succeeded":
                plan.reviewed_members = members
                records.save(plan)
        attempt = plan.attempts[-1]
    problems = [f.description for f in result.findings if f.blocking]
    if attempt.incomplete:
        details = "\n".join(f.description for f in result.findings)
        if _requires_review(plan):
            attempt.retry_requested = True
            records.save(plan)
            raise DeliveryError(
                f"{result.summary}. {details}\nThis project requires a complete plan review. "
                "Resume to retry with the saved plan."
            )
        if not attempt.continued and not approval.confirm_action(
            approval.bound(
                f"{result.summary}. {details}\nContinue this plan without review credit? "
                "Decline to retry on resume.",
                digest,
                attempt.scope,
                attempt.base,
                attempt.id,
            ),
            continuation(plan),
        ):
            attempt.retry_requested = True
            records.save(plan)
            raise DeliveryError(f"{result.summary}. Resume to retry.")
        attempt.continued = True
        plan.permission = None  # A preapproved publication was for a reviewed plan.
        records.save(plan)
    elif not result.covers_task:
        problems.append("Incomplete coverage. " + result.summary)
    if problems and choice.runner == "comitia":
        problems.extend("Disagreement · " + note for note in result.risks)
    if problems and plan.explanation:
        problems.append("Planner response — " + plan.explanation)
    return "\n".join(problems)


def continuation(plan: PlanRun) -> str:
    if plan.inline and plan.task:
        task = plan.task.task_id
        return shlex.join(["wade", "resume", *(["--"] if task.startswith("-") else []), task])
    return f"wade plan --resume {plan.id}"


def _advance(plan: PlanRun, supplied: PlanInput | None = None) -> None:
    _verify(plan, sync=True)
    _unchanged(plan)
    comitia.recover(plan, continuation(plan))
    review = plan.recipe.plan_review
    if review and review.runner == "comitia" and review.profile and plan.phase != "submitted":
        comitia.check_profile(plan.checkout, review.profile)
    if plan.options and not plan.approach:
        comitia.discuss(plan)
        _verify(plan)
        _unchanged(plan)
    if supplied:
        plan_input.take(plan, supplied)
    elif plan.phase != "submitted" and not plan_input.take(plan):
        plan_runtime.preflight(plan.recipe, plan.checkout, generate=True)
        if not plan_runtime.generate(plan):
            note = f"No plan submitted. In {plan.checkout} run wade submit --plan /path/to/PLAN.md."
            if not plan.feedback.startswith(note):
                plan.feedback = (note + "\n" + plan.feedback).strip()
            return
    _unchanged(plan)
    _verify(plan, sync=True)
    _unchanged(plan)
    assert plan.bundle
    feedback = _review(plan)
    if feedback is None:
        # Resume the submitted review directly, without paying for a new planner.
        note = "Plan review limit reached. Work preserved."
        if not plan.feedback.startswith(note):
            plan.feedback = (note + "\n" + plan.feedback).strip()
        return
    plan.feedback = feedback
    if plan.feedback:
        plan.phase = "blocked"
        return
    _unchanged(plan)
    before = plan.target.revision, requirements.plan_scope(plan)
    _verify(plan)
    if before != (plan.target.revision, requirements.plan_scope(plan)) and plan.recipe.plan_review:
        feedback = _review(plan)
        if feedback is None or feedback:
            plan.feedback = feedback or "Work preserved. Resume for a new review."
            if feedback:
                plan.phase = "blocked"
            return
        _unchanged(plan)
        before = plan.target.revision, requirements.plan_scope(plan)
        _verify(plan)
        if before != (plan.target.revision, requirements.plan_scope(plan)):
            raise DeliveryError("Inputs changed again while reviewing. Resume with the new brief.")
    knowledge_proposals.stage_plan(plan)
    plan.phase = "ready"
    if plan.task and len(plan.tasks) == 1:
        member = plan.bundle.plans[0]
        plan.accepted[member.filename] = AcceptedPlan(
            task=plan.task,
            scope_digest=plan.scope_digest,
            requirements=plan.requirements,
            plan_id=plan.id,
            content=member.markdown,
            base_branch=plan.target.base,
            reviewed=reviewed(plan),
            custom_id=plan.custom_id,
            estimate=plan.tasks[0].complexity,
        )


def run_local(
    plan: PlanRun,
    command: str,
    *,
    resume: bool,
    supplied: PlanInput | None = None,
) -> PlanRun:
    if plan.inline:
        raise DeliveryError("This plan belongs to a delivery. Continue with " + continuation(plan))
    if plan.phase == "ready" and not supplied:
        # A partial panel or changed requirements can leave a ready plan
        # without the review its destination requires. Reuse the proposal.
        if (
            (plan.publication and plan.publication.complete)
            or not plan.recipe.plan_review
            or reviewed(plan)
            or not _requires_review(plan)
        ):
            return plan
        plan.phase = "submitted"
    if not resume:
        if plan.options:
            comitia.executable()
        plan_runtime.preflight(plan.recipe, plan.root, generate=not plan.bundle)
        _verify(plan)
        # A new run allocates its checkout only after approval. Bind a replay to
        # the project and brief instead of that invocation's random directory.
        supplied_text = plan.bundle.model_dump_json() if plan.bundle else None
        work = gates.digest(plan.scope_digest, supplied_text)
        location = f"a new checkout of {plan.root} (inputs {work[:16]})"
        question = (
            f"Plan on {plan.target.base} with {plan.recipe.name} in {location}, "
            "run the displayed plan review and keep the result locally?"
        )
        plain = (
            f"Plan this work for {plan.target.base}? WADE writes the plan, reviews it and "
            "keeps it on this computer."
        )
        if limit := plan.permission:
            drafts = " and matching draft PRs" if limit.drafts else " without draft PRs"
            question = (
                f"Plan and review on {limit.base} in {location} with {plan.recipe.name}, "
                f"then publish up to {limit.limit} reviewed tasks to {limit.destination} "
                f"on this base{drafts}? Reuse a single existing task or link children to it. "
                "No comments, PR review requests or merges."
            )
            plain = (
                f"Plan this work for {limit.base} and publish it? WADE reviews the plan, then "
                f"creates up to {limit.limit} tasks in {limit.destination}{drafts}. "
                "It can reuse one existing task or link children to it."
            )
        if plan.options:
            question = "Discuss these options with Comitia first. " + question
            plain += " Comitia discusses your options first."
        if not approval.confirm_action(question, command, plain):
            raise jobs.DeclinedError("Planning declined. No checkout created.")
        plan.approvals.append(
            Authorization(
                action="plan", evidence=gates.digest(plan.model_dump_json()), description=question
            )
        )
    if supplied:
        # An explicit replacement has its own publication decision.
        plan.permission = None
    with file_lock(plan.common / ".wade" / plan.id, create_parent=False):
        stored = records.plan(plan.common, plan.id)
        if stored and (
            not resume or records.controller_alive(stored) or stored.updated != plan.updated
        ):
            raise DeliveryError("Another planner owns this session or its proposal changed.")
        if not stored and resume:
            raise DeliveryError("The saved plan is missing.")
        if not stored:
            _verify(plan)
            create_detached_worktree(plan.root, plan.checkout, plan.target.revision)
        records.own(plan)
        records.save(plan)
    try:
        _advance(plan, supplied)
    except SETUP_ERRORS as exc:
        raise DeliveryError(f"{exc} Work preserved. Continue with {continuation(plan)}.") from exc
    finally:
        plan.controller = None
        records.save(plan)
    return plan


def review_reuse(run: Run, target: DeliveryTarget) -> None:
    """Repeat an explicitly required review of the same plan with the updated brief."""
    request = run.preview
    accepted = request.plan
    if (
        not accepted
        or accepted.reviewed
        or "plan_review" not in target.config.project.required_reviews
    ):
        return
    preparation.check_required_reviews(run, target)
    plan = records.plan(run.common, run.id) or _existing(run.root, run.common, request, run)
    plan.brief = f"{request.task.title}\n\n{request.task.body}"
    plan.target, plan.recipe = target, request.recipe
    plan.requirements, plan.scope_digest = request.requirements, request.scope_digest
    plan.methods = preparation.methods(run.root, request)
    plan.bundle = PlanBundle(plans=(PlanMember(filename="PLAN.md", markdown=accepted.content),))
    plan.tasks = ()
    plan.accepted.clear()
    plan.phase = "submitted"
    plan.feedback = _review(plan) or ""
    if plan.feedback or not reviewed(plan):
        plan.phase = "blocked"
        records.save(plan)
        raise DeliveryError(plan.feedback or "Plan review pending. Resume with the same plan.")
    accepted = accepted.model_copy(update={"reviewed": True})
    run.preview = request.model_copy(update={"plan": accepted})
    plan.phase = "ready"
    plan.accepted = {"PLAN.md": accepted}
    records.save(plan)
    records.save(run)


def for_delivery(run: Run) -> Reply | None:
    """Stop before any writer, commit or publication unless the same task has a plan."""
    plan = records.plan(run.common, run.id) or _existing(run.root, run.common, run.preview, run)
    run.phase = "planning"
    run.next_action = None
    records.save(run)
    records.own(plan)
    records.save(plan)
    try:
        if plan.phase != "ready":
            _advance(plan)
        elif update_brief(plan, plan.target):
            # Keep the accepted plan, but not the review of replaced inputs.
            for filename, prior in plan.accepted.items():
                plan.accepted[filename] = prior.model_copy(
                    update={
                        "scope_digest": plan.scope_digest,
                        "requirements": plan.requirements,
                        "reviewed": False,
                    }
                )
        run.fingerprint = candidate.fingerprint(run)
        if not plan.accepted:
            run.phase = "parked"
            run.next_action = f"{plan.feedback}\nContinue with {continuation(plan)}."
            return Reply(kind="parked", message=run.next_action)
        accepted = next(iter(plan.accepted.values()))
        if accepted.task != run.preview.key:
            raise DeliveryError("The plan belongs to another task.")
        if accepted.scope_digest != run.preview.scope_digest:
            current = preparation.current_task(run, plan.target)
            if (
                delivery_preview.scope_digest(current, accepted.requirements)
                != accepted.scope_digest
            ):
                raise DeliveryError(
                    "The task changed again during planning. Review the latest brief."
                )
            run.preview = run.preview.model_copy(
                update={
                    "task": current,
                    "scope_digest": accepted.scope_digest,
                    "requirements": accepted.requirements,
                }
            )
        preparation.check_scope(run, plan.target)
        _unchanged(plan)
        if plan.target.revision != run.preview.target.revision:
            # The inline planner fast-forwarded this checkout before approval.
            run.trusted = plan.target
            run.start = plan.target.revision
        run.preview = run.preview.model_copy(update={"plan": accepted})
        run.phase = "preparing"
        return None
    except SETUP_ERRORS as exc:
        run.phase = "parked"
        run.next_action = f"{exc} Continue with {continuation(plan)}."
        return Reply(kind="parked", message=run.next_action)
    finally:
        plan.controller = None
        records.save(plan)
        # A recovered report completes the original attempt. Preserve its
        # position and refresh the delivery's copy without a second charge.
        attempts = {a.id: a for a in run.attempts}
        attempts.update({a.id: a for a in plan.attempts})
        run.attempts = list(attempts.values())
        records.save(run)
