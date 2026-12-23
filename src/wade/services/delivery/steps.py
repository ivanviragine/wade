"""Where a delivery stands, one stage at a time. For display only, never evidence for a gate."""

from __future__ import annotations

from typing import Literal

from wade.models.published import PullHealth, ReviewStatus
from wade.models.run import Attempt, Run
from wade.models.steps import Step, StepState
from wade.services.delivery import (
    alternatives,
    coordination,
    records,
    summary,
    verification,
)

_FAILED = ("FAILURE", "ERROR")


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _checks(run: Run, *, written: bool, now: StepState) -> Step:
    """Only receipts for the current commit and base count. A repair starts them over."""
    names = verification.commands(run)
    if not names:
        return Step(label="Checks", state="done" if written else "next", detail="None configured")
    base = (run.trusted or run.preview.target).revision
    seen = {
        c.command: c.passed for c in run.checks if run.head and (c.head, c.base) == (run.head, base)
    }
    failed = [name for name in names if seen.get(name) is False]
    passed = sum(seen.get(name, False) for name in names)
    state: StepState = "next"
    if failed:
        state = "failed"
    elif written:
        state = "done" if passed == len(names) else now
    marks = {True: "passed", False: "failed", None: "not run yet"}
    return Step(
        label="Checks",
        state=state,
        detail=f"{passed} of {len(names)} passed" if seen else "",
        lines=tuple(f"{name} · {marks[seen.get(name)]}" for name in names),
    )


def _review(run: Run, *, ready: bool, now: StepState) -> Step:
    choice = run.preview.recipe.implementation_review
    label = "Review" if choice else "Docs check"
    who = ""
    if choice:
        who = summary.person(choice.reviewer) if choice.reviewer else choice.profile or ""
    # A configured review includes the docs. Its own docs call says nothing about the code.
    stage = "implementation_review" if choice else "docs"
    last: Attempt | None = next((a for a in reversed(run.attempts) if a.stage == stage), None)
    base = (run.trusted or run.preview.target).revision
    if last and (last.head, last.base) == (run.head, base):
        if last.outcome == "running":
            return Step(label=label, state=now, detail=f"Round {last.round} · {who}".rstrip(" ·"))
        if last.outcome in ("failed", "timed_out", "invalid_output"):
            detail = "The reviewer did not finish"
            return Step(label=label, state="failed", detail=detail)
        if last.assessment:
            blocking = sum(finding.blocking for finding in last.assessment.findings)
            missing = last.docs_valid is False
            detail = _count(len(last.assessment.findings), "finding")
            if blocking:
                detail = _count(blocking, "blocking finding")
            elif missing:
                detail = "Documentation missing"
            state: StepState = "failed" if blocking or missing else "done" if ready else "next"
            return Step(label=label, state=state, detail=detail)
    return Step(label=label, state=now if ready else "next", detail=who)


def _writing(run: Run, *, written: bool, now: StepState) -> list[Step]:
    """Whatever this recipe runs before the checks, in its own order."""
    recipe, plan, test, compared = run.preview.recipe, run.preview.plan, run.test_first, None
    if run.comparison:
        compared = run.comparison.selected
    stages: list[tuple[str, bool, str]] = []
    if plan:
        stages.append(("Plan", True, "Accepted plan"))
    elif recipe.planning == "new":
        stages.append(("Plan", False, summary.person(recipe.planner) if recipe.planner else ""))
    if recipe.test_writer:
        observed = bool(test and test.observed)
        stages.append(("Test first", observed, summary.person(recipe.test_writer)))
    if recipe.alternatives:
        pair = " · ".join(summary.person(author) for author in recipe.alternatives)
        chosen = f"Chose {compared}" if compared in ("A", "B") else pair
        stages.append(("Compare", compared is not None, chosen))
    repairs = f"{_count(run.repairs, 'repair')} of {recipe.max_repairs}" if run.repairs else ""
    writer = " · ".join(p for p in (summary.person(recipe.writer), repairs) if p)
    stages.append(("Write", written, writer))
    steps: list[Step] = []
    for label, done, detail in stages:
        state: StepState = "done" if done or written else now
        if state != "done" and any(step.state != "done" for step in steps):
            state = "next"
        steps.append(Step(label=label, state=state, detail=detail))
    return steps


