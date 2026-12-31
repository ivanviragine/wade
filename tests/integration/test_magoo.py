"""Real Git, controller and CLI. Simulate Magoo as its own process and GitHub in memory."""

from __future__ import annotations

import json
import shlex
import sys
from contextlib import chdir
from pathlib import Path

import pytest

from tests.integration import test_delivery, test_delivery_status, test_pr_coordination
from tests.integration.delivery_project import PR, fake_writer, git
from tests.integration.test_delivery import CONFIG, SUBMIT, Host, change_base, invoke
from tests.integration.test_jobs import until
from tests.integration.test_pr_coordination import MERGE, REVIEW, GitHub
from wade.models.cockpit import GuideRequest
from wade.models.magoo import MagooReview
from wade.models.run import Attempt, FeedbackItem, Finding
from wade.providers import delivery as github
from wade.providers import published
from wade.services import cockpit, jobs
from wade.services.delivery import coordination, magoo, preparation, records
from wade.services.delivery_preview import preview as delivery_preview
from wade.ui import prompts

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


def status_command(dev: Host) -> str:
    return shlex.join(["wade", "review", "pr", "--repo", str(dev.root), "--pr", "107"])


def test_branch_and_pr_use_distinct_targets_and_budgets(site: GitHub, panel: Path) -> None:
    dev = site.host
    settings(dev, branch=1, pr=1)
    args = ("implement", "42")
    assert "separately" in invoke(*args, "--preview")
    assert not (panel / "calls").exists()
    out = invoke(*args)
    assert "Ready for review" in out and "Local Magoo review 52" in out, out
    assert "review pending" not in out.lower()
    handoff = json.loads((dev.root.parent / "first").read_text())
    assert "Close the writer" in handoff["message"] and "Magoo" in handoff["message"]
    assert "Close the writer" not in out
    replay = json.loads(invoke("resume", "--pr", "107", "--json"))["reply"]
    assert "Ready for review" in replay["message"]
    assert status_command(dev) in replay["message"]
    assert "pending" not in replay["message"].lower()
    assert "Close the writer" not in replay["message"]
    assert f"magoo report 51 in {dev.root}" in out
    dev.prompt.assert_called_once()
    assert dev.prompt.call_args.args[0].count("up to 10 sessions") == 2
    saved = dev.saved()
    with chdir(saved.checkout):
        assert json.loads(invoke("submit", "--json")) == replay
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
    report = json.loads(invoke("stats", "--json"))
    panels = [a for a in report["attempts"] if a["source"] == "panel"]
    assert [(a["stage"], a["sessions"]["count"]) for a in panels] == [
        ("implementation_review", 5),
        ("pr_review", 5),
    ]
    assert report["totals"]["attempts"] == 4
    assert report["totals"]["reported_usd"] == 0.06
    assert report["totals"]["partial_panels"] == 2
    assert "partial panel" in invoke("stats", "--offline")
    assert report["samples"][0]["reviews"][-1]["result"] == "clean"
    assert not site.requests and dev.mutations == ["createPullRequest"]
    status = json.loads(invoke(*REVIEW, "--json"))
    assert not status["missing"] and not status["reviews"] and not status["decision"]
    assert not json.loads(invoke(*MERGE, "--json"))["blockers"]
    assert "No additional" in invoke(*REVIEW, "--request")
    with chdir(dev.root.parent):
        resumed = invoke("resume", "--repo", str(saved.checkout), "--pr", "107")
        assert status_command(dev) in resumed
        command = shlex.split(resumed.split("Magoo review status · ")[1].splitlines()[0])[1:]
        assert "0 blockers" in invoke(*command)
    assert len(reviews(panel)) == 2

    # Both reports predate frozen summaries. They have no discussion to refresh.
    calls = (panel / "calls").read_bytes()
    refreshed = json.loads(invoke("stats", "--by-pr", "--refresh-magoo", "--json"))
    assert (panel / "calls").read_bytes() == calls
    assert not any("refresh unavailable" in gap for gap in refreshed["gaps"])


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


@pytest.mark.parametrize("bad", ["base", "profile", "plan", "wrong head", "wrong prior"])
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


