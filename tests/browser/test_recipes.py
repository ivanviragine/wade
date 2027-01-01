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


# How far each edge starts or ends from the node it names. An arrow touches its node.
MISSES = """() => {
  const origin = document.querySelector(".flow-edges").getBoundingClientRect();
  const gap = (point, key) => {
    const area = document.querySelector(`.flow-stage[data-stage=${key}]`).getBoundingClientRect();
    const x = point.x + origin.x, y = point.y + origin.y;
    return Math.hypot(Math.max(area.left - x, 0, x - area.right),
      Math.max(area.top - y, 0, y - area.bottom));
  };
  return [...document.querySelectorAll(".edge")].flatMap(edge => {
    const {from, to} = edge.dataset, path = edge.querySelector("path");
    const start = path.getPointAtLength(0), end = path.getPointAtLength(path.getTotalLength());
    const off = Math.max(gap(start, from), gap(end, to));
    return off > 2 ? [`${from} to ${to}: ${off}`] : [];
  });
}"""


# Two frames give the page's own resize observer time to run.
FRAMES = """() => new Promise(done =>
  requestAnimationFrame(() => requestAnimationFrame(done)))"""


def edge(web: Any, start: str, end: str, kind: str = "next") -> Any:
    return web.locator(f".edge.is-{kind}[data-from={start}][data-to={end}]")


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
        web.get_by_role("button", name="Edit recipe", exact=True).click()
        stage = {
            key: web.locator(f".flow-stage[data-stage={key}]")
            for key in ("plan", "plan_review", "implementation_review", "docs", "checks")
        }
        expect(web.locator(".flow-stage")).to_have_count(12)
        inspector = web.locator("#flow-inspector")
        stage["checks"].locator(".flow-card").click()
        expect(inspector).to_contain_text("./scripts/check.sh")
        expect(inspector).to_be_focused()  # The next Tab reaches what just opened.
        # The way back that nobody has to configure, with the writer from the shared defaults.
        expect(stage["docs"]).to_contain_text("Only documentation missing")
        stage["docs"].locator(".flow-card").click()
        expect(inspector).to_contain_text("claude adds it")
        expect(edge(web, "docs", "checks", "back")).to_have_count(1)
        expect(edge(web, "docs", "write", "back")).to_have_count(0)
        inspector.get_by_role("button", name="Close").click()
        expect(inspector).to_be_hidden()
        expect(stage["docs"].locator(".flow-card")).to_be_focused()

        web.get_by_label("New recipe name").fill("with-magoo")
        web.get_by_label("Start from").select_option("feature")
        web.get_by_role("button", name="Create recipe").click()
        expect(web.get_by_label("Recipe", exact=True)).to_have_value("with-magoo")
        review = stage["implementation_review"]
        expect(review).to_contain_text("2 rounds")
        review.locator(".flow-card").click()
        inspector.get_by_label("Runner").select_option("magoo")
        expect(inspector.get_by_label("Runner")).to_be_focused()
        rounds = inspector.get_by_label("Maximum rounds")
        rounds.fill("1")
        expect(review).to_contain_text("Magoo")
        expect(review).to_contain_text("1 round")
        expect(inspector).to_contain_text("magoo · standard")
        expect(rounds).to_be_focused()  # Drawing the answer leaves the form alone.
        # Magoo reads only code, so WADE's docs check comes first.
        expect(edge(web, "docs", "implementation_review")).to_have_count(1)
        assert web.evaluate(MISSES) == []

        # The same recipe with and without an accepted plan.
        plan = web.get_by_label("Plan", exact=True)
        for state, look, before in (
            ("accepted", "is-skipped", "prepare"),
            ("new", "is-runs", "plan_review"),
        ):
            plan.select_option(state)
            for key in ("plan", "plan_review"):
                expect(stage[key]).to_have_class(f"flow-stage {look}")
            # The path goes around whatever this task skips.
            expect(edge(web, before, "write")).to_have_count(1)
            expect(web.locator(".edge.is-next[data-to=write]")).to_have_count(1)
        task = web.get_by_label("Task", exact=True)
        task.fill("42")
        web.get_by_role("button", name="Preview this task").click()
        facts = web.locator(".flow-result")
        expect(facts).to_contain_text("Duplicate retries")
        expect(facts.locator("dl")).to_contain_text("magoo · standard")
        command = "&& wade implement --preview --base trunk --recipe with-magoo -- 42"
        expect(facts).to_contain_text(command)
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


