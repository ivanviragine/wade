"""Turn selected work into a normal delivery. A personal link is only a task hint."""

from __future__ import annotations

import hashlib
import shlex
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from pydantic import BaseModel, Field

from wade.config.recipes import resolve_recipe
from wade.git import adoption, candidate, delivery_work
from wade.git.checkout import primary_checkout, snapshot
from wade.git.delivery import origin_fingerprint
from wade.models.activity import Exclusions
from wade.models.config import ProviderID
from wade.models.continuity import Checkout, PullRequestKey, TaskKey
from wade.models.recipe import DeliveryTarget, Preview, ResolvedRecipe
from wade.models.run import Pull, Run
from wade.models.task import Complexity
from wade.providers import delivery as github
from wade.services import approval, associations, delivery_preview, jobs, personal
from wade.services.continuity import task_scope
from wade.services.daily_sources import PROVIDER_ERRORS
from wade.services.delivery import gates, planned_tasks, preparation, publication, records
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import resolve_target
from wade.utils import safe_state
from wade.utils.filelock import file_lock

_CREATIONS = ("delivery", "adoptions")


class Proposal(BaseModel):
    destination: str
    title: str
    body: str
    token: str


class Offer(BaseModel):
    origin: str
    changes: adoption.Changes
    pull: Pull | None = Field(exclude=True)
    pr: int | None
    target: DeliveryTarget
    recipe: ResolvedRecipe = Field(exclude=True)
    task: Preview | None
    proposed: Proposal | None = None
    created: TaskKey | None = Field(default=None, exclude=True)


def _proposal(
    place: Checkout,
    target: DeliveryTarget,
    changes: adoption.Changes,
    title: str | None,
    rules: Exclusions,
) -> Proposal:
    provider = target.config.provider
    destination = task_scope(place, provider)
    if provider.name == ProviderID.CLICKUP:
        group = provider.settings["list_id"]
        if group in rules.lists:
            raise DeliveryError("The selected list is excluded.")
        destination += f", list {group}"
    subject = changes.commits[0].partition(" ")[2] if changes.commits else ""
    title = publication.plain(title or subject or f"Finish the change to {changes.paths[0]}")[:200]
    if not title:
        raise DeliveryError("Give the new task a title with --title.")
    token = (
        "WADE-"
        + gates.digest(
            destination, target.base, changes.material.source.head, changes.material.tree
        )[:24]
    )
    marker = token if provider.name == ProviderID.CLICKUP else f"<!-- {token} -->"
    return Proposal(
        destination=f"{provider.name} {destination}",
        title=title,
        body=f"## Complexity\n\nmedium\n\nVerify and deliver the existing change.\n\n{marker}",
        token=token,
    )


def existing_work(request: Preview) -> Preview:
    """Adoption already has an implementation. Review that work as supplied."""
    return request.model_copy(
        update={"recipe": request.recipe.model_copy(update={"alternatives": None})}
    )


def _check_delivery(common: Path, pull: Pull) -> None:
    for saved in records.history(common):
        if records.claims_pr(saved, pull):
            raise DeliveryError(
                f"This PR already has a delivery. Use wade resume --pr {pull.key.number}."
            )
        # A lost creation response can leave the writer with only the branch.
        # Check the same destination as launch before offering to create a task.
        if saved.phase != "published" and saved.destination_branch == pull.branch:
            raise DeliveryError(
                f"This branch already has a delivery. Use {preparation.resume_command(saved)}."
            )


