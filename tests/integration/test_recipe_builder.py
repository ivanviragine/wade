"""Try a draft recipe through the page's server, then save it and ask the CLI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import httpx
import pytest
from typer.testing import CliRunner

from tests.integration import test_delivery_preview
from tests.integration.test_cockpit_actions import browser, refresh
from tests.integration.test_cockpit_settings import settings
from tests.integration.test_delivery_preview import RULES, approve, publish_config
from wade.cli.main import app
from wade.config.recipes import parse_settings
from wade.git.checkout import checkout_locations
from wade.models.recipe import AcceptedPlan
from wade.services import delivery_preview, preferences
from wade.services.cockpit_server import CockpitServer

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
        lambda checkout, task_id, explicit, *, reuse: match if reuse else None,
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
    said = cli_facts("--recipe", "with-magoo")
    for fact in trial["facts"]:
        if fact["label"] not in ("Target", "Rules"):  # The commit and its settings are new.
            assert fact["value"].splitlines()[0] in said, fact
    # Every stage of the drawing uses the same words.
    for key, stage in stages.items():
        if key in ("implementation_review", "pr_review") or stage["state"] == "runs" == planned:
            assert stage["detail"] in said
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

        # The whole draft has to be valid. A page with other settings gets no answer.
        broken = {"recipes": {"defaults": {"plan_review": {"runner": "github"}}}}
        assert "plan_review requires wade or comitia" in refused(
            tab, "recipe", recipe="feature", revision=revision, patch=broken
        )
        stale = {"revision": "older", "patch": {}}
        assert "changed" in refused(tab, "recipe", recipe="feature", **stale)
        assert "changed" in refused(tab, "copy_recipe", source="feature", **stale)
        assert "Run wade ui online" in refused(tab, "try_task", task="42", recipe="feature", **ask)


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
