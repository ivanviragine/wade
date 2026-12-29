"""Resolve only actions offered on a row. A job asks for every approval separately."""

from __future__ import annotations

import hashlib
import shlex
from collections.abc import Iterable, Mapping
from pathlib import Path

from wade.git.checkout import checkout_locations
from wade.models.activity import Registration
from wade.models.cockpit import Click, Control, Offer, Operation, Outcome, Overview
from wade.models.cockpit_settings import StatusRequest
from wade.models.config import ProviderID
from wade.models.continuity import TaskKey, WorkLinks
from wade.models.daily import LocalWork, PullFact, Work
from wade.models.job import Fact, Job, JobRequest
from wade.models.recipe import AcceptedPlan, Preview
from wade.models.run import Feedback, Pull, Reply, Run
from wade.services import (
    associations,
    continuity,
    daily_sources,
    daily_views,
    jobs,
    personal,
    task_status,
)
from wade.services.delivery import (
    ci,
    controller,
    coordination,
    feedback,
    flow,
    merging,
    records,
    summary,
    terminal,
    workflow,
)
from wade.ui.console import literal

_CHANGED = "Work changed. Refresh the cockpit before continuing."
_PUBLISHED: dict[Offer, str] = {
    "merge": "Merge",
    "review": "Request review",
    "update": "Update and recheck",
    "cleanup": "Clean up",
    "ci": "Fix CI",
    "feedback": "Address selected",
    "work": "Start this work",
}


def _page(identity: str) -> str:
    """A hash shows no path in the address bar."""
    return hashlib.sha256(identity.encode()).hexdigest()[:16]


def task_address(key: TaskKey) -> str:
    return _page(key.model_dump_json())


def checkout_address(row: LocalWork) -> str | None:
    if not row.snapshot:
        return None
    return _page(f"{row.project}\n{row.snapshot.checkout.model_dump_json()}")


def addresses(work: Work) -> tuple[str, ...]:
    """Its page, then the pages it had before it gained a task or a PR. Never selects work."""
    found = [task_address(work.task.key)] if work.task else []
    found += [_page(pull.key.model_dump_json()) for pull in work.pulls]
    for row in work.local:
        place = row.location
        # Two saved checkpoints can share one detached checkout.
        head = row.checkpoint.snapshot.checkout.head if row.checkpoint and not place.branch else ""
        found.append(_page(f"{place.common_dir}\n{place.path}\n{place.branch or head}"))
    if not found:
        branch = work.commits[0].location.branch if work.commits else ""
        found.append(_page(f"{work.project}\n{branch}"))
    return tuple(dict.fromkeys(found))


def address(work: Work) -> str:
    return addresses(work)[0]


def _links(work: Work, row: LocalWork) -> WorkLinks:
    if row.delivery:
        return WorkLinks(task=work.task.key if work.task else None, pr=row.delivery.pr)
    assert row.checkpoint
    return row.checkpoint.links


def _plans(work: Work, homes: tuple[str, ...]) -> list[Control]:
    """Plan before starting, or again when a delivery stopped over changed requirements."""
    running = [(i, row) for i, row in enumerate(work.local) if row.delivery]
    delivering = {row.project for _, row in running}
    several = len(homes) > 1
    plans = [
        Control(project=p, kind="plan", label=f"Plan in {p}" if several else "Plan first")
        for p in homes
        if p not in delivering
    ]
    return [
        *plans,
        *(
            Control(project=row.project, row=index, kind="plan", label="Replan this task")
            for index, row in running
            if row.project in homes
            and row.delivery
            and row.delivery.phase in ("parked", "decision")
        ),
    ]


def _finished(work: Work, row: LocalWork) -> bool:
    """A merged PR already carried this exact commit, and nothing changed here since."""
    now = row.snapshot
    own = work.only(row.project) if work.parts else work
    return bool(now and not now.changes) and any(
        pull.state == "merged"
        and (pull.branch, pull.head) == (row.location.branch, row.location.head)
        for pull in own.pulls
    )


