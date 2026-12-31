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

This guide covers WADE 2.x. If you use v1, [finish your active sessions
before upgrading](#upgrade-from-v1).

### Install the published release

Use Git, Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).
Run these commands outside any project virtual environment.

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

### Start in a Git repository

- **Track work across tools.** Run `wade repo add .` in a terminal. Review the
  proposed hooks and skills, confirm and reload your coding tools. Open
  `wade ui` or run `wade today`. This works [without project setup](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#track-everyday-work-across-tools).
- **Deliver a task.** In the primary checkout, [set up the project](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#set-up-and-preview-a-v2-task)
  with `wade init` or **Settings** in `wade ui`. Preview an existing task with
  `wade implement 42 --preview`. Personal registration is optional.

For GitHub tasks and pull requests, sign in with [GitHub CLI](https://cli.github.com/).
Delivery needs a writable GitHub origin and the coding tools in your recipe.
Install Comitia or Magoo only if you use them.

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
   delivery. A valid local file cannot override the target's settings.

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

Open the checkout in **Today** and choose **Ask WADE**. The chat header and AI
replies show the tool’s icon. Check the read-only
attachment before sending a question. Use **[Draft task from changes](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#create-a-task-from-chat)**
to capture work already done. Review the draft and destination before creating it.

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
