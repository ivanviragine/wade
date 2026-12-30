"""Recipe economics, inheritance, review independence and validation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from wade.config.loader import ConfigError
from wade.config.recipes import copy_recipe, parse_settings, resolve_recipe
from wade.models.recipe import DeliveryConfig, Recipe, ResolvedRecipe
from wade.models.task import Complexity, Label, Task


def settings(extra: str = "") -> DeliveryConfig:
    return parse_settings(("version: 3\nai: {default_tool: claude}\n" + extra).encode())


def task(tier: str = "") -> Task:
    return Task(id="001Ab", title="Precise fix", body=f"## Complexity\n{tier}")


@pytest.mark.parametrize(
    ("tier", "recipe", "plan", "code"),
    [
        ("easy", "quick-fix", 0, 1),
        ("medium", "feature", 1, 2),
        ("", "feature", 1, 2),
        ("complex", "rigorous", 3, 3),
        ("very_complex", "rigorous", 3, 3),
    ],
)
def test_builtin_rounds_and_planning(tier: str, recipe: str, plan: int, code: int) -> None:
    result = resolve_recipe(settings(), task(tier))
    assert result.name == recipe
    assert bool(result.planner) == bool(plan)
    assert (result.plan_review.max_rounds if result.plan_review else 0) == plan
    assert result.implementation_review and result.implementation_review.max_rounds == code
    assert result.pr_review and result.pr_review.optional == (tier == "easy")
    assert not result.pr_review.required
    assert result.pr_review.max_rounds == 1
    assert result.writer.tool == "claude"
    assert ResolvedRecipe.model_validate_json(result.model_dump_json()) == result
    for explicit in ({"use_brief": True}, {"has_plan": True}):
        direct = resolve_recipe(settings(), task(tier), **explicit)
        assert not direct.plan_review and not direct.planner
        assert direct.implementation_review == result.implementation_review
        assert direct.pr_review == result.pr_review


def test_selection_order_and_independent_overrides() -> None:
    config = settings("""
models:
  codex:
    easy: {model: test-model, effort: high}
recipes:
  by_complexity: {easy: migration, medium: quick-fix}
  definitions:
    migration:
      planning: if_missing
      planner: codex
      plan_review: {runner: comitia, profile: prd-review, max_rounds: 3}
      writer: claude
      implementation_review: {runner: wade, tool: codex, max_rounds: 3}
      pr_review: {runner: magoo, profile: deep, max_rounds: 1}
    rigorous:
      implementation_review: {max_rounds: 2}
""")
    issue = task("complex").model_copy(update={"labels": [Label(name="complexity:easy")]})
    choice = resolve_recipe(config, issue)
    assert choice.complexity == Complexity.EASY
    assert choice.name == "migration" and choice.reason == "recipes.by_complexity"
    assert choice.planner and choice.planner.model == "test-model"
    assert choice.plan_review and choice.plan_review.runner == "comitia"
    assert choice.plan_review.profile == "prd-review" and choice.plan_review.max_rounds == 3
    assert choice.implementation_review and choice.implementation_review.runner == "wade"
    assert choice.implementation_review.reviewer == choice.planner
    assert choice.writer.tool == "claude"
    assert choice.pr_review and choice.pr_review.runner == "magoo"
    assert choice.pr_review.profile == "deep" and choice.pr_review.max_rounds == 1
    assert resolve_recipe(config, task()).name == "feature"
    override = resolve_recipe(config, issue, explicit="rigorous")
    assert override.reason == "--recipe"
    assert override.plan_review and override.plan_review.max_rounds == 3
    assert override.implementation_review and override.implementation_review.max_rounds == 2
    assert override.pr_review and override.pr_review.runner == "github"


def test_inherited_recipients_survive_a_saved_preview() -> None:
    config = settings("""
recipes:
  defaults: {pr_review: {bots: [codex], reviewers: [pat]}}
  definitions:
    feature: {pr_review: {max_rounds: 2}}
    rigorous: {pr_review: {bots: []}}
""")
    restored = DeliveryConfig.model_validate_json(config.model_dump_json())
    for project in (config, restored):
        result = resolve_recipe(project, task()).pr_review
        assert result and result.bots == ("codex",) and result.reviewers == ("pat",)
        assert result.max_rounds == 2
        custom = resolve_recipe(project, task("complex")).pr_review
        assert custom and custom.bots == () and custom.reviewers == ("pat",)


def test_inherit_options_only_within_the_same_method() -> None:
    config = settings("""