def test_settings_errors_reopen_the_recipe_and_focus_its_stage(project: Path, tab: Any) -> None:
    (project / ".wade.yml").write_text(RULES)
    with (
        CockpitServer(None, offline=True, quota=None) as ui,
        browser(ui),
        tab(ui, refusals=1) as web,
    ):
        web.get_by_role("button", name="Settings", exact=True).click()
        web.get_by_role("button", name="Recipes", exact=True).click()
        web.get_by_role("button", name="Edit recipe", exact=True).click()
        web.locator("[data-stage=write] .flow-card").click()
        repairs = web.locator("#flow-inspector").get_by_label("Maximum repairs")
        repairs.fill("0")
        web.get_by_role("button", name="Repository", exact=True).click()
        web.get_by_role("button", name="Review changes").click()
        error = web.locator(".setting-error").filter(has_text="max_repairs")
        error.click()
        expect(repairs).to_be_focused()
        expect(repairs).to_have_value("0")
        repairs.fill("2")
        web.get_by_role("button", name="Review changes").click()
        expect(web.locator(".settings-diff")).to_be_visible()
        expect(error).to_have_count(0)


def test_fix_a_recipe_that_the_project_refuses(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / ".wade.yml").write_text(RULES + "project: {required_reviews: [plan_review]}\n")
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        web.get_by_role("button", name="Settings", exact=True).click()
        web.get_by_role("button", name="Recipes", exact=True).click()
        web.get_by_role("button", name="Edit recipe", exact=True).click()
        recipe = web.get_by_label("Recipe", exact=True)
        recipe.select_option("quick-fix")
        problem = web.locator(".settings-feedback.problem")
        expect(problem).to_contain_text("quick-fix cannot skip plan_review")
        # WADE could not say what runs, so the stages are there to open but no path joins them.
        expect(web.locator(".flow-stage.is-unknown")).to_have_count(12)
        expect(web.locator(".edge")).to_have_count(0)
        expect(web.get_by_label("Task", exact=True)).to_have_count(0)  # This page is offline.
        inspector = web.locator("#flow-inspector")
        plan = web.locator(".flow-stage[data-stage=plan]")
        plan.locator(".flow-card").click()
        inspector.get_by_label("Planning").select_option("if_missing")
        expect(problem).to_be_hidden()
        expect(plan).to_have_class("flow-stage is-runs")
        web.get_by_label("Start from").select_option("quick-fix")
        web.get_by_label("New recipe name").fill("tiny")
        web.get_by_role("button", name="Create recipe").click()
        expect(recipe).to_have_value("tiny")
        expect(
            web.get_by_text("Only quick-fix itself leaves the PR review optional")
        ).to_be_visible()
        # The copy includes the unsaved change, and a recipe can pick two proposals.
        expect(plan).to_have_class("flow-stage is-runs")
        compare = web.locator(".flow-stage[data-stage=compare]")
        compare.locator(".flow-card").click()
        inspector.get_by_label("Two implementations").select_option("pair")
        inspector.get_by_label("Proposal B").select_option("claude")
        expect(inspector).to_contain_text("B · claude")
        expect(compare).to_contain_text("Claude")
        # A chosen proposal goes straight to the checks, and otherwise the writer starts.
        expect(edge(web, "compare", "checks")).to_have_count(1)
        expect(edge(web, "compare", "write")).to_have_count(1)
        # Another recipe still opens its stages while this one holds an impossible limit.
        writer = web.locator(".flow-stage[data-stage=write]")
        writer.locator(".flow-card").click()
        inspector.get_by_label("Maximum repairs").fill("0")
        expect(problem).to_contain_text("max_repairs")
        recipe.select_option("feature")
        expect(web.locator(".flow-stage")).to_have_count(12)
        expect(problem).to_contain_text("max_repairs")
        recipe.select_option("tiny")
        writer.locator(".flow-card").click()
        inspector.get_by_role("button", name="Reset this stage").click()
        expect(problem).to_be_hidden()
        web.once("dialog", lambda dialog: dialog.accept())
        web.get_by_role("button", name="Remove recipe").click()
        expect(recipe.locator("option[value=tiny]")).to_have_count(0)
        recipe.select_option("")
        expect(web.locator(".flow-stage")).to_have_count(0)
        expect(web.get_by_label("Maximum repairs")).to_be_visible()
        recipe.select_option("pr-only")
        expect(problem).to_contain_text("pr-only cannot skip plan_review")
        # The shortcut never plans, so that stage has nothing to set. Its writer does.
        plan.locator(".flow-card").click()
        expect(inspector).to_be_visible()
        expect(inspector.get_by_role("combobox")).to_have_count(0)
        writer.locator(".flow-card").click()
        expect(inspector.get_by_label("Writer")).to_be_visible()


