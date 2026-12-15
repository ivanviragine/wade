"""Project the latest delivery in each checkout into the same local rows as ordinary work."""

from __future__ import annotations

from datetime import date

from wade.models.activity import Location
from wade.models.config import ProviderID
from wade.models.continuity import Checkout
from wade.models.daily import Association, DeliveryFact, LocalWork, ProjectFacts, TaskFact
from wade.models.run import Run
from wade.services import associations, personal
from wade.services.delivery import records


def progress(run: Run) -> DeliveryFact:
    last = run.checks[-1] if run.checks else None
    publication = run.publication
    return DeliveryFact(
        run_id=run.id,
        recipe=run.preview.recipe.name,
        phase=run.phase,
        base=run.preview.target.base,
        head=run.head,
        pr=run.pr,
        started=any(a.stage == "writer" for a in run.attempts),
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
        facts.local[name] = row.model_copy(
            update={
                "delivery": progress(run),
                "linked_at": run.created,
                "linked_head": run.start,
            }
        )
