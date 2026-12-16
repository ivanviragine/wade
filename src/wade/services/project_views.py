"""Inspect project methods and navigate actual Git checkouts without starting work."""

from __future__ import annotations

import shlex
from pathlib import Path

from wade.git import candidate, worktree
from wade.git.checkout import checkout_locations, primary_checkout
from wade.models.worktree import Worktree
from wade.services import project_setup, project_tasks
from wade.services.delivery import merging, preparation, records


class Entry(Worktree):
    task: str | None = None
    custom_id: str | None = None
    history_unavailable: bool = False
    phase: str | None = None
    pr: int | None = None
    run_id: str | None = None


def entries(path: Path) -> list[Entry]:
    root, common = checkout_locations(path)
    try:
        runs = records.history(common)
    except records.DeliveryError:
        # Git still knows where the checkouts are. Withhold all run associations.
        return [
            Entry(**item.model_dump(), history_unavailable=True)
            for item in worktree.list_worktrees(root)
        ]
    result: list[Entry] = []
    for item in worktree.list_worktrees(root):
        entry = Entry.model_validate(item.model_dump())
        for run in runs:
            if run.checkout == Path(item.path) and run.branch == item.branch:
                # A published task describes a specific head. The branch may be reused.
                if not candidate.owns_checkout(run) or (
                    run.phase == "published" and run.head != item.head
                ):
                    break
                entry.task = run.preview.key.task_id
                entry.custom_id = run.preview.custom_id
                entry.phase = run.phase
                entry.pr = run.pr.number if run.pr else None
                entry.run_id = run.id
                break
        result.append(entry)
    return result


def select(path: Path, target: str) -> Entry:
    matches = [
        entry
        for entry in entries(path)
        if target in (entry.path, entry.branch, entry.task, entry.custom_id)
    ]
    if len(matches) != 1:
        raise ValueError("Select one checkout by its exact path or branch from wade worktree list.")
    selected = matches[0]
    if not Path(selected.path).is_dir():
        raise ValueError("That checkout is missing. Check git worktree list.")
    return selected


def remove(path: Path, target: str) -> str:
    entry = select(path, target)
    if entry.history_unavailable:
        raise ValueError("Delivery history is unreadable. Keep this checkout until it is repaired.")
    if not entry.run_id:
        raise ValueError("WADE only removes a verified merged delivery checkout.")
    _, common = checkout_locations(path)
    run = records.load(common, entry.run_id)
    if (
        not run.pr
        or not run.publication.confirmed
        or not run.publication.delivered
        or run.phase != "published"
        or records.busy(run)
        or str(run.checkout) != entry.path
        or run.branch != entry.branch
    ):
        raise ValueError(
            "Keep this checkout until the delivery has finished and its PR has merged."
        )
    command = shlex.join(["wade", "worktree", "remove", entry.path])
    return merging.remove_checkout(run, continuation=command)


def methods(path: Path, *, check: bool, base: str | None = None) -> tuple[str, ...]:
    root = primary_checkout(path)
    target = project_setup.resolve_target(root, explicit=base) if check else None
    config = target.config if target else project_tasks.settings(root)
    result = []
    for role, method in config.methods:
        if target and not preparation.method_text(root, target.revision, method).strip():
            raise ValueError(f"Empty {role} method on {target.base}.")
        result.append(f"{role} · {method.canonical}")
    if target:
        result.append(f"Verified on {target.base} at {target.revision[:10]}.")
    return tuple(result)
