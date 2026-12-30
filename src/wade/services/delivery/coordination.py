"""One published review allowance, shared by implementation, feedback and other clones."""

from __future__ import annotations

import shlex
from datetime import UTC, datetime
from pathlib import Path

from wade.git import candidate
from wade.git.checkout import checkout_locations, origin_repository
from wade.models.continuity import PullRequestKey
from wade.models.published import BOT_LOGINS, TRIGGERS, PullHealth, ReviewSignal, ReviewStatus
from wade.models.recipe import ReviewChoice
from wade.models.run import PublishedReview, Pull, Reply, ReviewReport, ReviewRequest, Run
from wade.providers import published
from wade.services import approval
from wade.services.delivery import feedback, magoo, records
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
    health = published.inspect(key)
    return health, next(records.pr_runs(common, health.pr), None)


def _matches_delivery(run: Run, health: PullHealth) -> bool:
    """Use the same live comparison for suggestions and actual requests."""
    pr = health.pr
    pub = run.publication
    return (
        run.matches_pr(pr)
        and pub.delivered is not None
        and pub.repository_id == health.repository_id
        and run.repository == pr.key.repository
        and run.destination_branch == pr.branch
        and run.preview.target.base == pr.base
        and pub.confirmed is not None
        and pub.confirmed.head == run.head == pr.head
    )


def verify(run: Run, health: PullHealth) -> None:
    """Check delivery independently of review results and approvals."""
    if run.phase != "published":
        raise DeliveryError("Finish or resume the current delivery first.")
    candidate.verify_source(run)
    if not _matches_delivery(run, health):
        raise DeliveryError("The PR differs from the confirmed delivery. Check the head and base.")
    latest = next(records.pr_runs(run.common, health.pr), None)
    if not latest or latest.id != run.id or records.conflict(run):
        raise DeliveryError("Finish or resume the current delivery first.")


def recipients(choice: ReviewChoice | None) -> str:
    if choice and choice.runner == "magoo" and choice.optional:
        return f"Magoo {choice.profile} (local PR review)"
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


def magoo_report(
    budget: PublishedReview, head: str, profile: str | None, *, base: str | None
) -> ReviewReport | None:
    """Return the latest matching report, including usable partial findings."""
    for item in reversed(budget.attempts):
        receipt = item.magoo
        if (
            item.head == head
            and (base is None or item.base == base)
            and receipt
            and receipt.plan.recipe == budget.magoo_profile == profile
            and ((item.outcome == "succeeded" and receipt.method_version) or item.incomplete)
            and receipt.plan.target.kind == "pr"
        ):
            report = next((r for r in budget.reports if r.head == head and r.id == item.id), None)
            if report and (base is None or report.base in (None, base)):
                return report
    return None


def _running(budget: PublishedReview) -> bool:
    return any(
        a.outcome == "running" and a.magoo and records.alive(a.magoo.owner)
        for a in budget.attempts[-1:]
    )


def unlinked_message(pr: Pull) -> str:
    if pr.state != "OPEN":
        return f"PR #{pr.key.number} is {pr.state.lower()}. No linked delivery in this clone."
    return "No linked delivery in this clone. Adopt this PR to request reviews or merge."


