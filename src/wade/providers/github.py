"""GitHub provider — wraps the gh CLI for issue, label, and PR operations.

All GitHub interactions go through the gh CLI binary, which handles
authentication, pagination, rate limits, and token refresh transparently.
"""

from __future__ import annotations

import json
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import structlog

from wade.models.config import ProviderConfig
from wade.models.review import (
    BotReaction,
    PendingReviewer,
    PRComment,
    PRReview,
    PRReviewStatus,
    ReviewBotStatus,
    ReviewComment,
    ReviewState,
    ReviewThread,
    detect_coderabbit_review_status,
    filter_actionable_threads,
    filter_unresolved_threads,
    login_is_known_bot,
)
from wade.models.task import (
    CloseReason,
    Label,
    Task,
    TaskState,
    parse_complexity_from_body,
    parse_complexity_from_labels,
    parse_tracking_child_ids,
)
from wade.providers.base import AbstractTaskProvider
from wade.utils.process import CommandError, run

logger = structlog.get_logger()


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

    return Task(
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
    )


class GitHubProvider(AbstractTaskProvider):
    """GitHub Issues + PRs via the gh CLI."""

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

    def list_tasks(
        self,
        label: str | None = None,
        state: TaskState | None = TaskState.OPEN,
        limit: int = 50,
        exclude_labels: list[str] | None = None,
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
                "number,title,state,labels,body,url,createdAt,updatedAt",
            ]
        )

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

    # --- PR review operations ---

    def get_pr_review_threads(
        self,
        pr_number: int,
    ) -> list[ReviewThread]:
        """Fetch PR review threads via GitHub GraphQL API with pagination."""
        try:
            nwo = self.get_repo_nwo()
        except CommandError:
            logger.warning("github.get_review_threads_nwo_failed")
            return []

        owner, repo = nwo.split("/", 1)
        threads: list[ReviewThread] = []
        cursor: str | None = None

        while True:
            try:
                page_threads, has_next, cursor = self._fetch_review_threads_page(
                    owner, repo, pr_number, cursor
                )
            except (CommandError, json.JSONDecodeError) as e:
                logger.warning("github.review_threads_fetch_failed", error=str(e))
                break
            threads.extend(page_threads)
            if not has_next or not cursor:
                break

        return threads

    def _parse_thread_nodes(self, nodes: list[dict[str, Any]]) -> list[ReviewThread]:
        """Parse GraphQL reviewThread nodes into ReviewThread models."""
        threads: list[ReviewThread] = []
        for node in nodes:
            comments: list[ReviewComment] = []
            for cnode in node.get("comments", {}).get("nodes", []):
                comments.append(
                    ReviewComment(
                        author=cnode.get("author", {}).get("login", "")
                        if cnode.get("author")
                        else "",
                        body=cnode.get("body", ""),
                        path=cnode.get("path"),
                        line=cnode.get("line"),
                        created_at=cnode.get("createdAt"),
                        url=cnode.get("url"),
                    )
                )
            threads.append(
                ReviewThread(
                    id=node.get("id", ""),
                    is_resolved=node.get("isResolved", False),
                    is_outdated=node.get("isOutdated", False),
                    comments=comments,
                )
            )
        return threads

    def _fetch_review_threads_page(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        cursor: str | None = None,
    ) -> tuple[list[ReviewThread], bool, str | None]:
        """Fetch one page of review threads. Returns (threads, has_next, end_cursor)."""
        query = """
query($owner: String!, $repo: String!, $pr: Int!, $after: String) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $pr) {
      reviewThreads(first: 100, after: $after) {
        pageInfo {
          hasNextPage
          endCursor
        }
        nodes {
          id
          isResolved
          isOutdated
          comments(first: 50) {
            nodes {
              body
              path
              line
              author { login }
              createdAt
              url
            }
          }
        }
      }
    }
  }
}"""

        cmd = [
            "gh",
            "api",
            "graphql",
            "-f",
            f"owner={owner}",
            "-f",
            f"repo={repo}",
            "-F",
            f"pr={pr_number}",
            "-f",
            f"query={query}",
        ]
        if cursor:
            cmd.extend(["-f", f"after={cursor}"])

        result = run(cmd, check=True, retries=3)
        data = json.loads(result.stdout)

        pr_data = data.get("data", {}).get("repository", {}).get("pullRequest") or {}
        threads_data = pr_data.get("reviewThreads", {})
        page_info = threads_data.get("pageInfo", {})
        nodes = threads_data.get("nodes", [])

        threads = self._parse_thread_nodes(nodes)

        return (
            threads,
            page_info.get("hasNextPage", False),
            page_info.get("endCursor"),
        )

    def resolve_review_thread(self, thread_id: str) -> bool:
        """Mark a PR review thread as resolved via GitHub GraphQL mutation."""
        query = """
mutation($threadId: ID!) {
  resolveReviewThread(input: {threadId: $threadId}) {
    thread {
      isResolved
    }
  }
}"""
        try:
            result = run(
                [
                    "gh",
                    "api",
                    "graphql",
                    "-f",
                    f"threadId={thread_id}",
                    "-f",
                    f"query={query}",
                ],
                check=True,
                retries=3,
            )
            data = json.loads(result.stdout)
            thread_data = data.get("data", {}).get("resolveReviewThread", {}).get("thread", {})
            return bool(thread_data.get("isResolved", False))
        except (CommandError, json.JSONDecodeError) as e:
            logger.warning(
                "github.resolve_review_thread_failed",
                thread_id=thread_id,
                error=str(e),
            )
            return False

    def get_pr_issue_comments(
        self,
        pr_number: int,
    ) -> list[PRComment]:
        """Fetch PR-level issue comments via the gh API."""
        try:
            nwo = self.get_repo_nwo()
        except CommandError:
            logger.warning("github.get_pr_issue_comments_nwo_failed")
            return []

        try:
            result = run(
                [
                    "gh",
                    "api",
                    f"repos/{nwo}/issues/{pr_number}/comments",
                    "--jq",
                    "[.[] | {login: .user.login, body: .body, updated_at: .updated_at}]",
                ],
                check=True,
                retries=3,
            )
            raw: list[dict[str, Any]] = json.loads(result.stdout)
            # ``updated_at`` (not ``created_at``): bots edit their summary comment
            # in place, so the edit time is the freshest "the bot touched the PR"
            # signal for commit-staleness detection. Pydantic parses the ISO-8601
            # string into a datetime; a missing/None value leaves it unset.
            return [
                PRComment(
                    login=c.get("login", ""),
                    body=c.get("body", ""),
                    updated_at=c.get("updated_at"),
                )
                for c in raw
            ]
        except (CommandError, json.JSONDecodeError) as e:
            logger.warning(
                "github.get_pr_issue_comments_failed",
                pr_number=pr_number,
                error=str(e),
            )
            return []

    def get_pr_review_status(
        self,
        pr_number: int,
    ) -> PRReviewStatus:
        """Fetch comprehensive PR review status via a combined GraphQL query.

        Fetches review threads (paginated), PR-level reviews (last 100), and
        pending review requests (first 50) in a single initial call. Subsequent
        pages only fetch additional review threads.

        Reviews and review requests use fixed limits (not paginated) because
        we deduplicate by author (keeping the latest review), so only truly
        extreme edge cases (100+ review submissions) could miss data.
        """
        try:
            nwo = self.get_repo_nwo()
        except CommandError:
            logger.warning("github.get_review_status_nwo_failed")
            return PRReviewStatus(fetch_failed=True)

        owner, repo = nwo.split("/", 1)

        # First page: combined query with reviews + reviewRequests + latest commit
        threads: list[ReviewThread] = []
        reviews: list[PRReview] = []
        pending_reviewers: list[PendingReviewer] = []
        latest_commit_pushed_at: datetime | None = None
        bot_reactions: list[BotReaction] = []
        fetch_failed = False

        try:
            (
                page_threads,
                has_next,
                cursor,
                page_reviews,
                page_pending,
                latest_commit_pushed_at,
                bot_reactions,
            ) = self._fetch_review_status_page(owner, repo, pr_number, cursor=None)
            threads.extend(page_threads)
            reviews.extend(page_reviews)
            pending_reviewers.extend(page_pending)

            # Subsequent pages: only threads (reviews/requests don't paginate here)
            while has_next and cursor:
                page_threads, has_next, cursor = self._fetch_review_threads_page(
                    owner, repo, pr_number, cursor
                )
                threads.extend(page_threads)
        except (CommandError, json.JSONDecodeError) as e:
            logger.warning("github.review_status_fetch_failed", error=str(e))
            fetch_failed = True

        # Detect bot status from issue comments. ``bot_status_ts`` is the matched
        # CodeRabbit summary comment's ``updated_at`` — it lets commit-staleness
        # detection see "CodeRabbit found nothing and only touched its summary",
        # a case with no thread or review timestamp to lean on.
        bot_status: ReviewBotStatus | None = None
        bot_status_ts: datetime | None = None
        try:
            comments = self.get_pr_issue_comments(pr_number)
            bot_status, bot_status_ts = detect_coderabbit_review_status(comments)
        except Exception:
            logger.debug("github.review_status_bot_check_failed", exc_info=True)

        # Generic PR-level bot reviews: any pending bot review (e.g. Codex,
        # Copilot) takes precedence over a COMPLETED marker from a *different*
        # bot (e.g. CodeRabbit) — the PR isn't done until every bot clears, not
        # just the one that happens to post a summary comment. IN_PROGRESS and
        # PAUSED are left alone: IN_PROGRESS is already the most blocking state,
        # and PAUSED is a CodeRabbit-specific signal this generic check
        # shouldn't override.
        if any(r.is_bot and r.state == ReviewState.PENDING for r in reviews) and bot_status in (
            None,
            ReviewBotStatus.COMPLETED,
        ):
            bot_status = ReviewBotStatus.IN_PROGRESS

        return PRReviewStatus(
            actionable_threads=filter_actionable_threads(threads),
            all_unresolved_threads=filter_unresolved_threads(threads),
            reviews=reviews,
            pending_reviewers=pending_reviewers,
            bot_status=bot_status,
            bot_status_ts=bot_status_ts,
            fetch_failed=fetch_failed,
            latest_commit_pushed_at=latest_commit_pushed_at,
            # Raw bot reactions (#448). ``expected_bots`` and the arrival map are
            # populated later by the service layer, which has config + a runtime
            # clock — the provider stays raw-signal focused.
            bot_reactions=bot_reactions,
        )

    def _fetch_review_status_page(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        cursor: str | None = None,
    ) -> tuple[
        list[ReviewThread],
        bool,
        str | None,
        list[PRReview],
        list[PendingReviewer],
        datetime | None,
        list[BotReaction],
    ]:
        """Fetch first page with threads, reviews, review requests, commit, reactions.

        Returns (threads, has_next, end_cursor, reviews, pending_reviewers,
        latest_commit_pushed_at, bot_reactions).
        """
        query = """
query($owner: String!, $repo: String!, $pr: Int!, $after: String) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $pr) {
      reviewThreads(first: 100, after: $after) {
        pageInfo {
          hasNextPage
          endCursor
        }
        nodes {
          id
          isResolved
          isOutdated
          comments(first: 50) {
            nodes {
              body
              path
              line
              author { login }
              createdAt
              url
            }
          }
        }
      }
      reviews(last: 100) {
        nodes {
          author { login __typename }
          state
          body
          submittedAt
        }
      }
      reviewRequests(first: 50) {
        nodes {
          requestedReviewer {
            ... on User { login }
            ... on Team { name }
            ... on Bot { login }
          }
        }
      }
      commits(last: 1) {
        nodes {
          commit {
            committedDate
            pushedDate
          }
        }
      }
      reactions(first: 100) {
        nodes {
          content
          user { login }
        }
      }
    }
  }
}"""

        cmd = [
            "gh",
            "api",
            "graphql",
            "-f",
            f"owner={owner}",
            "-f",
            f"repo={repo}",
            "-F",
            f"pr={pr_number}",
            "-f",
            f"query={query}",
        ]
        if cursor:
            cmd.extend(["-f", f"after={cursor}"])

        result = run(cmd, check=True, retries=3)
        data = json.loads(result.stdout)

        pr_data = data.get("data", {}).get("repository", {}).get("pullRequest") or {}

        # Parse review threads (reuse shared helper)
        threads_data = pr_data.get("reviewThreads", {})
        page_info = threads_data.get("pageInfo", {})
        nodes = threads_data.get("nodes", [])
        threads = self._parse_thread_nodes(nodes)

        # Parse PR-level reviews
        reviews: list[PRReview] = []
        for rnode in pr_data.get("reviews", {}).get("nodes", []):
            author_login = ""
            author_typename = ""
            if rnode.get("author"):
                author_login = rnode["author"].get("login", "")
                author_typename = rnode["author"].get("__typename", "")
            state_str = rnode.get("state", "COMMENTED")
            try:
                state = ReviewState(state_str)
            except ValueError:
                state = ReviewState.COMMENTED
            # Prefer GitHub's native actor type (``__typename == "Bot"``), which
            # classifies chatgpt-codex-connector (Codex), CodeRabbit, Copilot,
            # etc. without an ever-growing login allowlist. Keep the login
            # heuristic as a fallback for providers/paths without ``__typename``.
            normalized = author_login.lower()
            is_bot = (
                author_typename == "Bot"
                or normalized == "bot"
                or normalized.startswith(("bot-", "bot_"))
                or normalized.endswith(("[bot]", "-bot", "_bot"))
            )
            reviews.append(
                PRReview(
                    author=author_login,
                    state=state,
                    body=rnode.get("body", ""),
                    submitted_at=rnode.get("submittedAt"),
                    is_bot=is_bot,
                )
            )

        # Parse pending review requests
        pending: list[PendingReviewer] = []
        for req_node in pr_data.get("reviewRequests", {}).get("nodes", []):
            reviewer = req_node.get("requestedReviewer", {}) or {}
            name = reviewer.get("login") or reviewer.get("name") or ""
            is_team = "name" in reviewer and "login" not in reviewer
            if name:
                pending.append(PendingReviewer(name=name, is_team=is_team))

        # Parse latest commit timestamp. Prefer ``pushedDate`` (when the commit
        # actually reached GitHub) over ``committedDate`` (when it was authored
        # locally, which can predate a bot's review by hours if the commit sat
        # unpushed) — falling back to ``committedDate`` only when GitHub can't
        # report a push date (e.g. commits created via the web UI).
        #
        # Known gap: ``pushedDate`` is a property of the commit object, not of
        # the PR-ref transition. A force-push/fast-forward that reuses a commit
        # already present in the repo (e.g. a rebase) keeps that commit's
        # original push date, which can predate when it became *this* PR's
        # HEAD — a bot signal from before that transition could then look like
        # it covers HEAD. Not handled: doing so needs a real head-ref-change
        # signal (e.g. GraphQL timeline events), which this GraphQL query
        # doesn't fetch.
        latest_commit_pushed_at: datetime | None = None
        commits_nodes = pr_data.get("commits", {}).get("nodes", [])
        if commits_nodes:
            commit_node = commits_nodes[0].get("commit", {})
            date_str = commit_node.get("pushedDate") or commit_node.get("committedDate")
            if date_str:
                try:
                    latest_commit_pushed_at = datetime.fromisoformat(
                        str(date_str).replace("Z", "+00:00")
                    )
                except (ValueError, AttributeError):
                    logger.debug("github.latest_commit_date_parse_failed", raw=date_str)

        # Parse PR-level reactions from bot actors (#448). A known bot's positive
        # reaction (verified real-world: Codex posts a PR-level THUMBS_UP/``+1``)
        # acknowledges it will review — see ``compute_bot_arrivals``. Human
        # reactions are dropped here (only known-bot logins are ever consulted),
        # keeping the stored list tiny. Content is lowercased to the REST-style
        # name (``THUMBS_UP`` -> ``thumbs_up``).
        reactions: list[BotReaction] = []
        for react_node in pr_data.get("reactions", {}).get("nodes", []):
            user = react_node.get("user") or {}
            login = user.get("login", "")
            normalized = login.lower()
            # A reaction's actor is a GraphQL ``User`` (no ``__typename`` bot
            # discriminator like the reviews path has), so classify by login:
            # generic ``[bot]``-style markers, or a verified known-bot substring
            # so a bracket-less bot login (e.g. ``chatgpt-codex-connector``) is
            # still kept. Human reactions are dropped — only bot acks are used.
            looks_like_bot = (
                normalized == "bot"
                or normalized.startswith(("bot-", "bot_"))
                or normalized.endswith(("[bot]", "-bot", "_bot"))
            )
            if not login or not (looks_like_bot or login_is_known_bot(login)):
                continue
            reactions.append(
                BotReaction(login=login, content=str(react_node.get("content", "")).lower())
            )

        # Warn if hard query limits may have been hit (potential truncation)
        if len(reviews) == 100:
            logger.warning(
                "github.reviews_limit_reached",
                pr_number=pr_number,
                limit=100,
                message=(
                    "reviews(last: 100) limit reached — older reviews may be missing;"
                    " manual inspection recommended"
                ),
            )
        if len(pending) == 50:
            logger.warning(
                "github.review_requests_limit_reached",
                pr_number=pr_number,
                limit=50,
                message=(
                    "reviewRequests(first: 50) limit reached — some pending reviewers"
                    " may be missing; manual inspection recommended"
                ),
            )

        return (
            threads,
            page_info.get("hasNextPage", False),
            page_info.get("endCursor"),
            reviews,
            pending,
            latest_commit_pushed_at,
            reactions,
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

    # --- Parent issue detection ---

    def find_parent_issue(self, task_id: str, label: str | None = None) -> str | None:
        """Find parent/tracking issue that references task_id in a checklist.

        Searches open issues for a body containing `- [ ] #<task_id>`.
        Returns the parent issue number or None.
        """
        cmd = ["gh", "issue", "list", "--state", "open", "--limit", "50"]
        if label:
            cmd.extend(["--label", label])
        cmd.extend(["--json", "number,body"])

        try:
            result = run(cmd, check=True, retries=3)
            issues = json.loads(result.stdout)
        except (CommandError, json.JSONDecodeError):
            return None

        # Primary path: use the shared checklist parser so parent detection stays
        # aligned with tracking/batch flows (indented items, backticked refs, etc.).
        legacy_no_hash_pattern = re.compile(
            rf"^[ \t]*-\s*\[\s*\]\s*{re.escape(task_id)}(?:\.\s| |$)",
            re.MULTILINE,
        )

        for issue in issues:
            body = issue.get("body", "") or ""
            if task_id in parse_tracking_child_ids(body):
                return str(issue["number"])
            if legacy_no_hash_pattern.search(body):
                return str(issue["number"])

        return None

    # --- Project board operations ---

    @staticmethod
    def _project_scope_missing(stderr: str) -> bool:
        """Whether a gh Projects v2 error in *stderr* signals a missing OAuth scope.

        Board moves need the ``project`` scope. gh surfaces its absence two ways
        depending on the call: the GraphQL API's ``INSUFFICIENT_SCOPES`` error
        type, and the CLI's human-readable "required scopes ... 'read:project'"
        message on the read query. Match either so the actionable hint fires on
        whichever call fails first.
        """
        return (
            "INSUFFICIENT_SCOPES" in stderr
            or "read:project" in stderr
            or "required scopes" in stderr
        )

    def move_to_in_progress(self, task_id: str) -> bool:
        """Move an issue to 'In Progress' on GitHub Projects v2.

        Uses GraphQL to find the project item and update its status field.
        Returns True if successful, False otherwise (non-fatal).
        """
        try:
            nwo = self.get_repo_nwo()
        except CommandError:
            return False

        owner, repo = nwo.split("/", 1)

        # GraphQL query to find project item and status field options
        query = """
query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    issue(number: $number) {
      projectItems(first: 10) {
        nodes {
          id
          project {
            id
            field(name: "Status") {
              ... on ProjectV2SingleSelectField {
                id
                options { id name }
              }
            }
          }
        }
      }
    }
  }
}"""

        try:
            result = run(
                [
                    "gh",
                    "api",
                    "graphql",
                    "-f",
                    f"owner={owner}",
                    "-f",
                    f"repo={repo}",
                    "-F",
                    f"number={task_id}",
                    "-f",
                    f"query={query}",
                ],
                check=True,
            )

            data = json.loads(result.stdout)
            items = (
                data.get("data", {})
                .get("repository", {})
                .get("issue", {})
                .get("projectItems", {})
                .get("nodes", [])
            )
        except CommandError as e:
            # Board move is best-effort, but surface the actionable scope hint at a
            # VISIBLE level: the CLI logs at ERROR by default (logging/setup.py), so a
            # logger.warning would be swallowed. This read query fails before the
            # mutation path that also checks scope, so it's the only place the user
            # would otherwise see just a raw gh error. Don't retry (a permission
            # failure is not transient; providers must not import the UI console).
            if self._project_scope_missing(e.stderr):
                logger.error(
                    "github.project_scope_missing",
                    hint="Run: gh auth refresh -s project",
                )
            return False
        except json.JSONDecodeError:
            return False

        # Find "In Progress" option across all linked projects
        for item in items:
            project_id = item.get("project", {}).get("id")
            item_id = item.get("id")
            field = item.get("project", {}).get("field") or {}
            field_id = field.get("id")
            options = field.get("options", [])

            if not all([project_id, item_id, field_id]):
                continue

            # Find the "In Progress" option (case-insensitive)
            option_id = None
            for opt in options:
                if re.search(r"in.progress", opt.get("name", ""), re.IGNORECASE):
                    option_id = opt["id"]
                    break

            if not option_id:
                continue

            # Mutation to update status
            mutation = """
mutation($project_id: ID!, $item_id: ID!, $field_id: ID!, $option_id: String!) {
  updateProjectV2ItemFieldValue(
    input: {
      projectId: $project_id
      itemId: $item_id
      fieldId: $field_id
      value: { singleSelectOptionId: $option_id }
    }
  ) { projectV2Item { id } }
}"""

            try:
                run(
                    [
                        "gh",
                        "api",
                        "graphql",
                        "-f",
                        f"project_id={project_id}",
                        "-f",
                        f"item_id={item_id}",
                        "-f",
                        f"field_id={field_id}",
                        "-f",
                        f"option_id={option_id}",
                        "-f",
                        f"query={mutation}",
                    ],
                    check=True,
                )
                logger.info(
                    "github.moved_to_in_progress",
                    task_id=task_id,
                )
                return True
            except CommandError as e:
                # A read-capable token may still lack *write* project scope, so the
                # mutation can fail on scope even when the query succeeded. Emit at
                # ERROR so the hint is visible at the default log level.
                if self._project_scope_missing(e.stderr):
                    logger.error(
                        "github.project_scope_missing",
                        hint="Run: gh auth refresh -s project",
                    )
                return False

        return False
