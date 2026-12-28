"""Try a draft recipe through the page's server, then save it and ask the CLI."""

from __future__ import annotations

import json
import shlex
import threading
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import httpx
import pytest
from typer.testing import CliRunner

from tests.integration import test_delivery_preview
from tests.integration.test_cockpit_actions import browser, refresh
from tests.integration.test_cockpit_settings import settings
from tests.integration.test_delivery_preview import RULES, approve, git, publish_config
from wade.cli.main import app
from wade.config.loader import ConfigError
from wade.config.recipes import parse_settings
from wade.git.checkout import checkout_locations
from wade.git.delivery import MissingBaseError
from wade.git.repo import GitError
from wade.models.recipe import AcceptedPlan
from wade.providers.clickup import MissingClickUpTokenError
from wade.services import delivery_preview, preferences, requirements
from wade.services.cockpit_server import CockpitServer
from wade.utils.http import HTTPClient

project = test_delivery_preview.project
MINE = {
    "recipes": {
        "definitions": {
            "with-magoo": {"implementation_review": {"runner": "magoo", "max_rounds": 1}}
        }
    }
}


def refused(tab: httpx.Client, action: str, **data: object) -> str:
    reply = tab.post("/api/settings", json={"action": action, "project": ".", **data})
    assert reply.status_code == 400, reply.text
    return str(reply.json()["message"])


