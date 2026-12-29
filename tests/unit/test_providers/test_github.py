"""Tests for the GitHub provider — mocked gh CLI interactions."""

from __future__ import annotations

import json
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from wade.models.task import Complexity, Label, LabelType, TaskState
from wade.providers.github import GitHubProvider, _extract_number_from_url, _parse_gh_task
from wade.utils.process import CommandError

# ---------------------------------------------------------------------------
# Helper fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def provider() -> GitHubProvider:
    return GitHubProvider()


def _make_completed(stdout: str = "", returncode: int = 0) -> subprocess.CompletedProcess:
    """Build a fake CompletedProcess for mocking."""
    return subprocess.CompletedProcess(args=["gh"], returncode=returncode, stdout=stdout, stderr="")


# ---------------------------------------------------------------------------
# Unit tests for helpers
# ---------------------------------------------------------------------------


class TestExtractNumberFromUrl:
    def test_issue_url(self) -> None:
        assert _extract_number_from_url("https://github.com/owner/repo/issues/42") == "42"

    def test_pr_url(self) -> None:
        assert _extract_number_from_url("https://github.com/owner/repo/pull/99") == "99"

    def test_url_with_trailing_whitespace(self) -> None:
        assert _extract_number_from_url("https://github.com/o/r/issues/7 \n") == "7"

    def test_invalid_url(self) -> None:
        with pytest.raises(ValueError, match="Could not extract"):
            _extract_number_from_url("https://github.com/owner/repo")


class TestParseGhTask:
    def test_full_issue(self) -> None:
        raw = {
            "number": 42,
            "title": "Test issue",
            "body": "Some body",
            "state": "OPEN",
            "labels": [
                {"name": "bug", "color": "d73a4a", "description": "A bug"},
            ],
            "url": "https://github.com/o/r/issues/42",
            "createdAt": "2025-01-01T00:00:00Z",
            "updatedAt": "2025-01-02T00:00:00Z",
        }
        task = _parse_gh_task(raw)
        assert task.id == "42"
        assert task.title == "Test issue"
        assert task.body == "Some body"
        assert task.state == TaskState.OPEN
        assert len(task.labels) == 1
        assert task.labels[0].name == "bug"
        assert task.url == "https://github.com/o/r/issues/42"

    def test_closed_state(self) -> None:
        raw = {"number": 1, "title": "t", "state": "CLOSED"}
        task = _parse_gh_task(raw)
        assert task.state == TaskState.CLOSED

    def test_null_body(self) -> None:
        raw = {"number": 1, "title": "t", "body": None}
        task = _parse_gh_task(raw)
        assert task.body == ""

    def test_empty_labels(self) -> None:
        raw = {"number": 1, "title": "t", "labels": []}
        task = _parse_gh_task(raw)
        assert task.labels == []

    def test_complexity_from_body(self) -> None:
        raw = {
            "number": 10,
            "title": "Add feature",
            "body": "## Summary\nDo stuff.\n\n## Complexity\neasy\n\n## Tasks\n- a\n",
        }
        task = _parse_gh_task(raw)
        assert task.complexity == Complexity.EASY

    def test_complexity_comes_from_the_template_answer(self) -> None:
        body = "~~~md\n## Complexity\neasy\n~~~\n\n## Complexity\n<!-- Choose -->\ncomplex"
        task = _parse_gh_task({"number": 10, "title": "Add feature", "body": body})
        assert task.complexity == Complexity.COMPLEX

    def test_no_complexity_in_body(self) -> None:
        raw = {"number": 10, "title": "Simple", "body": "No sections here."}
        task = _parse_gh_task(raw)
        assert task.complexity is None

    def test_planned_by_label_infers_label_type(self) -> None:
        raw = {
            "number": 42,
            "title": "Planned issue",
            "body": "",
            "state": "OPEN",
            "labels": [{"name": "planned-by:claude", "color": "BFD4F2", "description": ""}],
        }
        task = _parse_gh_task(raw)
        assert len(task.labels) == 1
        assert task.labels[0].label_type == LabelType.PLANNED_BY

    def test_complexity_label_is_case_insensitive(self) -> None:
        raw = {
            "number": 42,
            "title": "Complex issue",
            "body": "",
            "state": "OPEN",
            "labels": [{"name": " Complexity:VERY_COMPLEX ", "color": "C5DEF5", "description": ""}],
        }
        task = _parse_gh_task(raw)
        assert task.complexity == Complexity.VERY_COMPLEX


# ---------------------------------------------------------------------------
# Issue CRUD tests
# ---------------------------------------------------------------------------


