"""One-time import of selected DALE observations into a disposable personal profile."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from tests.integration import test_activity, test_daily
from tests.integration.test_activity import cli, git
from wade.services import activity, approval, associations, continuity, personal

home = test_activity.home
COMMAND = ("import", "dale", "--repo", "example")


@pytest.fixture
def archive(home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cli(
        "repo",
        "add",
        "--as",
        "example",
        "--no-hooks",
        "--exclude",
        "internal/**",
        "--provider",
        "markdown",
        "--tasks-file",
        "ISSUES.md",
    )
    monkeypatch.setattr(approval, "confirm_action", Mock(return_value=True))
    (Path.cwd() / "ISSUES.md").write_text(
        "## #42 Retry once\n\n<!-- wade\nstate: open\n-->\n\nLimit retries.\n"
    )
    directory = home / ".dale"
    (directory / "activity").mkdir(parents=True)
    return directory


def event(root: Path, index: int, *, at: datetime | None = None, **updates: Any) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "id": f"ev1_{index:032x}",
        "kind": "file-edit",
        "ts": int((at or datetime.now(UTC)).timestamp() * 1000),
        "repo": str(root),
        "worktree": str(root),
        "branch": git(root, "branch", "--show-current"),
        "source": "hook",
        "tool": "codex",
        "sessionId": "private-session",
        "evidence": {"path": str(root / "retry.py")},
        **updates,
    }


def append(archive: Path, *rows: dict[str, Any]) -> None:
    for row in rows:
        stamp = datetime.fromtimestamp(row["ts"] / 1000, UTC).date()
        with (archive / "activity" / f"{stamp}.jsonl").open("a") as file:
            file.write(json.dumps(row) + "\n")


def park(archive: Path, root: Path, **changes: Any) -> dict[str, Any]:
    branch = git(root, "branch", "--show-current")
    entry = {
        "schemaVersion": 1,
        "repo": str(Path.cwd()),
        "worktree": str(root),
        "branch": branch,
        "head": git(root, "rev-parse", "HEAD"),
        "parkedAt": int(datetime.now(UTC).timestamp() * 1000),
        "nextStep": "Try two workers",
        "dirty": {"staged": {"paths": ["new.py"], "count": 1}},
        "tests": {"command": "private-command", "status": "pass"},
        "taskRef": {"provider": "markdown", "key": "TODO.md#42"},
        "sessionId": "private-session",
        "note": "private-note",
        **changes,
    }
    key = json.dumps([str(root), branch])
    (archive / "handoffs.json").write_text(
        json.dumps({"schemaVersion": 1, "snapshots": {key: entry}})
    )
    return entry


def records(directory: Path) -> dict[Path, bytes]:
    return {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()}


def test_import_preserves_provenance_and_cannot_create_authority(archive: Path, home: Path) -> None:
    root = Path.cwd()
    other = root.parent / "editor project"
    git(root, "worktree", "add", "-b", "retry", str(other))
    (other / "new.py").write_text("first\n")
    git(other, "add", "new.py")
    (other / "new.py").write_text("later\n")
    before = git(other, "diff", "--cached"), git(other, "diff")
    row = event(other, 1)
    append(
        archive,
        row,
        row,
        event(
            other,
            2,
            kind="test-run",
            source="manual",
            evidence={"outcome": "failed", "name": "private-test"},
        ),
    )
    both = {"count": 1, "paths": ["new.py"]}
    parked = park(archive, other, dirty={"staged": both, "unstaged": both})
    (archive / "config.json").write_text(
        json.dumps(
            {
                "standup": {"format": "markdown"},
                "calendar": {"id": "private-calendar"},
                "token": "private-token",
            }
        )
    )
    source = records(archive)
    previous = records(home / ".wade")
    raw = cli(*COMMAND, "--json")
    preview = json.loads(raw)
    assert len(preview["events"]) == 2 and len(preview["checkpoints"]) == 1
    assert preview["events"][0]["dale"]["tool"] == "codex"
    assert "private-" not in raw and "TODO.md#42" not in raw
    assert records(home / ".wade") == previous
    cli(*COMMAND, "--apply")
    project = personal.by_alias("example")
    history = activity.history(project, datetime.now(UTC) - timedelta(days=1))
    assert len(history) == 2
    assert all(item.source == "dale" and item.location.path == other for item in history)
    assert any(
        round(item.at.timestamp() * 1000) == row["ts"] and item.paths == ("retry.py",)
        for item in history
    )
    (saved,) = continuity.checkpoints(project.common_dir)
    assert round(saved.saved_at.timestamp() * 1000) == parked["parkedAt"]
    assert (
        saved.next_action == "Try two workers" and saved.links.task is None and not saved.last_check
    )
    assert not associations.current(saved.snapshot.checkout)
    assert saved.snapshot.changes[0].path == "new.py"
    resumed = cli("resume", "--repo", "example", "--branch", "retry")
    assert "Try two workers" in resumed and "staging state differ" not in resumed
    assert saved.snapshot.changes[0].status == "staged + unstaged"
    assert "No matching" in cli("resume", "42", "--repo", "example", success=False)
    assert not any(b"private-" in data for data in records(home / ".wade").values())
    again = json.loads(cli(*COMMAND, "--json"))
    assert not again["events"] and not again["checkpoints"]
    assert "wade link" not in str(again["notices"])
    cli(*COMMAND, "--apply")
    assert len(activity.history(project, datetime.now(UTC) - timedelta(days=1))) == 2
    assert (
        records(archive) == source
        and (git(other, "diff", "--cached"), git(other, "diff")) == before
    )
    report = cli("standup", "--offline")
    assert "## " in report and "DALE" in report
    assert "## " not in cli("standup", "--offline", "--format", "plain")


def test_local_dates_exclusions_and_unknown_rows(archive: Path) -> None:
    root = Path.cwd()
    past = datetime.now(UTC) - timedelta(days=2)
    (archive / "config.json").write_text(
        json.dumps({"exclusions": {"localFolders": [str(root / "hidden")]}})
    )
    (root / ".dale.json").write_text(json.dumps({"exclusions": {"localFolders": ["archive"]}}))
    append(
        archive,
        event(root, 1, at=past),
        event(root, 2),
        *(
            event(root, i, at=past, evidence={"path": str(path / "private.txt")})
            for i, path in enumerate(
                [root / "hidden", root / "archive", root / "internal", root.parent], 3
            )
        ),
        event(root, 8, at=past, schemaVersion=2),
        event(root, 9, at=past, kind="future"),
    )
    with (archive / "activity" / f"{past.date()}.jsonl").open("a") as file:
        file.write("not-json-private\n")
    day = past.astimezone().date().isoformat()
    result = cli(*COMMAND, "--from", day, "--to", day, "--json")
    data = json.loads(result)
    assert (
        len(data["events"]) == 1
        and "private.txt" not in result
        and "not-json-private" not in result
    )
    assert data["notices"] and "exclud" in result.lower() and "unsupported" in result.lower()
    assert not test_activity.events("example")
    assert (
        "date"
        in cli(*COMMAND, "--from", date.today().isoformat(), "--to", day, success=False).lower()
    )


def test_a_handoff_never_replaces_an_existing_park_or_changes_a_link(archive: Path) -> None:
    root = Path.cwd()
    cli("link", "42")
    cli("park", "--next", "Keep my WADE checkpoint")
    project = personal.by_alias("example")
    before = continuity.checkpoints(project.common_dir)
    park(archive, root, nextStep="Alternative")
    preview = json.loads(cli(*COMMAND, "--json"))
    assert not preview["checkpoints"] and preview["notices"]
    cli(*COMMAND, "--apply")
    assert continuity.checkpoints(project.common_dir) == before
    assert "Keep my WADE checkpoint" in cli("resume", "42")


def test_primary_exclusions_also_cover_paths_in_linked_checkouts(archive: Path) -> None:
    root = Path.cwd()
    other = root.parent / "linked"
    git(root, "worktree", "add", "-b", "outside", str(other))
    (root / ".dale.json").write_text(json.dumps({"exclusions": {"localFolders": ["private"]}}))
    alias = root.parent / "shortcut"
    alias.symlink_to(other, target_is_directory=True)
    (other / "private").mkdir()
    (other / "visible").mkdir()
    (other / "visible" / "alias").symlink_to(other / "private", target_is_directory=True)
    (other / "private" / "alias").symlink_to(other / "visible", target_is_directory=True)
    append(
        archive,
        event(other, 1, evidence={"path": str(other / "private/note.txt")}),
        event(other, 2, evidence={"path": str(other / "visible/alias/note.txt")}),
        event(other, 3, evidence={"path": str(alias / "visible/retry.py")}),
        event(other, 4, evidence={"path": str(other / "private/alias/note.txt")}),
        event(other, 5, evidence={"path": str(other / "private/../visible/note.txt")}),
    )
    park(
        archive, other, dirty={"unstaged": {"count": 2, "paths": ["private/note.txt", "retry.py"]}}
    )
    result = json.loads(cli(*COMMAND, "--json"))
    assert [item["paths"] for item in result["events"]] == [["visible/retry.py"]]
    assert "note.txt" not in str(result)
    assert result["checkpoints"][0]["snapshot"]["changes"][0]["path"] == "retry.py"


def test_stale_or_unavailable_checkout_is_reported(archive: Path) -> None:
    root = Path.cwd()
    park(archive, root, branch="a-different-branch")
    append(archive, event(root, 1, worktree=str(root / "missing"), repo=str(root)))
    result = json.loads(cli(*COMMAND, "--json"))
    assert not result["checkpoints"] and not result["events"] and result["notices"]


def test_import_decline_or_changed_preview_cannot_write(
    archive: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path.cwd()
    append(archive, event(root, 1))
    before = records(home / ".wade")
    monkeypatch.setattr(approval, "confirm_action", lambda *_: False)
    cli(*COMMAND, "--apply")
    assert records(home / ".wade") == before

    def hide(*args: str) -> bool:
        (root / ".dale.json").write_text(json.dumps({"exclusions": {"localFolders": [str(root)]}}))
        return True

    monkeypatch.setattr(approval, "confirm_action", hide)
    assert "changed" in cli(*COMMAND, "--apply", success=False).lower()
    assert records(home / ".wade") == before


def test_link_without_a_checkpoint_cannot_inherit_an_unverified_handoff(archive: Path) -> None:
    root = Path.cwd()
    cli("link", "42")
    park(archive, root, taskRef={"provider": "markdown", "key": "TODO.md#other"})
    result = json.loads(cli(*COMMAND, "--json"))
    assert not result["checkpoints"] and result["notices"]
    cli("unlink")
    assert len(json.loads(cli(*COMMAND, "--json"))["checkpoints"]) == 1


def test_commit_and_pr_history_verify_the_repository_and_keep_git_idempotent(archive: Path) -> None:
    root = Path.cwd()
    git(root, "remote", "add", "origin", "https://github.com/example/project.git")
    sha = git(root, "rev-parse", "HEAD")
    at = datetime.fromtimestamp(int(git(root, "show", "-s", "--format=%ct", "HEAD")), UTC)
    commit = event(
        root,
        1,
        at=at,
        kind="commit",
        source="git-reconcile",
        branch=None,
        entity={"type": "commit", "sha": sha},
        evidence={},
    )
    pr = event(
        root,
        2,
        kind="review-approved",
        source="github-reconcile",
        entity={"type": "pull-request", "number": 107, "repository": "example/project"},
        evidence={},
    )
    append(
        archive,
        commit,
        pr,
        event(
            root,
            3,
            kind="pr-ready",
            entity={**pr["entity"], "repository": "elsewhere/project"},
        ),
        event(root, 4, kind="commit", entity={"type": "commit", "sha": "0" * 40}),
    )
    preview = json.loads(cli(*COMMAND, "--json"))
    assert {e["dale"]["kind"] for e in preview["events"]} == {"commit", "review-approved"}
    assert sum(preview["notices"].values()) == 2
    assert next(e for e in preview["events"] if e["kind"] == "commit")["location"]["branch"] is None
    cli(*COMMAND, "--apply")
    assert not json.loads(cli("activity", "sync", "--repo", "example", "--json"))["events"]
    assert not json.loads(cli(*COMMAND, "--json"))["events"]
    items = test_activity.events("example")
    assert len(items) == 2 and sum(e.location.head == sha for e in items) == 1
    report = cli("standup", "--offline")
    assert "1 commit" in report and "review approved (#107)" in report and "DALE" in report


def test_restrict_to_selected_projects_and_respect_task_and_repository_filters(
    archive: Path,
) -> None:
    root = Path.cwd()
    other = root.parent / "second"
    git(root, "clone", "-q", str(root), str(other))
    cli("repo", "add", str(other), "--as", "other", "--no-hooks")
    git(root, "remote", "add", "origin", "git@github.com:example/project.git")
    append(
        archive,
        event(root, 1),
        event(other, 2),
        event(root, 3, taskRef={"provider": "clickup", "key": "aA"}),
    )
    settings = archive / "config.json"
    settings.write_text(json.dumps({"exclusions": {"clickupTasks": ["AA"]}}))
    view = json.loads(cli(*COMMAND, "--json"))
    assert len(view["events"]) == 1 and view["events"][0]["location"]["path"] == str(root)
    settings.write_text(json.dumps({"exclusions": {"githubRepositories": ["Example/Project"]}}))
    assert not json.loads(cli(*COMMAND, "--json"))["events"]
    git(root, "remote", "remove", "origin")
    (root / ".dale.json").write_text(
        json.dumps({"tracker": {"github": {"repo": "example/project"}}})
    )
    assert not json.loads(cli(*COMMAND, "--json"))["events"]
    settings.write_text(json.dumps({"exclusions": {"unknown": ["private-data"]}}))
    assert "exclusions" in cli(*COMMAND, "--apply", success=False)
    assert not test_activity.events("example")


def test_withheld_task_also_hides_historical_dale_data(
    archive: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path.cwd()
    append(archive, event(root, 1, evidence={"path": str(root / "sensitive.py")}))
    cli(*COMMAND, "--apply")
    test_daily.clickup(monkeypatch)
    test_daily.connect("--exclude-list", "hidden", "--no-hooks")
    cli("link", "86Ab")
    assert "sensitive.py" in cli("status", "--json")
    test_daily.clickup(monkeypatch, home="hidden")
    for args in (("status",), ("status", "--offline"), ("standup", "--offline")):
        result = cli(*args, "--json")
        assert "withheld" in result and "sensitive.py" not in result and "DALE" not in result


def test_delivery_owned_checkouts_do_not_receive_imported_notes(
    archive: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path.cwd()
    item = park(archive, root)
    live = Mock(checkout=root, branch=item["branch"])
    monkeypatch.setattr("wade.services.delivery.records.history", lambda _: [live])
    assert not json.loads(cli(*COMMAND, "--json"))["checkpoints"]


def test_git_recovery_includes_other_local_branches_without_implying_current_work(
    archive: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = Path.cwd()
    branch = git(root, "branch", "--show-current")
    git(root, "switch", "-qc", "later")
    for index in range(18):
        (root / f"snapshot-{index}-{'x' * 160}").touch()
    git(root, "add", ".")
    monkeypatch.setattr(activity.safe_state, "MAX_STATE_FILE_BYTES", 2048)
    git(root, "commit", "-qm", "test: other branch")
    sha = git(root, "rev-parse", "HEAD")
    at = datetime.fromtimestamp(int(git(root, "show", "-s", "--format=%ct", "HEAD")), UTC)
    append(
        archive,
        event(
            root,
            1,
            at=at,
            kind="commit",
            source="git-reconcile",
            branch=None,
            entity={"type": "commit", "sha": sha},
            evidence={},
        ),
    )
    git(root, "switch", "-q", branch)
    email = git(root, "config", "user.email")
    git(root, "config", "user.email", "")
    assert "Git identity" in cli(*COMMAND, "--json")
    git(root, "config", "user.email", email)
    preview = json.loads(cli(*COMMAND, "--json"))
    assert preview["events"][0]["partial"]
    cli(*COMMAND, "--apply")
    assert sha[:10] in cli("standup", "--offline")
    assert "DALE" in cli("status", "--offline")
    assert git(root, "branch", "--show-current") == branch
