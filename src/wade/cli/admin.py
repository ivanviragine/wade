"""Admin commands — init, check-config, shell-init."""

from __future__ import annotations

import os
import shlex
from pathlib import Path
from typing import Annotated

import typer
from crossby.models.ai import AIToolID

from wade.cli.prerequisites import Accounts, CheckJSON, CheckOnly, show_checks
from wade.config.loader import find_config_file
from wade.models.config import ProviderID

admin_app = typer.Typer()


@admin_app.command()
def init(
    ai: Annotated[AIToolID | None, typer.Option("--ai", help="Default coding tool.")] = None,
    base: str | None = typer.Option(None, "--base", help="Project branch for new PRs."),
    provider: Annotated[ProviderID | None, typer.Option("--provider", help="Task tracker.")] = None,
    team_id: str | None = typer.Option(None, "--team-id", help="ClickUp workspace ID."),
    list_id: str | None = typer.Option(None, "--list-id", help="ClickUp list ID."),
    check: Annotated[
        list[str] | None, typer.Option("--check", help="Repeat for each check command.")
    ] = None,
    check_only: CheckOnly = False,
    accounts: Accounts = False,
    as_json: CheckJSON = False,
    draft: bool = typer.Option(
        False, "--yes", "-y", help="Write a draft without granting approval."
    ),
) -> None:
    """Propose or confirm fresh settings from the primary Git checkout."""
    from wade.services.project_setup import SETUP_ERRORS, propose, save_setup
    from wade.ui.console import literal

    show_checks(Path.cwd(), check_only=check_only, accounts=accounts, as_json=as_json, ai=ai)
    checks = tuple(check or ())
    try:
        setup = propose(
            Path.cwd(),
            ai=ai,
            base=base,
            provider=provider,
            checks=checks,
            team_id=team_id,
            list_id=list_id,
        )
        typer.echo(f"Project  {literal(str(setup.root))}")
        typer.echo(
            f"Default branch  {literal(setup.default_branch or 'verify on origin before starting')}"
        )
        for hint in setup.hints:
            typer.echo(hint)
        typer.echo("\n".join(literal(line) for line in setup.content.decode().split("\n")))
        command = ["wade", "init"]
        for option, value in (
            ("--ai", ai),
            ("--base", base),
            ("--provider", provider),
            ("--team-id", team_id),
            ("--list-id", list_id),
        ):
            if value:
                command.extend((option, str(value)))
        for item in checks:
            command.extend(("--check", item))
        if not save_setup(setup, draft_only=draft, continuation=shlex.join(command)):
            typer.echo("Setup cancelled. No changes made.")
            raise typer.Exit(1)
    except SETUP_ERRORS as exc:
        typer.echo(literal(str(exc)), err=True)
        raise typer.Exit(1) from None
    if draft:
        typer.echo("Local .wade.yml only. Run wade init in a terminal to approve the first run.")
    else:
        typer.echo("Approved this .wade.yml for first use. No files were committed.")
    typer.echo("Track work across coding tools with wade repo add . (optional, local only).")


@admin_app.command("check-config")
def check_config() -> None:
    """Check the local file without changing or approving it."""
    from wade.services import project_setup

    path = find_config_file(Path.cwd())
    if not path:
        typer.echo("CONFIG_NOT_FOUND")
        typer.echo("Run wade init in the primary checkout to set up delivery.", err=True)
        raise typer.Exit(1)
    try:
        project_setup.check_local(path.parent)
    except project_setup.SETUP_ERRORS as exc:
        typer.echo(f"INVALID_CONFIG\npath={path}\nerror: {exc}")
        raise typer.Exit(3) from None
    typer.echo(f"VALID_CONFIG\npath={path}")


@admin_app.command("shell-init")
def shell_init(
    shell: str | None = typer.Option(None, "--shell", help="Target shell: bash, zsh, fish"),
) -> None:
    """Output a shell function wrapper for eval.

    Usage: eval "$(wade shell-init)"

    The Problem: When you run 'wade cd <n>' or 'wade worktree cd <n>',
    the command runs in a subprocess and prints a directory path. But a
    subprocess cannot change your shell's working directory — only the
    shell itself can do that with the 'cd' builtin.

    The Solution: This outputs a shell function that intercepts
    'wade cd' and 'wade worktree cd' calls and performs the actual 'cd'
    in your shell, so you end up in the worktree directory instead of
    staying put.

    Without this, 'wade cd 5' just prints a path. With it, you'll
    actually change into the worktree.
    """
    # Detect shell from --shell flag or SHELL env var
    shell_env: str = os.environ.get("SHELL", "/bin/bash")
    detected: str = shell if shell else shell_env
    # Print the shell function to stdout — no Rich formatting
    if "fish" in detected:
        print("""\
function wade
  if test (count $argv) -ge 1; and test "$argv[1]" = "cd"
    set -l dir (command wade cd $argv[2..])
    and builtin cd $dir
  else if test (count $argv) -ge 2; and test "$argv[1]" = "worktree"; and test "$argv[2]" = "cd"
    set -l dir (command wade worktree cd $argv[3..])
    and builtin cd $dir
  else
    command wade $argv
  end
end""")
    else:
        print("""\
wade() {
  if [[ "${1:-}" == "cd" ]]; then
    local __p
    __p=$(command wade cd "${@:2}") && cd "$__p"
    return $?
  elif [[ "${1:-}" == "worktree" && "${2:-}" == "cd" ]]; then
    local __p
    __p=$(command wade worktree cd "${@:3}") && cd "$__p"
    return $?
  fi
  command wade "$@"
}""")
    raise typer.Exit(0)
