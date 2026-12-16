"""Ignored, owner-bound detached knowledge proposals; never a tracked main spool."""

from __future__ import annotations

import shlex
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from wade.git import knowledge as git_knowledge
from wade.models.config import KnowledgeConfig
from wade.models.knowledge import (
    KnowledgeProposal,
    ProposalAcceptanceEvent,
    ProposalDisposition,
    ProposalOwner,
)
from wade.models.run import PlanRun, Run
from wade.services import approval, knowledge_ownership
from wade.services.delivery import records
from wade.services.knowledge_settings import knowledge_settings
from wade.services.knowledge_store import append_event, history_text
from wade.ui.console import literal
from wade.utils.filelock import file_lock
from wade.utils.knowledge_events import (
    body_digest,
    canonical_json,
    decode_history,
    digest_text,
)
from wade.utils.knowledge_file import parse_entries, resolve_knowledge_path, resolve_ratings_path
from wade.utils.safe_state import atomic_write_state_file, read_state_file


def _key(value: str) -> str:
    return digest_text(value).split(":", 1)[1]


def _location(root: Path, operation: str, proposal_id: str) -> tuple[Path, tuple[str, ...], str]:
    return (
        git_knowledge.common_directory(root),
        ("knowledge", "proposals", _key(operation)),
        _key(proposal_id) + ".json",
    )


@knowledge_ownership.knowledge_operation
def proposals(root: Path) -> tuple[KnowledgeProposal, ...]:
    common = git_knowledge.common_directory(root)
    directory = common / ".wade/knowledge/proposals"
    if directory.is_symlink():
        raise ValueError("Knowledge proposal queue cannot be a symlink")
    if not directory.exists():
        return ()
    result: list[KnowledgeProposal] = []
    for partition in sorted(directory.iterdir()):
        if partition.is_symlink() or not partition.is_dir():
            raise ValueError("Unsafe knowledge proposal partition")
        for path in sorted(partition.glob("*.json")):
            raw = read_state_file(common, ("knowledge", "proposals", partition.name), path.name)
            if raw is None:
                raise ValueError("Unreadable/unsafe knowledge proposal " + str(path))
            result.append(KnowledgeProposal.model_validate_json(raw))
    return tuple(sorted(result, key=lambda proposal: proposal.proposal_id))


def find_proposal(root: Path, proposal_id: str) -> KnowledgeProposal:
    matches = [p for p in proposals(root) if p.proposal_id == proposal_id]
    if len(matches) != 1:
        raise ValueError("Proposal ID is missing or ambiguous")
    return matches[0]


def stage_proposal(
    root: Path, config: KnowledgeConfig, entry_id: str, payload: dict[str, Any]
) -> KnowledgeProposal:
    context = knowledge_ownership.actor(root)
    path = resolve_knowledge_path(root, config)
    with file_lock(path):
        entries = [entry for entry in parse_entries(path.read_text()) if entry.entry_id == entry_id]
        if len(entries) != 1:
            raise ValueError("The knowledge entry is missing or ambiguous.")
        digest = body_digest(entries[0])
    owner = ProposalOwner.model_validate(context.model_dump(exclude={"root"}))
    return _enqueue(root, owner, entry_id, digest, payload, None)


def stage_plan(plan: PlanRun) -> None:
    """Record explicit plan observations without guessing a future tracker destination."""
    if (
        not plan.bundle
        or not plan.bundle.knowledge_proposals
        or not plan.target.config.knowledge.enabled
    ):
        return
    owner = ProposalOwner(
        repository_id=git_knowledge.repository_identity(plan.root),
        operation_id=plan.id,
        session_id=plan.id,
        provider=plan.target.config.provider.name,
        task_id=plan.task.task_id if plan.task else None,
        base_commit=plan.target.revision,
    )
    for item in plan.bundle.knowledge_proposals:
        _enqueue(
            plan.root,
            owner,
            item.entry_id,
            item.body_digest,
            item.model_dump(mode="json"),
            item.plan_filename,
        )


