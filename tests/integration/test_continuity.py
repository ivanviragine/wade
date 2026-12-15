"""Real Git and CLI handoffs, with no remote or AI process."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from wade.cli.main import _should_register_update_hint, app
from wade.git.checkout import primary_checkout, snapshot
from wade.git.repo import GitError
from wade.models.config import ProviderConfig, ProviderID
from wade.models.continuity import PullRequestKey, WorkLinks
from wade.services.continuity import ContinuityError, checkpoints, park, resume, task_key


@pytest.fixture(autouse=True)
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    private = tmp_path / "home"
    private.mkdir()
    monkeypatch.setenv("HOME", str(private))
    return private


def git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=root)


def linked(root: Path, name: str) -> Path:
    other = root.parent / name
    git(root, "worktree", "add", "-q", "-b", name, str(other))
    return other


def test_cross_tool_checkpoint_preserves_dirty_work(
    tmp_git_repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_git_repo
    git(root, "mv", "README.md", "first file.md")
    (root / "first file.md").write_text("unstaged secret")
    (root / "line\nbreak.txt").write_text("untracked secret")
    (root / "sub").mkdir()
    monkeypatch.chdir(root / "sub")
    monkeypatch.setenv("CODEX_THREAD_ID", "secret-thread")
    index = root / ".git/index"
    before = index.read_bytes(), git(root, "rev-parse", "HEAD"), git(root, "stash", "list")
    runner = CliRunner()
    result = runner.invoke(app, ["park", "--next", "Test two workers", "--json"])
    assert result.exit_code == 0, result.output
    saved = json.loads(result.stdout)
    assert saved["links"] == {"task": None, "pr": None}
    assert saved["snapshot"]["checkout"]["path"] == str(root.resolve())
    assert saved["snapshot"]["changes"] == [
        {"path": "first file.md", "status": "RM", "original_path": "README.md"},
        {"path": "line\nbreak.txt", "status": "??", "original_path": None},
    ]
    [file] = (home / ".wade/personal/checkpoints").glob("*/*.json")
    assert "secret" not in file.read_text()
    assert file.stat().st_mode & 0o777 == 0o600
    assert not (root / ".wade").exists()

    monkeypatch.delenv("CODEX_THREAD_ID")
    monkeypatch.setenv("CLAUDECODE", "1")
    (root / "later").write_text("also untracked")
    result = runner.invoke(app, ["resume"])
    assert result.exit_code == 0, result.output
    assert "Test two workers" in result.stdout
    assert "staging state differ" in result.stdout
    assert "When parked\n2 changed paths" in result.stdout
    assert "Now\n3 changed paths" in result.stdout
    assert "later" in result.stdout
    assert r"line\nbreak.txt" in result.stdout
    assert before == (
        index.read_bytes(),
        git(root, "rev-parse", "HEAD"),
        git(root, "stash", "list"),
    )
    assert git(root, "show", ":first file.md") == b"# Test Repo\n"
    assert (root / "first file.md").read_text() == "unstaged secret"
    for command in ("park", "resume"):
        assert not _should_register_update_hint(command, ["wade", command])


def test_worktrees_repark_and_disambiguate(
    tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_git_repo
    one, two = linked(root, "one"), linked(root, "two")
    park(one, next_action="Old note")
    park(two, next_action="Keep me")
    park(one, next_action="New note")
    assert resume(one).checkpoint.next_action == "New note"
    assert resume(root, branch="two").checkpoint.next_action == "Keep me"
    with pytest.raises(ContinuityError, match="Choose a checkout"):
        resume(root)
    result = CliRunner().invoke(app, ["resume", "--repo", str(one), "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["checkpoint"]["next_action"] == "New note"
    assert len(checkpoints(snapshot(root).checkout.common_dir)) == 2
    git(root, "worktree", "remove", str(one))
    recovery = resume(root, branch="one")
    assert recovery.current is None
    assert "missing" in recovery.notices[0]
    assert recovery.checkpoint.next_action == "New note"
    monkeypatch.chdir(root)
    runner = CliRunner()
    missing = runner.invoke(app, ["resume", "--repo", str(one), "--json"])
    assert missing.exit_code == 0
    handoff = json.loads(missing.stdout)
    assert handoff["current"] is None
    assert handoff["checkpoint"]["next_action"] == "New note"
    assert runner.invoke(app, ["resume", "--repo", "unknown"]).exit_code == 1
    assert runner.invoke(app, ["resume", "--repo", ""]).exit_code == 2


def test_no_guessing_from_names_or_switching_dirty_branches(tmp_git_repo: Path) -> None:
    root = tmp_git_repo
    git(root, "switch", "-qc", "feat/107-fix")
    park(root, next_action="Review PR 107")
    for kwargs in ({"task_id": "107"}, {"pr": 107}):
        with pytest.raises(ContinuityError, match="No matching"):
            resume(root, **kwargs)
    git(root, "switch", "-qc", "different")
    git(root, "commit", "--allow-empty", "-qm", "advance")
    (root / "README.md").write_text("manual change")
    recovery = resume(root)
    assert any("different" in note for note in recovery.notices)
    assert any("HEAD moved" in note for note in recovery.notices)
    assert git(root, "branch", "--show-current").strip() == b"different"
    assert (root / "README.md").read_text() == "manual change"


def test_qualified_task_and_pr_selectors(
    tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_git_repo
    git(root, "remote", "add", "origin", "git@github.com:Acme/Payments.git")
    other = linked(root, "other")
    tracker = ProviderConfig(name=ProviderID.CLICKUP, settings={"team_id": "team-A"})
    here = snapshot(root).checkout
    assert here.repository == "github.com/acme/payments"
    task = task_key(here, tracker, "107")
    pr = PullRequestKey(repository=here.repository, number=107)
    park(root, links=WorkLinks(task=task), next_action="Task change")
    park(other, links=WorkLinks(pr=pr), next_action="PR change", last_check="tests passed")
    assert resume(root, pr=107).checkpoint.last_check == "tests passed"
    assert park(other).links.pr == pr
    assert resume(other).checkpoint.last_check == "tests passed"
    monkeypatch.chdir(root)
    runner = CliRunner()
    assert "Task change" in runner.invoke(app, ["resume", "107"]).stdout
    assert "PR change" in runner.invoke(app, ["resume", "--pr", "107"]).stdout
    assert runner.invoke(app, ["resume", "107", "--pr", "107"]).exit_code != 0
    assert runner.invoke(app, ["resume", "--pr", "0"]).exit_code != 0
    config = root / ".wade.yml"
    config.write_text(
        "version: 3\nprovider: {name: clickup, settings: {team_id: team-B, list_id: tasks}}\n"
    )
    monkeypatch.chdir(other)
    assert runner.invoke(app, ["resume", "107"]).exit_code != 0
    config.write_text(
        "version: 3\nprovider: {name: clickup, settings: {team_id: team-A, list_id: tasks}}\n"
    )
    assert "Task change" in runner.invoke(app, ["resume", "107"]).stdout
    assert resume(other, task_id="107", provider=tracker).checkpoint.links.task == task
    with pytest.raises(ContinuityError, match="No matching"):
        resume(other, task_id="107", provider=ProviderConfig())
    different = ProviderConfig(name=ProviderID.CLICKUP, settings={"team_id": "team-B"})
    with pytest.raises(ContinuityError, match="No matching"):
        resume(root, task_id="107", provider=different)
    opaque = task_key(here, tracker, "00Aa/b")
    park(root, links=WorkLinks(task=opaque))
    assert resume(root, task_id="00Aa/b").checkpoint.links.task == opaque
    config.write_text("version: 2\n")
    assert resume(root, task_id="00Aa/b").checkpoint.links.task == opaque
    with pytest.raises(ContinuityError, match="No matching"):
        resume(root, task_id="00aa/b")
    provider = ProviderConfig(name=ProviderID.MARKDOWN)
    assert task_key(here, provider, "107") == task_key(snapshot(other).checkout, provider, "107")
    assert task_key(here, provider, "107").scope == str(root.resolve() / "ISSUES.md")


def test_separate_clones_and_changed_remote_do_not_share_pr_numbers(
    tmp_git_repo: Path, tmp_path: Path
) -> None:
    root = tmp_git_repo
    clone = tmp_path / "clone"
    git(root, "clone", "-q", str(root), str(clone))
    git(root, "remote", "add", "origin", "https://github.com/acme/client")
    git(clone, "remote", "set-url", "origin", "https://github.com/acme/client")
    pr = PullRequestKey(repository="github.com/acme/client", number=107)
    park(root, links=WorkLinks(pr=pr))
    with pytest.raises(ContinuityError, match="No matching"):
        resume(clone, pr=107)
    git(clone, "remote", "set-url", "origin", "https://github.com/acme/another")
    with pytest.raises(ContinuityError, match="different repository"):
        park(clone, links=WorkLinks(pr=pr))
    other = PullRequestKey(repository="github.com/acme/another", number=107)
    park(clone, links=WorkLinks(pr=other))
    assert resume(root, pr=107).checkpoint.links.pr == pr
    assert resume(clone, pr=107).checkpoint.links.pr == other
    git(root, "remote", "set-url", "origin", "https://me:secret@github.com/acme/client")
    assert snapshot(root).checkout.repository is None
    with pytest.raises(ContinuityError, match="No matching"):
        resume(root, pr=107)


def test_unborn_detached_and_redirected_git(
    tmp_git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fresh = tmp_path / "empty"
    git(tmp_path, "init", "-q", str(fresh))
    git(tmp_git_repo, "switch", "--detach", "-q")
    excludes = tmp_path / "excludes"
    excludes.write_text("local-only.txt\n")
    (fresh / "local-only.txt").touch()
    config = tmp_path / "gitconfig"
    git(tmp_path, "config", "--file", str(config), "core.excludesfile", str(excludes))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_DIR", str(tmp_git_repo / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_git_repo))
    assert not snapshot(fresh).changes
    assert park(fresh).snapshot.checkout.head is None
    assert resume(fresh).checkpoint.snapshot.checkout.path == fresh.resolve()
    assert park(tmp_git_repo).snapshot.checkout.branch is None
    assert resume(tmp_git_repo).checkpoint.snapshot.checkout.head


def test_corrupt_or_redirected_store_preserves_data(tmp_git_repo: Path, home: Path) -> None:
    park(tmp_git_repo)
    [file] = (home / ".wade/personal/checkpoints").glob("*/*.json")
    file.write_text('{"version": 99}')
    with pytest.raises(ContinuityError, match="preserved"):
        park(tmp_git_repo)
    assert file.read_text() == '{"version": 99}'
    original = file.with_suffix(".original")
    file.rename(original)
    file.symlink_to(original)
    with pytest.raises(ContinuityError, match="preserved"):
        resume(tmp_git_repo)
    assert file.is_symlink() and original.read_text() == '{"version": 99}'
    sibling = linked(tmp_git_repo, "sibling")
    other = park(sibling, next_action="check the new path")
    result = resume(sibling)
    assert result.checkpoint == other
    assert "preserved" in result.notices[0]
    with pytest.raises(ContinuityError, match="preserved"):
        resume(tmp_git_repo)


def test_origin_change_keeps_the_note_and_drops_old_links(tmp_git_repo: Path) -> None:
    git(tmp_git_repo, "remote", "add", "origin", "git@github.com:acme/first.git")
    note = "Testar a conexão\ncom duas requisições"
    pr = PullRequestKey(repository="github.com/acme/first", number=107)
    park(tmp_git_repo, next_action=note, links=WorkLinks(pr=pr))
    git(tmp_git_repo, "remote", "set-url", "origin", "git@github.com:acme/next.git")
    result = park(tmp_git_repo)
    assert result.next_action == note
    assert result.links == WorkLinks()
    view = CliRunner().invoke(app, ["resume", "--repo", str(tmp_git_repo)])
    assert view.exit_code == 0
    assert r"conexão\ncom duas requisições" in view.stdout


def test_repark_only_inherits_checks_for_the_same_clean_commit(tmp_git_repo: Path) -> None:
    root = tmp_git_repo
    park(root, last_check="clean tests passed", next_action="Exercise retries")
    assert park(root).last_check == "clean tests passed"
    (root / "README.md").write_text("first edit")
    assert park(root).last_check is None
    current = park(root, last_check="checked dirty file")
    assert current.last_check == "checked dirty file"
    (root / "README.md").write_text("changed contents, same status")
    updated = park(root)
    assert updated.snapshot == current.snapshot
    assert updated.last_check is None
    assert updated.next_action == "Exercise retries"


def test_invalid_scopes_and_ids_are_not_links(tmp_git_repo: Path) -> None:
    checkout = snapshot(tmp_git_repo).checkout
    for source in (
        ProviderConfig(name=ProviderID.MARKDOWN, settings={"path": ""}),
        ProviderConfig(name=ProviderID.CLICKUP, settings={"team_id": "   "}),
    ):
        with pytest.raises(ContinuityError):
            task_key(checkout, source, "42")
    for provider in (None, ProviderConfig()):
        with pytest.raises(ContinuityError, match=r"Task ID.*whitespace"):
            resume(tmp_git_repo, task_id="bad id", provider=provider)


def test_bare_repository_is_not_a_project_checkout(tmp_git_repo: Path, tmp_path: Path) -> None:
    bare, linked_path = tmp_path / "repo.git", tmp_path / "branch"
    git(tmp_git_repo, "clone", "--bare", str(tmp_git_repo), str(bare))
    git(bare, "worktree", "add", "-b", "topic", str(linked_path))
    with pytest.raises(GitError, match="no primary checkout"):
        primary_checkout(linked_path)
    (linked_path / ".wade.yml").write_text("version: 3\nexclude: {paths: [local-only]}\n")
    (linked_path / "local-only").touch()
    saved = park(linked_path, next_action="Finish tests")
    assert "local-only" not in saved.model_dump_json()
    assert resume(linked_path).checkpoint == saved


def test_saved_status_is_printed_literally(tmp_git_repo: Path, home: Path) -> None:
    (tmp_git_repo / "file").touch()
    park(tmp_git_repo)
    [file] = (home / ".wade/personal/checkpoints").glob("*/*.json")
    data = json.loads(file.read_text())
    data["snapshot"]["changes"][0]["status"] = "\x1b]0;fake\x07"
    file.write_text(json.dumps(data))
    output = CliRunner().invoke(app, ["resume", "--repo", str(tmp_git_repo)])
    assert output.exit_code == 0
    assert r"\u001b]0;fake\u0007" in output.stdout


def test_large_change_preserves_note_and_reports_omitted_paths(
    tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wade.utils import safe_state

    monkeypatch.setattr(safe_state, "MAX_STATE_FILE_BYTES", 1600)
    for number in range(50):
        (tmp_git_repo / f"generated-{number}.txt").touch()
    saved = park(tmp_git_repo, next_action="Check generated output")
    assert 0 < saved.snapshot.omitted_paths < 50
    assert len(saved.snapshot.changes) + saved.snapshot.omitted_paths == 50
    result = resume(tmp_git_repo)
    assert result.checkpoint == saved
    assert result.current is not None and len(result.current.changes) == 50
    assert result.notices == (f"{saved.snapshot.omitted_paths} paths omitted when parking.",)
    (tmp_git_repo / "one more file").touch()
    assert any("differ" in n for n in resume(tmp_git_repo).notices)
    display = CliRunner().invoke(app, ["resume", "--repo", str(tmp_git_repo)])
    assert "When parked\n50 changed paths" in display.stdout
    assert "Now\n51 changed paths" in display.stdout
    assert f"{len(saved.snapshot.changes) - 10} more listed in --json" in display.stdout
