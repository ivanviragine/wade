"""Repository-qualified GitHub delivery. Mutations never retry on transport errors."""

from __future__ import annotations

import json
import subprocess
from typing import Any

from pydantic import ValidationError

from wade.models.continuity import PullRequestKey
from wade.models.run import Pull
from wade.utils.process import CommandError, run

_FIELDS = """
id number url state body isDraft baseRefName headRefName headRefOid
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
            node_id=item["id"],
            url=item["url"],
            state=item["state"],
            body=item["body"],
            draft=item["isDraft"],
            branch=item["headRefName"],
            head=item["headRefOid"],
            base=item["baseRefName"],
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


def find(repository: str, branch: str) -> Pull | None:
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
    if (result.get("pageInfo") or {}).get("hasNextPage") is not False or len(matches) > 1:
        raise ValueError(f"Cannot identify a unique open PR for {branch}.")
    if not matches:
        return None
    pr = _pull(repository, matches[0])
    if pr.branch != branch or pr.state != "OPEN":
        raise ValueError("GitHub returned a different head branch or PR state.")
    return pr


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