def _enqueue(
    root: Path,
    owner: ProposalOwner,
    entry_id: str,
    digest: str,
    payload: dict[str, Any],
    plan_filename: str | None,
) -> KnowledgeProposal:
    stable_payload = dict(payload)
    if stable_payload.get("event_id"):
        stable_payload.pop("ts", None)
    proposal_id = str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            canonical_json(
                [
                    "wade-knowledge-proposal-v1",
                    owner.model_dump(mode="json"),
                    entry_id,
                    digest,
                    stable_payload,
                    plan_filename,
                ]
            ),
        )
    )
    common, directories, filename = _location(root, owner.operation_id, proposal_id)
    lock = common / ".wade/knowledge/queue.lock"
    with file_lock(lock, create_parent=False, resolve_path=False):
        previous = read_state_file(common, directories, filename)
        if previous is not None:
            proposal = KnowledgeProposal.model_validate_json(previous)
            if proposal.owner != owner or proposal.body_digest != digest:
                raise ValueError("Conflicting durable proposal identity")
            return proposal
        proposal = KnowledgeProposal(
            proposal_id=proposal_id,
            owner=owner,
            entry_id=entry_id,
            body_digest=digest,
            original_payload=payload,
            proposed_at=datetime.now(UTC),
            plan_filename=plan_filename,
        )
        if not atomic_write_state_file(
            common, directories, filename, proposal.model_dump_json().encode()
        ):
            raise ValueError("Could not durably persist knowledge proposal")
        return proposal


@knowledge_ownership.knowledge_operation
def dispositions(root: Path) -> tuple[ProposalDisposition, ...]:
    path = git_knowledge.common_directory(root) / ".wade/knowledge/dispositions.jsonl"
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Unsafe proposal dispositions")
    if not path.exists():
        return ()
    return tuple(
        ProposalDisposition.model_validate_json(line)
        for line in path.read_text().splitlines()
        if line.strip()
    )


def disposition(
    root: Path,
    proposal_id: str,
    action: Literal["retained", "discarded", "accepted", "assessed"],
    note: str,
    event_id: str | None = None,
) -> ProposalDisposition:
    proposal = find_proposal(root, proposal_id)
    identity = str(
        uuid.uuid5(uuid.NAMESPACE_URL, canonical_json([proposal_id, action, event_id, note]))
    )
    path = git_knowledge.common_directory(root) / ".wade/knowledge/dispositions.jsonl"
    existing = next((d for d in dispositions(root) if d.disposition_id == identity), None)
    if existing is not None:
        return existing
    if action == "discarded" and not approval.confirm_action(
        f"Discard observation {literal(proposal_id)} on {literal(proposal.entry_id)}? "
        f"It can no longer be accepted. Record this reason? {literal(note)}",
        shlex.join(["wade", "knowledge", "proposals", "discard", proposal_id, "--note", note]),
    ):
        raise ValueError("The observation remains pending.")
    item = ProposalDisposition(
        proposal_id=proposal_id,
        disposition_id=identity,
        action=action,
        at=datetime.now(UTC),
        note=note,
        event_id=event_id,
    )
    append_event(path, item.model_dump(mode="json"), tracked=False)
    return item


def _verify_delivery(run: Run, proposal: KnowledgeProposal, path: Path) -> None:
    """An observation can follow its own run or the selected member of its original plan."""
    owner = proposal.owner
    accepted = run.preview.plan
    key = run.preview.key
    if owner.session_id != owner.operation_id:
        raise ValueError("Observation has no verified owner.")
    if owner.operation_id == run.id and not proposal.plan_filename:
        if owner.task_id != key.task_id:
            raise ValueError("Observation belongs to a different task owner.")
    elif accepted and accepted.plan_id == owner.operation_id:
        plan = records.plan(run.common, owner.operation_id)
        if (
            not plan
            or plan.phase != "ready"
            or plan.origin != run.origin
            or not plan.bundle
            or owner.task_id != (plan.task.task_id if plan.task else None)
            or accepted.task != key
        ):
            raise ValueError("Cannot verify the original plan owner.")
        name = proposal.plan_filename
        if name is None and len(plan.bundle.plans) == 1:
            name = plan.bundle.plans[0].filename
        if name is None or plan.accepted.get(name) != accepted:
            raise ValueError("Observation has no matching accepted plan member. Leave it pending.")
    else:
        raise ValueError("Observation has a different owner. Leave it pending.")
    text = git_knowledge.read_tree_text(
        run.checkout, owner.base_commit, path.relative_to(run.checkout).as_posix()
    )
    original = [e for e in parse_entries(text or "") if e.entry_id == proposal.entry_id]
    if len(original) != 1 or body_digest(original[0]) != proposal.body_digest:
        raise ValueError("Observation does not match its original committed snapshot.")


