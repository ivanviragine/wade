"""Read head-bound GitHub reviews and issue explicit PR operations."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from wade.models.continuity import PullRequestKey
from wade.models.published import BOT_LOGINS, TRIGGERS, PullHealth, ReviewSignal
from wade.models.run import Pull, ReviewRequest
from wade.providers import delivery as github

_HEALTH = """
reviewDecision mergeable mergeStateStatus author { login }
reviewRequests(first:100) {
  pageInfo { hasNextPage }
  nodes { requestedReviewer { ... on User { login } ... on Team { combinedSlug } } }
}
reviews(last:100) {
  pageInfo { hasPreviousPage }
  nodes {
    state author { __typename login } commit { oid } submittedAt
    onBehalfOf(first:20) { nodes { combinedSlug } }
  }
}
reviewThreads(first:100) { pageInfo { hasNextPage } nodes {isResolved} }
comments(last:100) {
  pageInfo { hasPreviousPage }
  nodes { body createdAt updatedAt author { __typename login } }
}
commits(last:1) { nodes { commit { oid committedDate statusCheckRollup {state} } } }
"""
_STATE = re.compile(r"<!-- codex-review-state:v1 (\{[^\n]+\}) -->")


def _login(author: dict[str, Any]) -> str:
    return str(author.get("login") or "").lower().removesuffix("[bot]")


def signals(
    reviews: list[dict[str, Any]], comments: list[dict[str, Any]]
) -> tuple[ReviewSignal, ...]:
    """Reduce to public metadata. A human quoting a bot report is not a bot."""
    result: list[ReviewSignal] = []
    for item in reviews:
        author = item.get("author") or {}
        name = _login(author)
        head = (item.get("commit") or {}).get("oid")
        if not name or not head or not item.get("submittedAt") or item["state"] == "PENDING":
            continue
        bot = author.get("__typename") == "Bot"
        teams = [
            n["combinedSlug"].lower()
            for n in (item.get("onBehalfOf") or {}).get("nodes") or []
            if n and n.get("combinedSlug")
        ]
        for actor in (name, *teams):
            result.append(
                ReviewSignal(
                    name=actor,
                    bot=bot,
                    head=head,
                    result=item["state"].lower().replace("_", " "),
                    at=item["submittedAt"],
                )
            )
    for comment in comments:
        author = comment.get("author") or {}
        if author.get("__typename") != "Bot" or _login(author) != BOT_LOGINS["codex"]:
            continue
        match = _STATE.search(comment.get("body") or "")
        if not match:
            continue
        try:
            data = json.loads(match[1])["code_review"]
            if not isinstance(data, dict) or not data.get("commit_sha"):
                continue
        except (ValueError, KeyError, TypeError):
            continue
        signal = "failed"
        if data.get("status") == "completed":
            if (
                data.get("has_any_findings") is False
                and data.get("has_unresolved_findings") is False
            ):
                signal = "clean"
            elif data.get("has_any_findings") is True:
                signal = "changes requested"
        elif data.get("status") in ("queued", "running"):
            signal = "running"
        result.append(
            ReviewSignal(
                name=BOT_LOGINS["codex"],
                bot=True,
                head=data["commit_sha"],
                result=signal,
                at=comment.get("updatedAt") or comment["createdAt"],
            )
        )
    return tuple(sorted(result, key=lambda x: x.at))


def _triggered(comments: list[dict[str, Any]], head: str, committed: str) -> tuple[str, ...]:
    triggered = set()
    for comment in comments:
        text = comment["body"].strip()
        for name, trigger in TRIGGERS.items():
            if not text.startswith(trigger):
                continue
            marker = re.search(r"<!-- wade:review ([a-f0-9]+) -->", text)
            if marker:
                if marker[1] == head:
                    triggered.add(name)
            elif datetime.fromisoformat(comment["createdAt"]) >= datetime.fromisoformat(committed):
                # A manual request has no SHA. Avoid a duplicate when it may
                # already cover the current head. It cannot grant approval.
                triggered.add(name)
    return tuple(sorted(triggered))


def inspect(key: PullRequestKey) -> PullHealth:
    repo = github._repo(
        key.repository,
        "id mergeCommitAllowed squashMergeAllowed rebaseMergeAllowed "
        f"pullRequest(number:{key.number})" + " { " + github._FIELDS + _HEALTH + " }",
    )
    try:
        row = repo["pullRequest"]
        pr = github._pull(key.repository, row)
        commit = row["commits"]["nodes"][-1]["commit"]
        if pr.key != key or commit["oid"] != pr.head or not row["baseRefOid"]:
            raise ValueError("Refresh the review for the current PR head and base.")
        requests = [n["requestedReviewer"] or {} for n in row["reviewRequests"]["nodes"]]
        comments = row["comments"]["nodes"]
        partial = any(
            any(row[field]["pageInfo"].values())
            for field in ("reviews", "reviewRequests", "reviewThreads", "comments")
        )
        return PullHealth(
            pr=pr,
            repository_id=repo["id"],
            author=_login(row.get("author") or {}) or None,
            base_head=row["baseRefOid"],
            mergeable=row["mergeable"],
            merge_state=row["mergeStateStatus"],
            method="MERGE"
            if repo["mergeCommitAllowed"]
            else "SQUASH"
            if repo["squashMergeAllowed"]
            else "REBASE"
            if repo["rebaseMergeAllowed"]
            else None,
            checks=(commit["statusCheckRollup"] or {}).get("state"),
            decision=row["reviewDecision"],
            unresolved=sum(n["isResolved"] is not True for n in row["reviewThreads"]["nodes"]),
            truncated=partial,
            reviews=signals(row["reviews"]["nodes"], comments),
            requested=tuple(
                str(r.get("login") or r["combinedSlug"]).lower()
                for r in requests
                if r.get("login") or r.get("combinedSlug")
            ),
            triggered=_triggered(comments, pr.head, commit["committedDate"]),
        )
    except (KeyError, AttributeError, TypeError, IndexError) as exc:
        raise ValueError("Incomplete GitHub checks. Inspect the PR and refresh.") from exc


def request(pr: Pull, operation: ReviewRequest) -> None:
    """One non-retried mutation. Add reviewers without removing existing requests."""
    if operation.bot:
        (name,) = operation.recipients
        text = f"{TRIGGERS[name]}\n\n<!-- wade:review {pr.head} -->"
        result = github._request(
            pr.key.repository,
            "mutation($input:AddCommentInput!){addComment(input:$input){commentEdge{node{id}}}}",
            input={"subjectId": pr.node_id, "body": text},
        )
        if not (((result.get("addComment") or {}).get("commentEdge") or {}).get("node") or {}).get(
            "id"
        ):
            raise ValueError("GitHub did not confirm the bot request.")
    else:
        result = github._request(
            pr.key.repository,
            "mutation($input:RequestReviewsByLoginInput!){"
            "requestReviewsByLogin(input:$input){pullRequest{id}}}",
            input={
                "pullRequestId": pr.node_id,
                "union": True,
                "userLogins": [r for r in operation.recipients if "/" not in r],
                "teamSlugs": [r for r in operation.recipients if "/" in r],
            },
        )
        if ((result.get("requestReviewsByLogin") or {}).get("pullRequest") or {}).get(
            "id"
        ) != pr.node_id:
            raise ValueError("GitHub did not confirm the reviewer request.")


def merge(health: PullHealth) -> None:
    """Require the approved PR head at the server. The caller verifies the actual merge."""
    pr = health.pr
    github._request(
        pr.key.repository,
        "mutation($input:MergePullRequestInput!){mergePullRequest(input:$input)"
        "{pullRequest{id merged}}}",
        input={
            "pullRequestId": pr.node_id,
            "expectedHeadOid": pr.head,
            "mergeMethod": health.method,
        },
    )


def check_reviewers(repository: str, reviewers: tuple[str, ...]) -> None:
    """Check only required named reviewers, before paying for a writer."""
    _, owner, name = repository.split("/")
    for reviewer in reviewers:
        org, separator, team = reviewer.partition("/")
        if separator and org == owner:
            result = github._request(
                repository,
                "query($owner:String!,$team:String!,$name:String!){"
                "organization(login:$owner){team(slug:$team){combinedSlug "
                "repositories(first:100,query:$name){nodes{nameWithOwner}}}}}",
                owner=owner,
                team=team,
                name=name,
            )
            found = (result.get("organization") or {}).get("team") or {}
            if str(found.get("combinedSlug")).lower() == reviewer and any(
                row and str(row.get("nameWithOwner", "")).lower() == owner + "/" + name
                for row in (found.get("repositories") or {}).get("nodes") or []
            ):
                continue
        elif not separator:
            result = github._request(
                repository,
                "query($owner:String!,$name:String!,$login:String!){viewer{login} "
                "repository(owner:$owner,name:$name){collaborators(first:1,login:$login)"
                "{nodes{login}}}}",
                owner=owner,
                name=name,
                login=reviewer,
            )
            collaborators = (result.get("repository") or {}).get("collaborators") or {}
            if str((result.get("viewer") or {}).get("login", "")).lower() != reviewer and any(
                row and str(row.get("login", "")).lower() == reviewer
                for row in collaborators.get("nodes") or []
            ):
                continue
        raise ValueError(f"Cannot verify {reviewer} as a required PR reviewer for {repository}.")
