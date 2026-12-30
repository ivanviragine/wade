"""Personal workflow in disposable homes and real independent Git repositories."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from crossby.hooks import parse_event
from typer.testing import CliRunner

from wade.cli.main import app
from wade.git.activity import locate
from wade.models.activity import Host
from wade.services import activity, continuity, personal, registration, reminders
from wade.services.observer import observe

runner = CliRunner()
since = datetime.now(UTC) - timedelta(days=1)


@pytest.fixture
def home(tmp_path: Path, tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "user home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    for var in ("CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(tmp_git_repo)
    monkeypatch.setattr(registration, "confirm_action", lambda *args: True)
    monkeypatch.setattr(
        "wade.services.personal_hooks.AbstractAITool.detect_installed",
        lambda: ["claude", "codex", "cursor"],
    )
    return path


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def cli(*args: str, success: bool = True) -> str:
    result = runner.invoke(app, list(args))
    assert (result.exit_code == 0) == success, (result.output, result.exception)
    return result.stdout if success else result.output


def events(alias: str = "client") -> list[activity.Evidence]:
    return activity.history(personal.by_alias(alias), since)


def test_personal_skill_invokes_same_cli_across_tools(home: Path) -> None:
    root = Path.cwd()
    tasks = root / "team.md"
    tasks.write_text("# Team\n\n## #001 Retry\n\n## #1 Other\n")
    before = git(root, "status", "--porcelain")
    output = cli("repo", "add", "--as", "team", "--provider", "markdown", "--tasks-file", "team.md")
    assert "Allow assistants to create tasks" not in output
    inventory = cli("repo", "list")
    commands = {}
    for host, prefix, sep in ((".claude", "/", ":"), (".agents", "$", ":"), (".cursor", "/", "-")):
        for intent in ("", "status", "today", "next", "standup", "ask"):
            directory = "wade" + ("-" + intent if intent else "")
            file = home / host / "skills" / directory / "SKILL.md"
            _, meta, body = file.read_text().split("---", 2)
            name = yaml.safe_load(meta)["name"]
            assert name == directory.replace("-", sep)
            if not intent:
                assert "start --json -- PAY-142" in body
                assert "config propose -" in body and "config clickup --json" in body
                assert "config apply ID" in body and "provider.status_aliases" in body
                assert (
                    "provider.status_rules" in body and "task sync" in body and "task move" in body
                )
                assert "reminders snooze" in body and "--pr 107 --apply -- PAY-142" in body
            assert prefix + name in output and prefix + name in inventory
            command = shlex.split(body.split("```sh\n")[1].split("\n")[0])
            args = [intent] if intent else []
            if intent == "ask":
                args.append("--json")
            if intent in ("", "ask"):
                assert "task create --repo ALIAS --preview --json" in body
                assert "task create --repo ALIAS --apply ID --json" in body
            if intent == "ask":
                usage = shlex.split(body.split("```sh\n")[2].split("\n")[0])
                assert usage[1:] == ["usage", "--json"] and Path(usage[0]).is_file()
            assert command == [sys.executable, "-I", "-m", "wade", *args]
            commands[host, intent] = command

    # A competing executable and a module in the checkout must never take over.
    fake = home / "bin"
    fake.mkdir()
    (fake / "wade").write_text("#!/bin/sh\nexit 17\n")
    (fake / "wade").chmod(0o755)
    (fake / "wade.py").write_text("raise SystemExit(17)")
    env = {
        **os.environ,
        "PATH": f"{fake}:/usr/bin:/bin",
        "PYTHONPATH": str(fake),
        "WADE_NO_UPDATE_CHECK": "1",
    }

    def invoke_skill(host: str, intent: str, *args: str) -> str:
        return subprocess.check_output(
            [*commands[host, intent], *args],
            text=True,
            env=env,
            timeout=15,
        )

    def facts(raw: str) -> object:
        # Each fresh invocation records its own observation time.
        return json.loads(
            raw,
            object_hook=lambda row: {
                k: v for k, v in row.items() if k not in ("at", "observed_at")
            },
        )

    invoke_skill(".agents", "", "link", "001")
    started = json.loads(invoke_skill(".cursor", "", "start", "--json", "--", "001"))
    assert started["task"]["key"]["task_id"] == "001"
    assert "paused" in invoke_skill(".agents", "", "reminders", "pause")
    assert "resumed" in invoke_skill(".claude", "", "reminders", "resume")
    invoke_skill(".agents", "", "park", "--next", "Check retry")
    cli("activity", "off")
    assert len(list(home.glob(".*/skills/wade*/SKILL.md"))) == 18
    assert facts(invoke_skill(".agents", "ask", "--offline")) == facts(
        cli("ask", "--json", "--offline")
    )
    assert "Check retry" in invoke_skill(".claude", "", "resume", "001")
    for host, intent in (
        (".cursor", "status"),
        (".claude", "today"),
        (".agents", "next"),
        (".cursor", "standup"),
    ):
        actual = invoke_skill(host, intent, "--offline", "--json")
        assert facts(actual) == facts(cli(intent, "--offline", "--json"))
    assert git(root, "status", "--porcelain") == before


def test_personal_skills_preserve_edits_and_survive_until_last_removal(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = Path.cwd().parent / "twin"
    git(Path.cwd(), "clone", "-q", str(Path.cwd()), str(other))
    existing = home / ".agents/skills/wade-today/SKILL.md"
    existing.parent.mkdir(parents=True)
    existing.write_text("mine")
    alt = home / "custom Claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(alt))
    output = cli("repo", "add", "--as", "one", "--no-hooks")
    assert existing.read_text() == "mine"
    assert "$wade:today" not in output and "$wade:next" in output
    assert "$wade:today" not in cli("repo", "list")
    assert not personal.registry().installed
    core = alt / "skills/wade/SKILL.md"
    edited = home / ".cursor/skills/wade-next/SKILL.md"
    edited.write_text("custom edit")
    assert not (home / ".claude").exists()
    original = core.stat().st_mtime_ns
    cli("repo", "add", str(other), "--as", "two")
    assert core.stat().st_mtime_ns == original
    assert edited.read_text() == "custom edit"
    core.write_text("replaced core")
    cli("repo", "add", str(other))
    assert not (alt / "skills/wade-status/SKILL.md").exists()
    assert "/wade:status" not in cli("repo", "list")
    cli("repo", "remove", "one")
    assert core.is_file()
    cli("repo", "remove", "two")
    assert core.read_text() == "replaced core"
    assert not (home / ".agents/skills/wade/SKILL.md").exists()
    assert edited.read_text() == "custom edit" and existing.read_text() == "mine"


def test_refresh_personal_skills_updates_the_approved_interpreter(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODEX_HOME", str(home / "Codex settings"))
    cli("repo", "add")
    file = home / ".agents/skills/wade-next/SKILL.md"
    assert sys.executable in file.read_text()
    updated = str(home / "new WADE's interpreter")
    monkeypatch.setattr(sys, "executable", updated)
    cli("repo", "add")
    for item in home.glob(".*/skills/wade*/SKILL.md"):
        assert shlex.quote(updated) in item.read_text()
    cursor = json.loads((home / ".cursor/hooks.json").read_text())
    assert cursor["version"] == 1
    for entries in cursor["hooks"].values():
        (handler,) = entries
        assert set(handler) == {"command", "timeout"}
        assert shlex.split(handler["command"])[0] == updated
    assert (home / "Codex settings/hooks.json").is_file()
    assert file.is_file()


def test_a_refresh_replaces_the_shortcut_from_before_the_rename(home: Path) -> None:
    cli("repo", "add")
    # An installation from before the rename recorded its own copy under the earlier name.
    state = personal.registry()
    installed = []
    for skills in state.skills:
        old = skills.directory / "wade-oracle/SKILL.md"
        old.parent.mkdir()
        old.write_text("earlier shortcut")
        digest = hashlib.sha256(old.read_bytes()).hexdigest()
        digests = {**skills.digests, "oracle": digest}
        installed.append(skills.model_copy(update={"digests": digests}))
    personal.save_registry(state.model_copy(update={"skills": tuple(installed)}))
    edited = home / ".cursor/skills/wade-oracle/SKILL.md"
    edited.write_text("my own version")
    cli("repo", "add")
    assert [file.read_text() for file in home.glob(".*/skills/wade-oracle/SKILL.md")] == [
        "my own version"
    ]
    assert len(list(home.glob(".*/skills/wade-ask/SKILL.md"))) == 3
    assert all("oracle" not in skills.digests for skills in personal.registry().skills)


def test_personal_skill_refusal_and_linked_directories(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as mock:
        mock.setattr(registration, "confirm_action", lambda *args: False)
        cli("repo", "add", success=False)
        assert not list(home.rglob("SKILL.md"))
    (home / ".claude").mkdir()
    (home / ".claude/skills").symlink_to(Path.cwd(), target_is_directory=True)
    conflict = home / ".agents/skills/wade/SKILL.md"
    conflict.parent.mkdir(parents=True)
    conflict.write_text("other skill")
    cli("repo", "add")
    assert not (Path.cwd() / "wade").exists()
    assert conflict.read_text() == "other skill"
    assert not (home / ".agents/skills/wade-status").exists()
    assert (home / ".cursor/skills/wade/SKILL.md").exists()


def test_temporarily_unreadable_skill_does_not_uninstall_shortcuts(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add")
    installed = personal.registry().skills
    before = {f: f.read_bytes() for f in home.glob(".*/skills/wade*/SKILL.md")}
    assert len(before) == 18

    def unavailable(*args: object) -> bytes:
        raise PermissionError("Unavailable")

    monkeypatch.setattr("wade.services.personal_skills._render", unavailable)
    cli("repo", "add")
    assert personal.registry().skills == installed
    assert all(file.read_bytes() == body for file, body in before.items())


def test_refresh_retires_only_owned_skills_after_a_profile_move(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "team")
    original = home / ".claude/skills"
    custom = original / "wade-today/SKILL.md"
    custom.write_text("private addition")
    moved = home / "personal Claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(moved))
    output = cli("repo", "add")
    assert (moved / "skills/wade/SKILL.md").is_file()
    assert output.count("/wade:today") == 1
    assert not (original / "wade/SKILL.md").exists()
    assert custom.read_text() == "private addition"
    assert {row.directory for row in personal.registry().skills if row.host == "claude"} == {
        moved / "skills"
    }

    # Switching to a user-managed symlink must never delete through it.
    current = moved / "skills"
    destination = home / "shared"
    current.rename(destination)
    current.symlink_to(destination, target_is_directory=True)
    cli("repo", "remove", "team")
    assert (destination / "wade/SKILL.md").exists()
    assert not personal.registry().skills


def test_unusable_skill_name_does_not_advertise_or_leave_orphan_shortcuts(home: Path) -> None:
    cli("repo", "add")
    for folder in home.glob(".*/skills/wade"):
        (folder / "SKILL.md").unlink()
        folder.rmdir()
        folder.write_text("file in place of folder")
    output = cli("repo", "add")
    assert not personal.registry().skills
    assert "Reload your tools to use installed skills" not in output
    assert not list(home.glob(".*/skills/wade*/SKILL.md"))
    assert (home / ".agents/skills/wade").read_text() == "file in place of folder"


def fire(host: Host, event: str, **fields: object) -> str | None:
    raw = {"cwd": str(Path.cwd()), "hook_event_name": event, **fields}
    return observe(host, parse_event(json.dumps(raw)))


def invoke(host: Host, name: str, checkout: Path, **data: object) -> str:
    install = next(i for i in personal.registry().installed if i.host == host)
    row = json.loads(install.file.read_text())["hooks"][name][-1]
    command = row["command"] if host == "cursor" else row["hooks"][0]["command"]
    args = shlex.split(command)
    assert args[0] == sys.executable and args[1:4] == ["-I", "-m", "wade.hooks.activity"]
    payload = json.dumps({"hook_event_name": name, **data})
    result = subprocess.run(
        args,
        input=payload,
        cwd=checkout,
        text=True,
        capture_output=True,
        timeout=5,
        check=True,
        env={**os.environ, "PATH": "/usr/bin:/bin", "PYTHONPATH": str(checkout)},
    )
    assert result.stderr == ""
    return result.stdout


def test_real_installed_hooks_across_tools_and_clones(home: Path) -> None:
    root = Path.cwd()
    initial = {
        "theme": "light",
        "hooks": {"PostToolUse": [{"hooks": [{"type": "command", "command": "original"}]}]},
    }
    target = home / ".claude/settings.json"
    target.parent.mkdir()
    target.write_text(json.dumps(initial))
    assert not (root / ".wade.yml").exists()
    cli("repo", "add", "--as", "client")
    original = target.read_bytes()
    cli("repo", "add")
    assert target.read_bytes() == original
    installed = json.loads(cli("repo", "list", "--json"))
    assert len(installed["projects"]) == 1
    assert {i["host"] for i in installed["installed"]} == {"claude", "codex", "cursor"}
    assert not (home / ".codex/config.toml").exists()
    assert git(root, "status", "--porcelain") == ""
    linked, clone = root.parent / "client topic", root.parent / "separate"
    git(root, "worktree", "add", "-qb", "topic", str(linked))
    git(root, "clone", "-q", str(root), str(clone))
    assert invoke("claude", "SessionStart", root, cwd=str(root)) == ""
    # WADE is installed only once per tool. A linked checkout added after enrollment works.
    assert (
        invoke(
            "claude",
            "PostToolUse",
            root,
            cwd=str(root),
            tool_name="Edit",
            tool_input={"file_path": str(linked / "notes.md"), "new_string": "DO-NOT-STORE"},
            tool_response={"success": True},
            session_id="PRIVATE-SESSION",
        )
        == ""
    )
    patch = (
        "*** Begin Patch\n*** Update File: old.py\n*** Move to: new.py\n"
        "@@\n-old\n+new\n*** Add File: other.py\n+SECRET-CONTENT\n*** End Patch"
    )
    for _ in range(2):
        assert (
            invoke(
                "codex",
                "PostToolUse",
                linked,
                cwd=str(linked),
                tool_name="apply_patch",
                tool_input={"input": patch},
                tool_response={"success": True},
                tool_use_id="patch-1",
            )
            == ""
        )
    for checkout in [clone, linked]:
        assert (
            invoke(
                "cursor",
                "afterFileEdit",
                checkout,
                workspace_roots=[str(checkout)],
                file_path="cursor.txt",
            )
            == ""
        )
    edits = [e for e in events() if e.kind == "edit"]
    assert len(edits) == 3
    assert all(e.location.path == linked and e.location.branch == "topic" for e in edits)
    assert [e.paths for e in edits] == [
        ("notes.md",),
        ("new.py", "old.py", "other.py"),
        ("cursor.txt",),
    ]
    stored = "\n".join(p.read_text() for p in (home / ".wade").rglob("*.json"))
    for secret in ("DO-NOT-STORE", "SECRET-CONTENT", "PRIVATE-SESSION", str(clone)):
        assert secret not in stored
    cli("repo", "remove", "client")
    assert json.loads(target.read_text()) == initial
    assert not personal.registry().projects
    assert list((home / ".wade/personal/activity").rglob("*.json"))
    assert not fire("claude", "SessionStart")


def test_hooks_do_not_block_or_treat_requests_as_success(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("repo", "add", "--as", "client")

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("An edit must not launch Git or a network client")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr("socket.socket.connect", forbidden)
    edit = {"tool_name": "Edit", "tool_input": {"file_path": "edited"}}
    for args in (
        {**edit, "tool_response": {"success": False}},
        {**edit, "tool_output": {"is_error": True}},
        {**edit, "tool_response": '{"exit_code":1}'},
        {**edit, "result_json": '{"success":false}', "success": True},
        {**edit, "result": [{"type": "text", "text": '{"isError":true}'}]},
        {**edit, "status": "denied"},
        {"tool_name": "Unknown", "tool_input": {"file_path": "unknown"}},
        {
            "tool_name": "apply_patch",
            "tool_input": {"input": "*** Update File: not-confirmed"},
        },
        {"tool_name": "Bash", "tool_input": {"command": "gh pr ready 19"}},
        {
            "tool_name": "Bash",
            "tool_input": {"command": "gh pr ready 19"},
            "tool_response": {"exit_code": 1},
        },
        {
            "tool_name": "Bash",
            "tool_input": {"command": "gh pr ready 19 || true"},
            "tool_response": {"exit_code": 0},
        },
    ):
        assert fire("claude", "PostToolUse", **args) is None
    assert fire("claude", "PreToolUse", **edit) is None
    assert (
        fire(
            "cursor", "afterFileEdit", cwd=None, workspace_roots=["/a", "/b"], file_path="ambiguous"
        )
        is None
    )
    assert not events()
    for i in range(20):
        assert (
            fire("claude", "PostToolUse", tool_name="Write", tool_input={"file_path": f"{i}.md"})
            is None
        )
    assert len(events()) == 20
    fire(
        "claude",
        "PostToolUse",
        tool_name="Bash",
        tool_input={"command": "gh pr ready 19"},
        tool_response={"exit_code": 0},
    )
    assert [e.pr for e in events() if e.kind == "pr_action"] == [19]


def test_startup_checkpoint_and_private_paths(home: Path) -> None:
    root = Path.cwd()
    (root / ".wade.yml").write_text("version: 3\nexclude:\n  paths: [private/**, .wade.yml]\n")
    cli("repo", "add", "--as", "client", "--exclude", "personal")
    for folder in ("private", "personal"):
        (root / folder).mkdir()
        (root / folder / "secret").touch()
        fire(
            "claude", "PostToolUse", tool_name="Write", tool_input={"file_path": folder + "/secret"}
        )
    assert not events()
    assert not invoke("codex", "SessionStart", root, cwd=str(root))
    (root / "visible").touch()
    assert "1 changed" in invoke("cursor", "sessionStart", root, workspace_roots=[str(root)])
    saved = continuity.park(root, next_action="test again")
    assert [p.path for p in saved.snapshot.changes] == ["visible"]
    assert "wade resume" in invoke("claude", "SessionStart", root, cwd=str(root))
    handoff = json.loads(cli("resume", "--repo", "client", "--json"))
    assert handoff["checkpoint"]["next_action"] == "test again"
    cli("repo", "add", "--exclude", "visible")
    assert "visible" not in cli("resume", "--repo", "client", "--json")
    assert "secret" not in "\n".join(p.read_text() for p in (home / ".wade").rglob("*.json"))
    git(root, "switch", "-qc", "another")
    assert not fire("claude", "SessionStart")


def test_shared_hooks_machine_and_project_controls(home: Path) -> None:
    first, second = Path.cwd(), Path.cwd().parent / "second"
    git(first, "clone", "-q", str(first), str(second))
    cli("repo", "add", "--as", "client", "--no-hooks")
    assert not personal.registry().installed
    cli("repo", "add", str(second), "--as", "other")
    assert "another" in cli("repo", "add", str(second), "--as", "client", success=False)
    edit = {"tool_name": "Edit", "tool_input": {"file_path": "test.py"}}
    fire("claude", "PostToolUse", **edit)
    assert not events()
    cli("activity", "on", "--repo", "client")
    fire("claude", "PostToolUse", **edit)
    assert len(events()) == 1
    cli("activity", "off", "--repo", "client")
    assert personal.registry().installed
    cli("repo", "add")
    fire("claude", "PostToolUse", **edit, tool_use_id="2")
    fire("claude", "PostToolUse", **edit, cwd=str(second))
    assert len(events()) == len(events("other")) == 1
    cli("activity", "off")
    assert not personal.registry().installed
    fire("claude", "PostToolUse", **edit, cwd=str(second), tool_use_id="3")
    assert len(events("other")) == 1
    cli("activity", "on")
    assert not personal.by_alias("client").hooks
    assert personal.by_alias("other").hooks
    cli("repo", "remove", "other")
    assert not personal.registry().installed


def test_commit_times_dry_run_stop_and_repeated_import(home: Path) -> None:
    root = Path.cwd()
    cli("repo", "add", "--as", "client")
    preview = json.loads(cli("activity", "sync", "--dry-run", "--json"))
    assert len(preview["events"]) == 1
    assert not events()
    before = git(root, "rev-parse", "HEAD")
    when = git(root, "log", "-1", "--format=%ct")
    result = json.loads(cli("activity", "sync", "--json"))
    assert result["events"] == preview["events"]
    assert len(events()) == 1 and events()[0].location.head == before
    assert int(events()[0].at.timestamp()) == int(when)
    assert not json.loads(cli("activity", "sync", "--json"))["events"]
    # A different developer's change is visible to Git but isn't our activity.
    git(root, "config", "user.email", "other@example.com")
    (root / "other").touch()
    git(root, "add", "other")
    git(root, "commit", "-qm", "another person")
    git(root, "config", "user.email", "test@test.com")
    git(root, "commit", "--allow-empty", "-qm", "empty")
    (root / "two\nlines").touch()
    git(root, "add", "two\nlines")
    git(root, "commit", "-qm", "PRIVATE-COMMIT-MESSAGE")
    assert json.loads(invoke("codex", "Stop", root, cwd=str(root), session_id="one")) == {
        "continue": True
    }
    commits = [e for e in events() if e.kind == "commit"]
    assert len(commits) == 2
    assert {e.paths for e in commits} == {("README.md",), ("two\nlines",)}
    assert not json.loads(cli("activity", "sync", "--json"))["events"]
    assert all(
        "PRIVATE-COMMIT-MESSAGE" not in p.read_text() for p in (home / ".wade").rglob("*.json")
    )


def test_refusal_or_broken_host_file_preserves_settings(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = home / ".claude/settings.json"
    broken.parent.mkdir()
    broken.write_text("{")
    codex = home / ".codex/config.toml"
    codex.parent.mkdir()
    codex.write_text("[features]\nhooks = false\n")
    with monkeypatch.context() as mock:
        mock.setattr(registration, "confirm_action", lambda *args: False)
        cli("repo", "add", success=False)
        assert not personal.registry().projects
    cli("repo", "add", "--as", "client")
    assert broken.read_text() == "{"
    assert [i.host for i in personal.registry().installed] == ["cursor"]
    assert "false" in codex.read_text()
    path = home / ".cursor/hooks.json"
    data = json.loads(path.read_text())
    data["hooks"]["afterFileEdit"][0]["timeout"] = 2
    path.write_text(json.dumps(data))
    cli("repo", "add")
    assert len(json.loads(path.read_text())["hooks"]["afterFileEdit"]) == 1
    cli("repo", "remove", "client")
    assert json.loads(path.read_text())["hooks"]["afterFileEdit"][0]["timeout"] == 2


@pytest.mark.parametrize("during_removal", [False, True])
def test_duplicate_host_settings_survive_registration(home: Path, during_removal: bool) -> None:
    settings = home / ".claude/settings.json"
    if during_removal:
        cli("repo", "add", "--as", "client")
        existing = settings.read_text()
    else:
        settings.parent.mkdir()
        existing = '{"hooks": {"Stop": []}}'
    # The host may ignore one entry, but WADE cannot decide which one to delete.
    original = '{"hooks": {"SessionStart": []},' + existing[1:]
    settings.write_text(original)
    command = ["repo", "remove", "client"] if during_removal else ["repo", "add", "--as", "client"]
    result = runner.invoke(app, command)
    assert result.exit_code == 0, result.output
    assert "Duplicate JSON keys" in result.stderr
    assert str(settings) in result.stderr
    assert settings.read_text() == original
    expected = {"claude"} if during_removal else {"codex", "cursor"}
    assert {row.host for row in personal.registry().installed} == expected


def test_excluded_branch_and_nested_clone(home: Path) -> None:
    root = Path.cwd()
    nested = root / "embedded"
    git(root, "clone", "-q", str(root), str(nested))
    (root / ".wade.yml").write_text("version: 3\nexclude: {branches: ['private/*']}\n")
    cli("repo", "add", "--as", "client")
    assert locate(nested).path == nested
    fire("claude", "PostToolUse", tool_name="Write", tool_input={"file_path": "embedded/inner"})
    git(root, "switch", "-qc", "private/spike")
    fire("claude", "PostToolUse", tool_name="Write", tool_input={"file_path": "ignored"})
    assert not fire("claude", "SessionStart")
    assert not events()
    cli("park", success=False)


def test_patch_line_endings_keep_exclusions_and_edits_in_their_project(home: Path) -> None:
    cli("repo", "add", "--as", "client", "--exclude", "*.env")
    patch = (
        "*** Begin Patch\r\n*** Add File: secret.env\r\n+x\r\n"
        "*** Update File: visible\r\n*** End Patch\r\n"
    )
    cli("repo", "add", "--exclude", "*.env\n", success=False)
    fire(
        "codex",
        "PostToolUse",
        tool_name="apply_patch",
        tool_input={"input": patch},
        tool_output={"exit_code": 0},
    )
    fire(
        "codex",
        "PostToolUse",
        tool_name="apply_patch",
        cwd="relative",
        tool_input={"input": "*** Add File: uncertain", "workdir": "."},
        tool_response={"success": True},
    )
    assert [event.paths for event in events()] == [("visible",)]
    assert "secret.env" not in "".join(p.read_text() for p in (home / ".wade").rglob("*.json"))


@pytest.mark.parametrize("host", ["claude", "codex"])
@pytest.mark.parametrize("move", [False, True])
def test_refresh_names_old_hooks_in_place_and_keeps_other_handlers(
    home: Path, monkeypatch: pytest.MonkeyPatch, host: str, move: bool
) -> None:
    folder = home / "Codex settings"
    folder.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(folder))
    config = folder / "config.toml"
    config.write_text("[features]\nhooks = true\n")
    with monkeypatch.context() as old:
        if move:
            old.setattr(sys, "executable", str(home / "old WADE's python"))
        cli("repo", "add")
    path = folder / "hooks.json" if host == "codex" else home / ".claude/settings.json"
    settings = json.loads(path.read_text())
    labels = {
        "SessionStart": "WADE · Loading workspace context",
        "PostToolUse": "WADE · Recording activity",
        "Stop": "WADE · Checking task updates",
    }
    assert set(settings["hooks"]) == set(labels)
    first = {"hooks": [{"type": "command", "command": "before"}]}
    last = {"hooks": [{"type": "command", "command": "after"}]}
    settings["description"] = "my settings"
    for event, entries in settings["hooks"].items():
        (row,) = entries
        assert row["hooks"][0].pop("statusMessage") == labels[event]
        # Simulate a pre-label registration and a duplicate from an earlier setup.
        entries[:] = [first, row, row, last]
    path.write_text(json.dumps(settings))
    assert "Settings → Hooks or /hooks" in cli("activity", "on")
    refreshed = json.loads(path.read_text())
    assert refreshed["description"] == "my settings"
    assert config.read_text() == "[features]\nhooks = true\n"
    installed = next(i for i in personal.registry().installed if i.host == host)
    assert shlex.split(installed.command)[0] == sys.executable
    for event, entries in refreshed["hooks"].items():
        before, row, after = entries
        assert (before, after) == (first, last)
        (handler,) = row["hooks"]
        assert handler["statusMessage"] == labels[event]
        assert shlex.split(handler["command"])[0] == sys.executable
        assert row.get("matcher") == (installed.post_matcher if event == "PostToolUse" else None)
    before_refresh = path.stat().st_ino
    cli("repo", "add")
    assert path.stat().st_ino == before_refresh
    cli("activity", "off")
    assert json.loads(path.read_text())["hooks"] == {event: [first, last] for event in labels}


@pytest.mark.parametrize("settings_path", [".codex/hooks.json", ".claude/settings.json"])
def test_opt_out_removes_legacy_rows_but_never_claims_a_custom_label(
    home: Path, settings_path: str
) -> None:
    cli("repo", "add")
    path = home / settings_path
    settings = json.loads(path.read_text())
    for entries in settings["hooks"].values():
        entries[0]["hooks"][0].pop("statusMessage", None)
    custom = settings["hooks"]["Stop"]
    custom[0]["hooks"][0]["statusMessage"] = "My own command"
    original = json.dumps(settings)
    path.write_text(original)
    result = runner.invoke(app, ["activity", "on"])
    assert "modified WADE hook" in result.stderr
    assert path.read_text() == original
    cli("activity", "off")
    assert json.loads(path.read_text()) == {"hooks": {"Stop": custom}}


def test_manual_enrollment_leaves_existing_hooks_alone_and_updates_preserve_ownership(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path.cwd()
    other = root.parent / "other"
    git(root, "clone", "-q", str(root), str(other))
    cli("repo", "add", "--as", "client")
    path = home / ".codex/hooks.json"
    data = json.loads(path.read_text())
    del data["hooks"]["Stop"]
    path.write_text(json.dumps(data))
    before = path.read_bytes()
    output = cli("repo", "add", str(other), "--as", "manual", "--no-hooks")
    assert str(path) not in output
    assert path.read_bytes() == before
    monkeypatch.setattr("wade.services.personal_hooks.SHELL_TOOL_NAMES", frozenset({"new_shell"}))
    cli("repo", "add")
    rows = json.loads(path.read_text())["hooks"]
    assert "new_shell" in rows["PostToolUse"][0]["matcher"]
    assert len(rows["PostToolUse"]) == len(rows["Stop"]) == 1
    cli("activity", "off")
    assert not json.loads(path.read_text())["hooks"]


@pytest.mark.parametrize("layout", ["separate", "submodule"])
def test_gitfile_registration_tracks_only_the_verified_root_and_its_worktrees(
    home: Path, layout: str
) -> None:
    parent = Path.cwd()
    component = parent / "component"
    if layout == "separate":
        git(
            parent,
            "clone",
            "-q",
            "--separate-git-dir",
            str(home / "metadata"),
            str(parent),
            str(component),
        )
    else:
        git(
            parent,
            "-c",
            "protocol.file.allow=always",
            "submodule",
            "add",
            "-q",
            str(parent),
            "component",
        )
    git(component, "config", "user.email", "test@test.com")
    twin = home / "linked checkout"
    git(component, "worktree", "add", "-qb", "topic", str(twin))
    # Standalone handoffs must honor exclusions even before registration.
    settings = component / ".wade.yml"
    settings.write_text("version: 3\nexclude: {paths: [private.txt]}\n")
    (component / "private.txt").touch()
    (component / "public.txt").touch()
    saved = continuity.park(component, next_action="verify")
    assert "public.txt" in saved.model_dump_json()
    (file,) = (home / ".wade/personal/checkpoints").glob("*/*.json")
    assert "private.txt" not in file.read_text()
    settings.write_text("version: 3\nexclude: {paths: ['*.txt']}\n")
    assert "public.txt" not in continuity.resume(component).model_dump_json()
    settings.write_text("version: 3\nexclude: {branches: ['*']}\n")
    with pytest.raises(continuity.ContinuityError, match="excluded"):
        continuity.park(component)
    assert not continuity.checkpoints(saved.snapshot.checkout.common_dir)
    settings.write_text("version: 3\nexclude: {paths: [private.txt]}\n")
    cli("repo", "add", "--as", "parent")
    edit = {"tool_name": "Write", "tool_input": {"file_path": "component/changed"}}
    fire("claude", "PostToolUse", **edit)
    assert not events("parent")
    cli("repo", "add", str(component), "--as", "client")
    cli("repo", "add", str(twin))
    project = personal.by_alias("client")
    assert project.root == component
    assert len(personal.registry().projects) == 2
    fire("claude", "PostToolUse", **edit)
    fire("cursor", "afterFileEdit", cwd=str(twin), file_path="work")
    # A file pointing to the same metadata outside the registered checkout
    # has no Git backlink proving that it is one of its worktrees.
    copy = home / "copy"
    copy.mkdir()
    (copy / ".git").write_text(f"gitdir: {project.common_dir}\n")
    fire("cursor", "afterFileEdit", cwd=str(copy), file_path="unrelated")
    assert [e.location.path for e in events()] == [component, twin]
    assert not events("parent")
    imported = json.loads(cli("activity", "sync", "--repo", "client", "--json"))
    assert not imported["notices"]
    assert len(imported["events"]) == 1
    assert imported["events"][0]["location"]["path"] == str(component)


def test_parallel_callbacks_preserve_each_change_once(home: Path) -> None:
    cli("repo", "add", "--as", "client")

    def write(index: int) -> None:
        fire(
            "claude",
            "PostToolUse",
            tool_name="Write",
            tool_input={"file_path": f"{index}.txt"},
            tool_use_id=index,
        )

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(write, [*range(10), *range(10)]))
    assert len(events()) == 10
    assert {e.paths[0] for e in events()} == {f"{i}.txt" for i in range(10)}


def test_pr_refresh_requires_a_successful_action_in_this_repo(home: Path) -> None:
    root = Path.cwd()
    git(root, "remote", "add", "origin", "git@github.com:org/client.git")
    cli("repo", "add", "--as", "client")
    for name, status in (("client", 1), ("foreign", 0), ("client", 0)):
        invoke(
            "cursor",
            "afterShellExecution",
            root,
            workspace_roots=[str(root)],
            command="gh pr create",
            exit_code=status,
            output=f"https://github.com/org/{name}/pull/23",
        )
    fire(
        "claude",
        "PostToolUse",
        tool_name="mcp__github__create_pull_request",
        tool_response=[
            {"type": "text", "text": json.dumps({"url": "https://github.com/org/client/pull/24"})}
        ],
    )
    fire(
        "claude",
        "PostToolUse",
        tool_name="Bash",
        tool_input={"command": "gh pr create --fill"},
        tool_response={"stdout": "https://github.com/org/client/pull/25\n"},
    )
    fire(
        "claude",
        "PostToolUse",
        tool_name="Read",
        tool_input={"command": "gh pr merge 26"},
        tool_response={"success": True},
    )
    # A PR can be returned with merged=false when creation or a draft
    # transition succeeds. A title edit is unrelated to task status.
    for number, change in ((27, {"draft": False}), (32, {"title": "renamed"})):
        fire(
            "cursor",
            "afterMCPExecution",
            toolName="update_pull_request",
            toolInput=change,
            result_json=json.dumps(
                {"merged": False, "html_url": f"https://github.com/org/client/pull/{number}"}
            ),
        )
    for command in (
        "gh pr ready https://github.com/org/client/pull/28",
        "gh pr ready https://github.com/other/client/pull/29",
        "gh pr merge 30 --disable-auto",
        "gh pr merge 31 --auto",
    ):
        fire(
            "claude",
            "PostToolUse",
            tool_name="Bash",
            tool_input={"command": command},
            tool_response={"interrupted": False, "stdout": "", "stderr": ""},
        )
    assert [(e.kind, e.pr) for e in events()] == [
        ("pr_action", 23),
        ("pr_action", 24),
        ("pr_action", 25),
        ("pr_action", 27),
        ("pr_action", 28),
    ]


def test_github_connector_events_reach_the_installed_codex_hook(home: Path) -> None:
    root = Path.cwd()
    git(root, "remote", "add", "origin", "https://github.com/org/client.git")
    cli("repo", "add", "--as", "client")
    settings = json.loads((home / ".codex/hooks.json").read_text())
    matcher = settings["hooks"]["PostToolUse"][0]["matcher"]
    prefix = "mcp__codex_apps__github_"
    data = {"repository_full_name": "org/client", "pr_number": 107}
    snapshot = {"url": "https://github.com/org/client/pull/107", "merged": False}
    for tool, result, failed in (
        ("create_pull_request", snapshot, False),
        ("mark_pull_request_ready_for_review", dict(snapshot, draft=False), False),
        ("convert_pull_request_to_draft", dict(snapshot, draft=True), False),
        ("merge_pull_request", {"merged": True}, True),
        ("merge_pull_request", {"merged": True}, False),
    ):
        assert re.fullmatch(matcher, prefix + tool)
        assert not fire(
            "codex",
            "PostToolUse",
            tool_name=prefix + tool,
            tool_use_id=f"{tool}-{failed}",
            tool_input=data,
            tool_response={"isError": failed, "structuredContent": result},
        )
    assert [e.pr for e in events() if e.pr] == [107] * 4


def test_no_piped_approval_and_no_hook_effect_for_an_unregistered_repo(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from wade.services.approval import confirm_action

    monkeypatch.setattr(registration, "confirm_action", confirm_action)
    command = runner.invoke(app, ["repo", "add", "--as", "test"], input="y\n")
    assert command.exit_code == 1
    assert "WADE_DECISION" in command.output
    personal = home / ".wade/personal"
    files = {p: p.read_bytes() for p in personal.rglob("*") if p.is_file()}
    assert files and all(p.parent.name == "decisions" for p in files)
    fire("claude", "PostToolUse", tool_name="Write", tool_input={"file_path": "secret.txt"})
    assert {p: p.read_bytes() for p in personal.rglob("*") if p.is_file()} == files


def test_git_style_globs_apply_to_all_evidence_including_root_files(home: Path) -> None:
    root = Path.cwd()
    settings = root / ".wade.yml"
    settings.write_text("version: 3\nexclude: {paths: ['src/**/*.gen.py']}\n")
    (root / "src").mkdir()
    (root / "src/generated.gen.py").touch()
    assert "generated.gen.py" not in cli("park", "--json")
    cli("repo", "add", "--as", "client", "--exclude", "**/secret.env")
    files = ["secret.env", "src/secret.env", "src/generated.gen.py", "src/ok.py"]
    for name in files:
        (root / name).touch()
        fire("claude", "PostToolUse", tool_name="Edit", tool_input={"file_path": name})
    git(root, "add", *files)
    git(root, "commit", "-qm", "private and public")
    preview = cli("activity", "sync", "--dry-run", "--json")
    assert "secret.env" not in preview and "generated.gen.py" not in preview
    assert "src/ok.py" in preview
    assert [event.paths for event in events()] == [("src/ok.py",)]
    cli("repo", "add", "--exclude", "!secret.env", success=False)
    settings.write_text("version: 3\nexclude: {paths: ['!secret.env']}\n")
    assert "cannot verify" in cli("park", success=False)
    settings.write_text("")
    assert "cannot verify" in cli("park", success=False)
    settings.write_text("version: 3\nexclude:\n")
    assert "secret.env" not in cli("park", "--json")


def test_changing_exclusions_hides_only_that_branch(home: Path) -> None:
    root = Path.cwd()
    cli("repo", "add", "--as", "client")
    git(root, "switch", "-qc", "public")
    continuity.park(root, next_action="public")
    git(root, "switch", "-qc", "private")
    continuity.park(root, next_action="private")
    (root / ".wade.yml").write_text("version: 3\nexclude: {branches: [private]}\n")
    saved = continuity.checkpoints(personal.by_alias("client").common_dir)
    assert [item.next_action for item in saved] == ["public"]
    handoff = json.loads(cli("resume", "--branch", "public", "--json"))
    assert handoff["current"] is None and handoff["checkpoint"]["next_action"] == "public"


def test_one_bad_worktree_does_not_drop_the_rest_of_a_patch(home: Path) -> None:
    root = Path.cwd()
    cli("repo", "add", "--as", "client")
    bad = root / "broken"
    (bad / ".git").mkdir(parents=True)
    patch = "*** Begin Patch\n*** Add File: broken/a\n+x\n*** Add File: b\n+y\n*** End Patch"
    fire(
        "codex",
        "PostToolUse",
        tool_name="apply_patch",
        tool_input={"command": patch},
        tool_output={"metadata": {"exit_code": 0}},
    )
    assert [event.paths for event in events()] == [("b",)]


def test_large_commit_retains_attribution_and_matches_preview(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path.cwd()
    cli("repo", "add", "--as", "client")
    for index in range(140):
        (root / f"generated-artifact-{'x' * 180}-{index}.txt").touch()
    git(root, "add", ".")
    git(root, "commit", "-qm", "many files")
    monkeypatch.setattr(activity.safe_state, "MAX_STATE_FILE_BYTES", 2048)
    preview = json.loads(cli("activity", "sync", "--dry-run", "--json"))
    imported = json.loads(cli("activity", "sync", "--json"))
    assert preview["events"] == imported["events"]
    assert len(imported["events"]) == 2 and not imported["notices"]
    (sample,) = [event for event in events() if event.partial]
    assert 0 < len(sample.paths) < 10
    assert len(sample.model_dump_json().encode()) <= 2048


def test_partial_history_reports_unreadable_days_and_retains_other_evidence(home: Path) -> None:
    cli("repo", "add", "--as", "client")
    fire("claude", "PostToolUse", tool_name="Edit", tool_input={"file_path": "kept"})
    day = next((home / ".wade/personal/activity").rglob("*.json")).parent
    (day / "failed.json").write_text("{")
    yesterday = day.parent / since.date().isoformat()
    yesterday.symlink_to(home)
    notices: list[str] = []
    items = activity.history(personal.by_alias("client"), since, notices=notices)
    assert [e.paths for e in items] == [("kept",)]
    assert len(notices) == 2
    assert any("cannot read" in message for message in notices)
    assert any("incomplete" in message for message in notices)


def test_malformed_hook_status_is_not_a_command_receipt(home: Path) -> None:
    cli("repo", "add", "--as", "client")
    for command, exit_code in (("gh pr merge 7", False), ("gh pr edit 8 '", 0)):
        fire(
            "claude",
            "PostToolUse",
            tool_name="Bash",
            tool_input={"command": command},
            tool_response={"exit_code": exit_code},
        )
    assert not events()
    git(Path.cwd(), "remote", "add", "origin", "https://github.com/acme/client")
    fire(
        "codex",
        "PostToolUse",
        tool_name="Bash",
        tool_input={"command": "gh pr create"},
        tool_response=None,
        tool_output={"stdout": "https://github.com/acme/client/pull/51"},
    )
    assert [event.pr for event in events()] == [51]


def test_hook_matching_and_nested_results_in_an_unconfigured_repo(home: Path) -> None:
    root = Path.cwd()
    git(root, "remote", "add", "origin", "https://github.com/acme/client")
    cli("repo", "add", "--as", "client")
    settings = json.loads((home / ".codex/hooks.json").read_text())
    matcher = settings["hooks"]["PostToolUse"][0]["matcher"]
    for name in ("exec_command", "shell", "Bash", "mcp__github__create_pull_request"):
        assert re.fullmatch(matcher, name)
    assert not re.fullmatch(matcher, "Read")
    invoke(
        "codex",
        "PostToolUse",
        root,
        cwd=str(root),
        tool_name="exec_command",
        tool_input={"cmd": "gh pr merge --squash 19"},
        tool_output='{"exit_code":0}',
    )
    url = "https://github.com/acme/client/pull/"
    for output, code, result in (
        (f"warning\n{url}20\n", 0, None),
        (f"{url}21\n{url}22", 0, None),
        (f"{url}23\n", 0, '{"success":false}'),
        (f"Could not create a PR\n{url}24", None, None),
    ):
        fire(
            "cursor",
            "afterShellExecution",
            command="gh pr create",
            output=output,
            exit_code=code,
            result_json=result,
        )
    fire(
        "codex",
        "PostToolUse",
        tool_name="apply_patch",
        tool_input={"input": "*** Update File: edited.py"},
        tool_output='{"exit_code":0}',
    )
    assert [(event.pr, event.paths) for event in events()] == [
        (19, ()),
        (20, ()),
        (None, ("edited.py",)),
    ]


@pytest.mark.parametrize("tool", ["claude", "codex", "cursor"])
def test_pr_reminder_in_the_installed_tool(
    home: Path, monkeypatch: pytest.MonkeyPatch, tool: Host
) -> None:
    from tests.integration.test_daily import ORIGIN, clickup, connect, github, pull

    root = Path.cwd()
    git(root, "remote", "add", "origin", ORIGIN)
    git(root, "switch", "-qc", "fix/retry")
    request = clickup(monkeypatch, status="In Progress")
    fetch = github(monkeypatch, [pull(isDraft=True)])
    connect()
    cli("start", "PAY-142")
    request.reset_mock()
    fetch.reset_mock()
    fields = {"cwd": str(root), "session_id": "private-session-name"}
    if tool == "cursor":
        msg = invoke(
            tool, "afterShellExecution", root, **fields, command="gh pr ready 107", exit_code=0
        )
    else:
        msg = invoke(
            tool,
            "PostToolUse",
            root,
            **fields,
            tool_name="Bash" if tool == "claude" else "exec_command",
            tool_input={"command": "gh pr ready"}
            if tool == "claude"
            else {"cmd": "gh pr ready 107"},
            tool_response={"exit_code": 0},
        )
    stop = "stop" if tool == "cursor" else "Stop"
    finished = json.loads(invoke(tool, stop, root, **fields))
    if tool == "claude":
        assert "PR #107" in json.loads(msg)["hookSpecificOutput"]["additionalContext"]
        assert finished == {"continue": True}
    elif tool == "cursor":
        assert not msg and "PR #107" in finished["followup_message"]
    else:
        assert not msg and finished["decision"] == "block" and "PR #107" in finished["reason"]
    assert json.loads(invoke(tool, stop, root, **fields)) == {"continue": True}
    assert json.loads(invoke(tool, stop, root, **fields, stop_hook_active=True)) == {
        "continue": True
    }
    assert "private-session-name" not in "".join(
        f.read_text() for f in (home / ".wade").rglob("*.json")
    )
    assert not fetch.called and not request.called

    github(monkeypatch, [pull()])
    assert "In Review" in cli("status")
    place = locate(root)
    assert place
    project = personal.by_alias("client")
    now = datetime.now(UTC)

    def remind(minutes: int) -> str | None:
        return reminders.check(
            project, place, f"{tool}:private-session-name", now + timedelta(minutes=minutes)
        )

    assert not remind(29)
    assert "PR #107" in (remind(31) or "")
    assert not remind(50)
    cli("task", "update", "PAY-142", "--status", "In Review", "--dismiss")
    cli("link", "PAY-142")
    assert not json.loads(cli("status", "--json"))["work"][0]["suggestion"]
    assert not remind(65)
    assert "No pending" in cli("reminders")


@pytest.mark.parametrize("with_call_id", [True, False])
def test_merge_after_ready_gets_a_new_reminder(
    home: Path, monkeypatch: pytest.MonkeyPatch, with_call_id: bool
) -> None:
    from tests.integration.test_daily import ORIGIN, clickup, connect, github, pull

    root = Path.cwd()
    git(root, "remote", "add", "origin", ORIGIN)
    git(root, "switch", "-qc", "fix/retry")
    clickup(monkeypatch, status="In Progress")
    github(monkeypatch, [pull(isDraft=True)])
    connect()
    cli("start", "PAY-142")

    def action(name: str) -> str | None:
        return fire(
            "claude",
            "PostToolUse",
            tool_name="Bash",
            tool_input={"command": f"gh pr {name} 107"},
            tool_use_id=name if with_call_id else None,
            tool_response={"exit_code": 0},
        )

    assert "PR #107" in (action("ready") or "")
    assert not action("ready")
    assert "PR #107" in (action("merge") or "")
    assert not action("merge")
    assert not fire("claude", "Stop")
    assert [e.pr for e in events() if e.pr] == [107, 107]


def test_first_commit_after_a_mid_session_switch_counts_but_a_checkout_does_not(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.integration.test_daily import clickup, connect

    root = Path.cwd()
    clickup(monkeypatch)
    connect()
    assert not fire("codex", "SessionStart")
    git(root, "switch", "-qc", "inherited")
    assert not fire("codex", "Stop")
    git(root, "switch", "-qc", "working")
    (root / "one").touch()
    git(root, "add", "one")
    git(root, "commit", "-qm", "fix: remember the first commit")
    assert "without a linked task" in (fire("codex", "Stop") or "")
    assert not fire("codex", "Stop")


def test_first_stop_skips_inherited_history_and_a_new_commit_counts(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.integration.test_daily import clickup, connect

    root = Path.cwd()
    (root / "peer").touch()
    git(root, "add", "peer")
    git(root, "-c", "user.email=peer@example.com", "commit", "-qm", "feat: another contributor")
    git(root, "switch", "-qc", "new")
    clickup(monkeypatch)
    connect()
    assert not fire("codex", "SessionStart")
    assert not fire("codex", "Stop")
    (root / "change").touch()
    git(root, "add", "change")
    git(root, "commit", "-qm", "fix: retry")
    cli("activity", "sync", "--repo", "client")
    assert "without a linked task" in (fire("codex", "Stop") or "")
    cli("reminders", "snooze", "2h", "--branch")
    (root / "next").touch()
    assert not fire("claude", "SessionStart")
    assert [e for e in events() if e.kind == "commit" and "change" in e.paths]


def test_unrelated_pr_does_not_keep_reminding_and_a_broken_cache_preserves_the_briefing(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.integration.test_daily import ORIGIN, clickup, connect, github, pull

    root = Path.cwd()
    git(root, "remote", "add", "origin", ORIGIN)
    clickup(monkeypatch, status="In Progress")
    github(monkeypatch, [pull(201, headRefName="elsewhere")])
    connect()
    cli("link", "PAY-142")
    [saved] = (home / ".wade" / "personal" / "links").glob("*/*.json")
    saved.with_name("broken.json").write_text("not valid")
    note = fire(
        "claude",
        "PostToolUse",
        tool_name="Bash",
        tool_input={"command": "gh pr merge 201"},
        tool_response={"exit_code": 0},
    )
    assert "PR #201" in (note or "")
    place = locate(root)
    assert place
    project = personal.by_alias("client")
    assert not reminders.check(project, place, "other", datetime.now(UTC) + timedelta(hours=1))
    cli("status")
    assert "No pending" in cli("reminders")
    cli("park", "--next", "Try again tomorrow")
    [cache] = (home / ".wade" / "personal" / "reminders").glob("*/*.json")
    cache.write_text("partial")
    assert "wade resume" in (fire("claude", "SessionStart") or "")
    assert json.loads(invoke("codex", "Stop", root, cwd=str(root))) == {"continue": True}


@pytest.mark.parametrize("muted", [True, False])
def test_pr_merge_on_another_branch_and_mcp_scope(
    home: Path, monkeypatch: pytest.MonkeyPatch, muted: bool
) -> None:
    from tests.integration.test_daily import ORIGIN, clickup, connect, github, pull

    root = Path.cwd()
    git(root, "remote", "add", "origin", ORIGIN)
    git(root, "switch", "-qc", "retry")
    clickup(monkeypatch, status="In Review")
    opened = pull()
    github(monkeypatch, [opened])
    connect()
    cli("start", "PAY-142")
    if muted:
        cli("reminders", "snooze", "2h", "--branch")
    git(root, "switch", "-q", "-")
    git(root, "branch", "-D", "retry")
    for repo, merged in (("elsewhere", True), ("client", False), ("client", True)):
        assert not fire(
            "codex",
            "PostToolUse",
            tool_name="mcp__github__merge_pull_request",
            tool_input={"owner": "Acme", "repo": repo, "pullNumber": 107},
            tool_response={"merged": merged},
        )
    assert [(e.location.branch, e.pr) for e in events() if e.pr] == [("retry", 107)]
    assert ("PR #107" in (fire("codex", "Stop") or "")) == (not muted)
    github(monkeypatch, [dict(opened, state="MERGED", mergedAt=datetime.now(UTC).isoformat())])
    assert "Done" in cli("status")
    assert "PR change" in cli("reminders")
    cli("task", "update", "PAY-142", "--status", "Done", "--dismiss")
    assert "No pending" in cli("reminders")


@pytest.mark.parametrize("payload", ["", "{malformed", "[]"])
def test_invalid_codex_stop_still_ends_the_turn(
    monkeypatch: pytest.MonkeyPatch, payload: str, capsys: pytest.CaptureFixture[str]
) -> None:
    import io

    from wade.hooks.activity import main

    monkeypatch.setattr(sys, "argv", ["activity", "codex", "stop"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
    main()
    assert json.loads(capsys.readouterr().out) == {"continue": True}


def test_reminder_controls_keep_evidence_and_respect_timing(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.integration.test_daily import clickup, connect

    request = clickup(monkeypatch)
    connect()
    project, place = personal.by_alias("client"), locate(Path.cwd())
    assert place

    def hint(minutes: int, **kwargs: object) -> str | None:
        return reminders.check(project, place, "same", now + timedelta(minutes=minutes), **kwargs)

    def edit(name: str) -> None:
        assert not fire(
            "claude",
            "PostToolUse",
            tool_name="Edit",
            tool_use_id=str(len(events())),
            tool_input={"file_path": name},
        )

    now = datetime.now(UTC)
    edit("one")
    assert not hint(29)
    assert "without a linked task" in (hint(31) or "")
    assert not hint(149) and hint(151)
    for name in ("two", "three", "four", "five"):
        edit(name)
    assert "Ignored" in cli("reminders", "ignore")
    assert not hint(300)
    assert "Ignored" in cli("reminders")
    cli("link", "PAY-142")
    now = datetime.now(UTC)
    edit("one")
    assert not hint(29)
    assert "still appears pending" in (hint(31) or "")
    assert not hint(149) and hint(151)
    for i in range(3):
        edit(str(i))
    assert "paused" in cli("reminders", "pause")
    edit("five")
    assert "paused" in cli("reminders")
    assert not hint(301, pr=107)
    assert len([e for e in events() if e.kind == "edit"]) == 10
    assert "resumed" in cli("reminders", "resume")
    assert "PR #107" in (hint(302) or "")
    cli("reminders", "snooze", "2h")
    assert not hint(110)
    assert "PR #107" in (hint(125) or "")
    cli("reminders", "snooze", "2h", "--branch")
    assert not hint(90, pr=110)
    assert "PR #110" in (hint(123) or "")
    assert "Branch" in cli("reminders", "snooze", "tomorrow", "--branch")
    cli("reminders", "pause", "2h", success=False)
    cli("reminders", "snooze", "999d", success=False)
    cli("unlink")
    cli("link", "PAY-142")
    request("/api/v2/task/86Ab", timeout=1)["status"]["status"] = "In Progress"
    cli("status")
    now = datetime.now(UTC) + timedelta(days=1)
    assert "four hours" in (hint(1) or "")
    assert not hint(240) and hint(242)


@pytest.mark.parametrize("tool", ["claude", "codex", "cursor"])
def test_installed_hooks_spend_a_status_hint_only_on_a_supported_event(
    home: Path, monkeypatch: pytest.MonkeyPatch, tool: Host
) -> None:
    from tests.integration.test_daily import clickup, connect

    root = Path.cwd()
    clickup(monkeypatch)
    connect()
    cli("link", "PAY-142")
    monkeypatch.delenv("CLIENT_CLICKUP")
    assert not invoke(
        tool, "sessionStart" if tool == "cursor" else "SessionStart", root, cwd=str(root)
    )
    (root / "fix.py").write_text("pass\n")

    def edit(index: int) -> str:
        if tool == "cursor":
            assert not invoke(
                "cursor",
                "afterFileEdit",
                root,
                workspace_roots=[str(root)],
                file_path="fix.py",
                tool_use_id=str(index),
            )
            return invoke("cursor", "sessionStart", root, workspace_roots=[str(root)])
        data = (
            {"file_path": "fix.py"}
            if tool == "claude"
            else {"input": "*** Begin Patch\n*** Update File: fix.py\n@@\n-a\n+b\n*** End Patch"}
        )
        return invoke(
            tool,
            "PostToolUse",
            root,
            cwd=str(root),
            tool_use_id=str(index),
            tool_name="Edit" if tool == "claude" else "apply_patch",
            tool_input=data,
            tool_response={"success": True},
        )

    # Four earlier distinct paths plus the successful edit above meet the
    # threshold. Cursor can surface it only on a later supported event.
    for i in range(4):
        assert (
            fire(
                "claude",
                "PostToolUse",
                tool_name="Edit",
                tool_use_id=f"earlier{i}",
                tool_input={"file_path": f"earlier{i}.py"},
            )
            is None
        )
    raw = json.loads(edit(1))
    if tool == "cursor":
        note = raw["additional_context"]
    else:
        note = raw["hookSpecificOutput"]["additionalContext"]
    assert "wade today" in note
    assert "wade today" not in edit(2)
    assert len([e for e in events() if e.kind == "edit"]) == 6


def test_cursor_parked_checkout_keeps_one_ready_pr_hint(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.integration.test_daily import ORIGIN, clickup, connect, github, pull

    root = Path.cwd()
    git(root, "remote", "add", "origin", ORIGIN)
    git(root, "switch", "-qc", "feature/checkout")
    clickup(monkeypatch, status="In Progress")
    connect()
    cli("link", "PAY-142")
    (root / "fix.py").write_text("pass\n")
    cli("park", "--next", "Check the API")
    github(monkeypatch, [pull()])
    [work] = json.loads(cli("status", "--json"))["work"]
    assert work["suggestion"] == "In Review"
    monkeypatch.delenv("CLIENT_CLICKUP")
    for first in (True, False):
        raw = invoke("cursor", "sessionStart", root, workspace_roots=[str(root)])
        note = json.loads(raw)["additional_context"]
        assert "wade resume" in note
        assert ("wade today" in note) == first


def test_park_note_alone_is_not_an_edit_for_cursor(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.integration.test_daily import clickup, connect

    root = Path.cwd()
    clickup(monkeypatch)
    connect()
    cli("link", "PAY-142")
    cli("park", "--next", "Investigate logs")
    raw = invoke("cursor", "sessionStart", root, workspace_roots=[str(root)])
    assert "wade resume" in raw and "wade today" not in raw
