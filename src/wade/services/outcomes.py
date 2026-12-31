"""Reconcile local attempts, Crossby metadata and PR outcomes without updating a run."""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

from crossby import api

from wade.git.checkout import checkout_locations, origin_repository, primary_checkout
from wade.git.delivery import origin_fingerprint
from wade.models.activity import Exclusions
from wade.models.continuity import Checkout, PullRequestKey
from wade.models.magoo import MagooReview
from wade.models.outcomes import Downstream, Execution, Review, Sample, Statistics
from wade.models.published import BOT_LOGINS, PullHealth
from wade.models.recipe import Stage
from wade.models.run import Attempt, Finding, PlanRun, PublishedReview, Pull, Run
from wade.providers import published
from wade.services import (
    associations,
    continuity,
    delivery_preview,
    personal,
    project_setup,
    statistics,
)
from wade.services.delivery import gates, magoo, records


def _usage(
    root: Path, gaps: list[str], owners: list[api.UsageAttempt] | None = None
) -> dict[str, api.UsageAttempt]:
    try:
        options: dict[str, Any] = {"include_details": True} if hasattr(api, "UsageDetails") else {}
        history = api.query_usage_attempts(project=root, **options)
    except (api.UsageHistoryError, OSError, ValueError):
        gaps.append("Crossby history unavailable. Using local receipts.")
        return {}
    if history.skipped_records:
        gaps.append(f"Crossby skipped {history.skipped_records} unreadable records.")
    if owners is not None:
        owners.extend(
            a for a in history.attempts if a.project == root and a.app in {"magoo", "comitia"}
        )
    return {a.attempt_id: a for a in history.attempts if a.project == root and a.app == "wade"}


def _actor(attempt: Attempt) -> str:
    def label(tool: str, model: str | None, effort: str | None) -> str:
        return "/".join(x for x in (tool, model or "default", effort) if x)

    if person := attempt.participant:
        return label(person.tool, person.model, person.effort)
    panel = attempt.magoo.plan if attempt.magoo else attempt.comitia
    if not panel:
        return "unknown"
    members = dict.fromkeys(label(s.tool, s.model, s.effort) for s in panel.seats)
    tool = "magoo" if attempt.magoo else "comitia"
    return f"{tool}/{panel.recipe} ({', '.join(members)})"


def _execution(
    item: Attempt,
    row: api.UsageAttempt | None,
    active: bool,
    reports: dict[str, tuple[Finding, ...]],
) -> Execution:
    person = item.participant
    panel = item.magoo or item.comitia
    match = (
        row
        and person
        and row.attempt_id == item.id
        and row.app == "wade"
        and row.workflow == "wade." + item.stage
        and row.tool == person.tool
        and row.model == person.model
        and row.started_at == item.started
    )
    shared = row.usage if row and match and row.usage and row.usage.source.strip() else None
    local = item.usage if item.usage and item.usage.source.strip() else None
    usage = shared or local
    fallback = None
    if local and shared and local != shared:
        # A cumulative price cannot be copied onto an invocation. Preserve
        # the two sources so callers can explain a local fallback or conflict.
        if shared.scope == "session" and local.scope == "invocation":
            usage = local
            fallback = shared
        else:
            fallback = local
    panel_key = None
    if panel and panel.run_id:
        owner = "magoo" if item.magoo else "comitia"
        project = item.magoo.plan.root if item.magoo else item.comitia.root if item.comitia else ""
        panel_key = f"{owner}:{project}:{panel.run_id}"
    outcome = str(item.outcome)
    if outcome == "running" and not active:
        outcome = "interrupted"
    findings = item.assessment.findings if item.assessment else reports.get(item.id, ())
    return Execution(
        id=item.id,
        stage=item.stage,
        actor=_actor(item),
        target=item.head,
        base=item.base,
        round=item.round,
        focused=item.focused,
        outcome=outcome,
        covers_task=item.assessment.covers_task if item.assessment else None,
        docs=item.assessment.docs if item.assessment else None,
        docs_valid=item.docs_valid,
        started=item.started,
        finished=item.finished,
        source="panel"
        if panel
        else "crossby"
        if shared and usage is shared
        else "local"
        if usage
        else "missing",
        fallback=fallback,
        panel_key=panel_key,
        magoo=item.magoo.details if item.magoo else None,
        link=(item.id, row.tool.value, row.model) if match and row and not panel else None,
        signals=item.comitia.signals if item.comitia else None,
        provider_outcome=item.provider_outcome,
        provider_seconds=item.provider_seconds,
        retry=item.retry_of is not None,
        usage=usage if not panel else None,
        sessions=panel.sessions if panel else None,
        blockers=sum(f.blocking for f in findings),
        advisory=sum(not f.blocking for f in findings),
    )