@pytest.mark.parametrize("mode", ["change", "refresh", "legacy refresh"])
def test_refreshed_review_keeps_one_numbered_run(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    settings(host, branch=1)
    monkeypatch.setenv("MAGOO_MODE", mode)
    assert "Ready for review" in invoke("implement", "42")
    assert len(reviews(panel)) == (2 if mode == "legacy refresh" else 1)
    receipt = host.saved().attempts[-1].magoo
    assert receipt and receipt.run_id == 51
    if mode != "change":
        assert receipt.previous_plan_id and receipt.previous_plan_id != receipt.plan.plan_id
    assert host.prompt.call_count == 1


@pytest.mark.parametrize("mode", ["new revision", "refreshed partial"])
def test_changed_material_or_incomplete_refresh_never_earns_credit(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    settings(host, branch=1)
    monkeypatch.setenv("MAGOO_MODE", mode)
    assert "incomplete" in invoke("implement", "42")
    attempt = host.saved().attempts[-1]
    assert attempt.magoo and attempt.magoo.previous_plan_id
    assert attempt.incomplete and attempt.outcome == "failed"
    assert len(reviews(panel)) == 1


def test_preflight_refusal_precedes_work(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings(host, branch=1)
    monkeypatch.setenv("MAGOO_MODE", "refused")
    assert "Seat cannot run" in invoke("implement", "42", code=1)
    assert not host.prompt.called and not reviews(panel)
    assert not records.history(host.root / ".git")


@pytest.mark.parametrize("bad", ["wrong repo", "relabeled"])
def test_review_must_match_the_selected_pr(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    root = site.host.root
    settings(site.host, pr=1)
    run = preparation.propose(root, delivery_preview(root, "42", recipe="pr-only"))
    git(root, "commit", "--allow-empty", "-m", "PR head")
    git(root, "push", "origin", f"HEAD:refs/heads/{run.branch}")
    github.create(PR.repository, "repo", run.branch, "integration", "Fix", "", draft=False)
    health = published.inspect(PR)
    run.head = health.pr.head
    monkeypatch.setenv("MAGOO_MODE", bad)
    if bad == "wrong repo":
        with pytest.raises(records.DeliveryError, match="different PR"):
            magoo.preview(run, 1, None, health=health)
        assert not reviews(panel)
    else:
        attempt = magoo.preview(run, 1, None, health=health)
        with pytest.raises(records.DeliveryError, match="another plan or target"):
            magoo.execute(attempt, None)
        assert attempt.outcome == "failed"


@pytest.mark.parametrize("bad", ["decline", "started-error"])
def test_pr_only_does_not_grant_review_on_bad_or_refused_result(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    dev = site.host
    settings(dev, pr=1)
    monkeypatch.setenv("MAGOO_MODE", bad)
    out = invoke("implement", "42", "--recipe", "pr-only")
    assert "Ready for review" in out and out.count("Review not confirmed") == 1, out
    assert status_command(dev) in out and status_command(dev) + " --request" not in out
    replay = json.loads(invoke("resume", "--pr", "107", "--json"))["reply"]
    assert status_command(dev) in replay["message"]
    assert dev.saved().phase == "published" and not site.requests
    assert not records.pr_budget(PR, None).reports
    assert json.loads(invoke(*MERGE, "--json"))["blockers"]
    status = json.loads(invoke(*REVIEW, "--json"))
    assert status["rounds"] == 0
    assert status["missing"] == ["Magoo"] and status["magoo_available"]
    # Check recovery after a refusal and after a review that started but failed.
    with chdir(test_pr_coordination.other_checkout(dev.root)):
        other = json.loads(invoke(*REVIEW, "--json"))
        assert other["missing"] == ["Magoo"] and not other["magoo_available"]
    monkeypatch.delenv("MAGOO_MODE")
    assert "Local Magoo review" in invoke(*REVIEW, "--request")
    assert not json.loads(invoke(*MERGE, "--json"))["blockers"]
    assert dev.mutations == ["createPullRequest"]


@pytest.mark.parametrize("where", ["branch", "pr"])
def test_stopping_the_browser_action_spends_no_round(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    settings(site.host, **{where: 1})
    run = magoo._invoke

    def stop(root: Path, *args: str, timeout: int = 120) -> object:
        if "--plan" in args:
            raise jobs.Stopped
        return run(root, *args, timeout=timeout)

    monkeypatch.setattr(magoo, "_invoke", stop)
    invoke("implement", "42", code=130)
    if where == "branch":
        saved = site.host.saved()
        assert saved.attempts[-1].outcome == "cancelled"
        # The CLI writer is still in wade submit when the review stops.
        # Its exit must release the checkout without another command.
        until(lambda: not records.busy(saved), seconds=5)
    else:
        budget = records.pr_budget(PR, None)
        assert not budget.heads and budget.attempts[-1].outcome == "cancelled"


def test_dispute_only_handoff_does_not_offer_a_new_review(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = site.host
    settings(dev, pr=1)
    monkeypatch.setenv("MAGOO_MODE", "p1")
    invoke("implement", "42", "--recipe", "pr-only")
    fake_writer(dev.root, monkeypatch, f"{SUBMIT} --dispute '1=covered by tests' > ../answer\n")
    out = invoke("feedback", "--pr", "107", "--recipe", "quick-fix")
    assert "Disputes recorded locally" in out
    saved = dev.saved()
    choice = saved.preview.recipe.pr_review
    assert choice and choice.required and not choice.optional
    assert saved.publication.pushed is None
    assert "Close the writer" not in (dev.root.parent / "answer").read_text()
    assert len(reviews(panel)) == 1


def test_feedback_reply_does_not_cache_the_allowance_before_review(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = site.host
    settings(dev, pr=2)
    monkeypatch.setenv("MAGOO_MODE", "p1")
    assert "wade feedback --pr 107" in invoke("implement", "42")
    fake_writer(
        dev.root,
        monkeypatch,
        f"echo fixed > fix.py\n{SUBMIT} --fixed '1=Limited the retry' > ../fixed-reply\n",
    )
    out = invoke("feedback", "--pr", "107")
    assert "Local Magoo review 52" in out and "0 findings" in out
    assert len(records.pr_budget(PR, None).heads) == 2
    replay = json.loads(invoke("resume", "--pr", "107", "--json"))["reply"]["message"]
    assert status_command(dev) in replay and "addressed" in replay
    assert "rounds left" not in replay and "Fresh PR review" not in replay
    assert len(reviews(panel)) == 2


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
        dev.root,
        monkeypatch,
        f"echo fixed > fix.py\n{SUBMIT} --fixed '1=Limited the retry' > ../fixed-reply\n",
    )
    out = invoke("feedback", "--pr", "107", "--recipe", "quick-fix")
    assert "Ready for review" in out and "approve another full round" in out, out
    assert "Close the writer so WADE can continue" in (dev.root.parent / "fixed-reply").read_text()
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
    review = json.loads(invoke("stats", "--offline", "--json"))["samples"][0]["reviews"][-1]
    assert review["result"] == "findings"
    assert review["blockers"] == int(mode == "held")
    assert review["advisory"] == int(mode != "held")
    # GitHub would merge it. Today follows the local review, like the PR's own page.
    dev.pull.update(reviewDecision="APPROVED", mergeStateStatus="CLEAN")
    (card,) = [c for c in cockpit.overview("client", offline=False, quota=None).cards if c.steps]
    ready = "Ready to merge into integration"
    assert card.headline == ("Changes requested" if mode == "held" else ready)
    assert card.work.mergeable == (mode != "held")
    dev.pull["id"] = "replacement"
    assert "local findings" not in invoke("status")
    assert "local findings" not in invoke("today", "--offline")


@pytest.mark.parametrize(
    ("mode", "code", "count"), [("held legacy", 0, 1), ("held modern", 2, 1), ("mixed", 2, 2)]
)
def test_held_blockers_count_once(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch, mode: str, code: int, count: int
) -> None:
    settings(site.host, pr=1)
    monkeypatch.setenv("MAGOO_MODE", mode)
    invoke("implement", "42")
    budget = records.pr_budget(PR, None)
    receipt = budget.attempts[-1].magoo
    assert receipt and receipt.exit_code == code
    assert len(receipt.blockers) == len(budget.reports[-1].findings) == count
    assert "1 held back" in invoke(*REVIEW)
    assert json.loads(invoke(*MERGE, "--json"))["blockers"]


@pytest.mark.parametrize("mode", ["partial", "fail", "broken seal", "contradiction", "conflict"])
def test_contradictory_receipt_retains_evidence_without_credit(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    settings(site.host, pr=1)
    monkeypatch.setenv("MAGOO_MODE", mode)
    assert "incomplete" in invoke("implement", "42")
    budget = records.pr_budget(PR, None)
    assert budget.attempts[-1].incomplete and budget.reports[-1].incomplete
    if mode == "conflict":
        assert "same ID" in budget.attempts[-1].incomplete
        assert budget.reports[-1].findings[0].blocking
        monkeypatch.setenv("MAGOO_MODE", "incomplete")
        invoke(*REVIEW, "--request")
        reports = records.pr_budget(PR, None).reports
        assert len(reports) == 2 and reports[-1].findings == budget.reports[-1].findings
        monkeypatch.setenv("MAGOO_MODE", "checkpoint")
        invoke(*REVIEW, "--request")
        latest = records.pr_budget(PR, None).reports[-1]
        assert len(latest.findings) == 3  # F2 in each run describes a different problem.
        assert any(f.blocking for f in latest.findings)
    assert json.loads(invoke(*REVIEW, "--json"))["missing"] == ["Magoo"]


def test_optional_review_never_holds_up_delivery(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings(site.host, pr=1, optional=True)
    out = invoke("implement", "42")
    assert "Optional review" in out and status_command(site.host) in out
    assert "--request" not in out.split("Optional review")[-1]
    assert "Close the writer" not in (site.host.root.parent / "first").read_text()
    assert not (panel / "calls").exists()
    with chdir(test_pr_coordination.other_checkout(site.host.root)):
        other = json.loads(invoke(*REVIEW, "--json"))
        assert not other["missing"] and not other["magoo_available"]
    site.host.pull["isDraft"] = True
    assert "No additional" in invoke(*REVIEW, "--request")
    assert not (panel / "calls").exists()
    site.host.pull["isDraft"] = False
    assert "Local Magoo" in invoke(*REVIEW, "--request")
    assert len(reviews(panel)) == 1 and not site.requests


def test_optional_review_selected_at_launch_has_a_status_command(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = site.host
    settings(dev, pr=1, optional=True)
    monkeypatch.setattr(prompts, "is_tty", lambda: True)
    monkeypatch.setattr(prompts, "select", lambda _, names: names.index("quick-fix"))
    monkeypatch.setattr(prompts, "multi_select", lambda _, names, checked: [len(names) - 1])
    assert "Local Magoo review" in invoke("implement", "42", "--edit")
    assert "Close the writer" in (dev.root.parent / "first").read_text()
    assert status_command(dev) in invoke("resume", "--pr", "107")
    assert len(reviews(panel)) == 1 and not site.requests


def test_interrupted_reservation_refunds_only_its_extension(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = site.host
    settings(dev, pr=1)
    invoke("implement", "42")
    health, run = coordination.lookup(dev.root, PR.number)
    assert run
    attempt = magoo.preview(run, 2, None, health=health)
    choice = run.preview.recipe.pr_review
    current = records.pr_budget(PR, choice, attempt=attempt, extend=True)
    assert current.limit == len(current.heads) == 2
    with pytest.raises(records.DeliveryError, match="Another review"):
        records.pr_budget(PR, choice, attempt=attempt)
    monkeypatch.setattr(records, "alive", lambda _: False)
    restored = records.pr_budget(PR, None)
    assert restored.limit == len(restored.heads) == 1
    assert restored.attempts[-1].outcome == "failed"
    assert restored.attempts[0].spends_round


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


@pytest.mark.parametrize(
    ("state", "base_changed"),
    [
        pytest.param("closed", False, id="closed"),
        pytest.param("merged", False, id="merged-at-reviewed-base"),
        pytest.param("merged", True, id="merged-with-different-base"),
    ],
)
def test_pr_closes_during_review_preserves_findings_without_feedback_advice(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch, state: str, base_changed: bool
) -> None:
    settings(site.host, pr=1)
    monkeypatch.setenv("MAGOO_MODE", "p1")
    execute = magoo.execute

    def close_after_review(attempt: Attempt, earlier: MagooReview | None) -> tuple[Finding, ...]:
        findings = execute(attempt, earlier)
        if state == "closed":
            site.host.pull["state"] = "CLOSED"
        elif base_changed:
            test_delivery_status.merge(site.host)
        else:
            # In a two-parent GitHub merge, baseRefOid stays at the first parent.
            root = site.host.root
            base = git(root, "rev-parse", "origin/integration")
            assert base == attempt.base
            tree = git(root, "rev-parse", f"{site.head}^{{tree}}")
            merged = git(root, "commit-tree", tree, "-p", base, "-p", site.head, "-m", "Merge")
            git(root, "push", "origin", f"{merged}:refs/heads/integration")
            site.host.pull.update(
                state="MERGED",
                mergedAt=test_pr_coordination.NOW,
                mergeCommit={"oid": merged},
                baseRefOid=git(root, "rev-parse", f"{merged}^1"),
            )
        return findings

    monkeypatch.setattr(magoo, "execute", close_after_review)
    out = invoke("implement", "42")
    assert "1 finding" in out and "wade feedback" not in out
    assert f"PR #107 is {state}" in out
    view = json.loads(invoke(*REVIEW, "--json"))
    assert view["state"] == state
    if base_changed:
        # The fixture also advanced the observed base. Keep the report as history.
        assert "earlier head or base" in out and view["local_blockers"] == 0
        assert view["missing"] == ["Magoo"]
    else:
        assert "earlier head or base" not in out
        assert view["missing"] == []
        assert view["local_blockers"] == 1
    assert "wade feedback" not in str(view["notes"])
    # A later adoption without PR review still shows the original findings.
    saved = site.host.saved()
    disabled = saved.preview.recipe.model_copy(update={"pr_review": None})
    preview = saved.preview.model_copy(update={"recipe": disabled})
    adopted = saved.model_copy(update={"preview": preview})
    status = coordination.status(published.inspect(PR), adopted)
    assert "run 51" in str(status.notes) and not status.magoo_available
    with chdir(test_pr_coordination.other_checkout(site.host.root)):
        copy = json.loads(invoke(*REVIEW, "--json"))
        assert copy["missing"] == view["missing"]
        assert copy["local_blockers"] == view["local_blockers"] and copy["rounds"] == 1
        assert "run 51" in str(copy["notes"]) and not copy["magoo_available"]
        assert "No linked delivery" in invoke(*REVIEW, "--request", code=1)
    assert len(reviews(panel)) == 1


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


def test_changed_method_uses_launch_approval(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = site.host
    settings(dev, pr=1)
    monkeypatch.setenv("MAGOO_MODE", "change")
    assert "Ready for review" in invoke("implement", "42")
    assert len(reviews(panel)) == dev.prompt.call_count == 1
    assert records.pr_budget(PR, None).heads


def test_failed_native_review_identifies_the_failed_stage(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings(host, branch=1)
    monkeypatch.setenv("MAGOO_MODE", "incomplete")
    out = invoke("implement", "42")
    assert "run 51" in out and "Challenger stage did not complete" in out
    saved = host.saved()
    assert not saved.publication.delivered
    assert saved.attempts[-1].outcome == "failed"
    assert saved.attempts[-1].magoo and saved.attempts[-1].magoo.run_id == 51


def test_checkpoint_visible_and_continued_once(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings(host, branch=1)
    monkeypatch.setenv("MAGOO_MODE", "checkpoint")
    out = invoke("implement", "42")
    assert "Missing instructions" in out and "Unclassified" in out
    assert "incomplete" in out
    invoke("resume", "42")
    saved = host.saved()
    assert saved.publication.delivered and not saved.publication.covers_task
    assert len(reviews(panel)) == 1
    assert saved.attempts[-1].continued and not magoo.previous(saved.attempts)
    receipt = saved.attempts[-1].magoo
    assert receipt and receipt.sessions and receipt.sessions.count == 1
    assert saved.publication.reviewed_base is None
    assert "Implementation review — incomplete" in str(host.pull["body"])


def test_native_refusal_does_not_leave_a_larger_limit_for_future_pushes(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings(site.host, pr=1)
    monkeypatch.setenv("MAGOO_MODE", "partial")
    assert "incomplete" in invoke("implement", "42")
    assert not records.pr_budget(PR, None).heads
    monkeypatch.setenv("MAGOO_MODE", "decline")
    assert "Plan changed" in invoke(*REVIEW, "--request", code=1)
    assert "Add one round" not in site.host.prompt.call_args.args[0]
    budget = records.pr_budget(PR, None)
    assert budget.limit == 1 and not budget.heads
    assert budget.attempts[-1].outcome == "cancelled"


def test_method_refresh_survives_repair(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = site.host
    settings(dev, branch=2, pr=1)
    monkeypatch.setenv("MAGOO_MODE", "changed-and-blocked")
    fake_writer(dev.root, monkeypatch, REPAIR)
    out = invoke("implement", "42")
    assert "Ready for review" in out, out
    assert [args[0] for args in reviews(panel)] == ["branch", "branch", "pr"]


def test_branch_advice_and_disagreement_stay_local(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings(host, branch=1)
    monkeypatch.setenv("MAGOO_MODE", "p2")
    assert "Ready for review" in invoke("implement", "42")
    local = host.saved().attempts[-1].assessment
    assert local and "Retry is unbounded" in local.findings[0].description
    assert "Retry delay" in local.risks[0]
    body = str(host.pull["body"])
    assert "Retry is unbounded" not in body and "Retry delay" not in body


def test_branch_dispute_discloses_state_without_posting_local_findings(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings(host, branch=2)
    monkeypatch.setenv("MAGOO_MODE", "dispute")
    fake_writer(
        host.root, monkeypatch, WRITE + f"{SUBMIT} --explain 'Confidential evidence' > ../dispute\n"
    )
    assert "Share only a draft" in invoke("implement", "42")
    assert "Draft shared" in invoke("resume", "42")
    body = str(host.pull["body"])
    assert "disputed" in body and "Retry is unbounded" not in body
    assert "Confidential evidence" not in body and "Retry delay" not in body


def test_deferred_draft_feedback_does_not_require_pr_runner(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = site.host
    settings(dev, pr=2)
    assert "Local Magoo review" in invoke("implement", "42")
    dev.pull["isDraft"] = True
    item = FeedbackItem(
        id="T1", revision="abc", text="Check case", paths=("fix.py",), source="github"
    )
    monkeypatch.setattr(github, "threads", lambda _: (item,))
    monkeypatch.setenv("MAGOO_MODE", "refused")
    calls = (panel / "calls").read_bytes()
    fake_writer(
        dev.root, monkeypatch, f"echo fixed > fix.py\n{SUBMIT} --fixed '1=Tested' > ../second\n"
    )
    out = invoke("feedback", "--pr", "107")
    assert "Updated draft" in out and (panel / "calls").read_bytes() == calls


def test_retargeted_pr_does_not_offer_an_unavailable_magoo_review(
    site: GitHub, panel: Path
) -> None:
    settings(site.host, pr=1, optional=True)
    invoke("implement", "42")
    assert json.loads(invoke(*REVIEW, "--json"))["magoo_available"]
    site.host.pull["baseRefName"] = "trunk"
    view = json.loads(invoke(*REVIEW, "--json"))
    assert not view["magoo_available"] and "--request" not in invoke(*REVIEW)
    assert "confirmed delivery" in invoke(*REVIEW, "--request", code=1)
    assert not (panel / "calls").exists()


def test_shared_base_advances_after_review_without_changing_the_pr(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = site.host
    settings(dev, pr=2)
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(dev, monkeypatch)
    monkeypatch.setenv("MAGOO_MODE", "p2")
    assert "Local Magoo review 51" in invoke("implement", "42")
    before = site.head
    assert not json.loads(invoke(*MERGE, "--json"))["blockers"]
    assert "local findings" in invoke("status")
    change_base(dev, "other.py", "other = True\n")
    dev.pull["baseRefOid"] = git(dev.root, "rev-parse", "HEAD")
    current = json.loads(invoke(*REVIEW, "--json"))
    assert current["missing"] == ["Magoo"] and current["magoo_available"]
    assert current["rounds"] == 1 and current["limit"] == 2
    assert json.loads(invoke(*MERGE, "--json"))["blockers"]
    assert "Waiting for review from Magoo" in invoke("status")
    earlier = cockpit.overview("client", offline=False, quota=None)
    assert "local findings" not in invoke("today", "--offline")
    assert not json.loads(invoke("feedback", "--pr", "107", "--json"))["items"]
    assert "Local Magoo review 52" in invoke(*REVIEW, "--request")
    asked = GuideRequest(project="client", run=dev.saved().id)
    assert "Magoo" not in cockpit.guide(earlier, asked).waiting_for  # The page is older.
    assert "--prior" in reviews(panel)[1]
    budget = records.pr_budget(PR, None)
    assert budget.heads == (before, before)
    assert budget.attempts[-1].base == dev.pull["baseRefOid"]
    assert not json.loads(invoke(*MERGE, "--json"))["blockers"]
    assert "Waiting for review from Magoo" not in invoke("status")
    assert "No additional" in invoke(*REVIEW, "--request")


def test_receipts_snapshot_review_and_refresh_only_visible_discussion(
    site: GitHub, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = site.host
    settings(dev, branch=1)
    monkeypatch.setenv("MAGOO_MODE", "usage")
    assert "Ready for review" in invoke("implement", "42")
    saved = dev.saved().attempts[-1].magoo
    assert saved and saved.details and saved.details.run == 51
    calls = panel / "calls"
    before = calls.read_text()
    path = panel / "51"
    report = json.loads(path.read_text())
    report["follow_up"] = dict(
        report["phases"]["baseline"],
        revision=32,
        frozen=False,
        segment="follow_up",
        members=[{"attempt_id": "private-id"}],
    )
    report["follow_up"]["metrics"]["reported_cost_usd"]["amount"] = "3.99"
    report["usage"]["reported_cost_usd"] = 4.14001
    path.write_text(json.dumps(report))

    default = json.loads(invoke("stats", "--json"))
    assert default["totals"]["reported_usd"] == 0.15001
    assert all(
        "magoo" not in a and "summary" not in (a["sessions"] or {}) for a in default["attempts"]
    )
    text = invoke("stats", "--by-task", "--offline")
    assert "baseline · $0.0000 · 1/1 priced · 0/1 timed" in text
    assert "Historical median · 4.1s across 4 reviews · $0.1200 across 3 priced reviews" in text
    assert "Discussion" not in text
    flag = "--refresh-magoo"
    invoke("stats", flag, code=2)
    invoke("stats", flag, "--by-task", "--offline", code=2)
    assert calls.read_text() == before

    args = ("stats", "--by-pr", flag)
    body = invoke(*args, "--json")
    assert "private-id" not in body and str(dev.root) not in body
    data = json.loads(body)
    assert data["reported_usd"] == "0.15001"
    (group,) = data["groups"]
    assert group["panel_usd"] == "0.15001" and group["panels"] == 1
    (line,) = [line for line in group["lines"] if line["panel"]]
    assert line["magoo"]["follow_up"]["metrics"]["reported_cost_usd"]["amount"] == "3.99"
    timing = line["magoo"]["phases"]["baseline"]["metrics"]["duration_seconds"]
    assert timing["amount"] is None and timing["reported"] == 0
    assert line["magoo"]["impact"]["dropped_claims"] == 2
    assert line["panel_priced"] == line["panel_calls"] == 5
    assert json.loads(calls.read_text()[len(before) :]) == [
        "report",
        "51",
        "--usage-summary",
        "--json",
    ]
    assert "Discussion at revision 32 (excluded) · $3.9900" in invoke(*args)
    assert dev.saved().attempts[-1].magoo == saved

    report["usage_summary_v1"]["revision"] += 1
    path.write_text(json.dumps(report))
    stale = invoke(*args)
    assert "refresh unavailable" in stale and "Discussion" not in stale
    report.pop("usage_summary_v1")
    path.write_text(json.dumps(report))
    before = calls.read_text()
    assert "refresh unavailable" in invoke(*args)
    assert len(calls.read_text()[len(before) :].splitlines()) == 1  # no writable fallback
    before = calls.read_text()
    with (dev.root / ".wade.yml").open("a") as file:
        file.write("\nexclude: {tasks: ['42']}\n")
    assert json.loads(invoke(*args, "--json"))["groups"] == []
    assert calls.read_text() == before
