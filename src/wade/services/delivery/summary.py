"""What a launch will do, in one list for the CLI and the browser."""

from __future__ import annotations

from wade.models.job import Fact
from wade.models.published import MergePreview
from wade.models.recipe import Participant, Preview, ReviewChoice
from wade.models.run import PlanOffer, PlanRun
from wade.services import requirements
from wade.services.delivery.publication import reference
from wade.ui.console import literal


def person(choice: Participant) -> str:
    return " / ".join(value for value in (choice.tool, choice.model, choice.effort) if value)


def review(choice: ReviewChoice | None) -> str:
    if not choice:
        return "skip"
    parts = [str(choice.runner)]
    if choice.reviewer:
        parts.append(person(choice.reviewer))
    if choice.profile:
        parts.append(choice.profile)
    if choice.runner == "github":
        if not choice.bots and not choice.reviewers:
            return "optional" if choice.optional else "Open for human review"
        parts.append(", ".join((*choice.reviewers, *choice.bots)))
        if choice.automatic:
            parts.append("observe only " + ", ".join(choice.automatic))
        if choice.reviewers or set(choice.bots) - set(choice.automatic):
            parts.append("confirm before requesting")
    if choice.optional:
        parts.append("optional")
    elif choice.required and not choice.reviewer:
        parts.append("required")
    parts.append(f"{choice.max_rounds} round{'s' if choice.max_rounds != 1 else ''} max")
    if choice.runner == "wade":
        parts.append("one possible focused recheck per round")
    elif choice.runner == "comitia":
        parts.append("each follow-up runs the full panel")
    elif choice.runner == "magoo":
        parts.append("each follow-up runs the full method · no posting")
    return " · ".join(parts)


def facts(request: Preview, *, reuse: bool = False, draft: bool = False) -> tuple[Fact, ...]:
    task, target, recipe = request.task, request.target, request.recipe
    config = target.config
    found: list[Fact] = []

    def add(label: str, *lines: str) -> None:
        found.append(Fact(label=label, value="\n".join(literal(line) for line in lines)))

    add("Task", f"{request.custom_id or task.id} · {task.title}")
    for warning in request.warnings:
        add("Warning", warning)
    if request.plan_change:
        add("Changes", *request.plan_change.splitlines())
    for name in request.unavailable_reviewers:
        add(
            "Reviewer",
            f"Cannot verify {name}. Enter a GitHub login or owner/team at launch, or leave it out.",
        )
    for document in request.requirements:
        add("Requirements", requirements.summary(document))
    readiness = "draft PR" if draft else "ready PR"
    add("Target", f"{target.base} at {target.revision[:10]} · {target.reason} · {readiness}")
    if request.scaffold:
        update = f"Update PR #{request.scaffold.pr.number} from {request.scaffold.head[:10]}"
        removal = "Remove the earlier plan from the PR and deliver against the brief."
        add("Draft", update, *([] if request.plan else [removal]))
    add("PR link", reference(request))
    add(
        "Rules",
        "primary checkout .wade.yml" if target.source != "base" else f"origin/{target.base}",
    )
    add("Recipe", f"{recipe.name} · {recipe.complexity or 'unknown'} · {recipe.reason}")
    if recipe.planner:
        required = "plan_review" in config.project.required_reviews
        hint = "plan review required" if required else "--use-brief skips new planning"
        add("Plan", f"{person(recipe.planner)} · {hint}")
        add("Plan cleanup", f"{config.methods.plan_cleanup} · by planner")
        add("Plan review", review(recipe.plan_review))
    else:
        add("Plan", "reuse accepted plan" if request.plan else "work from the brief")
    if recipe.test_writer:
        add(
            "Test first",
            f"{person(recipe.test_writer)}"
            " · run proposed tests before implementation and verify failure",
        )
    if recipe.alternatives:
        first, second = recipe.alternatives
        add(
            "Compare",
            f"A · {person(first)}   B · {person(second)}",
            "Two parallel calls on separate local branches. Cost unknown.",
            "Choose one before checks and review, or keep both for later.",
        )
    add(
        "Repair writer" if recipe.alternatives else "Writer",
        f"{person(recipe.writer)} · {recipe.max_repairs} repairs max",
    )
    owner = "by each author" if recipe.alternatives else "by writer"
    add("Code cleanup", f"{config.methods.implementation_cleanup} · {owner}")
    if recipe.docs_writer:
        add(
            "Documentation writer",
            f"{person(recipe.docs_writer)} · only for missing docs",
        )
    if config.project.setup:
        commands = " · ".join(config.project.setup)
        add("Setup", "Reuse the prepared checkout. No new setup commands." if reuse else commands)
    add("Checks", " · ".join(config.checks.code) or "No code checks configured")
    implementation = recipe.implementation_review
    how = (
        "with implementation review" if implementation and implementation.reviewer else "separately"
    )
    add(
        "Docs",
        " · ".join((f"Advisory ({how})" if recipe.docs_check else "Off", *config.checks.docs)),
    )
    add("Helper timeout", f"{recipe.helper_timeout_seconds:g} seconds")
    add("Before push", review(implementation))
    add("On ready PR", review(recipe.pr_review))
    return tuple(found)


