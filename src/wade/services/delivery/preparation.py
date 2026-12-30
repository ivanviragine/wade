"""Resolve approved inputs again at the point of use and prepare the task checkout."""

from __future__ import annotations

import hashlib
import shlex
import subprocess
from pathlib import Path

from crossby.config.skills import SKILLS_DIR

from wade.config.recipes import resolve_recipe
from wade.git import adoption, candidate
from wade.git.checkout import checkout_locations, origin_repository, primary_checkout, snapshot
from wade.git.delivery import committed_file, origin_fingerprint
from wade.models.recipe import AcceptedPlan, DeliveryTarget, Preview, ResolvedRecipe, ReviewChoice
from wade.models.run import Authorization, Run
from wade.models.skill import SkillRef, SkillSource
from wade.models.task import Task
from wade.providers import delivery as github
from wade.providers import published
from wade.services import approval, delivery_preview, jobs, personal, requirements, task_status
from wade.services.continuity import task_key
from wade.services.delivery import feedback, magoo, records, refresh, runtime
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import resolve_target
from wade.ui import prompts
from wade.utils import process
from wade.utils.task_identity import encode_task_id
from wade.utils.templates import get_skills_templates_dir


def method_text(root: Path, revision: str, method: SkillRef) -> str:
    if method.source == SkillSource.BUILTIN:
        return (get_skills_templates_dir() / method.value / "SKILL.md").read_text(encoding="utf-8")
    paths = {method.value}
    if method.source == SkillSource.PROJECT:
        paths = {f"{directory}/{method.value}" for directory in SKILLS_DIR.values()}
    choices = {
        data for path in paths if (data := committed_file(root, revision, path + "/SKILL.md"))
    }
    if len(choices) != 1:
        raise DeliveryError(
            f"Cannot identify one {method} method on the base. Check the skill path."
        )
    return choices.pop().decode("utf-8")


def needs_method(recipe: ResolvedRecipe, role: str) -> bool:
    # Each author completes cleanup in the same session, before handing off.
    owner = {"plan_cleanup": "planner", "implementation_cleanup": "writer"}.get(role, role)
    choice = getattr(recipe, owner)
    return bool(choice) and (not isinstance(choice, ReviewChoice) or choice.runner == "wade")


def methods(root: Path, request: Preview) -> dict[str, str]:
    """Freeze the instructions for the selected roles, independent of later edits."""
    return {
        role: method_text(root, request.target.revision, method)
        for role, method in request.target.config.methods
        if needs_method(request.recipe, role)
    }


def propose(path: Path, request: Preview) -> Run:
    root = primary_checkout(path)
    _, common = checkout_locations(root)
    token = encode_task_id(request.task.id)
    return Run(
        root=root,
        common=common,
        checkout=root.parent / f"{root.name}-wade-{token}",
        branch=f"wade/{token}",
        start=request.target.revision,
        origin=origin_fingerprint(root),
        repository=origin_repository(root),
        preview=request,
        methods=methods(root, request),
    )


def resume_command(run: Run) -> str:
    if run.feedback and run.pr:
        return shlex.join(
            ["wade", "resume", "--pr", str(run.pr.number), "--repo", str(run.checkout)]
        )
    task = run.preview.key.task_id
    # A personal shortcut can be invoked from home or a different project
    # with its own issue of the same number. A path selects this exact checkout.
    where = []
    if Path.cwd() not in (run.root, run.checkout) and run.checkout.is_dir():
        where = ["--repo", str(run.checkout)]
    args = [*where, "--", task] if task.startswith("-") else [task, *where]
    return shlex.join(["wade", "resume", *args])


def current_task(run: Run, target: DeliveryTarget) -> Task:
    """Re-read eligibility separately from choices frozen at approval."""
    candidate.verify_source(run)
    request = run.preview
    provider = target.config.provider
    place = snapshot(run.root).checkout
    if task_key(place, provider, request.key.task_id) != request.key:
        raise DeliveryError("The task destination changed. Check the tracker before continuing.")
    rules = personal.delivery_rules(run.common, target.config.exclude)
    task = delivery_preview.read_task(run.root, provider, request.key, rules=rules)
    run.preview = request.model_copy(
        update={"warnings": delivery_preview.task_warnings(place, target.config, task)}
    )
    return task


