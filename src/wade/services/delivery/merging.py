"""Confirm the actual GitHub merge separately from the delivery and optional cleanup."""

from __future__ import annotations

import hashlib
import shlex
from pathlib import Path

from wade.git import branch, candidate, delivery_work, worktree
from wade.git.checkout import commit_oid
from wade.git.delivery import remote_target
from wade.git.repo import GitError
from wade.models.published import MergePreview, PullHealth, ReviewStatus
from wade.models.run import Run
from wade.providers import delivery as github
from wade.providers import published
from wade.services import approval, continuity, task_status
from wade.services.delivery import alternatives, coordination, preparation, publication
from wade.services.delivery.records import DeliveryError
from wade.services.project_setup import SETUP_ERRORS, resolve_target
from wade.ui import prompts
from wade.utils.filelock import file_lock
from wade.utils.safe_state import state_file_present

_REFUSED = {
    "BEHIND": "The branch is behind its target.",
    "BLOCKED": "GitHub's rules block the merge.",
    "DIRTY": "The branch conflicts with its target.",
    "UNKNOWN": "GitHub has not said yet whether this can merge.",
}


def blockers(health: PullHealth, review: ReviewStatus) -> list[str]:
    """What GitHub and the reviews still hold back. The task and target need `preview`."""
    pr = health.pr
    blocked = []
    if pr.state == "CLOSED":
        blocked.append("This PR is closed.")
    elif pr.state != "MERGED":
        if pr.draft:
            blocked.append("A ready, open PR is required.")
        if health.checks not in (None, "SUCCESS"):
            running = health.checks in ("PENDING", "EXPECTED")
            blocked.append("CI is still running." if running else "CI failed.")
        if health.decision not in (None, "APPROVED"):
            asked = health.decision == "CHANGES_REQUESTED"
            blocked.append(
                "GitHub shows requested changes." if asked else "GitHub requires a review."
            )
        if health.merge_state != "CLEAN" or health.mergeable != "MERGEABLE" or not health.method:
            status = str(health.merge_state)
            blocked.append(
                _REFUSED.get(status, f"GitHub does not allow the merge yet (status {status}).")
            )
        if review.required:
            if review.missing:
                names = ", ".join(review.missing)
                blocked.append(f"Waiting for {names} to review the latest commit.")
            if review.local_blockers:
                blocked.append("Address the blocking Magoo findings in this PR's feedback.")
            if health.unresolved or health.truncated:
                blocked.append("Inspect outstanding conversations and review feedback.")
        if any(
            coordination.latest(health.reviews, pr.head, r.name, r.bot) == "changes requested"
            for r in health.reviews
            if r.head == pr.head
        ):
            # A review can ask for changes in its summary alone, without a thread to answer.
            blocked.append(
                "A reviewer requested changes. "
                + ("Address this PR's feedback and read" if health.unresolved else "Read")
                + " the review on GitHub."
            )
    return blocked


def preview(run: Run, health: PullHealth) -> MergePreview:
    coordination.verify(run, health)
    review = coordination.status(health, run)
    pr = health.pr
    ref = publication.reference(run.preview, partial=not run.publication.covers_task)
    blocked = blockers(health, review)
    if pr.state == "OPEN" and not blocked:
        target = resolve_target(run.root, explicit=pr.base, external=run.preview.target.external)
        if (
            target.default_branch != run.preview.target.default_branch
            or target.revision != health.base_head
        ):
            raise DeliveryError("The target branch changed. Refresh before merging.")
        preparation.check_required_reviews(run, target)
        preparation.check_scope(run, target)
        issues = publication._closing(run, pr.head, pr.body, pr, base=target.revision)
        if ref not in pr.body.splitlines():
            ref = "No managed task reference"
        if issues:
            ref += " · " + publication.effects(issues, ref, pr.key.repository)
    return MergePreview(
        review=review,
        base_head=health.base_head,
        method=health.method,
        blockers=tuple(blocked),
        task=run.preview.key.task_id,
        reference=ref,
        checkout=str(run.checkout),
        merged=pr.merge_commit,
    )