def inspect(
    path: Path,
    task_id: str | None,
    *,
    pr: int | None,
    base: str | None,
    title: str | None,
    recipe: str | None,
    use_brief: bool,
    diff: bool,
    extra: Exclusions | None = None,
) -> Offer:
    """`extra` holds filters that are not committed yet, for a page that already honors them."""
    place = snapshot(path).checkout
    repo = place.repository
    if not repo:
        raise DeliveryError("Adoption needs a GitHub origin.")
    delivery_work.verify_destination(place.path, repo)
    pull = None
    if pr is not None:
        pull = github.read(PullRequestKey(repository=repo, number=pr))
        if pull.state != "OPEN":
            raise DeliveryError("Only an open PR can be adopted.")
    elif place.branch and candidate.branch_tip(place.path, place.branch):
        pull = github.find(repo, place.branch)
    if pull:
        if base and base != pull.base:
            raise DeliveryError("An existing PR keeps its base. Check the requested destination.")
        base = pull.base
        _check_delivery(place.common_dir, pull)
        _other_delivery(place.common_dir, pull)
    local = not pull or pull.branch == place.branch
    link = associations.current(place) if local else None
    linked = link.task.key if link and link.task else None
    if not task_id and linked and not title:
        task_id = linked.task_id
    if title and task_id:
        raise DeliveryError("Choose an existing task or propose a new title.")
    task = (
        delivery_preview.preview(
            path,
            task_id,
            base=base,
            recipe=recipe,
            use_brief=use_brief,
            external=bool(pull and pull.external),
        )
        if task_id
        else None
    )
    if linked and title:
        raise DeliveryError("This branch has a linked task. Unlink before creating another.")
    if linked and task and task.key != linked:
        raise DeliveryError("The task differs from the local link. Check it with wade link first.")
    target = (
        task.target
        if task
        else resolve_target(path, explicit=base, external=bool(pull and pull.external))
    )
    if not task:
        if pull:
            # A new task cannot be the target of an existing closing link.
            publication.verify_closure(None, "", pull.body, pull.closing)
        selected = resolve_recipe(
            target.config, None, explicit=recipe, use_brief=use_brief, estimate=Complexity.MEDIUM
        )
    else:
        selected = task.recipe
    if selected.test_writer:
        raise DeliveryError(
            "Adoption starts with existing changes. Choose a recipe without test_writer."
        )
    if pull and pull.branch in (target.base, target.default_branch):
        raise DeliveryError("Keep the default and integration branches as destinations.")
    if pull and task and task.scaffold and task.scaffold.pr != pull.key:
        raise DeliveryError("This task already has a different planning draft.")
    rules = personal.delivery_rules(place.common_dir, target.config.exclude)
    if extra:
        rules = personal.combine(rules, extra)
    if task and not associations.allowed(task.key, task.custom_id, task.list_id, rules):
        raise DeliveryError("This task is excluded.")
    source = place.model_copy(update={"branch": pull.branch}) if pull else place
    if not personal.observes(source, rules):
        raise DeliveryError("This checkout is excluded.")
    omit = [".wade.yml"] if target.source == "init" else []
    provider = target.config.provider
    if provider.name == ProviderID.MARKDOWN:
        tracker = Path(task_scope(place, provider))
        if tracker.is_relative_to(place.path):
            omit.append(tracker.relative_to(place.path).as_posix())
    change = adoption.capture(
        place, target.revision, pull, tuple(omit), lambda p: personal.included(p, rules), diff=diff
    )
    if change.commits:
        publication.check_commit_text(
            delivery_work.messages(
                place.path, target.revision, change.material.source.head or "HEAD"
            )
        )
        if place.branch and place.head and not pull and not change.working:
            # After a squash merge the base has this change, but not these commits.
            # Another branch can still be missing it.
            for number, base, commit in github.merged(repo, place.branch, place.head):
                if base == target.base or (
                    commit and delivery_work.includes(place.path, target.revision, commit)
                ):
                    raise DeliveryError(
                        f"PR #{number} already merged this work. Nothing new to deliver."
                    )
    return Offer(
        origin=origin_fingerprint(place.path),
        changes=change,
        pull=pull,
        pr=pull.key.number if pull else None,
        target=target,
        recipe=selected.model_copy(update={"alternatives": None}),
        task=existing_work(task) if task else None,
        proposed=None if task else _proposal(place, target, change, title, rules),
    )


def _other_delivery(common: Path, pull: Pull) -> None:
    if personal.registration(common):
        records.require_registered_pr_available(common, pull)


@contextmanager
def reserve_pull(offer: Offer) -> Iterator[None]:
    """One live adoption of an exact PR across browser and terminal checkouts."""
    if not (pull := offer.pull):
        yield
        return
    key = hashlib.sha256(pull.key.model_dump_json().encode()).hexdigest()
    home = Path.home()
    legacy = home / ".wade" / "delivery" / "adoption-pr" / key
    with ExitStack() as held:
        try:
            held.enter_context(
                file_lock(legacy, create_parent=False, resolve_path=False, blocking=False)
            )
            held.enter_context(
                safe_state.hold_state_file(home, ("delivery", "adoption-pr"), key, blocking=False)
            )
        except BlockingIOError:
            raise DeliveryError("Another action is already adopting this pull request.") from None
        jobs.claim_adopted_pull(pull.key)
        _other_delivery(offer.changes.material.source.common_dir, pull)
        yield


def refresh_source(run: Run, continuation: str) -> bool:
    original = run.adoption
    assert original
    if adoption.current(original):
        return True
    place = original.source
    fresh = inspect(
        place.path,
        run.preview.key.task_id,
        pr=run.pr.number if run.pr else None,
        base=run.preview.target.base,
        title=None,
        recipe=run.preview.recipe.name,
        use_brief=run.preview.recipe.planning == "brief",
        diff=True,
    )
    changes = fresh.changes
    now = changes.material
    if (
        fresh.origin != run.origin
        or now.source.common_dir != place.common_dir
        or place.branch != now.source.branch
        or fresh.pull != run.publication.confirmed
        or not fresh.task
        or fresh.task.key != run.preview.key
    ):
        raise DeliveryError("The linked task, checkout or PR changed. Select the original source.")
    if not approval.confirm_action(
        f"The source changed. {original.tree[:10]} → {now.tree[:10]}\n{changes.stat}\n"
        "Copy this version instead?",
        continuation,
    ):
        return False
    adoption.verify(now)
    run.adoption = now
    return True