class TestListTasks:
    @patch("wade.providers.github.run")
    def test_optional_hierarchy(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        nested = {"number": 3, "parent": {"number": 2}, "subIssuesSummary": {"total": 1}}
        mock_run.return_value = _make_completed(json.dumps([nested]))
        [row] = provider.list_tasks(hierarchy=True)
        assert row.is_subtask and row.is_parent and not row.keep_open
        assert "parent,subIssuesSummary" in mock_run.call_args.args[0][-1]
        mock_run.side_effect = [_make_completed(returncode=1), _make_completed('[{"number": 3}]')]
        [row] = provider.list_tasks(hierarchy=True)
        assert row.id == "3" and not row.is_parent and not row.is_subtask
        assert "subIssuesSummary" not in mock_run.call_args.args[0][-1]

    @patch("wade.providers.github.run")
    def test_list_open_issues(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        issues_json = json.dumps(
            [
                {"number": 1, "title": "Issue 1", "state": "OPEN", "labels": [], "body": ""},
                {"number": 2, "title": "Issue 2", "state": "OPEN", "labels": [], "body": ""},
            ]
        )
        mock_run.return_value = _make_completed(issues_json)

        tasks = provider.list_tasks(label="feature-plan")
        assert len(tasks) == 2
        assert tasks[0].id == "1"
        assert tasks[1].title == "Issue 2"

        # Verify the command was called with the right flags
        cmd = mock_run.call_args[0][0]
        assert "gh" in cmd
        assert "--label" in cmd
        assert "feature-plan" in cmd
        assert "--state" in cmd
        assert "open" in cmd

    @patch("wade.providers.github.run")
    def test_list_with_exclude(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        mock_run.return_value = _make_completed("[]")
        provider.list_tasks(exclude_labels=["in-progress", "blocked"])

        cmd = mock_run.call_args[0][0]
        assert "--search" in cmd
        search_idx = cmd.index("--search")
        assert "-label:in-progress" in cmd[search_idx + 1]
        assert "-label:blocked" in cmd[search_idx + 1]

    @patch("wade.providers.github.run")
    def test_finds_marker_across_paginated_issue_results(
        self, mock_run: MagicMock, provider: GitHubProvider
    ) -> None:
        marker = "<!-- wade:plan-handoff:recovery -->"
        provider._repo_nwo = "owner/repo"
        mock_run.return_value = _make_completed(
            json.dumps(
                [
                    [
                        {
                            "number": 7,
                            "title": "Recovered issue",
                            "state": "open",
                            "labels": [{"name": "feature", "color": "ffffff"}],
                            "body": marker,
                            "html_url": "https://github.test/owner/repo/issues/7",
                        },
                        {
                            "number": 8,
                            "title": "Pull request",
                            "state": "open",
                            "labels": [{"name": "feature", "color": "ffffff"}],
                            "body": marker,
                            "pull_request": {},
                        },
                    ],
                    [],
                ]
            )
        )

        matches = provider.find_tasks_by_body_marker(marker, label="feature")

        assert [task.id for task in matches] == ["7"]
        command = mock_run.call_args.args[0]
        assert "--paginate" in command
        assert "--slurp" in command
        assert "labels=feature" in command[-1]


class TestCreateTask:
    @patch("wade.providers.github.run")
    def test_create_issue(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        mock_run.return_value = _make_completed("https://github.com/owner/repo/issues/42\n")

        task = provider.create_task(
            title="New feature",
            body="## Description\nA new feature",
            labels=["feature-plan"],
        )

        assert task.id == "42"
        assert task.title == "New feature"
        assert task.url == "https://github.com/owner/repo/issues/42"

        cmd = mock_run.call_args[0][0]
        assert "--title" in cmd
        assert "--body-file" in cmd
        assert "--label" in cmd

    @patch("wade.providers.github.run")
    def test_create_without_labels(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        mock_run.return_value = _make_completed("https://github.com/owner/repo/issues/1\n")
        task = provider.create_task(title="Simple", body="body")
        assert task.id == "1"
        cmd = mock_run.call_args[0][0]
        assert "--label" not in cmd


class TestReadTask:
    @patch("wade.providers.github.run")
    def test_read_issue(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        raw = {
            "number": 42,
            "title": "Read me",
            "body": "content",
            "state": "OPEN",
            "labels": [{"name": "feature-plan", "color": "0E8A16", "description": ""}],
            "url": "https://github.com/o/r/issues/42",
        }
        mock_run.return_value = _make_completed(json.dumps(raw))

        task = provider.read_task("42")
        assert task.id == "42"
        assert task.title == "Read me"
        assert len(task.labels) == 1


class TestReadTaskOrNone:
    @patch("wade.providers.github.run")
    def test_read_existing_issue(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        """read_task_or_none returns Task when issue exists."""
        raw = {
            "number": 42,
            "title": "Read me",
            "body": "content",
            "state": "OPEN",
            "labels": [],
            "url": "https://github.com/o/r/issues/42",
        }
        mock_run.return_value = _make_completed(json.dumps(raw))

        task = provider.read_task_or_none("42")
        assert task is not None
        assert task.id == "42"
        assert task.title == "Read me"

    @patch("wade.providers.github.run")
    def test_returns_none_on_deleted_issue(
        self, mock_run: MagicMock, provider: GitHubProvider
    ) -> None:
        """read_task_or_none returns None when issue is deleted (check=False)."""
        mock_run.return_value = subprocess.CompletedProcess(
            args=["gh", "issue", "view", "404"],
            returncode=1,
            stdout="",
            stderr="not found",
        )

        task = provider.read_task_or_none("404")
        assert task is None

    @patch("wade.providers.github.run")
    def test_raises_on_parse_error(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        """read_task_or_none raises when JSON is invalid."""
        mock_run.return_value = _make_completed("invalid json")

        with pytest.raises(RuntimeError, match="Failed to parse issue 42 response"):
            provider.read_task_or_none("42")

    @patch("wade.providers.github.run")
    def test_uses_check_false(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        """read_task_or_none calls run with check=False."""
        mock_run.return_value = _make_completed(
            json.dumps(
                {
                    "number": 42,
                    "title": "test",
                    "body": "",
                    "state": "OPEN",
                    "labels": [],
                    "url": "https://github.com/o/r/issues/42",
                }
            )
        )

        provider.read_task_or_none("42")

        # Verify that run was called with check=False
        call_kwargs = mock_run.call_args[1]
        assert call_kwargs.get("check") is False


class TestUpdateTask:
    @patch("wade.providers.github.run")
    def test_update_body(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        # First call: edit, second call: read_task
        read_response = json.dumps(
            {
                "number": 42,
                "title": "t",
                "body": "new body",
                "state": "OPEN",
                "labels": [],
            }
        )
        mock_run.return_value = _make_completed(read_response)

        provider.update_task("42", body="new body")
        assert mock_run.call_count == 2  # edit + read

    @patch("wade.providers.github.run")
    def test_update_title(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        read_response = json.dumps(
            {
                "number": 42,
                "title": "new title",
                "body": "",
                "state": "OPEN",
                "labels": [],
            }
        )
        mock_run.return_value = _make_completed(read_response)

        provider.update_task("42", title="new title")
        assert mock_run.call_count == 2  # edit + read


class TestCloseTask:
    @patch("wade.providers.github.run")
    def test_close(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        read_response = json.dumps(
            {
                "number": 42,
                "title": "t",
                "body": "",
                "state": "CLOSED",
                "labels": [],
            }
        )
        mock_run.return_value = _make_completed(read_response)

        provider.close_task("42")
        # First call is close, second is read
        first_cmd = mock_run.call_args_list[0][0][0]
        assert "close" in first_cmd
        assert "--reason" not in first_cmd

    @patch("wade.providers.github.run")
    def test_close_with_not_planned_reason(
        self, mock_run: MagicMock, provider: GitHubProvider
    ) -> None:
        from wade.models.task import CloseReason

        read_response = json.dumps(
            {
                "number": 42,
                "title": "t",
                "body": "",
                "state": "CLOSED",
                "labels": [],
            }
        )
        mock_run.return_value = _make_completed(read_response)

        provider.close_task("42", reason=CloseReason.NOT_PLANNED)
        first_cmd = mock_run.call_args_list[0][0][0]
        assert first_cmd == ["gh", "issue", "close", "42", "--reason", "not planned"]


class TestCommentOnTask:
    @patch("wade.providers.github.run")
    def test_comment(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        mock_run.return_value = _make_completed("")

        provider.comment_on_task("42", "Great work!")
        cmd = mock_run.call_args[0][0]
        assert "comment" in cmd
        assert "--body" in cmd
        assert "Great work!" in cmd


# ---------------------------------------------------------------------------
# Label management tests
# ---------------------------------------------------------------------------


class TestEnsureLabel:
    @patch("wade.providers.github.run")
    def test_label_already_exists(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        provider._repo_nwo = "owner/repo"
        # Probe returns 0 — label exists
        mock_run.return_value = _make_completed("", returncode=0)

        label = Label(name="feature-plan", color="0E8A16", description="Plan issue")
        provider.ensure_label(label)

        # Only the gh api probe — no create call
        assert mock_run.call_count == 1
        probe_cmd = mock_run.call_args[0][0]
        assert probe_cmd == ["gh", "api", "repos/owner/repo/labels/feature-plan"]

    @patch("wade.providers.github.run")
    def test_label_created(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        provider._repo_nwo = "owner/repo"
        # First call: probe returns 404 (not found), second call: create succeeds
        mock_run.side_effect = [
            subprocess.CompletedProcess(args=["gh"], returncode=1, stdout="", stderr="not found"),
            _make_completed(""),
        ]

        label = Label(name="new-label", color="FBCA04", description="New")
        provider.ensure_label(label)

        assert mock_run.call_count == 2
        probe_cmd = mock_run.call_args_list[0][0][0]
        assert probe_cmd == ["gh", "api", "repos/owner/repo/labels/new-label"]
        create_cmd = mock_run.call_args_list[1][0][0]
        assert "create" in create_cmd
        assert "new-label" in create_cmd
        assert "--color" in create_cmd

    @patch("wade.providers.github.run")
    def test_label_race_condition(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        """Test that "already exists" error during creation is non-fatal."""
        provider._repo_nwo = "owner/repo"
        mock_run.side_effect = [
            subprocess.CompletedProcess(args=["gh"], returncode=1, stdout="", stderr="not found"),
            CommandError(["gh"], 1, "label already exists"),
        ]

        label = Label(name="race-label", color="000000")
        # Should not raise
        provider.ensure_label(label)

    @patch("wade.providers.github.run")
    def test_label_name_with_colon_is_url_encoded(
        self, mock_run: MagicMock, provider: GitHubProvider
    ) -> None:
        """Label names containing ':' must be percent-encoded in the API path."""
        provider._repo_nwo = "owner/repo"
        mock_run.return_value = _make_completed("", returncode=0)

        label = Label(name="review-addressed-by:claude", color="0075ca")
        provider.ensure_label(label)

        probe_cmd = mock_run.call_args[0][0]
        assert probe_cmd == ["gh", "api", "repos/owner/repo/labels/review-addressed-by%3Aclaude"]

    @patch("wade.providers.github.run")
    def test_probe_unexpected_error_falls_through_to_create(
        self, mock_run: MagicMock, provider: GitHubProvider
    ) -> None:
        """Non-404 probe failure (e.g. auth error) still attempts creation."""
        provider._repo_nwo = "owner/repo"
        mock_run.side_effect = [
            subprocess.CompletedProcess(
                args=["gh"], returncode=1, stdout="", stderr="authentication required"
            ),
            _make_completed(""),
        ]

        label = Label(name="new-label", color="FBCA04")
        provider.ensure_label(label)

        assert mock_run.call_count == 2
        create_cmd = mock_run.call_args_list[1][0][0]
        assert "create" in create_cmd


class TestAddLabel:
    @patch("wade.providers.github.run")
    def test_add_success(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        mock_run.return_value = _make_completed("")
        provider.add_label("42", "in-progress")

        cmd = mock_run.call_args[0][0]
        assert "--add-label" in cmd
        assert "in-progress" in cmd

    @patch("wade.providers.github.run")
    def test_add_failure_nonfatal(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        """Label add failures are logged but not raised."""
        mock_run.side_effect = CommandError(["gh"], 1, "not found")
        # Should not raise
        provider.add_label("999", "nonexistent")


class TestRemoveLabel:
    @patch("wade.providers.github.run")
    def test_remove_success(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        mock_run.return_value = _make_completed("")
        provider.remove_label("42", "in-progress")

        cmd = mock_run.call_args[0][0]
        assert "--remove-label" in cmd

    @patch("wade.providers.github.run")
    def test_remove_failure_nonfatal(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        mock_run.side_effect = CommandError(["gh"], 1, "label not on issue")
        provider.remove_label("42", "nonexistent")


# ---------------------------------------------------------------------------
# Repository info tests
# ---------------------------------------------------------------------------


class TestGetRepoNwo:
    @patch("wade.providers.github.run")
    def test_nwo(self, mock_run: MagicMock, provider: GitHubProvider) -> None:
        mock_run.return_value = _make_completed("owner/repo\n")
        assert provider.get_repo_nwo() == "owner/repo"
