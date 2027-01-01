"""Where a delivery stands, one stage at a time. For display only, never evidence for a gate."""

from __future__ import annotations

from wade.models.daily import PullFact
from wade.models.published import PullHealth, ReviewStatus
from wade.models.recipe import Participant
from wade.models.run import Attempt, Run
from wade.models.steps import Step, StepState
from wade.services.delivery import (
    alternatives,
    coordination,
    feedback,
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
    label = (
        "Review" if choice else "Docs check" if run.preview.recipe.docs_check else "Task coverage"
    )
    who = ""
    if choice:
        who = summary.person(choice.reviewer) if choice.reviewer else choice.profile or ""
    # A configured review includes the docs. Its own docs call says nothing about the code.
    stage = (
        "implementation_review"
        if choice
        else "docs"
        if run.preview.recipe.docs_check
        else "summary"
    )
    last: Attempt | None = next((a for a in reversed(run.attempts) if a.stage == stage), None)
    base = (run.trusted or run.preview.target).revision
    if last and (last.head, last.base) == (run.head, base):
        if last.retry_requested:
            return Step(label=label, state=now, detail="Retry requested")
        if last.incomplete and not last.continued:
            return Step(label=label, state="waiting", detail=last.incomplete)
        if last.outcome == "running":
            return Step(label=label, state=now, detail=f"Round {last.round} · {who}".rstrip(" ·"))
        if not last.incomplete and last.outcome in ("failed", "timed_out", "invalid_output"):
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
            if last.incomplete:
                detail += " · " + last.incomplete
            state: StepState = "failed" if blocking else "done" if ready else "next"
            return Step(label=label, state=state, detail=detail)
    return Step(label=label, state=now if ready else "next", detail=who)


def _writing(run: Run, *, written: bool, now: StepState) -> list[Step]:
    """Whatever this recipe runs before the checks, in its own order."""
    recipe, plan, test, compared = run.preview.recipe, run.preview.plan, run.test_first, None
    if run.comparison:
        compared = run.comparison.selected
    stages: list[tuple[str, bool, str, tuple[Participant, ...]]] = []
    if plan:
        stages.append(("Plan", True, "Accepted plan", ()))
    elif recipe.planning == "new":
        who = (recipe.planner,) if recipe.planner else ()
        stages.append(("Plan", False, "".join(map(summary.person, who)), who))
    if recipe.test_writer:
        observed = bool(test and test.observed)
        who = (recipe.test_writer,)
        stages.append(("Test first", observed, summary.person(recipe.test_writer), who))
    if recipe.alternatives:
        pair = " · ".join(summary.person(author) for author in recipe.alternatives)
        chosen = f"Chose {compared}" if compared in ("A", "B") else pair
        stages.append(("Compare", compared is not None, chosen, recipe.alternatives))
    repairs = f"{_count(run.repairs, 'repair')} of {recipe.max_repairs}" if run.repairs else ""
    writer = " · ".join(p for p in (summary.person(recipe.writer), repairs) if p)
    stages.append(("Write", written, writer, (recipe.writer,)))
    steps: list[Step] = []
    for label, done, detail, people in stages:
        state: StepState = "done" if done or written else now
        if state != "done" and any(step.state != "done" for step in steps):
            state = "next"
        tools = tuple(dict.fromkeys(person.tool for person in people))
        steps.append(Step(label=label, state=state, detail=detail, tools=tools))
    return steps


def _local(run: Run, *, draft: bool | None = None) -> list[Step]:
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
    reads = run.preview.recipe.implementation_review
    if reads and reads.reviewer:
        review = review.model_copy(update={"tools": (reads.reviewer.tool,)})
    steps += [checks, review]
    pr = run.publication.confirmed
    if draft is None and pr:
        draft = pr.draft
    number = f"#{run.pr.number}" if run.pr else ""
    state: StepState = "next"
    if phase == "published":
        # Publishing needs every earlier stage. A dispute changes no commit to check again.
        steps = [step.model_copy(update={"state": "done"}) for step in steps]
        state = "done"
    elif written and review.state == "done":
        state = now
    kind = "draft" if draft else "ready" if draft is False and phase == "published" else ""
    pending = ""
    if run.feedback and run.feedback.unanswered:
        budget = records.saved_budget(run)
        pending = feedback.pending(run.feedback, reports=budget.reports if budget else ())
    steps.append(
        Step(
            label="Pull request",
            state=state,
            lines=tuple(pending.splitlines()),
            detail=" · ".join(p for p in (number, kind) if p),
        )
    )
    return steps


def _ci(checks: str | None) -> Step:
    state: StepState = "active"
    if checks in (None, "SUCCESS"):
        state = "done"
    elif checks in _FAILED:
        state = "failed"
    detail = {None: "No CI checks", "SUCCESS": "Passed"}.get(checks)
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


def leftover(run: Run, history: list[Run] | None = None) -> bool:
    """Whether a cleanup still has a checkout to remove, of the task or of a comparison."""
    if run.checkout != run.root and run.checkout.exists():
        return True
    return bool(alternatives.retained(run, history))


def build(
    run: Run,
    health: PullHealth | None = None,
    review: ReviewStatus | None = None,
    blockers: tuple[str, ...] = (),
    *,
    left: bool = False,
) -> tuple[Step, ...]:
    """The recipe's stages in order. GitHub's part needs a fresh reading."""
    steps = _local(run, draft=health.pr.draft if health else None)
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
            _ci(health.checks),
            reviewed,
            Step(label="Merge", state="done", detail=f"Into {health.pr.base}"),
            *(step.model_copy(update={"state": cleared}) for step in cleanup),
        )
    before = (_ci(health.checks), _pr_review(review, health))
    merge = _merge(
        health.pr.base,
        health.merge_state,
        closed=health.pr.state == "CLOSED",
        draft=health.pr.draft,
        ready=not blockers,
        reached=all(step.state == "done" for step in before),
    )
    return (*steps, *before, merge.model_copy(update={"lines": blockers}), *cleanup)


