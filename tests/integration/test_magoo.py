"""Real Git, controller and CLI. Simulate Magoo as its own process and GitHub in memory."""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

import pytest

from tests.integration import test_delivery, test_delivery_status, test_pr_coordination
from tests.integration.delivery_project import PR, fake_writer
from tests.integration.test_delivery import CONFIG, SUBMIT, Host, change_base, invoke
from tests.integration.test_pr_coordination import MERGE, REVIEW, GitHub
from wade.providers import delivery as github
from wade.services.delivery import coordination, magoo, records

host = test_delivery.host
site = test_pr_coordination.site
WRITE = f"echo fix > fix.py\n{SUBMIT} > ../first\n"
REPAIR = WRITE + f"echo fixed > fix.py\n{SUBMIT} --explain 'Bounded the retry' > ../second\n"


@pytest.fixture
def panel(host: Host, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = host.root.parent / "magoo fixture"
    home.mkdir()
    executable = home / "magoo"
    fixture = Path(__file__).with_name("magoo_stub.py")
    command = shlex.join([sys.executable, "-I", str(fixture)])
    executable.write_text("#!/bin/sh\nexec " + command + ' "$@"\n')
    executable.chmod(0o755)
    monkeypatch.setenv("MAGOO_FIXTURE", str(home))
    monkeypatch.setattr(magoo, "executable", lambda: str(executable))
    monkeypatch.setattr(github, "threads", lambda _: ())
    fake_writer(host.root, monkeypatch, WRITE)
    return home


def settings(host: Host, *, branch: int = 0, pr: int = 0, optional: bool = False) -> None:
    content = CONFIG
    if pr and not optional:
        content = CONFIG.replace("project:\n", "project:\n  required_reviews: [pr_review]\n")
    content += "\nrecipes:\n  defaults:\n"
    if branch:
        content += f"    implementation_review: {{runner: magoo, max_rounds: {branch}}}\n"
    if pr:
        content += f"    pr_review: {{runner: magoo, profile: deep, max_rounds: {pr}}}\n"
    change_base(host, ".wade.yml", content)


def reviews(directory: Path) -> list[list[str]]:
    calls = [json.loads(line) for line in (directory / "calls").read_text().splitlines()]
    return [args for args in calls if args[0] in ("branch", "pr")]


def test_branch_and_pr_use_distinct_targets_and_budgets(site: GitHub, panel: Path) -> None:
    dev = site.host
    settings(dev, branch=1, pr=1)
    args = ("implement", "42")
    assert "separately" in invoke(*args, "--preview")
    assert not (panel / "calls").exists()
    out = invoke(*args)
    assert "Ready for review" in out and "Local Magoo review 52" in out, out
    dev.prompt.assert_called_once()
    assert dev.prompt.call_args.args[0].count("up to 10 sessions") == 2
    saved = dev.saved()
    assert [a.stage for a in saved.attempts] == ["writer", "docs", "implementation_review"]
    review = saved.attempts[-1]
    assert review.magoo and review.magoo.run_id == 51
    assert review.magoo.sessions and review.magoo.sessions.count == 5
    assert review.assessment and "Retry delay" in review.assessment.risks[0]
    assert "docs" in dev.review.call_args.args[0].prompt
    branch, published = reviews(panel)
    assert branch[:2] == ["branch", "wade/42"] and "--base" in branch
    assert published[:2] == ["pr", "107"] and "--prior" not in published
    budget = records.pr_budget(PR, None)
    assert budget.heads == (saved.head,) and budget.magoo_profile == "deep"
    assert len(budget.attempts) == 1 and budget.attempts[0].stage == "pr_review"
    assert not site.requests and dev.mutations == ["createPullRequest"]
    status = json.loads(invoke(*REVIEW, "--json"))
    assert not status["missing"] and not status["reviews"] and not status["decision"]
    assert not json.loads(invoke(*MERGE, "--json"))["blockers"]
    assert "No additional" in invoke(*REVIEW, "--request")
    invoke("resume", "--pr", "107")
    assert len(reviews(panel)) == 2


def test_branch_repair_costs_a_full_round(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings(host, branch=1)
    monkeypatch.setenv("MAGOO_MODE", "p0")
    fake_writer(host.root, monkeypatch, REPAIR)
    out = invoke("implement", "42")
    assert "Allow one more" in out, out
    assert "Retry is unbounded" in (host.root.parent / "first").read_text()
    assert not host.mutations and len(reviews(panel)) == 1
    assert "Ready for review" in invoke("resume", "42")
    first, second = reviews(panel)
    assert "--prior" not in first and second[second.index("--prior") + 1] == "51"
    assert "Bounded the retry" in second[second.index("--instruction") + 1]
    steps = [a for a in host.saved().attempts if a.magoo]
    assert [(s.round, s.focused) for s in steps] == [(1, False), (2, False)]
    assert steps[0].assessment and steps[0].assessment.findings[0].paths == ("fix.py",)


@pytest.mark.parametrize(
    "bad", ["partial", "base", "profile", "plan", "fail", "wrong head", "wrong prior"]
)
def test_invalid_branch_result_cannot_publish(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    settings(host, branch=1)
    monkeypatch.setenv("MAGOO_MODE", bad)
    out = invoke("implement", "42")
    assert "Magoo" in out and not host.mutations
    assert host.saved().phase == "parked" and not host.saved().publication.delivered
    if bad in ("base", "wrong head"):
        assert not reviews(panel) and not host.review.called


def test_method_change_needs_one_new_approval(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings(host, branch=1)
    monkeypatch.setenv("MAGOO_MODE", "change")
    assert "method changed" in invoke("implement", "42")
    assert not reviews(panel) and not host.review.called
    assert "Ready for review" in invoke("resume", "42")
    assert len(reviews(panel)) == 1 and host.prompt.call_count == 2


def test_preflight_refusal_precedes_work(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings(host, branch=1)
    monkeypatch.setenv("MAGOO_MODE", "refused")
    assert "Seat cannot run" in invoke("implement", "42", code=1)
    assert not host.prompt.called and not reviews(panel)
    assert not records.history(host.root / ".git")


@pytest.mark.parametrize("bad", ["wrong repo", "relabeled", "partial", "decline"])
def test_pr_only_does_not_grant_review_on_bad_or_refused_result(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    dev = site.host
    settings(dev, pr=1)
    monkeypatch.setenv("MAGOO_MODE", bad)
    out = invoke("implement", "42", "--recipe", "pr-only")
    assert "Ready for review" in out and "Review pending" in out, out
    assert dev.saved().phase == "published" and not site.requests
    assert not records.pr_budget(PR, None).reports
    assert json.loads(invoke(*MERGE, "--json"))["blockers"]
    status = json.loads(invoke(*REVIEW, "--json"))
    assert status["rounds"] == int(bad not in ("wrong repo", "decline"))
    assert status["missing"] == ["Magoo"] and status["magoo_available"]
    monkeypatch.delenv("MAGOO_MODE")
    assert "Local Magoo review" in invoke(*REVIEW, "--request")
    assert not json.loads(invoke(*MERGE, "--json"))["blockers"]
    assert dev.mutations == ["createPullRequest"]


def test_pr_only_feedback_without_comments_does_not_reset_rounds(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = site.host
    settings(dev, pr=1)
    monkeypatch.setenv("MAGOO_MODE", "p1")
    assert "wade feedback --pr 107" in invoke("implement", "42", "--recipe", "pr-only")
    first = site.head
    assert json.loads(invoke(*MERGE, "--json"))["blockers"]
    inbox = json.loads(invoke("feedback", "--pr", "107", "--json"))
    (item,) = inbox["items"]
    assert item["source"] == "report" and "Retry is unbounded" in item["text"]
    assert not item["can_resolve"]
    assert "Retry is unbounded" not in invoke("resume", "--pr", "107", "--json")
    fake_writer(
        dev.root, monkeypatch, f"echo fixed > fix.py\n{SUBMIT} --fixed '1=Limited the retry'\n"
    )
    out = invoke("feedback", "--pr", "107", "--recipe", "quick-fix")
    assert "Ready for review" in out and "approve another full round" in out, out
    assert site.head != first and dev.mutations.count("createPullRequest") == 1
    assert not site.requests and len(reviews(panel)) == 1
    assert json.loads(invoke(*MERGE, "--json"))["blockers"]
    assert not json.loads(invoke("feedback", "--pr", "107", "--json"))["items"]
    assert "Local Magoo review 52" in invoke(*REVIEW, "--request")
    assert "Add one round" in dev.prompt.call_args.args[0]
    assert "--prior" in reviews(panel)[1]
    budget = records.pr_budget(PR, None)
    assert budget.limit == 2 and budget.heads == (first, site.head)
    assert len(budget.attempts) == 2 and not site.requests
    assert not json.loads(invoke(*MERGE, "--json"))["blockers"]


@pytest.mark.parametrize("mode", ["held", "p2"])
def test_advice_is_visible_and_blockers_still_count(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    dev = site.host
    settings(dev, pr=1)
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(dev, monkeypatch)
    monkeypatch.setenv("MAGOO_MODE", mode)
    assert "1 finding" in invoke("implement", "42")
    assert "local findings" in invoke("status")
    assert "local findings" in invoke("today", "--offline")
    assert bool(json.loads(invoke(*MERGE, "--json"))["blockers"]) == (mode == "held")


def test_optional_review_never_holds_up_delivery(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings(site.host, pr=1, optional=True)
    assert "Optional review" in invoke("implement", "42")
    assert not (panel / "calls").exists()
    site.host.pull["isDraft"] = True
    assert "No additional" in invoke(*REVIEW, "--request")
    assert not (panel / "calls").exists()
    site.host.pull["isDraft"] = False
    assert "Local Magoo" in invoke(*REVIEW, "--request")
    assert len(reviews(panel)) == 1 and not site.requests


def test_second_request_cannot_use_a_stale_preview(site: GitHub, panel: Path) -> None:
    dev = site.host
    settings(dev, pr=3, optional=True)
    invoke("implement", "42")
    health, run = coordination.lookup(dev.root, PR.number)
    assert run
    stale = magoo.preview(run, 1, None, health=health)
    choice = run.preview.recipe.pr_review
    assert "Local Magoo" in invoke(*REVIEW, "--request")
    with pytest.raises(records.DeliveryError, match="Another review"):
        records.pr_budget(PR, choice, attempt=stale)
    assert len(reviews(panel)) == 1
    assert len(records.pr_budget(PR, None).heads) == 1


def test_pr_turns_to_draft_while_deciding(site: GitHub, panel: Path) -> None:
    dev = site.host
    settings(dev, pr=1, optional=True)
    invoke("implement", "42")

    def convert(*args: str) -> bool:
        dev.pull["isDraft"] = True
        return True

    dev.prompt.side_effect = convert
    assert "PR changed" in invoke(*REVIEW, "--request", code=1)
    assert not reviews(panel) and not records.pr_budget(PR, None).heads


def test_prior_cannot_drop_a_blocker(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings(host, branch=2)
    monkeypatch.setenv("MAGOO_MODE", "drop")
    fake_writer(host.root, monkeypatch, REPAIR)
    out = invoke("implement", "42")
    assert "do not account" in out and not host.mutations
    assert len(reviews(panel)) == 2
    assert host.saved().attempts[-1].outcome == "failed"


def test_approval_changed_before_launch_never_authorizes_a_different_method(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = site.host
    settings(dev, pr=1)
    monkeypatch.setenv("MAGOO_MODE", "change")
    dev.prompt.side_effect = [True, False]
    out = invoke("implement", "42")
    assert "Review declined" in out and "Ready for review" in out
    assert not reviews(panel)
    assert "changed" in dev.prompt.call_args.args[0]
    assert not records.pr_budget(PR, None).heads
    assert "Magoo" in json.loads(invoke(*REVIEW, "--json"))["missing"]
