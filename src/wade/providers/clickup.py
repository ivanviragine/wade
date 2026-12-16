"""ClickUp provider — wraps the ClickUp REST API v2 for task and tag operations.

All ClickUp interactions go through the HTTP API using an API token
for authentication. Tags are used as the label equivalent.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import structlog

from wade.models.activity import Exclusions
from wade.models.config import ProviderConfig, ProviderID
from wade.models.continuity import TaskKey
from wade.models.daily import Feed, TaskFact
from wade.models.task import (
    CloseReason,
    Label,
    Task,
    TaskState,
    parse_complexity_from_body,
    parse_complexity_from_labels,
    parse_tracking_child_ids,
)
from wade.providers._pr_delegate import GitHubPRDelegateMixin
from wade.providers.base import AbstractTaskProvider
from wade.providers.daily import blocked_by, estimate_minutes, remaining
from wade.utils.http import APIError, HTTPClient

if TYPE_CHECKING:
    from wade.providers.github import GitHubProvider

logger = structlog.get_logger()

# Compatibility names only for task payloads without a canonical status type.
_LEGACY_CLOSED_STATUSES = frozenset({"closed", "complete", "done"})


def _segment(value: str) -> str:
    """Percent-encode one URL path segment so ``/``, ``?`` and ``#`` stay literal.

    Dot-only segments (``.``, ``..``) are encoded too; otherwise HTTP clients
    remove them as relative path segments and the request hits another endpoint.
    """
    if value and value.strip(".") == "":
        return "%2E" * len(value)
    return quote(value, safe="")


def _task_path(task_id: str) -> str:
    """Endpoint for one task; the opaque ID is never parsed as URL syntax."""
    return f"/api/v2/task/{_segment(task_id)}"


def _epoch_ms_to_datetime(ms: str | None) -> datetime | None:
    """Convert a ClickUp epoch-millisecond string to a datetime."""
    if not ms:
        return None
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=UTC)
    except (ValueError, TypeError, OverflowError):
        return None


def _is_canonical_closed(status: dict[str, Any]) -> bool:
    status_type = status.get("type")
    return isinstance(status_type, str) and status_type.strip().lower() == "closed"


def _parse_clickup_task(raw: dict[str, Any]) -> Task:
    """Convert a ClickUp task JSON object to a WADE Task model."""
    status_obj = raw.get("status") or {}
    status_type = status_obj.get("type")
    if isinstance(status_type, str):
        status_type = status_type.strip().lower()
    if status_type is None or status_type == "":
        # Older payloads omit type. Canonical Done deliberately remains OPEN.
        status_name = (status_obj.get("status") or "").strip().lower()
        state = TaskState.CLOSED if status_name in _LEGACY_CLOSED_STATUSES else TaskState.OPEN
    else:
        state = TaskState.CLOSED if status_type == "closed" else TaskState.OPEN

    tags: list[Label] = []
    for tag in raw.get("tags") or []:
        color = (tag.get("tag_bg") or "ededed").lstrip("#")
        tags.append(Label(name=tag.get("name", ""), color=color))

    body = raw.get("markdown_description") or raw.get("description") or ""

    return Task(
        has_open_children=any(
            not _is_canonical_closed(child.get("status") or {})
            for child in raw.get("subtasks") or []
        ),
        id=str(raw.get("id", "")),
        parent_id=str(raw["parent"]) if raw.get("parent") else None,
        title=raw.get("name", ""),
        body=body,
        state=state,
        complexity=parse_complexity_from_labels(tags) or parse_complexity_from_body(body),
        labels=tags,
        url=raw.get("url", ""),
        created_at=_epoch_ms_to_datetime(raw.get("date_created")),
        updated_at=_epoch_ms_to_datetime(raw.get("date_updated")),
    )


class MissingClickUpTokenError(ValueError):
    """The named credential is unset. No provider response or token is included."""


class ClickUpProvider(GitHubPRDelegateMixin, AbstractTaskProvider):
    """ClickUp tasks + tags via REST API v2.

    PRs continue to flow through GitHub, so PR-review thread / comment APIs
    are delegated to an inner GitHubProvider via :class:`GitHubPRDelegateMixin`.
    """

    def __init__(
        self,
        config: ProviderConfig | None = None,
        github_provider: GitHubProvider | None = None,
    ) -> None:
        super().__init__(config)

        token_env = self._config.api_token_env or "CLICKUP_API_TOKEN"
        api_key = os.environ.get(token_env, "")
        if not api_key:
            raise MissingClickUpTokenError(
                f"ClickUp API token not found. Set the {token_env} environment variable."
            )

        self._list_id = self._config.settings.get("list_id", "")
        self._team_id = self._config.settings.get("team_id", "")
        if not self._list_id or not self._team_id:
            raise ValueError(
                "ClickUp provider requires 'list_id' and 'team_id' in provider.settings"
            )

        self._client = HTTPClient(
            base_url="https://api.clickup.com",
            headers={
                "Authorization": api_key,
                "Content-Type": "application/json",
            },
        )
        self._space_id: str | None = None
        self._init_pr_delegate(github_provider)

    # --- Issue CRUD ---

    # ClickUp returns at most 100 tasks per page
    _PAGE_SIZE = 100

    def list_tasks(
        self,
        label: str | None = None,
        state: TaskState | None = TaskState.OPEN,
        limit: int = 50,
        exclude_labels: list[str] | None = None,
        *,
        exclusions: Exclusions | None = None,
    ) -> list[Task]:
        """List tasks using the filtered team tasks endpoint."""
        tasks: list[Task] = []
        page = 0

        while len(tasks) < limit:
            params: dict[str, Any] = {
                "page": str(page),
                "subtasks": "false",
                "include_markdown_description": "true",
                "include_closed": "true" if state is None or state == TaskState.CLOSED else "false",
            }

            if label:
                params["tags[]"] = label

            # Filter to the configured list
            params["list_ids[]"] = self._list_id

            data = self._client.get(
                f"/api/v2/team/{_segment(self._team_id)}/task",
                params=params,
            )

            raw_tasks: list[dict[str, Any]] = data.get("tasks", [])
            if not raw_tasks:
                break

            for raw in raw_tasks:
                if exclusions is not None:
                    fact = self._fact(raw)
                    if fact.list_id != self._list_id or fact.list_id in exclusions.lists:
                        continue
                    if fact.key.task_id in exclusions.tasks or fact.custom_id in exclusions.tasks:
                        continue
                task = _parse_clickup_task(raw)

                # Apply state filter
                if state is not None and task.state != state:
                    continue

                # Apply exclude_labels filter
                if exclude_labels:
                    task_label_names = {lbl.name for lbl in task.labels}
                    if task_label_names & set(exclude_labels):
                        continue

                tasks.append(task)
                if len(tasks) >= limit:
                    break

            # Stop if this was the last page (fewer results than page size)
            if len(raw_tasks) < self._PAGE_SIZE:
                break

            page += 1

        return tasks

    def find_tasks_by_body_marker(
        self,
        marker: str,
        label: str | None = None,
        state: TaskState | None = TaskState.OPEN,
        *,
        include_subtasks: bool = False,
    ) -> list[Task]:
        """Exhaustively scan the configured list for one recovery marker."""
        matches: list[Task] = []
        page = 0
        while True:
            params: dict[str, Any] = {
                "page": str(page),
                "subtasks": "true" if include_subtasks else "false",
                "include_closed": "true" if state is None or state == TaskState.CLOSED else "false",
                "list_ids[]": self._list_id,
            }
            if label:
                params["tags[]"] = label
            data = self._client.get(
                f"/api/v2/team/{self._team_id}/task",
                params=params,
            )
            raw_tasks: list[dict[str, Any]] = data.get("tasks", [])
            if not raw_tasks:
                break
            for raw in raw_tasks:
                task = _parse_clickup_task(raw)
                if state is not None and task.state != state:
                    continue
                if marker in task.body:
                    matches.append(task)
            if len(raw_tasks) < self._PAGE_SIZE:
                break
            page += 1
        return matches

    def create_planned(self, title: str, body: str, estimate: str, parent: str | None) -> str:
        """Send one creation to the selected List. Read the result separately."""
        data = self._client.post(
            f"/api/v2/list/{_segment(self._list_id)}/task",
            json={
                "name": title,
                "markdown_content": body,
                "tags": ["complexity:" + estimate],
                **({"parent": parent} if parent else {}),
            },
        )
        if not data.get("id"):
            raise ValueError("ClickUp did not confirm the new task.")
        return str(data["id"])

    def create_task(
        self,
        title: str,
        body: str,
        labels: list[str] | None = None,
    ) -> Task:
        """Create a task in the configured ClickUp list."""
        payload: dict[str, Any] = {
            "name": title,
            "markdown_content": body,
        }
        if labels:
            payload["tags"] = labels

        data = self._client.post(
            f"/api/v2/list/{_segment(self._list_id)}/task",
            json=payload,
        )

        task = _parse_clickup_task(data)
        logger.info("clickup.task_created", task_id=task.id, title=title)
        return task

    def read_task(self, task_id: str) -> Task:
        """Read a single task by its ID."""
        return _parse_clickup_task(self._read_task_data(task_id))

    def read_workspace_task(self, task_id: str) -> Task:
        """Do not attribute a task from another accessible workspace to this project."""
        data = self._read_task_data(task_id, True)
        if str(data.get("team_id", "")) != self._team_id:
            raise ValueError("Cannot verify the ClickUp workspace for this task.")
        return _parse_clickup_task(data)

    def _fact(
        self,
        raw: dict[str, Any],
        viewer: str | None = None,
        completed: dict[str, bool] | None = None,
    ) -> TaskFact:
        if str(raw.get("team_id", "")) != self._team_id or not raw.get("id"):
            raise ValueError("Cannot verify ClickUp workspace or task.")
        status = raw["status"]
        due = _epoch_ms_to_datetime(raw.get("due_date"))
        home = (raw.get("list") or {}).get("id")
        priority = (raw.get("priority") or {}).get("id")
        deps = [
            str(link["depends_on"])
            for link in raw.get("dependencies") or []
            if str(link.get("task_id")) == str(raw["id"]) and link.get("depends_on")
        ]
        return TaskFact(
            key=TaskKey(provider=ProviderID.CLICKUP, scope=self._team_id, task_id=str(raw["id"])),
            custom_id=raw.get("custom_id"),
            title=raw["name"],
            status=status["status"],
            closed=_is_canonical_closed(status),
            url=raw.get("url"),
            list_id=str(home) if home else None,
            observed_at=datetime.now(UTC),
            assigned=any(str(user["id"]) == viewer for user in raw.get("assignees", []))
            if viewer
            else None,
            due=due.astimezone().date() if due else None,
            priority=priority,
            estimate_minutes=estimate_minutes(
                (tag["name"] for tag in raw.get("tags") or ()), raw.get("time_estimate")
            ),
            blocked=blocked_by(deps, completed),
            prerequisites=tuple(deps),
        )

    def _lookup(self, task_id: str, deadline: float, *, delivery: bool = False) -> dict[str, Any]:
        """Accept an exact native ID or a verified workspace custom ID."""
        params = (
            {"include_markdown_description": "true", "include_subtasks": "true"} if delivery else {}
        )
        try:
            raw = self._client.get(
                _task_path(task_id), params=params or None, timeout=remaining(deadline)
            )
        except APIError as exc:
            if exc.status_code not in (400, 404):
                raise
            raw = self._client.get(
                _task_path(task_id),
                params={**params, "custom_task_ids": "true", "team_id": self._team_id},
                timeout=remaining(deadline),
            )
        if task_id not in (str(raw.get("id", "")), raw.get("custom_id")):
            raise ValueError("ClickUp returned a different task.")
        return raw

    def observe_task(self, task_id: str, deadline: float) -> TaskFact:
        return self._fact(self._lookup(task_id, deadline))

    def resolve_task(self, task_id: str, deadline: float) -> tuple[Task, TaskFact]:
        raw = self._lookup(task_id, deadline, delivery=True)
        return _parse_clickup_task(raw), self._fact(raw)

    def move(self, native_id: str, status: str) -> None:
        """One write to the verified native task. The caller reads back even on timeout."""
        self._client.put(_task_path(native_id), json={"status": status})

    def daily(self, deadline: float) -> Feed:
        viewer = self._client.get("/api/v2/user", timeout=remaining(deadline))["user"]
        data = self._client.get(
            f"/api/v2/list/{_segment(self._list_id)}/task",
            params={
                "include_closed": "true",
                "order_by": "updated",
                "reverse": "true",
                "subtasks": "true",
            },
            timeout=remaining(deadline),
        )
        rows = data["tasks"]
        completed = {str(row["id"]): _is_canonical_closed(row["status"]) for row in rows}
        return Feed(
            observed_at=datetime.now(UTC),
            tasks=tuple(self._fact(raw, str(viewer["id"]), completed) for raw in rows),
            gaps=("partial task list",) if len(rows) >= self._PAGE_SIZE else (),
        )

    def close(self) -> None:
        self._client.close()

    def update_task(
        self,
        task_id: str,
        body: str | None = None,
        title: str | None = None,
    ) -> Task:
        """Update a task's title and/or body."""
        payload: dict[str, Any] = {}
        if body is not None:
            payload["markdown_content"] = body
        if title is not None:
            payload["name"] = title

        if payload:
            self._client.put(_task_path(task_id), json=payload)

        return self.read_task(task_id)

    def close_task(self, task_id: str, reason: CloseReason | None = None) -> Task:
        """Resolve the task's home List Closed status, write it, and verify closure.

        Canonical Done stays open. Unusable destination metadata fails before
        mutation; name-only read compatibility is never a close destination.
        ClickUp has no close-reason concept, so ``reason`` is accepted and ignored.
        """
        raw = self._read_task_data(task_id)
        if _is_canonical_closed(raw.get("status") or {}):
            return _parse_clickup_task(raw)

        home_list = raw.get("list") or {}
        list_id = home_list.get("id") if isinstance(home_list, dict) else None
        if not isinstance(list_id, str) or not list_id.strip():
            raise ValueError(f"Cannot close ClickUp task {task_id}: missing home List ID")

        metadata = self._client.get(f"/api/v2/list/{_segment(list_id)}")
        statuses = metadata.get("statuses")
        if not isinstance(statuses, list):
            raise ValueError(f"Cannot resolve Closed status for ClickUp List {list_id}")
        closed_statuses = [
            status
            for status in statuses
            if isinstance(status, dict) and _is_canonical_closed(status)
        ]
        if len(closed_statuses) != 1:
            raise ValueError(
                f"Expected exactly one canonical Closed status for ClickUp List {list_id}"
            )
        target = closed_statuses[0].get("status")
        if not isinstance(target, str) or not target.strip():
            raise ValueError(f"Closed status for ClickUp List {list_id} has no usable name")

        self._client.put(_task_path(task_id), json={"status": target})
        updated = self._read_task_data(task_id)
        if not _is_canonical_closed(updated.get("status") or {}):
            raise ValueError(
                f"ClickUp task {task_id} is not canonically closed after status update"
            )
        task = _parse_clickup_task(updated)
        logger.info("clickup.task_closed", task_id=task_id)
        return task

    def comment_on_task(self, task_id: str, body: str) -> None:
        """Add a comment to a task."""
        self._client.post(
            f"{_task_path(task_id)}/comment",
            json={"comment_text": body},
        )

    # --- Label management (via ClickUp tags) ---

    def ensure_label(self, label: Label) -> None:
        """Ensure a tag exists in the space, creating it if needed."""
        space_id = self._resolve_space_id()

        # Check if tag already exists
        try:
            data = self._client.get(f"/api/v2/space/{space_id}/tag")
            existing_tags: list[dict[str, Any]] = data.get("tags", [])
            for tag in existing_tags:
                if tag.get("name") == label.name:
                    return
        except APIError:
            pass  # Search failed — try creating anyway

        # Create the tag
        try:
            self._client.post(
                f"/api/v2/space/{space_id}/tag",
                json={"tag": {"name": label.name, "tag_bg": f"#{label.color}"}},
            )
            logger.info("clickup.tag_created", name=label.name)
        except APIError as e:
            # Duplicate tag is fine — any other 400 should surface
            if e.status_code == 400 and "already exists" in str(e).lower():
                return
            raise

    def add_label(self, task_id: str, label_name: str) -> None:
        """Add a tag to a task (non-fatal on failure)."""
        try:
            self._client.post(f"{_task_path(task_id)}/tag/{_segment(label_name)}", json={})
        except APIError:
            logger.warning(
                "clickup.tag_add_failed",
                task_id=task_id,
                tag=label_name,
            )

    def remove_label(self, task_id: str, label_name: str) -> None:
        """Remove a tag from a task (non-fatal on failure)."""
        try:
            self._client.delete(f"{_task_path(task_id)}/tag/{_segment(label_name)}")
        except APIError:
            logger.warning(
                "clickup.tag_remove_failed",
                task_id=task_id,
                tag=label_name,
            )

    # --- Parent / tracking-task detection ---

    def find_parent_issue(self, task_id: str, label: str | None = None) -> str | None:
        """Find the open tracking task whose checklist lists exactly *task_id*.

        Scans every page of the configured List (constrained to the ``label``
        tag when given) with the shared checklist parser, so ``- [ ]
        clickup:abc1234`` and legacy ``- [ ] #abc1234`` items match while a
        longer or differently-cased ID never does. Checked and unchecked items
        both count, and the task itself is excluded. API failures propagate:
        an incomplete scan is never reported as "no parent".
        """
        page = 0
        while True:
            params: dict[str, Any] = {
                "page": str(page),
                "subtasks": "false",
                "include_closed": "false",
                "include_markdown_description": "true",
                "list_ids[]": self._list_id,
            }
            if label:
                params["tags[]"] = label
            data = self._client.get(f"/api/v2/team/{self._team_id}/task", params=params)
            raw_tasks: list[dict[str, Any]] = data.get("tasks", [])
            for raw in raw_tasks:
                candidate = _parse_clickup_task(raw)
                if candidate.id == task_id or candidate.state != TaskState.OPEN:
                    continue
                children = parse_tracking_child_ids(
                    candidate.body, include_checked=True, provider=ProviderID.CLICKUP
                )
                if task_id in children:
                    return candidate.id
            if len(raw_tasks) < self._PAGE_SIZE:
                return None
            page += 1

    # --- Project board operations ---

    def move_to_in_progress(self, task_id: str) -> bool:
        """Move a task to 'in progress' status."""
        try:
            self._client.put(
                _task_path(task_id),
                json={"status": "in progress"},
            )
            logger.info("clickup.moved_to_in_progress", task_id=task_id)
            return True
        except APIError:
            return False

    # --- Internal helpers ---

    def _read_task_data(self, task_id: str, children: bool = False) -> dict[str, Any]:
        """Retain raw canonical status and home List metadata for close verification."""
        params = {"include_markdown_description": "true"}
        if children:
            params["include_subtasks"] = "true"
        return self._client.get(_task_path(task_id), params=params)

    def _resolve_space_id(self) -> str:
        """Lazily resolve the space ID from the configured list."""
        if self._space_id:
            return self._space_id

        # Check settings first
        space_id = self._config.settings.get("space_id")
        if space_id:
            self._space_id = space_id
            return space_id

        # Derive from list metadata
        data = self._client.get(f"/api/v2/list/{self._list_id}")
        space = data.get("space", {})
        resolved_id = space.get("id", "")
        if not resolved_id:
            raise ValueError(
                f"Could not resolve space_id from list {self._list_id}. "
                "Set 'space_id' in provider.settings."
            )
        self._space_id = str(resolved_id)
        return self._space_id