def status(health: PullHealth, run: Run | None) -> ReviewStatus:
    pr = health.pr
    active = pr.state == "OPEN"
    budget = records.pr_budget(pr, None)
    choice = run.preview.recipe.pr_review if run and run.publication.confirmed else None
    # A different clone can show the same review history. Only the delivery's
    # recipe can authorize a request or make a review mandatory.
    roster = choice or budget
    uses_magoo = choice.runner == "magoo" if choice else budget.magoo_profile is not None
    notes: list[str] = []
    missing, actions = [], []
    manual = []
    magoo_available = False
    local_blockers = 0
    available = bool(active and run and run.phase == "published" and _matches_delivery(run, health))
    history = [r for r in budget.requests if r.head == pr.head]
    if run:
        notes.extend(a.warning for a in run.attempts if a.warning)
    if health.truncated:
        notes.append("Partial GitHub history. Check the PR for earlier activity.")
    if not run:
        notes.append(unlinked_message(pr))
    elif active and run.phase != "published":
        notes.append(f"Delivery in progress. Continue with wade resume --pr {pr.key.number}.")
    elif active and not available:
        notes.append(
            "The PR changed since delivery. Check its head and base before requesting review."
        )
    elif not choice:
        notes.append("WADE review requests disabled.")
    if uses_magoo:
        profile = choice.profile if choice else budget.magoo_profile
        report = magoo_report(budget, pr.head, profile, base=health.base_head)
        for attempt in budget.attempts:
            receipt = attempt.magoo
            if not receipt or not attempt.head:
                continue
            outcome = attempt.outcome
            label = str(outcome)
            if outcome == "running" and not records.alive(receipt.owner):
                label = "interrupted"
            if attempt.incomplete:
                label = attempt.incomplete
            elif outcome == "succeeded":
                noun = "blocker" if len(receipt.blockers) == 1 else "blockers"
                label = f"run {receipt.run_id} · {len(receipt.blockers)} {noun}"
            if receipt.held_blockers:
                label += f" · {receipt.held_blockers} held back"
            if receipt.plan.target.base_revision != health.base_head:
                label += " · earlier base"
            sha = receipt.plan.target.checkout_revision
            notes.append(f"Local Magoo {receipt.plan.recipe} · {sha[:10]} · {label}")
        if not report or report.incomplete:
            expected = not choice.optional if choice else budget.magoo_expected
            if expected or pr.head in budget.heads:
                missing.append("Magoo")
            magoo_available = bool(choice) and available and not pr.draft and not _running(budget)
        if report and report.findings:
            local_blockers = sum(f.blocking for f in report.findings)
            if available and choice:
                notes.append(f"Review local findings with wade feedback --pr {pr.key.number}.")
    elif not roster.bots and not roster.reviewers:
        # Skipping an unavailable name keeps the delivery moving. A required
        # review still needs approval on this commit before a merge.
        if (
            run
            and choice
            and choice.required
            and "pr_review" in (run.trusted or run.preview.target).config.project.required_reviews
            and not any(
                not item.bot
                and item.name != health.author
                and latest(health.reviews, pr.head, item.name, False) == "approved"
                for item in health.reviews
                if item.head == pr.head
            )
        ):
            missing.append("a human reviewer")
        if available and choice:
            notes.append("Open for human review.")
    else:
        for bot, names in ((False, roster.reviewers), (True, roster.bots)):
            sent = {name for r in history if r.bot == bot for name in r.recipients}
            for name in names:
                result = latest(health.reviews, pr.head, name, bot)
                if result in ("approved", "clean"):
                    continue
                missing.append(name)
                already = name in (health.triggered if bot else health.requested)
                if already or name in sent or result in ("running", "changes requested"):
                    if name in sent and not already and not result:
                        notes.append(f"{name} request unconfirmed. Check GitHub.")
                elif not available or not choice:
                    continue
                elif bot:
                    if name not in choice.automatic:
                        actions.append(ReviewRequest(head=pr.head, recipients=(name,), bot=True))
                else:
                    manual.append(name)
        if manual:
            actions.insert(0, ReviewRequest(head=pr.head, recipients=tuple(manual)))
    if active and pr.draft:
        notes.append("Draft. Review requests wait until ready.")
    if pr.draft or not active or health.truncated:
        actions.clear()
    return ReviewStatus(
        url=pr.url,
        base=pr.base,
        head=pr.head,
        state="draft" if active and pr.draft else pr.state.lower(),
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
        magoo_available=magoo_available,
        local_blockers=local_blockers,
        notes=tuple(notes),
    )


def _command(run: Run, *, request: bool = True) -> str:
    assert run.pr
    args = ["wade", "review", "pr", "--repo", str(run.root), "--pr", str(run.pr.number)]
    if request:
        args.append("--request")
    return shlex.join(args)


def _ready_review(run: Run) -> ReviewChoice | None:
    """A dispute-only reply can be published without pushing a candidate."""
    publication = run.publication
    pr = publication.confirmed
    if not run.pr or not pr or pr.draft or not publication.pushed or publication.pushed != run.head:
        return None
    choice = run.preview.recipe.pr_review
    if not choice or (choice.runner == "github" and not (choice.bots or choice.reviewers)):
        return None
    return choice


def _requestable_review(run: Run) -> ReviewChoice | None:
    """Automatic GitHub bots have review status but need no launch request."""
    choice = _ready_review(run)
    if choice and choice.runner == "github" and not recipients(choice):
        return None
    return choice


def review_on_exit(run: Run) -> ReviewChoice | None:
    choice = _requestable_review(run)
    if choice and choice.optional and not run.request_review:
        return None
    return choice


def review_status_hint(run: Run) -> str:
    choice = _ready_review(run)
    if not choice or (choice.optional and not run.request_review and not choice.automatic):
        return ""
    name = "Magoo" if choice.runner == "magoo" else "GitHub"
    return f"\n{name} review status · {_command(run, request=False)}"


