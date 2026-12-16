"""Observation, explicit owner acceptance and independent evidence in a real checkout."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime

import pytest
from typer.testing import CliRunner

from tests.integration import test_delivery
from tests.integration.delivery_project import git
from tests.integration.test_delivery import CONFIG, Host, change_base, invoke, response, submitted
from tests.integration.test_planning import CLEAN, PLAN
from wade.cli.main import app
from wade.git import candidate
from wade.models.knowledge import ProposalAcceptanceEvent
from wade.models.plan_bundle import BUNDLE_MARKER
from wade.models.run import Run
from wade.services import approval, knowledge_proposals
from wade.services.delivery import flow, records, writer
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


def park(run: Run) -> None:
    run.phase = "parked"
    run.controller = None
    records.save(run)


def observe(run: Run, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.chdir(run.checkout)
    return invoke("knowledge", "feedback", ENTRY, "useful", "--note", "Caps retries").strip()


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
    assert "separate terminal" in invoke(*args, code=1)
    assert "separate terminal" in invoke(
        "knowledge", "check", ENTRY, "current", "--note", "Guess", code=1
    )
    project.prompt.assert_not_called()
    monkeypatch.setattr(approval, "can_confirm", lambda: True)
    project.prompt.return_value = False
    assert "pending" in invoke(*args, code=1)
    question, command = project.prompt.call_args.args
    assert all(part in question for part in (ENTRY, "42", "Caps retries", RATINGS))
    assert command == "wade " + " ".join(args)
    assert not receipt.exists()
    project.prompt.return_value = True
    accepted = json.loads(invoke(*args))
    assert accepted["type"] == "proposal_accepted" and accepted["proposal_id"] == key
    assert "checked-current" not in invoke("knowledge", "get")
    assert json.loads(invoke(*args)) == accepted == json.loads(receipt.read_text())
    assert not (run.root / RATINGS).exists()
    assert git(run.checkout, "rev-parse", "HEAD") == run.start
    assert not git(run.checkout, "diff", "--cached", "--name-only")
    assert not project.mutations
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


def test_operator_can_write_a_note_without_piping_terminal_input(
    project: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = submitted(project)
    monkeypatch.chdir(run.checkout)
    args = ("knowledge", "add", "--session", "implementation", "--text", "Do one retry.")
    invoke(*args, code=1)
    park(run)
    invoke(*args)
    assert "Do one retry." in invoke("knowledge", "get")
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
