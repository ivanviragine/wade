"""Service-level authority for local knowledge writes and pending proposals."""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import ParamSpec, TypeVar

from wade.git import candidate
from wade.git import knowledge as git_knowledge
from wade.git import repo as git_repo
from wade.models.knowledge import KnowledgeActor
from wade.models.run import Run
from wade.services import approval
from wade.services.delivery import records
from wade.services.knowledge_settings import knowledge_settings
from wade.utils.filelock import file_lock

OBSERVER_ENV = "WADE_KNOWLEDGE_OBSERVER"


_P = ParamSpec("_P")
_T = TypeVar("_T")


def knowledge_operation(function: Callable[_P, _T]) -> Callable[_P, _T]:
    """Expose expected local Git failures as user-facing service validation."""

    @wraps(function)
    def wrapped(*args: _P.args, **kwargs: _P.kwargs) -> _T:
        try:
            return function(*args, **kwargs)
        except git_repo.GitError as exc:
            raise ValueError(str(exc)) from exc

    return wrapped


@knowledge_operation
def actor(root: Path) -> KnowledgeActor:
    """A run or planning checkout gives an observation an owner, never write permission."""
    root = root.resolve()
    config = knowledge_settings(root)
    return KnowledgeActor(
        root=str(root),
        repository_id=git_knowledge.repository_identity(root),
        operation_id=config.operation_id or uuid.uuid4().hex,
        session_id=config.operation_id,
        provider=config.provider,
        task_id=config.task_id,
        base_commit=git_knowledge.resolve_commit(root, "HEAD"),
    )


@knowledge_operation
def parked_delivery(root: Path, context: KnowledgeActor) -> Run:
    """A local write belongs to the operator in a stopped, prepared task checkout."""
    common = git_knowledge.common_directory(root)
    run = next((r for r in records.history(common) if r.id == context.session_id), None)
    if (
        run is None
        or run.checkout != root.resolve()
        or run.phase != "parked"
        or not run.prepared
        or not (run.trusted or run.preview.target).config.knowledge.enabled
        or not any(a.action == "launch" for a in run.approvals)
        or records.busy(run)
        or os.environ.get(OBSERVER_ENV) == "1"
    ):
        raise ValueError(
            "Park the owning delivery and close its writer before editing tracked knowledge. "
            "Workers can leave pending observations with wade knowledge feedback."
        )
    if not approval.can_confirm():
        raise approval.NeedsTerminalError(
            "Run this command in a separate terminal in the parked checkout."
        )
    candidate.inspect(run)
    return run


@contextmanager
def edit(author: KnowledgeActor) -> Iterator[Run]:
    """Revalidate a parked writer under the resume lock for a short local edit."""
    root = Path(author.root)
    common = git_knowledge.common_directory(root)
    with file_lock(common / ".wade/delivery", create_parent=False):
        yield parked_delivery(root, author)


def assert_author(root: Path) -> KnowledgeActor:
    context = actor(root)
    parked_delivery(root, context)
    return context


@knowledge_operation
def assert_author_path(path: Path) -> KnowledgeActor:
    parent = path.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    top = git_repo._run_git("rev-parse", "--show-toplevel", cwd=parent).stdout.strip()
    root = Path(top).resolve()
    if path.is_symlink() or not path.resolve().is_relative_to(root):
        raise ValueError("Tracked knowledge path escapes its owning worktree")
    return assert_author(root)