@pytest.mark.parametrize("width", [1440, 1110, 1060, 390])
def test_the_edges_meet_the_nodes_at_every_width(project: Path, tab: Any, width: int) -> None:
    (project / ".wade.yml").write_text(RULES)
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        web.set_viewport_size({"width": width, "height": 900})
        web.get_by_role("button", name="Settings", exact=True).click()
        web.get_by_role("button", name="Recipes", exact=True).click()
        expect(edge(web, "publish", "pr_review")).to_have_count(1)
        assert web.evaluate(MISSES) == []
        # The merge can follow either the optional review or the pull request itself.
        web.get_by_label("Recipe", exact=True).select_option("quick-fix")
        expect(edge(web, "publish", "merge")).to_have_count(1)
        expect(edge(web, "pr_review", "merge")).to_have_count(1)
        assert web.evaluate(MISSES) == []
        assert web.evaluate("document.documentElement.scrollWidth <= innerWidth")
        # A wider window moves a centered column without resizing any node in it.
        for wider in (width + 180, width + 320):
            web.set_viewport_size({"width": wider, "height": 900})
            web.evaluate(FRAMES)
            assert web.evaluate(MISSES) == []


def test_clearing_the_reviewers_asks_nobody(project: Path, tab: Any) -> None:
    (project / ".wade.yml").write_text(
        RULES
        + "recipes:\n  defaults: {pr_review: {reviewers: [shared-reviewer]}}\n"
        + "  definitions: {mine: {pr_review: {bots: [codex], reviewers: [pat]}}}\n"
    )
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        web.get_by_role("button", name="Settings", exact=True).click()
        web.get_by_role("button", name="Recipes", exact=True).click()
        web.get_by_role("button", name="Edit recipe", exact=True).click()
        web.get_by_label("Recipe", exact=True).select_option("mine")
        review = web.locator("[data-stage=pr_review]")
        expect(review).to_contain_text("pat")
        review.locator(".flow-card").click()
        reviewers = web.locator("#flow-inspector").get_by_label("Reviewers")
        reviewers.fill("")
        expect(review).not_to_contain_text("pat")
        expect(review).to_contain_text("codex")
        expect(review).not_to_contain_text("shared-reviewer")
        expect(reviewers).to_have_attribute("placeholder", "Nobody")


