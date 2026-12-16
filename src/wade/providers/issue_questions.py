"""Post an exact question and verify replies on the original GitHub issue."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from wade.models.continuity import TaskKey
from wade.models.run import QuestionPost
from wade.providers import delivery as github

_FIELDS = """
id url body createdAt lastEditedAt isMinimized
author { __typename ... on User { id } }
"""


def address(key: TaskKey, login: str) -> QuestionPost:
    issue_id, _ = github.issue_identity(key.scope, key.task_id)
    data = github._request(
        key.scope,
        "query($login:String!){viewer{id} user(login:$login){id login}}",
        login=login,
    )
    sender = (data.get("viewer") or {}).get("id")
    user = data.get("user") or {}
    if not sender or not user.get("id") or str(user.get("login")).lower() != login.lower():
        raise ValueError(f"Could not verify GitHub user @{login}.")
    return QuestionPost(
        issue_id=issue_id, sender_id=sender, login=user["login"], recipient_id=user["id"]
    )


def _author(comment: dict[str, Any]) -> str | None:
    author = comment.get("author") or {}
    return str(author["id"]) if author.get("__typename") == "User" and author.get("id") else None


def _original(comment: dict[str, Any]) -> bool:
    return comment.get("isMinimized") is False and comment.get("lastEditedAt", True) is None


def _matches(comment: dict[str, Any], post: QuestionPost, body: str) -> bool:
    return (
        _author(comment) == post.sender_id
        and _original(comment)
        and str(comment.get("body")).replace("\r\n", "\n") == body
    )


def send(key: TaskKey, post: QuestionPost, body: str) -> QuestionPost:
    result = github._request(
        key.scope,
        "mutation($input:AddCommentInput!){addComment(input:$input){commentEdge{node{"
        + _FIELDS
        + "}}}}",
        input={"subjectId": post.issue_id, "body": body},
    )
    edge = (result.get("addComment") or {}).get("commentEdge") or {}
    return _verified(key, post, body, edge.get("node") or {})


def _verified(key: TaskKey, post: QuestionPost, body: str, note: dict[str, Any]) -> QuestionPost:
    expected = f"https://{key.scope}/issues/{key.task_id}#issuecomment-"
    if (
        not note.get("id")
        or not str(note.get("url")).lower().startswith(expected.lower())
        or not _matches(note, post, body)
    ):
        raise ValueError("Could not verify the posted question.")
    return post.model_copy(update={"comment_id": note["id"], "url": note["url"]})


def _comments(key: TaskKey, post: QuestionPost) -> Iterator[dict[str, Any]]:
    """Walk backwards only as far as the question, including replies on busy issues."""
    before = None
    while True:
        data = github._request(
            key.scope,
            "query($id:ID!, $before:String){node(id:$id){... on Issue {id url state "
            "comments(last:50,before:$before){pageInfo{hasPreviousPage startCursor} nodes{"
            + _FIELDS
            + "}}}}}",
            id=post.issue_id,
            before=before,
        )
        issue = data.get("node") or {}
        expected = f"https://{key.scope}/issues/{key.task_id}"
        if (
            issue.get("id") != post.issue_id
            or str(issue.get("url")).lower() != expected.lower()
            or issue.get("state") != "OPEN"
        ):
            raise ValueError("Cannot verify the original open GitHub issue.")
        comments = issue.get("comments") or {}
        page = comments.get("pageInfo") or {}
        nodes = comments.get("nodes")
        if not isinstance(nodes, list) or not all(isinstance(c, dict) for c in nodes):
            raise ValueError("Incomplete GitHub conversation.")
        yield from reversed(nodes)
        if page.get("hasPreviousPage") is False:
            return
        if not page.get("startCursor") or before == page["startCursor"]:
            raise ValueError("Incomplete GitHub conversation.")
        before = page["startCursor"]


def reply(key: TaskKey, post: QuestionPost, body: str, tag: str) -> tuple[QuestionPost, str | None]:
    """Only a new tagged comment after this exact question can supply context."""
    latest = None
    for comment in _comments(key, post):
        # After a lost POST response, recover by exact text (including the
        # unique tag) and the verified sender. Never replay the write.
        if post.comment_id:
            original = comment.get("id") == post.comment_id
        else:
            original = _matches(comment, post, body)
        if original:
            if not _matches(comment, post, body):
                raise ValueError("The posted question changed.")
            confirmed = _verified(key, post, body, comment)
            if not latest:
                return confirmed, None
            if (
                _original(latest)
                and isinstance(latest.get("createdAt"), str)
                and isinstance(comment.get("createdAt"), str)
                and latest["createdAt"] >= comment["createdAt"]
            ):
                answer = str(latest["body"]).strip()[len(tag) :].strip()
                if answer and len(answer) <= 4000 and "\0" not in answer:
                    return confirmed, answer
            raise ValueError(
                "The latest tagged reply was edited, hidden or incomplete. "
                "Ask for a new comment with the tag and up to 4000 characters."
            )
        if latest or _author(comment) != post.recipient_id:
            continue
        text = comment.get("body")
        if isinstance(text, str) and text.split(maxsplit=1)[:1] == [tag]:
            latest = comment
    raise ValueError(
        "The original question is missing or has changed. Check the issue. "
        "To replace it, run wade park --question in the parked checkout."
    )
