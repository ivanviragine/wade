"""Repository-qualified GitHub delivery. Mutations never retry on transport errors."""

from __future__ import annotations

import hashlib
import json
import subprocess
from typing import Any

from pydantic import ValidationError

from wade.models.continuity import PullRequestKey
from wade.models.run import FeedbackItem, Pull
from wade.utils.process import CommandError, run

_FIELDS = """
id number url state body isDraft viewerDidAuthor baseRefName baseRefOid headRefName headRefOid
headRepository { nameWithOwner }
mergedAt mergeCommit { oid }
closingIssuesReferences(first:50) {
  pageInfo { hasNextPage }
  nodes { number repository { nameWithOwner } }
}
"""


def _request(repository: str, query: str, **variables: object) -> dict[str, Any]:
    host = repository.split("/")[0]
    try:
        response = run(
            ["gh", "api", "--hostname", host, "graphql", "--input", "-"],
            input_text=json.dumps({"query": query, "variables": variables}),
            timeout=45,
        )
        result = json.loads(response.stdout)
        if (
            not isinstance(result, dict)
            or result.get("errors")
            or not isinstance(result.get("data"), dict)
        ):
            raise ValueError("Incomplete GitHub response. Refresh the PR.")
        return dict(result["data"])
    except (CommandError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        raise ValueError(
            f"Cannot confirm the GitHub result for {repository}. Check access and retry."
        ) from exc


def _repo(repository: str, selection: str, *, branch: str | None = None) -> dict[str, Any]:
    _, owner, name = repository.split("/")
    variable = ", $head:String!" if branch is not None else ""
    result = _request(
        repository,
        "query($owner:String!, $name:String!"
        + variable
        + ") { repository(owner:$owner, name:$name) { "
        "nameWithOwner " + selection + " } }",
        owner=owner,
        name=name,
        **({"head": branch} if branch is not None else {}),
    )
    repo = result.get("repository")
    if (
        not isinstance(repo, dict)
        or str(repo.get("nameWithOwner")).lower() != f"{owner}/{name}".lower()
    ):
        raise ValueError("Could not verify the GitHub repository.")
    return repo


def issue_repository(repository: str) -> str:
    """Issue creation alone does not require branch push access."""
    repo = _repo(repository, "id hasIssuesEnabled")
    if repo.get("hasIssuesEnabled") is not True or not repo.get("id"):
        raise ValueError("Check issue access for the selected GitHub repository.")
    return str(repo["id"])


def identity(repository: str) -> str:
    result = _repo(repository, "id")
    if not result.get("id"):
        raise ValueError(f"Could not identify {repository}.")
    return str(result["id"])


def access(repository: str) -> str:
    repo = _repo(repository, "id viewerPermission")
    if repo.get("viewerPermission") not in ("ADMIN", "MAINTAIN", "WRITE") or not repo.get("id"):
        raise ValueError(f"Write access to {repository} is required to deliver this PR.")
    return str(repo["id"])


def _pull(repository: str, item: dict[str, Any]) -> Pull:
    try:
        key = PullRequestKey(repository=repository, number=item["number"])
        if str(item["url"]).lower() != f"https://{repository}/pull/{key.number}".lower():
            raise ValueError("GitHub returned a different PR.")
        if item["headRepository"]["nameWithOwner"].lower() != repository.split("/", 1)[1].lower():
            raise ValueError("This PR uses a fork. Select the repository's own delivery branch.")
        closing = item["closingIssuesReferences"]
        if closing["pageInfo"]["hasNextPage"] is not False:
            raise ValueError("Too many issue links to verify automatic closure.")
        refs = tuple(
            f"{row['repository']['nameWithOwner'].lower()}#{row['number']}"
            for row in closing["nodes"]
        )
        if not isinstance(item["isDraft"], bool) or not item["headRefOid"]:
            raise ValueError("Could not verify the PR head or draft state.")
        return Pull(
            key=key,
            external=item.get("viewerDidAuthor") is False,
            node_id=item["id"],
            url=item["url"],
            state=item["state"],
            body=item["body"],
            draft=item["isDraft"],
            branch=item["headRefName"],
            head=item["headRefOid"],
            base=item["baseRefName"],
            base_head=item.get("baseRefOid"),
            closing=refs,
            merged_at=item["mergedAt"],
            merge_commit=(item["mergeCommit"] or {}).get("oid"),
        )
    except (KeyError, TypeError, AttributeError, ValidationError) as exc:
        raise ValueError("GitHub returned an incomplete PR. Refresh before continuing.") from exc


def read(key: PullRequestKey) -> Pull:
    repo = _repo(key.repository, f"pullRequest(number:{key.number}) {{ {_FIELDS} }}")
    pull = _pull(key.repository, repo.get("pullRequest") or {})
    if pull.key != key:
        raise ValueError("GitHub returned a different PR.")
    return pull


def open_for_branch(repository: str, branch: str) -> tuple[Pull, ...]:
    repo = _repo(
        repository,
        "pullRequests(first:25,states:[OPEN],headRefName:$head)"
        "{pageInfo{hasNextPage} nodes{" + _FIELDS + "}}",
        branch=branch,
    )
    result = repo.get("pullRequests") or {}
    if not isinstance(result, dict) or not isinstance(result.get("nodes"), list):
        raise ValueError("Cannot check the open PRs for this branch.")
    matches = []
    for item in result["nodes"]:
        source = item.get("headRepository") if isinstance(item, dict) else None
        if not isinstance(source, dict) or not source.get("nameWithOwner"):
            raise ValueError("Cannot establish which repository owns an open PR.")
        if str(source["nameWithOwner"]).lower() == repository.split("/", 1)[1].lower():
            matches.append(item)
    if (result.get("pageInfo") or {}).get("hasNextPage") is not False:
        raise ValueError(f"Cannot list all open PRs for {branch}. Check the branch on GitHub.")
    pulls = tuple(_pull(repository, item) for item in matches)
    if any(pr.branch != branch or pr.state != "OPEN" for pr in pulls):
        raise ValueError("GitHub returned a different head branch or PR state.")
    return pulls


def find(repository: str, branch: str) -> Pull | None:
    matches = open_for_branch(repository, branch)
    if len(matches) > 1:
        raise ValueError(f"Cannot identify a unique open PR for {branch}.")
    return matches[0] if matches else None


def merged(repository: str, branch: str, head: str) -> tuple[tuple[int, str, str | None], ...]:
    """Each PR that merged this exact commit from this branch, with its base and merge commit."""
    repo = _repo(
        repository,
        "pullRequests(first:10,states:[MERGED],headRefName:$head,"
        "orderBy:{field:UPDATED_AT,direction:DESC})"
        "{nodes{number headRefOid baseRefName mergeCommit{oid} headRepository{nameWithOwner}}}",
        branch=branch,
    )
    rows = (repo.get("pullRequests") or {}).get("nodes")
    if not isinstance(rows, list):
        raise ValueError("Cannot check the merged PRs for this branch.")
    own = repository.split("/", 1)[1].lower()
    return tuple(
        (int(row["number"]), str(row["baseRefName"]), (row.get("mergeCommit") or {}).get("oid"))
        for row in rows
        if row
        and row["headRefOid"] == head
        and ((row.get("headRepository") or {}).get("nameWithOwner") or "").lower() == own
    )


def create(
    repository: str,
    repository_id: str,
    branch: str,
    base: str,
    title: str,
    body: str,
    *,
    draft: bool,
) -> PullRequestKey:
    result = _request(
        repository,
        "mutation($input:CreatePullRequestInput!) { "
        "createPullRequest(input:$input) { pullRequest { number } } }",
        input={
            "repositoryId": repository_id,
            "headRefName": branch,
            "baseRefName": base,
            "title": title,
            "body": body,
            "draft": draft,
        },
    )
    try:
        return PullRequestKey(
            repository=repository, number=result["createPullRequest"]["pullRequest"]["number"]
        )
    except (KeyError, TypeError, ValidationError) as exc:
        raise ValueError(
            "PR creation was not confirmed. Look up the branch before retrying."
        ) from exc


def edit(pr: Pull, body: str) -> None:
    _request(
        pr.key.repository,
        "mutation($id:ID!, $body:String!) { "
        "updatePullRequest(input:{pullRequestId:$id,body:$body}) { pullRequest { id } } }",
        id=pr.node_id,
        body=body,
    )


def ready(pr: Pull) -> None:
    _request(
        pr.key.repository,
        "mutation($id:ID!) { markPullRequestReadyForReview(input:{pullRequestId:$id}) "
        "{ pullRequest { id } } }",
        id=pr.node_id,
    )


_THREAD = """
id path line originalLine diffSide isResolved isOutdated viewerCanResolve
last: comments(last:1) { nodes { viewerDidAuthor } }
comments(first:50, after:$commentsAfter) {
  pageInfo { hasNextPage endCursor }
  nodes { id url body author { login } }
}
"""
_OWNER = "id state headRefName headRefOid baseRefName isDraft"


def _check_owner(pr: Pull, raw: dict[str, Any]) -> None:
    if (
        raw.get("id") != pr.node_id
        or raw.get("state") != pr.state
        or raw.get("headRefName") != pr.branch
        or raw.get("baseRefName") != pr.base
        or raw.get("headRefOid") != pr.head
        or raw.get("isDraft") is not pr.draft
    ):
        raise ValueError("The PR changed. Refresh its feedback before acting.")


def _thread(pr: Pull, raw: dict[str, Any]) -> FeedbackItem:
    comments = raw["comments"]
    rows = list(comments["nodes"])
    after = None
    while comments["pageInfo"]["hasNextPage"] is not False:
        cursor = comments["pageInfo"].get("endCursor")
        if not cursor or cursor == after:
            raise ValueError("A thread is incomplete. Inspect the full discussion on GitHub.")
        after = cursor
        comments = _thread_page(pr, raw["id"], after)["comments"]
        rows.extend(comments["nodes"])
    if not rows:
        raise ValueError("A thread is incomplete. Inspect the full discussion on GitHub.")
    # Pushing a correction may mark the original line outdated. Compare the
    # conversation itself, independently of its placement and resolution.
    revision = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    return FeedbackItem(
        id=raw["id"],
        source="github",
        revision=revision,
        paths=(raw["path"],),
        text="\n\n".join(
            f"{(r.get('author') or {}).get('login', 'deleted')}: {r['body']}" for r in rows
        ),
        url=rows[0]["url"],
        resolved=raw["isResolved"],
        outdated=raw["isOutdated"],
        can_resolve=raw["viewerCanResolve"],
        # The number of a deleted line belongs to the old file.
        line=None
        if raw.get("diffSide") == "LEFT"
        else raw.get("line") or (raw.get("originalLine") if raw.get("isOutdated") else None),
        answered=any(r.get("viewerDidAuthor") for r in (raw.get("last") or {}).get("nodes", ())),
    )


def threads(pr: Pull) -> tuple[FeedbackItem, ...]:
    """Read a complete, PR-bound snapshot including resolved conversations."""
    query = (
        "query($id:ID!, $after:String, $commentsAfter:String) {"
        " node(id:$id) { ... on PullRequest { "
        + _OWNER
        + " reviewThreads(first:25,after:$after) { pageInfo { hasNextPage endCursor } "
        "nodes { " + _THREAD + " } } } } }"
    )
    items: list[FeedbackItem] = []
    cursor = None
    try:
        while True:
            owner = _request(pr.key.repository, query, id=pr.node_id, after=cursor)["node"]
            _check_owner(pr, owner)
            page = owner["reviewThreads"]
            items.extend(_thread(pr, n) for n in page["nodes"])
            info = page["pageInfo"]
            if info["hasNextPage"] is False:
                return tuple(items)
            if not info["endCursor"] or info["endCursor"] == cursor:
                raise ValueError("Could not read all PR review threads.")
            cursor = info["endCursor"]
    except (KeyError, AttributeError, TypeError, ValidationError) as exc:
        raise ValueError("Could not verify the complete feedback on this PR.") from exc


def _thread_page(pr: Pull, thread_id: str, after: str | None) -> dict[str, Any]:
    query = (
        "query($id:ID!, $commentsAfter:String) { node(id:$id) { ... on PullRequestReviewThread { "
        + _THREAD
        + " pullRequest { "
        + _OWNER
        + " } } } }"
    )
    raw: dict[str, Any] = _request(pr.key.repository, query, id=thread_id, commentsAfter=after)[
        "node"
    ]
    _check_owner(pr, raw["pullRequest"])
    if raw["id"] != thread_id:
        raise ValueError("GitHub returned a different thread.")
    return raw


def thread(pr: Pull, thread_id: str) -> FeedbackItem:
    try:
        return _thread(pr, _thread_page(pr, thread_id, None))
    except (KeyError, AttributeError, TypeError, ValidationError) as exc:
        raise ValueError("Cannot verify the selected review thread.") from exc


def resolve_thread(pr: Pull, thread_id: str) -> None:
    """Attempt once. The caller observes the result on the exact PR and head."""
    if pr.state != "OPEN":
        raise ValueError("Cannot resolve feedback on a closed PR.")
    _request(
        pr.key.repository,
        "mutation($id:ID!) { resolveReviewThread(input:{threadId:$id}) { thread { id } } }",
        id=thread_id,
    )


def reply(pr: Pull, thread_id: str, body: str) -> None:
    """Attempt once, below the last comment. The caller reads the thread again."""
    if pr.state != "OPEN":
        raise ValueError("Cannot answer on a closed PR.")
    _request(
        pr.key.repository,
        "mutation($id:ID!, $body:String!) { addPullRequestReviewThreadReply("
        "input:{pullRequestReviewThreadId:$id, body:$body}) { comment { id } } }",
        id=thread_id,
        body=body,
    )


def issue_identity(repository: str, task_id: str) -> tuple[str, str | None]:
    """Return the issue's opaque node and verified same-repository parent number."""
    if not task_id.isascii() or not task_id.isdecimal() or task_id.startswith("0"):
        raise ValueError("Invalid GitHub issue number.")
    repo = _repo(repository, "issue(number:" + task_id + "){ id url parent { number url } }")
    issue = repo.get("issue") or {}
    prefix = "https://" + repository.lower() + "/issues/"
    if (
        not issue.get("id")
        or str(issue.get("url")).lower() != prefix + task_id
        or "parent" not in issue
    ):
        raise ValueError("Cannot verify the GitHub issue.")
    parent = issue["parent"]
    if parent is None:
        return str(issue["id"]), None
    if str(parent.get("url")).lower() != prefix + str(parent.get("number")):
        raise ValueError("The parent belongs to a different GitHub repository.")
    return str(issue["id"]), str(parent["number"])


def create_issue(
    repository: str, repository_id: str, title: str, body: str, parent_node: str | None
) -> str:
    """Use GitHub's native child link in the same write as creation."""
    result = _request(
        repository,
        "mutation($input:CreateIssueInput!) { createIssue(input:$input) { issue { number } } }",
        input={
            "repositoryId": repository_id,
            "title": title,
            "body": body,
            **({"parentIssueId": parent_node} if parent_node else {}),
        },
    )
    number = ((result.get("createIssue") or {}).get("issue") or {}).get("number")
    if type(number) is not int or number < 1:
        raise ValueError("GitHub did not confirm creation. Check the plan before retrying.")
    return str(number)
