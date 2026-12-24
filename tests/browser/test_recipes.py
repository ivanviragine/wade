"""Build a recipe on the page, the way someone who never saw its YAML would."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.integration import test_delivery_preview
from tests.integration.test_cockpit_actions import browser
from tests.integration.test_delivery_preview import RULES, approve, publish_config
from tests.integration.test_jobs import _CHILD as CHILD
from tests.integration.test_recipe_builder import accept_a_plan
from wade.config.recipes import parse_settings
from wade.services import jobs
from wade.services.cockpit_server import CockpitServer

project = test_delivery_preview.project
TEAM = """# Our team's rules
version: 3
provider: {name: markdown}
ai: {default_tool: codex}
checks: {code: [./scripts/check.sh]}  # Keep this fast
recipes:
  defaults:
    docs_writer: claude
"""


@pytest.mark.parametrize("planned", [False, True])
def test_copy_a_recipe_change_a_stage_and_save_it(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch, planned: bool
) -> None:
    publish_config(project, TEAM)
    approve(project, monkeypatch)
    if planned:
        accept_a_plan(project, monkeypatch)
    monkeypatch.setattr(
        jobs,
        "_command",
        lambda job: [sys.executable, str(CHILD), str(job.common), job.id, "real", ""],
    )
    with CockpitServer(None, offline=False, quota=None) as ui, browser(ui), tab(ui) as web:
        ui.hosts = ui.attended = True
        web.get_by_role("button", name="Settings", exact=True).click()
        web.get_by_role("button", name="Recipes", exact=True).click()
        stage = {
            key: web.locator(f".flow-stage[data-stage={key}]")
            for key in ("plan", "plan_review", "implementation_review", "docs", "checks")
        }
        expect(web.locator(".flow-stage")).to_have_count(12)
        expect(stage["checks"]).to_contain_text("./scripts/check.sh")
        # The way back that nobody has to configure, with the writer from the shared defaults.
        expect(stage["docs"]).to_contain_text("Only documentation missing")
        expect(stage["docs"]).to_contain_text("claude adds it")

        web.get_by_label("New recipe name").fill("with-magoo")
        web.get_by_label("Start from").select_option("feature")
        web.get_by_role("button", name="Create recipe").click()
        expect(web.get_by_label("Recipe", exact=True)).to_have_value("with-magoo")
        review = stage["implementation_review"]
        expect(review).to_contain_text("2 rounds max")
        review.locator(".flow-card").click()
        review.get_by_label("Runner").select_option("magoo")
        expect(review.get_by_label("Runner")).to_be_focused()
        rounds = review.get_by_label("Maximum rounds")
        rounds.fill("1")
        expect(review.locator(".flow-card")).to_contain_text("magoo · standard")
        expect(review.locator(".flow-card")).to_contain_text("1 round max")
        expect(rounds).to_be_focused()  # Drawing the answer leaves the form alone.

        # The same recipe with and without an accepted plan.
        plan = web.get_by_label("Plan", exact=True)
        for state, look in (("accepted", "is-skipped"), ("new", "is-runs")):
            plan.select_option(state)
            for key in ("plan", "plan_review"):
                expect(stage[key]).to_have_class(f"flow-stage {look}")
        task = web.get_by_label("Task", exact=True)
        task.fill("42")
        web.get_by_role("button", name="Preview this task").click()
        facts = web.locator(".flow-result")
        expect(facts).to_contain_text("Duplicate retries")
        expect(facts.locator("dl")).to_contain_text("magoo · standard")
        expect(facts).to_contain_text("wade implement --preview --recipe with-magoo -- 42")
        expect(plan).to_have_value("accepted" if planned else "new")
        expect(web.get_by_label("Task complexity")).to_have_value("easy")
        expect(stage["plan"]).to_have_class(
            "flow-stage " + ("is-skipped" if planned else "is-runs")
        )
        rounds.fill("2")
        expect(web.get_by_text("Preview the task again")).to_be_visible()
        expect(facts).to_be_empty()
        rounds.fill("1")

        web.get_by_role("button", name="Review changes").click()
        diff = web.locator(".settings-diff")
        expect(diff.locator(".plus")).to_have_count(6)  # The file name, then only the new recipe.
        expect(diff.locator(".minus")).to_have_count(1)
        web.get_by_role("button", name="Continue").click()
        web.locator("#job").get_by_role("button", name="Save").click()
        expect(web.locator(".settings-feedback").first).to_contain_text("Settings confirmed")
    text = (project / ".wade.yml").read_text()
    assert text.startswith(TEAM) and "# Keep this fast" in text
    saved = parse_settings(text.encode()).recipes.definitions["with-magoo"]
    # Trying it with a plan never became part of the recipe.
    assert saved.model_dump(exclude_none=True) == {
        "implementation_review": {"runner": "magoo", "max_rounds": 1}
    }


def test_fix_a_recipe_that_the_project_refuses(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / ".wade.yml").write_text(RULES + "project: {required_reviews: [plan_review]}\n")
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        web.get_by_role("button", name="Settings", exact=True).click()
        web.get_by_role("button", name="Recipes", exact=True).click()
        recipe = web.get_by_label("Recipe", exact=True)
        recipe.select_option("quick-fix")
        problem = web.locator(".settings-feedback.problem")
        expect(problem).to_contain_text("quick-fix cannot skip plan_review")
        expect(web.get_by_label("Task", exact=True)).to_have_count(0)  # This page is offline.
        plan = web.locator(".flow-stage[data-stage=plan]")
        plan.locator(".flow-card").click()
        plan.get_by_label("Planning").select_option("if_missing")
        expect(problem).to_be_hidden()
        expect(plan).to_have_class("flow-stage is-runs")
        web.get_by_label("Start from").select_option("quick-fix")
        web.get_by_label("New recipe name").fill("tiny")
        web.get_by_role("button", name="Create recipe").click()
        expect(recipe).to_have_value("tiny")
        # The copy includes the unsaved change, and a recipe can pick two proposals.
        expect(plan).to_have_class("flow-stage is-runs")
        compare = web.locator(".flow-stage[data-stage=compare]")
        compare.locator(".flow-card").click()
        compare.get_by_label("Two implementations").select_option("pair")
        compare.get_by_label("Proposal B").select_option("claude")
        expect(compare.locator(".flow-card")).to_contain_text("B · claude")
        web.once("dialog", lambda dialog: dialog.accept())
        web.get_by_role("button", name="Remove recipe").click()
        expect(recipe.locator("option[value=tiny]")).to_have_count(0)
        recipe.select_option("")
        expect(web.locator(".flow-stage")).to_have_count(0)
        expect(web.get_by_label("Maximum repairs")).to_be_visible()
        recipe.select_option("pr-only")
        expect(problem).to_contain_text("pr-only cannot skip plan_review")
        # The shortcut never plans, so that stage has nothing to open. Its writer does.
        expect(plan.get_by_role("button")).to_have_count(0)
        writer = web.locator(".flow-stage[data-stage=write]")
        expect(writer.get_by_role("button")).to_have_count(1)