def adoption_pull(work: Work, alias: str) -> PullFact | None:
    """A single eligible PR in the selected repository, without a local checkout for it."""
    if any(row.project == alias for row in work.local):
        return None
    part = work.parts.get(alias)
    candidates = []
    for pull in work.pulls:
        if alias not in work.seen_by(pull):
            continue
        seen = part.observations.get(pull.url, pull) if part else pull
        if not seen.author or seen.state not in ("ready", "draft"):
            continue
        if any(
            row.delivery
            and (
                row.delivery.matches_pr(seen)
                or (row.delivery.pr == seen.key and row.delivery.pr_node_id is None)
            )
            for row in work.local
        ):
            continue
        candidates.append(seen)
    return candidates[0] if len(candidates) == 1 else None


def _existing(work: Work) -> list[Control]:
    """Work made outside WADE, in a checkout here or only in the developer's own PR."""
    active = {row.project for row in work.local if row.delivery}
    label = "Deliver this work"
    found = [
        Control(
            project=row.project,
            row=index,
            kind="adopt",
            label=label,
            adoption_pull=next(
                (
                    pull.key
                    for pull in work.only(row.project).pulls
                    if pull.key == row.pr and pull.state in ("ready", "draft")
                ),
                None,
            ),
        )
        for index, row in enumerate(work.local)
        if row.project not in active and row.snapshot and not _finished(work, row)
    ]
    return [
        *found,
        *(
            Control(project=alias, kind="adopt", label=label, adoption_pull=pull.key)
            for alias in work.holders
            if (pull := adoption_pull(work, alias))
        ),
    ]


def controls(work: Work, *, offline: bool) -> tuple[Control, ...]:
    choices = []
    for index, row in enumerate(work.local):
        project = row.project
        if row.delivery:
            if row.delivery.terminal:
                choices.append(
                    Control(
                        project=project,
                        row=index,
                        kind="terminal",
                        label="Open terminal",
                        # A read-only attachment stays valid across tab refreshes
                        # only for this launch. Mutations still get fresh IDs.
                        id=row.delivery.terminal,
                    )
                )
                if row.delivery.phase != "decision":
                    continue
            if offline:
                continue
            if row.delivery.phase == "published" and row.delivery.pr:
                # The page shows those that fit the PR's state when it reads GitHub again.
                choices += [
                    Control(project=project, row=index, kind=kind, label=label)
                    for kind, label in _PUBLISHED.items()
                ]
                continue
        if row.delivery or row.checkpoint:
            links = _links(work, row)
            task, pr = links.task, links.pr
            if task:
                name = (
                    daily_views.task_name(work.task)
                    if work.task and work.task.key == task
                    else task.task_id
                )
                choices.append(
                    Control(project=project, row=index, kind="task", label=f"Resume {name}")
                )
            if pr:
                choices.append(
                    Control(project=project, row=index, kind="pr", label=f"Resume PR #{pr.number}")
                )
            if not task and not pr:
                choices.append(
                    Control(project=project, row=index, kind="resume", label="Resume checkout")
                )
            if row.delivery and row.delivery.askable:
                label = "Ask on GitHub"
                choices.append(Control(project=project, row=index, kind="ask", label=label))
        if (
            not offline
            and not work.task
            and not work.uncertain
            and not row.delivery
            and row.snapshot
            and row.location.branch
            and not _finished(work, row)
        ):
            choices.append(Control(project=project, row=index, kind="link", label="Link task"))

    if not offline and not work.uncertain:
        choices += _existing(work)
    if work.task and not offline and not work.uncertain:
        if work.suggestion and work.suggestion_project:
            choices.append(
                Control(
                    project=work.suggestion_project,
                    kind="status",
                    label=f"Move to {work.suggestion}",
                )
            )
        observations = [
            (alias, observed)
            for alias in work.homes
            if (observed := work.only(alias).task if work.parts else work.task)
            and not observed.closed
        ]
        if len(work.projects) == 1:
            choices.extend(
                Control(project=alias, kind="move", label="Change status")
                for alias, observed in observations
                if observed.key.provider == ProviderID.CLICKUP
                or (observed.board and observed.board.writable)
            )
        delivering = {row.project for row in work.local if row.delivery}
        for alias, observed in observations:
            if observed.blocked or alias in delivering:
                continue
            label = "Start task" if len(work.homes) == 1 else f"Start in {alias}"
            choices.append(Control(project=alias, kind="start", label=label))
        if observations:
            choices += _plans(work, tuple(alias for alias, _ in observations))
    return tuple(choices)