def check_required_reviews(run: Run, target: DeliveryTarget) -> None:
    """Keep the approved choices, subject to the live project's mandatory stages."""
    for stage in target.config.project.required_reviews:
        choice = getattr(run.preview.recipe, stage)
        if stage == "plan_review" and run.preview.plan and run.preview.plan.reviewed:
            continue
        if not choice or not choice.required:
            raise DeliveryError(
                f"The updated base requires {stage}. Revisit the recipe before delivery."
            )


def current_plan(run: Run, target: DeliveryTarget) -> AcceptedPlan | None:
    """Respect a deliberate brief-only launch, even if a plan appears later."""
    previous = run.preview.plan
    if not previous:
        return None
    latest = delivery_preview.saved_plan(
        snapshot(run.root).checkout, run.preview.key.task_id, target, reuse=True
    )
    if latest and latest.task == run.preview.key and latest.plan:
        if latest.plan.plan_id == previous.plan_id and latest.plan.content == previous.content:
            return previous
        return latest.plan
    return previous


def check_scope(run: Run, target: DeliveryTarget) -> None:
    current = current_task(run, target)
    if current.keep_open and not run.preview.task.keep_open:
        raise DeliveryError("Task closure eligibility changed. Recheck the task before continuing.")
    documents = requirements.read(run.root, target, current.body)
    plan = current_plan(run, target)
    if plan and run.preview.plan and plan.content != run.preview.plan.content:
        raise DeliveryError("The accepted plan changed. Confirm the new scope before publishing.")
    if delivery_preview.scope_digest(current, documents) != run.preview.scope_digest:
        change = requirements.changes(run.preview.requirements, documents)
        raise DeliveryError(
            "The requirements changed. Compare the task to the approved brief."
            + (f"\n{change}" if change else "")
        )


def _latest(run: Run) -> Preview:
    old = run.preview
    target = resolve_target(
        run.root, explicit=old.target.base, external=run.preview.target.external
    )
    task = current_task(run, target)
    docs = requirements.read(run.root, target, task.body)
    return run.preview.model_copy(
        update={
            "target": target.model_copy(update={"reason": old.target.reason}),
            "task": task,
            "requirements": docs,
            "scope_digest": delivery_preview.scope_digest(task, docs),
            "plan": current_plan(run, target),
        }
    )


def bind_plan(request: Preview) -> Preview:
    if request.plan and request.plan.scope_digest != request.scope_digest:
        plan = request.plan.model_copy(
            update={
                "scope_digest": request.scope_digest,
                "requirements": request.requirements,
                "reviewed": False,
            }
        )
        recipe = request.recipe
        if (
            "plan_review" in request.target.config.project.required_reviews
            and not recipe.plan_review
        ):
            review = resolve_recipe(
                request.target.config,
                request.task,
                explicit=recipe.name if recipe.name != "pr-only" else "feature",
                plan_requested=True,
            ).plan_review
            recipe = recipe.model_copy(update={"plan_review": review})
        return request.model_copy(update={"plan": plan, "recipe": recipe, "plan_change": ""})
    return request


def _correct_reviewers(run: Run) -> None:
    request = run.preview
    choice = request.recipe.pr_review
    if (
        not request.unavailable_reviewers
        or not choice
        or not run.repository
        or (choice.optional and not run.request_review)
    ):
        return
    reviewers = []
    for name in choice.reviewers:
        if name in request.unavailable_reviewers:
            while name:
                name = (
                    prompts.input_prompt(
                        f"Replace {name} with a login or owner/team, blank to skip",
                        allow_empty=True,
                    )
                    .strip()
                    .lower()
                )
                if not name:
                    break
                try:
                    published.check_reviewers(run.repository, (name,))
                except ValueError:
                    continue
                break
            if not name:
                continue
        reviewers.append(name)
    corrected = choice.model_copy(update={"reviewers": tuple(dict.fromkeys(reviewers))})
    recipe = request.recipe.model_copy(update={"pr_review": corrected})
    run.preview = request.model_copy(update={"recipe": recipe, "unavailable_reviewers": ()})
    if not corrected.reviewers and not corrected.bots:
        run.request_review = False


