"""Bounded, read-only provider observations. Never retain task or review bodies."""

from __future__ import annotations

import json
import re
import subprocess
import time
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime
from typing import Any, Literal

from wade.models.config import ProviderID
from wade.models.continuity import PullRequestKey, TaskKey
from wade.models.daily import Feed, PullFact, ReviewFact, TaskFact
from wade.models.task import Task, TaskState, parse_dependency_refs
from wade.providers.checks import attempts
from wade.providers.published import signals
from wade.utils.process import CommandError, run

# One repository read, plus membership only when a team was requested.
# Surface truncation rather than presenting partial review history as complete.
_PULL_FIELDS = """fragment DailyPull on PullRequest {
        id number title url headRefName headRefOid baseRefName baseRefOid state isDraft
        createdAt updatedAt mergedAt closedAt mergeStateStatus changedFiles additions deletions
        viewerDidAuthor author { login } headRepository { nameWithOwner }
        closingIssuesReferences(first:5) {
          pageInfo{hasNextPage} nodes {number repository{nameWithOwner}}
        }
        reviewDecision
        reviewRequests(first:10) {
          pageInfo{hasNextPage} nodes{requestedReviewer {... on User {login} ... on Team {id}}}
        }
        comments(last:15) {
          pageInfo{hasPreviousPage} nodes{body createdAt updatedAt author { __typename login }}
        }
        reviews(last:15) {
          pageInfo{hasPreviousPage}
          nodes {
            state url body viewerDidAuthor submittedAt author{__typename login}
            commit {oid} onBehalfOf(first:10){nodes{combinedSlug}}
            comments(first:10){ pageInfo{hasNextPage} nodes{replyTo{id}} }
          }
        }
        reviewThreads(first:30) {pageInfo{hasNextPage} nodes {isResolved isOutdated}}
        changes: commits(last:50) {pageInfo{hasPreviousPage} nodes{commit{oid committedDate}}}
        commits(last:1) {nodes{commit { oid statusCheckRollup{state} }}}
}"""

_GITHUB = """query($owner:String!, $name:String!) {
  viewer { login }
  repository(owner:$owner, name:$name) {
    nameWithOwner
    defaultBranchRef { name }
    # An open PR can be quieter than the last 25 that ended.
    open: pullRequests(
      first:25, states:[OPEN], orderBy:{field:UPDATED_AT, direction:DESC}
    ) { pageInfo{hasNextPage} nodes {
      ...DailyPull files(first:100) {pageInfo{hasNextPage} nodes{path}}
      runs: commits(last:1) {nodes{commit{oid statusCheckRollup{contexts(last:100) {nodes{
        ... on CheckRun {databaseId conclusion} ... on StatusContext {context state createdAt}
      }}}}}}
    } }
    ended: pullRequests(
      first:25, states:[CLOSED, MERGED], orderBy:{field:UPDATED_AT, direction:DESC}
    ) { pageInfo{hasNextPage} nodes { ...DailyPull } }
    issues(first:25, states:[OPEN], orderBy:{field:UPDATED_AT, direction:DESC}) {
      pageInfo{hasNextPage}
      nodes {
        number title url state body
        assignees(first:15) { nodes{login} }
        milestone{dueOn}
        labels(first:20) {pageInfo{hasNextPage} nodes{name}}
        blockedBy(first:10) {pageInfo{hasNextPage} nodes{number state repository{nameWithOwner}}}
      }
    }
    # Requested PR
  }
}
"""