def _internal(stage: Stage, calls: list[Execution], enabled: bool, target: str | None) -> Review:
    # An interrupted follow-up has its own execution record. Keep the last
    # completed assessment on its original target until a new one completes.
    actors = {call.actor: call.outcome for call in calls}
    completed = [a for a in calls if a.outcome == "succeeded"]
    for call in completed:
        if call.covers_task is False:
            actors[call.actor] = "incomplete coverage"
        else:
            actors[call.actor] = "findings" if call.blockers or call.advisory else "clean"
    last = (completed or calls)[-1] if calls else None
    result = actors[last.actor] if last else "not started" if enabled else "skipped"
    return Review(
        stage=stage,
        target=last.target if last else target,
        result=result,
        rounds=sum(not a.focused for a in completed),
        focused=sum(a.focused for a in completed),
        reviewers=actors,
        blockers=sum(a.blockers for a in calls),
        advisory=sum(a.advisory for a in calls),
        revised=any(a.target != last.target for a in completed) if last else False,
    )


def _published(
    run: Run, budget: PublishedReview | None, health: PullHealth | None, calls: list[Execution]
) -> Review:
    choice = run.preview.recipe.pr_review
    head = run.publication.confirmed.head if run.publication.confirmed else None
    if not choice or not head or not run.pr:
        return _internal("pr_review", [], bool(choice), head)
    if choice.runner == "magoo" and calls:
        return _internal("pr_review", calls, True, head)
    rounds = budget.heads.count(head) if budget else 0
    reviewers: dict[str, str] = {}
    named: set[str] = set()
    if choice.runner == "github":
        for bot, names in ((False, choice.reviewers), (True, choice.bots)):
            for name in names:
                actor = ("bot/" if bot else "github/") + name
                named.add(actor)
                if budget and any(
                    r.head == head and r.bot == bot and name in r.recipients
                    for r in budget.requests
                ):
                    reviewers[actor] = "pending"
        # A teammate may have requested or completed a review independently.
        # These observations never add rounds to the shared allowance.
        if health:
            if health.pr.head == head:
                for recipient in health.requested:
                    reviewers["github/" + recipient] = "pending"
                for name in health.triggered:
                    reviewers["bot/" + name] = "pending"
            aliases = {login: name for name, login in BOT_LOGINS.items()}
            for signal in health.reviews:
                # GitHub creates COMMENTED reviews for an author's own thread replies.
                if signal.head != head or signal.name == health.author:
                    continue
                name = aliases.get(signal.name, signal.name) if signal.bot else signal.name
                actor = ("bot/" if signal.bot else "github/") + name
                if signal.result != "commented" or reviewers.get(actor) in (None, "pending"):
                    reviewers[actor] = signal.result
    status = "skipped" if choice.optional and not rounds else "not started"
    if rounds or reviewers:
        status = "pending"
    approved = {actor for actor, result in reviewers.items() if result in ("approved", "clean")}
    if "changes requested" in reviewers.values():
        status = "changes requested"
    elif approved and named <= approved:
        status = "approved"
    return Review(stage="pr_review", target=head, result=status, rounds=rounds, reviewers=reviewers)


def _visible(run: Run, rules: Exclusions) -> bool:
    target = run.trusted or run.preview.target
    if target.config.exclude:
        rules = personal.combine(rules, target.config.exclude)
    place = Checkout(
        common_dir=run.common,
        path=run.checkout,
        repository=run.repository,
        branch=run.branch,
        head=run.head,
    )
    return associations.permitted(run.preview, rules) and personal.observes(
        place, rules, delivery=run
    )


