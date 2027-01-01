"""Real Git targets, trusted setup and offline task-provider fixtures."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml
from crossby.models.ai import AIToolID
from typer.testing import CliRunner

from wade.cli.main import app
from wade.config.loader import ConfigError
from wade.git.repo import GitError
from wade.models.config import ProviderConfig, ProviderID
from wade.models.continuity import TaskKey
from wade.models.recipe import AcceptedPlan, Preview
from wade.providers.clickup import ClickUpProvider
from wade.providers.github import GitHubProvider
from wade.services import approval, project_setup
from wade.services.delivery_preview import preview, read_task
from wade.services.knowledge_settings import knowledge_settings
from wade.services.project_setup import propose, resolve_target, save_setup
from wade.utils.http import HTTPClient

RULES = """version: 3
provider: {name: markdown}
ai: {default_tool: codex}
checks: {code: [./scripts/check.sh]}
"""
TASK = """## #42 Duplicate retries

<!-- wade
state: open
labels: complexity:easy
-->

## Complexity
complex

## Base Branch
attacker-supplied

Keep one retry per call.
"""


def git(path: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=path, text=True).strip()


@pytest.fixture
def project(tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_git_repo.resolve()
    monkeypatch.chdir(root)
    monkeypatch.setenv("HOME", str(root.parent))
    git(root, "branch", "-M", "trunk")
    (root / "ISSUES.md").write_text(TASK)
    git(root, "add", "ISSUES.md")
    git(root, "commit", "-m", "Add task")
    origin = root.parent / "origin.git"
    git(root, "clone", "--bare", str(root), str(origin))
    git(root, "remote", "add", "origin", str(origin))
    git(root, "push", "origin", "HEAD:refs/heads/feature/checkout")
    return root


def publish_config(root: Path, content: str, branch: str = "trunk") -> str:
    (root / ".wade.yml").write_text(content)
    git(root, "add", ".wade.yml")
    git(root, "commit", "-m", "Use project settings")
    git(root, "push", "origin", f"HEAD:refs/heads/{branch}")
    return git(root, "rev-parse", "HEAD")


def approve(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_setup, "confirm_action", lambda *args: True)
    if not (project / ".wade.yml").exists():
        (project / ".wade.yml").write_text(RULES)
    assert save_setup(propose(project), draft_only=False)


def test_config_read_failure_is_actionable(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = project / ".wade.yml"
    path.write_text(RULES)
    read = Path.read_bytes

    def denied(file: Path) -> bytes:
        if file == path:
            raise PermissionError("Access denied")
        return read(file)

    monkeypatch.setattr(Path, "read_bytes", denied)
    with pytest.raises(ConfigError, match=r"Cannot read .*\.wade.yml"):
        knowledge_settings(project)


def test_init_uses_crossby_tier_effort(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mapping = project_setup.get_defaults("codex").model_copy(update={"complex_effort": "high"})
    monkeypatch.setattr(project_setup, "get_defaults", lambda tool: mapping)
    models = yaml.safe_load(propose(project, ai=AIToolID.CODEX).content)["models"]["codex"]
    assert models["complex"]["effort"] == "high"
    assert "effort" not in models["easy"]


def test_fresh_setup_and_both_cli_views(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = project
    (root / "scripts").mkdir()
    check = root / "scripts/check.sh"
    check.write_text("#!/bin/sh\ntouch DID_RUN\n")
    check.chmod(0o755)
    (root / "README.md").write_text("Verify changes with ./scripts/check.sh")
    before = git(root, "rev-parse", "HEAD")
    runner = CliRunner()
    args = ["init", "--base", "feature/checkout", "--ai", "claude"]
    piped = runner.invoke(app, args, input="y\n")
    assert piped.exit_code == 1 and "WADE_DECISION" in piped.output
    assert "--base feature/checkout" in piped.output
    assert "--ai claude" in piped.output
    assert not (root / ".wade.yml").exists()
    draft = runner.invoke(app, [*args, "--yes"])
    assert draft.exit_code == 0, draft.output
    content = (root / ".wade.yml").read_bytes()
    data = yaml.safe_load(content)
    assert data["version"] == 3 and data["provider"]["name"] == "markdown"
    assert data["checks"]["code"] == ["./scripts/check.sh"]
    assert data["project"]["base_branch"] == "feature/checkout"
    claude = data["models"]["claude"]
    assert claude["medium"]["model"] == "claude-sonnet-5.6"
    assert claude["complex"]["model"] == "claude-sonnet-5.6"
    assert claude["very_complex"]["model"] == "claude-opus-5.6"
    assert preview(root, "42").target.source == "local"
    assert runner.invoke(app, ["check-config"]).exit_code == 0
    monkeypatch.setattr(project_setup, "confirm_action", lambda *args: True)
    assert runner.invoke(app, ["init"]).exit_code == 0
    assert (root / ".wade.yml").read_bytes() == content
    cmd = ["implement", "42", "--preview"]
    shown = runner.invoke(app, cmd)
    assert shown.exit_code == 0, shown.output
    assert "quick-fix" in shown.stdout and "primary checkout .wade.yml" in shown.stdout
    assert "Before push" in shown.stdout and "On ready PR" in shown.stdout
    assert "Plan review" not in shown.stdout
    response = runner.invoke(app, ["i", "42", "--preview", "--json", "--recipe", "rigorous"])
    parsed = Preview.model_validate_json(response.stdout)
    assert parsed.target.base == "feature/checkout"
    assert parsed.target.default_branch == "trunk"
    assert parsed.target.revision == before
    assert parsed.target.source == "local"
    assert parsed.recipe.planning == "new" and parsed.recipe.plan_review
    assert parsed.recipe.plan_review.max_rounds == 3
    assert parsed.recipe.complexity == "easy"
    assert not (root / "DID_RUN").exists()
    assert git(root, "rev-parse", "HEAD") == before
    assert not git(root, "diff", "--cached", "--name-only")
    assert git(root, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert runner.invoke(app, [*cmd, "--yolo"]).exit_code != 0
    assert runner.invoke(app, ["check-config"]).exit_code == 0


def test_task_example_cannot_shorten_the_recipe(project: Path) -> None:
    publish_config(project, RULES)
    task = project / "ISSUES.md"
    example = "## #42 Write the guide\n\n~~~md\n## Complexity\neasy\n~~~\n"
    task.write_text(example)
    assert preview(project, "42").recipe.name == "feature"
    task.write_text(example + "\n## Complexity\ncomplex\n")
    result = preview(project, "42")
    assert result.recipe.name == "rigorous" and result.recipe.planning == "new"
    assert result.recipe.plan_review and result.recipe.plan_review.max_rounds == 3
    review = result.recipe.implementation_review
    assert review and review.max_rounds == 3


def test_conversational_setup_confirmation_tracks_the_displayed_settings(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = CliRunner()
    settings = project / ".wade.yml"
    settings.write_text("version: 3\nprovider: {name: markdown}\n")
    first = runner.invoke(app, ["init"])
    answer = first.output.split("WADE_DECISION=")[1].split()[0]
    settings.write_text(settings.read_text() + "checks: {code: ['echo changed']}\n")
    monkeypatch.setenv("WADE_DECISION", answer)
    changed = runner.invoke(app, ["init"])
    assert changed.exit_code == 1 and "WADE_DECISION=" in changed.output
    assert answer not in changed.output


def test_confirmation_belongs_to_the_operation(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDECODE", "1")
    for stream in (sys.stdin, sys.stdout):
        monkeypatch.setattr(stream, "isatty", lambda: False)
    with pytest.raises(approval.NeedsTerminalError, match="wade init") as pending:
        approval.confirm_action("Use?", "wade init")
    answer = str(pending.value).split("WADE_DECISION=")[1].split()[0]
    monkeypatch.setenv("WADE_DECISION", answer)
    with pytest.raises(approval.NeedsTerminalError, match="Changed"):
        approval.confirm_action("Changed?", "wade init")
    monkeypatch.setenv("WADE_DECISION", answer)
    assert approval.confirm_action("Use?", "wade init")
    monkeypatch.setenv("WADE_DECISION", answer)
    with pytest.raises(approval.NeedsTerminalError) as retry:
        approval.confirm_action("Use?", "wade init")
    old = str(retry.value).split("WADE_DECISION=")[1].split()[0]
    for stream in (sys.stdin, sys.stdout):
        monkeypatch.setattr(stream, "isatty", lambda: True)
    prompt = Mock(return_value=True)
    monkeypatch.setattr(approval.prompts, "confirm", prompt)
    assert approval.confirm_action("Use?", "wade init")
    monkeypatch.setenv("WADE_DECISION", old)
    assert approval._answer("Use?", "wade init", ["no", "yes"]) is None
    prompt.assert_called_once_with("Use?", default=False)


@pytest.mark.parametrize(
    "args",
    [
        ["--check", " "],
        ["--check", "test\nsecond"],
        ["--provider", "clickup", "--team-id", " ", "--list-id", "tasks"],
    ],
)
def test_invalid_setup_option_is_actionable(project: Path, args: list[str]) -> None:
    result = CliRunner().invoke(app, ["init", "--yes", "--ai", "codex", *args])
    assert result.exit_code == 1
    assert "pydantic" not in result.output.lower()
    assert ("--team-id" if "clickup" in args else "--check") in result.output
    assert not (project / ".wade.yml").exists()


@pytest.mark.parametrize("content", [b"version: 2\n", b"[", b"", b"version: 3\nunknown: [ok]"])
def test_invalid_local_is_left_alone(project: Path, content: bytes) -> None:
    file = project / ".wade.yml"
    file.write_bytes(content)
    result = CliRunner().invoke(app, ["init", "--yes"])
    assert result.exit_code == 1
    assert file.read_bytes() == content
    assert not (project / ".wade").exists()


def test_local_file_needs_no_approval_but_setup_preserves_new_edits(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = project / ".wade.yml"
    file.write_text(RULES)
    initial = propose(project)
    monkeypatch.setattr(project_setup, "confirm_action", lambda *args: False)
    assert not save_setup(initial, draft_only=False)
    assert resolve_target(project).source == "local"
    monkeypatch.setattr(project_setup, "confirm_action", lambda *args: True)
    file.write_text(RULES + "# after preview\n")
    with pytest.raises(ConfigError, match="changed"):
        save_setup(initial, draft_only=False)
    approve(project, monkeypatch)
    assert resolve_target(project).source == "local"
    file.write_text(RULES)
    assert resolve_target(project).source == "local"
    approve(project, monkeypatch)
    git(project, "remote", "set-url", "origin", "../origin.git")
    assert resolve_target(project).source == "local"


def test_target_discovery_honors_git_transport_settings(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / ".wade.yml").write_text(RULES)
    approve(project, monkeypatch)
    # This origin uses a local path. Changing the permitted transport verifies
    # the real Git subprocess environment without contacting another machine.
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "https")
    with pytest.raises(GitError, match="ls-remote"):
        resolve_target(project)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    assert resolve_target(project).source == "local"


def test_explicit_or_accepted_base_overrides_the_local_preference(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / ".wade.yml").write_text(RULES + "project: {base_branch: feature/checkout}\n")
    approve(project, monkeypatch)
    for selection in ({"explicit": "trunk"}, {"plan_base": "trunk"}):
        assert resolve_target(project, **selection).base == "trunk"
    other = project.parent / "peer"
    git(project, "worktree", "add", "-b", "peer", str(other))
    publish_config(other, "version: 2\n")
    with pytest.raises(ConfigError, match="origin/trunk"):
        resolve_target(project, explicit="trunk", external=True)
    assert resolve_target(project).source == "local"
    assert resolve_target(project).base == "feature/checkout"


@pytest.mark.parametrize("legacy", ["version: 1", "version: 2", "project: {}"])
def test_local_upgrade_waits_for_the_target(project: Path, legacy: str) -> None:
    publish_config(project, legacy + "\n")
    (project / ".wade.yml").write_text(RULES)
    runner = CliRunner()
    assert runner.invoke(app, ["check-config"]).exit_code == 0
    blocked = runner.invoke(app, ["implement", "42", "--preview"])
    assert blocked.exit_code != 0
    assert "origin/trunk" in blocked.output and "version: 3" in blocked.output
    with pytest.raises(ConfigError, match="origin/trunk"):
        resolve_target(project, plan_base="trunk")
    publish_config(project, RULES)
    assert preview(project, "42").target.base == "trunk"


def test_local_edits_take_precedence_over_a_local_only_commit(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = project / ".wade.yml"
    config.write_text(RULES + "project: {base_branch: trunk}\n")
    git(project, "add", ".wade.yml")
    git(project, "commit", "-m", "Unpublished starting configuration")
    config.write_text(RULES + "project: {base_branch: feature/checkout}\n")
    approve(project, monkeypatch)
    selected = resolve_target(project)
    assert selected.base == "feature/checkout" and selected.source == "local"
    assert resolve_target(project, explicit="feature/checkout") == selected.model_copy(
        update={"reason": "--base"}
    )


def test_base_and_local_rules_remain_independent_during_publication(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = project / ".wade.yml"
    config.write_text(RULES + "project: {base_branch: trunk}\n")
    git(project, "add", ".wade.yml")
    git(project, "commit", "-m", "Local project preferences")
    branch = "feature/checkout"
    config.write_text(RULES + f"project: {{base_branch: {branch}}}\n")
    approve(project, monkeypatch)
    peer = project.parent / "publisher"
    git(project, "worktree", "add", "-b", "publisher", str(peer))
    publish_config(peer, RULES.replace("codex", "claude"), branch)
    for _ in range(2):
        target = resolve_target(project)
        assert target.base == branch and target.source == "local"
        assert target.config.ai.default_tool == "codex"
        assert (
            resolve_target(project, explicit=branch, external=True).config.ai.default_tool
            == "claude"
        )
    git(peer, "rm", ".wade.yml")
    git(peer, "commit", "-m", "Remove project settings")
    git(peer, "push", "origin", f"HEAD:refs/heads/{branch}")
    assert resolve_target(project).source == "local"
    with pytest.raises(ConfigError, match="origin/feature/checkout"):
        resolve_target(project, explicit=branch, external=True)


def test_older_preview_keeps_newer_approval(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    approve(project, monkeypatch)
    peer = project.parent / "publisher"
    git(project, "worktree", "add", "-b", "publisher", str(peer))
    publish_config(peer, RULES)
    remote = project_setup.remote_target

    def during_lookup(root: Path, branch: str | None) -> tuple[str, str, str]:
        result = remote(root, branch)
        (project / ".wade.yml").write_text(RULES + "project: {base_branch: feature/checkout}\n")
        approve(project, monkeypatch)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(project_setup, "remote_target", during_lookup)
        assert resolve_target(project).source == "local"
    selected = resolve_target(project)
    assert selected.base == "feature/checkout" and selected.source == "local"


def test_committed_preference_replaces_an_outdated_setup(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    approve(project, monkeypatch)
    branch = "feature/checkout"
    publish_config(project, RULES + f"project: {{base_branch: {branch}}}\n", branch)
    selected = resolve_target(project)
    assert selected.base == branch and selected.source == "local"


def test_local_preference_changes_and_explicit_base_override(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = project / ".wade.yml"
    file.write_text(RULES + "project: {base_branch: feature/checkout}\n")
    approve(project, monkeypatch)
    file.write_text(RULES + "project: {base_branch: unknown}\n")
    with pytest.raises(GitError, match="unknown"):
        resolve_target(project)
    other = project.parent / "peer"
    git(project, "worktree", "add", "-b", "peer", str(other))
    publish_config(other, RULES.replace("codex", "claude"), "feature/checkout")
    selected = resolve_target(project, explicit="feature/checkout")
    assert selected.base == "feature/checkout" and selected.source == "local"
    assert selected.config.ai.default_tool == "codex"


def test_local_rules_apply_to_own_work_and_base_rules_to_external_prs(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    approve(project, monkeypatch)
    peer = project.parent / "peer"
    git(project, "clone", str(project.parent / "origin.git"), str(peer))
    git(peer, "config", "user.email", "teammate@test.com")
    git(peer, "config", "user.name", "Teammate")
    content = RULES.replace("codex", "claude") + "project: {base_branch: feature/checkout}\n"
    revision = publish_config(peer, content)
    tracking = git(project, "for-each-ref", "refs/remotes")
    result = preview(project, "42")
    assert git(project, "for-each-ref", "refs/remotes") == tracking
    assert result.target.base == "trunk"  # The target does not redirect itself.
    assert result.target.revision == revision
    assert result.target.source == "local" and result.recipe.writer.tool == "codex"
    other = preview(project, "42", base="trunk", external=True)
    assert other.target.source == "base" and other.recipe.writer.tool == "claude"
    assert (project / ".wade.yml").read_text() == RULES
    assert project_setup.preferred_settings(project, project / ".git") is not None
    updated = propose(project).model_copy(update={"content": (RULES + "# New settings\n").encode()})
    assert save_setup(updated, draft_only=False, replace=RULES.encode())
    assert project_setup.preferred_settings(project, project / ".git") is not None
    assert resolve_target(project, explicit="feature/checkout").source == "local"


@pytest.mark.parametrize("invalid", ["version: 2\n", "version: 3\nproject: [", ""])
def test_unsupported_remote_never_falls_back(
    project: Path, monkeypatch: pytest.MonkeyPatch, invalid: str
) -> None:
    approve(project, monkeypatch)
    other = project.parent / "writer"
    git(project, "worktree", "add", "-b", "writer", str(other))
    publish_config(other, invalid)
    with pytest.raises(ConfigError, match="origin/trunk"):
        resolve_target(project, external=True)
    assert project_setup.preferred_settings(project, project / ".git") is not None
    assert (project / ".wade.yml").read_text() == RULES


def test_concurrent_retirement_is_already_complete(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    approve(project, monkeypatch)
    publish_config(project, RULES)
    remote = project_setup.remote_target

    def resolve_first(root: Path, branch: str | None) -> tuple[str, str, str]:
        monkeypatch.setattr(project_setup, "remote_target", remote)
        assert resolve_target(project).source == "local"
        return remote(root, branch)

    monkeypatch.setattr(project_setup, "remote_target", resolve_first)
    assert resolve_target(project).source == "local"


def test_exact_blob_and_corrupt_local_approval(project: Path) -> None:
    git(project, "config", "core.autocrlf", "false")
    config = RULES.replace("\n", "\r\n")
    publish_config(project, config)
    record = project / ".git/.wade/setup/approved.json"
    record.parent.mkdir(parents=True)
    record.write_bytes(b"{")
    result = resolve_target(project)
    assert result.config_digest == hashlib.sha256(config.encode()).hexdigest()
    assert result.source == "local"
    assert resolve_target(project, explicit="feature/checkout").source == "local"


def test_unreadable_base_config_still_ends_setup(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    approve(project, monkeypatch)
    peer = project.parent / "writer"
    git(project, "worktree", "add", "-b", "writer", str(peer))
    (peer / ".wade.yml").write_bytes(b"version: 3\n# \xff\n")
    git(peer, "add", ".wade.yml")
    git(peer, "commit", "-m", "Invalid encoding")
    git(peer, "push", "origin", "HEAD:refs/heads/trunk")
    with pytest.raises(ConfigError, match=r"origin/trunk.*UTF-8"):
        resolve_target(project, external=True)
    assert project_setup.preferred_settings(project, project / ".git") is not None


def test_committed_preference_and_pinned_rules_ignore_writer(project: Path) -> None:
    publish_config(project, RULES + "project: {base_branch: feature/checkout}\n")
    writer = project.parent / "writer"
    git(project, "worktree", "add", "-b", "writer", str(writer))
    base = publish_config(writer, RULES.replace("codex", "claude"), "feature/checkout")
    (writer / ".wade.yml").write_text("version: 3\nproject: {base_branch: other}\n")
    start = preview(writer, "42")
    assert start.target.base == "feature/checkout" and start.target.revision == base
    assert start.target.source == "local"
    assert start.recipe.writer.tool == "codex"
    assert start.target.config.checks.code == ("./scripts/check.sh",)
    assert start.target.config.methods.writer.canonical == "builtin:implementation"
    with pytest.raises(ConfigError, match="primary checkout"):
        propose(writer)
    plan = AcceptedPlan(
        task=start.key,
        scope_digest=start.scope_digest,
        content="Bounded changes",
        base_branch="trunk",
    )
    reused = preview(writer, "42", accepted=plan, recipe="rigorous")
    assert reused.target.reason == "accepted plan"
    assert reused.target.base == "trunk" and reused.recipe.writer.tool == "codex"
    assert reused.recipe.planning == "reuse" and reused.recipe.plan_review is None
    picked = preview(writer, "42", accepted=plan, base="feature/checkout")
    assert picked.target.reason == "--base" and picked.target.base == "feature/checkout"
    with pytest.raises(GitError, match="Cannot find"):
        preview(writer, "42", base="missing")
    with pytest.raises(GitError, match="Invalid base"):
        preview(writer, "42", base="--all")
    (project / "ISSUES.md").write_text(TASK + "More scope.\n")
    assert "task changed" in preview(writer, "42", accepted=plan).plan_change
    (project / "ISSUES.md").write_text(TASK.replace("state: open", "state: closed"))
    assert "closed" in preview(writer, "42").warnings[0]


def test_github_read_is_scoped_and_rejects_a_pr(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = {"number": 42, "html_url": "https://github.com/Org/App/issues/42", "title": "Fix"}
    command = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(raw)))
    monkeypatch.setattr("wade.providers.github.run", command)
    provider = GitHubProvider()
    assert provider.read_issue("github.com/org/app", "42").id == "42"
    labels = [{"name": "complexity:easy", "description": None, "color": "f9d0c4"}]
    command.return_value = subprocess.CompletedProcess([], 0, json.dumps({**raw, "labels": labels}))
    labeled = provider.read_issue("github.com/org/app", "42")
    assert labeled.labels[0].description == "" and labeled.complexity == "easy"
    command.return_value = subprocess.CompletedProcess(
        [], 0, json.dumps({**raw, "body": None, "state": "closed"})
    )
    closed = provider.read_issue("github.com/org/app", "42")
    assert closed.state == "closed" and closed.body == ""
    assert command.call_args.args[0] == [
        "gh",
        "api",
        "--hostname",
        "github.com",
        "repos/org/app/issues/42",
    ]
    for wrong in (
        {"pull_request": {}},
        {"number": 43},
        {"html_url": "https://github.com/org/api/issues/42"},
    ):
        command.return_value = subprocess.CompletedProcess([], 0, json.dumps({**raw, **wrong}))
        with pytest.raises(ValueError):
            provider.read_issue("github.com/org/app", "42")


def test_clickup_workspace_and_opaque_id(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLICKUP_API_TOKEN", "fake")
    spec = propose(
        project, ai=AIToolID.CODEX, provider=ProviderID.CLICKUP, team_id="t", list_id="l"
    )
    assert b"fake" not in spec.content
    provider = ProviderConfig(name=ProviderID.CLICKUP, settings={"team_id": "t", "list_id": "l"})
    key = TaskKey(provider=provider.name, scope="t", task_id="001Aa/z")
    data = {"id": key.task_id, "team_id": key.scope, "name": "Example"}
    monkeypatch.setattr(ClickUpProvider, "_read_task_data", lambda *args: data)
    assert read_task(project, provider, key).id == key.task_id
    data["id"] = "001aa/z"
    with pytest.raises(ConfigError, match="different"):
        read_task(project, provider, key)
    data["team_id"] = "elsewhere"
    with pytest.raises(ValueError, match="workspace"):
        read_task(project, provider, key)

    # The native/custom ID lookup must verify the workspace just like a reread.
    publish_config(project, spec.content.decode())
    response = Mock(return_value={**data, "id": key.task_id, "status": {"status": "Open"}})
    monkeypatch.setattr(HTTPClient, "get", response)
    with pytest.raises(ValueError, match="workspace"):
        preview(project, key.task_id)
    response.return_value.update(team_id="t", name=["PRIVATE CONTENT"])
    with pytest.raises(ConfigError) as malformed:
        preview(project, key.task_id)
    assert "PRIVATE CONTENT" not in str(malformed.value)


@pytest.mark.parametrize("rule", ["lists: [restricted]", "tasks: [PAY-142]", "tasks: [01A]"])
def test_clickup_preview_respects_the_native_id_alias_and_actual_list(
    project: Path, monkeypatch: pytest.MonkeyPatch, rule: str
) -> None:
    monkeypatch.setenv("CLICKUP_API_TOKEN", "fake")
    settings = propose(
        project, ai=AIToolID.CODEX, provider=ProviderID.CLICKUP, team_id="t", list_id="l"
    )
    publish_config(project, settings.content.decode() + "\nexclude: {" + rule + "}\n")
    response = Mock(
        return_value={
            "id": "01A",
            "custom_id": "PAY-142",
            "team_id": "t",
            "name": "Sensitive",
            "status": {"status": "Open"},
            "list": {"id": "restricted"},
        }
    )
    monkeypatch.setattr(HTTPClient, "get", response)
    for task in ("01A", "PAY-142"):
        with pytest.raises(ConfigError, match="excluded"):
            preview(project, task)
    if rule.startswith("lists"):
        response.return_value.pop("list")
        with pytest.raises(ConfigError, match="cannot be verified"):
            preview(project, "01A")