def validate(offer: Offer) -> None:
    place = offer.changes.material.source
    if origin_fingerprint(place.path) != offer.origin:
        raise DeliveryError("The adoption origin changed. Refresh the preview.")
    if offer.pull:
        current = github.read(offer.pull.key)
        if (current.node_id, current.head, current.base, current.state) != (
            offer.pull.node_id,
            offer.pull.head,
            offer.pull.base,
            offer.pull.state,
        ):
            raise DeliveryError("The PR changed while creating the task. Inspect the new target.")
        offer.pull = current
        _check_delivery(place.common_dir, offer.pull)
        _other_delivery(place.common_dir, offer.pull)
    adoption.verify(offer.changes.material)


def create(offer: Offer, *, recipe: str | None, use_brief: bool, edit: bool) -> TaskKey | None:
    """Record the new task separately. Never pass a task approval through to delivery."""
    item = offer.proposed
    assert item
    place = offer.changes.material.source
    root = primary_checkout(place.path)
    config = offer.target.config.provider
    repo = place.repository if config.name == ProviderID.GITHUB else None
    repo_id = github.issue_repository(repo) if repo else None
    args = ["wade", "adopt", "--title", item.title, "--base", offer.target.base]
    if offer.pr:
        args.extend(["--pr", str(offer.pr)])
    if recipe:
        args.extend(["--recipe", recipe])
    if use_brief:
        args.append("--use-brief")
    if edit:
        args.append("--edit")
    if not approval.confirm_action(
        approval.bound(
            f"Create this task in {item.destination}? Delivery needs a separate decision.",
            item.title,
            item.body,
            repo_id,
        ),
        shlex.join(args),
    ):
        return None
    with file_lock(place.common_dir / ".wade/delivery" / item.token, create_parent=False):
        validate(offer)
        target = resolve_target(root, explicit=offer.target.base, external=offer.target.external)
        if (target.revision, target.config_digest) != (
            offer.target.revision,
            offer.target.config_digest,
        ):
            raise DeliveryError("The base changed during approval. Refresh the proposal.")
        if repo and github.issue_repository(repo) != repo_id:
            raise DeliveryError("The tracker changed. Refresh the proposal.")
        # Only a lost response warrants a search through the whole tracker.
        receipt = (place.common_dir, _CREATIONS, item.token)
        try:
            prior = safe_state.read_state_file_strict(*receipt)
        except safe_state.StateFileError as exc:
            # Earlier deliveries create the parent directory without this one.
            if not isinstance(exc.__cause__, FileNotFoundError):
                raise
            prior = None
        key = None
        if prior is not None and prior != b"pending":
            try:
                key = TaskKey.model_validate_json(prior)
            except ValueError:
                raise DeliveryError(f"Cannot verify the saved task ID for {item.token}.") from None
        try:
            if prior == b"pending":
                key = planned_tasks.find_in(root, config, item.token, repo)
                if not key and not approval.confirm_action(
                    f"No task found for the interrupted request {item.token}. Retry creation?",
                    shlex.join(args),
                ):
                    return None
            if not key:
                if not safe_state.atomic_write_state_file(*receipt, b"pending"):
                    raise DeliveryError("Cannot save the task request.")
                key = planned_tasks.create_in(
                    root,
                    config,
                    item.title,
                    item.body,
                    "medium",
                    repository=repo,
                    repository_id=repo_id,
                )
            jobs.claim_adopted(key, config.settings.get("list_id"))
        except (DeliveryError, approval.NeedsTerminalError):
            raise
        except PROVIDER_ERRORS as exc:
            raise DeliveryError(f"Check the tracker for {item.token} before retrying.") from exc
        task, actual, _, group = delivery_preview.resolve_task(place, target.config, key.task_id)
        if (
            key != actual
            or task.title != item.title
            or task.body.split() != item.body.split()
            or (config.name == ProviderID.CLICKUP and group != config.settings["list_id"])
        ):
            raise DeliveryError(f"Check the created task {key.task_id} before adopting.")
        if not safe_state.atomic_write_state_file(*receipt, key.model_dump_json().encode()):
            raise DeliveryError(
                f"Could not save the result. Continue with wade adopt {key.task_id}."
            )
        offer.created = key
        return key


def attach(run: Run, offer: Offer) -> None:
    selected = run.preview.target
    if (
        run.origin != offer.origin
        or selected.base != offer.target.base
        or selected.revision != offer.target.revision
        or selected.config_digest != offer.target.config_digest
        or run.preview.key != (offer.task.key if offer.task else offer.created)
    ):
        raise DeliveryError("The task, source or base changed. Refresh adoption.")
    if offer.pull:
        _other_delivery(run.common, offer.pull)
    run.adoption = offer.changes.material
    if offer.pull and not run.preview.scaffold:
        pr = offer.pull
        publication.verify_closure(run, publication.reference(run.preview), pr.body, pr.closing)
        run.pr = pr.key
        run.pr_branch = pr.branch
        run.publication.expected = pr.head
        run.publication.confirmed = pr
    if run.branch == run.adoption.source.branch:
        if run.preview.scaffold:
            run.pr_branch = run.preview.scaffold.branch
        run.branch += "-adopt"


def copy(run: Run) -> None:
    item = run.adoption
    assert item
    adoption.apply(run)
    run.adoption = item.model_copy(update={"applied": True})
    run.fingerprint = candidate.fingerprint(run)
    run.phase = "closing"
    records.save(run)