def check_new_receipts(run: Run, tree: str) -> None:
    """Check only changes to recorded history, in the exact candidate Git tree."""
    target = run.trusted or run.preview.target
    if not target.config.knowledge.enabled:
        return
    path = resolve_knowledge_path(run.checkout, target.config.knowledge)
    relative = resolve_ratings_path(path).relative_to(run.checkout).as_posix()
    # Adoption merges the approved branch before copying any uncommitted edits.
    # Only its committed history can predate this delivery.
    source = run.start
    if run.adoption and run.adoption.applied and run.adoption.source.head:
        source = run.adoption.source.head
    previous = history_text(run.checkout, source, relative)
    text = history_text(run.checkout, tree, relative)
    if text == previous:
        return
    original = decode_history(previous)
    current = decode_history(text)
    if current.problems:
        raise ValueError("Repair the knowledge history before submitting. " + current.problems[0])
    base = (
        original
        if source == target.revision
        else decode_history(history_text(run.checkout, target.revision, relative))
    )
    prior = Counter(map(canonical_json, original.legacy_records))
    incoming = Counter(map(canonical_json, base.legacy_records))
    working = Counter(map(canonical_json, current.legacy_records))
    if not prior <= working <= (prior | incoming) or not set(original.events) <= set(
        current.events
    ):
        raise ValueError("Restore the original knowledge history before submitting.")
    # Ownership and claim content were checked when the developer accepted the
    # observation. A later plan revision cannot change that decision.
    for event in set(current.events).difference(original.events, base.events):
        if digest_text(canonical_json(event.model_dump(mode="json"))) not in run.knowledge_receipts:
            kind = "acceptance" if isinstance(event, ProposalAcceptanceEvent) else "history edit"
            raise ValueError(
                f"Remove the unapproved knowledge {kind}. Use wade knowledge feedback "
                "to leave an observation for the developer."
            )
        if isinstance(event, ProposalAcceptanceEvent) and any(
            d.action == "discarded" and d.proposal_id == event.proposal_id
            for d in dispositions(run.checkout)
        ):
            raise ValueError("Remove the discarded observation's acceptance before submitting.")


def verify_acceptance(
    root: Path, config: KnowledgeConfig, proposal_id: str, entry_id: str | None = None
) -> KnowledgeProposal:
    actor = knowledge_ownership.actor(root)
    run = knowledge_ownership.parked_delivery(root, actor)
    proposal = find_proposal(root, proposal_id)
    if (
        actor.repository_id != proposal.owner.repository_id
        or actor.provider != proposal.owner.provider
        or actor.provider is None
        or actor.task_id is None
    ):
        raise ValueError("Proposal belongs to another repository/provider or unresolved owner")
    path = resolve_knowledge_path(root, config)
    _verify_delivery(run, proposal, path)
    if entry_id is not None and proposal.entry_id != entry_id:
        raise ValueError("Proposal assessment names another knowledge entry")
    if any(d.proposal_id == proposal_id and d.action == "discarded" for d in dispositions(root)):
        raise ValueError("Proposal was explicitly discarded")
    entries = [e for e in parse_entries(path.read_text()) if e.entry_id == proposal.entry_id]
    if len(entries) != 1 or body_digest(entries[0]) != proposal.body_digest:
        raise ValueError(
            "Proposal claim content changed; retain pending and recheck current content"
        )
    return proposal


def accept_proposal(
    root: Path, config: KnowledgeConfig, proposal_id: str
) -> ProposalAcceptanceEvent:
    proposal = verify_acceptance(root, config, proposal_id)
    settings = knowledge_settings(root)
    ratings = resolve_ratings_path(resolve_knowledge_path(root, config))
    payload = proposal.original_payload
    summary = literal(str(payload.get("feedback") or payload.get("dir") or "observation"))
    note = literal(str(payload.get("note") or ""))
    if not approval.confirm_action(
        f"Accept {summary} on {proposal.entry_id} for task {literal(str(settings.task_id))}? "
        f"{note} Record the observation in {literal(str(ratings.relative_to(root)))} for "
        "the next delivery. This grants no correctness assessment.",
        shlex.join(["wade", "knowledge", "proposals", "accept", proposal_id]),
    ):
        raise ValueError("Left the observation pending.")
    # Resume takes the same short lock to claim a writer. Never hold it while prompting.
    with knowledge_ownership.edit(knowledge_ownership.actor(root)) as run:
        if knowledge_settings(root) != settings:
            raise ValueError("The delivery changed. Check the proposal again.")
        return _record_acceptance(root, config, proposal, run=run)


