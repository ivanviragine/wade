"""The stages drawn for a recipe, next to what the resolver decided."""

from __future__ import annotations

import pytest

from wade.config.recipes import parse_settings, resolve_recipe
from wade.models.workflow import WorkflowStage
from wade.services.delivery import summary, workflow


def draw(extra: str = "", name: str = "feature", **situation: bool) -> dict[str, WorkflowStage]:
    config = parse_settings(("version: 3\nai: {default_tool: claude}\n" + extra).encode())
    recipe = resolve_recipe(config, None, explicit=name, **situation)
    return {stage.key: stage for stage in workflow.draw(config, recipe)}


def paths(stage: WorkflowStage) -> str:
    return " / ".join(f"{route.when} → {route.then}" for route in stage.routes)


def test_every_stage_keeps_its_place_whatever_the_recipe_skips() -> None:
    order = [stage.key for stage in workflow.outline()]
    for name in ("quick-fix", "feature", "rigorous"):
        assert list(draw(name=name)) == order
    quick = draw(name="quick-fix")
    skipped = {key for key, stage in quick.items() if stage.state == "skipped"}
    assert skipped == {"plan", "plan_review", "test_first", "compare"}
    assert quick["pr_review"].state == "optional"
    # Nothing a recipe says can remove these.
    fixed = {key for key, stage in quick.items() if stage.fixed}
    assert fixed == {"prepare", "write", "checks", "docs", "publish", "merge"}
    assert not fixed & skipped


@pytest.mark.parametrize(
    ("situation", "plan", "reason"),
    [
        ({}, "runs", "claude"),
        ({"has_plan": True}, "skipped", "Reuses the accepted plan"),
        ({"use_brief": True}, "skipped", "Uses the task as written"),
    ],
)
def test_a_plan_changes_only_the_planning_stages(
    situation: dict[str, bool], plan: str, reason: str
) -> None:
    stages, usual = draw(**situation), draw()
    assert (stages["plan"].state, stages["plan"].detail) == (plan, reason)
    assert stages["plan_review"].state == plan
    rest = [key for key in stages if key not in ("plan", "plan_review")]
    assert [stages[key] for key in rest] == [usual[key] for key in rest]


def test_required_reviews_checks_and_ways_back_come_from_the_settings() -> None:
    stages = draw("""
project: {required_reviews: [implementation_review], setup: [npm ci]}
checks: {code: [./test.sh, ./lint.sh], docs: [./lint.sh, ./docs.sh]}
knowledge: {enabled: true}
recipes:
  defaults: {max_repairs: 1, pr_review: {runner: magoo, profile: deep}}
  definitions:
    feature:
      test_writer: codex
      alternatives: [codex, claude]
      docs_writer: codex
      implementation_review: {runner: magoo, max_rounds: 1}
""")
    assert stages["prepare"].lines == ("npm ci",)
    assert stages["checks"].lines == ("./test.sh", "./lint.sh", "./docs.sh", "Knowledge history")
    assert "1 repair used → WADE asks" in paths(stages["checks"])
    assert stages["implementation_review"].required and not stages["pr_review"].required
    assert "Blocking findings → The writer repairs" in paths(stages["implementation_review"])
    assert "1 round used" in paths(stages["implementation_review"])
    assert stages["test_first"].detail == "codex"
    assert stages["compare"].lines == ("A · codex", "B · claude")
    # Magoo reads the code, so the writer's tool checks the documentation separately.
    assert stages["docs"].detail == "Separately · claude"
    assert "Only documentation missing → codex adds it" in paths(stages["implementation_review"])
    assert stages["docs"].routes == ()
    alone = draw("recipes: {defaults: {docs_writer: codex}}")
    assert "Only documentation missing → codex adds it" in paths(alone["docs"])
    assert "Code needs a repair too → The writer does both" in paths(alone["docs"])
    plain = draw()
    assert plain["docs"].detail == "Part of the implementation review"
    assert paths(plain["docs"]) == "Documentation missing → The writer adds it, then checks again"
    assert plain["checks"].lines == ("No checks configured",)


def back(stages: dict[str, WorkflowStage]) -> dict[str, list[str]]:
    """Which stage takes the work back. A way out that only asks someone has none."""
    found = {key: [route.to for route in stage.routes if route.to] for key, stage in stages.items()}
    return {key: targets for key, targets in found.items() if targets}


