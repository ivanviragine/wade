"""Task operations shared across trackers. PRs use the repository on origin."""

from __future__ import annotations

from abc import ABC, abstractmethod

from wade.models.config import ProviderConfig
from wade.models.task import CloseReason, Label, Task, TaskState


def account(person: object, key: str) -> str | None:
    """ClickUp gives account IDs as strings or numbers. GitHub logins ignore case."""
    value = person.get(key) if isinstance(person, dict) else None
    if key == "id" and type(value) is int:
        return str(value)
    if not isinstance(value, str) or not value.strip():
        return None
    return value.lower() if key == "login" else value


def assignees(people: object, key: str) -> tuple[str | None, ...] | None:
    # Only an explicit empty list establishes that the task is unassigned.
    if not isinstance(people, list):
        return None
    return tuple(account(person, key) for person in people)


class AbstractTaskProvider(ABC):
    """Task bodies, labels, comments and state on the configured tracker."""

    def __init__(self, config: ProviderConfig | None = None) -> None:
        self._config = config or ProviderConfig()

    # --- Issue CRUD ---

    @abstractmethod
    def list_tasks(
        self,
        label: str | None = None,
        state: TaskState | None = TaskState.OPEN,
        limit: int = 50,
        exclude_labels: list[str] | None = None,
    ) -> list[Task]:
        """List tasks matching the given filters. Pass state=None to list all states."""

    @abstractmethod
    def create_task(
        self,
        title: str,
        body: str,
        labels: list[str] | None = None,
    ) -> Task:
        """Create a new task. Returns the created task with its ID and URL."""

    @abstractmethod
    def read_task(self, task_id: str) -> Task:
        """Read a single task by its ID (e.g., issue number)."""

    def _is_not_found_error(self, error: Exception) -> bool:
        """Override in concrete providers to detect provider-specific not-found errors.

        Returns True if the error indicates the task was not found (e.g., deleted issue).
        Returns False for other errors (auth, network, etc.) which will be re-raised.
        """
        return False

    def read_task_or_none(self, task_id: str) -> Task | None:
        """Read a single task by its ID, returning None if not found.

        Unlike read_task(), this method returns None only for explicit "not found"
        conditions (e.g., deleted issue). Other exceptions (auth, network, server)
        are re-raised to avoid masking real failures.

        Subclasses should override _is_not_found_error() to detect provider-specific
        not-found conditions. Subclasses may also override this method entirely for
        more efficient error handling (e.g., using check=False in subprocess calls).
        """
        try:
            return self.read_task(task_id)
        except Exception as e:
            if self._is_not_found_error(e):
                return None
            raise

    @abstractmethod
    def update_task(
        self,
        task_id: str,
        body: str | None = None,
        title: str | None = None,
    ) -> Task:
        """Update task title and/or body."""

    def find_tasks_by_body_marker(
        self,
        marker: str,
        label: str | None = None,
        state: TaskState | None = TaskState.OPEN,
    ) -> list[Task]:
        """Exhaustively find tasks whose body contains an exact durable marker.

        Implementations must not apply a caller-visible task-list limit. This is
        used only for recovery markers, where silently missing a matching task
        could create a duplicate external task.
        """
        raise NotImplementedError(
            "This task provider cannot safely reconcile planning handoff markers"
        )

    @abstractmethod
    def close_task(self, task_id: str, reason: CloseReason | None = None) -> Task:
        """Close a task, optionally with a typed reason (e.g. GitHub's "not planned").

        Providers without a close-reason concept accept and ignore ``reason``.
        """

    @abstractmethod
    def comment_on_task(self, task_id: str, body: str) -> None:
        """Add a comment to a task."""

    # --- Label management ---

    @abstractmethod
    def ensure_label(self, label: Label) -> None:
        """Ensure a label exists, creating it if needed."""

    @abstractmethod
    def add_label(self, task_id: str, label_name: str) -> None:
        """Add a label to a task (non-fatal on failure)."""

    @abstractmethod
    def remove_label(self, task_id: str, label_name: str) -> None:
        """Remove a label from a task (non-fatal on failure)."""
