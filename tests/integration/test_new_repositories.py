"""Find repositories on this computer and add the chosen ones with one approval."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import httpx
import pytest

from tests.integration import test_daily
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_daily import cli, git
from wade.config.loader import ConfigError
from wade.git.checkout import checkout_locations
from wade.git.repo import GitError
from wade.models.cockpit_projects import REQUEST, AddOperation, AddRepositories
from wade.models.daily import ProjectFacts
from wade.models.repo_groups import Scope
from wade.services import (
    approval,
    daily,
    jobs,
    new_repositories,
    personal,
    personal_hooks,
    registration,
    repo_groups,
)
from wade.services.cockpit_server import CockpitServer
from wade.utils import safe_state
from wade.utils.filelock import file_lock

project = test_daily.project


@pytest.fixture
def code(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """One registered repository, with others beside it."""
    code = tmp_path / "code"
    for name in ("api", "web", "Web", "notes app", "nested/deep"):
        # Some file systems treat two spellings of a name as one folder.
        if not (code / name).exists():
            git("clone", "-q", str(project), str(code / name))
    (code / "plain").mkdir()
    git("clone", "-q", str(project), str(code / ".hidden"))
    git("-C", str(code / "api"), "worktree", "add", "-q", str(code / "api-fix"), "-b", "fix")
    git("-C", str(code / "web"), "worktree", "add", "-q", str(code / "web-fix"), "-b", "fix")
    cli("repo", "add", str(code / "api"), "--as", "api")
    monkeypatch.chdir(code / "api")
    return code


def ask(tab: httpx.Client, action: str, **body: object) -> httpx.Response:
    return tab.post("/api/projects", json={"action": action, **body}, timeout=30)


def pick(root: Path, alias: str) -> dict[str, str]:
    """One row as the page sends it back."""
    try:
        found = checkout_locations(root)
    except GitError:
        return {"root": str(root), "alias": alias, "mark": "0" * 16}
    return {"root": str(root), "alias": alias, "mark": new_repositories.mark(*found)}


def test_find_lists_each_new_repository_once_and_reads_no_settings(
    code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("web", "notes app"):
        (code / name / ".wade.yml").write_text("provider: [broken")
    settings = Mock(side_effect=AssertionError("Nobody chose this repository"))
    monkeypatch.setattr("wade.services.registration.exclusions", settings)
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        # A folder that nobody may read hides only itself.
        shut = code / "a-shut"
        shut.mkdir(mode=0)
        answer = ask(tab, "find").raise_for_status().json()
        shut.chmod(0o700)
        found = {row["alias"]: row["root"] for row in answer["found"]}
        # The worktrees belong to a repository of this list and to a registered one.
        shut.rmdir()
        clones = {str(p.resolve()) for p in code.iterdir() if (p / ".git").is_dir()}
        assert set(found.values()) == clones - {str(code / "api"), str(code / ".hidden")}
        assert "notes-app" in found and "web" in {name.casefold() for name in found}
        assert len({name.casefold() for name in found}) == len(found)
        assert answer["looked"] == [str(code)] and not answer["more"]
        assert (
            ask(tab, "look", path=str(code / "nested/deep")).json()["found"][0]["alias"] == "deep"
        )
        # A worktree stands for its repository.
        assert ask(tab, "look", path=str(code / "web-fix")).json()["found"][0]["root"] == str(
            code / "web"
        )
        for path, reason in (
            (str(code / "api-fix"), "registered already, as api"),
            (str(code / "plain"), "no Git repository"),
            ("web", "whole path"),
        ):
            refused = ask(tab, "look", path=path)
            assert refused.status_code == 400 and reason in refused.json()["message"]
    with CockpitServer("api", offline=True, quota=None) as ui, browser(ui) as tab:
        assert ask(tab, "find").status_code == 400
    assert not settings.called


def test_the_repositories_on_screen_are_read_first(
    code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("web", "notes app", "nested/deep"):
        cli("repo", "add", str(code / name), "--as", name[:3])
    asked: list[tuple[str, float]] = []

    def slow(facts: ProjectFacts, *_: object, deadline: float | None, **__: object) -> ProjectFacts:
        asked.append(
            (facts.project.alias, round(deadline - time.monotonic(), -1) if deadline else 0)
        )
        return facts

    monkeypatch.setattr(daily, "_providers", slow)
    names = [p.alias for p in personal.registry().projects]
    view = daily.collect(seconds=1200)
    assert asked == [(name, 1200 / left) for name, left in zip(names, (4, 3, 2, 1), strict=True)]
    asked.clear()
    # Two on screen share the time with all the others as one.
    first = daily.collect(seconds=1200, first=("web", "nes"))
    assert asked[:2] == [("web", 400), ("nes", 600)]
    assert [name for name, _ in asked[2:]] == ["api", "not"]
    # A project can have many repositories. Their names alone must not stop the reading.
    many = [f"a-repository-with-a-long-name-{n}" for n in range(200)]
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        tab.post("/api/today", json={"first": many}, timeout=60).raise_for_status()
    # The result has the order of the registry either way.
    assert [c.project for c in first.coverage] == [c.project for c in view.coverage]


def test_one_approval_adds_exactly_the_chosen_ones(
    code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Payments", "api")
    group = repo_groups.find("Payments").id
    started = Mock(return_value=Mock(id="1" * 32))
    monkeypatch.setattr(jobs, "launch", started)
    choice = {"hooks": False, "chat_tasks": False, "project": group}
    names = {"web": code / "web", "notes": code / "notes app"}
    picks = [pick(root, alias) for alias, root in names.items()]
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        ui.hosts = True
        for wrong in (
            [pick(code / "plain", "plain")],
            [pick(code / "web-fix", "web")],
            [pick(code / "api", "again")],
            [pick(code / "web", "api")],
            [{**picks[0], "mark": "0" * 16}],  # Another repository was in this folder then.
            [picks[0], {**picks[0], "alias": "twice"}],
        ):
            assert ask(tab, "add", repositories=wrong, **choice).status_code == 400
        gone = {**choice, "project": "0" * 12}
        assert ask(tab, "add", repositories=picks, **gone).status_code == 400
        assert not started.called
        assert ask(tab, "add", repositories=picks, **choice).json()["job"] == "1" * 32
    [op] = started.call_args.args
    assert (
        isinstance(op, AddOperation) and started.call_args.kwargs["subject"] == "Repository setup"
    )

    shown: list[str] = []
    monkeypatch.setattr(jobs, "show", lambda facts: shown.extend(f.value for f in facts))
    confirm = Mock(return_value=False)
    monkeypatch.setattr(approval, "confirm_action", confirm)
    with pytest.raises(jobs.DeclinedError, match="Nothing was registered"):
        new_repositories.perform(op)
    assert [p.alias for p in personal.registry().projects] == ["api"]
    assert shown[0] == "Payments"
    assert all(str(root) in shown[1] for root in names.values()) and "api" not in shown[1]
    assert confirm.call_args.args[0] == "Add 2 repositories to WADE?"
    command = shlex.split(confirm.call_args.args[1])
    assert command[:3] == ["wade", "repo", "add-selection"]
    assert json.loads(command[3]) == {"action": "add", "repositories": picks, **choice}

    confirm.return_value = True
    look = Mock(return_value=())
    monkeypatch.setattr(personal_hooks, "detected", look)
    assert "Added 2 repositories" in new_repositories.perform(op)
    assert look.call_count == 1  # However many repositories there are.
    added = {p.alias: p for p in personal.registry().projects}
    assert set(added) == {"api", "web", "notes"}
    assert not added["web"].hooks and not added["web"].chat_tasks
    listed = json.loads(cli("project", "list", "--json"))
    assert listed["projects"][0]["repositories"] == ["api", "web", "notes"]
    with pytest.raises(ConfigError, match="changed"):
        new_repositories.perform(op)  # The same request again adds nothing twice.


def test_copied_selection_registers_and_joins_in_one_transaction(
    code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Payments", "api")
    group = repo_groups.find("Payments").id
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        ui.hosts = False
        command = (
            ask(
                tab,
                "add",
                project=group,
                hooks=False,
                chat_tasks=False,
                repositories=[pick(code / "web", "web"), pick(code / "notes app", "notes")],
            )
            .raise_for_status()
            .json()["command"]
        )
    args = shlex.split(command)[-3:]
    confirm = Mock(return_value=False)
    monkeypatch.setattr(approval, "confirm_action", confirm)
    assert "Nothing was registered" in cli(*args, ok=False)
    assert [p.alias for p in personal.registry().projects] == ["api"]

    def delete_project(*_: str) -> bool:
        cli("project", "delete", "Payments")
        return True

    confirm.side_effect = delete_project
    assert "Nothing was registered" in cli(*args, ok=False)
    assert [p.alias for p in personal.registry().projects] == ["api"]
    cli("project", "create", "Payments")
    confirm.reset_mock()
    confirm.side_effect = None
    confirm.return_value = True
    assert "Unknown" in cli(*args, ok=False)
    confirm.assert_not_called()
    request = json.loads(args[2])
    request["project"] = repo_groups.find("Payments").id
    assert "Added 2 repositories" in cli(*args[:2], json.dumps(request))
    confirm.assert_called_once()
    assert {p.alias for p in repo_groups.covered(Scope(project="Payments"))} == {"web", "notes"}


@pytest.mark.skipif(shutil.which("sh") is None, reason="requires a POSIX shell")
def test_long_terminal_selection_preserves_standard_input(tmp_path: Path) -> None:
    request = AddRepositories.model_validate(
        {
            "action": "add",
            "hooks": False,
            "chat_tasks": False,
            "repositories": [
                {
                    "root": "/code/" + "folder/" * 450 + str(i),
                    "alias": f"repo-{i}",
                    "mark": "0" * 16,
                }
                for i in range(50)
            ],
        }
    )
    code = "import os, sys; print(os.fdopen(int(sys.argv[-1])).read(), end=''); print(input())"
    command = new_repositories._command([sys.executable, "-c", code], request)
    assert "--selection-fd 3" in command
    script = tmp_path / "register.sh"
    script.write_text(command, encoding="utf-8")
    result = subprocess.run(
        ["sh", script], input="approve\n", text=True, capture_output=True, check=True
    )
    assert result.stdout == request.model_dump_json() + "\napprove\n"


def test_a_selection_too_large_to_save_is_refused_before_approval(
    code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = AddRepositories.model_validate(
        {
            "action": "add",
            "hooks": False,
            "chat_tasks": False,
            "repositories": [pick(code / "web", "web")],
        }
    )
    confirm = Mock(return_value=True)
    monkeypatch.setattr(approval, "confirm_action", confirm)
    op = new_repositories.ready(request).request
    assert isinstance(op, AddOperation)
    limit = len(personal.registry().model_dump_json().encode())
    monkeypatch.setattr(safe_state, "MAX_STATE_FILE_BYTES", limit)
    with pytest.raises(ConfigError, match="registry size limit"):
        new_repositories.perform(op, show=Mock())
    confirm.assert_not_called()
    assert [p.alias for p in personal.registry().projects] == ["api"]


def test_registration_reuses_each_validation_deadline(
    code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    picked = [pick(code / "web", "web"), pick(code / "notes app", "notes")]
    request = AddRepositories.model_validate(
        {"action": "add", "hooks": False, "chat_tasks": False, "repositories": picked}
    )
    git_reads: list[float] = []

    def read(folder: Path, *, end: float) -> tuple[Path, Path]:
        git_reads.append(end)
        return checkout_locations(folder, end=end)

    monkeypatch.setattr(registration, "checkout_locations", read)
    op = new_repositories.ready(request).request
    assert isinstance(op, AddOperation)
    assert len(git_reads) == 4 and len(set(git_reads)) == 1
    git_reads.clear()

    verify = new_repositories.cockpit_settings.verify
    phases: list[float] = []

    def check(root: Path, common: Path, *, end: float) -> None:
        phases.append(end)
        verify(root, common, end=end)

    monkeypatch.setattr(new_repositories.cockpit_settings, "verify", check)
    monkeypatch.setattr(approval, "confirm_action", lambda *_: True)
    assert "Added 2 repositories" in new_repositories.perform(op, show=lambda facts: None)
    assert len(git_reads) == 4 and set(git_reads) == {phases[0]}
    first, same, *after_approval = phases
    assert len(after_approval) == 4 and len(set(after_approval)) == 1
    assert first == same < after_approval[0]


def test_published_selection_reports_a_coverage_failure_without_undoing_membership(
    code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Payments")
    request = AddRepositories.model_validate(
        {
            "action": "add",
            "hooks": False,
            "chat_tasks": False,
            "repositories": [pick(code / "web", "web")],
            "project": repo_groups.find("Payments").id,
        }
    )
    op = new_repositories.ready(request).request
    assert isinstance(op, AddOperation)
    commit = registration.save_registry
    saved = Mock(side_effect=[None, personal.PersonalError("Could not write coverage")])

    def publish(value: Any) -> None:
        saved()
        commit(value)

    monkeypatch.setattr(registration, "save_registry", publish)
    monkeypatch.setattr(approval, "confirm_action", lambda *_: True)
    result = new_repositories.perform(op, show=lambda facts: None)
    assert "Added 1 repository" in result and "Coverage" in result
    assert repo_groups.find("Payments").repositories == (personal.by_alias("web").common_dir,)


def test_a_grouped_registration_stays_grouped_after_a_registry_sync_failure(
    code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Payments")
    request = AddRepositories.model_validate(
        {
            "action": "add",
            "hooks": False,
            "chat_tasks": False,
            "repositories": [pick(code / "web", "web")],
            "project": repo_groups.find("Payments").id,
        }
    )
    op = new_repositories.ready(request).request
    assert isinstance(op, AddOperation)
    commit = registration.save_registry
    writes = 0

    def publish(value: Any) -> None:
        nonlocal writes
        commit(value)
        writes += 1
        if writes == 1:
            raise personal.PersonalError("Could not sync the registry directory")

    monkeypatch.setattr(registration, "save_registry", publish)
    monkeypatch.setattr(approval, "confirm_action", lambda *_: True)
    result = new_repositories.perform(op, show=lambda facts: None)
    assert "Added 1 repository" in result and "directory sync" in result
    assert repo_groups.find("Payments").repositories == (personal.by_alias("web").common_dir,)


def test_a_project_sync_failure_rolls_back_before_registration(
    code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Payments")
    request = AddRepositories.model_validate(
        {
            "action": "add",
            "hooks": False,
            "chat_tasks": False,
            "repositories": [pick(code / "web", "web")],
            "project": repo_groups.find("Payments").id,
        }
    )
    op = new_repositories.ready(request).request
    assert isinstance(op, AddOperation)
    write = safe_state.atomic_write_state_file

    def fail_after_replacing(
        path: Path, folder: tuple[str, ...], name: str, data: bytes, **options: Any
    ) -> bool:
        written = write(path, folder, name, data, **options)
        if name == "projects.json" and str(code / "web" / ".git").encode() in data:
            assert written
            return False
        return written

    monkeypatch.setattr(safe_state, "atomic_write_state_file", fail_after_replacing)
    monkeypatch.setattr(approval, "confirm_action", lambda *_: True)
    with pytest.raises(personal.PersonalError, match="Cannot save"):
        new_repositories.perform(op, show=lambda facts: None)
    assert repo_groups.find("Payments").repositories == ()
    assert [project.alias for project in personal.registry().projects] == ["api"]


@pytest.mark.parametrize("change", ["rules", "origin"])
def test_a_change_to_effective_settings_needs_another_registration_preview(
    code: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    git("-C", str(code / "web"), "remote", "set-url", "origin", "https://github.com/acme/web")
    request = AddRepositories.model_validate(
        {
            "action": "add",
            "hooks": False,
            "chat_tasks": False,
            "repositories": [pick(code / "web", "web")],
        }
    )
    op = new_repositories.ready(request).request
    assert isinstance(op, AddOperation)

    def change_settings(*_: str) -> bool:
        if change == "origin":
            git("-C", str(code / "web"), "remote", "set-url", "origin", "https://github.com/acme/o")
        else:
            (code / "web" / ".wade.yml").write_text("exclude: {branches: ['private']}\n")
        return True

    monkeypatch.setattr(approval, "confirm_action", change_settings)
    with pytest.raises(ConfigError, match="settings changed"):
        new_repositories.perform(op, show=lambda facts: None)
    assert [project.alias for project in personal.registry().projects] == ["api"]


def test_a_settings_change_during_the_last_batch_verification_refuses_publication(
    code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = AddRepositories.model_validate(
        {
            "action": "add",
            "hooks": False,
            "chat_tasks": False,
            "repositories": [pick(code / "web", "web")],
        }
    )
    op = new_repositories.ready(request).request
    assert isinstance(op, AddOperation)
    verify = new_repositories._verify
    approved = False
    round_number = 0

    def confirmation(*_: str) -> bool:
        nonlocal approved
        approved = True
        return True

    def check(operation: AddOperation, end: float) -> None:
        nonlocal round_number
        verify(operation, end)
        if approved:
            round_number += 1
            if round_number == 2:
                (code / "web" / ".wade.yml").write_text("exclude: {branches: ['private']}\n")

    monkeypatch.setattr(approval, "confirm_action", confirmation)
    monkeypatch.setattr(new_repositories, "_verify", check)
    with pytest.raises(ConfigError, match="settings changed"):
        new_repositories.perform(op, show=lambda _: None)
    assert [project.alias for project in personal.registry().projects] == ["api"]


@pytest.mark.parametrize("changed", ["folder", "git pointer", "settings"])
def test_a_checkout_changed_during_the_last_batch_read_is_never_registered(
    code: Path, monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    original = code / "web"
    replacement = code / "replacement"
    shutil.copytree(original, replacement)
    marker = original / ".git"
    if changed == "git pointer":
        separate = code / "original-git"
        marker.rename(separate)
        marker.write_text(f"gitdir: {separate}\n")
    other = code / "notes app"
    request = AddRepositories.model_validate(
        {
            "action": "add",
            "hooks": False,
            "chat_tasks": False,
            "repositories": [pick(original, "web"), pick(other, "notes")],
        }
    )
    op = new_repositories.ready(request).request
    assert isinstance(op, AddOperation)
    origin = new_repositories.origin_repository
    settings = personal.effective_settings
    approved = False

    def confirm(*_: str) -> bool:
        nonlocal approved
        approved = True
        return True

    def read(path: Path, **options: Any) -> str | None:
        if approved and path == other:
            if changed == "git pointer":
                marker.write_text(f"gitdir: {replacement / '.git'}\n")
            elif changed == "folder":
                original.rename(code / "earlier")
                replacement.rename(original)
        return origin(path, **options)

    def read_settings(repo: Any, origin: str | None, **options: Any) -> Any:
        if approved and changed == "settings" and repo.root == other:
            (original / ".wade.yml").write_text("exclude: {paths: ['private']}")
        return settings(repo, origin, **options)

    monkeypatch.setattr(approval, "confirm_action", confirm)
    monkeypatch.setattr(new_repositories, "origin_repository", read)
    monkeypatch.setattr(personal, "effective_settings", read_settings)
    with pytest.raises(ConfigError, match=r"folders|settings changed"):
        new_repositories.perform(op, show=lambda _: None)
    assert [project.alias for project in personal.registry().projects] == ["api"]


@pytest.mark.parametrize("kind", ["directory", "pipe"])
def test_a_special_settings_path_is_refused_without_reading_it(
    code: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    if kind == "pipe" and not hasattr(os, "mkfifo"):
        pytest.skip("requires a POSIX named pipe")
    request = AddRepositories.model_validate(
        {
            "action": "add",
            "hooks": False,
            "chat_tasks": False,
            "repositories": [pick(code / "web", "web")],
        }
    )
    op = new_repositories.ready(request).request
    assert isinstance(op, AddOperation)

    def replace(*_: str) -> bool:
        path = code / "web" / ".wade.yml"
        if kind == "directory":
            path.mkdir()
        else:
            os.mkfifo(path)
        return True

    monkeypatch.setattr(approval, "confirm_action", replace)
    with pytest.raises(personal.PersonalError, match="regular file"):
        new_repositories.perform(op, show=lambda facts: None)
    assert [project.alias for project in personal.registry().projects] == ["api"]


@pytest.mark.parametrize("changed", [False, True])
def test_project_registration_holds_its_lock_until_after_rechecking_settings(
    code: Path, monkeypatch: pytest.MonkeyPatch, changed: bool
) -> None:
    cli("project", "create", "Payments")
    group = repo_groups.find("Payments")
    root = code / "web"
    request = AddRepositories.model_validate(
        {
            "action": "add",
            "repositories": [pick(root, "web")],
            "hooks": False,
            "chat_tasks": False,
            "project": group.id,
        }
    )
    operation = new_repositories.ready(request).request
    assert isinstance(operation, AddOperation)
    replace = repo_groups._replace

    def save_then_change(*args: Any, **kwargs: Any) -> Any:
        result = replace(*args, **kwargs)
        if any(group.id == item.id and item.repositories for item in result.projects):
            with monkeypatch.context() as other_terminal:
                other_terminal.setattr(tempfile, "tempdir", str(code))
                with pytest.raises(BlockingIOError), repo_groups._lock(blocking=False):
                    pytest.fail("Another terminal owns the Projects file")
            if changed:
                (root / ".wade.yml").write_text("exclude: {paths: ['private']}")
        return result

    monkeypatch.setattr(repo_groups, "_replace", save_then_change)
    monkeypatch.setattr(approval, "confirm_action", lambda *_: True)
    if changed:
        with pytest.raises(ConfigError, match="settings changed"):
            new_repositories.perform(operation, show=lambda _: None)
        assert repo_groups.find("Payments") == group
        assert [project.alias for project in personal.registry().projects] == ["api"]
    else:
        assert "Added 1 repository" in new_repositories.perform(operation, show=lambda _: None)
        web = personal.by_alias("web")
        assert repo_groups.find("Payments").repositories == (web.common_dir,)


def test_an_unavailable_project_lock_does_not_hide_the_cockpit(code: Path) -> None:
    lock = Path.home() / ".wade/personal/projects.lock"
    lock.unlink(missing_ok=True)
    target = code / "unrelated.txt"
    target.write_text("Unrelated data")
    lock.symlink_to(target)
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        overview = tab.post("/api/today").raise_for_status().json()
    assert "api" in overview["marks"]
    assert "Cannot lock your projects" in overview["projects"]["problem"]
    assert target.read_text() == "Unrelated data"


def test_a_stop_never_separates_them_from_their_project(
    code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Payments")
    picks = [pick(code / "web", "web")]
    asked = {"action": "add", "repositories": picks, "hooks": False, "chat_tasks": False}
    request = REQUEST.validate_python(asked | {"project": repo_groups.find("Payments").id})
    assert isinstance(request, AddRepositories)
    op = new_repositories.ready(request).request
    assert isinstance(op, AddOperation)
    monkeypatch.setattr(jobs, "show", lambda facts: None)
    monkeypatch.setattr(approval, "confirm_action", lambda *_: True)
    publish = registration.save_registry

    def refused(*_: object) -> None:
        # The project has them first, and nobody can delete it before they are registered.
        assert (code / "web/.git").resolve() in repo_groups.load().projects[0].repositories
        path = Path.home() / ".wade/personal/projects.json"
        with (
            pytest.raises(BlockingIOError),
            file_lock(path, create_parent=False, resolve_path=False, blocking=False),
        ):
            pass
        raise personal.PersonalError("Cannot save the personal registry.")

    monkeypatch.setattr(registration, "save_registry", refused)
    with pytest.raises(personal.PersonalError, match="Cannot save"):
        new_repositories.perform(op)
    assert not repo_groups.load().projects[0].repositories
    monkeypatch.setattr(registration, "save_registry", publish)
    install = registration._install

    def stopped(*args: Any) -> None:
        install(*args)
        monkeypatch.setattr(jobs, "_deferred", True)  # The signal arrives while it saves.

    monkeypatch.setattr(registration, "_install", stopped)
    with pytest.raises(jobs.Stopped, match="after this change was saved"):
        new_repositories.perform(op)
    [group] = repo_groups.listed().projects
    assert group.repositories == ("web",)


def test_what_changes_before_the_approval_stops_it(
    code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Payments")
    group = repo_groups.find("Payments").id
    asked = {
        "action": "add",
        "repositories": [pick(code / "web", "web")],
        "hooks": False,
        "chat_tasks": False,
        "project": group,
    }
    request = REQUEST.validate_python(asked)
    assert isinstance(request, AddRepositories)
    op = new_repositories.ready(request).request
    assert isinstance(op, AddOperation)
    monkeypatch.setattr(jobs, "show", lambda facts: None)

    def meanwhile(*command: str) -> Mock:
        def confirm(question: str, line: str) -> bool:
            cli(*command)
            return True

        return Mock(side_effect=confirm)

    # Another terminal registered something else. The approval was about another list.
    monkeypatch.setattr(
        approval, "confirm_action", meanwhile("repo", "add", str(code / "nested/deep"))
    )
    with pytest.raises(personal.PersonalError, match="Registration changed"):
        new_repositories.perform(op)
    assert {p.alias for p in personal.registry().projects} == {"api", "deep"}
    # The same place, and another repository in it.
    first = code / "web-before"

    def replace(question: str, line: str) -> bool:
        (code / "web").rename(first)
        git("clone", "-q", str(code / "api"), str(code / "web"))
        return True

    monkeypatch.setattr(approval, "confirm_action", replace)
    with pytest.raises(ConfigError, match="changed"):
        new_repositories.perform(op)
    shutil.rmtree(code / "web")
    first.rename(code / "web")
    # The approval was about the project as well.
    for change in (
        ("project", "add", "Payments", "deep"),
        ("project", "rename", "Payments", "Billing"),
        ("project", "delete", "Billing"),
    ):
        monkeypatch.setattr(approval, "confirm_action", meanwhile(*change))
        with pytest.raises(personal.PersonalError, match="changed meanwhile"):
            new_repositories.perform(op)
    assert {p.alias for p in personal.registry().projects} == {"api", "deep"}


def test_a_search_that_runs_out_of_time_says_so(
    code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(new_repositories, "_SECONDS", -1.0)
    found = new_repositories.find()
    assert found.more and not found.found and not found.looked
    # Git itself gets only the time that is left.
    with pytest.raises(GitError, match="took too long"):
        checkout_locations(code / "web", end=time.monotonic())
