"""Knowledge evidence, usefulness, proposal ownership, and snapshot commands."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Annotated, Literal

import typer

if TYPE_CHECKING:
    from pathlib import Path

    from wade.models.config import KnowledgeConfig
    from wade.services.knowledge_settings import KnowledgeSettings

knowledge_app = typer.Typer(
    help="Project knowledge management.",
)
tag_app = typer.Typer(help="Manage tags on knowledge entries.")
knowledge_app.add_typer(tag_app, name="tag")

VALID_SESSION_TYPES = ("plan", "implementation")


@knowledge_app.command()
def add(
    session: str = typer.Option(..., "--session", "-s", help="Session type (plan/implementation)."),
    text: str | None = typer.Option(None, "--text", help="Entry text for an interactive terminal."),
    issue: str | None = typer.Option(None, "--issue", "-i", help="Issue number."),
    kind: str = typer.Option(
        "note", "--kind", help="Semantic claim kind; session labels are not kinds."
    ),
    claim_key: str | None = typer.Option(None, "--claim-key"),
    supersedes: str | None = typer.Option(
        None, "--supersedes", help="Entry ID that this new entry supersedes."
    ),
    tag: Annotated[
        list[str] | None, typer.Option("--tag", help="Tag for the entry (repeatable).")
    ] = None,
) -> None:
    """Add a knowledge entry to the parked worktree."""
    from wade.services.knowledge_service import append_knowledge
    from wade.services.knowledge_settings import knowledge_settings
    from wade.ui.console import console

    if session not in VALID_SESSION_TYPES:
        console.error(
            f"Invalid session type '{session}'. Must be one of: {', '.join(VALID_SESSION_TYPES)}"
        )
        raise typer.Exit(1)

    if text is None and sys.stdin.isatty():
        console.error("Supply the entry with --text.")
        raise typer.Exit(1)

    content = (text if text is not None else sys.stdin.read()).strip()
    if not content:
        console.error("Empty content — nothing to add.")
        raise typer.Exit(1)

    config = knowledge_settings()
    if not config.knowledge.enabled:
        console.warn("Knowledge capture is not enabled. Set knowledge.enabled in .wade.yml.")
        raise typer.Exit(1)

    project_root = config.project_root
    try:
        result = append_knowledge(
            project_root=project_root,
            config=config.knowledge,
            content=content,
            session_type=session,
            issue_ref=issue,
            tags=tag,
            kind=kind,
            claim_key=claim_key,
            supersedes=supersedes,
        )

        if supersedes:
            console.success(
                f"Knowledge entry {result.entry_id} added to {result.path} "
                f"(supersedes {supersedes})"
            )
        else:
            console.success(f"Knowledge entry {result.entry_id} added to {result.path}")
    except typer.Exit:
        raise
    except (ValueError, OSError) as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc


@knowledge_app.command()
def get(
    min_score: int | None = typer.Option(
        None,
        "--min-score",
        help="Explicit minimum historical utility score (up - down); never an assessment.",
    ),
    search: str | None = typer.Option(
        None, "--search", help="Boolean search query (AND, OR, NOT, quotes, parens)."
    ),
    tag: Annotated[
        list[str] | None,
        typer.Option("--tag", help="Filter by tag (repeatable, OR semantics)."),
    ] = None,
    raw: bool = typer.Option(False, "--raw", help="Original Markdown with every member."),
    all_history: bool = typer.Option(
        False, "--all-history", help="Include every duplicate member and its own history."
    ),
    no_filter: bool = typer.Option(
        False,
        "--no-filter",
        help="Ignore explicit minimum utility filtering; no default correctness filtering.",
    ),
) -> None:
    """Print the project knowledge file to stdout."""
    from wade.services.knowledge_service import get_annotated_knowledge
    from wade.services.knowledge_settings import knowledge_settings
    from wade.ui.console import console

    config = knowledge_settings()
    if not config.knowledge.enabled:
        console.error("Knowledge capture is not enabled. Set knowledge.enabled in .wade.yml.")
        raise typer.Exit(1)

    project_root = config.project_root
    try:
        result = get_annotated_knowledge(
            project_root,
            config.knowledge,
            min_score=min_score,
            search_query=search,
            filter_tags=tag,
            no_filter=no_filter,
            raw=raw,
            all_history=all_history,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc
    if result.content is None:
        print("No knowledge file found.", file=sys.stderr)
        raise typer.Exit(0)

    # Check if search or tag filters returned no results
    if (search or tag) and result.entries_count == 0:
        print("No entries matched your search.", file=sys.stderr)
        raise typer.Exit(0)

    console.raw(result.content)


@knowledge_app.command()
def status() -> None:
    """Report local knowledge/ratings state, including pending proposals."""
    from wade.services.knowledge_service import knowledge_status
    from wade.services.knowledge_settings import knowledge_settings
    from wade.ui.console import console

    config = knowledge_settings()
    if not config.knowledge.enabled:
        console.error("Knowledge capture is not enabled. Set knowledge.enabled in .wade.yml.")
        raise typer.Exit(1)

    project_root = config.project_root
    try:
        result = knowledge_status(project_root, config.knowledge)
    except (ValueError, OSError, RuntimeError) as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc

    if (
        not result.dirty_paths
        and not result.legacy_migration_pending
        and not result.pending_proposal_count
        and not result.proposal_error
    ):
        console.success("Knowledge is clean — no uncommitted knowledge or ratings changes.")
        return

    if result.pending_proposal_count:
        console.info(
            f"{result.pending_proposal_count} owner-bound knowledge proposal(s) pending; "
            "inspect `knowledge proposals list`."
        )
    if result.proposal_error:
        console.warn(
            "Knowledge proposal ownership could not be inspected: " + result.proposal_error
        )
    if result.dirty_paths:
        console.warn("Uncommitted knowledge/ratings changes:")
        for line in result.dirty_paths:
            console.detail(line)
    if result.legacy_migration_pending:
        console.info(
            "A legacy ratings YAML file is pending migration to .ratings.jsonl "
            "(converts on the next knowledge history edit)."
        )


@tag_app.command("add")
def tag_add(
    entry_id: str = typer.Argument(help="Entry ID to tag."),
    tag: str = typer.Argument(help="Tag to add."),
) -> None:
    """Add a tag to an existing knowledge entry."""
    from wade.services.knowledge_service import add_tag_to_entry, resolve_knowledge_path
    from wade.services.knowledge_settings import knowledge_settings
    from wade.ui.console import console

    config = knowledge_settings()
    if not config.knowledge.enabled:
        console.error("Knowledge capture is not enabled. Set knowledge.enabled in .wade.yml.")
        raise typer.Exit(1)

    project_root = config.project_root
    try:
        knowledge_path = resolve_knowledge_path(project_root, config.knowledge)
        add_tag_to_entry(knowledge_path, entry_id, tag)
        console.success(f"Tag '{tag}' added to entry {entry_id}")
    except typer.Exit:
        raise
    except ValueError as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc
    except OSError as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc


@tag_app.command("remove")
def tag_remove(
    entry_id: str = typer.Argument(help="Entry ID to remove tag from."),
    tag: str = typer.Argument(help="Tag to remove."),
) -> None:
    """Remove a tag from an existing knowledge entry."""
    from wade.services.knowledge_service import (
        remove_tag_from_entry,
        resolve_knowledge_path,
    )
    from wade.services.knowledge_settings import knowledge_settings
    from wade.ui.console import console

    config = knowledge_settings()
    if not config.knowledge.enabled:
        console.error("Knowledge capture is not enabled. Set knowledge.enabled in .wade.yml.")
        raise typer.Exit(1)

    project_root = config.project_root
    try:
        knowledge_path = resolve_knowledge_path(project_root, config.knowledge)
        remove_tag_from_entry(knowledge_path, entry_id, tag)
        console.success(f"Tag '{tag}' removed from entry {entry_id}")
    except typer.Exit:
        raise
    except ValueError as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc
    except OSError as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc


@tag_app.command("list")
def tag_list(
    entry_id: str | None = typer.Argument(None, help="Entry ID (omit to list all tags)."),
) -> None:
    """List tags — all unique tags or tags for a specific entry."""
    from wade.services.knowledge_service import list_tags, resolve_knowledge_path
    from wade.services.knowledge_settings import knowledge_settings
    from wade.ui.console import console

    config = knowledge_settings()
    if not config.knowledge.enabled:
        console.error("Knowledge capture is not enabled. Set knowledge.enabled in .wade.yml.")
        raise typer.Exit(1)

    project_root = config.project_root
    try:
        knowledge_path = resolve_knowledge_path(project_root, config.knowledge)
        result = list_tags(knowledge_path, entry_id=entry_id)
        if not result:
            print("No tags found.", file=sys.stderr)
        else:
            for t in result:
                print(t)
    except typer.Exit:
        raise
    except ValueError as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc
    except OSError as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc


@knowledge_app.command("check")
def check_entry(
    entry_id: str = typer.Argument(help="Entry ID to assess."),
    outcome: str = typer.Argument(help="current or contradicted."),
    file: Annotated[
        list[str] | None, typer.Option("--file", help="Committed literal path, optionally #Lx-Ly.")
    ] = None,
    evidence_file: str | None = typer.Option(
        None, "--evidence-file", help="JSON array of typed evidence."
    ),
    note: str = typer.Option(..., "--note", help="Why the evidence supports this assessment."),
    replaces: Annotated[
        list[str] | None, typer.Option("--replaces", help="Explicit prior assessment ID.")
    ] = None,
    proposal: str | None = typer.Option(None, "--proposal", help="Accepted matching proposal ID."),
) -> None:
    """Append an immutable assessment bound to the claim and committed proof."""
    from pathlib import Path

    from wade.services.knowledge_assessment import check_entry as assess
    from wade.ui.console import console

    root, config = _knowledge_context()
    if outcome not in {"current", "contradicted"}:
        console.error("Outcome must be current or contradicted")
        raise typer.Exit(1)
    try:
        event = assess(
            root,
            config,
            entry_id,
            "current" if outcome == "current" else "contradicted",
            files=tuple(file or ()),
            evidence_file=Path(evidence_file) if evidence_file else None,
            note=note,
            replaces=tuple(replaces or ()),
            proposal_id=proposal,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc
    console.raw(event.model_dump_json(indent=2))


def _enabled_settings() -> KnowledgeSettings:
    from wade.services.knowledge_settings import knowledge_settings
    from wade.ui.console import console

    config = knowledge_settings()
    if not config.knowledge.enabled:
        console.error("Knowledge capture is not enabled")
        raise typer.Exit(1)
    return config


def _knowledge_context() -> tuple[Path, KnowledgeConfig]:
    config = _enabled_settings()
    return config.project_root, config.knowledge


@knowledge_app.command("feedback")
def feedback_entry(
    entry_id: str,
    value: str = typer.Argument(help="useful or not-useful; never correctness."),
    note: str = typer.Option("", "--note"),
) -> None:
    """Record utility feedback or retain an owner-bound observer proposal."""
    from wade.services.knowledge_assessment import feedback
    from wade.ui.console import console

    root, config = _knowledge_context()
    if value not in {"useful", "not-useful"}:
        console.error("Feedback must be useful or not-useful")
        raise typer.Exit(1)
    try:
        result = feedback(
            root, config, entry_id, "useful" if value == "useful" else "not-useful", note=note
        )
    except (ValueError, OSError, RuntimeError) as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc
    console.raw(result)


@knowledge_app.command("identify")
def identify_entry(
    position: int = typer.Argument(help="One-based entry position from get --raw."),
) -> None:
    """Explicitly assign a local ID to a plain historical entry."""
    from wade.services.knowledge_assessment import assign_identity
    from wade.ui.console import console

    root, config = _knowledge_context()
    try:
        console.raw(assign_identity(root, config, position))
    except (ValueError, OSError, RuntimeError) as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc


@knowledge_app.command("reconcile")
def reconcile(
    against: str = typer.Option("HEAD", "--against"),
    check: bool = typer.Option(False, "--check", help="Read-only; also the default."),
    apply: bool = typer.Option(
        False, "--apply", help="Append deterministic exact-duplicate links."
    ),
    json_output: bool = typer.Option(False, "--json"),
    base: str | None = typer.Option(
        None, "--base", help="Effective local PR base for branch impact."
    ),
) -> None:
    """Derive assessment, publication and duplicate state from committed trees."""
    from wade.services.knowledge_reconcile import reconcile_knowledge, render_report
    from wade.ui.console import console

    settings = _enabled_settings()
    if check and apply:
        console.error("Choose either --check or --apply")
        raise typer.Exit(1)
    try:
        report = reconcile_knowledge(
            settings.project_root,
            settings.knowledge,
            against=against,
            main_ref=settings.main_ref,
            effective_base=base or settings.effective_base,
            apply=apply,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc
    console.raw(report.model_dump_json(indent=2) if json_output else render_report(report))
    if not report.valid:
        raise typer.Exit(1)


proposal_app = typer.Typer(help="Ignored owner-bound proposals; no automatic tracked delivery.")
knowledge_app.add_typer(proposal_app, name="proposals")


@proposal_app.command("list")
def list_proposals() -> None:
    """List durable pending proposals and auditable dispositions."""
    import json

    from wade.services.knowledge_proposals import dispositions, proposals
    from wade.ui.console import console

    root, _ = _knowledge_context()
    try:
        console.raw(
            json.dumps(
                {
                    "proposals": [p.model_dump(mode="json") for p in proposals(root)],
                    "dispositions": [d.model_dump(mode="json") for d in dispositions(root)],
                },
                indent=2,
            )
        )
    except (ValueError, OSError, RuntimeError) as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc


@proposal_app.command("accept")
def accept_proposal(proposal_id: str) -> None:
    """Accept only matching verified owner/content; a fresh check remains required."""
    from wade.services.knowledge_proposals import accept_proposal as accept
    from wade.ui.console import console

    root, config = _knowledge_context()
    try:
        console.raw(accept(root, config, proposal_id).model_dump_json(indent=2))
    except (ValueError, OSError, RuntimeError) as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc


@proposal_app.command("retain")
def retain_proposal(proposal_id: str, note: str = typer.Option(..., "--note")) -> None:
    """Record an explicit pending disposition without changing claim authority."""
    _proposal_disposition(proposal_id, "retained", note)


@proposal_app.command("discard")
def discard_proposal(proposal_id: str, note: str = typer.Option(..., "--note")) -> None:
    """Record an auditable discard; keep the original proposal bytes."""
    _proposal_disposition(proposal_id, "discarded", note)


def _proposal_disposition(
    proposal_id: str, action: Literal["retained", "discarded"], note: str
) -> None:
    from wade.services.knowledge_proposals import disposition
    from wade.ui.console import console

    root, _ = _knowledge_context()
    try:
        console.raw(disposition(root, proposal_id, action, note).model_dump_json(indent=2))
    except (ValueError, OSError, RuntimeError) as exc:
        console.error(str(exc))
        raise typer.Exit(1) from exc