def select(view: Overview, click: Click, earlier: Iterable[Overview] = ()) -> Operation:
    for card in (card for shown in (view, *earlier) for card in shown.cards):
        for choice in card.controls:
            if choice.id == click.id:
                if (choice.kind == "link") != (click.task_id is not None):
                    raise ValueError("Only a new link accepts a task ID.")
                if (choice.kind == "ask") != (click.recipient is not None):
                    raise ValueError("Name who should answer this question.")
                more, writes = click.follow_up, choice.kind in ("work", "ci")
                if (
                    (more and not writes and choice.kind != "feedback")
                    or (not more and choice.kind in ("feedback", "work"))
                    or (more and bool(more.findings) != (choice.kind == "feedback"))
                    or (more and bool(more.text) != writes)
                ):
                    raise ValueError("Choose findings or describe the work.")
                return Operation(
                    control=choice,
                    work=card.work,
                    task_id=click.task_id,
                    recipient=click.recipient,
                    follow_up=more,
                )
    raise ValueError(_CHANGED)


def status(view: Overview, request: StatusRequest) -> Outcome:
    """One explicit status click, bound to a server-issued control in this view."""
    op = select(view, Click(id=request.id))
    action = request.action
    direct = action in ("move", "choices")
    if (
        view.offline
        or op.control.kind != ("move" if direct else "status")
        or (action == "move") != (request.status is not None)
    ):
        raise ValueError(_CHANGED)
    _root(op)
    alias = op.control.project
    task = op.work.only(alias).task if direct and op.work.parts else op.work.task
    assert task
    if action == "choices":
        return Outcome(message="Open statuses", options=task_status.choices(alias))
    number = task.key.task_id
    if action == "move":
        assert request.status
        message = task_status.move(alias, number, request.status, apply=True, expected=task)
    elif action == "apply" and op.work.status_mode == "automatic":
        message = task_status.sync(alias, number, pr=op.work.pr_number, expected_work=op.work)
    else:
        assert op.work.suggestion
        message = task_status.update(
            alias,
            number,
            op.work.suggestion,
            expected=task.key,
            expected_pr=op.work.pr_number,
            apply=action == "apply",
            snooze=action == "snooze",
            dismiss=action == "dismiss",
            expected_work=op.work,
        )
    return Outcome(message=message, refresh=True)


def _local(op: Operation) -> LocalWork:
    assert op.control.row is not None
    return op.work.local[op.control.row]


def _root(op: Operation) -> Path:
    project = personal.by_alias(op.control.project)
    if project != op.work.registrations.get(project.alias) or checkout_locations(project.root) != (
        project.root,
        project.common_dir,
    ):
        raise ValueError(_CHANGED)
    rules = personal.exclusions(project)
    task = op.work.task
    if op.work.parts and op.control.kind in ("start", "plan", "move"):
        task = op.work.only(project.alias).task
    if task and not associations.permitted(task, rules):
        raise ValueError(_CHANGED)
    if op.control.row is not None:
        location = _local(op).location
        if location.common_dir != project.common_dir or not personal.observes(location, rules):
            raise ValueError(_CHANGED)
    return project.root


def verify(op: Operation) -> None:
    """Check a displayed task's registration, filters and checkout again."""
    _root(op)


