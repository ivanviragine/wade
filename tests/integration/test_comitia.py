"""Comitia owns approval. WADE verifies a named panel on one exact plan bundle."""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from tests.integration import test_delivery
from tests.integration.delivery_project import git
from tests.integration.test_delivery import CONFIG, SUBMIT, Host, change_base, invoke
from tests.integration.test_planning import FEATURE, PLAN, file, planner, saved
from wade.services import approval, jobs
from wade.services.approval import confirm_action
from wade.services.delivery import comitia, planning, records, terminal
from wade.ui import prompts

host = test_delivery.host
OPTIONS = ("--discuss", "Bound retries", "--discuss", "Defer retries to a queue")


@pytest.fixture()
def panel(host: Host, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = host.root.parent / "panel fixture"
    home.mkdir()
    launcher = home / "comitia"
    fixture = Path(__file__).with_name("comitia_stub.py")
    command = shlex.join([sys.executable, "-I", str(fixture)])
    launcher.write_text("#!/bin/sh\nexec " + command + ' "$@"\n')
    launcher.chmod(0o755)
    monkeypatch.setenv("PANEL_FIXTURE", str(home))
    monkeypatch.setattr(comitia, "executable", lambda: str(launcher))
    change_base(
        host,
        ".wade.yml",
        CONFIG + "recipes:\n  defaults:\n"
        "    plan_review: {runner: comitia, profile: migration, max_rounds: 2}\n",
    )
    return home


def test_exact_bundle_and_read_only_preview(host: Host, panel: Path) -> None:
    a = file(host, PLAN, "PLAN-retry.md")
    b = file(host, PLAN + "\n## Depends On\n- PLAN-retry.md\n", "PLAN-deploy.md")
    args = ("plan", "Limit retries", "--from", a, "--from", b)
    assert "comitia · migration" in invoke(*args, "--preview")
    assert not (panel / "calls").exists() and not records.plans(host.root / ".git")
    assert "Plan reviewed" in invoke(*args)
    plan = saved(host)
    (attempt,) = plan.attempts
    assert plan.phase == "ready" and not host.review.called
    assert attempt.comitia and attempt.comitia.recipe == "migration"
    assert attempt.comitia.run_id == 82 and attempt.comitia.prior is None
    assert attempt.comitia.sessions and attempt.comitia.sessions.reported_cost_usd is None
    report = json.loads(invoke("stats", "--offline", "--json"))
    assert report["totals"]["reported_usd"] is None and report["totals"]["missing_cost"] == 1
    assert report["attempts"][0]["actor"].startswith("comitia/migration")
    assert report["attempts"][0]["sessions"]["count"] == 2
    content = (panel / "82.input").read_text()
    for expected in ("Limit retries", "PLAN-retry.md", "PLAN-deploy.md", "One retry per call"):
        assert expected in content
    assert [line.split()[0] for line in (panel / "calls").read_text().splitlines()] == [
        "check",
        "run",
        "runs",
        "report",
    ]
    assert "Timeout · one — Too short" in invoke("plan", "--resume", plan.id, "--preview")
    assert not host.mutations


@pytest.mark.parametrize(
    "result",
    ["wrong profile", "wrong run", "wrong path", "wrong prior"],
)
def test_incomplete_or_unrelated_reports_do_not_pass(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch, result: str
) -> None:
    monkeypatch.setenv("PANEL_RESULT", result)
    out = invoke("plan", "--issue", "42", "--from", file(host), "--publish", code=1)
    plan = saved(host)
    assert "Comitia" in out and "preserved" in out
    assert plan.phase == "submitted" and plan.bundle and not plan.accepted
    assert len(plan.attempts) == 1 and plan.attempts[0].outcome == "failed"
    assert not host.review.called and not host.mutations and not plan.publication


@pytest.mark.parametrize("result", ["declined", "bad hash", "refused"])
def test_preview_refusal_or_decline_is_not_a_paid_attempt(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch, result: str
) -> None:
    monkeypatch.setenv("PANEL_RESULT", result)
    out = invoke("plan", "--issue", "42", "--from", file(host), code=1)
    assert "Comitia" in out
    if result == "refused":
        assert "Reviewer unavailable" in out
    plan = saved(host)
    assert not plan.accepted and not list(panel.glob("*.report"))
    assert not plan.attempts or plan.attempts[0].outcome == "cancelled"
    monkeypatch.delenv("PANEL_RESULT")
    assert "Plan reviewed" in invoke("plan", "--resume", plan.id)
    assert saved(host).attempts[-1].round == 1
    assert not host.review.called


def test_inline_disagreement_and_prior_are_separate_full_plan_rounds(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = file(host)
    planner(host, monkeypatch, f'{SUBMIT} --plan - < "{first}"')
    monkeypatch.setenv("PANEL_RESULT", "blocking")
    out = invoke(*FEATURE)
    assert "Need a rollback" in out and "Too short" in out
    assert not (host.root.parent / "writing.log").exists() and not host.mutations
    assert not saved(host).accepted
    file(host, PLAN + "\n## Rollback\nRevert the cap.\n")
    monkeypatch.setenv("PANEL_RESULT", "fixed")
    assert "Ready for review" in invoke("resume", "42")
    assert "Need a rollback" in (host.root.parent / "planning.log").read_text()
    assert "Too short" in (host.root.parent / "planning.log").read_text()
    assert "Revert the cap" in (panel / "83.input").read_text()
    assert "--prior 82" in (panel / "calls").read_text()
    first_review, second = [a for a in host.saved().attempts if a.stage == "plan_review"]
    assert first_review.comitia and first_review.comitia.run_id == 82
    assert second.comitia and second.comitia.prior == 82 and second.comitia.run_id == 83
    assert second.round == 2 and not second.focused
    host.review.assert_called_once()


@pytest.mark.parametrize("version", ["partial empty", "v2 partial", "failure"])
def test_continue_partial_without_reusable_credit(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    monkeypatch.setenv("PANEL_RESULT", version)
    out = invoke("plan", "--issue", "42", "--from", file(host))
    assert "incomplete review" in out and "Plan reviewed." not in out
    plan = saved(host)
    if version == "failure":
        assert "unavailable" in str(plan.attempts[-1].incomplete)
    assert plan.attempts[-1].continued and plan.attempts[-1].outcome == "failed"
    assert not next(iter(plan.accepted.values())).reviewed
    assert len(list(panel.glob("*.report"))) == 1


def test_answering_a_partial_review_reuses_the_same_panel(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PANEL_RESULT", "partial empty")
    monkeypatch.setattr(approval, "confirm_action", confirm_action)
    monkeypatch.setattr(approval, "can_confirm", lambda: False)
    args = ("plan", "--issue", "42", "--from", file(host))
    launch = invoke(*args, code=1)
    monkeypatch.setenv("WADE_DECISION", launch.split("WADE_DECISION=")[1].split()[0])
    partial = invoke(*args, code=1)
    assert "Continue this plan" in partial
    monkeypatch.setenv("WADE_DECISION", partial.split("WADE_DECISION=")[1].split()[0])
    invoke("plan", "--resume", saved(host).id)
    assert saved(host).attempts[-1].continued
    assert len(list(panel.glob("*.report"))) == 1


def test_required_partial_review_retries_before_writing(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = (host.root / ".wade.yml").read_text()
    change_base(
        host,
        ".wade.yml",
        config.replace("project:\n", "project:\n  required_reviews: [plan_review]\n"),
    )
    monkeypatch.setenv("PANEL_RESULT", "partial empty")
    planner(host, monkeypatch, f'{SUBMIT} --plan - < "{file(host)}"')
    assert "Resume to retry" in invoke(*FEATURE)
    assert not (host.root.parent / "writing.log").exists()
    monkeypatch.delenv("PANEL_RESULT")
    assert "published" in invoke("resume", "42")
    assert len(list(panel.glob("*.report"))) == 2


def test_saved_partial_can_finish_a_required_review_before_publication(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = (host.root / ".wade.yml").read_text()
    change_base(
        host,
        ".wade.yml",
        config.replace("project:\n", "project:\n  required_reviews: [plan_review]\n"),
    )
    with monkeypatch.context() as earlier:
        earlier.setenv("PANEL_RESULT", "partial empty")
        earlier.setattr(planning, "_requires_review", lambda plan: False)
        invoke("plan", "--issue", "42", "--from", file(host))
    plan = saved(host)
    assert plan.phase == "ready" and not plan.accepted["PLAN.md"].reviewed
    assert "Resume to retry" in invoke("plan", "--resume", plan.id, "--publish", code=1)
    assert not host.mutations and len(list(panel.glob("*.report"))) == 1
    invoke("plan", "--resume", plan.id)
    assert saved(host).accepted["PLAN.md"].reviewed
    assert len(list(panel.glob("*.report"))) == 2


def test_reuse_of_accepted_plan_skips_comitia_entirely(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    invoke("plan", "--issue", "42", "--from", file(host))
    prior = (panel / "calls").read_bytes()
    planner(host, monkeypatch, "exit 22")
    executable = Mock(side_effect=AssertionError("Comitia should not be called"))
    monkeypatch.setattr(comitia, "executable", executable)
    assert "Ready for review" in invoke(*FEATURE)
    assert (panel / "calls").read_bytes() == prior and not executable.called


def test_design_discussion_survives_pause_and_never_counts_as_plan_review(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    submit = file(host)
    planner(host, monkeypatch, f'{SUBMIT} --plan - < "{submit}"')
    choose = Mock(side_effect=[0, 2])
    monkeypatch.setattr(prompts, "select", choose)
    args = ("plan", "--issue", "42", *OPTIONS)
    assert "decision-debate" in invoke(*args, "--preview")
    assert not (panel / "calls").exists()
    assert "No approach" in invoke(*args, code=1)
    pending = saved(host)
    assert pending.phase == "planning" and not pending.approach and not pending.accepted
    assert not (host.root.parent / "planning.log").exists()
    assert pending.attempts[0].assessment is None
    text = (panel / "82.input").read_text()
    assert all(option in text for option in OPTIONS[1::2])
    assert "Plan reviewed" in invoke("plan", "--resume", pending.id)
    plan = saved(host)
    assert plan.approach == OPTIONS[3]
    assert OPTIONS[3] in (host.root.parent / "planning.log").read_text()
    assert OPTIONS[3] in (panel / "83.input").read_text()
    assert [(a.stage, a.round) for a in plan.attempts] == [
        ("discussion", 0),
        ("planner", 0),
        ("plan_review", 1),
    ]
    assert not host.mutations and not host.review.called
    assert json.loads(invoke("implement", "42", "--preview", "--json"))["plan"]


def test_invalid_options_make_no_checkout(host: Host, panel: Path) -> None:
    before = git(host.root, "worktree", "list", "--porcelain")
    for options in (
        ("--discuss", "Only one"),
        ("--discuss", "A", "--discuss", "A"),
        (*OPTIONS, "--from", file(host)),
    ):
        assert "two distinct" in invoke("plan", "--issue", "42", *options, code=1)
    assert git(host.root, "worktree", "list", "--porcelain") == before
    assert not (panel / "calls").exists() and not host.prompt.called


@pytest.mark.parametrize("failed", ["", "blocking"])
def test_lost_report_is_read_back_without_an_extra_round(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch, failed: str
) -> None:
    if failed:
        monkeypatch.setenv("PANEL_RESULT", failed)
        invoke("plan", "--issue", "42", "--from", file(host))
        start = (
            "plan",
            "--resume",
            saved(host).id,
            "--from",
            file(host, PLAN + "\nRevert if needed.\n"),
        )
    else:
        start = ("plan", "--issue", "42", "--from", file(host))
    monkeypatch.setenv("PANEL_RESULT", "interrupted read")
    assert "preserved" in invoke(*start, code=1)
    job = saved(host)
    assert not job.accepted
    attempts = len(job.attempts)
    before = host.prompt.call_count
    monkeypatch.delenv("PANEL_RESULT")
    result = invoke("plan", "--resume", job.id)
    if failed:
        assert "Need a rollback" in result and not saved(host).accepted
    else:
        assert "Plan reviewed." in result
    assert len(list(panel.glob("*.report"))) == attempts
    assert len(saved(host).attempts) == attempts and host.prompt.call_count == before
    assert saved(host).attempts[-1].outcome == "succeeded"


@pytest.mark.parametrize("path", ["continue", "drop"])
def test_keep_open_findings_from_an_incomplete_review(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    monkeypatch.setenv("PANEL_RESULT", "partial")
    assert "Need a rollback" in invoke("plan", "--issue", "42", "--from", file(host))
    first = saved(host)
    assert not first.accepted and first.attempts[-1].comitia
    assert first.attempts[-1].comitia.findings[0].id == "F1"
    monkeypatch.setenv("PANEL_RESULT", "fixed" if path == "continue" else "")
    args = ("plan", "--resume", first.id, "--from", file(host, PLAN + "\nRestore the cap.\n"))
    if path == "continue":
        assert "Plan reviewed" in invoke(*args)
    else:
        assert "account for each finding" in invoke(*args, code=1)
    assert "--prior 82" in (panel / "calls").read_text()
    job = saved(host)
    assert job.attempts[-1].round == 1
    assert bool(job.accepted) == (path == "continue")


def test_external_profile_supplies_its_own_review_method(host: Host, panel: Path) -> None:
    config = (
        (host.root / ".wade.yml")
        .read_text()
        .replace("methods: {writer:", "methods: {plan_review: 'project:optional-review', writer:")
    )
    change_base(host, ".wade.yml", config)
    assert "Plan reviewed" in invoke("plan", "--issue", "42", "--from", file(host))
    assert "plan_review" not in saved(host).methods


def test_controller_restart_finds_the_finished_native_run(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PANEL_RESULT", "interrupted read")
    invoke("plan", "--issue", "42", "--from", file(host), code=1)
    job = saved(host)
    (attempt,) = job.attempts
    assert attempt.comitia
    # State on disk while Comitia owns the terminal, before our process gets its exit.
    attempt.comitia.run_id = None
    attempt.comitia.status = None
    attempt.outcome = "running"
    attempt.finished = None
    records.save(job)
    monkeypatch.delenv("PANEL_RESULT")
    assert "Plan reviewed." in invoke("plan", "--resume", job.id)
    (restored,) = saved(host).attempts
    assert restored.outcome == "succeeded" and restored.finished
    assert len(list(panel.glob("*.report"))) == 1


def test_permanent_report_loss_allows_a_confirmed_replacement(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PANEL_RESULT", "gone")
    invoke("plan", "--issue", "42", "--from", file(host), code=1)
    resume = ("plan", "--resume", saved(host).id)
    host.prompt.return_value = False
    invoke(*resume, code=1)
    assert "unverified" in host.prompt.call_args.args[0]
    assert len(list(panel.glob("*.report"))) == 1 and not saved(host).accepted
    host.prompt.return_value = True
    assert "Plan reviewed." in invoke(*resume)
    a, b = saved(host).attempts
    assert a.outcome == "failed" and b.round == 1 and b.outcome == "succeeded"


def test_unreported_usage_is_not_a_review_failure(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PANEL_RESULT", "sparse")
    assert "Plan reviewed" in invoke("plan", "--issue", "42", "--from", file(host))
    report = saved(host).attempts[-1].comitia
    assert report and report.sessions is None


def test_an_incomplete_followup_cannot_erase_a_previous_blocker(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PANEL_RESULT", "blocking")
    assert "Need a rollback" in invoke("plan", "--issue", "42", "--from", file(host))
    resume = ("plan", "--resume", saved(host).id)
    monkeypatch.setenv("PANEL_RESULT", "dropped")
    assert "Need a rollback" in invoke(*resume, "--from", file(host, PLAN + "\nClarification.\n"))
    assert not saved(host).accepted
    monkeypatch.delenv("PANEL_RESULT")
    result = invoke(*resume, "--from", file(host, PLAN + "\nUpdate.\n"), code=1)
    assert "account for each finding" in result and not saved(host).accepted
    assert saved(host).attempts[-1].round == 2
    assert "--prior 83" not in (panel / "calls").read_text()


def test_followup_retains_new_findings_without_using_a_carried_native_prior(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PANEL_RESULT", "blocking")
    invoke("plan", "--issue", "42", "--from", file(host))
    resume = ("plan", "--resume", saved(host).id, "--from")
    monkeypatch.setenv("PANEL_RESULT", "second")
    out = invoke(*resume, file(host, PLAN + "\nSecond attempt.\n"))
    assert "Need a backup" in out and "Need a rollback" in out
    monkeypatch.setenv("PANEL_RESULT", "fixed")
    out = invoke(*resume, file(host, PLAN + "\nFix F1.\n"), code=1)
    assert "account for each finding" in out and not saved(host).accepted
    assert "Need a backup" in (panel / "84.input").read_text()
    assert "--prior 83" not in (panel / "calls").read_text()


def test_delivery_shows_the_recovered_attempt_once(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = file(host)
    planner(host, monkeypatch, f'{SUBMIT} --plan - < "{source}"')
    monkeypatch.setenv("PANEL_RESULT", "interrupted read")
    assert "Comitia report failed" in invoke(*FEATURE)
    original = host.saved()
    assert not host.mutations and not original.preview.plan
    (before,) = [a for a in original.attempts if a.stage == "plan_review"]
    assert before.outcome == "failed" and before.comitia and before.comitia.run_id == 82
    monkeypatch.delenv("PANEL_RESULT")
    assert "Ready for review" in invoke("resume", "42")
    (plan_review,) = [a for a in saved(host).attempts if a.stage == "plan_review"]
    (delivered,) = [a for a in host.saved().attempts if a.stage == "plan_review"]
    assert before.id == delivered.id == plan_review.id
    assert plan_review.outcome == "succeeded"
    assert delivered == plan_review
    assert len(list(panel.glob("*.report"))) == 1


def test_interrupt_while_waiting_for_native_run_reattaches(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = comitia.subprocess

    def interrupt(
        args: list[str], *, cwd: Path, capture_output: bool = False, timeout: int | None = None
    ) -> object:
        result = process.run(args, cwd=cwd, capture_output=capture_output, timeout=timeout)
        if args[1] == "run":
            assert result.returncode == 0
            raise KeyboardInterrupt
        return result

    with monkeypatch.context() as patch:
        patch.setattr(comitia, "subprocess", Mock(run=interrupt))
        invoke("plan", "--issue", "42", "--from", file(host), code=130)
    job = saved(host)
    assert not job.accepted
    assert "Plan reviewed." in invoke("plan", "--resume", job.id)
    assert len(list(panel.glob("*.report"))) == 1
    (review,) = saved(host).attempts
    assert review.outcome == "succeeded" and review.comitia and review.comitia.run_id == 82


def test_stopping_the_browser_action_spends_no_round(
    host: Host, panel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(jobs, "current", Mock())
        patch.setattr(terminal, "converse", Mock(side_effect=jobs.Stopped))
        invoke("plan", "--issue", "42", "--from", file(host), code=130)
    plan = saved(host)
    assert [a.outcome for a in plan.attempts] == ["cancelled"]
    assert "Plan reviewed." in invoke("plan", "--resume", plan.id)
    first, second = saved(host).attempts
    assert (first.outcome, second.outcome) == ("cancelled", "succeeded")
    assert first.round == second.round == 1