recipes:
  defaults:
    implementation_review: {runner: magoo, profile: deep}
    pr_review: {runner: github, bots: [codex]}
  definitions:
    rigorous:
      implementation_review: {max_rounds: 2}
      pr_review: {runner: magoo, profile: deep}
    feature:
      implementation_review: {runner: wade}
      pr_review: false
""")
    rigorous = resolve_recipe(config, task("complex"))
    assert rigorous.implementation_review and rigorous.implementation_review.profile == "deep"
    assert rigorous.implementation_review.max_rounds == 2
    assert rigorous.pr_review and not rigorous.pr_review.bots
    feature = resolve_recipe(config, task())
    assert feature.implementation_review and feature.implementation_review.runner == "wade"
    assert feature.implementation_review.profile is None and feature.pr_review is None


@pytest.mark.parametrize("name", ["pr-only", "trivial"])
def test_pr_only_honors_project_review_requirements(name: str) -> None:
    custom = "  definitions:\n    trivial: {planning: direct, implementation_review: false}\n"
    with pytest.raises(ConfigError, match="reviewer"):
        resolve_recipe(
            settings("project: {required_reviews: [pr_review]}\nrecipes:\n" + custom),
            task(),
            explicit=name,
        )
    choices = "recipes:\n  defaults:\n    pr_review: {bots: [codex]}\n" + custom
    result = resolve_recipe(settings(choices), task(), explicit=name)
    assert (
        result.pr_review and not result.pr_review.required and result.pr_review.bots == ("codex",)
    )
    assert not result.plan_review and not result.implementation_review
    with pytest.raises(ConfigError, match="cannot skip implementation_review"):
        resolve_recipe(
            settings("project: {required_reviews: [implementation_review]}\n" + choices),
            task(),
            explicit=name,
        )


@pytest.mark.parametrize(
    "invalid",
    [
        "version: 2",
        "version: 3.0",
        "version: '3'",
        "version: 3\nversion: 3",
        "version: 3\nchecks: {code: ['test']}\nchecks: {}",
        "version: 3\nproject: {base_branch: ../bad}",
        "version: 3\nrecipes: {by_complexity: {easy: unavailable}}",
        "version: 3\nrecipes: {definitions: {pr-only: {planning: if_missing}}}",
        "version: 3\nrecipes: {definitions: {pr-only: {implementation_review: {max_rounds: 3}}}}",
        "version: 3\nrecipes: {defaults: {writer: missing}}",
        "version: 3\nrecipes: {defaults: {implementation_review: {max_rounds: 0}}}",
        "version: 3\nrecipes: {defaults: {plan_review: {max_rounds: true}}}",
        "version: 3\nrecipes: {defaults: {pr_review: {max_rounds: -1}}}",
        "version: 3\nrecipes: {defaults: {plan_review: {runner: magoo}}}",
        "version: 3\nrecipes: {defaults: {implementation_review: {runner: comitia}}}",
        "version: 3\nrecipes: {defaults: {pr_review: {runner: wade}}}",
        "version: 3\nrecipes: {defaults: {pr_review: {runner: magoo, bots: [auto]}}}",
        "version: 3\nrecipes: {defaults: {plan_review: {runner: comitia, tool: codex}}}",
        "version: 3\nrecipes: {defaults: {implementation_review: 0}}",
        "version: 3\nrecipes: {definitions: {'../bad': {}}}",
        "version: 3\npermissions: {allowed_commands: ['wade *']}",
        "version: 3\nmethods: {writer: 'path:../untrusted'}",
        "version: 3\nmethods: {writer: 'builtin:missing'}",
        "version: 3\nprovider: {name: github, settings: {token: example}}",
    ],
)
def test_settings_are_strict(invalid: str) -> None:
    with pytest.raises(ConfigError):
        parse_settings(invalid.encode())


def test_github_reviewers_support_users_and_teams_but_bots_use_registry_names() -> None:
    config = settings("recipes: {defaults: {pr_review: {reviewers: [pat, acme/core-team]}}}")
    result = resolve_recipe(config, task(), explicit="pr-only")
    assert result.pr_review and result.pr_review.reviewers == ("pat", "acme/core-team")
    assert ResolvedRecipe.model_validate_json(result.model_dump_json()) == result
    for field in ("reviewers: [a/b/c]", "reviewers: [../x]", "bots: [acme/bot]"):
        with pytest.raises(ConfigError):
            settings(f"recipes:\n  defaults:\n    pr_review: {{{field}}}")


def test_no_implicit_switch_when_a_stage_is_disabled() -> None:
    config = settings("""
