"""Committed evidence and ownership regressions using disposable Git repositories."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests.integration import test_delivery
from tests.integration.test_delivery import CONFIG, Host, submitted
from tests.integration.test_knowledge_delivery import park
from wade.config.loader import ConfigError
from wade.models.config import KnowledgeConfig
from wade.services import knowledge_service as knowledge

host = test_delivery.host


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, text=True, capture_output=True
    ).stdout


@pytest.fixture
def evidence_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Knowledge integration fixture")
    git(repo, "config", "user.email", "knowledge@example.invalid")
    (repo / ".gitignore").write_text(".wade/\n")
    (repo / ".wade.yml").write_text(
        "version: 3\nproject:\n  base_branch: main\nknowledge:\n  enabled: true\n"
        "  path: KNOWLEDGE.md\n"
    )
    (repo / "source.py").write_text("answer = 42\n")
    (repo / "KNOWLEDGE.md").write_text(
        "# Project Knowledge\n\n## claim-a | 2026-10-14 | implementation\n\n"
        "The answer is forty two.\n\n---\n"
    )
    (repo / "KNOWLEDGE.ratings.jsonl").write_text("")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "feat: committed source and legacy claim fixture")
    return repo


def test_direct_detached_append_cannot_redirect_into_main(evidence_repo: Path) -> None:
    main = evidence_repo
    detached = main.parent / "plan-492"
    git(main, "worktree", "add", "--detach", str(detached))
    before = (main / "KNOWLEDGE.md").read_bytes()
    with pytest.raises(ValueError, match=r"(?i)(owner|detached|implementation|tracked)"):
        knowledge.append_knowledge(detached, KnowledgeConfig(enabled=True), "foreign claim", "plan")
    assert (main / "KNOWLEDGE.md").read_bytes() == before


def test_legacy_stale_feedback_cannot_hide_unverified_claim(evidence_repo: Path) -> None:
    repo = evidence_repo
    (repo / "KNOWLEDGE.ratings.jsonl").write_text(
        '{"id":"claim-a","dir":"stale"}\n{"id":"claim-a","dir":"stale"}\n'
    )
    report = knowledge.get_annotated_knowledge(repo, KnowledgeConfig(enabled=True))
    assert report.entries_count == 1
    assert report.content is not None and "unverified" in report.content.lower()


@pytest.fixture
def owned_repo(host: Host) -> Path:
    """Use the same approval and stopped writer as a real delivery."""
    repo = host.root
    (repo / ".wade.yml").write_text(CONFIG + "knowledge: {enabled: true}\n")
    (repo / "source.py").write_text("answer = 42\n")
    (repo / "KNOWLEDGE.md").write_text(
        "# Project Knowledge\n\n## claim-a | 2026-10-14 | implementation\n\n"
        "The answer is forty two.\n\n---\n"
    )
    (repo / "KNOWLEDGE.ratings.jsonl").write_text("")
    git(repo, "add", ".wade.yml", "source.py", "KNOWLEDGE.md", "KNOWLEDGE.ratings.jsonl")
    git(repo, "commit", "-m", "docs: record original knowledge")
    git(repo, "push", "origin", "HEAD:refs/heads/integration", "HEAD:refs/heads/trunk")
    run = submitted(host)
    park(run)
    return run.checkout


def test_branch_switch_cannot_reuse_parked_authority(owned_repo: Path) -> None:
    git(owned_repo, "checkout", "-b", "other")
    before = (owned_repo / "KNOWLEDGE.md").read_bytes()
    with pytest.raises(ConfigError, match="Restore the original"):
        knowledge.append_knowledge(owned_repo, KnowledgeConfig(enabled=True), "unowned", "plan")
    assert (owned_repo / "KNOWLEDGE.md").read_bytes() == before


def test_evidence_survives_receipt_commit_and_detects_source_drift(owned_repo: Path) -> None:
    from wade.services.knowledge_assessment import check_entry
    from wade.services.knowledge_reconcile import reconcile_knowledge

    repo = owned_repo
    config = KnowledgeConfig(enabled=True)
    proof = check_entry(
        repo, config, "claim-a", "current", files=("source.py#L1-L1",), note="Read committed answer"
    )
    source_commit = git(repo, "rev-parse", "HEAD").strip()
    assert proof.evidence[0].checked_commit == source_commit
    git(repo, "add", "KNOWLEDGE.ratings.jsonl")
    git(repo, "commit", "-m", "docs: record checked answer")
    report = reconcile_knowledge(repo, config, main_ref="trunk")
    assert report.entries[0].assessment == "checked-current"
    assert report.entries[0].publication == "integrated"
    assert report.entries[0].assessments[0].publication == "branch-local"
    assert report.entries[0].assessments[0].checks[0].historical
    (repo / "source.py").write_text("answer = 7\n")
    git(repo, "add", "source.py")
    git(repo, "commit", "-m", "fix: change answer")
    assert reconcile_knowledge(repo, config).entries[0].assessment == "needs-recheck"


@pytest.mark.parametrize("change", ["dirty", "staged", "untracked", "symlink", "missing"])
def test_check_rejects_uncommitted_or_nonordinary_sources(owned_repo: Path, change: str) -> None:
    from wade.services.knowledge_assessment import check_entry

    repo = owned_repo
    path = "source.py"
    if change in {"dirty", "staged"}:
        (repo / path).write_text("answer = 7\n")
        if change == "staged":
            git(repo, "add", path)
    elif change == "untracked":
        path = "other.py"
        (repo / path).write_text("answer = 42\n")
    elif change == "missing":
        path = "missing.py"
    else:
        path = "link.py"
        (repo / path).symlink_to("source.py")
        git(repo, "add", path)
        git(repo, "commit", "-m", "test: symlink fixture")
    before = (repo / "KNOWLEDGE.ratings.jsonl").read_bytes()
    with pytest.raises(ValueError):
        check_entry(
            repo,
            KnowledgeConfig(enabled=True),
            "claim-a",
            "current",
            files=(path,),
            note="must reject",
        )
    assert (repo / "KNOWLEDGE.ratings.jsonl").read_bytes() == before


def test_read_only_reconcile_preserves_head_index_and_working_bytes(owned_repo: Path) -> None:
    from wade.services.knowledge_reconcile import reconcile_knowledge

    repo = owned_repo
    (repo / "KNOWLEDGE.md").write_text((repo / "KNOWLEDGE.md").read_text() + "\nlocal draft\n")
    before = (
        git(repo, "rev-parse", "HEAD"),
        git(repo, "diff", "--cached"),
        git(repo, "status", "--porcelain"),
        (repo / "KNOWLEDGE.md").read_bytes(),
    )
    report = reconcile_knowledge(repo, KnowledgeConfig(enabled=True))
    assert report.local_dirty_paths
    assert report.entries[0].assessment == "unverified"
    after = (
        git(repo, "rev-parse", "HEAD"),
        git(repo, "diff", "--cached"),
        git(repo, "status", "--porcelain"),
        (repo / "KNOWLEDGE.md").read_bytes(),
    )
    assert before == after


def test_missing_historical_commit_does_not_invalidate_unchanged_blob(owned_repo: Path) -> None:
    from wade.services.knowledge_assessment import check_entry
    from wade.services.knowledge_reconcile import reconcile_knowledge

    repo = owned_repo
    event = check_entry(
        repo,
        KnowledgeConfig(enabled=True),
        "claim-a",
        "current",
        files=("source.py",),
        note="source proof",
    )
    data = event.model_dump(mode="json")
    data["evidence"][0]["checked_commit"] = "f" * 40
    (repo / "KNOWLEDGE.ratings.jsonl").write_text(json.dumps(data) + "\n")
    git(repo, "add", "KNOWLEDGE.ratings.jsonl")
    git(repo, "commit", "-m", "test: historical commit unavailable after squash")
    assert (
        reconcile_knowledge(repo, KnowledgeConfig(enabled=True)).entries[0].assessment
        == "checked-current"
    )


def test_exact_duplicates_normalize_idempotently_without_transferring_assessments(
    owned_repo: Path,
) -> None:
    from wade.services.knowledge_assessment import check_entry
    from wade.services.knowledge_reconcile import reconcile_knowledge

    repo = owned_repo
    config = KnowledgeConfig(enabled=True)
    original = (repo / "KNOWLEDGE.md").read_text()
    duplicate = (
        original[original.index("## claim-a") :]
        .replace("claim-a", "claim-z")
        .replace("implementation", "plan | tags: different")
    )
    (repo / "KNOWLEDGE.md").write_text(original + "\n" + duplicate)
    git(repo, "add", "KNOWLEDGE.md")
    git(repo, "commit", "-m", "docs: exact duplicate with different metadata")
    check_entry(
        repo, config, "claim-z", "current", files=("source.py",), note="only this member checked"
    )
    git(repo, "add", "KNOWLEDGE.ratings.jsonl")
    git(repo, "commit", "-m", "docs: check one duplicate")
    report = reconcile_knowledge(repo, config, apply=True)
    assert report.normalization_events_appended == 1
    assert report.duplicate_groups[0].representative_id == "claim-a"
    assert report.entries[0].assessment == "unverified"
    assert report.entries[1].assessment == "checked-current"
    before = (repo / "KNOWLEDGE.ratings.jsonl").read_bytes()
    assert reconcile_knowledge(repo, config, apply=True).normalization_events_appended == 0
    assert (repo / "KNOWLEDGE.ratings.jsonl").read_bytes() == before
    git(repo, "add", "KNOWLEDGE.ratings.jsonl")
    git(repo, "commit", "-m", "docs: normalize duplicate")
    (repo / "KNOWLEDGE.md").write_text(
        (repo / "KNOWLEDGE.md")
        .read_text()
        .replace("## claim-z", "## claim-z", 1)
        .replace("The answer is forty two.", "Changed claim.", 1)
    )
    git(repo, "add", "KNOWLEDGE.md")
    git(repo, "commit", "-m", "docs: change original claim")
    assert not reconcile_knowledge(repo, config).duplicate_groups


def test_observer_proposal_does_not_dirty_author_or_main(
    owned_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wade.services.knowledge_assessment import feedback
    from wade.services.knowledge_proposals import proposals

    monkeypatch.setenv("WADE_KNOWLEDGE_OBSERVER", "1")
    monkeypatch.setenv("WADE_KNOWLEDGE_OPERATION_ID", "fixture-review-operation")
    before = git(owned_repo, "status", "--porcelain")
    identity = feedback(owned_repo, KnowledgeConfig(enabled=True), "claim-a", "useful")
    assert isinstance(identity, str)
    proposal = proposals(owned_repo)[0]
    assert proposal.owner.operation_id == proposal.owner.session_id != "fixture-review-operation"
    assert proposal.owner.task_id == "42"
    assert git(owned_repo, "status", "--porcelain") == before


def test_compatible_checks_coexist_and_incompatible_outcomes_require_replacement(
    owned_repo: Path,
) -> None:
    from wade.services.knowledge_assessment import check_entry
    from wade.services.knowledge_reconcile import reconcile_knowledge

    repo = owned_repo
    config = KnowledgeConfig(enabled=True)
    first = check_entry(
        repo, config, "claim-a", "current", files=("source.py",), note="first reader"
    )
    second = check_entry(
        repo, config, "claim-a", "current", files=("source.py#L1-L1",), note="second reader"
    )
    git(repo, "add", "KNOWLEDGE.ratings.jsonl")
    git(repo, "commit", "-m", "docs: compatible independent evidence")
    assert reconcile_knowledge(repo, config).entries[0].assessment == "checked-current"
    third = check_entry(
        repo, config, "claim-a", "contradicted", files=("source.py",), note="contradiction"
    )
    git(repo, "add", "KNOWLEDGE.ratings.jsonl")
    git(repo, "commit", "-m", "docs: incompatible concurrent outcome")
    assert reconcile_knowledge(repo, config).entries[0].assessment == "needs-recheck"
    check_entry(
        repo,
        config,
        "claim-a",
        "current",
        files=("source.py",),
        note="explicitly resolve all live observations",
        replaces=(first.event_id, second.event_id, third.event_id),
    )
    git(repo, "add", "KNOWLEDGE.ratings.jsonl")
    git(repo, "commit", "-m", "docs: resolve incompatible assessments")
    assert reconcile_knowledge(repo, config).entries[0].assessment == "checked-current"


@pytest.mark.parametrize("mode", ["main", "detached", "missing-session"])
def test_direct_services_refuse_unowned_tracked_mutation(evidence_repo: Path, mode: str) -> None:
    repo = evidence_repo
    if mode != "main":
        worktree = repo.parent / mode
        args = ("--detach",) if mode == "detached" else ("-b", "feat/no-session")
        git(repo, "worktree", "add", *args, str(worktree))
        repo = worktree
    before = (repo / "KNOWLEDGE.md").read_bytes()
    with pytest.raises(ValueError, match="Park the owning delivery"):
        knowledge.append_knowledge(repo, KnowledgeConfig(enabled=True), "unowned", "implementation")
    assert (repo / "KNOWLEDGE.md").read_bytes() == before


@pytest.mark.parametrize("proof", ["test-only", "mixed", "external", "decision"])
def test_noncode_evidence_retains_precise_historical_meaning(owned_repo: Path, proof: str) -> None:
    from datetime import UTC, datetime

    from wade.models.knowledge import RelationshipEvent
    from wade.services.knowledge_assessment import check_entry
    from wade.services.knowledge_reconcile import reconcile_knowledge
    from wade.services.knowledge_store import append_event

    repo = owned_repo
    head = git(repo, "rev-parse", "HEAD").strip()
    if proof in {"test-only", "mixed"}:
        supplied = [
            {
                "type": "test_run",
                "check": "unit answers",
                "command": "./scripts/test.sh",
                "checked_commit": head,
                "outcome": "passed",
            }
        ]
    elif proof == "external":
        supplied = [
            {
                "type": "external_url",
                "url": "https://example.invalid/captured",
                "fetched_at": datetime.now(UTC).isoformat(),
                "content_digest": "sha256:" + "a" * 64,
            }
        ]
    else:
        supplied = [{"type": "decision", "reference": "ADR-42"}]
    evidence = repo / ".wade/proof.json"
    evidence.parent.mkdir(exist_ok=True)
    evidence.write_text(json.dumps(supplied))
    event = check_entry(
        repo,
        KnowledgeConfig(enabled=True),
        "claim-a",
        "current",
        files=("source.py",) if proof == "mixed" else (),
        evidence_file=evidence,
        note="Explicit supplied proof",
    )
    git(repo, "add", "KNOWLEDGE.ratings.jsonl")
    git(repo, "commit", "-m", "docs: record explicitly typed proof")
    report = reconcile_knowledge(repo, KnowledgeConfig(enabled=True))
    assert report.entries[0].assessment == (
        "needs-recheck" if proof == "test-only" else "checked-current"
    )
    checks = report.entries[0].assessments[0].checks
    if proof in {"test-only", "mixed", "external"}:
        assert any(check.historical for check in checks)
    if proof == "external":
        assert "not fetched" in checks[0].reason
    if proof == "decision":
        append_event(
            repo / "KNOWLEDGE.ratings.jsonl",
            RelationshipEvent(event_id="retire", entry_id="claim-a", relation="retired").model_dump(
                mode="json"
            ),
        )
        git(repo, "commit", "-am", "docs: retire recorded decision")
        assert (
            reconcile_knowledge(repo, KnowledgeConfig(enabled=True)).entries[0].assessment
            == "needs-recheck"
        )
    assert event.evidence


@pytest.mark.parametrize("change", ["body", "tags", "rename", "delete", "rebase"])
def test_claim_metadata_and_git_history_are_distinct_from_evidence_drift(
    owned_repo: Path, change: str
) -> None:
    from wade.services.knowledge_assessment import check_entry
    from wade.services.knowledge_reconcile import reconcile_knowledge

    repo = owned_repo
    config = KnowledgeConfig(enabled=True)
    check_entry(
        repo, config, "claim-a", "current", files=("source.py",), note="Original committed proof"
    )
    git(repo, "commit", "-am", "docs: record proof")
    if change == "body":
        (repo / "KNOWLEDGE.md").write_text(
            (repo / "KNOWLEDGE.md").read_text().replace("forty two", "seven")
        )
    elif change == "tags":
        knowledge.add_tag_to_entry(repo / "KNOWLEDGE.md", "claim-a", "testing")
    elif change == "rename":
        git(repo, "mv", "source.py", "renamed.py")
    elif change == "delete":
        git(repo, "rm", "source.py")
    else:
        main = repo.parent / "repo"
        (main / "unrelated.md").write_text("Unrelated base advancement\n")
        git(main, "add", "unrelated.md")
        git(main, "commit", "-m", "docs: advance unrelated base")
        git(repo, "rebase", "trunk")
    if change != "rebase":
        git(repo, "commit", "-am", "test: change evidence context")
    report = reconcile_knowledge(repo, config)
    assert report.entries[0].assessment == (
        "checked-current" if change in {"tags", "rebase"} else "needs-recheck"
    )
    assert report.entries[0].assessments[0].event.evidence[0].type == "git_file"


def test_replaced_assessments_remain_visible_without_granting_authority(owned_repo: Path) -> None:
    from wade.services.knowledge_assessment import check_entry
    from wade.services.knowledge_reconcile import reconcile_knowledge

    repo = owned_repo
    config = KnowledgeConfig(enabled=True)
    old = check_entry(
        repo, config, "claim-a", "contradicted", files=("source.py",), note="Old observation"
    )
    new = check_entry(
        repo,
        config,
        "claim-a",
        "current",
        files=("source.py",),
        note="Resolved observation",
        replaces=(old.event_id,),
    )
    git(repo, "commit", "-am", "docs: retain replacement history")
    report = reconcile_knowledge(repo, config)
    assert report.entries[0].assessment == "checked-current"
    assert {r.event.event_id: r.active for r in report.entries[0].assessments} == {
        old.event_id: False,
        new.event_id: True,
    }
    view = knowledge.get_annotated_knowledge(repo, config, all_history=True)
    assert (
        view.content is not None
        and old.event_id in view.content
        and "replaced historical proof" in view.content
    )


def test_foreign_proposal_owner_is_a_read_only_reconciliation_error(
    owned_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wade.git.knowledge import common_directory
    from wade.services.knowledge_assessment import feedback
    from wade.services.knowledge_reconcile import reconcile_knowledge

    repo = owned_repo
    monkeypatch.setenv("WADE_KNOWLEDGE_OBSERVER", "1")
    feedback(repo, KnowledgeConfig(enabled=True), "claim-a", "useful")
    proposal_path = next((common_directory(repo) / ".wade/knowledge/proposals").glob("*/*.json"))
    payload = json.loads(proposal_path.read_text())
    payload["owner"]["repository_id"] = "sha256:" + "f" * 64
    proposal_path.write_text(json.dumps(payload))
    before = (
        git(repo, "rev-parse", "HEAD"),
        git(repo, "diff", "--cached"),
        git(repo, "status", "--porcelain"),
    )
    report = reconcile_knowledge(repo, KnowledgeConfig(enabled=True))
    assert not report.valid and any("ownership" in problem for problem in report.problems)
    assert before == (
        git(repo, "rev-parse", "HEAD"),
        git(repo, "diff", "--cached"),
        git(repo, "status", "--porcelain"),
    )


def test_corrupt_assessment_history_is_visible_without_current_authority(owned_repo: Path) -> None:
    from wade.services.knowledge_assessment import check_entry
    from wade.services.knowledge_reconcile import reconcile_knowledge

    config = KnowledgeConfig(enabled=True)
    event = check_entry(
        owned_repo, config, "claim-a", "current", files=("source.py",), note="Proof"
    )
    conflicting = event.model_dump(mode="json") | {"outcome": "contradicted"}
    with (owned_repo / "KNOWLEDGE.ratings.jsonl").open("a") as stream:
        stream.write(json.dumps(conflicting) + "\n")
    git(owned_repo, "commit", "-am", "test: conflicting durable receipt")
    assert not reconcile_knowledge(owned_repo, config).valid
    rendered = knowledge.get_annotated_knowledge(owned_repo, config).content
    assert rendered and "conflicting payloads" in rendered
    assert "checked-current" not in rendered
    assert "unverified" in rendered


@pytest.mark.parametrize("flag", ["--skip-worktree", "--assume-unchanged"])
def test_hidden_index_flags_cannot_grant_committed_source_proof(
    owned_repo: Path, flag: str
) -> None:
    from wade.services.knowledge_assessment import check_entry

    git(owned_repo, "update-index", flag, "source.py")
    (owned_repo / "source.py").write_text("answer = 7\n")
    assert not git(owned_repo, "diff", "--", "source.py")
    original = (owned_repo / "KNOWLEDGE.ratings.jsonl").read_bytes()
    with pytest.raises(ValueError, match=r"(?i)(flag|hidden|skip|unchanged)"):
        check_entry(
            owned_repo,
            KnowledgeConfig(enabled=True),
            "claim-a",
            "current",
            files=("source.py",),
            note="Refuse hidden edits",
        )
    assert (owned_repo / "KNOWLEDGE.ratings.jsonl").read_bytes() == original


def test_replacement_objects_cannot_substitute_committed_source_proof(owned_repo: Path) -> None:
    from wade.services.knowledge_assessment import check_entry

    original_head = git(owned_repo, "rev-parse", "HEAD").strip()
    (owned_repo / "source.py").write_text("answer = 7\n")
    git(owned_repo, "commit", "-am", "test: alternate source")
    alternate = git(owned_repo, "rev-parse", "HEAD").strip()
    git(owned_repo, "reset", "--hard", original_head)
    git(owned_repo, "read-tree", "--reset", "-u", alternate)
    git(owned_repo, "replace", original_head, alternate)
    assert not git(owned_repo, "diff", "HEAD", "--", "source.py")
    original = (owned_repo / "KNOWLEDGE.ratings.jsonl").read_bytes()
    with pytest.raises(ValueError, match=r"dirty|staged"):
        check_entry(
            owned_repo,
            KnowledgeConfig(enabled=True),
            "claim-a",
            "current",
            files=("source.py",),
            note="Raw committed tree only",
        )
    assert (owned_repo / "KNOWLEDGE.ratings.jsonl").read_bytes() == original


def test_locally_changed_claim_cannot_reuse_publication_or_assessment(owned_repo: Path) -> None:
    from wade.services.knowledge_assessment import check_entry

    check_entry(
        owned_repo,
        KnowledgeConfig(enabled=True),
        "claim-a",
        "current",
        files=("source.py",),
        note="Committed old body",
    )
    git(owned_repo, "commit", "-am", "docs: assess old body")
    path = owned_repo / "KNOWLEDGE.md"
    path.write_text(path.read_text().replace("forty two", "seven"))
    result = knowledge.get_annotated_knowledge(owned_repo, KnowledgeConfig(enabled=True)).content
    assert result and "needs-recheck; unavailable" in result
    assert "; integrated]" not in result


def test_valid_newlineless_history_survives_assessment_append(owned_repo: Path) -> None:
    from wade.services.knowledge_assessment import check_entry
    from wade.services.knowledge_reconcile import reconcile_knowledge

    config = KnowledgeConfig(enabled=True)
    path = owned_repo / "KNOWLEDGE.ratings.jsonl"
    original = '{"id":"claim-a","dir":"up","event_id":"old-valid"}'
    path.write_text(original)
    git(owned_repo, "commit", "-am", "test: valid history without trailing newline")
    assert reconcile_knowledge(owned_repo, config).valid
    check_entry(owned_repo, config, "claim-a", "current", files=("source.py",), note="Fresh proof")
    git(owned_repo, "commit", "-am", "docs: append new evidence")
    report = reconcile_knowledge(owned_repo, config)
    assert report.valid, report.problems
    assert path.read_text().startswith(original + "\n")
    assert report.entries[0].assessment == "checked-current"


def test_changed_duplicate_member_cannot_inherit_assessment(owned_repo: Path) -> None:
    from wade.services.knowledge_assessment import check_entry

    config = KnowledgeConfig(enabled=True)
    path = owned_repo / "KNOWLEDGE.md"
    original = path.read_text()
    different = (
        original[original.index("## claim-a") :]
        .replace("claim-a", "claim-z")
        .replace("forty two", "seven")
    )
    path.write_text(original + "\n" + different)
    git(owned_repo, "commit", "-am", "docs: distinct member claim")
    check_entry(owned_repo, config, "claim-z", "current", files=("source.py",), note="Old body")
    git(owned_repo, "commit", "-am", "docs: assess distinct member")
    # Matching the representative only in displayed, uncommitted prose grants no authority.
    path.write_text(original + "\n" + different.replace("seven", "forty two"))
    rendered = knowledge.get_annotated_knowledge(owned_repo, config).content
    assert rendered is not None
    assert "Exact duplicate member claim-z: needs-recheck" in rendered
    assert "Exact duplicate member claim-z: checked-current" not in rendered
