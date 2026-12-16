"""Root CLI application — entry point, interactive menu, and subcommand registration."""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

import typer

import wade
from wade.config.loader import ConfigError
from wade.services.ai_resolution import LAUNCH_NETWORK_ACCESS

app = typer.Typer(
    name="wade",
    help="AI-agent-driven git workflow management CLI.",
    epilog="Shorthand: wade <N>  — start working on issue N (routes to implement or review).",
    no_args_is_help=False,
    invoke_without_command=True,
    add_completion=True,
)


def cli_main() -> None:
    """Console entrypoint — wraps ``app()`` to catch ConfigError gracefully."""
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        # Rewrite "wade 42 [flags]" → "wade smart-start 42 [flags]" so Typer
        # dispatches normally: the main callback runs (logging, update nag,
        # version banner) and any extra flags (--detach, --ai, etc.) are parsed.
        # smart-start detects PR state and routes to implement or review pr-comments.
        sys.argv = [sys.argv[0], "smart-start", *sys.argv[1:]]
    try:
        app()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


def version_callback(value: bool) -> None:
    if value:
        typer.echo(f"wade {wade.__version__}")
        raise typer.Exit()


def _argv_subcommand_path(argv: list[str]) -> list[str]:
    """Extract the invoked subcommand path after root-level options."""
    path: list[str] = []
    parsing_root_flags = True
    for token in argv[1:]:
        if parsing_root_flags and token in {"--verbose", "-v", "--version", "-V"}:
            continue
        if parsing_root_flags and token.startswith("-"):
            continue
        parsing_root_flags = False
        if token.startswith("-"):
            break
        path.append(token)
        if len(path) == 2:
            break
    return path


def _is_passthrough_subcommand(argv: list[str]) -> bool:
    """Return whether argv targets a passthrough command with exact output contracts."""
    path = _argv_subcommand_path(argv)
    # ``wade hook`` is invoked by AI tools as a PreToolUse/Stop hook — its stdout
    # is a machine-read decision payload, so the version banner and update nag
    # must stay off it regardless of the positional event argument.
    if path[:1] in (["hook"], ["submit"]):
        return True
    return path in (["shell-init"], ["knowledge", "get"])


def _should_print_version_banner(invoked_subcommand: str | None, argv: list[str]) -> bool:
    """Return whether startup should print the stderr version banner."""
    if invoked_subcommand is None:
        return False
    return not _is_passthrough_subcommand(argv)


def _should_register_update_hint(invoked_subcommand: str | None, argv: list[str]) -> bool:
    """Return whether startup should register the delayed update hint."""
    if invoked_subcommand in {
        "update",
        "park",
        "resume",
        "init",
        "repo",
        "activity",
        "import",
        "status",
        "stats",
        "ui",
        "today",
        "next",
        "standup",
        "link",
        "unlink",
    }:
        return False
    return not _is_passthrough_subcommand(argv)


@app.callback()
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        help="Print version and exit.",
        callback=version_callback,
        is_eager=True,
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        "-v",
        help="Enable verbose output.",
    ),
) -> None:
    """wade — AI-agent-driven git workflow management CLI."""
    import atexit

    from wade.utils.terminal import set_terminal_title
    from wade.utils.update_check import maybe_print_update_hint

    set_terminal_title("wade")

    # Always configure logging (defaults to ERROR level, stderr output).
    # Without this, structlog's default PrintLogger writes to stdout
    # and doesn't filter by level — polluting --json output.
    import wade.logging.setup as log_setup

    log_setup.configure(verbose=verbose)

    # Register background update nag — fires after command output, before shell prompt.
    if _should_register_update_hint(ctx.invoked_subcommand, sys.argv):
        atexit.register(maybe_print_update_hint, wade.__version__, ctx.invoked_subcommand)

    if ctx.invoked_subcommand is not None:
        if _should_print_version_banner(ctx.invoked_subcommand, sys.argv):
            from wade.ui.console import console

            console.err.print(f"  [dim]wade v{wade.__version__}[/]")
        return

    _interactive_main_menu()


