"""Project the latest delivery in each checkout into the same local rows as ordinary work."""

from __future__ import annotations

from datetime import date

from wade.models.activity import Location
from wade.models.config import ProviderID
from wade.models.continuity import Checkout
from wade.models.daily import (
    Association,
    DeliveryFact,
    LocalWork,
    ProjectFacts,
    PullFact,
    TaskFact,
    Work,
)
from wade.models.run import Run
from wade.services import associations, personal, status_hints
from wade.services.delivery import coordination, questions, records, terminal


def outstanding(work: Work) -> tuple[str, ...]:
    """The daily cache can describe missing reviews. It cannot authorize a merge."""
    if work.uncertain:
        return ()
    waiting = []
    for pull in work.pulls:
        if pull.state != "ready":
            continue
        for row in work.local:
            run = row.delivery
            if (
                not run
                or not run.matches_pr(pull)
                or run.head != pull.head
                or run.base != pull.base
            ):
                continue
            if run.magoo_pending or (
                run.magoo_base and pull.base_head and run.magoo_base != pull.base_head
            ):
                waiting.append("Magoo")
            for bot, names in ((False, run.reviewers), (True, run.bots)):
                for name in names:
                    if coordination.latest(pull.signals, pull.head, name, bot) not in (
                        "approved",
                        "clean",
                        "changes requested",
                    ):
                        waiting.append(name)
    return tuple(dict.fromkeys(waiting))


def refused(work: Work, pull: PullFact) -> bool:
    """A local review of this revision found something that stops the merge."""
    saved = (row.delivery for row in work.local)
    return any(run and run.local_blockers and run.reviewed(pull) for run in saved)


def mergeable(work: Work) -> bool:
    """Suggest a merge only on positive evidence. The merge itself checks everything again."""
    if work.uncertain or work.waiting_for or len(work.pulls) != 1:
        return False
    [pull] = work.pulls
    if (
        not pull.author
        or pull.state != "ready"
        or pull.merge_state != "CLEAN"
        or pull.checks not in (None, "SUCCESS")
        or pull.open_threads != 0
        or pull.rejected
        or refused(work, pull)
    ):
        return False
    if pull.decision:
        return pull.decision == "APPROVED"
    # Without a review rule on GitHub, the recipe says who had to look at this exact commit.
    return any(
        run
        and run.phase == "published"
        and run.matches_pr(pull)
        and (run.head, run.base) == (pull.head, pull.base)
        and all(
            coordination.latest(pull.signals, pull.head, name, bot) in ("approved", "clean")
            for bot, names in ((False, run.reviewers), (True, run.bots))
            for name in names
        )
        for run in (row.delivery for row in work.local)
    )


def progress(run: Run) -> DeliveryFact:
    last = run.checks[-1] if run.checks else None
    publication = run.publication
    choice = run.preview.recipe.pr_review
    budget = records.saved_budget(run) if choice else None
    watching = choice and (not choice.optional or (budget and run.head in budget.heads))
    local = bool(choice and choice.runner == "magoo")
    # Join to the observed base after loading the live or cached provider feed.
    report = (
        coordination.magoo_report(budget, run.head, choice.profile, base=None)
        if local and choice and budget and run.head
        else None
    )
    question_action = None
    if question := run.scope_question:
        if post := question.post:
            question_action = (
                f"Check for a reply from @{post.login}"
                if post.comment_id
                else "Check whether the question reached GitHub"
            )
        else:
            question_action = "Answer the parked question"
    return DeliveryFact(
        pending_moves={
            a.when: a.status
            for a in run.status_actions
            if run.phase == "published" and status_hints.pending(run, a)
        },
        question_action=question_action,
        askable=questions.postable(run),
        run_id=run.id,
        terminal=terminal.identity(run),
        recipe=run.preview.recipe.name,
        tool=run.preview.recipe.writer.tool,
        reviewers=choice.reviewers if choice and watching else (),
        bots=choice.bots if choice and watching else (),
        rounds=len(budget.heads) if budget else 0,
        review_limit=budget.limit if budget else 0,
        magoo_pending=bool(local and watching and (not report or report.incomplete)),
        magoo_base=report.base if report else None,
        local_findings=len(report.findings) if report else 0,
        local_blockers=sum(f.blocking for f in report.findings) if report else 0,
        phase=run.phase,
        base=run.preview.target.base,
        destination_branch=run.destination_branch,
        head=run.head,
        pr=run.pr,
        pr_node_id=publication.confirmed.node_id if publication.confirmed else None,
        started=any(a.stage in ("writer", "alternative") for a in run.attempts),
        checked_at=last.at if last else None,
        passed=last.passed if last else None,
        delivered=publication.delivered,
        covers_task=bool(
            publication.covers_task
            and publication.delivered
            and publication.confirmed
            and publication.confirmed.key == run.pr
            and publication.confirmed.head == run.head
            and publication.confirmed.base == run.preview.target.base
        ),
    )