def _visible_plan(plan: PlanRun, rules: Exclusions, gaps: list[str]) -> bool:
    visible = delivery_preview.plan_visible(plan, rules)
    if visible is None:
        gaps.append("ClickUp plan metadata withheld because of active task or list filters.")
    return bool(visible)


def _delivery(run: Run) -> Pull | None:
    # A feedback run can inherit a previous delivery while it is pending,
    # or finish with disputes only. Count only its own confirmed publication.
    # The checkout can advance beyond a shared draft before the next push.
    pub = run.publication
    if (
        pub.delivered
        and pub.delivered >= run.created
        and pub.confirmed
        and pub.confirmed.key == run.pr
    ):
        return pub.confirmed
    return None


def _observations(
    runs: list[Run], offline: bool, gaps: list[str]
) -> tuple[dict[str, PublishedReview], dict[PullRequestKey, PullHealth]]:
    budgets, observations = {}, {}
    deadline = time.monotonic() + 20
    for pull in {p.node_id: p for run in runs if (p := _delivery(run))}.values():
        key = pull.key
        try:
            budgets[pull.node_id] = records.pr_budget(pull, None)
        except (OSError, ValueError):
            gaps.append(f"PR #{key.number} · local review record unavailable.")
        if offline or key in observations:
            continue
        if time.monotonic() > deadline:
            gaps.append("Stopped refreshing older PRs after 20 seconds.")
            continue
        try:
            observations[key] = published.inspect(key)
            if observations[key].truncated:
                gaps.append(f"PR #{key.number} · partial GitHub review history.")
        except (OSError, ValueError):
            gaps.append(f"PR #{key.number} · GitHub unavailable.")
    return budgets, observations


def _sample(
    work: Run | PlanRun,
    calls: list[Execution],
    inline: PlanRun | None,
    health: PullHealth | None,
    budget: PublishedReview | None,
    corrections: list[Run],
) -> Sample:
    recipe = work.preview.recipe if isinstance(work, Run) else work.recipe
    revision = gates.digest(
        recipe.model_dump(mode="json", exclude={"complexity", "reason"}), work.methods
    )[:10]
    approvals = [*work.approvals, *(inline.approvals if inline else [])]
    started = min((a.at for a in approvals), default=None)
    reviews = [
        _internal(
            "plan_review",
            [a for a in calls if a.stage == "plan_review"],
            bool(recipe.plan_review),
            None,
        )
    ]
    phase = work.phase
    finished = delivered = draft = downstream = None
    feedback: Counter[str] = Counter()
    kind = "plan"
    selected = None
    if isinstance(work, Run):
        if work.comparison:
            selected = next(
                (
                    item.attempt_id
                    for item in work.comparison.options
                    if item.label == work.comparison.selected
                ),
                None,
            )
        started = work.created
        kind = (
            "feedback"
            if work.feedback
            else "continuation"
            if work.instructions
            else "implementation"
        )
        reviews.append(
            _internal(
                "implementation_review",
                [a for a in calls if a.stage == "implementation_review"],
                bool(recipe.implementation_review),
                work.head,
            )
        )
        # Sharing a disputed assessment as a draft is an explicit intervention.
        disputes = sum(a.action == "draft" for a in approvals)
        if disputes:
            reviews[-1] = reviews[-1].model_copy(update={"disputed": disputes})
        if work.feedback:
            feedback.update(work.feedback.outcomes.values())
        pub = work.publication
        if shared := _delivery(work):
            delivered = pub.delivered
            draft = shared.draft
            if health:
                current = health.pr
                downstream = Downstream(
                    head=current.head,
                    base=current.base,
                    merged_at=current.merged_at,
                    state="draft"
                    if current.draft and current.state == "OPEN"
                    else current.state.lower(),
                    changed_head=current.head != shared.head,
                    changed_base=current.base != shared.base,
                )
            pr_review = _published(
                work, budget, health, [a for a in calls if a.stage == "pr_review"]
            )
            answers = Counter(
                state for r in corrections if r.feedback for state in r.feedback.outcomes.values()
            )
            reviews.append(
                pr_review.model_copy(
                    update={
                        "revised": any(
                            r.publication.pushed and r.publication.pushed != r.start
                            for r in corrections
                        ),
                        "disputed": answers["disputed"],
                        "resolved_threads": answers["resolved"],
                        "addressed": answers["addressed"],
                    }
                )
            )
        else:
            waiting = work.phase != "published" and recipe.pr_review is not None
            reviews.append(_internal("pr_review", [], waiting, None))
        if work.phase == "published":
            finished = delivered or work.updated
    elif work.phase == "ready":
        finished = max((a.finished for a in calls if a.finished), default=None)
    return Sample(
        id=work.id,
        kind=kind,
        title=work.preview.task.title if isinstance(work, Run) else None,
        task=work.preview.key if isinstance(work, Run) else work.task,
        recipe=recipe.name,
        revision=revision,
        complexity=recipe.complexity,
        had_plan=work.supplied if isinstance(work, PlanRun) else recipe.planning == "reuse",
        planning=recipe.planning,
        phase=phase,
        started=started,
        elapsed_seconds=(finished - started).total_seconds()
        if finished and started and finished >= started
        else None,
        interventions=sum(a.action not in {"launch", "plan"} for a in approvals),
        repairs=work.repairs if isinstance(work, Run) else 0,
        attempts=tuple(a.id for a in calls),
        selected_alternative=selected,
        reviews=tuple(reviews),
        pr=work.pr if isinstance(work, Run) else None,
        delivered=delivered,
        draft=draft,
        downstream=downstream,
        feedback=dict(feedback),
    )


