"""Projects group repositories and only narrow what the personal views show."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests.integration import test_daily
from tests.integration.delivery_project import fake_writer
from tests.integration.test_daily import cli
from wade.cli.main import app
from wade.models.repo_groups import Scope
from wade.services import approval, job_views, personal, registration, repo_groups

project = test_daily.project


@pytest.fixture
def repos(project: Path, tmp_path: Path) -> dict[str, Path]:
    """Three independent repositories with one open task each."""
    found = {}
    for name in ("api", "web", "shared"):
        root = tmp_path / name
        subprocess.run(["git", "clone", "-q", str(project), str(root)], check=True)
        subprocess.run(["git", "remote", "remove", "origin"], cwd=root, check=True)
        (root / "tasks.md").write_text(f"## #001 Work on {name}\n")
        cli(
            "repo",
            "add",
            str(root),
            "--as",
            name,
            "--provider",
            "markdown",
            "--tasks-file",
            "tasks.md",
        )
        found[name] = root
    return found


def covered(*args: str) -> set[str]:
    view = json.loads(cli(*args, "--json"))
    return {row["project"] for row in view["coverage"]}


def saved() -> Path:
    return Path.home() / ".wade/personal/projects.json"


def test_every_personal_view_can_show_one_project(repos: dict[str, Path]) -> None:
    assert "No projects" in cli("project", "list") and not saved().exists()
    assert "Payments · api, shared" in cli("project", "create", "Payments", "api", "shared")
    cli("project", "create", "Mobile app", "shared")
    listing = cli("project", "list")
    assert "Mobile app · shared" in listing and "No project · web" in listing
    for command in ("today", "status", "next", "standup", "ask"):
        assert covered(command, "--project", "payments") == {"api", "shared"}
        assert covered(command, "--project", "none") == {"web"}
        assert covered(command) == {"api", "web", "shared"}
    for command in ("day-plan", "week-plan"):
        assert covered(command, "--offline", "--project", " Mobile  app ") == {"shared"}
    text = cli("today", "--project", "Payments")
    assert "Work on api" in text and "Work on shared" in text and "Work on web" not in text
    assert "2 local" not in cli("activity", "sync", "--project", "Mobile app")
    assert "No browser actions" in cli("jobs", "--project", "Payments")


def test_a_wrong_or_empty_scope_never_shows_everything(repos: dict[str, Path]) -> None:
    cli("project", "create", "Empty")
    assert "No repositories in this view" in cli("today", "--project", "Empty")
    assert covered("today", "--project", "Empty") == set()
    assert not job_views.recent(Scope(project="Empty")).jobs
    for name in ("Absent", "all", "All repositories", ""):
        assert "Unknown project" in cli("today", "--project", name, ok=False)
    assert "not both" in cli("today", "--project", "Empty", "--repo", "api", ok=False)
    # A damaged file stops only what needs it, and WADE leaves it for the developer.
    saved().write_text("{}broken")
    assert "Invalid projects" in cli("today", "--project", "Empty", ok=False)
    assert "Invalid projects" in cli("project", "create", "Another", ok=False)
    assert saved().read_text() == "{}broken"
    assert covered("today") == {"api", "web", "shared"}


def test_names_are_unique_and_never_mean_a_system_choice(repos: dict[str, Path]) -> None:
    cli("project", "create", "Payments")
    for name in ("payments", " PAYMENTS ", "No project", "none", "", "x" * 61, "two\x07"):
        cli("project", "create", "--", name, ok=False)
    cli("project", "create", "Web")
    assert "own name" in cli("project", "rename", "Web", "Payments", ok=False)
    first = repo_groups.find("Web")
    cli("project", "rename", "web", "Web  shop")
    cli("project", "color", "Web shop", "rose")
    second = repo_groups.find(first.id)
    assert (second.id, second.name, second.color) == (first.id, "Web shop", "rose")
    assert first.color != repo_groups.find("Payments").color  # Easy to tell apart at once.
    assert len(repo_groups.load().projects) == 2


def test_membership_follows_the_repository_and_leaves_it_alone(repos: dict[str, Path]) -> None:
    cli("project", "create", "Payments", "api", "shared")
    cli("project", "create", "Mobile", "shared")
    before = personal.registry()
    assert "Unknown repository" in cli("project", "add", "Mobile", "absent", ok=False)
    cli("project", "add", "Mobile", "api", "api")
    cli("project", "remove", "Mobile", "shared")
    assert "Mobile · api\n" in cli("project", "list")
    assert personal.registry() == before
    cli("repo", "add", str(repos["api"]), "--as", "backend")
    assert "Payments · backend, shared" in cli("project", "list")
    cli("project", "delete", "Payments")
    assert covered("today") == {"backend", "web", "shared"}
    # A repository that leaves does not come back into a project by itself.
    cli("repo", "remove", "backend")
    assert repo_groups.find("Mobile").repositories == ()
    cli("repo", "add", str(repos["api"]), "--as", "api")
    assert "Mobile · no repositories yet" in cli("project", "list")


def test_a_damaged_file_does_not_keep_a_repository_registered(repos: dict[str, Path]) -> None:
    saved().write_text("[]")
    notices = registration.apply(registration.remove("api"), command=[], confirm=False)
    assert any("Invalid projects" in text for text in notices)
    assert "api" not in {p.alias for p in personal.registry().projects}


def test_a_conversation_about_a_project_names_its_repositories(
    repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Mobile app", "shared", "web")
    fake_writer(repos["api"], monkeypatch, 'printf "%s\\n" "$@" > "$HOME/args"')
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    assert "Unknown project" in cli("ask", "--tool", "claude", "--project", "Absent", ok=False)
    cli("ask", "--tool", "claude", "--project", "mobile app")
    sent = (Path.home() / "args").read_text()
    assert "ask --json --project 'Mobile app'" in sent
    assert "Its repositories are shared, web." in sent and "--repo ALIAS" in sent


def test_the_board_commands_keep_their_earlier_names(project: Path) -> None:
    help_text = cli("project", "--help")
    assert "delete" in help_text and "sync" not in help_text
    assert "sync" in cli("board", "--help")
    for name in ("items", "rank", "pick", "sync"):
        assert cli("board", name, ok=False) == cli("project", name, ok=False)
    assert app.info.name == "wade"