def _selectors(op: Operation) -> tuple[str | None, int | None]:
    links = _links(op.work, _local(op))
    key, pr = links.task, links.pr
    if op.control.kind == "task":
        if not key:
            raise ValueError(_CHANGED)
        return key.task_id, None
    if op.control.kind == "pr" or op.control.kind in _PUBLISHED:
        if not pr:
            raise ValueError(_CHANGED)
        return None, pr.number
    return None, None


def _managed(op: Operation, root: Path) -> Run:
    row = _local(op)
    assert row.delivery
    run: Run | None
    if op.control.kind == "terminal":
        run = records.load(row.location.common_dir, row.delivery.run_id)
    else:
        key, pr = _selectors(op)
        run = controller.select(root, task_id=key, pr=pr, branch=row.location.branch)
    if (
        not run
        or run.id != row.delivery.run_id
        or run.root != root
        or run.checkout != row.location.path
        or run.branch != row.location.branch
        or (op.work.task and run.preview.key != op.work.task.key)
        or not associations.permitted(
            run.preview, personal.exclusions(personal.by_alias(row.project))
        )
    ):
        raise ValueError(_CHANGED)
    return run


def local_action(op: Operation) -> Outcome | None:
    """Link, recover or attach without launching another writer."""
    if op.control.kind == "terminal":
        run = _managed(op, _root(op))
        address = terminal.resolve(run, op.control.id)
        return Outcome(
            message="Terminal connected." if address else "This terminal is no longer available.",
            terminal_url=address,
        )
    if op.control.row is None or _local(op).delivery:
        return None
    root = _root(op)
    row = _local(op)
    if op.control.kind == "link":
        assert row.snapshot and op.task_id
        after = daily_sources.link(row.location.path, op.task_id, unlinked=row.snapshot.checkout)
        assert after.task
        return Outcome(
            message=f"Linked to {daily_views.task_name(after.task)}. Refresh to see the task."
        )
    saved = row.checkpoint
    assert saved
    old = saved.snapshot.checkout
    task, pr = _selectors(op)
    present = old.path.is_dir()
    recovery = continuity.resume(
        old.path if present else root,
        exact_checkout=present,
        branch=old.branch or old.head,
        task_id=task,
        pr=pr,
    )
    actual = recovery.checkpoint
    if op.work.uncertain and not saved.links.task:
        # Daily can hide a task from a previous tracker. Keep that link out of the response.
        actual = actual.model_copy(update={"links": WorkLinks(pr=actual.links.pr)})
    if actual != saved:
        raise ValueError(_CHANGED)
    return Outcome(
        message=saved.next_action or "Saved checkout",
        recovery=recovery.model_copy(update={"checkpoint": saved}),
        command=shlex.join(["cd", "--", str(old.path)]) if recovery.current else None,
    )


def _start_work(op: Operation) -> Work:
    return op.work.only(op.control.project) if op.work.parts else op.work


def continuation(op: Operation) -> str:
    """For a noninteractive or occupied terminal. Never execute this display string."""
    root = _root(op)
    alias = op.control.project
    if op.control.kind == "start":
        task = _start_work(op).task
        assert task
        return (
            shlex.join(["cd", "--", str(root)])
            + " && "
            + shlex.join(["wade", "implement", "--", task.key.task_id])
        )
    row = _local(op)
    key, pr = _selectors(op)
    if op.control.kind in _PUBLISHED:
        asked = (op.follow_up and op.follow_up.text) or ""
        verb = {
            "merge": ("merge",),
            "cleanup": ("merge", "--cleanup"),
            "review": ("review", "pr", "--request"),
            "update": ("resume", "--update"),
            "ci": ("resume", "--fix-ci", *(("--work", asked) if asked else ())),
            "feedback": ("feedback", "--edit"),
            "work": ("resume", "--work", asked),
        }[op.control.kind]
        return shlex.join(["wade", *verb, "--repo", alias, "--pr", str(pr)])
    args = ["wade", "resume", "--repo", alias]
    if row.location.branch:
        args.extend(["--branch", row.location.branch])
    if pr:
        args.extend(["--pr", str(pr)])
    if op.recipient:
        args.extend(["--ask", op.recipient])
    if key:
        args.extend(["--", key])
    return shlex.join(args)