def _magoo_request(run: Run, health: PullHealth, *, launch: bool) -> str:
    pr = health.pr
    choice = run.preview.recipe.pr_review
    assert choice and choice.runner == "magoo"
    budget = records.pr_budget(pr, None)
    latest = magoo_report(budget, pr.head, choice.profile, base=health.base_head)
    if _running(budget) or (latest and not latest.incomplete) or pr.draft or pr.state != "OPEN":
        return "No additional Magoo review to start."
    spent = len(budget.heads)
    extend = spent >= budget.limit
    if launch and (extend or pr.head in budget.heads):
        return f"Review pending. To approve another full round, use {_command(run)}."
    prior = magoo.previous(budget.attempts)
    attempt = magoo.preview(run, spent + 1, prior, health=health)
    assert attempt.magoo
    plan = attempt.magoo.plan
    preapproved = launch and any(a.action == "launch" for a in run.approvals)
    if not preapproved:
        action = "Add one round and run" if extend else "Run"
        follow = f" with --prior {plan.prior}" if plan.prior else ""
        if not approval.confirm_action(
            f"{action} a full review of {pr.url} at {pr.head[:10]} → {pr.base}{follow}? "
            f"{spent}/{budget.limit} used. {magoo.describe(plan.method())}",
            _command(run),
            f"Run a full review of PR #{pr.key.number} on this computer? "
            + (
                f"All {budget.limit} rounds are used, so this adds one."
                if extend
                else f"This is round {spent + 1} of {budget.limit}."
            )
            + f" {magoo.describe(plan.method())}",
        ):
            return "Review declined. The PR stays ready."
    before = published.inspect(pr.key)
    verify(run, before)
    if before.pr.state != "OPEN" or before.pr.draft or before.base_head != health.base_head:
        raise DeliveryError("The PR changed during review preview. Refresh first.")
    reserved = records.pr_budget(pr, choice, attempt=attempt, extend=extend)
    latest = magoo_report(reserved, pr.head, choice.profile, base=health.base_head)
    report = None
    try:
        findings = magoo.execute(attempt, prior)
        # A failed retry cannot supersede findings on the same PR revision.
        target = attempt.magoo.plan.target
        if (
            attempt.incomplete
            and latest
            and latest.incomplete
            and latest.head == target.checkout_revision
            and latest.base in (None, target.base_revision)
        ):
            findings = magoo.carry_forward(latest.findings, findings)
        report = ReviewReport(
            id=attempt.id,
            head=attempt.magoo.plan.target.checkout_revision,
            base=attempt.magoo.plan.target.base_revision,
            findings=findings,
            incomplete=bool(attempt.incomplete),
        )
        magoo.capture_usage(attempt.magoo)
    finally:
        attempt.finished = datetime.now(UTC)
        records.pr_budget(pr, choice, attempt=attempt, report=report, extend=extend)
    after = published.inspect(pr.key)
    noun = "finding" if len(findings) == 1 else "findings"
    message = (
        attempt.incomplete or f"Local Magoo review {attempt.magoo.run_id} · {len(findings)} {noun}."
    )
    if attempt.incomplete:
        message += f" Retry with {_command(run)}."
    if after.pr.state != "OPEN":
        message += f" PR #{pr.key.number} is {after.pr.state.lower()}."
    if after.pr.head != pr.head or after.pr.base != pr.base or after.base_head != health.base_head:
        return message + " Magoo reviewed an earlier head or base."
    if findings and after.pr.state == "OPEN":
        message += f" Inspect them with wade feedback --pr {pr.key.number}."
    return message


def request(run: Run, health: PullHealth, *, launch: bool = False) -> str:
    verify(run, health)
    view = status(health, run)
    choice = run.preview.recipe.pr_review
    if choice and choice.runner == "magoo":
        return _magoo_request(run, health, launch=launch)
    if not choice or not view.actions:
        return "No additional request to send."
    pr = health.pr
    budget = records.pr_budget(pr, None)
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
            f"Request a review of PR #{pr.key.number} from {names}?"
            + (f" All {view.limit} rounds are used, so this adds one." if extend else ""),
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
        records.pr_budget(pr, choice, request=op, extend=extend)
        try:
            published.request(pr, op)
        except SETUP_ERRORS:
            return (
                f"Request unconfirmed for {', '.join(op.recipients)}. Check GitHub.\n"
                f"Review status · {_command(run, request=False)}"
            )
        sent.extend(op.recipients)
    return "Requested " + ", ".join(sent) + "." if sent else "No additional request to send."


def after_launch(run: Run, reply: Reply) -> Reply:
    """Ask in the launching terminal only after the writer has its PR link and exits."""
    choice = _requestable_review(run)
    if reply.kind != "published" or not choice or not run.pr:
        return reply
    try:
        if choice.optional and not run.request_review:
            note = f"Optional review status · {_command(run, request=False)}"
        else:
            note = request(run, published.inspect(run.pr), launch=True)
    except SETUP_ERRORS as exc:
        note = f"Review not confirmed. {exc}"
    return reply.model_copy(update={"message": reply.message + "\n" + note})