def _record_acceptance(
    root: Path, config: KnowledgeConfig, proposal: KnowledgeProposal, *, run: Run
) -> ProposalAcceptanceEvent:
    proposal_id = proposal.proposal_id
    path = resolve_knowledge_path(root, config)
    ratings = resolve_ratings_path(path)
    with file_lock(path):
        if verify_acceptance(root, config, proposal_id) != proposal:
            raise ValueError("The observation changed. Check the proposal again.")
        history = decode_history(ratings.read_text() if ratings.exists() else "")
        if history.problems:
            raise ValueError("; ".join(history.problems))
        existing = next(
            (
                e
                for e in history.events
                if isinstance(e, ProposalAcceptanceEvent) and e.proposal_id == proposal_id
            ),
            None,
        )
        common = git_knowledge.common_directory(root)
        directories = ("knowledge", "acceptances")
        filename = _key(proposal_id) + ".json"
        with file_lock(
            common / ".wade/knowledge/queue.lock", create_parent=False, resolve_path=False
        ):
            raw = read_state_file(common, directories, filename)
            event = (
                ProposalAcceptanceEvent.model_validate_json(raw)
                if raw is not None
                else existing
                or ProposalAcceptanceEvent(
                    event_id=str(uuid.uuid5(uuid.NAMESPACE_URL, "knowledge-accept:" + proposal_id)),
                    entry_id=proposal.entry_id,
                    proposal_id=proposal_id,
                    body_digest=proposal.body_digest,
                    accepted_at=datetime.now(UTC),
                )
            )
            if (
                event.entry_id != proposal.entry_id
                or event.proposal_id != proposal_id
                or event.body_digest != proposal.body_digest
                or event.event_id
                != str(uuid.uuid5(uuid.NAMESPACE_URL, "knowledge-accept:" + proposal_id))
                or (existing is not None and existing != event)
            ):
                raise ValueError("Conflicting immutable proposal acceptance; originals retained")
            if raw is None and not atomic_write_state_file(
                common, directories, filename, event.model_dump_json().encode()
            ):
                raise ValueError("Could not persist immutable shared acceptance before append")
            if existing is None:
                append_event(ratings, event.model_dump(mode="json"), run=run)
            disposition(
                root,
                proposal_id,
                "accepted",
                "Owner/content verified; no correctness assessment granted. "
                "Fresh committed-evidence check required.",
                event.event_id,
            )
        return event


def validate_queue_ownership(root: Path) -> None:
    """Validate ignored queue structure/ownership without accepting any proposal."""
    common = git_knowledge.common_directory(root)
    identity = git_knowledge.repository_identity(root)
    pending = {p.proposal_id: p for p in proposals(root)}
    if any(p.owner.repository_id != identity for p in pending.values()):
        raise ValueError("Knowledge proposal queue contains a foreign repository owner")
    for record in dispositions(root):
        if record.proposal_id not in pending:
            raise ValueError("Knowledge disposition names an unavailable original proposal")
    acceptance_directory = common / ".wade/knowledge/acceptances"
    if acceptance_directory.is_symlink():
        raise ValueError("Unsafe immutable acceptance directory")
    if acceptance_directory.exists():
        for path in acceptance_directory.glob("*.json"):
            raw = read_state_file(common, ("knowledge", "acceptances"), path.name)
            if raw is None:
                raise ValueError("Unreadable immutable acceptance")
            accepted = ProposalAcceptanceEvent.model_validate_json(raw)
            proposal = pending.get(accepted.proposal_id)
            if (
                proposal is None
                or path.name != _key(accepted.proposal_id) + ".json"
                or accepted.entry_id != proposal.entry_id
                or accepted.body_digest != proposal.body_digest
                or accepted.event_id
                != str(uuid.uuid5(uuid.NAMESPACE_URL, "knowledge-accept:" + accepted.proposal_id))
            ):
                raise ValueError("Immutable acceptance differs from original proposal")