def test_a_late_answer_never_lands_in_another_visit(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish_config(project, RULES)
    approve(project, monkeypatch)
    with (
        CockpitServer(None, offline=False, quota=None) as ui,
        browser(ui),
        tab(ui, refusals=3) as web,
    ):
        web.get_by_role("button", name="Settings", exact=True).click()
        recipes = web.get_by_role("button", name="Recipes", exact=True)
        recipes.click()
        web.get_by_role("button", name="Edit recipe", exact=True).click()
        held: list[Any] = []

        def hold(route: Any) -> None:
            body = route.request.post_data or ""
            slow = any(f'"action":"{name}"' in body for name in ("copy_recipe", "try_task"))
            held.append(route) if slow else route.continue_()

        def waiting(count: int) -> Any:
            # Playwright delivers the route while the page waits.
            for _ in range(100):
                if len(held) >= count:
                    return held[count - 1]
                web.wait_for_timeout(50)
            raise AssertionError("No request was held")

        def finish(route: Any) -> None:
            """The page has handled this exact answer once its next frame is drawn."""
            with web.expect_response(lambda reply: reply.request == route.request) as reply:
                route.continue_()
            reply.value.finished()
            web.evaluate("() => new Promise(done => requestAnimationFrame(() => setTimeout(done)))")

        web.route("**/api/settings", hold)
        recipe = web.get_by_label("Recipe", exact=True)
        web.locator("[data-stage=write] .flow-card").click()
        web.locator("#flow-inspector").get_by_label("Maximum repairs").fill("4")
        web.get_by_label("New recipe name").fill("mine")
        web.get_by_role("button", name="Create recipe").click()
        copy = waiting(1)
        # Nothing can review or change the draft until the copy is in it.
        review = web.get_by_role("button", name="Review changes")
        expect(review).to_be_disabled()
        expect(web.locator(".settings-content")).to_have_js_property("inert", True)
        finish(copy)
        expect(recipe).to_have_value("mine")
        expect(review).to_be_enabled()

        # The open stage stays open, for a screen reader too.
        write = web.locator("[data-stage=write] .flow-card")
        write.click()
        web.get_by_role("button", name="Repository", exact=True).click()
        recipes.click()
        expect(write).to_have_attribute("aria-expanded", "true")
        expect(web.locator("#flow-inspector")).to_be_visible()

        facts = web.locator(".flow-result")
        preview = web.get_by_role("button", name="Preview this task")
        task = web.get_by_label("Task", exact=True)
        task.fill("42")
        preview.click()
        late = waiting(2)
        web.get_by_role("button", name="Repository", exact=True).click()
        recipes.click()
        finish(late)
        expect(facts).to_be_empty()

        # Another task replaces the question, so the earlier answer says nothing.
        preview.click()
        earlier = waiting(3)
        web.get_by_label("Task", exact=True).fill("404")
        preview.click()
        latest = waiting(4)
        finish(earlier)
        expect(facts).to_be_empty()
        expect(preview).to_be_disabled()
        finish(latest)
        expect(preview).to_be_enabled()
        web.get_by_label("Task", exact=True).fill("42")

        # Leaving Settings ends the question, even though the page itself is kept.
        preview.click()
        away = waiting(5)
        web.get_by_role("button", name="Today", exact=True).click()
        web.get_by_role("button", name="Settings", exact=True).click()
        expect(preview).to_be_enabled()
        finish(away)
        expect(facts).to_be_empty()
        expect(web.get_by_text("Reading the task")).to_have_count(0)

        # A refusal of the earlier draft would point at a mistake that may be gone.
        web.get_by_label("Task", exact=True).fill("404")
        preview.click()
        refusal = waiting(6)
        web.locator("#flow-inspector").get_by_label("Maximum repairs").fill("3")
        finish(refusal)
        expect(web.get_by_text("The settings changed")).to_be_visible()
        expect(web.get_by_text("Cannot read markdown task")).to_have_count(0)
        web.get_by_label("Task", exact=True).fill("42")

        # An edit on another tab retires the facts, because they describe the earlier draft.
        web.unroute("**/api/settings")
        web.get_by_role("button", name="Preview this task").click()
        expect(web.locator(".flow-result")).to_contain_text("Duplicate retries")
        # A retry that fails leaves no older facts to come back to.
        tasks = (project / "ISSUES.md").rename(project / "elsewhere.md")
        preview.click()
        expect(web.get_by_text("Cannot read markdown task")).to_be_visible()
        expect(facts).to_be_empty()
        web.get_by_role("button", name="Repository", exact=True).click()
        recipes.click()
        expect(web.locator(".flow-stage")).to_have_count(12)
        expect(facts).to_be_empty()
        tasks.rename(project / "ISSUES.md")
        preview.click()
        expect(facts).to_contain_text("Duplicate retries")
        web.get_by_role("button", name="Repository", exact=True).click()
        web.get_by_label("Code checks").fill("./other.sh")
        recipes.click()
        expect(web.locator("[data-stage=checks]")).to_contain_text("1 check")
        expect(web.locator(".flow-result")).to_be_empty()


def test_leaving_a_task_preview_restores_the_draft_checks(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish_config(project, RULES)
    approve(project, monkeypatch)
    # Task previews and the draft both follow the current, uncommitted project rules.
    (project / ".wade.yml").write_text(RULES + "knowledge: {enabled: true}\n")
    with (
        CockpitServer(None, offline=False, quota=None) as ui,
        browser(ui),
        tab(ui, refusals=2) as web,
    ):
        web.get_by_role("button", name="Settings", exact=True).click()
        web.get_by_role("button", name="Recipes", exact=True).click()
        task = web.get_by_label("Task", exact=True)
        preview = web.get_by_role("button", name="Preview this task")
        checks = web.locator(".flow-stage[data-stage=checks]")
        inspector = web.locator("#flow-inspector")
        expect(checks).to_contain_text("2 checks")
        checks.locator(".flow-card").click()
        task.fill("42")
        preview.click()
        expect(web.locator(".flow-result")).to_contain_text("Duplicate retries")
        expect(checks).to_contain_text("2 checks")
        task.fill("")
        expect(web.locator(".flow-result")).to_be_empty()
        expect(checks).to_contain_text("2 checks")
        expect(inspector).to_contain_text("Knowledge history")

        # If the draft cannot be drawn, neither the node nor its details can speak for it.
        task.fill("42")
        preview.click()
        expect(web.locator(".flow-result")).to_contain_text("Duplicate retries")
        expect(checks).to_contain_text("2 checks")
        web.route(
            "**/api/settings",
            lambda route: route.fulfill(status=400, json={"message": "Settings changed on disk."}),
            times=1,
        )
        task.fill("")
        expect(web.get_by_text("Settings changed on disk.")).to_be_visible()
        expect(checks).to_have_class("flow-stage is-unknown")
        expect(inspector).not_to_contain_text("Knowledge history")
        expect(web.locator(".edge")).to_have_count(0)

        # A fresh preview restores the graph. A failed retry returns to the draft.
        task.fill("42")
        preview.click()
        expect(checks).to_be_visible()
        expect(web.locator(".flow-result")).to_contain_text("Duplicate retries")
        expect(checks).to_contain_text("2 checks")
        (project / "ISSUES.md").rename(project / "elsewhere.md")
        preview.click()
        expect(web.get_by_text("Cannot read markdown task")).to_be_visible()
        expect(checks).to_contain_text("2 checks")
        expect(inspector).to_contain_text("Knowledge history")


def test_inspect_magoo_profile_in_both_review_stages(
    project: Path, tab: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from subprocess import CompletedProcess

    from wade.services.delivery import magoo

    publish_config(project, TEAM)
    approve(project, monkeypatch)
    info = {
        "name": "team-deep",
        "description": "Specialist review for billing changes",
        "source": "project",
        "priority": "P1",
        "confidence": 80,
        "rigor": "strict",
        "seats": [
            {
                "id": "baseline",
                "tool": "codex",
                "model": "gpt-6.2-sol",
                "effort": "high",
                "lenses": [],
            },
            {
                "id": "operations",
                "tool": "claude",
                "model": "claude-sonnet-5.6",
                "effort": "high",
                "lenses": ["tests", "performance"],
            },
            {
                "id": "correctness",
                "tool": "codex",
                "model": "gpt-6.2-sol",
                "effort": "high",
                "lenses": ["correctness", "billing"],
            },
            *[
                {
                    "id": role,
                    "tool": "claude",
                    "model": "claude-opus-5.6",
                    "effort": "high",
                    "lenses": [],
                }
                for role in ("challenger", "synthesizer", "final-challenge")
            ],
        ],
    }

    def invoke(root: Path, *args: str, timeout: int) -> CompletedProcess[str]:
        assert root == project and args == ("recipe", "list", "--details")
        return CompletedProcess(args, 0, json.dumps({"schema_version": 1, "recipes": [info]}))

    monkeypatch.setattr(magoo, "_invoke", invoke)
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        web.get_by_role("button", name="Settings", exact=True).click()
        web.get_by_role("button", name="Recipes", exact=True).click()
        web.get_by_role("button", name="Edit recipe", exact=True).click()
        panel = web.locator("#flow-inspector")
        for stage in ("implementation_review", "pr_review"):
            web.locator(f".flow-stage[data-stage={stage}] .flow-card").click()
            panel.get_by_label("Runner").select_option("magoo")
            panel.get_by_label("Profile").select_option("team-deep")
            expect(panel).to_contain_text("Specialist review for billing changes")
            # The cockpit remembers the last expanded section across stage changes.
            if not panel.locator(".magoo-recipe details[open]").count():
                panel.locator(".magoo-recipe summary").click()
            expect(panel.locator(".magoo-recipe li")).to_have_count(6)
            expect(panel.locator(".magoo-recipe li .ai-tool-icon")).to_have_count(6)
            expect(panel.get_by_text("claude · claude-sonnet-5.6 · high")).to_be_visible()
            expect(panel).to_contain_text("tests, performance")
            expect(web.locator(f".flow-stage[data-stage={stage}]")).to_contain_text("team-deep")
        web.get_by_role("button", name="Review changes", exact=True).click()
        expect(web.locator(".settings-diff")).to_contain_text("team-deep")


def test_view_a_recipe_retry_its_diagram_then_edit_one_stage(project: Path, tab: Any) -> None:
    (project / ".wade.yml").write_text(TEAM)
    with (
        CockpitServer(None, offline=True, quota=None) as ui,
        browser(ui),
        tab(ui, refusals=1) as web,
    ):
        web.get_by_role("button", name="Settings", exact=True).click()
        recipes = web.get_by_role("button", name="Recipes", exact=True)
        expect(recipes).to_be_enabled()
        web.route(
            "**/api/settings",
            lambda route: route.fulfill(status=400, json={"message": "Cannot draw this yet."}),
            times=1,
        )
        recipes.click()
        expect(web.locator(".flow-stage.is-unknown")).to_have_count(12)
        web.get_by_role("button", name="Retry diagram").click()
        expect(edge(web, "prepare", "plan")).to_have_count(1)
        expect(web.locator(".flow")).to_be_in_viewport()
        expect(web.get_by_label("New recipe name")).to_have_count(0)
        web.get_by_label("Recipe", exact=True).select_option("rigorous")
        web.get_by_label("Plan", exact=True).select_option("accepted")
        expect(edge(web, "prepare", "write")).to_have_count(1)
        web.locator("[data-stage=write] .flow-card").click()
        inspector = web.locator("#flow-inspector")
        expect(inspector).to_contain_text("codex")
        expect(inspector.locator("input, select")).to_have_count(0)
        expect(web.get_by_text("Unsaved changes")).to_have_count(0)
        inspector.get_by_role("button", name="Edit stage").click()
        inspector.get_by_label("Writer").select_option("claude")
        web.get_by_role("button", name="View recipe", exact=True).click()
        expect(inspector).to_contain_text("claude")
        expect(inspector.locator("input, select")).to_have_count(0)
        expect(web.get_by_text("Unsaved changes")).to_be_visible()
        expect(web.get_by_label("Recipe", exact=True)).to_have_value("rigorous")
        assert (project / ".wade.yml").read_text() == TEAM


def test_required_review_keeps_graph_and_shared_defaults_accessible(
    project: Path, tab: Any
) -> None:
    (project / ".wade.yml").write_text(
        RULES + "project: {required_reviews: [implementation_review, pr_review], "
        "automatic_bots: [bugbot]}\n"
    )
    with CockpitServer(None, offline=True, quota=None) as ui, browser(ui), tab(ui) as web:
        web.get_by_role("button", name="Settings", exact=True).click()
        web.get_by_role("button", name="Recipes", exact=True).click()
        recipe = web.get_by_label("Recipe", exact=True)
        review = web.locator(".flow-stage[data-stage=pr_review]")
        for name in ("quick-fix", "feature", "rigorous"):
            recipe.select_option(name)
            expect(review).to_contain_text("Reviewer needed")
            expect(web.locator(".edge").first).to_be_visible()
            expect(web.locator(".flow-stage.is-unknown")).to_have_count(0)
        web.get_by_role("button", name="Set shared PR review").click()
        web.get_by_label("Bots", exact=True).fill("bugbot")
        recipe.select_option("feature")
        expect(review).to_contain_text("bugbot")
        expect(web.locator(".settings-feedback.problem")).to_be_hidden()
        web.get_by_role("button", name="Review changes").click()
        expect(web.locator(".settings-diff")).to_contain_text("pr_review")