def _local(run: Run, health: PullHealth | None) -> list[Step]:
    """Everything this computer knows, from the plan to the pull request."""
    phase = run.phase
    # A stopped run keeps its place in the list, but nothing is moving.
    now: StepState = (
        "active" if records.controller_alive(run) and phase != "decision" else "waiting"
    )
    written = phase in ("closing", "decision", "published") or run.retry_closing
    steps = _writing(run, written=written, now=now)
    checks = _checks(run, written=written, now=now)
    review = _review(run, ready=written and checks.state == "done", now=now)
    steps += [checks, review]
    pr = health.pr if health else run.publication.confirmed
    number = f"#{run.pr.number}" if run.pr else ""
    state: StepState = "next"
    if phase == "published":
        # Publishing needs every earlier stage. A dispute changes no commit to check again.
        steps = [step.model_copy(update={"state": "done"}) for step in steps]
        state = "done"
    elif written and review.state == "done":
        state = now
    kind = "draft" if pr and pr.draft else "ready" if pr and phase == "published" else ""
    steps.append(
        Step(
            label="Pull request",
            state=state,
            detail=" · ".join(p for p in (number, kind) if p),
        )
    )
    return steps


def _ci(health: PullHealth) -> Step:
    state: StepState = "active"
    if health.checks in (None, "SUCCESS"):
        state = "done"
    elif health.checks in _FAILED:
        state = "failed"
    detail = {None: "No CI checks", "SUCCESS": "Passed"}.get(health.checks)
    return Step(
        label="CI", state=state, detail=detail or ("Failed" if state == "failed" else "Running")
    )


def _pr_review(status: ReviewStatus, health: PullHealth) -> Step:
    head = [r for r in health.reviews if r.head == status.head]
    refused = [
        r.name
        for r in head
        if coordination.latest(health.reviews, status.head, r.name, r.bot) == "changes requested"
    ]
    state: StepState = "waiting"
    if refused or status.local_blockers or status.decision == "CHANGES_REQUESTED":
        state, detail = "failed", "Changes requested"
    elif status.missing:
        detail = "Waiting for " + ", ".join(status.missing)
    elif status.decision == "REVIEW_REQUIRED":
        detail = "GitHub requires a review"
    elif status.open_threads:
        detail = _count(status.open_threads, "open thread")
    else:
        # A comment on this commit is no approval, even when nothing else is required.
        approved = status.decision == "APPROVED" or any(
            coordination.latest(health.reviews, status.head, r.name, r.bot) in ("approved", "clean")
            for r in head
        )
        state, detail = "done", "Approved" if approved else "Not required"
    rounds = (f"Round {status.rounds} of {status.limit}",) if status.rounds else ()
    return Step(label="PR review", state=state, detail=detail, lines=rounds)


def leftover(run: Run) -> bool:
    """Whether a cleanup still has a checkout to remove, of the task or of a comparison."""
    return (run.checkout != run.root and run.checkout.exists()) or bool(alternatives.retained(run))


def build(
    run: Run,
    health: PullHealth | None = None,
    review: ReviewStatus | None = None,
    blockers: tuple[str, ...] = (),
    *,
    left: bool = False,
) -> tuple[Step, ...]:
    """The recipe's stages in order. GitHub's part needs a fresh reading."""
    steps = _local(run, health)
    cleanup = [Step(label="Clean up", state="next")] if left or run.checkout != run.root else []
    if not health or not review:
        return (
            *steps,
            *(Step(label=name, state="next") for name in ("CI", "PR review", "Merge")),
            *cleanup,
        )
    if health.pr.state == "MERGED":
        cleared = "waiting" if left else "done"
        reviewed = _pr_review(review, health)
        if reviewed.state != "done":
            detail = "Merged without waiting for it"
            reviewed = reviewed.model_copy(update={"state": "done", "detail": detail})
        return (
            *steps,
            _ci(health),
            reviewed,
            Step(label="Merge", state="done", detail=f"Into {health.pr.base}"),
            *(step.model_copy(update={"state": cleared}) for step in cleanup),
        )
    state: Literal["failed", "waiting"] = "failed" if health.pr.state == "CLOSED" else "waiting"
    return (
        *steps,
        _ci(health),
        _pr_review(review, health),
        Step(
            label="Merge",
            state=state,
            detail="" if blockers else f"Ready to merge into {health.pr.base}",
            lines=blockers,
        ),
        *cleanup,
    )
