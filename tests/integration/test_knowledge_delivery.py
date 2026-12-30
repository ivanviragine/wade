"""Observation, explicit owner acceptance and independent evidence in a real checkout."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.integration import test_delivery
from tests.integration.delivery_project import fake_writer, git
from tests.integration.test_delivery import CONFIG, Host, change_base, invoke, response, submitted
from tests.integration.test_planning import CLEAN, PLAN
from wade.cli.main import app
from wade.git import candidate
from wade.models.knowledge import ProposalAcceptanceEvent, UtilityEvent
from wade.models.plan_bundle import BUNDLE_MARKER
from wade.models.run import Run
from wade.services import approval, knowledge_proposals
from wade.services.approval import confirm_action
from wade.services.delivery import flow, records, writer
from wade.utils.filelock import file_lock
from wade.utils.knowledge_events import body_digest
from wade.utils.knowledge_file import parse_entries

host = test_delivery.host

ENTRY = "a1b2c3d4"
TEXT = f"# Knowledge\n\n---\n\n## {ENTRY} | 2026-03-24 | plan\n\nLimit retries.\n\n---\n"
RATINGS = "NOTES.ratings.jsonl"


@pytest.fixture
def project(host: Host) -> Host:
    change_base(host, ".wade.yml", CONFIG + "knowledge: {enabled: true, path: NOTES.md}\n")
    change_base(host, "NOTES.md", TEXT)
    return host


def check_index(run: Run) -> None:
    git(run.checkout, "add", "--", RATINGS)
    tree = git(run.checkout, "write-tree")
    knowledge_proposals.check_new_receipts(records.load(run.common, run.id), tree)


def park(run: Run) -> None:
    run.phase = "parked"
    run.controller = None
    records.save(run)


def observe(run: Run, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.chdir(run.checkout)
    return invoke("knowledge", "feedback", ENTRY, "useful", "--note", "Caps retries").strip()


def test_worker_cannot_discard_a_pending_proposal(
    project: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = submitted(project)
    key = observe(run, monkeypatch)
    args = ("knowledge", "proposals", "discard", key, "--note", "Old advice")
    with monkeypatch.context() as patch:
        patch.setattr(approval, "confirm_action", confirm_action)
        patch.setattr(approval, "can_confirm", lambda: False)
        assert "WADE_DECISION" in invoke(*args, code=1)
    assert not knowledge_proposals.dispositions(project.root)

    project.prompt.reset_mock()
    project.prompt.return_value = False
    assert "pending" in invoke(*args, code=1)
    assert not knowledge_proposals.dispositions(project.root)
    project.prompt.return_value = True
    assert json.loads(invoke(*args))["action"] == "discarded"
    assert ENTRY in project.prompt.call_args.args[0]
    assert not (run.checkout / RATINGS).exists()
    park(run)
    assert "discarded" in invoke("knowledge", "proposals", "accept", key, code=1)


def test_operator_acceptance_leaves_neutral_receipt_for_normal_delivery(
    project: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = submitted(project)
    assert " -I -m wade knowledge feedback ENTRY" in writer.instructions(run)
    key = observe(run, monkeypatch)
    args = ("knowledge", "proposals", "accept", key)
    receipt = run.checkout / RATINGS
    project.prompt.reset_mock()
    assert "park" in invoke(*args, code=1).lower()
    project.prompt.assert_not_called()
    park(run)
    monkeypatch.setattr(approval, "can_confirm", lambda: False)
    with monkeypatch.context() as patch:
        patch.setattr(approval, "confirm_action", confirm_action)
        answer = invoke(*args, code=1).split("WADE_DECISION=")[1].split()[0]
    assert not receipt.exists()
    project.prompt.assert_not_called()
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    project.prompt.return_value = False
    assert "pending" in invoke(*args, code=1)
    question, command = project.prompt.call_args.args
    assert all(part in question for part in (ENTRY, "42", "Caps retries", RATINGS))
    assert command == "wade " + " ".join(args)
    assert not receipt.exists()
    project.prompt.return_value = True
    with monkeypatch.context() as patch:
        patch.setattr(approval, "confirm_action", confirm_action)
        patch.setattr(approval, "can_confirm", lambda: False)
        patch.setenv("WADE_DECISION", answer)
        accepted = json.loads(invoke(*args))
    assert accepted["type"] == "proposal_accepted" and accepted["proposal_id"] == key
    assert "checked-current" not in invoke("knowledge", "get")
    assert json.loads(invoke(*args)) == accepted == json.loads(receipt.read_text())
    assert not (run.root / RATINGS).exists()
    assert git(run.checkout, "rev-parse", "HEAD") == run.start
    assert not git(run.checkout, "diff", "--cached", "--name-only")
    assert not project.mutations
    monkeypatch.setattr(approval, "can_confirm", lambda: False)
    proof = json.loads(
        invoke(
            "knowledge",
            "check",
            ENTRY,
            "current",
            "--note",
            "Read the task",
            "--proposal",
            key,
            "--file",
            "ISSUES.md",
        )
    )
    assert proof["proposal_id"] == key and proof["evidence"][0]["checked_commit"] == run.start
    assert len(receipt.read_text().splitlines()) == 2
    resumed = records.claim(records.load(run.common, run.id), resume=True)
    resumed.phase = "closing"
    resumed.publication.repository_id = "repo"
    resumed.fingerprint = candidate.fingerprint(resumed)
    result = flow.close(resumed)
    assert result.kind == "published", result
    assert git(run.checkout, "show", "HEAD:" + RATINGS) == receipt.read_text().strip()


def test_a_run_cannot_accept_unrelated_observations_or_changed_content(
    project: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    unowned = invoke("knowledge", "feedback", ENTRY, "useful").strip()
    run = submitted(project)
    key = observe(run, monkeypatch)
    park(run)
    project.prompt.reset_mock()
    assert "owner" in invoke("knowledge", "proposals", "accept", unowned, code=1).lower()
    (run.checkout / "NOTES.md").write_text(TEXT.replace("Limit", "Ignore"))
    assert "changed" in invoke("knowledge", "proposals", "accept", key, code=1)
    changed = observe(run, monkeypatch)
    assert "snapshot" in invoke("knowledge", "proposals", "accept", changed, code=1)
    project.prompt.assert_not_called()
    assert not (run.checkout / RATINGS).exists()


def test_resume_during_acceptance_cannot_write_into_a_live_session(
    project: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = submitted(project)
    key = observe(run, monkeypatch)
    park(run)

    def begin(*_: str) -> bool:
        run.writer = os.getpid()
        records.save(run)
        return True

    project.prompt.side_effect = begin
    assert "park" in invoke("knowledge", "proposals", "accept", key, code=1).lower()
    assert not (run.checkout / RATINGS).exists()
    assert not knowledge_proposals.dispositions(run.root)


def test_queue_disposition_alone_cannot_authorize_a_check(
    project: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = submitted(project)
    key = observe(run, monkeypatch)
    park(run)
    invoke("knowledge", "proposals", "accept", key)
    receipt = run.checkout / RATINGS
    receipt.write_text("")
    out = invoke(
        "knowledge",
        "check",
        ENTRY,
        "current",
        "--proposal",
        key,
        "--file",
        "ISSUES.md",
        "--note",
        "Read source",
        code=1,
    )
    assert "accept" in out and not receipt.read_text()


def test_writer_cannot_submit_its_own_acceptance_event(
    project: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = submitted(project)
    key = observe(run, monkeypatch)
    receipt = ProposalAcceptanceEvent(
        event_id="unapproved",
        entry_id=ENTRY,
        proposal_id=key,
        body_digest=body_digest(parse_entries(TEXT)[0]),
        accepted_at=datetime.now(UTC),
    )
    (run.checkout / RATINGS).write_text(receipt.model_dump_json() + "\n")
    run.fingerprint = candidate.fingerprint(run)
    run.publication.repository_id = "repo"
    reply = flow.close(run)
    assert reply.kind == "repair" and "acceptance" in reply.message
    assert git(run.checkout, "rev-parse", "HEAD") == run.start
    assert not project.mutations and not run.checks


@pytest.mark.parametrize("kind", ["assessment", "utility", "invalid", "redirected"])
def test_cannot_publish_an_unapproved_history_change(
    project: Host, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    run = submitted(project)
    monkeypatch.chdir(run.checkout)
    if kind == "assessment":
        park(run)
        event = json.loads(
            invoke(
                "knowledge",
                "check",
                ENTRY,
                "current",
                "--file",
                "ISSUES.md",
                "--note",
                "Read source",
            )
        )
        run = records.claim(records.load(run.common, run.id), resume=True)
        run.phase = "closing"
        content = json.dumps({**event, "outcome": "contradicted"})
    elif kind in ("utility", "redirected"):
        if kind == "redirected":
            notes = run.checkout / "NOTES.md"
            notes.rename(run.checkout / "different.md")
            notes.symlink_to("different.md")
        content = UtilityEvent(
            event_id="worker", entry_id=ENTRY, feedback="useful", recorded_at=datetime.now(UTC)
        ).model_dump_json()
    else:
        content = "invalid"

    (run.checkout / RATINGS).write_text(content + "\n")
    run.fingerprint = candidate.fingerprint(run)
    run.publication.repository_id = "repo"
    reply = flow.close(run)
    assert reply.kind == "repair" and "history" in reply.message
    assert git(run.checkout, "rev-parse", "HEAD") == run.start
    assert not project.mutations and not run.checks


@pytest.mark.parametrize("operation", ["add", "check"])
def test_resume_cannot_claim_during_operator_write(
    project: Host, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    run = submitted(project)
    park(run)
    monkeypatch.chdir(run.checkout)
    writes: list[str] = []
    original = Path.open

    def guarded(path: Path, mode: str = "r", *args: Any, **kwargs: Any) -> object:
        if "a" in mode and path in {run.checkout / RATINGS, run.checkout / "NOTES.md"}:
            with (
                pytest.raises(BlockingIOError),
                file_lock(run.common / ".wade/delivery", create_parent=False, blocking=False),
            ):
                pass
            writes.append(path.name)
        return original(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded)
    if operation == "add":
        invoke("knowledge", "add", "--session", "implementation", "--text", "Do one retry.")
        assert writes == ["NOTES.md"]
    else:
        invoke(
            "knowledge", "check", ENTRY, "current", "--file", "ISSUES.md", "--note", "Read source"
        )
        assert writes == [RATINGS]


def test_operator_can_write_a_note_without_piping_terminal_input(
    project: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = submitted(project)
    monkeypatch.chdir(run.checkout)
    args = ("knowledge", "add", "--session", "implementation", "--text", "Do one retry.")
    invoke(*args, code=1)
    park(run)
    invoke(*args, "--supersedes", ENTRY)
    assert "Do one retry." in invoke("knowledge", "get")
    resumed = records.load(run.common, run.id)
    check_index(resumed)
    assert json.loads((run.checkout / RATINGS).read_text())["entry_id"] == ENTRY
    assert (project.root / "NOTES.md").read_text() == TEXT


def test_only_the_accepted_plan_supplies_a_task_owner(
    project: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.review.return_value = response(CLEAN)
    bundle = {
        "plans": [{"filename": "PLAN.md", "markdown": PLAN}],
        "knowledge_proposals": [
            {
                "entry_id": ENTRY,
                "body_digest": body_digest(parse_entries(TEXT)[0]),
                "feedback": "needs-recheck",
                "note": "Review retry configuration",
            }
        ],
    }
    envelope = f"{BUNDLE_MARKER}\n```json\n{json.dumps(bundle)}\n```\n"
    for _ in range(2):
        result = CliRunner().invoke(app, ["plan", "--issue", "42", "--from", "-"], input=envelope)
        assert result.exit_code == 0, result.output
    proposals = knowledge_proposals.proposals(project.root)
    assert len(proposals) == 2
    run = submitted(project)
    assert run.preview.plan
    park(run)
    monkeypatch.chdir(run.checkout)
    for item in proposals:
        args = ("knowledge", "proposals", "accept", item.proposal_id)
        if item.owner.operation_id == run.preview.plan.plan_id:
            assert json.loads(invoke(*args))["proposal_id"] == item.proposal_id
        else:
            assert "owner" in invoke(*args, code=1).lower()
    assert len((run.checkout / RATINGS).read_text().splitlines()) == 1
    # A new submission changes the planning record. The prior acceptance
    # was verified and recorded on this delivery before the resubmission.
    assert run.preview.plan.plan_id
    parent = records.plan(run.common, run.preview.plan.plan_id)
    assert parent
    parent.phase = "submitted"
    parent.accepted.clear()
    records.save(parent)
    check_index(run)


def test_split_plan_needs_the_matching_member_even_when_the_claim_is_identical(
    project: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.review.return_value = response(CLEAN)
    members = ["PLAN-call.md", "PLAN-pool.md"]
    bundle = {
        "plans": [
            {"filename": n, "markdown": PLAN.replace("Bound retries", "Test " + n)} for n in members
        ],
        "knowledge_proposals": [
            dict(
                entry_id=ENTRY,
                body_digest=body_digest(parse_entries(TEXT)[0]),
                feedback="useful",
                note=n or "unassigned",
                plan_filename=n,
            )
            for n in [*members, None]
        ],
    }
    source = BUNDLE_MARKER + "\n" + "```json\n" + json.dumps(bundle) + "\n```\n"
    result = CliRunner().invoke(app, ["plan", "--issue", "42", "--from", "-"], input=source)
    assert result.exit_code == 0, result.output
    [parent] = records.plans(project.root / ".git")
    assert parent.phase == "ready"
    assert "Published" in invoke("plan", "--resume", parent.id, "--publish")
    parent = records.plan(parent.common, parent.id)
    assert parent and set(parent.accepted) == set(members)
    props = knowledge_proposals.proposals(project.root)
    assert len(props) == 3
    for name in members:
        monkeypatch.chdir(project.root)
        offer = parent.accepted[name]
        run = submitted(project, offer.task.task_id)
        park(run)
        monkeypatch.chdir(run.checkout)
        for proposal in props:
            call = ("knowledge", "proposals", "accept", proposal.proposal_id)
            if name == proposal.plan_filename:
                assert json.loads(invoke(*call))["proposal_id"] == proposal.proposal_id
            else:
                assert "member" in invoke(*call, code=1)
        assert len((run.checkout / RATINGS).read_text().splitlines()) == 1
        assert git(run.checkout, "status", "--porcelain") == "?? " + RATINGS
        check_index(run)


def test_history_from_another_machine_must_survive_the_change(project: Host) -> None:
    previous = UtilityEvent(
        event_id="previous", entry_id=ENTRY, feedback="useful", recorded_at=datetime.now(UTC)
    )
    change_base(project, RATINGS, previous.model_dump_json() + "\n")
    run = submitted(project)
    check_index(run)
    (run.checkout / RATINGS).unlink()
    with pytest.raises(ValueError, match="original knowledge history"):
        check_index(run)


def test_adopt_honors_committed_history_from_another_checkout(
    project: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = project.root
    fake_writer(root, monkeypatch, "echo unexpected > ../writer\nexit 1\n")
    git(root, "restore", "--", ".agents/skills/implement-test/SKILL.md")
    git(root, "switch", "-c", "manual")
    previous = UtilityEvent(
        event_id="previous", entry_id=ENTRY, feedback="useful", recorded_at=datetime.now(UTC)
    )
    (root / RATINGS).write_text(previous.model_dump_json() + "\n")
    git(root, "add", RATINGS)
    git(root, "commit", "-m", "docs: record a helpful note")
    (root / "fix.py").write_text("outside")
    assert "Ready for review" in invoke("adopt", "42")
    saved = project.saved()
    assert saved.publication.delivered
    assert git(saved.checkout, "show", "HEAD:" + RATINGS) == previous.model_dump_json()
    assert not (root.parent / "writer").exists()


def test_unchanged_invalid_history_still_fails_closing_checks(project: Host) -> None:
    change_base(project, RATINGS, "unknown legacy record\n")
    run = submitted(project)
    (run.checkout / "fix.py").write_text("fix")
    run.fingerprint = candidate.fingerprint(run)
    run.publication.repository_id = "repo"
    result = flow.close(run)
    assert result.kind == "repair" and "Check knowledge history" in result.message
    assert not project.mutations
    assert git(run.checkout, "show", "HEAD:" + RATINGS) == "unknown legacy record"


def test_discarded_receipt_cannot_be_submitted_again(
    project: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = submitted(project)
    key = observe(run, monkeypatch)
    park(run)
    invoke("knowledge", "proposals", "accept", key)
    invoke("knowledge", "proposals", "discard", key, "--note", "Withdrawn")
    resumed = records.claim(records.load(run.common, run.id), resume=True)
    resumed.phase = "closing"
    resumed.publication.repository_id = "repo"
    resumed.fingerprint = candidate.fingerprint(resumed)
    result = flow.close(resumed)
    assert result.kind == "repair" and "discarded" in result.message.lower()
    assert git(run.checkout, "rev-parse", "HEAD") == run.start
    assert not project.mutations


def test_staging_filter_cannot_change_an_authorized_event(
    project: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = submitted(project)
    park(run)
    monkeypatch.chdir(run.checkout)
    invoke("knowledge", "check", ENTRY, "current", "--file", "ISSUES.md", "--note", "Checked")
    (run.common / "info/attributes").write_text(f"{RATINGS} filter=modify\n")
    git(run.checkout, "config", "filter.modify.clean", "sed 's/Checked/Changed/'")
    resumed = records.claim(records.load(run.common, run.id), resume=True)
    resumed.phase = "closing"
    resumed.publication.repository_id = "repo"
    resumed.fingerprint = candidate.fingerprint(resumed)
    result = flow.close(resumed)
    assert result.kind == "repair" and "unapproved" in result.message
    assert git(run.checkout, "rev-parse", "HEAD") == run.start
    assert not project.mutations
