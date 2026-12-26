"""Projects group repositories and only narrow what the personal views show."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event, current_thread
from unittest.mock import Mock

import pytest

from tests.integration import test_daily
from tests.integration.delivery_project import fake_writer
from tests.integration.test_daily import cli
from wade.cli.main import app
from wade.models.activity import Registration
from wade.models.cockpit_settings import ApplySettings, SetupOperation
from wade.models.job import Job
from wade.models.repo_groups import Scope
from wade.services import (
    approval,
    job_views,
    jobs,
    personal,
    registration,
    repo_groups,
    time_planning,
)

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
    # Its ID, because the name can change or go to another project meanwhile.
    assert f"ask --json --project {repo_groups.find('Mobile app').id}" in sent
    assert "That is one project, with these repositories: shared, web." in sent
    assert repo_groups.find("Mobile app").id in sent and "Mobile app" not in sent
    assert "--repo ALIAS" in sent and "project list --json" in sent


def test_an_import_reads_only_the_project(repos: dict[str, Path]) -> None:
    cli("project", "create", "Mobile", "shared")
    for name, root in repos.items():
        (root / "new.txt").write_text(name)
        for command in (
            ("config", "user.email", "dev@example.com"),
            ("config", "user.name", "Developer"),
            ("add", "new.txt"),
            ("commit", "-qm", f"Work on {name}"),
        ):
            subprocess.run(["git", *command], cwd=root, check=True)

    def found(*args: str) -> str:
        return cli("activity", "sync", "--dry-run", "--json", *args)

    heads = {
        name: subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
        for name, root in repos.items()
    }
    assert all(head in found() for head in heads.values())
    cli("activity", "sync", "--project", "Mobile")
    left = found()
    assert heads["shared"] not in left and heads["api"] in left and heads["web"] in left


def fail() -> None:
    raise OSError("Disk full")


def test_a_repository_that_comes_back_starts_without_projects(
    repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Clearing its projects can fail, and another terminal can add it at the same moment."""
    cli("project", "create", "Payments", "api")
    leaving = personal.by_alias("api")
    with monkeypatch.context() as patch:
        clear = Mock(side_effect=lambda gone: None if not gone else fail())
        patch.setattr(repo_groups, "forget", clear)
        notices = registration.apply(registration.remove("api"), command=[], confirm=False)
    assert "Disk full" in notices
    assert repo_groups.find("Payments").repositories
    # It cannot come back while WADE is unable to clear them.
    text = saved().read_text()
    saved().write_text("[]")
    assert "Invalid projects" in cli("repo", "add", str(repos["api"]), "--as", "api", ok=False)
    assert "api" not in {p.alias for p in personal.registry().projects}
    saved().write_text(text)
    with pytest.raises(personal.PersonalError, match="Unknown repository"):
        repo_groups.add("Payments", [leaving])
    cli("repo", "add", str(repos["api"]), "--as", "api")
    assert repo_groups.find("Payments").repositories == ()


def test_a_scope_holds_at_its_edges(
    repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("project", "create", "Payments", "api")
    cli("project", "create", "Empty")
    # An action of another repository exists, runs and has this ID. It is still out of reach.
    place = personal.by_alias("web")
    request = SetupOperation(
        root=place.root,
        common_dir=place.common_dir,
        alias="web",
        request=ApplySettings(action="apply", project="web", key="0" * 20),
    )
    job = Job(
        project="web",
        label="Save settings",
        subject="web",
        common=place.common_dir,
        request=request,
    )
    jobs.save(job)
    assert job.id[:8] in cli("jobs") and "No browser" in cli("jobs", "--project", "Payments")
    assert "No single action" in cli("jobs", "stop", job.id, "--project", "Payments", ok=False)
    assert jobs.live(job) and "Stopping" in cli("jobs", "stop", job.id, "--project", "none")

    # An account limit can depend on the folder, so it is never read for another repository.
    quota = Mock(return_value=None)
    monkeypatch.setattr(time_planning, "quota", quota)
    (repos["api"] / "tasks.md").write_text("")
    monkeypatch.chdir(repos["web"])
    cli("next", "--project", "Empty", "--quota", "codex/gpt-5")
    assert not quota.called
    cli("next", "--project", "Payments", "--quota", "codex/gpt-5")
    assert quota.call_args.kwargs["project"] == "api"


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Future[None]]]:
    """Start a change elsewhere and return once it stands in front of the lock, held by the test."""
    real, held, arrived = repo_groups.file_lock, current_thread(), Event()

    @contextmanager
    def lock(path: Path, **options: bool) -> Iterator[None]:
        if current_thread() is not held:
            with pytest.raises(BlockingIOError), real(path, **(options | {"blocking": False})):
                pass
            arrived.set()
        with real(path, **options):
            yield

    def start(change: Callable[[], object]) -> Future[None]:
        arrived.clear()
        going = pool.submit(change)
        assert arrived.wait(20)
        assert not going.done()
        return going

    monkeypatch.setattr(repo_groups, "file_lock", lock)
    with ThreadPoolExecutor(1) as pool:
        yield start


