"""Two independent CLI proposals, one human selection and one delivery."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest
from crossby import api
from crossby.models.ai import AIToolID

from tests.integration import (
    test_delivery,
    test_delivery_status,
    test_feedback,
    test_pr_coordination,
    test_specialists,
    test_stats,
)
from tests.integration.delivery_project import PASS, PR, fake_writer, git
from tests.integration.test_delivery import SUBMIT, Host, invoke, response
from wade.git import candidate
from wade.providers import delivery as github
from wade.services import approval, cockpit, standing
from wade.services.delivery import alternatives, records, steps
from wade.ui import prompts

host = test_delivery.host
site = test_pr_coordination.site
SETTINGS = """checks:
  code: [sh check.sh]
recipes:
  definitions:
    compare:
      planning: direct
      alternatives: [codex, claude]
      implementation_review: {runner: wade, tool: claude}
"""
START = ("implement", "42", "--recipe", "compare")


def build(req: api.AskRequest) -> api.AskResult:
    first = req.backend.tool == AIToolID.CODEX
    proposal = test_specialists.proposal(
        "limit",
        "2\n",
        "1\n" if first else "3\n",
        summary="Use one retry." if first else "Allow three retries.",
    )
    return proposal.model_copy(update={"provenance": api.CliProvenance(tool=req.backend.tool)})


def setup(host: Host, monkeypatch: pytest.MonkeyPatch, settings: str = SETTINGS) -> Mock:
    test_specialists.setup(host, monkeypatch, settings)
    pick = Mock(return_value=1)
    monkeypatch.setattr(prompts, "select", pick)

    def ask(req: api.AskRequest, *, cancel: threading.Event | None = None) -> api.AskResult:
        return build(req) if cancel else response(PASS)

    host.review.side_effect = ask
    return pick


def test_parallel_proposals_share_one_start_and_only_b_is_published(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    pick = setup(host, monkeypatch)
    barrier = threading.Barrier(2, timeout=8)
    starts: dict[Path, str] = {}
    reviews = []

    def ask(req: api.AskRequest, *, cancel: threading.Event | None = None) -> api.AskResult:
        if cancel is None:
            reviews.append(req)
            return response(PASS)
        root = req.workspace.path
        assert (root / "limit").read_text() == "2\n"
        assert "Keep one retry per call" in req.prompt and "Use precise tests" in req.prompt
        assert "# Implementation cleanup" in req.prompt and "read-only" in req.prompt
        assert req.response_schema and api.RestrictionChannel.SHELL_WRITES in req.require_blocked
        starts[root] = git(root, "rev-parse", "HEAD")
        barrier.wait()
        return build(req)

    def select(question: str, names: list[str]) -> int:
        run = host.saved()
        assert run.comparison and not run.comparison.selected
        assert len(names) == 4 and "Use B" in names[2]
        assert not host.pull and not reviews and not run.checks
        assert git(run.checkout, "rev-parse", "HEAD") == run.start
        assert not candidate.branch_tip(host.root, run.branch)
        return 2

    pick.side_effect = select
    host.review.side_effect = ask
    preview = invoke(*START, "--preview")
    assert "A · codex" in preview and "B · claude" in preview and "Two parallel calls" in preview
    assert not host.review.called and not records.history(host.root / ".git")
    output = invoke(*START)
    assert "Ready for review" in output, output
    assert "Use one retry." in output and "Allow three retries." in output
    assert "-1" in output and "+3" in output
    run = host.saved()
    assert run.comparison and run.comparison.selected == "B"
    first, second = run.comparison.options
    assert starts == {first.checkout: run.start, second.checkout: run.start}
    assert first.head and second.head and run.head == candidate.branch_tip(host.root, run.branch)
    assert run.head not in (first.head, second.head)
    assert git(run.checkout, "rev-parse", "HEAD^{tree}") == git(
        second.checkout, "rev-parse", "HEAD^{tree}"
    )
    assert run.pr == PR and host.mutations == ["createPullRequest"]
    assert (first.checkout / "limit").read_text() == "1\n"
    assert (run.checkout / "limit").read_text() == "3\n"
    assert (host.root / "limit").read_text() == "2\n"
    for choice in (first, second):
        assert git(choice.checkout, "branch", "--show-current") == choice.branch
        assert not candidate.branch_tip(host.root, choice.branch)
        assert git(choice.checkout, "rev-parse", "HEAD^") == run.start
    assert [a.stage for a in run.attempts] == [
        "alternative",
        "alternative",
        "implementation_review",
    ]
    assert len({a.id for a in run.attempts}) == 3 and all(a.finished for a in run.attempts)
    assert all(c.passed for c in run.checks) and run.checks
    assert len(reviews) == 1 and reviews[0].workspace.path == run.checkout
    assert (host.root.parent / "setup.log").read_text() == "once\n"
    assert pick.call_count == 1 and host.prompt.call_count == 1


@pytest.mark.parametrize("test_first", [False, True])
def test_only_the_selected_changes_run_commit_hooks_in_the_prepared_checkout(
    site: test_pr_coordination.GitHub, monkeypatch: pytest.MonkeyPatch, test_first: bool
) -> None:
    host = site.host
    settings = SETTINGS
    if test_first:
        settings = settings.replace("      planning:", "      test_writer: codex\n      planning:")
    setup(host, monkeypatch, settings)

    def ask(req: api.AskRequest, *, cancel: threading.Event | None = None) -> api.AskResult:
        if cancel:
            return build(req)
        if req.backend.tool == AIToolID.CODEX:
            return test_specialists.regression()
        return response(PASS)

    host.review.side_effect = ask
    (host.root / ".git/info/exclude").write_text(".cache/\n")
    hook = host.root / ".git/hooks/pre-commit"
    hook.write_text(
        "#!/bin/sh\n"
        "pwd >> ../hook-log\n"
        "mkdir -p .cache && echo lint > .cache/last\n"
        "case $(git branch --show-current) in wade-alt/*) exit 1 ;; esac\n"
        "if test -f tests/retry.sh; then sh tests/retry.sh; fi\n"
    )
    hook.chmod(0o755)
    fake_writer(host.root, monkeypatch, "exit 1\n")
    out = invoke(*START)
    assert "Ready for review" in out, out
    run = host.saved()
    assert run.comparison and run.comparison.selected == "A"
    assert (host.root.parent / "hook-log").read_text().splitlines() == [str(run.checkout)]
    assert all(not (c.checkout / ".cache").exists() for c in run.comparison.options)
    assert "Removed the approved comparison" in invoke(*test_pr_coordination.MERGE, "--cleanup")


def test_park_and_choose_without_relaunch(host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    pick = setup(host, monkeypatch)
    pick.return_value = 0
    result = invoke(*START)
    assert "Alternatives saved" in result and "wade resume 42" in result, result
    saved = json.loads(invoke("resume", "42", "--json"))
    assert saved["phase"] == "parked"
    assert all(o["head"] for o in saved["comparison"]["options"])
    assert host.review.call_count == 2 and not host.mutations
    pick.return_value = 1
    assert "Ready for review" in invoke("resume", "42")
    current = host.saved()
    assert current.comparison and current.comparison.selected == "A"
    chosen = saved["comparison"]["options"][0]["head"]
    assert git(current.checkout, "diff", chosen, "HEAD") == ""
    assert host.review.call_count == 3 and pick.call_count == 2
    report = test_stats.stats("--offline")
    assert report.samples[0].selected_alternative == current.comparison.options[0].attempt_id
    assert len(report.attempts) == 3
    assert any(r.dimension == "pair" and r.name.startswith("codex") for r in report.comparisons)


def test_no_automatic_pick_after_refusal_or_failure(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    pick = setup(host, monkeypatch)

    def ask(req: api.AskRequest, *, cancel: threading.Event | None = None) -> api.AskResult:
        if req.backend.tool == AIToolID.CODEX:
            return build(req).model_copy(update={"status": api.AskStatus.TIMED_OUT})
        return build(req) if cancel else response(PASS)

    host.review.side_effect = ask
    pick.return_value = 0
    assert "No completed" not in invoke(*START)
    run = host.saved()
    assert run.comparison and run.comparison.options[0].problem
    assert run.attempts[0].outcome == "timed_out" and run.attempts[1].outcome == "succeeded"
    assert "Use B" in pick.call_args.args[1][1]
    assert not host.pull
    monkeypatch.setattr(approval, "can_confirm", lambda: False)
    pending = invoke("resume", "42")
    assert "Use B" in pending and "WADE_DECISION=" in pending
    assert not host.pull and pick.call_count == 1 and host.review.call_count == 2
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    pick.return_value = 1
    assert "Ready for review" in invoke("resume", "42")
    assert host.review.call_count == 3


@pytest.mark.parametrize("target", ["chosen", "delivery"])
def test_edit_during_selection_stays_local(
    host: Host, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    pick = setup(host, monkeypatch)

    def select(*_: object) -> int:
        run = host.saved()
        assert run.comparison
        where = run.checkout if target == "delivery" else run.comparison.options[0].checkout
        (where / "extra").write_text("manual")
        return 1

    pick.side_effect = select
    result = invoke(*START)
    assert "Review the edits" in result and not host.mutations, result
    run = host.saved()
    assert run.comparison and not run.comparison.selected
    where = run.checkout if target == "delivery" else run.comparison.options[0].checkout
    assert (where / "extra").read_text() == "manual"
    assert not candidate.branch_tip(host.root, run.branch)


def test_chosen_implementation_still_needs_checks_and_normal_repair(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    pick = setup(
        host,
        monkeypatch,
        SETTINGS.replace("      planning:", "      test_writer: codex\n      planning:"),
    )
    pick.return_value = 2

    def ask(req: api.AskRequest, *, cancel: threading.Event | None = None) -> api.AskResult:
        if cancel:
            assert (req.workspace.path / "tests/retry.sh").is_file()
            return build(req)
        return (
            test_specialists.regression() if req.backend.tool == AIToolID.CODEX else response(PASS)
        )

    host.review.side_effect = ask
    fake_writer(
        host.root,
        monkeypatch,
        f"""