def _interactive_main_menu() -> None:
    """Show the main interactive menu when wade is called with no args."""
    from wade.ui import prompts

    menu_items = [
        "Implement a task",
        "Address PR reviews",
        "Plan tasks with AI",
        "Create a new task",
        "List worktrees",
        "Show help",
    ]
    hints = [
        "implement / i",
        "review pr-comments / r",
        "plan / p",
        "task create",
        "worktree list",
        "--help",
    ]

    idx = prompts.menu(
        "What would you like to do?",
        menu_items,
        hints=hints,
        version=f"wade v{wade.__version__}",
    )

    if idx == 0:  # Implement task
        from wade.services.task_service import prompt_task_selection

        target = prompt_task_selection("Issue number")
        if target:
            from wade.services.implementation_service import start as do_start

            result = do_start(target=target)
            raise typer.Exit(0 if result.success else 1)
    elif idx == 1:  # Address reviews
        from wade.services.task_service import prompt_task_selection

        target = prompt_task_selection("Issue number")
        if target:
            from wade.services.review_service import start as do_review

            success = do_review(target=target)
            raise typer.Exit(0 if success else 1)
    elif idx == 2:  # Plan with AI
        from wade.services.plan_service import plan

        plan()
    elif idx == 3:  # Create task
        from wade.services.task_service import create_interactive

        create_interactive()
    elif idx == 4:  # List worktrees
        from wade.services.implementation_service import list_sessions

        list_sessions()
    elif idx == 5:  # Help
        typer.echo(app.info.help or "")
        raise typer.Exit(0)

    raise typer.Exit(0)


# --- Top-level commands ---

from wade.cli.autocomplete import (  # noqa: E402
    complete_ai_tools,
    complete_effort_levels,
    complete_models,
    complete_permission_modes,
)

# Shared Typer option for the autonomy/permission tier, reused across every
# command that already accepts --yolo (which stays as a back-compat alias for
# --permission-mode yolo). Defined once so no call site is missed.
_PERMISSION_MODE_OPT = typer.Option(
    None,
    "--permission-mode",
    help="Autonomy tier: default, accept-edits, auto, or yolo.",
    autocompletion=complete_permission_modes,
)

# Shared tri-state flag for the AI-runtime sandbox profile. ``--sandbox``
# confines the runtime to its own workspace sandbox; ``--no-sandbox`` launches it
# unrestricted so delegated child tools keep their own host credentials;
# omitted (None) defers to ``ai.<command>.sandbox``, then ``ai.sandbox``, then
# the unrestricted default. Orthogonal to --permission-mode: this moves the OS
# boundary, not the approval tier. Only tools with a sandbox toggle (codex,
# cursor) act on it; every other tool ignores it upstream.
_SANDBOX_OPT = typer.Option(
    None,
    "--sandbox/--no-sandbox",
    help="Confine the AI runtime to its sandbox (default: off — the runtime runs "
    "unrestricted so delegated tools keep host credentials). Overrides ai.sandbox.",
)