def test_a_view_never_mixes_two_moments(
    repos: dict[str, Path], waits: Callable[..., Future[None]]
) -> None:
    """Another terminal cannot finish a change between the two files that a view needs."""
    cli("project", "create", "Payments", "api")
    registry, under_way = personal.registry, []

    def change(*command: str) -> None:
        def once() -> object:
            patch.undo()
            before = registry()
            under_way.append(waits(lambda: cli(*command)))
            return before

        patch.setattr(personal, "registry", once)

    with pytest.MonkeyPatch.context() as patch:
        # It leaves its project while someone asks for the loose ones. It was not one of them yet.
        change("project", "remove", "Payments", "api")
        assert {p.alias for p in repo_groups.covered(Scope(project="none"))} == {"web", "shared"}
        under_way[-1].result(20)
        change("project", "add", "Payments", "web")
        assert repo_groups.listed().ungrouped == ("api", "web", "shared")
        under_way[-1].result(20)
        assert repo_groups.listed().ungrouped == ("api", "shared")
        # The same for one that leaves WADE and has never been without a project.
        change("repo", "remove", "web")
        assert {p.alias for p in repo_groups.covered(Scope(project="none"))} == {"api", "shared"}
        under_way[-1].result(20)
        change("repo", "add", str(repos["web"]), "--as", "web")
        assert repo_groups.covered(Scope(project="Payments")) == ()
        under_way[-1].result(20)
    assert repo_groups.covered(Scope(project="Payments")) == ()
    assert set(repo_groups.listed().ungrouped) == {"api", "web", "shared"}


def test_an_add_under_way_does_not_outlive_its_repository(
    repos: dict[str, Path], waits: Callable[..., Future[None]]
) -> None:
    """Unregistering waits for it, so that it clears what the other terminal just saved."""
    cli("project", "create", "Payments")
    leaving, registered, clearing = personal.by_alias("api"), repo_groups._registered, []

    def slow(found: tuple[Registration, ...]) -> tuple[Path, ...]:
        paths = registered(found)
        clearing.append(waits(lambda: repo_groups.forget(paths)))
        return paths

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(repo_groups, "_registered", slow)
        assert repo_groups.add("Payments", [leaving]).repositories == (leaving.common_dir,)
    clearing[0].result(20)
    assert repo_groups.find("Payments").repositories == ()
    # Someone chose "api". A repository that came back as something else is another choice.
    cli("repo", "remove", "api")
    cli("repo", "add", str(repos["api"]), "--as", "backend")
    cli("project", "add", "Payments", "backend")
    for change in (repo_groups.add, repo_groups.remove):
        with pytest.raises(personal.PersonalError, match="Unknown repository 'api'"):
            change("Payments", [leaving])
    assert repo_groups.find("Payments").repositories == (leaving.common_dir,)


def test_a_link_to_the_registry_cannot_block_it(repos: dict[str, Path]) -> None:
    """Registration holds the lock of its own file while it clears projects."""
    saved().unlink(missing_ok=True)
    saved().symlink_to(saved().with_name("repositories.json"))
    script = "from unittest.mock import patch; import sys; from wade.cli.main import app\n"
    script += "with patch('wade.services.registration.confirm_action', return_value=True): "
    command = [sys.executable, "-c", script + "app(['repo', 'remove', 'api'])"]
    done = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and "Cannot read your projects" in done.stdout + done.stderr
    assert "api" not in {p.alias for p in personal.registry().projects}


def test_stopping_stays_in_the_scope_and_a_name_never_selects_by_id(
    repos: dict[str, Path],
) -> None:
    cli("project", "create", "Payments", "api")
    assert "after stop" in cli("jobs", "--project", "Payments", "stop", "abc", ok=False)
    assert "Unknown project" in cli("jobs", "stop", "abc", "--project", "Gone", ok=False)
    first = repo_groups.find("Payments")
    # A conversation can still hold this ID after its project is gone.
    for name in (first.id, "0" * 12, "ABCDEF012345"):
        assert "look like the ID" in cli("project", "create", name, ok=False)
    # Someone can repeat a line while editing the file.
    text = saved().read_text()
    folder = json.dumps(str(first.repositories[0]))
    saved().write_text(text.replace(folder, f"{folder},{folder}"))
    assert len(json.loads(cli("today", "--project", "Payments", "--json"))["coverage"]) == len(
        json.loads(cli("today", "--repo", "api", "--json"))["coverage"]
    )
    assert saved().parent.stat().st_mode & 0o777 == 0o700


def test_the_board_commands_keep_their_earlier_names(project: Path) -> None:
    help_text = cli("project", "--help")
    assert "delete" in help_text and "sync" not in help_text
    assert "sync" in cli("board", "--help")
    for name in ("items", "rank", "pick", "sync"):
        assert cli("board", name, ok=False) == cli("project", name, ok=False)
    assert app.info.name == "wade"


def test_a_name_that_looks_like_exact_repositories_is_only_kept(repos: dict[str, Path]) -> None:
    """Earlier versions allowed it. One such name must not make every project unreadable."""
    cli("project", "create", "Payments", "api")
    cli("project", "create", "Other")
    text = saved().read_text().replace('"Other"', '"none.deadbeef"')
    saved().write_text(text)
    assert "none.deadbeef" in cli("project", "list")
    for wrong in ("none.deadbeef", "0123456789ab.deadbeef"):
        assert "look like the ID" in cli("project", "create", wrong, ok=False)
        assert "look like the ID" in cli("project", "rename", "Payments", wrong, ok=False)
    other = repo_groups.load().projects[1].id
    cli("project", "rename", other, "Other")
    assert "none.deadbeef" not in saved().read_text()