def remaining(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("Daily refresh deadline reached.")
    return left


def _before(value: object, since: datetime | None) -> bool:
    return bool(since and isinstance(value, str) and datetime.fromisoformat(value) < since)


def _nodes(
    raw: dict[str, Any],
    field: str,
    gaps: set[str],
    *,
    enough: Callable[[dict[str, Any]], bool] | None = None,
) -> list[dict[str, Any]]:
    """`enough` reads the oldest entry of a list that ends with the newest one."""
    connection = raw.get(field)
    label = {
        "open": "pull requests",
        "ended": "pull requests",
        "reviewThreads": "review threads",
        "closingIssuesReferences": "issue links",
        "changes": "PR commits",
        "reviewRequests": "review requests",
        "blockedBy": "prerequisites",
    }.get(field, field)
    if not isinstance(connection, dict) or not isinstance(connection.get("nodes"), list):
        gaps.add(f"{label} unavailable")
        return []
    rows = [value for value in connection["nodes"] if isinstance(value, dict)]
    if any(connection.get("pageInfo", {}).values()) and not (enough and rows and enough(rows[0])):
        gaps.add(f"partial {label}")
    return rows


def estimate_minutes(labels: Iterable[str], milliseconds: object = None) -> int | None:
    """Prefer ClickUp's native duration. Conflicting explicit labels supply no estimate."""
    if type(milliseconds) is int and milliseconds > 0:
        return (milliseconds + 59_999) // 60_000
    values = set()
    for label in labels:
        match = re.fullmatch(r"estimate:\s*([1-9][0-9]{0,4})([mh])", label.strip(), re.IGNORECASE)
        if match:
            values.add(int(match[1]) * (60 if match[2].lower() == "h" else 1))
    return values.pop() if len(values) == 1 else None


def _github_issue(repository: str, row: dict[str, Any], viewer: str, gaps: set[str]) -> TaskFact:
    host = repository.split("/")[0]
    labels = {str(item["name"]).casefold() for item in _nodes(row, "labels", gaps)}
    dependencies = _nodes(row, "blockedBy", gaps)
    blocked: bool | None = "blocked" in labels or any(
        item.get("state") == "OPEN" for item in dependencies
    )
    connection = row.get("blockedBy") or {}
    if not blocked and (
        connection.get("nodes") is None or (connection.get("pageInfo") or {}).get("hasNextPage")
    ):
        blocked = None
    # Body links are separate from GitHub's native dependency graph. Never
    # override an active or unknown native block after resolving a text link.
    refs = parse_dependency_refs(row.get("body") or "")["depends_on"] if blocked is False else []
    due = (row.get("milestone") or {}).get("dueOn")
    return TaskFact(
        key=TaskKey(provider=ProviderID.GITHUB, scope=repository, task_id=str(row["number"])),
        title=row["title"],
        status=row["state"].lower(),
        closed=row["state"] == "CLOSED",
        observed_at=datetime.now(UTC),
        url=row["url"],
        assigned=any(a["login"] == viewer for a in _nodes(row, "assignees", gaps)),
        blocked=None if refs else blocked,
        prerequisites=tuple(refs),
        cleared=tuple(
            TaskKey(
                provider=ProviderID.GITHUB,
                scope=f"{host}/{item['repository']['nameWithOwner']}".lower(),
                task_id=str(item["number"]),
            )
            for item in dependencies
            if item.get("state") == "CLOSED" and item.get("repository")
        ),
        due=date.fromisoformat(due[:10]) if due else None,
        estimate_minutes=None
        if ((row.get("labels") or {}).get("pageInfo") or {}).get("hasNextPage")
        else estimate_minutes(labels),
        priority=1 if labels & {"urgent", "priority:high", "p0", "p1"} else None,
    )


def _memberships(repository: str, viewer: str, deadline: float, gaps: set[str]) -> set[str]:
    """Intersect opaque team IDs in memory. A denied organization read loses no direct requests."""
    host, owner, _ = repository.split("/")
    query = """query($owner:String!, $login:String!) {
      viewer {login}
      organization(login:$owner) {
        login teams(first:100, userLogins:[$login]) {nodes{id} pageInfo{hasNextPage}}
      }
    }"""
    try:
        response = run(
            [
                "gh",
                "api",
                "graphql",
                "--hostname",
                host,
                "-f",
                "query=" + query,
                "-f",
                "owner=" + owner,
                "-f",
                "login=" + viewer,
            ],
            timeout=remaining(deadline),
            check=False,
        )
        result = json.loads(response.stdout)
        data = result["data"]
        org = data["organization"]
        if (
            response.returncode
            or result.get("errors")
            or data["viewer"]["login"] != viewer
            or org["login"].lower() != owner
        ):
            raise ValueError
        teams = org["teams"]
        if teams["pageInfo"]["hasNextPage"]:
            gaps.add("team membership")
        return {node["id"] for node in teams["nodes"] if node["id"]}
    except (
        CommandError,
        subprocess.TimeoutExpired,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
    ):
        gaps.add("team membership")
        return set()


def _pull(
    repository: str,
    row: dict[str, Any],
    viewer: str,
    noticed: set[str],
    since: datetime | None = None,
    teams: set[str] | None = None,
) -> PullFact:
    host = repository.split("/")[0]
    reviews = []
    gaps: set[str] = set()
    # An older review or bot comment can still decide what an open PR of the viewer waits for.
    mine = row["viewerDidAuthor"] and row["state"] == "OPEN"
    submitted = _nodes(
        row, "reviews", gaps, enough=lambda r: not mine and _before(r.get("submittedAt"), since)
    )
    last_review: tuple[datetime, str | None] | None = None
    for item in submitted:
        if not item.get("submittedAt") or item.get("state") == "PENDING":
            continue
        if item["state"] == "COMMENTED" and not (item.get("body") or "").strip():
            # GitHub also records a review when someone only replies in a thread.
            # A summary or an original inline comment is positive evidence.
            unread: set[str] = set()
            comments = _nodes(item, "comments", unread)
            if not any("replyTo" in c and c["replyTo"] is None for c in comments):
                if not _before(item["submittedAt"], since):
                    gaps |= unread
                continue
        author = item.get("author") or {}
        reviews.append(
            ReviewFact(
                submitted_at=item["submittedAt"],
                url=item["url"],
                state=item["state"],
                by_viewer=item["viewerDidAuthor"],
                automated=author.get("__typename") == "Bot"
                or str(author.get("login", "")).endswith("[bot]"),
            )
        )
        review = reviews[-1]
        if (
            review.by_viewer
            and not review.automated
            and (not last_review or review.submitted_at >= last_review[0])
        ):
            oid = (item.get("commit") or {}).get("oid") if review.state != "DISMISSED" else None
            last_review = (review.submitted_at, oid)
    commits = _nodes(row, "commits", gaps)
    commit = commits[-1]["commit"] if commits else {}
    checks = (
        (commit.get("statusCheckRollup") or {}).get("state")
        if commit.get("oid") == row["headRefOid"]
        else None
    )
    last = ((row.get("runs") or {}).get("nodes") or [{}])[-1].get("commit") or {}
    runs = (last.get("statusCheckRollup") or {}).get("contexts") or {}
    refs = tuple(
        TaskKey(
            provider=ProviderID.GITHUB,
            scope=f"{host}/{ref['repository']['nameWithOwner']}".lower(),
            task_id=str(ref["number"]),
        )
        for ref in _nodes(row, "closingIssuesReferences", gaps)
    )
    head_repo = (row.get("headRepository") or {}).get("nameWithOwner")
    # Only the author is told about open threads.
    unread_threads: set[str] = set()
    threads = _nodes(row, "reviewThreads", unread_threads)
    unresolved = sum(not t["isResolved"] and not t["isOutdated"] for t in threads)
    if mine:
        gaps |= unread_threads
    state: Literal["draft", "ready", "closed", "merged"]
    if row["state"] == "MERGED":
        state = "merged"
    elif row["state"] == "CLOSED":
        state = "closed"
    elif row["state"] == "OPEN":
        state = "draft" if row["isDraft"] else "ready"
    else:
        raise ValueError("Unrecognized pull request state.")
    requests = _nodes(row, "reviewRequests", gaps)
    comments = _nodes(
        row, "comments", gaps, enough=lambda c: not mine and _before(c.get("createdAt"), since)
    )
    changes = _nodes(
        row, "changes", gaps, enough=lambda c: _before(c["commit"].get("committedDate"), since)
    )
    # Part of the list says nothing about the rest, and nobody has to hear about that.
    partial: set[str] = set()
    files = _nodes(row, "files", partial)
    if state in ("draft", "ready") or not _before(row.get("updatedAt"), since):
        # Nothing from this day can be missing in a PR that ended before it.
        noticed |= gaps
    return PullFact(
        key=PullRequestKey(repository=repository, number=row["number"]),
        node_id=row["id"],
        title=row.get("title"),
        url=row["url"],
        branch=row["headRefName"],
        head=row["headRefOid"],
        base=row["baseRefName"],
        base_head=row.get("baseRefOid"),
        head_repository=f"{host}/{head_repo}".lower() if head_repo else None,
        created_at=row["createdAt"],
        merged_at=row.get("mergedAt"),
        closed_at=row.get("closedAt"),
        state=state,
        author=row["viewerDidAuthor"],
        opened_by=(row.get("author") or {}).get("login"),
        requested=any((r.get("requestedReviewer") or {}).get("login") == viewer for r in requests),
        team_requested=bool(
            not mine
            and teams
            and any((r.get("requestedReviewer") or {}).get("id") in teams for r in requests)
        ),
        follow_up=bool(
            not mine
            and state == "ready"
            and last_review
            and last_review[1]
            and last_review[1] != row["headRefOid"]
        ),
        checks=checks,
        failed=attempts(runs.get("nodes") or []) if last.get("oid") == row["headRefOid"] else (),
        decision=row.get("reviewDecision"),
        merge_state=row.get("mergeStateStatus"),
        files=row.get("changedFiles"),
        added=row.get("additions"),
        deleted=row.get("deletions"),
        paths=() if partial else tuple(item["path"] for item in files),
        tasks=refs,
        reviews=tuple(reviews),
        signals=signals(submitted, comments),
        commits=tuple(c["commit"]["oid"] for c in changes),
        # None of the first page being open says nothing about the rest.
        open_threads=None if unread_threads and not unresolved else unresolved,
    )


class GitHubAccessError(ValueError):
    """A bounded diagnosis. Never propagate gh stderr or the response body."""


def _github_failure(stderr: str, errors: object = None) -> None:
    types = (
        {e.get("type") for e in errors if isinstance(e, dict)}
        if isinstance(errors, list)
        else set()
    )
    text = stderr.lower()
    if "RATE_LIMITED" in types or "rate limit" in text or "http 429" in text:
        raise GitHubAccessError("rate limit reached")
    if any(part in text for part in ("timed out", "timeout", "deadline exceeded", "http 504")):
        raise TimeoutError
    if "UNAUTHORIZED" in types or any(
        part in text
        for part in ("http 401", "bad credentials", "gh auth login", "authentication required")
    ):
        raise GitHubAccessError("authentication failed. Check gh auth status")
    if "FORBIDDEN" in types or "http 403" in text or "resource not accessible" in text:
        raise GitHubAccessError("access denied. Check repository permissions")
    if any(
        part in text
        for part in (
            "error connecting",
            "connection refused",
            "no such host",
            "network is unreachable",
            "could not resolve host",
            "connection reset",
        )
    ):
        raise GitHubAccessError("connection failed")


class PullNotFoundError(ValueError):
    """The requested PR was unavailable in an otherwise accessible repository."""


def github(
    repository: str,
    deadline: float,
    *,
    requested: int | None = None,
    since: datetime | None = None,
) -> Feed:
    """`since` is where the viewed day starts. Mention only gaps that could change that day."""
    host, owner, name = repository.split("/")
    # A parked PR can fall outside the recent page. Keep both in the same
    # read so that discovery cannot evict the project's normal offline view.
    extra = f"requested: pullRequest(number:{requested:d}) {{ ...DailyPull }}" if requested else ""
    response = run(
        [
            "gh",
            "api",
            "graphql",
            "--hostname",
            host,
            "-f",
            "query=" + _GITHUB.replace("# Requested PR", extra) + _PULL_FIELDS,
            "-f",
            "owner=" + owner,
            "-f",
            "name=" + name,
        ],
        timeout=remaining(deadline),
        check=False,
    )
    try:
        result = json.loads(response.stdout)
    except json.JSONDecodeError:
        _github_failure(response.stderr or "")
        raise ValueError("GitHub returned an incomplete response.") from None
    if response.returncode or result.get("errors"):
        # gh exits nonzero even for one unknown number. Never use a partial
        # page to link work or treat a wider provider failure as a missing PR.
        match result:
            case {
                "data": {"repository": {"requested": None}},
                "errors": [{"type": "NOT_FOUND", "path": ["repository", "requested"]}],
            } if requested:
                raise PullNotFoundError
        _github_failure(response.stderr or "", result.get("errors"))
        raise ValueError("GitHub returned an incomplete response.")
    data = result["data"]
    repo = data["repository"]
    viewer = data["viewer"]["login"]
    if not viewer or repo["nameWithOwner"].lower() != f"{owner}/{name}":
        raise ValueError("Could not verify the repository and viewer.")
    gaps: set[str] = set()
    tasks = tuple(
        _github_issue(repository, row, viewer, gaps) for row in _nodes(repo, "issues", gaps)
    )
    earlier: set[str] = set()
    ended = _nodes(repo, "ended", earlier)
    # The most recent update comes first, so this page can already reach past the viewed day.
    if not (ended and _before(ended[-1].get("updatedAt"), since)):
        gaps |= earlier
    opened = _nodes(repo, "open", gaps)
    has_team = any(
        (request.get("requestedReviewer") or {}).get("id")
        for row in opened
        if not row["viewerDidAuthor"]
        for request in _nodes(row, "reviewRequests", gaps)
    )
    teams = _memberships(repository, viewer, deadline, gaps) if has_team else set()
    pulls = tuple(_pull(repository, row, viewer, gaps, since, teams) for row in (*opened, *ended))
    if requested and repo.get("requested"):
        specific = _pull(repository, repo["requested"], viewer, gaps, since, teams)
        if specific.key.number != requested:
            raise ValueError("GitHub returned a different PR.")
        if not any(p.key == specific.key for p in pulls):
            pulls = (*pulls, specific)
    return Feed(
        observed_at=datetime.now(UTC),
        since=since,
        default_branch=(repo.get("defaultBranchRef") or {}).get("name"),
        tasks=tasks,
        pulls=pulls,
        gaps=tuple(sorted(gaps)),
    )


def closed_issues(repository: str, numbers: Iterable[str], deadline: float) -> dict[str, bool]:
    """Read many issues in one request. An unknown number or a PR stays out of the answer."""
    host, owner, name = repository.split("/")
    wanted = [n for n in dict.fromkeys(numbers) if re.fullmatch(r"[1-9][0-9]{0,8}", n)]
    found: dict[str, bool] = {}
    for start in range(0, len(wanted), 100):
        rows = " ".join(f"i{n}: issue(number:{n}) {{number state}}" for n in wanted[start:][:100])
        response = run(
            [
                *("gh", "api", "graphql", "--hostname", host),
                *("-f", "owner=" + owner, "-f", "name=" + name, "-f"),
                "query=query($owner:String!, $name:String!) "
                f"{{ repository(owner:$owner, name:$name) {{nameWithOwner {rows}}} }}",
            ],
            timeout=remaining(deadline),
            check=False,  # gh fails for one unknown number and still prints the others.
        )
        repo = (json.loads(response.stdout).get("data") or {}).get("repository") or {}
        if repo.get("nameWithOwner", "").lower() != f"{owner}/{name}":
            raise ValueError("Could not verify the repository.")
        for number in wanted[start:][:100]:
            row = repo.get(f"i{number}")
            if row and str(row["number"]) == number:
                found[number] = row["state"] == "CLOSED"
    return found


def blocked_by(ids: list[str], completed: dict[str, bool] | None) -> bool | None:
    """A missing prerequisite is unknown. An observed open one blocks the task."""
    states = completed or {}
    if any(states.get(i) is False for i in ids):
        return True
    return None if any(i not in states for i in ids) else False


def task_fact(task: Task, key: TaskKey, completed: dict[str, bool] | None = None) -> TaskFact:
    """Single verified issue or Markdown task. Keep the body out of personal storage."""
    if task.id != key.task_id:
        raise ValueError("Provider returned another task.")
    deps = parse_dependency_refs(task.body, key.provider.value)["depends_on"]
    return TaskFact(
        key=key,
        title=task.title,
        status=task.state.value,
        closed=task.state == TaskState.CLOSED,
        url=task.url,
        observed_at=datetime.now(UTC),
        estimate_minutes=estimate_minutes(label.name for label in task.labels),
        blocked=task.blocked or blocked_by(deps, completed),
        prerequisites=tuple(deps),
    )