test "$(cat limit)" = 3
test -f tests/retry.sh
echo 1 > limit
{SUBMIT} > ../submitted
""",
    )
    result = invoke(*START)
    assert "Ready for review" in result, result
    run = host.saved()
    assert run.repairs == 1 and run.test_first and run.test_first.observed
    before = [(s.label, s.state) for s in steps.build(run)][:4]
    assert before == [
        ("Test first", "done"),
        ("Compare", "done"),
        ("Write", "done"),
        ("Checks", "done"),
    ]
    assert [a.stage for a in run.attempts] == [
        "test_writer",
        "alternative",
        "alternative",
        "writer",
        "implementation_review",
    ]
    assert run.comparison and run.comparison.options[1].head
    assert git(run.checkout, "diff", run.comparison.options[1].head, "HEAD^") == ""
    assert (run.checkout / "limit").read_text() == "1\n"
    assert host.mutations == ["createPullRequest"] and pick.call_count == 1


def test_comparison_cleanup_skips_a_different_pr_with_the_same_number(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)
    assert "Ready for review" in invoke(*START)
    run = host.saved()
    assert run.publication.confirmed and len(alternatives.retained(run)) == 2
    replacement = run.model_copy(deep=True)
    replacement.comparison = None
    replacement.publication.confirmed = run.publication.confirmed.model_copy(
        update={"node_id": "replacement"}
    )
    assert not alternatives.retained(replacement)


def test_today_shows_a_leftover_comparison_from_one_history_read(
    site: test_pr_coordination.GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = site.host
    setup(host, monkeypatch)
    test_delivery_status.register(monkeypatch)
    test_delivery_status.github_view(host, monkeypatch)
    assert "Ready for review" in invoke(*START)
    host.prompt.side_effect = [True, True, False]  # Keep only the comparison.
    assert "Kept the comparison branches" in invoke(*test_pr_coordination.MERGE, "--cleanup")
    (card,) = [c for c in cockpit.overview("client", offline=False, quota=None).cards if c.steps]
    assert card.steps[-1].label == "Clean up" and card.steps[-1].state == "waiting"

    saved = records.history(host.saved().common)
    monkeypatch.setattr(records, "history", Mock(side_effect=AssertionError("Read again")))
    assert standing.track(card.work, lambda _: saved) == card.steps
    # Someone moved it by hand. The other work on Today must still show.
    (run,) = saved
    assert run.comparison
    run.comparison.options[0].branch = "elsewhere"
    assert standing.track(card.work, lambda _: saved) == card.steps


def test_retained_branches_require_separate_merge_cleanup_approval(
    site: test_pr_coordination.GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = site.host
    setup(host, monkeypatch)
    assert "Ready for review" in invoke(*START)
    run = host.saved()
    assert run.comparison
    a, b = run.comparison.options
    assert "Merged" in invoke(*test_pr_coordination.MERGE)
    assert a.checkout.exists() and b.checkout.exists()
    command = (*test_pr_coordination.MERGE, "--cleanup")
    host.prompt.side_effect = [True, False]
    assert "Kept the comparison branches" in invoke(*command)
    assert a.checkout.exists() and b.checkout.exists() and not run.checkout.exists()
    assert b.head and b.head in host.prompt.call_args.args[0]

    def edit(prompt: str, continuation: str, *_: str) -> bool:
        assert "comparison" in prompt and "--cleanup" in continuation
        (a.checkout / "personal.txt").write_text("mine")
        return True

    host.prompt.side_effect = edit
    assert "cleanup stopped" in invoke(*command)
    assert (a.checkout / "personal.txt").read_text() == "mine"
    assert b.checkout.exists()
    (a.checkout / "personal.txt").unlink()
    host.prompt.side_effect = None
    out = invoke(*command)
    assert "Removed the approved comparison" in out, out
    assert not a.checkout.exists() and not b.checkout.exists()
    assert not git(run.root, "branch", "--list", "wade-alt/*")
    assert candidate.branch_tip(run.root, "integration") == run.head


def test_both_failed_proposals_leave_the_interactive_writer_available(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    pick = setup(host, monkeypatch)

    def invalid(req: api.AskRequest, *, cancel: threading.Event | None = None) -> api.AskResult:
        if cancel:
            return test_specialists.proposal(
                ".git/hooks/pre-commit", "", "change", summary="unsafe"
            ).model_copy(update={"provenance": api.CliProvenance(tool=req.backend.tool)})
        return response(PASS)

    host.review.side_effect = invalid
    fake_writer(host.root, monkeypatch, f"echo 1 > limit\n{SUBMIT} > ../manual\n")
    out = invoke(*START)
    assert "Ready for review" in out, out
    run = host.saved()
    assert run.comparison and run.comparison.selected == "writer"
    assert all(c.problem and not c.head for c in run.comparison.options)
    assert all(a.outcome == "succeeded" for a in run.attempts if a.stage == "alternative")
    report = test_stats.stats("--offline")
    assert report.totals.failed_attempts == 2
    assert sum(a.outcome == "proposal_failed" for a in report.attempts) == 2
    assert not (run.common / "hooks/pre-commit").exists()
    assert "Continue with" in pick.call_args.args[1][1]
    assert [a.stage for a in run.attempts].count("writer") == 1


def test_incompatible_second_participant_refuses_before_launch(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)

    def unavailable(req: api.AskRequest) -> Mock:
        missing = (
            req.backend.tool == AIToolID.CLAUDE
            and req.response_schema
            and req.response_schema.get("title") == "Proposal"
        )
        return Mock(
            unmet=("writes",) if missing else (),
            provenance=api.CliProvenance(tool=req.backend.tool),
        )

    monkeypatch.setattr(api, "preflight", unavailable)
    assert "Cannot verify read-only" in invoke(*START, code=1)
    assert not host.review.called and not host.prompt.called
    assert not records.history(host.root / ".git")
    assert not git(host.root, "branch", "--list", "wade*")


def test_adopt_compares_no_new_implementations(host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    pick = setup(host, monkeypatch)
    git(host.root, "restore", "--", ".agents/skills/implement-test/SKILL.md")
    git(host.root, "switch", "-c", "manual")
    (host.root / "limit").write_text("4\n")
    args = ("adopt", "42", "--recipe", "compare")
    preview = json.loads(invoke(*args, "--json"))
    assert not preview["task"]["recipe"].get("alternatives")
    assert "Ready for review" in invoke(*args)
    saved = host.saved()
    assert saved.comparison is None and not saved.preview.recipe.alternatives
    assert (saved.checkout / "limit").read_text() == "4\n"
    assert [a.stage for a in saved.attempts] == ["implementation_review"]
    pick.assert_not_called()


def test_feedback_uses_chosen_work_without_launching_a_second_pair(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    pick = setup(host, monkeypatch)
    assert "Ready for review" in invoke(*START)
    saved = host.saved()
    reviews = test_feedback.Conversations(host)
    monkeypatch.setattr(github, "run", reviews.request)
    fake_writer(host.root, monkeypatch, f"{SUBMIT} --dispute '1=covered by tests' > ../answer\n")
    assert "disputed" in invoke(*test_feedback.ARGS)
    current = host.saved()
    assert current.head == saved.head and current.id != saved.id
    assert (
        current.feedback and current.comparison is None and not current.preview.recipe.alternatives
    )
    assert (current.checkout / "limit").read_text() == "1\n"
    assert all(a.stage != "alternative" for a in current.attempts)
    assert pick.call_count == 1


@pytest.mark.parametrize("change", ["scope", "edits"])
def test_resume_with_changed_inputs_offers_the_current_work(
    host: Host, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    pick = setup(host, monkeypatch)
    pick.return_value = 0
    assert "Alternatives saved" in invoke(*START)
    saved = host.saved()
    if change == "scope":
        tasks = host.root / "ISSUES.md"
        tasks.write_text(tasks.read_text().replace("one retry", "four retries"))
    else:
        (saved.checkout / "notes").write_text("keep this")
    fake_writer(host.root, monkeypatch, f"echo 4 > limit\n{SUBMIT} > ../answer\n")
    pick.return_value = 1
    output = invoke("resume", "42")
    assert pick.call_args.args[1][1].startswith("Continue with")
    assert "Ready for review" in output, output
    run = host.saved()
    assert run.comparison and run.comparison.selected == "writer"
    assert (run.checkout / "limit").read_text() == "4\n"
    assert sum(a.stage == "alternative" for a in run.attempts) == 2
    if change == "edits":
        assert (run.checkout / "notes").read_text() == "keep this"


def test_preflight_in_second_checkout_can_be_retried_before_spending(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(host, monkeypatch)
    preflight = api.preflight

    def unavailable(req: api.AskRequest) -> api.PreflightReport:
        if req.workspace.path.name.endswith("-b"):
            raise ValueError("second checkout temporarily unavailable")
        return preflight(req)

    with monkeypatch.context() as context:
        context.setattr(api, "preflight", unavailable)
        assert "second checkout temporarily unavailable" in invoke(*START)
    paused = host.saved()
    assert paused.comparison and not paused.attempts and not host.review.called
    assert all(not c.attempt_id for c in paused.comparison.options)
    assert "Ready for review" in invoke("resume", "42")
    run = host.saved()
    assert run.comparison and run.comparison.selected == "A"
    assert run.id == paused.id and [a.stage for a in run.attempts] == [
        "alternative",
        "alternative",
        "implementation_review",
    ]