@app.command("plan", rich_help_panel="Workflow")
def plan_cmd(
    brief: str | None = typer.Argument(None, help="New project brief for a v2 plan."),
    base: str | None = typer.Option(None, "--base", help="Base branch for planned work."),
    recipe: str | None = typer.Option(None, "--recipe", help="Choose a planning recipe."),
    discuss: list[str] | None = typer.Option(  # noqa: B008
        None, "--discuss", help="Compare options in Comitia before planning. Repeat per option."
    ),
    files: list[Path] | None = typer.Option(  # noqa: B008
        None, "--from", help="PLAN.md or PLAN-<slug>.md. Repeat for a bundle."
    ),
    resume: str | None = typer.Option(None, "--resume", help="Continue a saved plan by ID."),
    publish: bool = typer.Option(False, "--publish", help="Confirm the reviewed task bundle once."),
    drafts: bool = typer.Option(
        False, "--drafts", help="Publish with empty draft PRs. No review requests."
    ),
    limit: int | None = typer.Option(
        None,
        "--publish-up-to",
        min=1,
        max=50,
        help="Include a bounded task publication in launch approval.",
    ),
    estimates: list[str] | None = typer.Option(  # noqa: B008
        None,
        "--estimate",
        help="Reassess a corrected plan estimate, e.g. PLAN.md=easy. Repeat per member.",
    ),
    preview: bool = typer.Option(False, "--preview", help="Inspect without starting a planner."),
    as_json: bool = typer.Option(False, "--json", help="Inspect the proposed or saved plan."),
    issue: str | None = typer.Option(None, "--issue", "-i", help="Plan an existing issue by ID."),
    recover: Path | None = typer.Option(  # noqa: B008
        None,
        "--recover",
        help="Revalidate and consume a retained completed planning worktree.",
    ),
    ai: str | None = typer.Option(
        None, "--ai", help="AI tool to use for planning.", autocompletion=complete_ai_tools
    ),
    model: str | None = typer.Option(
        None, "--model", help="AI model to use.", autocompletion=complete_models
    ),
    effort: str | None = typer.Option(
        None,
        "--effort",
        help="Reasoning effort level: low, medium, high, max.",
        autocompletion=complete_effort_levels,
    ),
    yolo: bool = typer.Option(
        False, "--yolo", help="Request native skip-approval mode and automate WADE confirmations."
    ),
    permission_mode: str | None = typer.Option(
        None,
        "--permission-mode",
        help="Native approvals: default, yolo, auto, or accept-edits where supported. "
        "Codex is collector-only.",
    ),
    sandbox: bool | None = typer.Option(
        None,
        "--sandbox/--no-sandbox",
        help="Require native confinement or unrestricted execution; unsupported requirements fail.",
    ),
    network_access: bool | None = typer.Option(
        None,
        "--network-access/--no-network-access",
        help="Require native network on/off; default adds no grant, not universal isolation.",
    ),
    approval_policy: str = typer.Option(
        "on-request",
        "--approval-policy",
        help="Collector-only approval policy: on-request, untrusted, or never.",
    ),
    trusted_dir: list[Path] | None = typer.Option(  # noqa: B008
        None, "--trusted-dir", help="Explicit native trusted directory; repeat as needed."
    ),
    timeout: int | None = typer.Option(
        None,
        "--timeout",
        help="Collector-only deadline: 1-3600 seconds (default: ai.plan.timeout or 600).",
    ),
    skill: list[str] | None = typer.Option(  # noqa: B008
        None, "--skill", help="WORK methodology skill ref. Repeat for an ordered binding."
    ),
    review_skill: list[str] | None = typer.Option(  # noqa: B008
        None, "--review-skill", help="Review methodology skill ref. Repeat for an ordered binding."
    ),
    refresh_skills: bool = typer.Option(
        False, "--refresh-skills", help="Explicitly replace a resumed session's frozen skills."
    ),
) -> None:
    """Plan a brief or an existing issue and review the proposal in your project."""
    from wade.config.loader import find_config_file, is_delivery_file

    project = find_config_file()
    if any(
        (
            brief,
            base,
            recipe,
            files,
            resume,
            preview,
            as_json,
            publish,
            drafts,
            limit,
            estimates,
            discuss,
        )
    ) or (project and is_delivery_file(project)):
        from wade.cli.planning import plan_v2

        if any(
            (
                ai,
                model,
                effort,
                recover,
                yolo,
                permission_mode,
                sandbox is not None,
                network_access is not None,
                approval_policy != "on-request",
                trusted_dir,
                timeout,
                skill,
                review_skill,
                refresh_skills,
            )
        ):
            raise typer.BadParameter("Choose tools and review settings in the project recipe.")
        plan_v2(
            brief or "",
            issue=issue,
            base=base,
            recipe=recipe,
            files=files or [],
            options=tuple(discuss or []),
            resume=resume,
            publish=publish or drafts or limit is not None,
            drafts=drafts,
            limit=limit,
            estimates=estimates or [],
            preview=preview,
            as_json=as_json,
        )
        return
    from wade.services.plan_service import plan as do_plan

    success = do_plan(
        ai_tool=ai,
        model=model,
        issue_id=issue,
        ai_explicit=ai is not None,
        model_explicit=model is not None,
        effort=effort,
        effort_explicit=effort is not None,
        yolo=yolo or None,
        permission_mode=permission_mode,
        sandbox=sandbox,
        work_skills=skill,
        review_skills=review_skill,
        refresh_skills=refresh_skills,
        network_access=network_access,
        approval_policy=approval_policy,
        trusted_dirs=trusted_dir,
        timeout=timeout,
        recover=recover,
    )
    raise typer.Exit(0 if success else 1)