def _merged(run: Run) -> str:
    """Require the exact merged PR head and fresh ancestry, including squash merges."""
    assert run.pr and run.publication.confirmed
    candidate.verify_source(run)
    current = github.read(run.pr)
    if (
        current.key != run.pr
        or current.node_id != run.publication.confirmed.node_id
        or current.state != "MERGED"
        or not current.merged_at
        or not current.merge_commit
        or current.head != run.head
        or current.base != run.preview.target.base
        or current.branch != run.destination_branch
    ):
        raise DeliveryError("Cannot verify the intended merge. Check the PR before continuing.")
    default, _, tip = remote_target(run.root, current.base)
    if not delivery_work.ancestor(run.root, current.merge_commit, tip):
        raise DeliveryError("Cannot verify this merge on the agreed branch. Refresh first.")
    return default


def _command(run: Run, cleanup: bool) -> str:
    assert run.pr
    args = ["wade", "merge", "--repo", str(run.root), "--pr", str(run.pr.number)]
    return shlex.join([*args, *(["--cleanup"] if cleanup else [])])


def _cleanup_health(run: Run) -> PullHealth:
    assert run.pr
    default = _merged(run)
    if (
        run.branch in (default, run.preview.target.base)
        or run.checkout == run.root
        or run.checkout in (Path.cwd(), *Path.cwd().parents)
    ):
        raise DeliveryError(
            "Keep the primary and current checkout. Run cleanup from the primary checkout."
        )
    return published.inspect(run.pr)


def _checkout_files(run: Run) -> tuple[str, ...]:
    state = candidate.inspect(run)
    if (
        state.changes
        or state.checkout.head != run.head
        or commit_oid(run.root, f"refs/heads/{run.branch}") != run.head
    ):
        raise DeliveryError("The local branch or working files changed. Inspect them first.")
    if continuity.checkpoint_present(state.checkout):
        raise DeliveryError("A checkpoint is still saved for this checkout.")
    # Even an unreadable recovery marker represents work we must not remove.
    key = hashlib.sha256(
        str(run.checkout.parent.resolve() / run.checkout.name).encode()
    ).hexdigest()
    if state_file_present(run.common, ("review-recovery",), f"{key}.json"):
        raise DeliveryError("This checkout has an incomplete recovery.")
    return candidate.ignored_paths(run.checkout)


def remove_checkout(run: Run, *, continuation: str, recheck: bool = False) -> str:
    if not run.checkout.exists():
        return "No local task checkout to remove."
    coordination.verify(run, _cleanup_health(run))
    ignored = _checkout_files(run)
    stamp = candidate.ignored_stamp(run.checkout, ignored)
    # A repeated CLI invocation starts without the transient recheck notice.
    # Keep the question stable for the same file stamp.
    warning = ""
    if recheck:
        if approval.can_confirm():
            warning = " Ignored files changed."
        else:
            prompts.note("Ignored files changed.")
    if ignored:
        # Keep a dependency tree readable at the prompt, but compare every file.
        if len(ignored) <= 20:
            warning += f" Also removes ignored paths {', '.join(map(repr, ignored))}."
        else:
            paths = sorted(
                {name.split("/", 1)[0] + "/" if "/" in name else name for name in ignored}
            )
            warning += (
                f" Also removes {len(ignored)} ignored files in {', '.join(map(repr, paths))}."
            )
    if not approval.confirm_action(
        approval.bound(
            f"Remove clean task checkout {run.checkout} and its local branch {run.branch} "
            f"at {run.head}?{warning} Keep the remote branch and run history.",
            stamp,
        ),
        continuation,
        f"Remove the local copy of this merged work?{warning} "
        "The branch on GitHub and the history stay.",
    ):
        return "Kept the local checkout."
    # Finish network reads first. Serialize the last local checks and removal
    # with writer claims, without holding that lock over a prompt or GitHub.
    health = _cleanup_health(run)
    if not recheck and (
        _checkout_files(run) != ignored or candidate.ignored_stamp(run.checkout, ignored) != stamp
    ):
        return remove_checkout(run, continuation=continuation, recheck=True)
    with file_lock(run.common / ".wade/delivery", create_parent=False):
        coordination.verify(run, health)
        if (
            _checkout_files(run) != ignored
            or candidate.ignored_stamp(run.checkout, ignored) != stamp
        ):
            raise DeliveryError("Ignored files changed during approval. Inspect them first.")
        worktree.remove_worktree(run.root, run.checkout, force=False)
        try:
            if commit_oid(run.root, f"refs/heads/{run.branch}") != run.head:
                raise GitError("Local branch changed.")
            branch.delete_branch(run.root, run.branch, force=False)
        except GitError:
            return f"Removed the clean checkout. Git kept local branch {run.branch}."
        return "Removed the clean task checkout and its local branch."