project: {required_reviews: [plan_review]}
recipes:
  definitions:
    feature: {plan_review: false}
""")
    with pytest.raises(ConfigError, match="cannot skip plan_review"):
        resolve_recipe(config, task())
    with pytest.raises(ConfigError, match="cannot skip plan_review"):
        resolve_recipe(config, task(), use_brief=True)
    with pytest.raises(ConfigError, match="cannot skip plan_review"):
        resolve_recipe(config, task("easy"))
    assert resolve_recipe(config, task("easy"), has_plan=True).planning == "reuse"
    with pytest.raises(ConfigError, match="Unknown recipe"):
        resolve_recipe(config, task(), explicit="other")


def test_required_pr_review_cannot_be_fixed_by_switching_to_quick_fix() -> None:
    config = settings("project: {required_reviews: [pr_review]}")
    with pytest.raises(ConfigError, match="reviewer") as exc:
        resolve_recipe(config, task("easy"))
    assert "choose quick-fix" not in str(exc.value)


def test_pr_only_can_skip_all_optional_reviews_and_docs() -> None:
    config = settings("""
recipes:
  defaults: {docs_check: true, helper_timeout_seconds: 1250, docs_writer: codex}
  definitions:
    pr-only: {pr_review: false, docs_check: false, helper_timeout_seconds: 0.25}
  by_complexity: {easy: pr-only}
""")
    resolved = resolve_recipe(config, task("easy"))
    assert resolved.name == "pr-only"
    assert (
        not resolved.implementation_review and not resolved.pr_review and not resolved.plan_review
    )
    assert not resolved.docs_check and not resolved.docs_writer
    assert resolved.helper_timeout_seconds == 0.25
    assert resolve_recipe(config, task()).helper_timeout_seconds == 1250
    older = resolved.model_dump(exclude={"docs_check", "helper_timeout_seconds"})
    saved = ResolvedRecipe.model_validate(older)
    assert saved.docs_check and saved.helper_timeout_seconds == 900


def test_bot_logins_use_github_casing_and_preserve_automatic_trigger_exemption() -> None:
    rules = settings("""
project:
  automatic_bots: [MyReviewBot, CoDeX]
recipes:
  defaults:
    pr_review: {bots: [myreviewbot, MyReviewBot, codex, CodeRabbit]}
""")
    choice = resolve_recipe(rules, task("medium")).pr_review
    assert choice
    assert choice.bots == ("myreviewbot", "codex", "coderabbit")
    assert choice.automatic == ("myreviewbot", "codex")


def test_wade_uses_its_own_project_contract() -> None:
    root = Path(__file__).resolve().parents[3]
    project = parse_settings((root / ".wade.yml").read_bytes())
    assert project.provider.name == "github"
    assert project.checks.timeout_seconds == 5400
    assert "./scripts/check-all.sh" in project.checks.code
    assert (root / "scripts/check-all.sh").is_file()
    for tier in Complexity:
        recipe = resolve_recipe(project, task(tier.value))
        assert recipe.implementation_review
        assert recipe.pr_review and recipe.pr_review.required
        assert "codex" in recipe.pr_review.bots


def test_check_deadline_defaults_to_fifteen_minutes() -> None:
    assert settings().checks.timeout_seconds == 900
    for refused in (0, 86_401):  # Python cannot wait for a very long time.
        with pytest.raises(ConfigError, match="timeout_seconds"):
            settings(f"checks: {{timeout_seconds: {refused}}}")


def test_specialists_follow_complexity_and_can_be_disabled_individually() -> None:
    default = resolve_recipe(settings(), task("easy"))
    assert not default.test_writer and not default.docs_writer
    config = settings("""
checks: {code: [./scripts/test.sh]}
models:
  codex:
    complex: {model: specialist, effort: high}
recipes:
  defaults: {docs_writer: codex}
  definitions:
    rigorous: {test_writer: codex}
    feature: {docs_writer: false}
""")
    selected = resolve_recipe(config, task("complex"))
    assert selected.test_writer and selected.test_writer.model == "specialist"
    assert selected.test_writer.effort == "high" and selected.test_writer == selected.docs_writer
    assert selected.writer.tool == "claude"
    assert resolve_recipe(config, task("easy")).docs_writer
    assert not resolve_recipe(config, task("medium")).docs_writer


def test_test_first_cannot_run_an_unconfigured_command() -> None:
    config = settings("recipes: {defaults: {test_writer: codex}}")
    with pytest.raises(ConfigError, match=r"checks\.code"):
        resolve_recipe(config, task())


def test_alternatives_follow_named_recipe_defaults_and_complexity() -> None:
    config = settings("""