@app.command("implement", rich_help_panel="Workflow")
def implement_cmd(
    target: str = typer.Argument(
        ..., help="Task ID (e.g. 42 or abc1234), or an explicit plan-file path (./plan.md)."
    ),
    ai: list[str] | None = typer.Option(  # noqa: B008
        None, "--ai", help="AI tool to use.", autocompletion=complete_ai_tools
    ),
    model: str | None = typer.Option(
        None, "--model", help="AI model to use.", autocompletion=complete_models
    ),
    effort: str | None = typer.Option(
        None,
        "--effort",
        help="Reasoning effort level: low, medium, high, max.",
        autocompletion=complete_effort_levels,
    ),
    detach: bool = typer.Option(False, "--detach", help="Launch AI in a new terminal."),
    cd_only: bool = typer.Option(
        False, "--cd", help="Create worktree and print path (no AI launch)."
    ),
    yolo: bool = typer.Option(False, "--yolo", help="Skip AI tool permission prompts."),
    permission_mode: str | None = _PERMISSION_MODE_OPT,
    sandbox: bool | None = _SANDBOX_OPT,
    chain: str | None = typer.Option(
        None, "--chain", hidden=True, help="Comma-separated issue IDs for sequential continuation."
    ),
    base: str | None = typer.Option(
        None,
        "--base",
        help="Base branch to branch from and merge into (retargets the draft PR). "
        "Overrides the plan-declared base; when omitted, inherits the existing "
        "draft PR's base, then falls back to the project's main branch.",
    ),
    skill: list[str] | None = typer.Option(  # noqa: B008
        None, "--skill", help="WORK methodology skill ref. Repeat for an ordered binding."
    ),
    review_skill: list[str] | None = typer.Option(  # noqa: B008
        None, "--review-skill", help="Review methodology skill ref. Repeat for an ordered binding."
    ),
    refresh_skills: bool = typer.Option(
        False, "--refresh-skills", help="Explicitly replace a resumed session's frozen skills."
    ),
    preview: bool = typer.Option(
        False, "--preview", help="Inspect the v2 delivery plan without launching."
    ),
    recipe: str | None = typer.Option(
        None, "--recipe", help="Override the project's recipe selection."
    ),
    use_brief: bool = typer.Option(
        False, "--use-brief", help="Use a precise brief without new planning."
    ),
    edit: bool = typer.Option(False, "--edit", help="Edit this run's recipe and optional actions."),
    as_json: bool = typer.Option(False, "--json", help="Show the resolved preview as JSON."),
) -> None:
    """Start an implementation session on an issue."""
    from wade.config.loader import find_config_file, is_delivery_file

    project = find_config_file()
    if (
        preview
        or recipe is not None
        or edit
        or use_brief
        or as_json
        or (project and is_delivery_file(project))
    ):
        from wade.cli.delivery import run_task

        if as_json and not preview:
            raise typer.BadParameter("Use --preview with --json to inspect a recipe.")
        if any(
            (
                ai,
                model,
                effort,
                detach,
                cd_only,
                yolo,
                permission_mode,
                sandbox is not None,
                chain,
                skill,
                review_skill,
                refresh_skills,
            )
        ):
            raise typer.BadParameter("Choose tools and review settings in the project recipe.")
        run_task(
            target,
            base=base,
            recipe=recipe,
            use_brief=use_brief,
            as_json=as_json,
            preview_only=preview,
            edit=edit,
        )
        return

    from wade.services.implementation_service import start as do_start
    from wade.ui import prompts
    from wade.ui.console import console

    selected_ai = prompts.resolve_ai_from_list(ai)

    # Parse chain into a list of remaining issue IDs
    chain_remaining = [s.strip() for s in chain.split(",") if s.strip()] if chain else []

    # For the first task in a chain, use --base if provided; subsequent tasks
    # use the previous task's branch_name automatically.
    current_base = base

    result = do_start(
        target=target,
        ai_tool=selected_ai,
        model=model,
        detach=detach,
        cd_only=cd_only,
        ai_explicit=selected_ai is not None,
        model_explicit=model is not None,
        effort=effort,
        effort_explicit=effort is not None,
        yolo=yolo or None,
        permission_mode=permission_mode,
        sandbox=sandbox,
        base_branch=current_base,
        work_skills=skill,
        review_skills=review_skill,
        refresh_skills=refresh_skills,
    )

    # Iterative chain continuation loop (stacked branches — no merge gate)
    while result.success and chain_remaining:
        next_issue = chain_remaining[0]
        rest = chain_remaining[1:]
        # The next task's base is the current task's branch
        next_base = result.branch_name
        if next_base is None:
            console.error("Cannot continue chain: previous step did not return a branch name.")
            raise typer.Exit(1)
        resume = ["wade", "implement", next_issue, "--base", next_base]
        if rest:
            resume.extend(["--chain", ",".join(rest)])

        console.empty()
        if not prompts.confirm(f"Start implementation of {next_issue}?", default=True):
            console.hint("Resume chain:")
            console.command(shlex.join(resume))
            break

        chain_remaining = rest
        current_base = next_base

        result = do_start(
            target=next_issue,
            ai_tool=selected_ai,
            model=model,
            detach=detach,
            cd_only=cd_only,
            ai_explicit=selected_ai is not None,
            model_explicit=model is not None,
            effort=effort,
            effort_explicit=effort is not None,
            yolo=yolo or None,
            permission_mode=permission_mode,
            sandbox=sandbox,
            base_branch=current_base,
            work_skills=skill,
            review_skills=review_skill,
            refresh_skills=refresh_skills,
        )

    raise typer.Exit(0 if result.success else 1)


_BATCH_NUMBERS = typer.Argument(None, help="Task IDs to work on (e.g. 42 43 or abc1234).")