def _merge(
    base: str, status: str | None, *, closed: bool, draft: bool, ready: bool, reached: bool
) -> Step:
    """The merge of an open or closed PR. It waits only once CI and the reviews are done."""
    state: StepState = "waiting" if ready or reached else "next"
    detail = {"BEHIND": f"Behind {base}", "DIRTY": f"Conflicts with {base}"}.get(status or "", "")
    if closed:
        state, detail = "failed", "Closed without merging"
    elif draft:
        state, detail = "next", "Still a draft"
    elif ready:
        detail = f"Ready to merge into {base}"
    elif reached and status == "BLOCKED":
        detail = "GitHub's rules block the merge"
    return Step(label="Merge", state=state, detail=detail)


def _seen_review(pull: PullFact, waiting: tuple[str, ...], refused: bool) -> Step:
    """The same words as on the PR's own page, from what the daily reading keeps."""
    state: StepState = "waiting"
    if refused or pull.rejected or pull.decision == "CHANGES_REQUESTED":
        state, detail = "failed", "Changes requested"
    elif waiting:
        detail = "Waiting for " + ", ".join(waiting)
    elif pull.decision == "REVIEW_REQUIRED":
        detail = "GitHub requires a review"
    elif pull.open_threads:
        detail = _count(pull.open_threads, "open thread")
    else:
        approved = pull.decision == "APPROVED" or any(
            s.head == pull.head and s.result in ("approved", "clean") for s in pull.signals
        )
        state, detail = "done", "Approved" if approved else "Not required"
    return Step(label="PR review", state=state, detail=detail)


def overview(
    run: Run | None,
    pull: PullFact | None,
    waiting: tuple[str, ...],
    *,
    mergeable: bool,
    refused: bool = False,
    left: bool = False,
) -> tuple[Step, ...]:
    """The same stages as `build`, without asking GitHub again.

    `refused` says that a local review of this revision holds blocking findings,
    `left` that a merged delivery still has a checkout to remove.
    """
    if run and not pull:
        return build(run)
    assert pull
    draft = pull.state == "draft"
    steps = (
        _local(run, draft=draft)
        if run
        else [
            Step(
                label="Pull request",
                state="done",
                detail=f"#{pull.key.number}" + (" · draft" if draft else ""),
            )
        ]
    )
    cleanup = [Step(label="Clean up", state="next")] if run and run.checkout != run.root else []
    reviewed = _seen_review(pull, waiting, refused)
    if pull.state == "merged":
        return (
            *steps,
            _ci(pull.checks),
            reviewed.model_copy(update={"state": "done"}),
            Step(label="Merge", state="done", detail=f"Into {pull.base}"),
            *(s.model_copy(update={"state": "waiting" if left else "done"}) for s in cleanup),
        )
    before = (_ci(pull.checks), reviewed)
    merge = _merge(
        pull.base,
        pull.merge_state,
        closed=pull.state == "closed",
        draft=draft,
        ready=mergeable,
        reached=all(step.state == "done" for step in before),
    )
    return (*steps, *before, merge, *cleanup)


_WORDS = {
    ("Plan", "active"): "Planning",
    ("Write", "active"): "Writing the change",
    ("Checks", "active"): "Checks are running",
    ("Review", "active"): "Reviewing the change",
    ("Pull request", "active"): "Publishing the pull request",
    ("CI", "active"): "CI is running",
    ("CI", "failed"): "CI failed",
    ("Checks", "failed"): "Checks failed",
    ("Clean up", "waiting"): "Merged. You can remove the local copy",
}


def headline(steps: tuple[Step, ...]) -> str:
    """What the first unfinished stage says, in a few words."""
    now = next((step for step in steps if step.state != "done"), None)
    if not now:
        return "Merged" if any(step.label == "Merge" for step in steps) else "Done"
    if now.label == "Merge":
        return now.detail or ("Not ready to merge" if now.lines else "Open")
    if words := _WORDS.get((now.label, now.state)):
        return words
    if now.label == "PR review" and now.detail:
        return now.detail
    said = {"active": "in progress", "waiting": "paused", "failed": "needs attention"}
    return f"{now.label} {said[now.state]}" if now.state in said else f"{now.label} is next"