def plan_facts(plan: PlanRun) -> tuple[Fact, ...]:
    """What planning will do, and the proposed tasks once there are some."""
    target, recipe = plan.target, plan.recipe
    found = [("Target", f"{target.base} at {target.revision[:10]}")]
    found += [("Requirements", requirements.summary(d)) for d in plan.requirements]
    found.append(("Recipe", f"{recipe.name} · {recipe.reason}"))
    if plan.options:
        found.append(("Discuss first", "Comitia decision-debate · " + " / ".join(plan.options)))
    if plan.approach:
        found.append(("Selected approach", plan.approach))
    if recipe.planner and not plan.bundle:
        found.append(("Planner", person(recipe.planner)))
        if "plan_cleanup" in plan.methods:
            found.append(("Plan cleanup", f"{target.config.methods.plan_cleanup} · by planner"))
    found.append(("Plan review", review(recipe.plan_review)))
    for item in plan.tasks:
        found += [
            ("Requirements", f"{item.filename} · {requirements.summary(d)}")
            for d in item.requirements
        ]
        deps = " after " + ", ".join(item.depends_on) if item.depends_on else ""
        found.append(
            ("Task", f"{item.filename} · {item.title} · {item.complexity} → {item.base}{deps}")
        )
    return tuple(Fact(label=label, value=literal(value)) for label, value in found)


def offer_facts(plan: PlanRun, offer: PlanOffer) -> tuple[Fact, ...]:
    """Everything one publication approval covers."""
    found = [("Destination", offer.destination)]
    if offer.parent:
        found.append(("Parent", f"{offer.parent.task_id} stays open for {plan.target.base}"))
    for item in offer.tasks:
        what = f"Reuse {item.existing.task_id} with current estimate" if item.existing else "Create"
        deps = " after " + ", ".join(item.depends_on) if item.depends_on else ""
        found.append(
            (
                "Task",
                f"{what} {item.filename} · {item.title} · {item.complexity} "
                f"· {item.recipe} → {item.base}{deps}",
            )
        )
    drafts = "Empty drafts only. No PR review requests."
    found.append(("Branches", drafts if offer.drafts else "No branches or PRs."))
    return tuple(Fact(label=label, value=literal(value)) for label, value in found)


def merge_facts(offer: MergePreview) -> tuple[Fact, ...]:
    """What the merge question covers, beside the exact commits it names."""
    review = offer.review
    how = {"MERGE": "merge commit", "SQUASH": "squash", "REBASE": "rebase"}
    method = how.get(offer.method or "", offer.method or "no merge method")
    checks = {"SUCCESS": "Passed", None: "No CI checks"}.get(review.checks, review.checks)
    passed = [f"{r.name} · {r.result}" for r in review.reviews if r.head == review.head]
    found = (
        ("Target", f"{review.base} at {offer.base_head[:10]} · {method}"),
        ("Task", offer.reference.replace("Refs ", "Linked to ", 1)),
        ("CI", checks or "No CI checks"),
        ("Reviews", "\n".join(passed) or "None on this commit"),
        ("Open threads", str(review.open_threads)),
    )
    return tuple(Fact(label=label, value=literal(value)) for label, value in found)
