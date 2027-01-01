# WADE — Workflow for AI-Driven Engineering

<p align="center">
  <img src="https://raw.githubusercontent.com/ivanviragine/wade/main/assets/wade.png" alt="WADE" width="250" />
</p>

**Keep track of work across coding tools and turn a task into a reviewed pull request.**

WADE can show you what changed yesterday, remember where you stopped and
connect an existing branch to an issue. When you want a coding agent to take
a task, preview the plan, tools, review rounds and target branch before it starts.

- [Install WADE](#installation) or [upgrade from v1](#upgrade-from-v1)
- [Track work across Claude Code, Codex and Cursor](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#track-everyday-work-across-tools)
- [Ask WADE what to work on](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#ask-wade-what-to-work-on)
- [Configure a project](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#set-up-and-preview-a-v2-task), [choose a recipe](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#choose-a-v2-recipe) and [set project methods](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#choose-project-methods)
- [Deliver a change](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#deliver-a-change-with-v2) or [adopt a branch](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#deliver-work-you-already-started)
- [Inspect a PR and merge](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#review-and-merge-a-published-pr)
- [Open the cockpit](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#open-the-local-cockpit), [plan your day](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#fit-work-into-your-day) and [see outcomes](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#compare-delivery-outcomes)

## Installation

[Copy the suite install prompt](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#install-with-an-assistant) · [AI CLI downloads and sign-in commands](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#choose-an-ai-cli)

<details>
<summary>Ask a coding assistant to install WADE</summary>

```text
Set up WADE for this project. Check my platform, existing tools and PATH.
If missing, show the plan and ask before running this command.
uv tool install wade-cli
Verify wade --version and check its help for available setup checks.
If my workflow needs AI, help me choose one supported CLI and show its
official install command. Let me sign in privately. Ask before changing
project files, enabling hooks, querying accounts or making model calls.
```

</details>

For a single AI agent, [Codex CLI](https://github.com/openai/codex#installing-and-running-codex-cli)
and [Claude Code](https://code.claude.com/docs/en/quickstart) are two options.
Use an account with access to the model you choose.

This guide covers WADE 2.x. If you use v1, [finish your active sessions
before upgrading](#upgrade-from-v1).

### Install the published release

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
From a source checkout, [`./install.sh`](https://github.com/ivanviragine/wade/blob/main/install.sh)
can bootstrap uv and install the PyPI package. To run the checkout itself,
use the [development setup](#development).

### Check this machine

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

### Start in a Git repository

To [track local work](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#track-everyday-work-across-tools)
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

### Choose how to use AI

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

### Set up a delivery

In the primary checkout, [configure the project](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#set-up-and-preview-a-v2-task)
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

### Upgrade from v1

1. Run `wade worktree list` with your [v1 installation](https://github.com/ivanviragine/wade/blob/v1.11.0/README.md)
   and finish active sessions there. WADE v2 cannot resume them. An
   in-place upgrade removes the `wade-hook` executable used by v1 worktrees.
   To keep using them, try v2 in a [separate clone and environment](#development).
2. Run `uv tool upgrade wade-cli`. If you pinned an exact v1 version,
   replace the pin with `uv tool install 'wade-cli>=2,<3'`. For other
   installation methods, upgrade `wade-cli` with the original package
   manager. Verify that `wade --version` reports 2.x.
3. For managed delivery, move the old `.wade.yml` to a safe place outside
   the checkout. Run `wade init` in the primary checkout to create a fresh
   `version: 3` file. Review the tracker, models and checks, then run
   `wade check-config`. Changing the version number alone does not migrate
   the settings.
4. If the target branch already contains a v1 file, land the replacement
   there through your usual Git review process **before** starting a v2
   delivery. A valid local file cannot bypass a legacy file on the target.

To use the personal skill and activity hooks, [register each clone](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#track-everyday-work-across-tools)
with the installation you plan to keep. [Importing DALE history](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#bring-over-a-dale-history)
is optional.

## Commands

### Commands you run

| Goal | Start here |
| --- | --- |
| Configure a repository, tracker, models and reviews | `wade ui` → **Settings** |
| Track a repository you work on by hand | `wade repo add . --as payments` then `wade today` |
| Connect existing work to a task | `wade link PAY-142` |
| Start working in this conversation and checkout | `wade start PAY-142` |
| Inspect work on a specific day | `wade standup --date 2026-12-14` |
| Find where you left off on a PR | `wade resume --pr 107 --json` |
| Prepare a standup | `wade standup` |
| Compare priorities across repositories | `wade ask "Who can I unblock before lunch?"` |
| [See one group of repositories](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#group-repositories-into-projects) | `wade today --project Payments` |
| Capture a task as you work | **Ask WADE** on any page or “file a bug for this” in your coding tool |
| [Assign a ClickUp task](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#assign-clickup-tasks) | `wade task create --title "Fix retries" --assignee me` or `wade task update PAY-142 --assignee 123 --remove-assignee me` |
| Start with a small issue | `wade implement 42 --preview` then `wade 42` |
| Investigate first | `wade plan --issue 42` |
| Choose tools or adjust reviews | `wade implement 42 --edit` |
| Find work in a different checkout | `wade worktree list` then `wade cd 42` |
| Check progress without a network request | `wade today --offline` |
| [Inspect project methods](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#choose-project-methods) | `wade skills list` then `wade skills check` |
| Check PR reviews | `wade review pr --pr 107` |

Use `--help` on a command for its options. A bare number starts a task
with `implement`. Pass opaque IDs explicitly, as in `wade implement PAY-142`.
A PR number always takes `--pr`. `wade p` and `wade i` abbreviate `plan`
and `implement`.

### Base branch

For a group of PRs that should land together, create a shared branch on
`origin` first. Set `project.base_branch` to its name in the project's
`.wade.yml`. The selection order for a new delivery is `--base`, the
accepted plan's target, the project setting and finally the repository
default branch. For example, a task PR merged into `feature/checkout`
can finish its own issue. The parent feature and the final PR to the
default branch stay separate.

### Ask about a worktree

Open the checkout in **Today** and choose **Ask WADE**. Review the folder
and page details before choosing **Start terminal**. The assistant runs
with its normal permissions, hooks and project instructions. To
[create a task](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#create-a-task-from-chat),
ask for a draft and review its contents and destination before approving.

**Tasks** remembers your Ownership choice and shows linked work as **In progress**
or **Parked**. Choose **Open in Today** to continue on the same branch.
Use **Hide panel** to switch jobs without ending the tool. Reopen a job
from **Running** to return to its terminal or unfinished answer in this tab.
Reloading clears unsent answers.

### Reviews in Today

Run `wade ui` in your terminal and open **Today**. Choose **Preview in Magoo**
on a review request to verify the PR and see the panel before opening Magoo.
Expand **Local reviews** to check a repository for unposted drafts and
Comitia turns. Both actions are read-only.

In **Settings**, choose a Comitia findings profile for plan review. If you
have only one tool installed, recent Comitia releases offer `plan-claude`,
`plan-codex` and `plan-antigravity`. WADE keeps the panel you choose.

## User guide

The [full guide](https://github.com/ivanviragine/wade/blob/main/docs/guide.md) covers setup, planning, delivery and recovery.

- [Set personal defaults](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#personal-defaults-and-repository-settings) and [build a recipe](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#build-a-recipe-in-the-browser)
- [Compare approaches with Comitia](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#compare-approaches-and-review-a-plan-with-comitia) and [review code with Magoo](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#review-code-with-magoo)
- [Use WADE inside your coding tool](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#use-wade-inside-your-coding-tool) and [resume local work](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#park-and-resume-local-work)
- [Use ClickUp](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#clickup-provider), [Markdown](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#markdown-provider) or [GitHub Projects](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#github-projects-v2)
- [Configure reviews and bot triggers](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#reviews--bot-triggers) and [choose when tasks move](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#choose-when-to-move-tasks)

## Development

Use a dedicated clone to run WADE from source alongside an installed release.

```bash
git clone https://github.com/ivanviragine/wade.git
cd wade
uv sync --locked --all-extras
.venv/bin/wade check-config
source .venv/bin/activate
wade --version
wade start --help
```

Keep the environment active when switching to a test repository. Hooks
and skills record the installation that registered the checkout. Check
the paths in the `wade repo add` preview before confirming.

See the [contributor guide](https://github.com/ivanviragine/wade/blob/main/CONTRIBUTING.md),
[testing guide](https://github.com/ivanviragine/wade/blob/main/docs/dev/testing.md)
and [architecture](https://github.com/ivanviragine/wade/blob/main/docs/dev/architecture.md).
The [v2 specification](https://github.com/ivanviragine/wade/blob/main/docs/dev/wade-v2-spec.md),
[delivery map](https://github.com/ivanviragine/wade/blob/main/docs/dev/wade-v2-delivery.md)
and [decision log](https://github.com/ivanviragine/wade/blob/main/docs/dev/wade-v2-decisions.md)
explain how v2 was designed and built.

## License

[MIT](https://github.com/ivanviragine/wade/blob/main/LICENSE).