def request(op: Operation) -> JobRequest:
    """Bind a click to its registration and exact task or run before a job starts."""
    root = _root(op)
    project = op.work.registrations[op.control.project]
    if op.control.kind == "start":
        task = _start_work(op).task
        assert task
        return JobRequest(
            kind="start",
            registration=project,
            task=task.key,
            custom_id=task.custom_id,
            list_id=task.list_id,
        )
    run = _managed(op, root)
    return JobRequest(
        kind=op.control.kind if op.control.kind in (*_PUBLISHED, "ask") else "resume",
        registration=project,
        run_id=run.id,
        task=run.preview.key,
        custom_id=run.preview.custom_id,
        list_id=run.preview.list_id,
        follow_up=op.follow_up,
        recipient=op.recipient,
    )


def launch(op: Operation) -> Job:
    own = op.work.only(op.control.project) if op.work.parts else op.work
    return jobs.launch(
        request(op),
        label=op.control.label,
        subject=daily_views.subject(own),
        work=address(op.work),
    )


def _saved_run(target: JobRequest) -> Run:
    """The selected run must still be the one its branch would resume."""
    project = target.registration
    assert target.run_id
    run = records.load(project.common_dir, target.run_id)
    jobs.on_branch(run.branch)  # Exclusions apply before the first question.
    current = controller.select(project.root, branch=run.branch)
    if (
        run.root != project.root
        or (current and current.id != run.id)
        or not associations.permitted(run.preview, personal.exclusions(project))
    ):
        raise ValueError(_CHANGED)
    return run


def _numbered(selection: Feedback) -> str:
    """The same numbers as the question and the writer's own list."""
    lines = []
    for number, item in enumerate(selection.items, 1):
        first = item.text.strip().partition("\n")[0]
        parts = [f"{number}. {first[:200]}", *item.paths]
        if item.id in selection.resolve:
            parts.append("resolve the thread after a verified fix")
        lines.append(literal(" · ".join(parts)))
        note = selection.notes.get(item.id, "")
        lines += [literal(f"   Your note: {line}") for line in note.splitlines() if line.strip()]
    return "\n".join(lines)


def _again(preview: Preview, *asked: Fact, draft: bool = False) -> None:
    """Another round of writing on a PR that exists already, so nothing opens one."""
    drawn = workflow.draw(preview.target.config, preview.recipe)
    jobs.show(
        (*asked, *summary.facts(preview, reuse=True, draft=draft)),
        tuple(stage for stage in drawn if stage.key != "publish"),
    )


def _correct(run: Run, pr: Pull, target: JobRequest) -> Reply:
    """Send only the findings the developer read, in the words they read."""
    more, root = target.follow_up, target.registration.root
    inbox = feedback.inspect(root, pr)
    if not more or inbox.head != more.head or not inbox.saved or inbox.saved.id != run.id:
        raise records.DeliveryError("This PR changed. Read its feedback again before choosing.")
    chosen = {choice.id: choice for choice in more.findings}
    items = tuple(
        item
        for item in inbox.items
        if item.id in chosen and item.revision == chosen[item.id].revision
    )
    if len(items) != len(more.findings):
        raise records.DeliveryError("The selected feedback changed. Read the new replies first.")
    selection = feedback.choose(
        inbox,
        items,
        tuple(item.id for item in items if chosen[item.id].resolve),
        {item.id: note for item in items if (note := (chosen[item.id].note or "").strip())},
    )
    return flow.continue_pr(
        run,
        feedback.instructions(selection),
        shlex.join(["wade", "feedback", "--repo", str(root), "--pr", str(pr.key.number), "--edit"]),
        show=lambda preview: _again(
            preview, Fact(label="Findings", value=_numbered(selection)), draft=inbox.draft
        ),
        selection=selection,
        reviewed=inbox.head,
        request_review=more.request_review,
    )


