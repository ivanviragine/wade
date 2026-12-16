"""One published review allowance, shared by implementation, feedback and other clones."""

from __future__ import annotations

import shlex
from pathlib import Path

from wade.git import candidate
from wade.git.checkout import checkout_locations, origin_repository
from wade.models.continuity import PullRequestKey
from wade.models.published import BOT_LOGINS, TRIGGERS, PullHealth, ReviewSignal, ReviewStatus
from wade.models.recipe import ReviewChoice
from wade.models.run import Reply, ReviewRequest, Run
from wade.providers import published
from wade.services import approval
from wade.services.delivery import feedback, records
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import SETUP_ERRORS


def lookup(path: Path, number: int | None) -> tuple[PullHealth, Run | None]:
    root, common = checkout_locations(path)
    if number is None:
        choices = feedback.targets(root, None)
        if len(choices) != 1:
            raise DeliveryError("Select a PR with --pr NUMBER.")
        key = choices[0].key
    else:
        repository = origin_repository(root)
        if not repository:
            raise DeliveryError("Select a checkout with a GitHub origin.")
        key = PullRequestKey(repository=repository, number=number)
    run = next((r for r in records.history(common) if r.pr == key), None)
    return published.inspect(key), run


def verify(run: Run, health: PullHealth) -> None:
    """Check delivery independently of review results and approvals."""
    candidate.verify_source(run)
    pr = health.pr
    pub = run.publication
    if (
        not pub.confirmed
        or not pub.delivered
        or pub.repository_id != health.repository_id
        or run.repository != pr.key.repository
        or run.pr != pr.key
        or pub.confirmed.key != pr.key
        or pub.confirmed.node_id != pr.node_id
        or run.branch != pr.branch
        or run.preview.target.base != pr.base
        or pub.confirmed.head != pr.head
        or run.head != pr.head
    ):
        raise DeliveryError("The PR differs from the confirmed delivery. Check the head and base.")
    latest = next((r for r in records.history(run.common) if r.pr == pr.key), None)
    if not latest or latest.id != run.id or run.phase != "published" or records.conflict(run):
        raise DeliveryError("Finish or resume the current delivery first.")


def recipients(choice: ReviewChoice | None) -> str:
    if not choice or choice.runner != "github":
        return ""
    return ", ".join(
        (
            *choice.reviewers,
            *(TRIGGERS[name] for name in choice.bots if name not in choice.automatic),
        )
    )


def latest(reviews: tuple[ReviewSignal, ...], head: str, name: str, bot: bool) -> str | None:
    actor = BOT_LOGINS.get(name, name) if bot else name
    reply = None
    for review in reversed(reviews):
        if (review.name, review.bot, review.head) == (actor, bot, head):
            if review.result != "commented":
                return review.result
            reply = review.result
    return reply


def status(health: PullHealth, run: Run | None) -> ReviewStatus:
    pr = health.pr
    budget = records.pr_budget(pr.key, None)
    choice = run.preview.recipe.pr_review if run else None
    notes, missing, actions = [], [], []
    manual = []
    history = [r for r in budget.requests if r.head == pr.head]
    if health.truncated:
        notes.append("Partial GitHub history. Check the PR for earlier activity.")
    if not run:
        notes.append("No linked delivery. Adopt this PR to request reviews or merge.")
    elif not choice:
        notes.append("WADE review requests disabled.")
    elif choice.runner == "magoo":
        missing.append("Magoo")
    elif not choice.bots and not choice.reviewers:
        notes.append("Open for human review.")
    else:
        for bot, names in ((False, choice.reviewers), (True, choice.bots)):
            sent = {name for r in history if r.bot == bot for name in r.recipients}
            for name in names:
                result = latest(health.reviews, pr.head, name, bot)
                if result in ("approved", "clean"):
                    continue
                missing.append(name)
                already = name in (health.triggered if bot else health.requested)
                if already or name in sent or result in ("running", "changes requested"):
                    if name in sent and not already and not result:
                        notes.append(f"{name} request unconfirmed. Check GitHub before retrying.")
                elif bot:
                    if name not in choice.automatic:
                        actions.append(ReviewRequest(head=pr.head, recipients=(name,), bot=True))
                else:
                    manual.append(name)
        if manual:
            actions.insert(0, ReviewRequest(head=pr.head, recipients=tuple(manual)))
    if pr.draft:
        notes.append("Draft. Review requests wait until ready.")
    if pr.draft or pr.state != "OPEN" or health.truncated:
        actions.clear()
    return ReviewStatus(
        url=pr.url,
        base=pr.base,
        head=pr.head,
        state="draft" if pr.draft else pr.state.lower(),
        checks=health.checks,
        decision=health.decision,
        open_threads=health.unresolved,
        rounds=len(budget.heads),
        limit=budget.limit,
        required=bool(choice and choice.required),
        reviews=health.reviews,
        requested=health.requested,
        triggered=health.triggered,
        missing=tuple(missing),
        actions=tuple(actions),
        notes=tuple(notes),
    )