@app.command("implement-batch", rich_help_panel="Workflow")
def implement_batch_cmd(
    numbers: list[str] | None = _BATCH_NUMBERS,
    ai: str | None = typer.Option(
        None, "--ai", help="AI tool to use.", autocompletion=complete_ai_tools
    ),
    model: str | None = typer.Option(
        None, "--model", help="AI model to use.", autocompletion=complete_models
    ),
    effort: str | None = typer.Option(
        None,
        "--effort",
        help="Reasoning effort level: low, medium, high, max.",
        autocompletion=complete_effort_levels,
    ),
    yolo: bool = typer.Option(False, "--yolo", help="Skip AI tool permission prompts."),
    permission_mode: str | None = _PERMISSION_MODE_OPT,
    sandbox: bool | None = _SANDBOX_OPT,
    skill: list[str] | None = typer.Option(  # noqa: B008
        None, "--skill", help="WORK methodology skill ref forwarded to every child session."
    ),
    review_skill: list[str] | None = typer.Option(  # noqa: B008
        None,
        "--review-skill",
        help="Review methodology skill ref forwarded to every child session.",
    ),
    refresh_skills: bool = typer.Option(
        False,
        "--refresh-skills",
        help="Explicitly refresh frozen bindings in resumed child sessions.",
    ),
) -> None:
    """Start parallel implementation sessions. [beta]"""
    from wade.services.implementation_service import batch as do_batch
    from wade.ui import prompts
    from wade.ui.console import console

    console.warn("Batch mode is in beta — please report issues.")
    console.empty()

    # Interactive picker if no numbers provided
    if not numbers and prompts.is_tty():
        from wade.services.task_service import prompt_multi_task_selection

        selected_ids = prompt_multi_task_selection("Select issues for batch work")
        if not selected_ids:
            console.error("No issues selected.")
            raise typer.Exit(1)

        issue_ids = selected_ids
    else:
        if not numbers:
            console.error("Provide at least one issue number.")
            raise typer.Exit(1)
        issue_ids = list(numbers)
    success = do_batch(
        issue_numbers=issue_ids,
        ai_tool=ai,
        model=model,
        ai_explicit=ai is not None,
        model_explicit=model is not None,
        effort=effort,
        effort_explicit=effort is not None,
        yolo=yolo or None,
        permission_mode=permission_mode,
        sandbox=sandbox,
        work_skills=skill,
        review_skills=review_skill,
        refresh_skills=refresh_skills,
    )
    raise typer.Exit(0 if success else 1)


@app.command("address-reviews", hidden=True)
def address_reviews_cmd(
    target: str = typer.Argument(..., help="Issue number."),
    ai: list[str] | None = typer.Option(  # noqa: B008
        None, "--ai", help="AI tool to use.", autocompletion=complete_ai_tools
    ),
    model: str | None = typer.Option(
        None, "--model", help="AI model to use.", autocompletion=complete_models
    ),
    effort: str | None = typer.Option(
        None,
        "--effort",
        help="Reasoning effort level: low, medium, high, max.",
        autocompletion=complete_effort_levels,
    ),
    detach: bool = typer.Option(False, "--detach", help="Launch AI in a new terminal."),
    yolo: bool = typer.Option(False, "--yolo", help="Skip AI tool permission prompts."),
    permission_mode: str | None = _PERMISSION_MODE_OPT,
    sandbox: bool | None = _SANDBOX_OPT,
    skill: list[str] | None = typer.Option(None, "--skill"),  # noqa: B008
    review_skill: list[str] | None = typer.Option(None, "--review-skill"),  # noqa: B008
    refresh_skills: bool = typer.Option(False, "--refresh-skills"),
) -> None:
    """Address PR review comments (hidden alias for review pr-comments)."""
    from wade.cli.review import review_pr_comments_cmd

    review_pr_comments_cmd(
        target=target,
        ai=ai,
        model=model,
        effort=effort,
        detach=detach,
        yolo=yolo,
        permission_mode=permission_mode,
        sandbox=sandbox,
        skill=skill,
        review_skill=review_skill,
        refresh_skills=refresh_skills,
    )


@app.command("cd", rich_help_panel="Workflow")
def cd_cmd(
    target: str = typer.Argument(..., help="Issue number or worktree name."),
) -> None:
    """Navigate to a worktree (requires shell integration)."""
    from wade.services.implementation_service import find_worktree_path
    from wade.services.implementation_service import start as do_start

    path = find_worktree_path(target)
    if path:
        typer.echo(str(path))
        raise typer.Exit(0)

    # Worktree doesn't exist — create it (cd_only mode, no AI launch)
    result = do_start(target=target, cd_only=True)
    raise typer.Exit(0 if result.success else 1)


