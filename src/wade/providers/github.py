"""GitHub provider — wraps the gh CLI for issue and label operations.

All GitHub interactions go through the gh CLI binary, which handles
authentication, pagination, rate limits, and token refresh transparently.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import structlog

from wade.models.cockpit_settings import GitHubAccess
from wade.models.config import ProviderConfig
from wade.models.task import (
    CloseReason,
    Label,
    Task,
    TaskState,
    parse_complexity_from_body,
    parse_complexity_from_labels,
    task_date,
)
from wade.providers.base import AbstractTaskProvider, account, assignees
from wade.utils.process import CommandError, run

logger = structlog.get_logger()


def inspect_access(repository: str | None, *, seconds: int = 10) -> GitHubAccess:
    """Probe read access only. Never forward gh diagnostics, credentials or API payloads."""
    parts = (repository or "").split("/")
    if (
        len(parts) != 3
        or parts[0] != "github.com"
        or any(
            part in {".", ".."} or not re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in parts[1:]
        )
    ):
        return GitHubAccess(
            state="origin",
            message="Set a github.com origin to check it here. For Enterprise, use gh auth status.",
        )
    name = "/".join(parts[1:]).lower()
    auth = "Sign in with gh auth login --hostname github.com in your terminal, then retry."
    failure = GitHubAccess(
        state="failed",
        message="Check your connection and gh auth status, then retry.",
    )
    try:
        deadline = time.monotonic() + seconds
        command = ["gh", "api", "--hostname", "github.com"]
        user = run([*command, "user", "--jq", ".login"], check=False, timeout=seconds)
        login = user.stdout.strip()
        if user.returncode and (
            user.returncode == 4 or "401" in user.stderr or "gh auth login" in user.stderr
        ):
            return GitHubAccess(state="auth", message=auth)
        if user.returncode or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", login):
            return failure
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(command, seconds)
        repo = run(
            [*command, f"repos/{name}", "--jq", ".full_name, .has_issues"],
            check=False,
            timeout=remaining,
        )
        if repo.returncode and ("403" in repo.stderr or "404" in repo.stderr):
            return GitHubAccess(
                state="access",
                message=f"Signed in as {login}. Check origin, repository access and SSO.",
            )
        lines = repo.stdout.splitlines()
        if (
            repo.returncode
            or len(lines) != 2
            or lines[0].lower() != name
            or lines[1] not in ("true", "false")
        ):
            return failure
        issues = (
            "Issues are available."
            if lines[1] == "true"
            else "Issues are disabled. Enable them or choose another tracker."
        )
        return GitHubAccess(
            state="ready", message=f"Signed in as {login}. You can read {name}. {issues}"
        )
    except CommandError:
        return GitHubAccess(
            state="missing", message="Install GitHub CLI (gh) from cli.github.com. " + auth
        )
    except subprocess.TimeoutExpired:
        return GitHubAccess(
            state="timeout", message="GitHub took too long to respond. Retry the check."
        )
    except (OSError, UnicodeError):
        return failure


def _extract_number_from_url(url: str) -> str:
    """Extract the issue/PR number from a GitHub URL.

    GitHub URLs end with the number: https://github.com/owner/repo/issues/42
    """
    match = re.search(r"(\d+)\s*$", url)
    if match:
        return match.group(1)
    raise ValueError(f"Could not extract number from URL: {url}")


def _parse_gh_task(raw: dict[str, Any]) -> Task:
    """Convert a gh JSON object to a Task model."""
    labels = []
    for lbl in raw.get("labels", []):
        if isinstance(lbl, dict):
            labels.append(
                Label(
                    name=lbl.get("name", ""),
                    color=lbl.get("color", "ededed"),
                    description=lbl.get("description") or "",
                )
            )

    state_str = raw.get("state", "OPEN").lower()
    state = TaskState.CLOSED if state_str == "closed" else TaskState.OPEN

    body = raw.get("body", "") or ""
    children = raw.get("sub_issues_summary") or {}
    milestone = raw.get("milestone") or {}

    return Task(
        creator=account(raw.get("author") or raw.get("user"), "login"),
        assignees=assignees(raw.get("assignees"), "login"),
        is_parent=bool(children.get("total") or (raw.get("subIssuesSummary") or {}).get("total")),
        is_subtask=bool(raw.get("parent") or raw.get("parent_issue_url")),
        has_open_children=children.get("total", 0) > children.get("completed", 0),
        has_open_blockers=bool((raw.get("issue_dependencies_summary") or {}).get("blocked_by")),
        id=str(raw.get("number", "")),
        title=raw.get("title", ""),
        body=body,
        state=state,
        complexity=parse_complexity_from_labels(labels) or parse_complexity_from_body(body),
        labels=labels,
        url=raw.get("url", ""),
        created_at=raw.get("createdAt"),
        updated_at=raw.get("updatedAt"),
        due=task_date(milestone.get("dueOn") or milestone.get("due_on")),
    )


class GitHubProvider(AbstractTaskProvider):
    """GitHub Issues and labels via the gh CLI."""

    def __init__(
        self, config: ProviderConfig | None = None, *, repository: str | None = None
    ) -> None:
        super().__init__(config)
        self._repo_nwo: str | None = None
        self._repository = repository

    def _issue(self, *args: str) -> list[str]:
        command = ["gh", "issue", *args]
        if self._repository:
            command.extend(["--repo", self._repository])
        return command

    def read_issue(self, repository: str, task_id: str, *, timeout: float = 120) -> Task:
        """Read exactly this issue, even when the caller is in another repository."""
        if not re.fullmatch(r"[1-9][0-9]*", task_id):
            raise ValueError("A GitHub issue ID must be a positive decimal number.")
        host, owner, name = repository.split("/")
        result = run(
            ["gh", "api", "--hostname", host, f"repos/{owner}/{name}/issues/{task_id}"],
            check=False,
            timeout=timeout,
        )
        if result.returncode:
            raise ValueError("Cannot read this GitHub issue. Check the ID and gh authentication.")
        raw = json.loads(result.stdout)
        if "pull_request" in raw:
            raise ValueError(f"#{task_id} is a pull request. Use wade resume --pr {task_id}.")
        url = f"https://{host}/{owner}/{name}/issues/{task_id}"
        if raw.get("html_url", "").lower() != url.lower() or str(raw.get("number")) != task_id:
            raise ValueError("GitHub returned a different issue. Check the repository and ID.")
        raw.update(
            url=raw["html_url"], createdAt=raw.get("created_at"), updatedAt=raw.get("updated_at")
        )
        return _parse_gh_task(raw)

    def close_issue(self, repository: str, task_id: str) -> None:
        """Never infer the target from the caller's working directory or retry a write."""
        if not re.fullmatch(r"[1-9][0-9]*", task_id):
            raise ValueError("A GitHub issue ID must be a positive decimal number.")
        host, owner, name = repository.split("/")
        run(
            [
                "gh",
                "api",
                "--hostname",
                host,
                "--method",
                "PATCH",
                f"repos/{owner}/{name}/issues/{task_id}",
                "-f",
                "state=closed",
                "-f",
                "state_reason=completed",
            ],
            check=True,
            timeout=20,
        )

    def viewer(self) -> str | None:
        if not self._repository:
            return None
        host = self._repository.split("/", 1)[0]
        result = run(
            ["gh", "api", "--hostname", host, "user", "--jq", ".login"], check=True, timeout=10
        )
        login = result.stdout.strip()
        return login.lower() if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", login) else None

    def list_tasks(
        self,
        label: str | None = None,
        state: TaskState | None = TaskState.OPEN,
        limit: int = 50,
        exclude_labels: list[str] | None = None,
        *,
        hierarchy: bool = False,
    ) -> list[Task]:
        """List issues with optional label and state filters. Pass state=None to list all states."""
        cmd = self._issue("list", "--limit", str(limit))

        # Map state: None means "all"
        gh_state = "all" if state is None else state.value
        cmd.extend(["--state", gh_state])

        if label:
            cmd.extend(["--label", label])

        # Build search exclusions
        if exclude_labels:
            search_parts = [f"-label:{lbl}" for lbl in exclude_labels]
            cmd.extend(["--search", " ".join(search_parts)])

        cmd.extend(
            [
                "--json",
                "number,title,state,labels,body,url,createdAt,updatedAt,milestone",
            ]
        )

        if hierarchy:
            cmd[-1] += ",author,assignees"
            # Earlier gh versions and some enterprise hosts lack the optional fields.
            extended = [*cmd[:-1], cmd[-1] + ",parent,subIssuesSummary"]
            result = run(extended, check=False)
            if result.returncode:
                result = run(cmd, check=True, retries=3)
        else:
            result = run(cmd, check=True, retries=3)
        raw_list = json.loads(result.stdout)
        tasks = [_parse_gh_task(item) for item in raw_list]
        if self._repository and any(
            not task.id.isdigit()
            or (task.url or "").lower() != f"https://{self._repository}/issues/{task.id}".lower()
            for task in tasks
        ):
            raise ValueError("GitHub returned issues from an unexpected repository.")
        return tasks

    def find_tasks_by_body_marker(
        self,
        marker: str,
        label: str | None = None,
        state: TaskState | None = TaskState.OPEN,
        *,
        repository: str | None = None,
    ) -> list[Task]:
        """Exhaustively scan matching GitHub issues for one recovery marker."""
        host, nwo = repository.split("/", 1) if repository else ("", self.get_repo_nwo())
        state_value = "all" if state is None else state.value
        query = f"repos/{nwo}/issues?state={state_value}&per_page=100"
        if label:
            query += f"&labels={quote(label, safe='')}"
        result = run(
            ["gh", "api", *(["--hostname", host] if host else []), "--paginate", "--slurp", query],
            check=True,
            retries=3,
        )
        pages = json.loads(result.stdout)
        tasks: list[Task] = []
        for page in pages:
            for raw in page:
                # GitHub's REST issues endpoint includes pull requests. The
                # issue-list command used elsewhere excludes them, so preserve
                # that task-provider contract here too.
                if "pull_request" in raw or marker not in (raw.get("body") or ""):
                    continue
                raw["url"] = raw.get("html_url", raw.get("url", ""))
                raw["createdAt"] = raw.get("created_at")
                raw["updatedAt"] = raw.get("updated_at")
                tasks.append(_parse_gh_task(raw))
        return tasks

    def create_task(
        self,
        title: str,
        body: str,
        labels: list[str] | None = None,
    ) -> Task:
        """Create a GitHub Issue. Returns the created task with ID and URL."""
        cmd = self._issue("create", "--title", title)

        # Write body to temp file to handle multiline content safely
        with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as f:
            f.write(body)
            body_file = f.name

        try:
            cmd.extend(["--body-file", body_file])

            if labels:
                for label in labels:
                    cmd.extend(["--label", label])

            result = run(cmd, check=True)
            url = result.stdout.strip()
            number = _extract_number_from_url(url)
            if (
                self._repository
                and url.lower() != f"https://{self._repository}/issues/{number}".lower()
            ):
                raise ValueError("GitHub returned an unexpected issue. Verify it before retrying.")

            logger.info("github.issue_created", number=number, title=title)

            return Task(
                id=number,
                title=title,
                body=body,
                state=TaskState.OPEN,
                url=url,
                labels=[Label(name=lbl) for lbl in (labels or [])],
            )
        finally:
            Path(body_file).unlink(missing_ok=True)

    def read_task(self, task_id: str) -> Task:
        """Read a single issue by number."""
        if self._repository:
            return self.read_issue(self._repository, task_id)
        result = run(
            [
                "gh",
                "issue",
                "view",
                task_id,
                "--json",
                "number,title,body,state,labels,url,createdAt,updatedAt",
            ],
            check=True,
            retries=3,
        )

        raw = json.loads(result.stdout)
        return _parse_gh_task(raw)

    def read_task_or_none(self, task_id: str) -> Task | None:
        """Read a single issue by number, returning None if not found.

        Returns None only for explicit "not found" conditions (deleted issue).
        Other failures (auth, network, rate-limit) are logged at WARNING and re-raised
        to avoid masking real backend failures.

        Uses check=False to avoid ERROR-level logs for subprocess failures.
        """
        result = run(
            [
                "gh",
                "issue",
                "view",
                task_id,
                "--json",
                "number,title,body,state,labels,url,createdAt,updatedAt",
            ],
            check=False,
        )

        if result.returncode != 0:
            # Check stderr to differentiate "not found" from other failures
            stderr = (result.stderr or "").lower()
            is_not_found = "not found" in stderr or "could not resolve to an issue" in stderr

            if is_not_found:
                logger.debug(
                    "github.read_task_or_none_not_found",
                    task_id=task_id,
                    returncode=result.returncode,
                )
                return None

            # Other failures (auth, network, rate-limit) should not be silent
            logger.warning(
                "github.read_task_or_none_failed",
                task_id=task_id,
                returncode=result.returncode,
                stderr=result.stderr.strip() if result.stderr else "",
            )
            # Re-raise to preserve the error context
            raise RuntimeError(
                f"Failed to read issue {task_id}: {result.stderr or 'unknown error'}"
            )

        try:
            raw = json.loads(result.stdout)
            return _parse_gh_task(raw)
        except (json.JSONDecodeError, ValueError) as e:
            logger.warning(
                "github.read_task_or_none_parse_failed",
                task_id=task_id,
                error=str(e),
            )
            # Successful exit but unparseable output is unexpected — don't mask it
            raise RuntimeError(f"Failed to parse issue {task_id} response: {e}") from e

    def update_task(
        self,
        task_id: str,
        body: str | None = None,
        title: str | None = None,
    ) -> Task:
        """Update an issue's title and/or body."""
        if body is not None:
            with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as f:
                f.write(body)
                body_file = f.name
            try:
                run(
                    self._issue("edit", task_id, "--body-file", body_file),
                    check=True,
                    retries=0 if self._repository else 3,
                )
            finally:
                Path(body_file).unlink(missing_ok=True)

        if title is not None:
            run(
                self._issue("edit", task_id, "--title", title),
                check=True,
                retries=3,
            )

        return self.read_task(task_id)

    def close_task(self, task_id: str, reason: CloseReason | None = None) -> Task:
        """Close an issue, optionally with a reason (e.g. "not planned")."""
        cmd = ["gh", "issue", "close", task_id]
        if reason is not None:
            cmd.extend(["--reason", reason.value])
        run(cmd, check=True, retries=3)
        logger.info("github.issue_closed", number=task_id, reason=reason.value if reason else None)
        return self.read_task(task_id)

    def comment_on_task(self, task_id: str, body: str) -> None:
        """Add a comment to an issue."""
        run(
            self._issue("comment", task_id, "--body", body),
            check=True,
        )

    # --- Label management ---

    def ensure_label(self, label: Label) -> None:
        """Ensure a label exists, creating it if needed.

        1. Probe existence via GitHub API (reliable, unlike gh label list --search)
        2. If not found, create it (handling "already exists" race condition)
        """
        nwo = self.get_repo_nwo()
        encoded_name = quote(label.name, safe="")
        probe = run(
            ["gh", "api", f"repos/{nwo}/labels/{encoded_name}"],
            check=False,
        )
        if probe.returncode == 0:
            return  # Label already exists
        stderr_lower = (probe.stderr or "").lower()
        if "not found" not in stderr_lower and "404" not in stderr_lower:
            logger.warning(
                "github.label_probe_failed",
                name=label.name,
                returncode=probe.returncode,
                stderr=probe.stderr,
            )

        # Create the label
        cmd = [
            "gh",
            "label",
            "create",
            label.name,
            "--color",
            label.color,
        ]
        if label.description:
            cmd.extend(["--description", label.description])

        try:
            run(cmd, check=True, retries=3)
            logger.info("github.label_created", name=label.name)
        except CommandError as e:
            # "already exists" is fine — race condition with concurrent creation
            if "already exists" in e.stderr.lower():
                return
            raise

    def add_label(self, task_id: str, label_name: str) -> None:
        """Add a label to an issue (non-fatal on failure)."""
        try:
            run(
                ["gh", "issue", "edit", task_id, "--add-label", label_name],
                check=True,
                retries=3,
            )
        except CommandError:
            logger.warning(
                "github.label_add_failed",
                task_id=task_id,
                label=label_name,
            )

    def remove_label(self, task_id: str, label_name: str) -> None:
        """Remove a label from an issue (non-fatal on failure)."""
        try:
            run(
                ["gh", "issue", "edit", task_id, "--remove-label", label_name],
                check=True,
                retries=3,
            )
        except CommandError:
            logger.warning(
                "github.label_remove_failed",
                task_id=task_id,
                label=label_name,
            )

    # --- Repository info ---

    def get_repo_nwo(self) -> str:
        """Get the repo name-with-owner via gh repo view."""
        if self._repo_nwo is None:
            result = run(
                ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
                check=True,
                retries=3,
            )
            self._repo_nwo = result.stdout.strip()
        return self._repo_nwo