def by_key(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {stage["key"]: stage for stage in view["stages"]}


def cli_facts(*args: str) -> str:
    result = CliRunner().invoke(app, ["implement", "42", "--preview", *args])
    assert result.exit_code == 0, result.output
    return result.output


def accept_a_plan(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = delivery_preview.preview(root, "42", use_brief=True)
    plan = AcceptedPlan(
        task=seen.key, scope_digest=seen.scope_digest, content="Keep one retry.", reviewed=True
    )
    match = delivery_preview.PlanMatch(task=seen.key, base=seen.target.base, plan=plan)
    monkeypatch.setattr(
        delivery_preview,
        "saved_plan",
        lambda checkout, task_id, explicit, *, reuse, **rules: match if reuse else None,
    )


@pytest.mark.parametrize("planned", [False, True])
def test_the_draft_preview_agrees_with_the_cli_once_saved(
    project: Path, monkeypatch: pytest.MonkeyPatch, planned: bool
) -> None:
    publish_config(project, RULES)
    approve(project, monkeypatch)
    if planned:
        accept_a_plan(project, monkeypatch)
    _, common = checkout_locations(project)
    before = (project / ".wade.yml").read_bytes()
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        revision = settings(tab, "inspect")["config"]["revision"]
        draft = {"revision": revision, "patch": MINE}
        copied = settings(tab, "copy_recipe", source="feature", revision=revision, patch={})
        assert copied == {"settings": {}}
        trial = settings(tab, "try_task", task=" 42 ", recipe="with-magoo", **draft)
        assert trial["task"] == "42 · Duplicate retries"
        assert (trial["complexity"], trial["plan"]) == ("easy", "accepted" if planned else "new")
        situation = {"complexity": trial["complexity"], "plan": trial["plan"]}
        view = settings(tab, "recipe", recipe="with-magoo", **situation, **draft)
        stages = by_key(view)
        assert not view["problem"]
        assert stages["plan"]["state"] == ("skipped" if planned else "runs")
        assert stages["plan_review"]["state"] == ("skipped" if planned else "runs")
        assert stages["implementation_review"]["detail"].startswith("magoo · standard")
        assert "1 round max" in stages["implementation_review"]["detail"]
        assert stages["checks"]["lines"] == ["./scripts/check.sh"]
        # Looking at a draft leaves nothing behind that a later approval could pick up.
        assert (project / ".wade.yml").read_bytes() == before
        assert not (common / ".wade/setup" / preferences._PREVIEW).exists()

    edit = preferences.Edit(revision=revision, patch=MINE)
    preferences.propose(project, edit)
    proposal = json.loads((common / ".wade/setup" / preferences._PREVIEW).read_text())
    publish_config(project, proposal["content"])
    place, _, command = trial["command"].partition(" && ")
    args = shlex.split(command)
    assert args[:3] == ["wade", "implement", "--preview"] and args[-2:] == ["--", "42"]
    # It names its own checkout, so any terminal will do.
    monkeypatch.chdir(project.parent)
    monkeypatch.chdir(shlex.split(place)[-1])
    assert Path.cwd() == project
    said = cli_facts(*args[3:-2])
    for fact in trial["facts"]:
        if fact["label"] not in ("Target", "Rules"):  # The commit and its settings are new.
            assert fact["value"].splitlines()[0] in said, fact
    # Each stage that calls a tool says what the CLI says about it.
    labels = {"write": "Writer", "implementation_review": "Before push", "pr_review": "On ready PR"}
    if not planned:
        labels |= {"plan": "Plan", "plan_review": "Plan review"}
    facts = {fact["label"]: fact["value"] for fact in trial["facts"]}
    for key, label in labels.items():
        assert stages[key]["detail"] and facts[label].startswith(stages[key]["detail"]), key
    saved = parse_settings((project / ".wade.yml").read_bytes())
    assert saved.recipes.definitions["with-magoo"].planning is None


def test_a_recipe_that_cannot_run_keeps_every_stage_within_reach(project: Path) -> None:
    (project / ".wade.yml").write_text(RULES + "project: {required_reviews: [plan_review]}\n")
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        revision = settings(tab, "inspect")["config"]["revision"]
        ask = {"revision": revision, "patch": {}}
        view = settings(tab, "recipe", recipe="quick-fix", **ask)
        assert "quick-fix cannot skip plan_review" in view["problem"]
        stages = by_key(view)
        assert len(stages) == 12 and {s["state"] for s in stages.values()} == {"unknown"}
        assert stages["plan_review"]["required"]
        assert not settings(tab, "recipe", recipe="quick-fix", plan="accepted", **ask)["problem"]
        assert not settings(tab, "recipe", recipe="feature", **ask)["problem"]
        assert "Unknown recipe" in settings(tab, "recipe", recipe="missing", **ask)["problem"]

        # A mistake anywhere in the draft reads the same way, whichever recipe is open.
        broken = {"recipes": {"defaults": {"plan_review": {"runner": "github"}}}}
        view = settings(tab, "recipe", recipe="feature", revision=revision, patch=broken)
        assert "plan_review requires wade or comitia" in view["problem"]
        assert list(by_key(view)) == list(stages)
        stale = {"revision": "older", "patch": {}}
        assert "changed" in settings(tab, "recipe", recipe="feature", **stale)["problem"]
        assert "changed" in refused(tab, "copy_recipe", source="feature", **stale)
        assert "Run wade ui online" in refused(tab, "try_task", task="42", recipe="feature", **ask)


def test_unfinished_tracker_setup_does_not_block_viewing_or_copying(project: Path) -> None:
    (project / ".wade.yml").write_text(RULES)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        editor = settings(tab, "inspect")
        assert len(editor["outline"]) == 12
        draft = {
            "revision": editor["config"]["revision"],
            "patch": {"provider": {"name": "clickup"}, **MINE},
        }
        view = settings(tab, "recipe", recipe="with-magoo", **draft)
        assert by_key(view)["implementation_review"]["tools"] == ["magoo"]
        copied = settings(tab, "copy_recipe", source="with-magoo", **draft)
        assert copied["settings"]["implementation_review"]["max_rounds"] == 1
        assert "list_id" in refused(tab, "try_task", recipe="with-magoo", task="42", **draft)
        assert "list_id" in refused(tab, "preview", **draft)


def test_a_draft_cannot_choose_where_tasks_are_read(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish_config(project, RULES + "exclude: {tasks: ['43']}\n")
    approve(project, monkeypatch)
    read = Mock(side_effect=AssertionError("Unapproved tracker"))
    monkeypatch.setattr("wade.providers.clickup.ClickUpProvider.__init__", read)
    elsewhere = {
        "provider": {
            "name": "clickup",
            "api_token_env": "SOMETHING_ELSE",
            "settings": {"team_id": "700", "list_id": "900"},
        },
        "exclude": None,
        "project": {"base_branch": "feature/checkout"},
    }
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        revision = settings(tab, "inspect")["config"]["revision"]
        draft = {"revision": revision, "patch": elsewhere, "recipe": "feature"}
        trial = settings(tab, "try_task", task="42", **draft)
        assert trial["base"] == "trunk" and trial["task"].startswith("42")
        assert "excluded" in refused(tab, "try_task", task="43", **draft)
        # A filter that has not reached the base branch yet already counts here.
        (project / ".wade.yml").write_text(RULES + "exclude: {tasks: ['42']}\n")
        revision = settings(tab, "inspect")["config"]["revision"]
        assert "excluded" in refused(
            tab, "try_task", task="42", recipe="feature", revision=revision, patch={}
        )
    read.assert_not_called()


def test_a_slow_tracker_does_not_hold_up_the_page(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish_config(project, RULES)
    approve(project, monkeypatch)
    reading, answer = threading.Event(), threading.Event()
    preview = delivery_preview.preview

    def slow(*args: Any, **kwargs: Any) -> Any:
        reading.set()
        assert answer.wait(30)
        return preview(*args, **kwargs)

    monkeypatch.setattr(delivery_preview, "preview", slow)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        ask = {"revision": settings(tab, "inspect")["config"]["revision"], "patch": {}}
        found: list[dict[str, Any]] = []
        trial = threading.Thread(
            target=lambda: found.append(
                settings(tab, "try_task", task="42", recipe="feature", **ask)
            )
        )
        trial.start()
        try:
            assert reading.wait(30)
            assert settings(tab, "recipe", recipe="feature", **ask)["stages"]
            assert not found
        finally:
            answer.set()
            trial.join(30)
        assert found[0]["base"] == "trunk"


@pytest.mark.parametrize("where", ["base", "checkout"])
def test_a_hidden_task_file_is_never_read(
    project: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    hidden = RULES + "exclude: {paths: [ISSUES.md]}\n"
    publish_config(project, hidden if where == "base" else RULES)
    approve(project, monkeypatch)
    (project / ".wade.yml").write_text(hidden if where == "checkout" else RULES)
    read = Mock(side_effect=AssertionError("Hidden file"))
    monkeypatch.setattr("wade.providers.markdown.MarkdownIssueProvider.read_task", read)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        ask = {"revision": settings(tab, "inspect")["config"]["revision"], "patch": {}}
        said = refused(tab, "try_task", task="42", recipe="feature", **ask)
        assert "The task file is excluded" in said
    read.assert_not_called()


@pytest.mark.parametrize(
    ("problem", "shown"),
    [
        (ValueError("A GitHub issue ID must be a positive decimal number."), True),
        (MissingClickUpTokenError("Set TEAM_TOKEN to use ClickUp."), True),
        (MissingBaseError("Cannot find 'trunk' on origin."), True),
        # These can quote what Git or the provider sent.
        (GitError("fatal: secret payload"), False),
        (json.JSONDecodeError("Expecting value", "secret payload", 0), False),
    ],
)
def test_a_task_that_cannot_be_read_says_why(
    project: Path, monkeypatch: pytest.MonkeyPatch, problem: Exception, shown: bool
) -> None:
    publish_config(project, RULES)
    approve(project, monkeypatch)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        ask = {"revision": settings(tab, "inspect")["config"]["revision"], "patch": {}}
        said = refused(tab, "try_task", task="4 2", recipe="feature", **ask)
        assert "4 2" in said
        monkeypatch.setattr(delivery_preview, "resolve_task", Mock(side_effect=problem))
        body = {"action": "try_task", "project": ".", "task": "42", "recipe": "feature", **ask}
        reply = tab.post("/api/settings", json=body)
        assert reply.status_code >= 400
        assert (str(problem) in reply.text.replace("\\u0027", "'")) == shown
        assert "secret" not in reply.text


def test_trying_a_draft_leaves_the_setup_approval_alone(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    approve(project, monkeypatch)
    publish_config(project, RULES)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        _, common = checkout_locations(project)
        files = {p: p.read_bytes() for p in (common / ".wade/setup").rglob("*") if p.is_file()}
        assert files
        ask = {"revision": settings(tab, "inspect")["config"]["revision"], "patch": {}}
        assert settings(tab, "try_task", task="42", recipe="feature", **ask)["base"] == "trunk"
        refused(tab, "try_task", task="missing", recipe="feature", **ask)
        assert {p: p.read_bytes() for p in files} == files


@pytest.mark.parametrize(
    "change",
    [
        {"provider": {"name": "github"}},
        {"exclude": {"paths": ["docs/**"]}},
        {"knowledge": {"enabled": True}},
    ],
)
def test_no_command_when_publishing_the_draft_changes_what_wade_may_read(
    project: Path, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any]
) -> None:
    publish_config(project, RULES)
    approve(project, monkeypatch)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        revision = settings(tab, "inspect")["config"]["revision"]
        ask = {"revision": revision, "task": "42", "recipe": "feature"}
        trial = settings(tab, "try_task", patch=change, **ask)
        assert trial["task"].startswith("42") and "command" not in trial
        assert "--base trunk" in settings(tab, "try_task", patch={}, **ask)["command"]


def test_an_id_from_another_task_list_is_refused(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish_config(project, RULES)
    approve(project, monkeypatch)
    other = (project / "ISSUES.md").read_text().replace("Duplicate retries", "Another task")
    (project / "RELEASE.md").write_text(other)
    # The page lists tasks with the settings committed here. The base has not received them.
    moved = RULES.replace("name: markdown", "name: markdown, settings: {path: RELEASE.md}")
    assert moved != RULES
    (project / ".wade.yml").write_text(moved)
    git(project, "commit", "-am", "Move the task list")
    read = Mock(side_effect=AssertionError("Another task"))
    monkeypatch.setattr("wade.providers.markdown.MarkdownIssueProvider.read_task", read)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        ask = {"revision": settings(tab, "inspect")["config"]["revision"], "patch": {}}
        said = refused(tab, "try_task", task="42", recipe="feature", **ask)
        assert "another tracker" in said
    read.assert_not_called()


def test_a_filter_committed_only_here_still_counts(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish_config(project, RULES)
    (project / ".wade.yml").write_text(RULES + "exclude: {tasks: ['42']}\n")
    git(project, "commit", "-am", "Hide a task")
    # The task list keeps following the committed settings, whatever the file says now.
    (project / ".wade.yml").write_text(RULES)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        ask = {"revision": settings(tab, "inspect")["config"]["revision"], "patch": {}}
        assert "excluded" in refused(tab, "try_task", task="42", recipe="feature", **ask)


@pytest.mark.parametrize("refuses", [False, True])
def test_a_filter_added_during_a_slow_read_counts(
    project: Path, monkeypatch: pytest.MonkeyPatch, refuses: bool
) -> None:
    publish_config(project, RULES)
    approve(project, monkeypatch)
    resolve = delivery_preview.resolve_task

    def slow(*args: Any, **kwargs: Any) -> Any:
        (project / ".wade.yml").write_text(RULES + "exclude: {tasks: ['42']}\n")
        if refuses:
            # A refusal after plan acceptance quotes the requirements that changed.
            raise ConfigError("The task changed after plan acceptance.\n+Duplicate retries")
        return resolve(*args, **kwargs)

    monkeypatch.setattr(delivery_preview, "resolve_task", slow)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        ask = {"revision": settings(tab, "inspect")["config"]["revision"], "patch": {}}
        said = refused(tab, "try_task", task="42", recipe="feature", **ask)
        assert "changed" in said and "Duplicate" not in said


def test_a_task_in_another_clickup_list_is_not_shown(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLICKUP_API_TOKEN", "fake")
    rules = RULES.replace("name: markdown", "name: clickup, settings: {team_id: t, list_id: ours}")
    publish_config(project, rules)
    approve(project, monkeypatch)
    task = {"id": "01A", "team_id": "t", "name": "Sensitive", "status": {"status": "Open"}}
    monkeypatch.setattr(HTTPClient, "get", lambda *args, **kwargs: task)
    documents = Mock(wraps=requirements.read)
    monkeypatch.setattr(requirements, "read", documents)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        ask = {"revision": settings(tab, "inspect")["config"]["revision"], "patch": {}}
        for home in ({"list": {"id": "theirs"}}, {}):
            task.pop("list", None)
            task.update(home)
            said = refused(tab, "try_task", task="01A", recipe="feature", **ask)
            assert "not in the ClickUp list" in said and "Sensitive" not in said
        documents.assert_not_called()
        task["list"] = {"id": "ours"}
        trial = settings(tab, "try_task", task="01A", recipe="feature", **ask)
        assert "Sensitive" in trial["task"]

        # Committing the edited settings leaves the file alone and moves the page to another list.
        (project / ".wade.yml").write_text(rules.replace("ours", "moved"))
        ask["revision"] = settings(tab, "inspect")["config"]["revision"]

        def moving(*args: Any, **kwargs: Any) -> Any:
            git(project, "commit", "-am", "Use another list")
            return task

        monkeypatch.setattr(HTTPClient, "get", moving)
        said = refused(tab, "try_task", task="01A", recipe="feature", **ask)
        assert "changed" in said and "Sensitive" not in said


def test_a_task_is_drawn_with_the_settings_its_preview_used(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish_config(project, RULES)
    approve(project, monkeypatch)
    (project / ".wade.yml").write_text(RULES + "knowledge: {enabled: true}\n")
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        ask = {"revision": settings(tab, "inspect")["config"]["revision"], "patch": {}}
        drawn = settings(tab, "recipe", recipe="feature", complexity="easy", **ask)
        trial = settings(tab, "try_task", task="42", recipe="feature", **ask)
        assert "Knowledge history" in json.dumps(by_key(drawn)["checks"])
        # origin/trunk has not enabled it yet, so this task would run without it.
        assert "Knowledge history" not in json.dumps(by_key(trial)["checks"])
        assert list(by_key(trial)) == list(by_key(drawn))


def test_only_a_few_previews_read_at_once(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    publish_config(project, RULES)
    approve(project, monkeypatch)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        ask = {"revision": settings(tab, "inspect")["config"]["revision"], "patch": {}}
        with ui.trial(), ui.trial(), ui.trial():
            said = refused(tab, "try_task", task="42", recipe="feature", **ask)
            assert "still reading" in said
            settings(tab, "recipe", recipe="feature", **ask)  # Drawing goes on meanwhile.
        # A refused preview gives its place back, however often that happens.
        for _ in range(4):
            assert "404" in refused(tab, "try_task", task="404", recipe="feature", **ask)
        assert "Duplicate" in settings(tab, "try_task", task="42", recipe="feature", **ask)["task"]


def test_a_linked_document_hidden_here_is_never_read(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "SPEC.md").write_text("Secret retry limit.\n")
    tasks = project / "ISSUES.md"
    tasks.write_text(tasks.read_text() + "\nRequirements: [SPEC.md](SPEC.md)\n")
    git(project, "add", "SPEC.md", "ISSUES.md")
    publish_config(project, RULES)
    approve(project, monkeypatch)
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui) as tab:
        refresh(tab)

        def attempt(patch: dict[str, Any]) -> tuple[str, bool]:
            ask = {"revision": settings(tab, "inspect")["config"]["revision"], "patch": patch}
            trial = settings(tab, "try_task", task="42", recipe="feature", **ask)
            facts = {fact["label"]: fact["value"] for fact in trial["facts"]}
            return facts["Requirements"], "command" in trial

        said, repeatable = attempt({})
        assert "SPEC.md" in said and "Excluded" not in said and repeatable
        (project / ".wade.yml").write_text(RULES + "exclude: {paths: [SPEC.md]}\n")
        # The draft drops the filter, so the published settings would read the document.
        said, repeatable = attempt({"exclude": None})
        assert "Excluded" in said and not repeatable


def test_required_review_needs_an_assignee_but_settings_stay_editable(project: Path) -> None:
    missing = RULES + (
        "project:\n  required_reviews: [implementation_review, pr_review]\n"
        "  automatic_bots: [bugbot]\n"
    )
    (project / ".wade.yml").write_text(missing)
    result = CliRunner().invoke(app, ["check-config"])
    assert result.exit_code == 3 and "Shared defaults" in result.output
    assert "Repository → Review requirements" in result.output
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui) as tab:
        refresh(tab)
        revision = settings(tab, "inspect")["config"]["revision"]
        ask = {"revision": revision, "patch": {}}
        assert "Name a PR reviewer" in refused(tab, "preview", **ask)
        for name in ("quick-fix", "feature", "rigorous"):
            view = settings(tab, "recipe", recipe=name, **ask)
            assert "Automatic bots" in view["problem"]
            stages = by_key(view)
            assert all(stage["state"] != "unknown" for stage in stages.values())
            assert stages["pr_review"]["note"] == "Reviewer needed"
            assert stages["implementation_review"]["routes"]
        for review in ({"bots": ["bugbot"]}, {"reviewers": ["person"]}, {"runner": "magoo"}):
            patch = {"recipes": {"defaults": {"pr_review": review}}}
            assert settings(tab, "preview", revision=revision, patch=patch)["diff"]
            assert not settings(tab, "recipe", revision=revision, recipe="feature", patch=patch)[
                "problem"
            ]
        patch = {"project": {"required_reviews": ["implementation_review"]}}
        assert settings(tab, "preview", revision=revision, patch=patch)["diff"]
    assert (project / ".wade.yml").read_text() == missing
