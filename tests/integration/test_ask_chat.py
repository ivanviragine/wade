"""A regular terminal owns Ask follow-ups and its selected checkout."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from tests.integration import test_daily
from tests.integration.test_daily import cli, git
from wade.services import ask, personal

project = test_daily.project


def test_worktree_and_all_repo_sessions_keep_their_context(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "demo")
    linked = project.parent / "linked"
    git("worktree", "add", "--detach", str(linked), "HEAD")
    (linked / "notes").write_text("anything")
    launch = Mock(return_value=0)
    builder = Mock(return_value=["assistant"])
    monkeypatch.setattr(
        ask,
        "adapter_for",
        lambda _: Mock(build_launch_command=builder, build_launch_environment=lambda: {}),
    )
    monkeypatch.setattr(ask, "run_with_transcript", launch)
    cli("ask", "--repo", "demo", "--worktree", str(linked), "--tool", "codex")
    options = builder.call_args.kwargs
    assert launch.call_args.kwargs["cwd"] == linked.resolve()
    assert "uncommitted" in options["instructions"]
    assert options["initial_message"] is None
    cli("ask", "--all", "--tool", "codex", "Question")
    options = builder.call_args.kwargs
    assert launch.call_args.kwargs["cwd"] == Path.home() / ".wade" / "ask"
    assert options["trusted_dirs"] is None
    assert str(project) in options["instructions"]
    assert options["initial_message"] == "Question" and "Question" not in options["instructions"]


def test_project_session_opens_member_and_keeps_the_group(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "demo")
    cli("project", "create", "Example", "demo")
    launch = Mock(return_value=0)
    builder = Mock(return_value=["assistant"])
    monkeypatch.setattr(
        ask,
        "adapter_for",
        lambda _: Mock(build_launch_command=builder, build_launch_environment=lambda: {}),
    )
    monkeypatch.setattr(ask, "run_with_transcript", launch)
    cli("ask", "--project", "Example", "--tool", "claude")
    assert launch.call_args.kwargs["cwd"] == project
    assert builder.call_args.kwargs["trusted_dirs"] == [str(project)]
    assert "--project" in builder.call_args.kwargs["instructions"]
    linked = project.parent / "linked"
    git("worktree", "add", "--detach", str(linked), "HEAD")
    cli("ask", "--project", "Example", "--worktree", str(linked), "--tool", "claude")
    assert launch.call_args.kwargs["cwd"] == linked.resolve()
    assert "--project" in builder.call_args.kwargs["instructions"]


def test_no_page_context_leak_between_sessions(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ask.PAGE_ENV, "a" * 32)
    ask.update_page("a" * 32, {"Page": "Task", "Task": "42"})
    ask.update_page("a" * 32, {"Page": "Previous"}, initial=True)
    ask.update_page("b" * 32, {"Page": "PR", "PR": "107"})
    assert "42" in ask.current_page() and "107" not in ask.current_page()
    monkeypatch.delenv(ask.PAGE_ENV)
    with pytest.raises(personal.PersonalError):
        ask.current_page()
