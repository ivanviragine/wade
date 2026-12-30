"""Personal planning from an ordinary CLI, a private workspace and existing assistants."""

from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
from crossby.ai_tools import AbstractAITool
from crossby.models.ai import AIToolID
from typer.testing import CliRunner

from tests.integration import test_daily
from tests.integration.delivery_project import fake_writer
from tests.integration.test_daily import cli
from wade.cli.main import app
from wade.services import approval, ask, personal, repo_groups

project = test_daily.project


def test_shortlist_offers_scoped_evidence_without_a_model_or_checkout(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "tasks.md").write_text(
        "".join(f"## #{n:03d} Keep {n}\n\nBody {n}\n\n" for n in range(1, 16))
    )
    test_daily.git("add", "tasks.md")
    test_daily.git("commit", "-qm", "Seed the tracker")
    cli(
        "repo",
        "add",
        "--as",
        "api",
        "--provider",
        "markdown",
        "--tasks-file",
        "tasks.md",
        "--exclude-task",
        "005",
    )
    monkeypatch.chdir(Path.home())
    monkeypatch.setattr(AbstractAITool, "detect_installed", Mock(side_effect=AssertionError))
    raw = cli("ask", "--repo", "api", "--json")
    view = json.loads(raw)
    assert view["coverage"] and all(c["project"] == "api" for c in view["coverage"])
    assert view["omitted"] == 2 and len(view["candidates"]) == 12
    assert view["candidates"][0]["task_id"] == "001"
    assert "005" not in {c["task_id"] for c in view["candidates"]}
    assert "Body " not in raw and str(project) not in raw
    assert not (Path.home() / ".wade/ask").exists()
    assert "Unknown repository" in cli("ask", "--repo", "none", "--json", ok=False)
    cli("ask", "What now?", "--json", ok=False)
    cli("ask", "--offline", ok=False)


def test_the_first_read_respects_filters_and_leaves_notes_to_later_reads(project: Path) -> None:
    (project / "tasks.md").write_text("## #001 Private plans\n\nBody\n")
    cli("repo", "add", "--as", "api", "--provider", "markdown", "--tasks-file", "tasks.md")
    cli("park", "--next", "Run make in /srv/private")
    assert "/srv/private" in cli("next", "--json") + cli("status", "--json")
    raw = cli("ask", "--repo", "api", "--json")
    assert "Private plans" in raw and "Resume · parked checkout" in raw
    assert "/srv/private" not in raw
    # The same file is off limits to the exact reads that the assistant makes afterwards.
    cli("repo", "add", "--as", "api", "--exclude", "tasks.md")
    for command in ("ask", "status"):
        shown = cli(command, "--repo", "api", "--json")
        assert "Private plans" not in shown and "task file excluded" in shown