@app.command("smart-start", hidden=True)
def smart_start_cmd(
    target: str = typer.Argument(..., help="Issue number."),
    ai: list[str] | None = typer.Option(  # noqa: B008
        None, "--ai", help="AI tool to use.", autocompletion=complete_ai_tools
    ),
    model: str | None = typer.Option(
        None, "--model", help="AI model to use.", autocompletion=complete_models
    ),
    effort: str | None = typer.Option(
        None,
        "--effort",
        help="Reasoning effort level: low, medium, high, max.",
        autocompletion=complete_effort_levels,
    ),
    detach: bool = typer.Option(False, "--detach", help="Launch AI in a new terminal."),
    cd_only: bool = typer.Option(
        False, "--cd", help="Create worktree and print path (no AI launch)."
    ),
    yolo: bool = typer.Option(False, "--yolo", help="Skip AI tool permission prompts."),
    permission_mode: str | None = _PERMISSION_MODE_OPT,
    sandbox: bool | None = _SANDBOX_OPT,
) -> None:
    """Internal dispatch for `wade <N>` — routes to implement or review pr-comments.

    Note: does not support --chain. Chain continuation is a CLI-layer concern
    available only on `wade implement` / `wade i`.
    """
    from wade.services.smart_start import smart_start
    from wade.ui import prompts

    selected_ai = prompts.resolve_ai_from_list(ai)

    success = smart_start(
        target=target,
        ai_tool=selected_ai,
        model=model,
        detach=detach,
        cd_only=cd_only,
        ai_explicit=selected_ai is not None,
        model_explicit=model is not None,
        effort=effort,
        effort_explicit=effort is not None,
        yolo=yolo or None,
        permission_mode=permission_mode,
        sandbox=sandbox,
    )
    raise typer.Exit(0 if success else 1)


# --- Hidden short aliases ---


@app.command("p", hidden=True)
def plan_alias(
    issue: str | None = typer.Option(None, "--issue", "-i", help="Plan an existing issue by ID."),
    recover: Path | None = typer.Option(None, "--recover"),  # noqa: B008
    ai: str | None = typer.Option(
        None, "--ai", help="AI tool to use for planning.", autocompletion=complete_ai_tools
    ),
    model: str | None = typer.Option(
        None, "--model", help="AI model to use.", autocompletion=complete_models
    ),
    effort: str | None = typer.Option(
        None,
        "--effort",
        help="Reasoning effort level: low, medium, high, max.",
        autocompletion=complete_effort_levels,
    ),
    yolo: bool = typer.Option(False, "--yolo", help="Skip AI tool permission prompts."),
    permission_mode: str | None = _PERMISSION_MODE_OPT,
    sandbox: bool | None = _SANDBOX_OPT,
    skill: list[str] | None = typer.Option(None, "--skill"),  # noqa: B008
    review_skill: list[str] | None = typer.Option(None, "--review-skill"),  # noqa: B008
    refresh_skills: bool = typer.Option(False, "--refresh-skills"),
) -> None:
    """Alias for plan."""
    from wade.services.plan_service import plan as do_plan

    success = do_plan(
        ai_tool=ai,
        model=model,
        issue_id=issue,
        ai_explicit=ai is not None,
        model_explicit=model is not None,
        effort=effort,
        effort_explicit=effort is not None,
        yolo=yolo or None,
        permission_mode=permission_mode,
        sandbox=sandbox,
        work_skills=skill,
        review_skills=review_skill,
        refresh_skills=refresh_skills,
        recover=recover,
        # The short alias preserves the retired collector launch default, but
        # must not turn it into an unsupported native-terminal requirement.
        network_access=None,
        collector_network_access=None if recover is not None else LAUNCH_NETWORK_ACCESS,
        approval_policy="on-request",
        trusted_dirs=None,
        timeout=None,
    )
    raise typer.Exit(0 if success else 1)


