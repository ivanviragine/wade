# Set up WADE

[Install](#install-the-published-release) · [Check this machine](#check-this-machine) · [Track a repository](#start-in-a-git-repository) · [Choose how to use AI](#choose-how-to-use-ai) · [Set up a delivery](#set-up-a-delivery)

[Copy the suite install prompt](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#install-with-an-assistant) · [AI CLI downloads and sign-in commands](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#choose-an-ai-cli)

For a single AI agent, [Codex CLI](https://github.com/openai/codex#installing-and-running-codex-cli)
and [Claude Code](https://code.claude.com/docs/en/quickstart) are two options.
Use an account with access to the model you choose.

This guide covers WADE 2.x. If you use v1, [finish your active sessions
before upgrading](upgrading.md).

## Install the published release

Use **macOS or Linux**, Python 3.11+ and Git with worktree support.
WADE needs a writable home directory and access to the checkout’s Git
directory. CI runs on Ubuntu with Python 3.11–3.13. Native Windows lacks
the POSIX file operations and locks used for registration, jobs and delivery.
WSL is unverified. If you try it, keep WADE, Git, your checkout, coding tools
and their sign-ins together inside Linux.

Use [uv](https://docs.astral.sh/uv/) outside any project virtual environment.
WADE installs the Crossby library automatically. You can start with no
AI tool, GitHub account or browser.

```bash
uv tool install wade-cli
wade --version
```

For updates within v2, run `uv tool upgrade wade-cli`. If `wade` is missing
or shows an unexpected version, compare `command -v wade` with `uv tool dir --bin`.
Run `export PATH="$(uv tool dir --bin):$PATH"` and check `wade --version` again.
From a source checkout, [`./install.sh`](../install.sh)
can bootstrap uv and install the PyPI package. To run the checkout itself,
use the [development setup](../CONTRIBUTING.md#development-setup).

## Check this machine

Run either inspection without making a draft, registering the checkout or
installing shortcuts. Add `--json` to either command for a machine-readable report.

```bash
wade init --check-only --ai codex
wade repo add . --check-only
```

WADE also shows the Crossby report before normal setup. In **Settings → Repository**,
choose **Check prerequisites** to inspect the selected default. A completed
inspection can show blocked features and still exit successfully. Local work
can continue without a signed-in CLI. `--check COMMAND` still adds a project
verification command.

To query supported AI accounts and GitHub, opt in with
`wade init --check-only --accounts`. The check sends no model prompt.
An unknown account state needs manual verification. The report does not
verify permissions, access to every selected model or project-specific checks.
If checks are unavailable, update Crossby **inside WADE’s environment**.
WADE 2.9.0 and later include these checks. For a standalone uv install,
run `uv tool upgrade wade-cli`.

Routine setup checks for executables on `PATH`. The explicit check also
runs `--version` on AI clients, which can initialize their local caches.

With [the full suite](https://github.com/ivanviragine/crossby#set-up-all-four-tools)
installed, preview project skill installation with
`crossby setup --suite --tool codex --check`. Replace `--check` with `--yes`
to install. Add `--register-wade` to review personal registration in the
terminal. Project delivery approval remains separate.

## Start in a Git repository

To [track local work](guide.md#track-everyday-work-across-tools)
without project setup or an AI session, review and confirm the registration
in your terminal. Set Git’s `user.email` for commit attribution.

```bash
wade repo add . --no-hooks
wade repo list
wade today --offline
wade ask --json --offline
```

`--no-hooks` skips activity hooks for this repository. The registration
can still install personal skills in detected Claude Code, Codex and Cursor
profiles. Review the paths before confirming. Reload your tool and allow it
to run the pinned WADE command. For a new registration, `wade repo add .` enables
hooks by default. Use `wade repo add . --hooks` to enable them later,
then approve the hooks in the host.

## Choose how to use AI

| Workflow | What you need |
| --- | --- |
| Personal skills | An active session in a supported host with local command access. The Ask shortcut reads `wade ask --json` in that session. It needs no second AI CLI or running cockpit. |
| `wade ui --offline` | A browser that can reach the local server. Use `--no-open` to print the private link without opening a browser. Local views work without AI. Start `wade ui` online for chat and delivery. |
| `wade ask` | One interactive CLI on `PATH` with working model access. Run `wade config ask` to list available choices. The **Ask WADE** drawer, setup chat and comment suggestions require Claude Code or Codex. |
| Managed delivery | Every selected planner, writer, reviewer and helper must be available with access to its model. One compatible CLI can cover multiple roles. WADE’s structured assessment requires Claude Code (`claude`), Codex (`codex`) or Antigravity CLI (`agy`), even when the writer handles it. |

Browser jobs need POSIX pseudo-terminals. The page can ask for
approval even if the server started without an interactive terminal.
Keep its private link to yourself.

A tool can appear in the list while signed out. In the same environment
that runs WADE, open each selected CLI, sign in or configure its credentials
and try a small request with the selected model. A real request may incur
usage charges. For external reviews, install the selected runner separately
(`uv tool install comitia` or `uv tool install magoo-pr`) and check the
tools in its review profile. A Comitia plan review needs a findings recipe
without human participants or Delphi voting. A Magoo review still leaves
WADE's own assessment in place.

## Set up a delivery

In the primary checkout, [configure the project](guide.md#set-up-and-preview-a-v2-task)
with `wade init` or **Settings** in `wade ui`. Personal registration is
optional. If automatic detection finds no suitable tool, you can still
draft settings with `wade init --ai codex --yes` in a new project.
For your own work, WADE 2.8.2 reads the primary checkout’s
`version: 3` settings, including local edits. Other authors’ PRs use
their base settings.

`wade check-config` validates the local file. `wade implement 42 --preview`
reads the target branch from `origin` and the task from its tracker.
Replace `42` with a real task ID. Neither check proves AI sign-in.

- **GitHub issues and PRs** require [GitHub CLI](https://cli.github.com/).
  Check `gh auth status` for the target host and sign in with `gh auth login`
  if needed.
- **ClickUp** needs a team ID, list ID and token in `CLICKUP_API_TOKEN`
  or the configured environment variable.
- **Markdown** reads tasks from a local file such as `ISSUES.md`. It needs
  no tracker account.
- **Managed implementation** needs a GitHub `origin` and authenticated
  `gh` even for ClickUp or Markdown tasks. In WADE 2.8.2, read access
  to GitHub is enough to start.
  Publishing needs Git push credentials and GitHub write access. Configure
  your Git identity and install the dependencies for the project’s checks.
