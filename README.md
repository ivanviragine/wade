# WADE

**From task to reviewed PR, with every agent's work on one page.**

https://github.com/user-attachments/assets/11350606-acb0-4cd1-84ce-c65ef76508fd

<p align="center"><sub>The real app and commands on a sample project. The AI answers are scripted, and waiting time and output are shortened.</sub></p>

You have Claude Code in one window, Codex in another and Cursor in a third. By the afternoon you can't say which branch is waiting for you, which PR failed its checks or where you stopped.

WADE keeps track of all of it. It shows what changed, what needs you next and where you left off, whichever tool did the work. It can also take a task for you: one AI tool writes the change, your checks run, another reviews it, and WADE opens the pull request. You approve it before it starts, before it's pushed and before it's merged.

Claude Code · Codex · Cursor · GitHub Issues · ClickUp · Markdown

## How it works

1. **Track.** Register a repository once. WADE then follows the work you do there in Claude Code, Codex and Cursor, and lists it with your tasks and pull requests.
2. **Hand over.** Pick a task. WADE shows who writes, who reviews and which branch the PR targets. Approve it and watch each step.
3. **Finish.** Sort the review comments, fix failed checks and merge, all from the task's page.

Use one part or all of it. You can track your own work and never hand over a task.

## Install

[Install all four tools](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#install-the-four-commands-together) · [Copy the suite install prompt](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#install-with-an-assistant) · [AI CLI downloads and sign-in](https://github.com/ivanviragine/crossby/blob/main/docs/install.md#choose-an-ai-cli)

For WADE alone, use **macOS or Linux**, **Python 3.11+**, [uv](https://docs.astral.sh/uv/getting-started/installation/) and Git. Start in a Git checkout. The check leaves your registration, personal skills and hooks unchanged.

```bash
uv tool install wade-cli
wade repo add . --check-only
```

**For local tracking**, review the paths WADE shows before you confirm. Registration can install personal skills for detected coding tools. These commands skip activity hooks and open the dashboard without an AI or GitHub account.

```bash
wade repo add . --no-hooks
wade ui --offline
```

To enable activity hooks later, run `wade repo add . --hooks`. For chat and delivery, start `wade ui` online.

**To hand over a task**, run `wade init --check-only` first. You'll need a GitHub `origin`, an authenticated [GitHub CLI](https://cli.github.com/) and model access for every assigned role. One compatible CLI can cover several roles. Assessment requires Claude Code, Codex or Antigravity CLI. [Delivery requirements and sign-in](https://github.com/ivanviragine/wade/blob/main/docs/setup.md#set-up-a-delivery)

Coming from 1.x? [Finish your open sessions first](#upgrade-from-v1).

<details>
<summary>Ask a coding assistant to install WADE</summary>

```text
Set up WADE for this Git checkout. Check my OS, Git, uv, PATH and existing
installs. Show the plan and ask before changing anything. If WADE is missing,
install it with uv tool install wade-cli after approval.
Run wade --version and wade repo add . --check-only. Tell me which features
are available and what each missing prerequisite affects.
For tracking, offer wade repo add . --no-hooks and show the personal skill
paths before I confirm. Ask separately about hooks. Offer wade ui --offline.
For delivery, run wade init --check-only and show the official install and
sign-in steps for missing tools. Let me sign in privately. Ask before
querying accounts, writing settings or making model calls.
```

</details>

## What you can do with it

| You want to | Run |
| --- | --- |
| See everything on one page | `wade ui` |
| Get your update for the daily | `wade standup` |
| Know what to do next | `wade next` |
| Fit your tasks between meetings | `wade day-plan` |
| Save your place, with a note | `wade park --next "Try two workers"` |
| Find where you left off on a PR | `wade resume --pr 107 --json` |
| Ask what to work on | `wade ask "Who can I unblock before lunch?"` |
| See the plan for a task before it starts | `wade implement 42 --preview` |
| Hand over a task | `wade implement 42` |
| Turn work you already started into a reviewed PR | `wade adopt --preview` |
| Answer the review comments on a PR | `wade feedback --pr 107` |
| Merge once everything passes | `wade merge --pr 107` |

[More commands](https://github.com/ivanviragine/wade/blob/main/docs/commands.md)

## Your day on one page

<p align="center">
  <img src="https://raw.githubusercontent.com/ivanviragine/wade/main/docs/images/today.png" alt="WADE's Today page for three sample repositories. Guest checkout comes first because its checks failed. Two pull requests wait for an answer, one teammate asks for a review, and one branch is parked with a note. A standup is ready to copy." width="720" />
</p>

**Today** puts the next thing to do first and says why: checks failed, a PR is ready to merge, or a teammate is waiting for your review. Each row shows which AI tool did the work and how far it is from merging.

It also shows what changed since you last looked, across all your repositories. Not sure what to pick up? Press **⌘K** or **Ctrl+K** and ask WADE. [About the page](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#open-the-local-cockpit)

## Ready for your daily

WADE writes your update from what really happened: the PRs you opened and merged, the reviews you gave, your commits and the checks that failed, across all your repositories.

```text
Thursday, December 31
• Email the invoice · PR #138 merged into main
• Guest checkout · Opened PR #87 for main · now ready for review · CI failed
• Faster product search · PR #85 merged into main
• Dark mode for the cart · Reviewed mobile #29

Today
• Retry failed payments once · Opened PR #142 for main · now ready for review
```

Copy it from the **Standup** panel in **Today**. It covers your last working day and today, and on Monday it includes the weekend. Open it to see the source of every line.

For one day at a time, run `wade standup` or type `/wade:standup` in your AI tool. Add `--format slack` or `--format markdown`, choose another day with `--date`, and say what's next with `--plan "Finish the search filters"`. WADE never posts it for you.

**Then plan the day.** `wade day-plan` fits your estimated tasks into the free time in your Google Calendar. Only have half an hour? `wade next --minutes 30` finds something that fits. WADE sees when you're busy, not what the meetings are. [Standups](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#see-your-day-and-link-existing-work) · [Plan your day](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#fit-work-into-your-day)

## WADE inside your AI tool

For a new registration, `wade repo add .` offers personal skills and enables activity hooks by default for detected Claude Code, Codex and Cursor profiles. You keep working the way you do, and WADE notices what matters:

- **While the agent works**, it records which files changed, and your commits and pull requests.
- **When a PR opens or merges**, it checks the linked task. Your agent can then offer the next step: "PR #107 is open. Move PAY-142 from In Progress to In Review?"
- **When you open a session**, it reminds you of work you parked there.

You can also ask for things directly:

```text
/wade start PAY-142 here
/wade:standup
```

| Shortcut | What you get |
| --- | --- |
| `/wade:today` | Everything that needs you, and why |
| `/wade:next` | One thing to do next |
| `/wade:status` | Branches, tasks, PRs and checks |
| `/wade:standup` | An update you can paste |
| `/wade:ask` | Help choosing between tasks |

In Codex, type `$wade:today`. In Cursor, type `/wade-today`. Hooks run on your computer and never change a task by themselves. Prefer to skip them? Use `wade repo add . --no-hooks`. [Skills and hooks](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#use-wade-inside-your-coding-tool)

## Hand over a task

Set up the project once, in **Settings** or with `wade init`. Then choose **Start task** in the browser or run `wade implement 42`. First you see a picture of the run: which tool writes, which one reviews, what gets checked and where the PR goes. If a tool is close to its usage limit, it says so there.

After you approve, WADE works in a separate copy of the repository, so your own files stay as they are. Follow each step in the browser, with the agent's terminal beside it. Answer it there if it asks something.

**Small fixes stay quick, and big changes get more review.** A recipe decides how much happens, based on the task's complexity:

| Recipe | For | Plan | Code review |
| --- | --- | --- | --- |
| `quick-fix` | Easy tasks | Skipped | One round |
| `feature` | Medium tasks | Written and reviewed once | Up to two rounds |
| `rigorous` | Complex tasks | Reviewed up to three times | Up to three rounds |

Change them or build your own as a graph in **Settings → Recipes**. Ask for a failing test first, have two tools each write a version and pick one, or use [Comitia](https://github.com/ivanviragine/comitia) for the plan and [Magoo](https://github.com/ivanviragine/magoo-pr) for the code. [Recipes](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#choose-a-v2-recipe) · [Set up a project](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#set-up-and-preview-a-v2-task)

## Deal with review comments

Open a PR with a dozen comments and choose **Suggest what to do**. WADE reads each one next to the code and sorts it:

- **Fix**, with a note for the tool that will make the change
- **Push back**, with a draft of your reply
- **Your call**, with what to look at before you decide

Change anything you don't agree with, then send the selected ones to be fixed. If CI failed, WADE can pass the failed checks and their logs to the writer too. [Reviews and merging](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#review-and-merge-a-published-pr)

## Go back to any AI session

A task's page lists the AI sessions behind it, including the ones you started yourself in the task's folder. Press **Continue** to reopen one where it stopped, or copy the command for your own terminal.

Stopping for the day? `wade park` saves the branch, what changed and a note to yourself, in any Git checkout. [Park and resume](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#park-and-resume-local-work)

## What WADE asks you first

WADE asks before it starts a task, pushes, merges, posts a reply or removes a checkout. It changes a task's status without asking only if you turn that on for your project. Merging a finished fix can still close its GitHub issue, as usual.

Your activity history stays on your computer. It has times, paths, your Git name, and task and PR details, without the contents of your files. Your code goes to GitHub when you approve a push, and to the AI tools you choose.

## Documentation

| Guide | What's in it |
| --- | --- |
| [Setup](https://github.com/ivanviragine/wade/blob/main/docs/setup.md) | Requirements, sign-in, checking your computer and setting up a project |
| [Everyday commands](https://github.com/ivanviragine/wade/blob/main/docs/commands.md) | What to run for each job, and which branch a PR targets |
| [User guide](https://github.com/ivanviragine/wade/blob/main/docs/guide.md) | Every feature in detail |
| [Task trackers](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#clickup-provider) | ClickUp, [Markdown](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#markdown-provider) and [GitHub Projects](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#github-projects-v2), and [when tasks move](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#choose-when-to-move-tasks) |
| [Plan your day](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#fit-work-into-your-day) | Connect your calendar, add estimates and plan a day or a week |
| [Usage and costs](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#smart-stats) | What each kind of work costs, and [limit warnings](https://github.com/ivanviragine/wade/blob/main/docs/guide.md#use-the-ai-tool-with-room-left) |

WADE runs your AI tools through [Crossby](https://github.com/ivanviragine/crossby), and works with [Comitia](https://github.com/ivanviragine/comitia) for discussions and [Magoo](https://github.com/ivanviragine/magoo-pr) for code review. [Set up all four](https://github.com/ivanviragine/crossby#set-up-all-four-tools)

## Upgrade from v1

Finish your open sessions in v1 first, because v2 can't resume them. Then run `uv tool upgrade wade-cli` and create new settings with `wade init`. [Upgrade steps](https://github.com/ivanviragine/wade/blob/main/docs/upgrading.md)

## Contributing

See [Contributing](https://github.com/ivanviragine/wade/blob/main/CONTRIBUTING.md) for the development setup, checks and tests. WADE is [MIT licensed](https://github.com/ivanviragine/wade/blob/main/LICENSE).
