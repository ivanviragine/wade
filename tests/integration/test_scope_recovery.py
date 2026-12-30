"""Recheck scope and visibility for paused operations."""

from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from tests.integration import test_delivery, test_plan_publication, test_planning
from tests.integration.delivery_project import PASS, fake_writer, git
from tests.integration.test_delivery import BLOCK, CLI, SUBMIT, Host, change_base, invoke, response
from wade.models.activity import Exclusions, Registration, Registry
from wade.services import personal
from wade.services.delivery import planned_tasks
from wade.services.delivery.records import DeliveryError

host = test_delivery.host


def exclude(host: Host, key: str) -> None:
    project = Registration(
        alias="local",
        root=host.root,
        common_dir=host.root / ".git",
        exclude=Exclusions(tasks=(key,)),
    )
    personal.save_registry(Registry(projects=(project,)))


@pytest.mark.parametrize("interrupted", [True, False])
def test_excluded_member_hides_publication_progress(
    host: Host, monkeypatch: pytest.MonkeyPatch, interrupted: bool
) -> None:
    if interrupted:
        command = test_plan_publication.split(host)
        with monkeypatch.context() as patch:
            patch.setattr(planned_tasks, "verify", Mock(side_effect=DeliveryError("interrupted")))
            assert "interrupted" in invoke(*command, code=1)
    else:
        invoke("plan", "--issue", "42", "--from", test_planning.file(host))
        assert "Published" in invoke(
            "plan", "--resume", test_planning.saved(host).id, "--publish", "--drafts"
        )
    plan = test_planning.saved(host)
    assert plan.publication
    key = next(iter(plan.publication.created.values()))
    exclude(host, key.task_id)
    assert plan.id not in invoke("stats", "--offline", "--json")
    for flag in ("--preview", "--json"):
        out = invoke("plan", "--resume", plan.id, flag, code=1)
        assert "excluded" in out
        for text in ("PLAN-copy.md", "draft #", "wade implement", "Publication in progress"):
            assert text not in out


def test_pending_plan_cannot_reveal_an_excluded_task(host: Host) -> None:
    host.review.return_value = response(test_planning.BLOCK)
    invoke("plan", "--issue", "42", "--from", test_planning.file(host))
    plan = test_planning.saved(host)
    assert plan.phase == "blocked"
    exclude(host, "42")
    out = invoke("implement", "42", "--preview", code=1)
    assert "excluded" in out and plan.id not in out


def test_accepted_scope_change_forgets_the_cached_repair_but_keeps_the_cost(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.review.side_effect = [response(BLOCK), response(PASS)]
    fake_writer(
        host.root,
        monkeypatch,
        f"echo fix > fix.py\n{SUBMIT} > ../first\n{CLI} park --json > ../parked",
    )
    assert "parked" in invoke("implement", "42")
    paused = host.saved()
    assert paused.reply and paused.reply.kind == "repair" and paused.last_failure
    source = host.root / "ISSUES.md"
    change_base(host, "ISSUES.md", source.read_text().replace("Keep one retry", "Allow no retries"))
    fake_writer(host.root, monkeypatch, f'printf %s "$*" > ../resumed\n{SUBMIT} > ../response')
    assert "Allow one more" in invoke("resume", "42")
    pending = host.saved()
    assert not pending.last_failure and pending.repairs == 1
    assert "Check retries." not in (host.root.parent / "resumed").read_text()
    assert "Ready for review" in invoke("resume", "42")
    assert host.review.call_count == 2 and host.saved().repairs == 1


def test_checkout_exclusion_on_a_child_hides_its_saved_publication(host: Host) -> None:
    command = test_plan_publication.split(host)
    assert "Published" in invoke(*command)
    plan = test_planning.saved(host)
    assert plan.publication and plan.target.base == "trunk"
    child = next(iter(plan.publication.created.values()))
    git(host.root, "fetch", "origin", "refs/heads/trunk:refs/remotes/origin/trunk")
    assert plan.id in invoke("stats", "--json")
    assert plan.id in invoke("stats", "--offline", "--json")
    original = (host.root / ".wade.yml").read_text()
    change_base(
        host, ".wade.yml", test_delivery.CONFIG + f"exclude: {{tasks: ['{child.task_id}']}}\n"
    )
    # Local choices still apply when the remote uses different settings.
    config = host.root / ".wade.yml"
    excluded = config.read_text()
    config.write_text(original)
    assert plan.id in invoke("stats", "--offline", "--json")
    config.write_text(excluded)
    for args in ((), ("--offline",)):
        result = json.loads(invoke("stats", "--json", *args))
        assert not result["attempts"] and not result["samples"] and not result["comparisons"]
        assert result["totals"]["reported_usd"] is None
    out = invoke("plan", "--resume", plan.id, "--json", code=1)
    assert "excluded" in out and child.task_id not in out