def _after_launch(run: Run, continuation: str) -> bool:
    old = run.preview
    new = _latest(run)
    update = refresh.preview(run.root, old, new)
    if not update.changed:
        return True
    if update.needs_answer:
        if not approval.confirm_action(
            f"Work changed during approval.\n{update.detail}\nStart with these changes?",
            continuation,
        ):
            return False
        latest = _latest(run)
        if refresh.preview(run.root, new, latest).needs_answer:
            raise DeliveryError(
                "The work changed again during confirmation. Review the latest changes."
            )
        new = latest
    new = bind_plan(new)
    run.preview = new
    check_required_reviews(run, new.target)
    if not run.prepared and run.start == old.target.revision:
        run.start = new.target.revision
    if update.needs_answer:
        run.methods = methods(run.root, new)
    return True


def authorize(run: Run, continuation: str) -> bool:
    """The preview covers this exact checkout, branch, recipe and disclosed actions."""
    unavailable = run.preview.unavailable_reviewers
    _correct_reviewers(run)
    change = run.preview.plan_change
    if change:
        run.preview = bind_plan(run.preview)
        run.methods = methods(run.root, run.preview)
    current_task(run, run.preview.target)
    request = run.preview
    runtime.preflight(request, run.root)
    destination = f"update PR #{run.pr.number}" if run.pr else "open a ready PR"
    extra = " ".join(task_status.describe(request, action) + "." for action in run.status_actions)
    if (
        unavailable
        and not request.unavailable_reviewers
        and not (prompts.is_tty() or prompts.remote())
    ):
        extra += " Skip unverified reviewers: " + ", ".join(unavailable) + "."
    if pair := request.recipe.alternatives:
        extra += (
            f" Compare two parallel proposals from {pair[0].tool} and {pair[1].tool} "
            "on local branches. Cost unknown. You choose which one to deliver."
        )
    if request.scaffold:
        action = "Include the accepted plan in" if request.plan else "Remove the old plan from"
        extra = f"{action} the draft and mark it ready after checks. {extra}".strip()
    if run.request_review:
        from wade.services.delivery.coordination import recipients

        reviewers = recipients(request.recipe.pr_review)
        if not reviewers:
            raise DeliveryError("No configured GitHub request. Review the selected recipe.")
        extra = (
            extra + f" Request {reviewers} on the ready head within the remaining rounds."
        ).strip()
    extra = " ".join((*request.warnings, extra)).strip()
    copied = ""
    if run.adoption:
        source = run.adoption.source
        assert source.head
        copied = f" at {source.head[:10]} with tree {run.adoption.tree[:10]}"
        extra += (
            f" Copy {source.branch or 'detached work'}{copied}. Start a writer only for repairs."
        )
        if run.pr_branch:
            ready = (
                " and mark the PR ready"
                if run.publication.confirmed and run.publication.confirmed.draft
                else ""
            )
            extra += f" Update origin/{run.pr_branch}{ready}."
    if run.feedback:
        extra = (extra + " " + feedback.authorization(run.feedback)).strip()
    elif (
        run.publication.confirmed
        and run.publication.confirmed.draft
        and not (request.scaffold or run.adoption)
    ):
        extra = ("Mark the PR ready after checks. " + extra).strip()
    if run.update_only:
        latest = f"Merge the latest {request.target.base} first."
        extra = f"{latest} Start a writer only for repairs. {extra}".strip()
    if reviews := magoo.preflight(run):
        extra = (reviews + " " + extra).strip()
    question = Authorization(
        action="launch",
        status_actions=run.status_actions,
        request_review=run.request_review,
        evidence=hashlib.sha256(run.model_dump_json().encode()).hexdigest(),
        description=(
            (change + "\n" if change else "")
            + f"Start {request.recipe.name} on {run.branch} in {run.checkout}, run the listed "
            f"checks and internal reviews, then ask before pushing to {destination} "
            f"into {request.target.base}?"
            + (
                " Posting findings requires separate approval."
                if run.request_review
                else " Reviewer requests and posting findings are separate."
            )
            + (" " + extra if extra else "")
        ),
    )
    result = f"updates PR #{run.pr.number}" if run.pr else "opens a PR that is ready for review"
    plain = (
        "Start this work? WADE uses its own copy of the repository, runs the checks and "
        f"reviews listed here, then asks before it {result} into {request.target.base}."
    )
    if extra:
        plain += " " + (extra.replace(copied, "", 1) if copied else extra).strip()
    if change:
        plain = f"{change}\n{plain}"
    jobs.on_branch(run.branch)
    shown = approval.bound(
        question.description,
        request.plan.content if request.plan else None,
        run.feedback.model_dump_json() if run.feedback else None,
        run.instructions,
        request.target.revision,
        request.target.config_digest,
        request.scope_digest,
        request.recipe.model_dump_json(),
    )
    if not approval.confirm_action(shown, continuation, plain):
        return False
    if not _after_launch(run, continuation):
        return False
    if run.pr:
        current_pr = github.read(run.pr)
        seen = run.publication.confirmed
        if (
            not seen
            or current_pr.model_copy(update={"base_head": seen.base_head, "body": seen.body})
            != seen
        ):
            raise DeliveryError(
                "The PR changed head, destination or state. Select the live PR before publishing."
            )
        if seen.body != current_pr.body:
            detail = refresh.compare(seen.body, current_pr.body)
            if not approval.confirm_action(
                f"PR #{run.pr.number} changed.\n{detail}\nContinue with this description?",
                continuation,
            ):
                return False
            if github.read(run.pr) != current_pr:
                raise DeliveryError(
                    "The PR changed again. Inspect the latest version before publishing."
                )
        run.publication.confirmed = current_pr
    if run.pr and run.prepared:
        current = candidate.inspect(run)
        if (
            candidate.branch_tip(run.root, run.destination_branch) != run.start
            or current.changes
            or current.checkout.head != run.start
        ):
            raise DeliveryError(
                "Local work changed. Save those edits before updating this checkout."
            )
        if run.feedback and run.publication.confirmed:
            feedback.verify_selection(run.feedback, run.publication.confirmed, run.common)
    if run.adoption:
        from wade.services.delivery.adoption import refresh_source

        if not refresh_source(run, continuation):
            return False
        adoption.retain(run)
    run.approvals.append(question)
    return True