def _cleanup_options(run: Run) -> str:
    options = alternatives.retained(run)
    if not options:
        return ""

    def check(option: Run) -> None:
        if Path.cwd().is_relative_to(option.checkout) or _checkout_files(option):
            raise DeliveryError(
                f"Keep the current checkout and ignored files at {option.checkout}."
            )

    for option in options:
        check(option)
    names = "\n".join(f"{o.checkout} · {o.branch} at {o.head}" for o in options)
    if not approval.confirm_action(
        "Remove these clean comparison checkouts and local branches? "
        "This includes work you chose not to publish.\n" + names,
        _command(run, True),
        "Remove the proposals you did not choose? Their local copies and branches go. "
        "Nothing else has that work.",
    ):
        return " Kept the comparison branches."
    _merged(run)
    for option in options:
        check(option)
        delivery_work.remove_alternative(option)
    return " Removed the approved comparison checkouts and branches."


def merge(
    run: Run, health: PullHealth, offer: MergePreview, *, cleanup: bool, recheck: bool = False
) -> str:
    pr = health.pr
    if offer.blockers:
        raise DeliveryError("Resolve the blockers before merging.")
    if pr.state == "MERGED":
        _merged(run)
        note = f"Already merged into {pr.base}. No tracker change."
    else:
        extra = ""
        if recheck:
            extra = " The PR or base changed during the previous confirmation."
        if health.unresolved:
            extra += f" GitHub allows merging with {health.unresolved} open discussions."
        if health.truncated:
            extra += " Partial GitHub history. Inspect earlier review activity before approving."
        closes = offer.reference
        if not approval.confirm_action(
            f"Merge {pr.url} at {pr.head} into {pr.base} at {offer.base_head} "
            f"using {offer.method} ({offer.reference})?{extra}",
            _command(run, cleanup),
            f"Merge PR #{pr.key.number} into {pr.base}?"
            + (f" {closes}." if closes else "")
            + extra,
        ):
            return "Merge declined."
        current = published.inspect(pr.key)
        refreshed = preview(run, current)
        if (
            refreshed.blockers
            or pr.model_copy(update={"body": current.pr.body, "closing": current.pr.closing})
            != current.pr
            or refreshed.base_head != offer.base_head
            or refreshed.method != offer.method
            or refreshed.reference != offer.reference
            or current.unresolved != health.unresolved
            or current.truncated != health.truncated
        ):
            if refreshed.blockers or recheck:
                raise DeliveryError(
                    "The PR, review or target changed during approval. "
                    + " ".join(refreshed.blockers)
                )
            return merge(run, current, refreshed, cleanup=cleanup, recheck=True)
        # A dropped response can still mean success. Never submit a second mutation.
        failure = ""
        try:
            published.merge(current)
        except SETUP_ERRORS as exc:
            failure = str(exc)
        try:
            _merged(run)
        except SETUP_ERRORS as exc:
            if failure:
                raise DeliveryError(f"{failure} {exc}") from exc
            raise
        note = f"Merged {pr.url} into {pr.base}." + task_status.preapproved(run, "merged")
    if cleanup:
        try:
            note += " " + remove_checkout(run, continuation=_command(run, True))
        except SETUP_ERRORS as exc:
            note += f" Checkout preserved. {exc}"
        try:
            note += _cleanup_options(run)
        except SETUP_ERRORS as exc:
            note += f" Comparison cleanup stopped. {exc}"
    return note