def test_every_way_back_leads_to_an_earlier_stage_that_runs() -> None:
    usual = {
        "plan_review": ["plan"],
        "checks": ["write"],
        "implementation_review": ["write"],
        "docs": ["write"],
        "publish": ["checks", "merge"],
        "pr_review": ["write"],
    }
    assert back(draw()) == usual
    helped = draw("recipes: {defaults: {docs_writer: codex}}")
    assert back(helped) == {**usual, "docs": ["checks", "write"]}
    for name in ("quick-fix", "feature", "rigorous"):
        stages = draw(name=name)
        order = list(stages)
        for key, targets in back(stages).items():
            for target in targets:
                if (key, target) == ("publish", "merge"):
                    continue  # An optional PR review can be skipped, which leads forward.
                assert order.index(target) < order.index(key)
                assert stages[target].state == "runs"


def test_magoo_reviews_the_code_after_the_docs_check() -> None:
    magoo = "recipes: {defaults: {implementation_review: {runner: magoo}}}"
    order = list(draw(magoo))
    assert order[order.index("checks") :][:4] == [
        "checks",
        "docs",
        "implementation_review",
        "publish",
    ]
    # A repair waits for both, so the way back starts after the review.
    ways = back(draw(magoo + "\n"))
    assert "docs" not in ways and ways["implementation_review"] == ["write", "write"]
    helper = "recipes: {defaults: {docs_writer: codex, implementation_review: {runner: magoo}}}"
    assert back(draw(helper))["implementation_review"] == ["write", "checks"]
    # WADE's own review covers both in one call, and the check stands alone without a review.
    assert list(draw()) == list(draw(name="quick-fix")) == [s.key for s in workflow.outline()]


def test_a_chosen_proposal_skips_the_writer() -> None:
    stages = draw("recipes: {defaults: {alternatives: [codex, claude]}}")
    assert [route.to for route in stages["compare"].routes] == ["checks", "write"]
    write = stages["write"]
    assert (write.state, write.fixed) == ("optional", False)
    assert "Only if you choose neither proposal" in write.lines[0]
    assert (draw()["write"].state, draw()["write"].fixed) == ("runs", True)


def test_an_optional_pr_review_can_be_skipped_on_the_way_to_the_merge() -> None:
    def skips(stages: dict[str, WorkflowStage]) -> bool:
        return any(route.to == "merge" for route in stages["publish"].routes)

    assert skips(draw(name="quick-fix"))
    # Nobody is asked by default, so GitHub's own rules decide.
    assert skips(draw()) and draw()["pr_review"].state == "optional"
    for asked in (
        "recipes: {defaults: {pr_review: {bots: [codex]}}}",
        "recipes: {defaults: {pr_review: {runner: magoo}}}",
    ):
        assert not skips(draw(asked)) and draw(asked)["pr_review"].state == "runs"


def test_a_moved_base_repeats_only_what_the_recipe_runs() -> None:
    assert "check and review again" in paths(draw()["publish"])
    bots = "recipes: {defaults: {implementation_review: false, pr_review: {bots: [codex]}}}"
    assert "repeat the checks and docs check" in paths(draw(bots)["publish"])


def test_a_node_names_who_does_the_work_and_its_limit() -> None:
    stages = draw("""
recipes:
  defaults:
    alternatives: [codex, claude]
    implementation_review: {runner: magoo, profile: deep, max_rounds: 1}
""")
    nodes = {key: (stage.tools, stage.note, stage.limit) for key, stage in stages.items()}
    assert nodes["write"][0] == ("claude",) and nodes["write"][2] == "2 repairs"
    assert nodes["compare"] == (("codex", "claude"), "You choose one", "")
    assert nodes["implementation_review"] == (("magoo",), "deep", "1 round")
    assert nodes["pr_review"][0] == ("github",)
    assert nodes["test_first"] == ((), "Off", "")


def test_reviews_use_the_words_of_the_cli_preview() -> None:
    extra = "recipes: {defaults: {implementation_review: {tool: codex, max_rounds: 2}}}"
    config = parse_settings(("version: 3\nai: {default_tool: claude}\n" + extra).encode())
    recipe = resolve_recipe(config, None, explicit="rigorous")
    stages = {stage.key: stage for stage in workflow.draw(config, recipe)}
    for key in ("plan_review", "implementation_review", "pr_review"):
        assert stages[key].detail == summary.review(getattr(recipe, key))
    assert "codex" in stages["implementation_review"].detail