def test_clickup_shortlist_pairs_the_familiar_reference_with_the_native_id(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_daily.clickup(monkeypatch)
    test_daily.connect()
    row = test_daily.result("ask", "--repo", "client")["candidates"][0]
    assert row["task_id"] == "86Ab" and row["subject"].startswith("PAY-142 ·")


@pytest.mark.skipif(os.name != "posix", reason="POSIX foreground process groups")
def test_interrupt_is_scoped_to_the_assistant_and_has_a_shell_exit_status(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(project, monkeypatch, 'ps -o pgid= -p $$ > "$HOME/group"\nkill -INT $$')
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    result = CliRunner().invoke(app, ["ask", "--tool", "claude"])
    assert int((Path.home() / "group").read_text()) != os.getpgrp()
    assert result.exit_code == 130


def test_crossby_launch_in_current_checkout_and_in_place_reads(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "ISSUES.md").write_text("## #042 New alert\n")
    test_daily.git("add", "ISSUES.md")
    test_daily.git("commit", "-qm", "Seed the tracker")
    cli("repo", "add", "--as", "ui", "--provider", "markdown")
    fake_writer(project, monkeypatch, 'pwd > "$HOME/where"\nprintf "%s\\n" "$@" > "$HOME/args"')
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval, "confirm_action", lambda *_: True)
    cli("config", "ask", "--tool", "claude", "--model", "claude-sonnet-5.6", "--effort", "high")
    before = cli("config", "ask", "--json")
    assert json.loads(before)["default"] == {
        "tool": "claude",
        "model": "claude-sonnet-5.6",
        "effort": "high",
    }
    question = "What's blocking the UI?"
    cli("ask", "--repo", ".", "--model", "claude-opus-5.6", question)
    home = Path.home()
    root = project
    assert Path((home / "where").read_text().strip()).resolve() == root.resolve()
    args = (home / "args").read_text()
    assert "opus" in args and "high" in args and question in args
    scoped = repo_groups.bound_repository(personal.by_alias("ui")).repo
    assert f"ask --json --repo {scoped}" in args and "New alert" not in args
    assert f"Use --repo {scoped} for WADE tracker commands by default." in args
    assert not (root / ".agents/skills/wade-ask/SKILL.md").exists()
    skill = ask.personal_skills.ask_skill()
    assert skill in args and "ask --json\n" not in args
    assert question not in skill and "--repo ui" not in skill
    assert shlex.join([sys.executable, "-I", "-m", "wade"]) in skill
    assert cli("config", "ask", "--json") == before
    assert not (project / ".wade.yml").exists()
    monkeypatch.chdir(root)
    assert json.loads(cli("ask", "--json", "--repo", "ui"))["candidates"][0]["task_id"] == "042"


def test_linked_checkout_starts_idle_with_native_model_alias(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "ui")
    other = project.parent / "linked"
    test_daily.git("worktree", "add", "--detach", str(other), "HEAD")
    monkeypatch.chdir(other)
    fake_writer(other, monkeypatch, 'pwd > "$HOME/where"\nprintf "%s\\n" "$@" > "$HOME/args"')
    cli("ask", "--tool", "claude", "--model", "opus", "--effort", "high")
    assert Path((Path.home() / "where").read_text().strip()).resolve() == other.resolve()
    args = (Path.home() / "args").read_text().splitlines()
    assert "opus" in args and "high" in args
    assert "What should I do next and why?" not in args
    assert not (other / ".agents").exists()


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_native_session_can_read_dirty_work_and_an_external_file(
    project: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    other = project.parent / "work"
    test_daily.git("worktree", "add", "--detach", str(other), "HEAD")
    (other / "draft.txt").write_text("Dirty work")
    source = project.parent / "notes.txt"
    source.write_text("External notes")
    monkeypatch.setenv("SOURCE", str(source))
    fake_writer(
        other,
        monkeypatch,
        'cat draft.txt "$SOURCE" > "$HOME/draft"\nprintf "%s\\n" "$@" > "$HOME/args"',
    )
    if tool == "codex":
        (project.parent / "tools" / "claude").rename(project.parent / "tools" / "codex")
    cli("ask", "--tool", tool, "--worktree", str(other), "Draft a short update")
    assert "--sandbox" not in (Path.home() / "args").read_text().splitlines()
    assert (Path.home() / "draft").read_text() == "Dirty workExternal notes"
    assert not (other / ".agents").exists()


@pytest.mark.parametrize(
    ("tool", "question"), [("codex", ""), ("codex", "Draft a task"), ("copilot", "Draft a task")]
)
def test_all_repositories_keep_instructions_and_native_permissions(
    project: Path, monkeypatch: pytest.MonkeyPatch, tool: str, question: str
) -> None:
    cli("repo", "add", "--as", "ui")
    fake_writer(project, monkeypatch, 'printf "%s\\n" "$@" > "$HOME/args"')
    tools = project.parent / "tools"
    (tools / "claude").rename(tools / tool)
    cli("ask", "--tool", tool, "--all", *([question] if question else []))
    args = (Path.home() / "args").read_text()
    assert "ask --json" in args and str(project) in args
    assert args.count("Draft a task") == int(bool(question))
    assert "--sandbox" not in args.splitlines()


def test_the_earlier_name_and_saved_default_still_work(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "api")
    saved = {"tool": "claude", "model": "claude-sonnet-5.6", "effort": None}
    folder = Path.home() / ".wade/personal"
    (folder / "oracle.json").write_text(json.dumps(saved))
    assert json.loads(cli("config", "oracle", "--json"))["default"] == saved
    assert json.loads(cli("oracle", "--json"))["coverage"]
    assert "oracle" not in cli("--help") + cli("config", "--help")
    fake_writer(project, monkeypatch, "true")
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval, "confirm_action", lambda *_: True)
    cli("config", "ask", "--tool", "claude", "--effort", "high")
    assert json.loads(cli("config", "ask", "--json"))["default"]["effort"] == "high"
    assert json.loads((folder / "oracle.json").read_text()) == saved


def test_first_use_and_guarded_launch(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_writer(project, monkeypatch, 'echo ran > "$HOME/ran"')
    monkeypatch.setattr(approval, "can_confirm", lambda: False)
    assert "WADE_DECISION" in cli("config", "ask", "--tool", "claude", ok=False)
    cli("ask", "--tool", "claude")
    assert (Path.home() / "ran").exists()
    assert json.loads(cli("config", "ask", "--json"))["default"] is None
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval, "confirm_action", lambda *_: False)
    assert "Unknown repository" in cli("ask", "--repo", "absent", ok=False)
    result = CliRunner().invoke(app, ["ask"], input="claude\n")
    assert result.exit_code == 0 and "just once" in result.output
    assert json.loads(cli("config", "ask", "--json"))["default"] is None
    assert (Path.home() / "ran").exists()
    monkeypatch.setattr(approval, "confirm_action", lambda *_: True)
    result = CliRunner().invoke(app, ["ask"], input="claude\n")
    assert result.exit_code == 0, result.output
    assert (Path.home() / "ran").is_file()
    assert json.loads(cli("config", "ask", "--json"))["default"]["tool"] == "claude"


def test_first_use_picks_an_installed_tool_and_never_saves_a_one_off_model(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(project, monkeypatch, 'printf "%s\\n" "$@" > "$HOME/args"')
    monkeypatch.setattr(
        AbstractAITool, "detect_installed", lambda: [AIToolID.CODEX, AIToolID.CLAUDE]
    )
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    monkeypatch.setattr(approval, "confirm_action", lambda *_: True)
    result = CliRunner().invoke(app, ["ask", "--model", "claude-sonnet-5.6"], input="claude\n")
    assert result.exit_code == 0, (result.output, result.exception)
    # The native spelling is Crossby's responsibility (5.6 becomes 5-6).
    assert "claude-sonnet-5-6" in (Path.home() / "args").read_text().replace(".", "-")
    assert json.loads(cli("config", "ask", "--json"))["default"] == {
        "tool": "claude",
        "model": None,
        "effort": None,
    }


def test_tool_override_drops_incompatible_defaults_and_rejects_unavailable_tools(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_writer(project, monkeypatch, "exit 9")
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    default = ask.select(AIToolID.CODEX, "gpt-6.2-sol", "xhigh")
    choice = ask.select(AIToolID.CLAUDE, None, None, default)
    assert choice.model is None and choice.effort is None
    assert "Install" in cli("ask", "--tool", "codex", ok=False)
    assert "Unknown repository" in cli("ask", "--tool", "claude", "--repo", "bad", ok=False)
    assert not (Path.home() / ".wade/ask").exists()
    assert CliRunner().invoke(app, ["ask", "--tool", "claude"]).exit_code == 9