def attach(facts: ProjectFacts, day: date) -> None:
    """A run is its own verified link. Never turn it into a rewritable personal link."""
    try:
        runs = records.history(facts.project.common_dir)
    except records.DeliveryError:
        facts.gaps.append("delivery records unavailable")
        return
    seen: set[str] = set()
    for run in runs:
        if run.repository != facts.primary.repository or run.root != facts.project.root:
            continue
        place = Checkout(
            common_dir=run.common,
            path=run.checkout,
            branch=run.branch,
            head=run.start,
            repository=run.repository,
        )
        name = associations.filename(place)
        if name in seen:
            continue
        seen.add(name)
        key = run.preview.key
        if not associations.permitted(run.preview, facts.rules) or not personal.observes(
            place, facts.rules, delivery=run
        ):
            facts.hidden.add(run.branch)
            facts.local.pop(name, None)
            # The task can move again, including to a different allowed list.
            # Carry only its identity until a fresh provider read permits it.
            if (
                key.provider == ProviderID.CLICKUP
                and associations.permitted(run.preview, facts.rules)
                and associations.withheld(run.common, key)
            ):
                facts.recheck.add(key)
            continue
        row = facts.local.get(name)
        # A later park can be separate work on a reused branch. Keep the
        # delivered PR and its review evidence independent of that handoff.
        saved = row.checkpoint if row else None
        if (
            saved
            and run.phase == "published"
            and run.publication.delivered
            and saved.saved_at > run.publication.delivered
            and saved.snapshot.checkout.head != run.head
            and saved.links.pr != run.pr
            and saved.links.task != key
            and not records.busy(run)
        ):
            name = "delivery:" + run.id
            row = None
        if not row:
            if run.phase == "published" and run.updated.astimezone().date() != day:
                # A fresh provider page can still report this PR merging today.
                facts.historical.add(name)
            row = LocalWork(
                project=facts.project.alias,
                location=Location(
                    common_dir=run.common, path=run.checkout, branch=run.branch, head=run.head
                ),
            )
        before = facts.links.get(name)
        if before and (
            (before.task and before.task.key != key)
            or (before.pr and run.pr and before.pr != run.pr)
        ):
            facts.gaps.append("delivery conflicts with a personal link")
            facts.conflicts.add(name)
            if facts.rules.lists or facts.rules.tasks:
                facts.local.pop(name, None)
                facts.hidden.add(run.branch)
                continue
        task = TaskFact(
            key=key,
            title=run.preview.task.title,
            custom_id=run.preview.custom_id,
            list_id=run.preview.list_id,
            status="last seen open",
            closed=False,
            observed_at=run.created,
            blocked=None,
        )
        facts.links[name] = Association(checkout=place, task=task, linked_at=run.created, pr=run.pr)
        try:
            delivery = progress(run)
        except (records.DeliveryError, OSError):
            facts.gaps.append("PR review records unavailable")
            continue
        facts.local[name] = row.model_copy(
            update={
                "delivery": delivery,
                "linked_at": run.created,
                "linked_head": run.start,
            }
        )