def _command(run: Run) -> str:
    assert run.pr
    return shlex.join(
        ["wade", "review", "pr", "--repo", str(run.root), "--pr", str(run.pr.number), "--request"]
    )


def request(run: Run, health: PullHealth, *, launch: bool = False) -> str:
    verify(run, health)
    view = status(health, run)
    choice = run.preview.recipe.pr_review
    if not choice or not view.actions:
        return "No additional request to send."
    pr = health.pr
    budget = records.pr_budget(pr.key, None)
    extend = view.rounds >= view.limit and pr.head not in budget.heads
    names = ", ".join(TRIGGERS[r] if a.bot else r for a in view.actions for r in a.recipients)
    if launch and extend:
        return f"No rounds left. To approve one more, use {_command(run)}."
    if not (
        launch
        and run.request_review
        and any(a.action == "launch" and a.request_review for a in run.approvals)
    ):
        action = "Add one review round and request" if extend else "Request"
        if not approval.confirm_action(
            f"{action} {names} on {pr.url} at {pr.head[:10]} → {pr.base} "
            f"({view.rounds}/{view.limit} rounds used)?",
            _command(run),
        ):
            return "Review request declined. The PR stays ready."
    sent: list[str] = []
    for op in view.actions:
        before = published.inspect(pr.key)
        verify(run, before)
        pending = status(before, run)
        # A teammate can request part of an approved batch during the prompt.
        needed = {name for a in pending.actions if a.bot == op.bot for name in a.recipients}
        remaining = tuple(name for name in op.recipients if name in needed)
        if not remaining:
            continue
        op = op.model_copy(update={"recipients": remaining})
        records.pr_budget(pr.key, choice, request=op, extend=extend)
        try:
            published.request(pr, op)
        except SETUP_ERRORS:
            return (
                f"Request unconfirmed for {', '.join(op.recipients)}. Check GitHub. "
                f"Continue unsent requests with {_command(run)}."
            )
        sent.extend(op.recipients)
    return "Requested " + ", ".join(sent) + "." if sent else "No additional request to send."


def after_launch(run: Run, reply: Reply) -> Reply:
    """Ask in the launching terminal only after the writer has its PR link and exits."""
    choice = run.preview.recipe.pr_review
    if (
        reply.kind != "published"
        or not choice
        or not run.pr
        or not run.publication.confirmed
        or run.publication.confirmed.draft
        or run.publication.pushed != run.head
        or not recipients(choice)
    ):
        return reply
    try:
        if choice.optional and not run.request_review:
            note = f"Optional review available with {_command(run)}."
        else:
            note = request(run, published.inspect(run.pr), launch=True)
    except SETUP_ERRORS as exc:
        note = f"Review pending. {exc} Check with {_command(run)}."
    return reply.model_copy(update={"message": reply.message + "\n" + note})