def _refresh_magoo(
    root: Path, attempts: dict[str, Execution], panels: dict[str, MagooReview], gaps: list[str]
) -> None:
    """Spend one window on visible reviews, newest first. Never rewrite a saved receipt."""
    deadline = time.monotonic() + 20
    for call in reversed(statistics.distinct(list(attempts.values()))):
        receipt = panels.get(call.id)
        if not receipt or not receipt.sessions or not receipt.sessions.summary:
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            gaps.append("Stopped refreshing Magoo after 20 seconds. Using saved data.")
            break
        if latest := magoo.refresh(root, receipt, timeout=remaining):
            attempts[call.id] = call.model_copy(update={"magoo": latest})
        else:
            gaps.append(f"Magoo run {receipt.run_id} · refresh unavailable. Using saved data.")


def collect(
    repo: str | None = None,
    *,
    offline: bool = False,
    refresh_magoo: bool = False,
    owner_history: bool = False,
    evidence: Callable[[str, Attempt, tuple[Finding, ...], Exclusions], None] | None = None,
) -> Statistics:
    path, _ = continuity.resume_target(repo)
    root = primary_checkout(path)
    _, common = checkout_locations(root)
    registration = personal.registration(common)
    rules = personal.project_exclusions(root, registration.exclude if registration else None)
    repository = origin_repository(root)
    origin = origin_fingerprint(root)
    gaps = ["Offline · base rules from local origin refs, no live PR outcomes."] if offline else []

    @cache
    def base_rules(branch: str) -> Exclusions | None:
        try:
            return project_setup.target_exclusions(root, common, branch, offline=offline)
        except project_setup.SETUP_ERRORS:
            gaps.append(
                "Work hidden because base settings are unavailable. Refresh origin and retry."
            )
            return None

    runs = []
    for run in records.history(common):
        if run.root != root or run.repository != repository or not _visible(run, rules):
            continue
        current = base_rules(run.preview.target.base)
        if current is not None and _visible(run, personal.combine(rules, current)):
            runs.append(run)

    plans: dict[str, PlanRun] = {}
    standalone = []
    for plan in records.plans(common):
        if plan.root != root or plan.origin != origin:
            continue
        if plan.inline:
            plans[plan.id] = plan  # Joined only to a visible delivery.
            continue
        if not _visible_plan(plan, rules, gaps):
            continue
        combined = rules
        for base in delivery_preview.plan_bases(plan):
            current = base_rules(base)
            if current is None:
                break
            combined = personal.combine(combined, current)
        else:
            if _visible_plan(plan, combined, gaps):
                standalone.append(plan)
    budgets, observations = _observations(
        [r for r in runs if r.pr and r.pr.repository == repository], offline, gaps
    )
    # Standalone owner history has no WADE task binding. Never include it
    # when local exclusions could hide the work it describes.
    owners: list[api.UsageAttempt] = []
    include = owner_history and rules == Exclusions()
    history = (
        _usage(root, gaps, owners if include else None) if runs or standalone or include else {}
    )
    corrections: dict[tuple[PullRequestKey, str], list[Run]] = defaultdict(list)
    for followup in runs:
        if followup.feedback and followup.pr:
            corrections[followup.pr, followup.start].append(followup)
    attempts: dict[str, Execution] = {}
    panels: dict[str, MagooReview] = {}
    ids: dict[str, tuple[str, ...]] = {}
    work_items: list[Run | PlanRun] = [*runs, *standalone]
    work_items.sort(key=lambda w: w.updated, reverse=True)
    for work in work_items:
        inline = plans.get(work.id) if isinstance(work, Run) else None
        items = {a.id: a for a in work.attempts}
        if inline and inline.inline:
            # Inline work shares its parent's task and visibility, including the ClickUp list.
            items.update({a.id: a for a in inline.attempts})
        reports: dict[str, tuple[Finding, ...]] = {}
        if (
            isinstance(work, Run)
            and (shared := _delivery(work))
            and (budget := budgets.get(shared.node_id))
        ):
            items.update({a.id: a for a in budget.attempts if a.head == shared.head})
            reports = {r.id: r.findings for r in budget.reports}
        ids[work.id] = tuple(items)
        active = records.busy(work) if isinstance(work, Run) else records.controller_alive(work)
        for item in items.values():
            if evidence and isinstance(work, Run) and item.outcome == "succeeded":
                current = base_rules(work.preview.target.base)
                if current is not None:
                    findings = (
                        item.assessment.findings if item.assessment else reports.get(item.id, ())
                    )
                    effective = personal.combine(rules, current)
                    if extra := (work.trusted or work.preview.target).config.exclude:
                        effective = personal.combine(effective, extra)
                    evidence(work.id, item, findings, effective)
            previous = attempts.get(item.id)
            if previous and (
                not item.finished or (previous.finished and previous.finished >= item.finished)
            ):
                continue
            if refresh_magoo and not offline:
                panels.pop(item.id, None)
                if item.magoo and item.outcome == "succeeded" and item.magoo.method_version:
                    panels[item.id] = item.magoo
            attempts[item.id] = _execution(
                item,
                history.get(item.id),
                records.alive(item.magoo.owner) if item.magoo else active,
                reports,
            )

        if isinstance(work, Run) and work.comparison:
            # Preserve the provider's successful response and its cost. The WADE
            # attempt still failed if it produced no usable local change.
            for option in work.comparison.options:
                call = attempts.get(option.attempt_id or "")
                if call and call.outcome == "succeeded" and option.problem is not None:
                    attempts[call.id] = call.model_copy(update={"outcome": "proposal_failed"})

    if panels:
        _refresh_magoo(root, attempts, panels, gaps)

    # Use the same completed receipt for a stage's outcome and its cost, even if
    # a more recently saved run still has a stale copy of a shared attempt.
    samples = []
    for work in work_items:
        inline = plans.get(work.id) if isinstance(work, Run) else None
        calls = [attempts[key] for key in ids[work.id]]
        health = budget = None
        later: list[Run] = []
        if isinstance(work, Run) and (shared := _delivery(work)):
            key = shared.key
            pub = work.publication
            health = observations.get(key)
            if health and (
                shared.node_id != health.pr.node_id
                or pub.repository_id != health.repository_id
                or health.pr.key != key
            ):
                health = None
                gaps.append(f"PR #{key.number} · identity not verified.")
            budget = budgets.get(shared.node_id)
            later = corrections.get((key, shared.head), [])
        samples.append(_sample(work, calls, inline, health, budget, later))
    return statistics.compare(samples, attempts, gaps).model_copy(
        update={"owner_calls": tuple(owners)}
    )