models:
  codex:
    easy: {model: compact, effort: high}
recipes:
  defaults: {alternatives: [codex, claude]}
  definitions:
    single: {alternatives: false}
    compare: {}
""")
    pair = resolve_recipe(config, task("easy"), explicit="compare").alternatives
    assert pair and pair[0].model == "compact" and pair[0].effort == "high"
    assert [p.tool for p in pair] == ["codex", "claude"]
    assert not resolve_recipe(config, task(), explicit="single").alternatives
    assert not resolve_recipe(settings(), task()).alternatives


@pytest.mark.parametrize("value", ["[codex]", "[codex, codex, claude]", "[codex, unknown]", "true"])
def test_invalid_alternatives_fail_at_setup(value: str) -> None:
    with pytest.raises(ConfigError, match="alternatives"):
        settings(f"recipes:\n  defaults:\n    alternatives: {value}\n")


SHARED = {
    "none": "",
    "limits": "implementation_review: {max_rounds: 4}, plan_review: {runner: comitia}",
    "direct": "planning: direct, writer: codex",
    "planned": "planning: if_missing, pr_review: {runner: magoo, profile: deep}",
    "skipped": "implementation_review: false, pr_review: {bots: [codex]}",
    "magoo": "implementation_review: {runner: magoo}, pr_review: {reviewers: [pat]}",
}
OWN = {
    "none": "",
    "rounds": "implementation_review: {max_rounds: 1}, pr_review: {runner: magoo}",
    "off": "plan_review: false, pr_review: {runner: magoo}, max_repairs: 5",
}


@pytest.mark.parametrize("source", ["quick-fix", "feature", "rigorous", "pr-only", "ours"])
@pytest.mark.parametrize("own", OWN)
@pytest.mark.parametrize("shared", SHARED)
def test_a_copied_recipe_runs_like_its_source(source: str, own: str, shared: str) -> None:
    if source == "pr-only" and own != "none":
        own = "none"  # That name accepts no internal stages.
    extra = (
        f"recipes: {{defaults: {{{SHARED[shared]}}}, definitions: {{ours: {{}}, "
        f"{source}: {{{OWN[own]}}}}}}}\n"
    ).replace("{ours: {}, ours:", "{ours:")
    config = settings(extra)
    copied = copy_recipe(config, source)
    recipes = config.recipes.model_copy(
        update={"definitions": {**config.recipes.definitions, "copy": copied}}
    )
    # The copy has to survive the settings file too.
    raw = config.model_copy(update={"recipes": recipes}).model_dump(mode="json", exclude_none=True)
    saved = parse_settings(json.dumps(raw).encode())

    def resolved(name: str, **situation: bool) -> dict[str, object] | str:
        try:
            result = resolve_recipe(saved, task("complex"), explicit=name, **situation)
        except ConfigError as exc:
            return str(exc).partition(".")[0].removeprefix(name)
        found = result.model_dump(exclude={"name"})
        if source == "quick-fix" and found["pr_review"]:
            del found["pr_review"]["optional"]  # Only the built-in name leaves this review open.
        return found

    for situation in ({}, {"has_plan": True}, {"use_brief": True}):
        assert resolved("copy", **situation) == resolved(source, **situation)


def test_copying_keeps_inherited_choices_out_of_the_new_recipe() -> None:
    config = settings("recipes: {defaults: {writer: codex, plan_review: {max_rounds: 2}}}")
    assert copy_recipe(config, "feature") == Recipe()
    rigorous = copy_recipe(config, "rigorous").model_dump(exclude_none=True)
    # Two rounds of plan review come from the defaults either way.
    assert rigorous == {"implementation_review": {"max_rounds": 3}}
    with pytest.raises(ConfigError, match="Unknown recipe"):
        copy_recipe(config, "missing")


def test_a_copy_of_the_shortcut_keeps_skipping_when_the_defaults_change() -> None:
    before = settings(
        "recipes: {defaults: {planning: direct, implementation_review: false,"
        " pr_review: {bots: [codex]}}}"
    )
    copied = copy_recipe(before, "pr-only").model_dump_json(exclude_none=True)
    after = settings(
        "recipes: {defaults: {planning: if_missing, implementation_review: {runner: magoo},"
        f" pr_review: {{bots: [codex]}}}}, definitions: {{mine: {copied}}}}}"
    )
    mine = resolve_recipe(after, task(), explicit="mine")
    assert mine.planner is None and mine.implementation_review is None