def _published(target: JobRequest) -> Reply:
    """Act on the delivered PR with the CLI's own checks and questions."""
    run = _saved_run(target)
    root = target.registration.root
    if not run.pr:
        raise ValueError(_CHANGED)
    health, latest = coordination.lookup(root, run.pr.number)
    if not latest or latest.id != run.id:
        raise ValueError(_CHANGED)
    number = str(run.pr.number)
    text = target.follow_up.text if target.follow_up else None
    lines = "\n".join(literal(line) for line in (text or "").splitlines())
    asked = (Fact(label="Your request", value=lines),) if text else ()
    if target.kind == "review":
        message = coordination.request(run, health)
    elif target.kind in ("update", "work"):
        args = ["--work", text] if text else ["--update"]
        return flow.continue_pr(
            run,
            text,
            shlex.join(["wade", "resume", "--repo", str(root), "--pr", number, *args]),
            # An update writes only when something breaks, so its details say enough.
            show=lambda preview: (
                _again(preview, *asked) if text else jobs.show(summary.facts(preview, reuse=True))
            ),
        )
    elif target.kind == "ci":
        failed = ci.to_fix(health)
        if target.follow_up and target.follow_up.head != failed.head:
            raise records.DeliveryError("This PR changed. Read its failed checks again.")
        args = ["--fix-ci", *(("--work", text) if text else ())]
        covered = Fact(label="Failed checks", value=ci.named(failed))
        return flow.continue_pr(
            run,
            ci.instructions(failed, text),
            shlex.join(["wade", "resume", "--repo", str(root), "--pr", number, *args]),
            show=lambda preview: _again(preview, *asked, covered),
            repairs=failed.head,
        )
    elif target.kind == "feedback":
        return _correct(run, health.pr, target)
    else:
        if target.kind == "cleanup" and health.pr.state != "MERGED":
            raise records.DeliveryError("Clean up only after the merge. Refresh to see the PR.")
        offer = merging.preview(run, health)
        if offer.blockers:
            raise records.DeliveryError("Not ready to merge.\n" + "\n".join(offer.blockers))
        jobs.show(summary.merge_facts(offer))
        # Offer to remove the checkout once the merge is confirmed. Keeping it is fine.
        message = merging.merge(run, health, offer, cleanup=True)
    return Reply(kind="published", message=message)


def verify_registration(
    project: Registration,
    *,
    end: float | None = None,
    registered: Mapping[str, Registration] | None = None,
) -> None:
    current = (
        personal.by_alias(project.alias) if registered is None else registered.get(project.alias)
    )
    if current != project or checkout_locations(project.root, end=end) != (
        project.root,
        project.common_dir,
    ):
        raise ValueError(_CHANGED)


def plan_digest(plan: AcceptedPlan | None) -> str | None:
    """One accepted version. Reviewing the plan again replaces it."""
    return hashlib.sha256(plan.model_dump_json().encode()).hexdigest() if plan else None


def perform(target: JobRequest) -> str:
    """Continue a saved run with the CLI's own checks and questions."""
    verify_registration(target.registration)
    if target.kind == "resume":
        reply = flow.resume(_saved_run(target))
    elif target.kind == "ask":
        assert target.recipient
        reply = flow.resume(_saved_run(target), ask=target.recipient)
    else:
        reply = _published(target)
    return settle(target.registration, reply)


def settle(project: Registration, reply: Reply) -> str:
    # The tool can close while a decision is open. Keep the same question waiting
    # here instead of ending the job and asking the developer to resume by hand.
    job = jobs.current()
    while reply.kind == "decision" and job and job.run_id:
        reply = flow.resume(records.load(project.common_dir, job.run_id))
    if job and job.run_id:  # Declining the launch leaves no run behind.
        job.unfinished = reply.kind != "published"
    return reply.message