def prepare(run: Run) -> None:
    if not run.prepared:
        candidate.prepare(run)
        run.prepared = True
        run.fingerprint = candidate.fingerprint(run)
        records.save(run)
    candidate.inspect(run)
    if run.setup_completed is None:
        return
    commands = run.preview.target.config.project.setup
    for command in commands[run.setup_completed :]:
        if run.setup_in_progress and not approval.confirm_action(
            f"Setup did not finish. Inspect {run.checkout} first. Retry {command!r}?",
            resume_command(run),
        ):
            raise DeliveryError("Setup remains incomplete. The checkout is preserved.")
        run.setup_in_progress = True
        records.save(run)
        try:
            result = process.run_project_command(command, cwd=run.checkout)
        except (process.CommandError, subprocess.TimeoutExpired) as exc:
            raise DeliveryError(f"Setup could not finish {command!r} in {run.checkout}.") from exc
        if result.returncode:
            output = (result.stdout.strip()[-500:] + "\n" + result.stderr.strip()[-500:]).strip()
            raise DeliveryError(f"Setup failed in {run.checkout} running {command!r}. {output}")
        run.setup_completed += 1
        run.setup_in_progress = False
        records.save(run)
        if candidate.fingerprint(run) != run.fingerprint:
            raise DeliveryError(f"Setup changed the task worktree. Inspect {run.checkout} first.")