@app.command("i", hidden=True)
def implement_alias(
    target: str = typer.Argument(..., help="Issue number."),
    ai: list[str] | None = typer.Option(  # noqa: B008
        None, "--ai", help="AI tool to use.", autocompletion=complete_ai_tools
    ),
    model: str | None = typer.Option(
        None, "--model", help="AI model to use.", autocompletion=complete_models
    ),
    effort: str | None = typer.Option(
        None,
        "--effort",
        help="Reasoning effort level: low, medium, high, max.",
        autocompletion=complete_effort_levels,
    ),
    detach: bool = typer.Option(False, "--detach", help="Launch AI in a new terminal."),
    cd_only: bool = typer.Option(
        False, "--cd", help="Create worktree and print path (no AI launch)."
    ),
    yolo: bool = typer.Option(False, "--yolo", help="Skip AI tool permission prompts."),
    permission_mode: str | None = _PERMISSION_MODE_OPT,
    sandbox: bool | None = _SANDBOX_OPT,
    chain: str | None = typer.Option(
        None, "--chain", hidden=True, help="Comma-separated issue IDs for sequential continuation."
    ),
    base: str | None = typer.Option(
        None,
        "--base",
        help="Base branch to branch from and merge into (retargets the draft PR). "
        "Overrides the plan-declared base; when omitted, inherits the existing "
        "draft PR's base, then falls back to the project's main branch.",
    ),
    skill: list[str] | None = typer.Option(None, "--skill"),  # noqa: B008
    review_skill: list[str] | None = typer.Option(None, "--review-skill"),  # noqa: B008
    refresh_skills: bool = typer.Option(False, "--refresh-skills"),
    preview: bool = typer.Option(False, "--preview"),
    recipe: str | None = typer.Option(None, "--recipe"),
    use_brief: bool = typer.Option(False, "--use-brief"),
    edit: bool = typer.Option(False, "--edit"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Alias for implement."""
    implement_cmd(
        target=target,
        ai=ai,
        model=model,
        effort=effort,
        detach=detach,
        cd_only=cd_only,
        yolo=yolo,
        permission_mode=permission_mode,
        sandbox=sandbox,
        chain=chain,
        base=base,
        skill=skill,
        review_skill=review_skill,
        refresh_skills=refresh_skills,
        preview=preview,
        edit=edit,
        recipe=recipe,
        use_brief=use_brief,
        as_json=as_json,
    )


@app.command("r", hidden=True)
def reviews_alias(
    target: str = typer.Argument(..., help="Issue number."),
    ai: list[str] | None = typer.Option(  # noqa: B008
        None, "--ai", help="AI tool to use.", autocompletion=complete_ai_tools
    ),
    model: str | None = typer.Option(
        None, "--model", help="AI model to use.", autocompletion=complete_models
    ),
    effort: str | None = typer.Option(
        None,
        "--effort",
        help="Reasoning effort level: low, medium, high, max.",
        autocompletion=complete_effort_levels,
    ),
    detach: bool = typer.Option(False, "--detach", help="Launch AI in a new terminal."),
    yolo: bool = typer.Option(False, "--yolo", help="Skip AI tool permission prompts."),
    permission_mode: str | None = _PERMISSION_MODE_OPT,
    sandbox: bool | None = _SANDBOX_OPT,
    skill: list[str] | None = typer.Option(None, "--skill"),  # noqa: B008
    review_skill: list[str] | None = typer.Option(None, "--review-skill"),  # noqa: B008
    refresh_skills: bool = typer.Option(False, "--refresh-skills"),
) -> None:
    """Alias for review pr-comments."""
    from wade.cli.review import review_pr_comments_cmd

    review_pr_comments_cmd(
        target=target,
        ai=ai,
        model=model,
        effort=effort,
        detach=detach,
        yolo=yolo,
        permission_mode=permission_mode,
        sandbox=sandbox,
        skill=skill,
        review_skill=review_skill,
        refresh_skills=refresh_skills,
    )


# --- Register subcommand groups ---

from wade.cli.activity import activity_app, import_app, repo_app  # noqa: E402
from wade.cli.admin import admin_app  # noqa: E402
from wade.cli.cockpit import ui_cmd  # noqa: E402
from wade.cli.continuity import park_cmd, resume_cmd  # noqa: E402
from wade.cli.daily import (  # noqa: E402
    calendar_app,
    day_plan_cmd,
    link_cmd,
    next_cmd,
    standup_cmd,
    status_cmd,
    today_cmd,
    unlink_cmd,
    week_plan_cmd,
)
from wade.cli.delivery import adopt_cmd, submit_cmd  # noqa: E402
from wade.cli.deps_session import deps_session_app  # noqa: E402
from wade.cli.feedback import feedback_cmd  # noqa: E402
from wade.cli.hook import hook_command  # noqa: E402
from wade.cli.implementation_session import implementation_session_app  # noqa: E402
from wade.cli.knowledge import knowledge_app  # noqa: E402
from wade.cli.plan_session import plan_session_app  # noqa: E402
from wade.cli.project import project_app  # noqa: E402
from wade.cli.published import merge_cmd, review_pr_cmd  # noqa: E402
from wade.cli.review import review_app  # noqa: E402
from wade.cli.review_pr_comments_session import review_pr_comments_session_app  # noqa: E402
from wade.cli.scope_check import scope_check_cmd  # noqa: E402
from wade.cli.session import session_app  # noqa: E402
from wade.cli.skills import skills_app  # noqa: E402
from wade.cli.stats import stats_cmd  # noqa: E402
from wade.cli.task import task_app  # noqa: E402
from wade.cli.worktree import worktree_app  # noqa: E402

app.add_typer(
    task_app,
    name="task",
    help="Manage GitHub Issues (create, list, read, update, close, deps).",
    rich_help_panel="Task Management",
)
app.add_typer(task_app, name="tasks", hidden=True)  # alias
app.add_typer(project_app, name="project", rich_help_panel="Task Management")
app.add_typer(repo_app, name="repo", rich_help_panel="Daily work")
app.add_typer(activity_app, name="activity", rich_help_panel="Daily work")
app.add_typer(import_app, name="import", rich_help_panel="Daily work")
app.command("submit", hidden=True)(submit_cmd)
app.command("feedback", rich_help_panel="Daily work")(feedback_cmd)
app.command("merge", rich_help_panel="Workflow")(merge_cmd)
review_app.command("pr")(review_pr_cmd)
app.command("park", rich_help_panel="Daily work")(park_cmd)
app.command("resume", rich_help_panel="Daily work")(resume_cmd)
app.command("scope-check", rich_help_panel="Daily work")(scope_check_cmd)
app.command("adopt", rich_help_panel="Workflow")(adopt_cmd)
app.command("link", rich_help_panel="Daily work")(link_cmd)
app.command("unlink", rich_help_panel="Daily work")(unlink_cmd)
app.command("status", rich_help_panel="Daily work")(status_cmd)
app.command("today", rich_help_panel="Daily work")(today_cmd)
app.command("stats", rich_help_panel="Daily work")(stats_cmd)
app.command("ui", rich_help_panel="Daily work")(ui_cmd)
app.command("next", rich_help_panel="Daily work")(next_cmd)
app.command("day-plan", rich_help_panel="Daily work")(day_plan_cmd)
app.command("week-plan", rich_help_panel="Daily work")(week_plan_cmd)
app.add_typer(calendar_app, name="calendar", rich_help_panel="Daily work")
app.command("standup", rich_help_panel="Daily work")(standup_cmd)
app.add_typer(
    worktree_app,
    name="worktree",
    help="Manage worktrees (list, remove, cd).",
    rich_help_panel="Worktree Management",
)

app.add_typer(
    plan_session_app,
    name="plan-session",
    help="Plan session commands (done).",
    rich_help_panel="AI Session — Plan",
)
app.add_typer(
    deps_session_app,
    name="deps-session",
    help="Dependency-analysis session commands (check).",
    rich_help_panel="AI Session — Dependencies",
)
app.add_typer(
    implementation_session_app,
    name="implementation-session",
    help="Implementation session commands (check, docs, sync, done).",
    rich_help_panel="AI Session — Implementation",
)
app.add_typer(
    review_pr_comments_session_app,
    name="review-pr-comments-session",
    help="PR comment review session commands (check, docs, sync, done, fetch, resolve).",
    rich_help_panel="AI Session — Review PR Comments",
)
app.add_typer(
    review_pr_comments_session_app,
    name="address-reviews-session",
    hidden=True,
)
app.add_typer(
    review_app,
    name="review",
    help="AI-powered review commands (plan, implementation, pr-comments).",
    rich_help_panel="Review",
)
app.add_typer(
    knowledge_app,
    name="knowledge",
    help="Project knowledge management.",
    rich_help_panel="Knowledge",
)
app.add_typer(
    skills_app,
    name="skills",
    help="Inspect dynamic Agent Skill discovery and bindings.",
    rich_help_panel="Setup",
)
app.add_typer(
    session_app,
    name="session",
    help="Inspect or refresh the active WADE session bundle.",
    rich_help_panel="AI Session",
)

# ``wade hook`` — hidden write-guard entry point invoked by AI tools' hooks.
# ``ignore_unknown_options`` + ``allow_extra_args`` route every token after
# ``hook`` into ``ctx.args`` verbatim (even malformed ones like ``--timeout nope``)
# so ``hook_command`` can forward them to the lean ``wade-hook`` parser instead of
# letting Click reject them with a usage error — see :mod:`wade.cli.hook`.
app.command(
    "hook",
    hidden=True,
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)(hook_command)

# Admin commands are registered directly on the root app
for command in admin_app.registered_commands:
    command.rich_help_panel = "Setup"
    app.registered_commands.append(command)
