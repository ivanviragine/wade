# WADE v2

**Product and workflow specification · Revision 11 · 15 December 2026 · [Implementation decisions](wade-v2-decisions.md)**

> This is the design baseline. For runnable examples and current setup, see the [v2 guide](../../README.md) and [implementation decisions](wade-v2-decisions.md).

A developer should be able to start a fix, get interrupted and return to a reviewable PR without reconstructing the session. WADE keeps track of the work and runs the project’s checks. The developer decides what to build and what to publish.

**The ordinary path is `wade implement 42`.** WADE selects a [recipe](#5-recipes) from the task’s complexity. One preview shows the planned work, who reviews the plan and implementation, and what happens on the published PR. The developer can change the selection before starting. A routine fix can reach ready for review without another WADE prompt.

**WADE also works when the developer opens their coding tool directly.** Ask “what was I working on?”, save a checkpoint or prepare a standup in the conversation. Hooks are on by default in registered checkouts. The cockpit combines their evidence with Git, tracker and PR activity, including days when nobody runs `wade implement`.

The [README](../../README.md) documents the commands on this branch. The [delivery map](wade-v2-delivery.md) orders the work for **one v2 release**. All milestones and experiments are in scope. Developers can use the daily workflow, recipes and optional integrations independently.

| If you care about… | Start here |
| --- | --- |
| A developer's day | [Walkthrough](#1-a-day-with-wade) · [Continuity](#3-work-and-continuity) · [Daily commands](#4-the-personal-workflow) |
| Working inside a coding tool | [Skill and shortcuts](#inside-a-coding-tool) · [Activity hooks](#work-outside-a-run) · [Task status](#keeping-task-status-current) |
| Delivering a change | [PR base](#target-a-shared-branch) · [Recipes](#5-recipes) · [Execution](#6-running-and-recovering-work) · [Planning](#7-requirements-and-planning) · [Reviews](#8-reviews) · [Publication](#9-closing-and-publication) |
| Integration and rollout | [Responsibilities](#2-responsibilities-and-permissions) · [Measurement](#10-outcomes-and-usage) · [Local UI](#11-the-local-cockpit) · [Setup and release](#12-adoption-and-migration) |

## 1. A day with WADE

Suppose issue 42 in a payments service reports duplicate retries. The project is configured with a supported tool. A routine start could look like this.

```text
$ wade implement 42
payments #42   Stop duplicate retries
Recipe         quick-fix (easy) · use the issue directly
Work           Isolated branch off main · Claude Code via Anthropic
Checks         Project tests · docs assessment
Code review    Before push · WADE · 1 round with a focused recheck if needed
Delivery       Push fix/42 and open a PR to payments/main, ready for review
               Link #42 for closure on merge
PR review      No automatic request
Repairs        Up to 2 fixes across tests and review
Start? [y/N]   e Edit
```

The values are illustrative. WADE fills them in. The developer can start without choosing a workflow, configuring retries, writing a plan or setting up a separate reviewer. The result shows the PR link, checks, remaining concerns and any unfinished work.

1. **Work.** The writer fixes the retry logic. Checks pass, but the internal implementation reviewer finds that the timeout path still retries. The developer needs to switch projects before the repair.
2. **Switch.** The developer runs `wade park` to investigate a related client library. WADE saves progress and the outstanding finding. A note such as `--next "Reproduce with two workers"` is optional. Edits made in an ordinary editor in the registered client repo appear as unlinked work.
3. **Return.** From the payments checkout, `wade resume` continues the one parked task. The writer reproduces the failure and fixes it. With the base unchanged, WADE reruns checks, has the reviewer verify the correction and opens the promised PR.
4. **Report.** `wade standup` includes the fix, the client investigation and reviews the developer submitted. An optional `--plan "Check the client timeout"` adds a separate intention. Each observation links to its evidence.

While the fix is parked, `wade today` works even if GitHub is offline.

```text
payments  #42   Parked after code review · 1 blocker · checks passed on b37d8a1
                Next — reproduce the timeout with two workers
                Resume with wade resume --repo payments 42
client    —     Unlinked · 2 changed files in retry-handling · observed in Git
                Inspect locally or save a checkpoint
GitHub          Last refreshed yesterday at 17:40 · current CI unknown
```

The same investigation can start in Codex and continue in Claude Code. Here the developer opens each tool directly in the registered client checkout.

```text
Codex         Park this. Next, check whether both workers share a retry key.
WADE          Saved client · retry-handling · 2 changed files · no linked task

Claude Code   What was I working on here?
WADE          You parked retry-handling yesterday. The same two files are modified.
              Next — check whether both workers share a retry key.
```

The checkpoint is enough for this answer. No agent transcript, new run or task creation is needed. The developer can continue in the same conversation.

```text
Claude Code   Link this branch to PAY-142.
WADE          Linked client · retry-handling to PAY-142 locally. The tracker is unchanged.
              PAY-142 is still To Do. Move it to In Progress?
```

On refresh, the standup groups the investigation under PAY-142 once. The developer can decline the status update and keep the link. If a teammate later opens the PR in a browser, the cockpit can show its status without claiming the developer opened it.

```mermaid
flowchart LR
    Task[Task or brief] --> Recipe[Select recipe]
    Recipe --> Preview[Preview and approval]
    Preview --> Plan[Plan and review if needed]
    Plan --> Run[Implement]
    Run --> Verify[Checks and selected implementation review]
    Verify -->|Repair within budget| Run
    Verify -->|Publication checks pass| PR[Draft or ready PR]
    PR -->|Ready| Review[Selected PR review]
    Review -->|Approved corrections| Run
    Run -->|Recorded events| Day[Daily snapshot]
    Git[Git, activity hooks and checkpoints] --> Day
    Link[Local task links] --> Day
    PR -->|Observed state| Day
    Review -->|Results| Day
    Sources[Tracker, calendar and quota] --> Day
    Day -->|Developer starts a task| Recipe
    Day --> Reports[CLI, skill, cockpit and standup]
    Day -->|Verified mismatch| Suggest[Suggest a task status change]
    Suggest -->|Authorized action| Update[Recheck, update and confirm]
```

## 2. Responsibilities and permissions

### The ecosystem

| Owner | Responsibility | What WADE relies on |
| --- | --- | --- |
| WADE | Task identity, Git and PR lifecycle, recipe execution, approvals, knowledge, continuity and reporting | A record of decisions and outcomes. Only WADE can confirm completion. |
| [Crossby](https://github.com/ivanviragine/crossby) | Tool adapters, model and capability checks, session transport, restrictions, hooks, scenes, handoff, quota and usage | Supported APIs and explicit capability reports. Provider flags, terminal handling and native protocol parsing stay upstream. |
| [Comitia](https://github.com/ivanviragine/comitia) | Independent critiques, consultations and debates on supplied material | A concrete approved plan, participants, evidence, findings, failures and unresolved disagreements |
| [Magoo](https://github.com/ivanviragine/magoo-pr) | Adversarial code review with a blind baseline, challenges and method receipts | A review of the exact change, with completion evidence and located findings |
| [DALE](https://github.com/ivanviragine/dale) | Reference behavior and migration source for personal workflows | Bring in-tool commands, activity tracking, status suggestions, interruption recovery, planning and reporting into WADE. No running DALE process is required. |

The design baseline used WADE 1.9.1, Crossby 0.87.1, Comitia 0.6.0, Magoo 0.20.0 and DALE 0.11.1. For the current Crossby requirement and tested build, see [pyproject.toml](../../pyproject.toml) and [uv.lock](../../uv.lock). Crossby remains a direct, tested dependency. Keep Comitia and Magoo optional behind their own CLIs so their plans, approvals, versioning and histories stay under their control.

### What a launch means

Show the target, selected recipe and reason, checks and intended PR state. For each [review stage](#three-review-stages), show the reviewer, timing, recipients and limit. Say when WADE will ask again, for example “Confirm the bot request when the PR is ready.” Collapse skipped work into a short explanation. Include cost when reliable. Check prerequisites before creating a worktree or spending quota. If WADE needs help, explain what is saved and give one next step.

### Two approval modes

Use **one preview**. Standard is the default. **Edit** lets the developer change the recipe, accept the brief as sufficient or include optional actions. Choosing “Move PAY-142 to In Review when the PR is ready” includes that action in the launch approval. This is **Preapproved**. Refresh the preview after edits and show the selected actions before starting.

| Action | Standard | Preapproved |
| --- | --- | --- |
| Push verified work and open or update the requested PR | One launch approval covers the displayed delivery | Same |
| Publish tasks, dependencies and optional draft PRs from a plan | Confirm the final bundle once | Publish within the agreed destination, task count and draft permissions |
| Run or request a review | Launch covers the displayed read-only reviews. Confirm requests to people or bots together when known. | Include named requests and their limits at launch. |
| Resolve feedback | Approve selected threads as a group. Resolve only after publishing the corrections. | Same |
| Status moves, task closure, follow-ups or posting comments | Offer optional actions together when the details are known | Carry out only the listed actions within their limits |

Skipping an optional action never holds up a ready PR. Ask again for new recipients, destinations, permissions or [changes to how checks pass](#when-a-change-needs-approval). Merge, replacement of published history and discarding work need separate approval of the actual commits or files.

### Who can approve

Reading, parking, explicitly linking work locally and continuing unchanged, authorized work need no extra approval. Apart from the status and task creation exceptions below, for new permission, prompt in the developer's interactive terminal when [Crossby's `under_agent()`](https://github.com/ivanviragine/crossby/blob/main/docs/python-api.md) finds no agent. The current tools hand these decisions to a separate terminal. The local UI is the other place to approve. A developer who starts `wade ui` in an interactive terminal, outside any agent, can answer that server's questions in the page. Each answer applies to one displayed question, including a merge. The private link stays in the browser and no tool receives it. Any future in-tool confirmation must be specific to the action and attributable to the developer. A general host allowance or automatic approval of a shell command is insufficient.

Otherwise return the preview and a command to run in a separate terminal. Before launch, show the same `wade implement 42` command with any selected recipe override. During a run, `wade resume 42` shows the pending decision and records the answer for the waiting writer without starting another one. Recheck the target and authority before acting.

This guards against accidental self-approval. It cannot isolate a hostile process running as the same user. Piped answers, generic flags and permission to run a command confer no approval. Replace the blanket `wade *` allowance with access limited to the session's needs.

**Status exception.** Let the developer request or confirm a verified task move, including closure, directly in chat. The agent can invoke `task update --status … --apply` or `task close … --apply` without a terminal. This trusts the agent to interpret the conversation. It grants no approval for launch, publication, merge, comments, task content or changing the linked task.

**Task creation exception.** Include the trust decision for each project in the normal registration confirmation. Let the developer opt out independently of activity hooks. An assistant may show the complete `task create --preview` result and ask for a decision inside the tool. Only after a clear yes may it repeat the same fields with `task create --apply ID` for that single preview. A revision needs another preview and decision. WADE trusts the assistant to interpret the reply and binds the write to the displayed project, tracker and draft. Check an uncertain result before trying again.

### Service boundaries

The WADE skill calls the CLI. Synchronous services own decisions, Git and provider writes. The personal workflow reads Git, provider and run records and can request the usual launch. Daily commands work without a runner. A managed run works without personal registration or a browser. The default internal reviewers use Crossby. Comitia and Magoo are optional.

## 3. Work and continuity

### Identify the work once

Registration covers the local repository and its linked worktrees, identified by their shared Git directory. Show this scope at setup. Apply the developer's exclusions throughout. Group activity by project while keeping each worktree's path, branch and HEAD distinct. A separate clone needs its own registration even when it shares an origin. Registration is machine-local, explicit and reversible. A registered repository can be observed and parked without `wade init`. Managed delivery requires project setup.

Use the provider, its account or repository scope, and the exact provider task ID. Keep local aliases, branch encodings, provider task IDs, GitHub issue numbers, PR numbers and GitHub Projects item IDs distinct. `--repo payments 42` selects a project and passes `42` through its configured provider. A selector that matches several checkouts or runs offers a choice. A write always needs a verified target.

For example, `wade repo add ~/work/payments --as payments` enrolls a checkout. Git activity and checkpoints work immediately, even without a tracker. If a task link needs a provider that the project hasn't configured, offer to connect it for this registration. `wade repo list` shows each alias, location, integration state and evidence coverage. `wade repo remove payments` stops new observation without deleting work, run records or original history.

A planning run can produce several plan members. Each published member links to a task. A task can have multiple implementation or feedback runs, and some runs produce no PR. Record these links explicitly. A shared task can group work from several checkouts without combining their Git state.

### Target a shared branch

**Any project can set a default base for WADE work.** For example, a team redesigning checkout wants several task PRs to land together before the redesign reaches `main`. They create `feature/checkout` on the remote once and set `project.base_branch` in `.wade.yml`. GitHub's default branch stays `main`.

```yaml
version: 3
project:
  base_branch: feature/checkout
```

Developers keep running the usual commands. Each task gets its own branch and PR. A separate PR brings the combined work to `main` when the team is ready.

```text
wade implement 42                 fix/42             → feature/checkout
wade implement 43                 feat/43            → feature/checkout
wade implement 99 --base main     fix/99             → main    (unrelated hotfix)
Final integration PR              feature/checkout   → main
```

For new work, resolve the base in order. An explicit `--base` wins, followed by the base recorded in the accepted plan, then `project.base_branch`. If none is set, use the repository's detected default. Read the project preference from the primary checkout's committed config or the [approved initial setup](#start-fresh). Show the branch and reason in the preview, verify it on the remote and load the rules from that base. If the selected branch is missing, stop and show how to correct the target.

`wade plan` records the selected base for each resulting task, even without draft PRs. Use `wade plan --issue 42 --base feature/checkout` to choose it for one plan. Implementation and adoption branch from the chosen base, sync with it, review against it and target it on the PR. Existing runs and PRs keep their verified target through feedback and resume, even when the project preference changes. Retargeting requires an explicit decision and fresh checks and review.

**Individual tasks finish on their agreed branch.** Once #42 is fully delivered to `feature/checkout`, WADE can [close #42 with approval](#keeping-task-status-current). The parent redesign issue stays open until the final PR delivers the whole feature to `main`. That PR gets its own checks, review and merge approval. Remove a temporary `base_branch` setting in the final PR so future tasks use the repository default again.

### Three kinds of evidence

| Evidence | Examples | What it can establish |
| --- | --- | --- |
| Runner record | Approved work, current step, inputs, check and review results, pending writes | Which action may follow and which gates are satisfied for the exact candidate |
| Observed activity | Local commits, dirty paths, supported edit events, imported history, parked notes | Work observed at a time and place, with source and attribution confidence |
| Provider observation | Task status, review submission, PR state, CI, calendar availability, quota | What the source reported at a given time, including missing or stale fields |

Keep run records and evidence under the Git common directory so they survive worktree removal. Keep personal registrations, observations and standalone checkpoints in private user storage. Use atomic updates for shared state. Read these files directly until collection time justifies an index. A report, transcript or hook can never replace a missing review or approval.

### Park and resume

`wade park` saves the checkout, branch, commit, changed paths, last check and next action. Keep the verified task and PR links when known. Start with the pending step or finding. A second park on the same work keeps an explicit note unless the developer supplies a new one, for example `--next "Try two workers"`. Parking never commits, stashes or discards edits.

- **Standalone work.** Save a checkpoint even without a task or agent session. A later `wade resume` shows where to continue, what changed and how to get there.
- **Managed work.** Park from the active session at a safe stopping point. Show progress and the owning session to a second caller. Resume verified work without another launch approval or spending a repair on the interruption.
- **Changing projects or tools.** Park here, then use `wade resume --repo payments 42` elsewhere. Use `wade resume --repo .` to select just this checkout. Ask only if the target is ambiguous. Never switch a dirty checkout's branch implicitly.

The checkpoint works across tools even when the old session has expired. Ask the new tool to inspect `wade resume --repo . --json` in the checkout. Show the saved step in the context of its commit and time. Keep the current run’s instructions separate. For a managed run, the approved writer stays in place. Continuing with a different writer would require checking the new tool’s capabilities and obtaining fresh approval. A transcript is never required to recover a checkpoint.

### Resume by PR number

These commands reach the same parked session when task 42 has PR #107 in `payments`.

| Starting point | Command |
| --- | --- |
| Task ID | `wade resume 42` |
| PR number in the current repository | `wade resume --pr 107` |
| PR in another registered repository | `wade resume --repo payments --pr 107` |

Use either a task ID or `--pr`. A bare number always names a task. Match the PR by repository and number against verified run and checkpoint links. Drafts and ready PRs work equally well, even with a ClickUp or Markdown task. If a later refresh verifies a PR for a parked checkout, that checkpoint becomes reachable by PR number even without a task.

Use [normal recovery](#resume-in-a-predictable-order) for the selected checkpoint, implementation or feedback session. If a writer is active, return to it or show its pending decision. If several sessions qualify, offer a choice. If none can resume, show the PR state.

If the run finished and the PR is still open, offer **Continue work on this PR** even without review comments. The developer describes the change, such as “Add a regression test for timeouts.” Show the [usual preview](#what-a-launch-means). Fresh approval starts a new implementation run from the verified PR head, keeping the same PR, base and [remaining PR review allowance](#review-rounds-and-cost). For reviewer findings, offer [`wade feedback --pr 107`](#feedback-on-a-published-pr). Looking up a PR alone never starts a writer.

## 4. The personal workflow

### One collection, several views

Read registered checkouts, checkpoints and available runs alongside tasks, PRs, reviews and CI. Show local progress even when a provider is slow or offline. Give collection one overall deadline. Keep the source and freshness of each fact, and label stale or unavailable information.

Use the same evidence across the CLI, JSON, coding tools, browser cockpit and a standup prepared from that view. A day with zero WADE runs is a normal case. Group by verified task where possible, show unlinked work separately and make each source inspectable.

| Command | Decision it supports |
| --- | --- |
| `wade status` | Where is my work? Show project, checkout, task, dirty state, step, last check, pause, PR and CI, with a route to inspect each. |
| `wade today` | What needs attention? Group by task. Surface actionable reviews, failing checks, blockers, deadlines, interrupted work, unlinked changes and pending status suggestions. |
| `wade next` | What can I do now? Explain the first actionable item in today's list or why nothing is actionable. Wait for the developer to choose it. |
| `wade day-plan` / `wade week-plan` | What fits? Propose work for available blocks and show overcommitment. |
| `wade standup` | What can I accurately report? Generate Markdown, plain text, Slack or structured output, with explicit plans and evidence links. |

Daily views work without a configured model. Optional `--ai` can polish an approved report or reorder eligible suggestions. WADE still determines eligibility, attribution and what is unknown.

For example, a developer edits in Codex and reviews a teammate's PR in the browser. No managed session ran. This is enough for a standup.

```text
$ wade standup --plan "Reproduce PAY-142 with two workers"
Observed    PAY-142 · 2 files changed in client · retry-handling (working diff)
            Reviewed payments #118 (submitted review)
Planned     Reproduce PAY-142 with two workers
Coverage    ClickUp last refreshed at 11:40 · CI unavailable
```

The file changes support an activity entry. Only the submitted review counts as a completed review. The next step appears because the developer supplied it.

### Inside a coding tool

Ship one WADE skill for Claude Code, Codex and Cursor. It works in ordinary sessions and managed worktrees. Ask naturally or invoke the skill explicitly, for example `$wade park this` or “use WADE to start issue 42”. Four read-only shortcuts cover frequent requests. Each calls the same skill with a preset intent.

| Request | CLI | Claude Code | Codex | Cursor |
| --- | --- | --- | --- | --- |
| What am I working on here? | `wade status --repo .` | `/wade:status` | `$wade:status` | `/wade-status` |
| What needs attention today? | `wade today` | `/wade:today` | `$wade:today` | `/wade-today` |
| What should I do next? | `wade next` | `/wade:next` | `$wade:next` | `/wade-next` |
| Prepare my standup | `wade standup` | `/wade:standup` | `$wade:standup` | `/wade-standup` |
| Discuss priorities or draft a task | `wade frankie` | `/wade:frankie` | `$wade:frankie` | `/wade-frankie` |

Frankie is a separate conversational shortcut. It uses the current assistant in the tool and can create a task under the [task creation exception](#who-can-approve). Verify shortcut names on each host and show the installed forms at setup. If unavailable, use the general skill or CLI.

- **Read.** Call the CLI from the developer's checkout. Preserve the scope, sources and limitations in its answer. No extra model call is needed. A standup stays in the conversation.
- **Act.** “Park this” saves the current work. “Resume PR 107” first inspects [`wade resume --pr 107 --json`](#resume-by-pr-number). Relay any managed continuation to the developer’s terminal. “Link this to PAY-142” records a local association. “Start issue 42” uses `wade start 42` in this checkout. For an explicit managed run or recipe, show the [approval preview](#who-can-approve) and the matching terminal command. If a writer is active, show where to continue.

### Work outside a run

**Activity hooks are on by default for registered repositories on supported hosts.** Crossby supplies [hook normalization](https://github.com/ivanviragine/crossby/blob/main/docs/hooks.md) and capabilities. WADE installs and scopes the hooks. Filter unrelated paths immediately. Save richer Git checks for stop or refresh. Hooks stay offline, never run a model or a tracker query and never deny an edit.

| Event | Local behavior |
| --- | --- |
| Start | Record the checkout, branch and starting commit silently. Offer a brief reminder only for a parked checkpoint, active run meaningful uncommitted work or a due reminder. |
| Edit | Record a confirmed write. A proposed, failed or denied edit earns no activity. |
| PR action | A successful supported action can flag the linked PR for refresh. A command string alone cannot confirm success. |
| Stop | Reconcile attributable commits for the checkout. Send a due reminder through the host's follow-up channel once. Let the follow-up finish and never infer completion. |

Use confirmed outcomes from each host. Crossby’s `is_write` includes unknown tools, and a single `file_path` can miss a multi-file edit. Check Claude edits, Codex patch paths and moves, and Cursor workspace roots against DALE’s real event shapes. Where Crossby lacks a normalized fact, extend its public hook support or reconcile from Git. Never count a guessed edit or failed PR command.

Collect time, checkout, paths, event kind and relevant identifiers. Exclude contents, prompts, credentials and raw commands. The next view reconciles Git and refreshes providers, picking up shell edits, missed events and browser changes. Show coverage gaps. `wade activity sync --dry-run` previews local Git history. Run `wade activity sync` to import missing activity.

Prefer a verified link or authoritative provider relationship. A branch name alone is a hint. Keep ambiguous work unlinked. Preserve original commit times and require author or committer evidence for attribution. Count each accomplishment once across sources. A dirty file shows a change, never hours worked.

### Link or adopt existing work

- **Just track it.** `wade link PAY-142` verifies the task in the selected provider and associates it with this checkout and branch locally. Group the branch’s current work and checkpoint immediately. Ask before replacing a different link. `wade unlink` removes the association. Neither operation changes Git, starts a run or writes to the tracker.
- **Start here.** `wade start PAY-142` also records intent to work on this task. Return the first supported status suggestion immediately. Stay on this branch in this tool.
- **Deliver it.** `wade adopt` previews the diff and commits against an existing task or proposes a new one for approval. Use the [usual recipe selection](#5-recipes), preserve the original checkout and verify the adopted change before delivery. A local link grants no publication authority.

For example, a Codex patch, a commit and the PR containing it can all support one standup entry. Reconcile local Git on stop. Refresh provider evidence when the developer opens a view, including changes made in the browser.

### Keeping task status current

**Reading never changes a task.** A hook may flag a mismatch. On refresh, compare verified work with the linked task, including manually linked branches and PRs created outside WADE. When updates are available, show the action alongside the suggestion.

> **PAY-142** is still **In Progress**. PR #107 is ready for review. Move the ClickUp task to **In Review**?
>
> `wade task update PAY-142 --repo client --status "In Review" --pr 107`

| Observed progress | Suggestion when supported |
| --- | --- |
| Implementation starts or attributable edits appear in a verified task checkout | Move a pending task to **In Progress**. An empty planning draft is insufficient. |
| The PR is ready | Move to **In Review**. |
| A developer returns the PR to draft | Suggest **In Progress** if appropriate. Preserve explicit blocks and leave the decision to the developer. |
| A verified merge delivers the full task to its agreed base | Suggest **Done** or close the individual issue with approval. Leave partial work and unfinished parent tasks open. |

**Separate delivery from tracker status.** A task merged into its [integration branch](#target-a-shared-branch) counts as delivered for work on that branch. Show the destination in `status`, the cockpit and standup, for example “#42 merged into feature/checkout · issue still open”. Never imply the change has reached `main` or shipped.

[GitHub ignores closing keywords in PR descriptions targeting a non-default branch](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue). Use a reference such as `Refs #42` and keep the verified task link. In Standard, offer to close the issue with the merge or after observing it on refresh. Preapproved can include “Close #42 after merge into feature/checkout”. Verify the actual merge, target and full coverage before writing. If closure is declined or fails, keep the merge recorded and show the actual issue state.

**Remind in context.** Ordinary work needs five distinct changed paths, 30 minutes since an edit or an attributable working-branch commit. Repeat at most once in two hours per session. A task in progress can get a check after four hours. A successful linked PR action can prompt immediately in Claude Code or at Stop in Codex and Cursor. Revisit an unresolved PR after 30 minutes. Respect dismissal, snooze and repository pause without interrupting activity collection.

Applying a suggestion is a separate action. Standard asks once. Preapproved covers only named transitions in the authorized run. Standalone work inherits no launch grant. In chat the developer can request a specific move for a named task and event in the current conversation. Outside a run, closing requires a link predating the merge, the actual PR and destination, and confirmation that the whole task is delivered. Recheck the task, link and evidence before writing, then verify the result. Skip automation when evidence conflicts. If a write times out, check the tracker before trying again. An optional status update never holds up a PR.

### Priorities, time and reporting

- **Today and next.** Use task prerequisites, assignment, urgency, reviews and CI. Explain the first actionable item at the top of `today`. `next` returns that same item. Show blockers and missing evidence. Never start a model or a task just to read the day.
- **Standup.** Use local reporting dates, including the submission date for reviews. Credit the developer with reviews they submitted. Show incoming and automated reviews as PR activity. Distinguish investigation, checks, readiness and merge. Only explicit intentions such as `--plan` belong in the plan section. Keep DALE's formatting options, evidence links and limitations.
- **Time.** Use read-only calendar availability when connected. Offer time filters and Crossby quota context in `next`. Day and week plans fit estimated tasks into contiguous focus blocks. Leave unknowns visible, show overcommitment and distinguish suggestions from commitments. Never book meetings or silently change tools.
- **Reminders.** Let the developer snooze a specific suggestion. Show it again when relevant, with the supporting change. Declining or snoozing never edits the task.

### Provider coverage and privacy

Use each provider's actual capabilities. For ClickUp, recognize configured aliases and use the preferred status name for writes. Show an ambiguous mapping before applying anything. GitHub Issues and Markdown have open and completed states. A GitHub Projects status belongs to a separate board item with its own configured action. Preserve read-only previews and explicit apply. ClickUp follow-ups use the configured project or verified parent list. Never guess a destination after a failed lookup.

Respect machine and project exclusions for paths, repositories, lists and tasks during collection, storage, presentation and writes. A repository cannot relax personal exclusions. Withhold items whose eligibility cannot be established and report incomplete coverage.

## 5. Recipes

**A recipe determines what work to do for a task.** It chooses whether to plan, who writes and which [reviews](#three-review-stages) run before and after publication. WADE executes those decisions. Skills describe how to perform an assignment. Project checks and approval rules apply to every recipe.

### Choose once at preview

Use an explicit choice such as `wade implement 42 --recipe rigorous` first, then the project's complexity mapping, then the built-in defaults. Reuse WADE's [task complexity](architecture.md#configuration-and-selection) from a label or tag, falling back to the task body's `## Complexity`. A task with neither uses `feature`. No model call, classification interview or recipe file is required.

| Default complexity | Recipe | Planning | Internal plan review | Internal implementation review | Published PR review |
| --- | --- | --- | --- | --- | --- |
| `easy` | `quick-fix` | `direct` | Skip | 1 round | Optional |
| `medium` or unknown | `feature` | `if_missing` | 1 round for a new plan | Up to 2 rounds | Enabled |
| `complex` or `very_complex` | `rigorous` | `if_missing` | Up to 3 rounds for a new plan | Up to 3 rounds | Enabled |
| Explicit choice | `pr-only` | `direct` | Skip | Skip | Required |

`direct` starts from the supplied work. `if_missing` reuses a current accepted plan. Otherwise the preview proposes planning and offers **Use the brief as-is** under **Edit**.

**Enabled** follows the project's PR review setup once the change is ready. Without a configured request, show “Open for human review” and track incoming reviews. **Optional** makes no request unless selected. **Required** needs an identified reviewer and a completed review of the current PR head with no unresolved blockers before WADE can merge it. The [approval rules](#two-approval-modes) apply throughout.

**Clarity determines whether to plan. Complexity sets the default review depth.** Accepting a precise migration brief skips planning and plan review while keeping rigorous implementation and PR reviews. If an easy issue just says “fix retries”, the writer asks which failures should retry and continues after the [developer answers](#resume-in-a-predictable-order). No planning session is needed.

- `wade plan` explicitly requests planning. A new brief uses the project's planner and plan reviewer, with one round by default. For an existing task, `wade plan --issue 42` and planning inside `wade implement 42` use the same recipe's planner, reviewer and round limit. Each [resulting task](#from-idea-to-tasks) gets its own recipe when implementation starts.
- `wade implement 42` uses the brief or a current, accepted plan. When planning is needed, finish the selected plan review before editing, then continue on the same task without creating another issue.
- `wade feedback` handles [findings on the published PR](#feedback-on-a-published-pr). Reuse the linked recipe name with current trusted settings unless overridden. Fall back to task defaults when no recipe is recorded.

### When a PR is the first code review

`wade implement 42 --recipe pr-only` is an explicit shortcut for a trivial change. Show who will review the published PR, such as the team's designated reviewer, a configured bot or Magoo. Confirm the review path before publishing. If the project requires internal review or no PR reviewer is available, explain why and offer `quick-fix`. Never switch silently.

Run the normal sync, tests, documentation assessment and publication checks. Record both internal stages as skipped. After a successful push, show the PR link and a read-only command to check the current review status. A saved reply can outlive the review. The same PR review requirement applies to a custom recipe that skips internal implementation review.

### Edit a project recipe

A project can give a recurring kind of work a name in `.wade.yml`. This team wants Comitia to challenge migration plans, an independent WADE reviewer to check the implementation and Magoo to review the published PR. Other complexity levels retain their defaults.

```yaml
version: 3
recipes:
  by_complexity:
    very_complex: migration
  definitions:
    migration:
      planning: if_missing
      planner: codex
      plan_review: {runner: comitia, profile: prd-review, max_rounds: 3}
      writer: claude
      implementation_review: {runner: wade, tool: codex, max_rounds: 3}
      pr_review: {runner: magoo, profile: deep, max_rounds: 1}
```

Omitted choices inherit project defaults, including complexity-based model and effort settings. Set a review field to `false` to skip that stage where project rules allow. Each enabled stage has its own reviewer and limit. Each external tool owns its named profile.

With `wade implement 84 --recipe migration`, Codex drafts the plan and Comitia reviews it. An accepted plan skips both steps. Claude Code implements the task. After checks pass, a fresh Codex session reviews the change before push. Once the PR is ready, Magoo reviews the published change.

To use Magoo before publication, put its profile under `implementation_review`. For PR review, the team could choose a configured bot with `pr_review: {runner: github, bots: [coderabbit]}` or set `pr_review: false` to disable WADE requests. Existing GitHub reviewers and repository rules still apply.

Check only the tools needed by selected steps, including those a runner uses internally. If a required reviewer is unavailable, explain the problem at preview and offer a compatible choice.

A recipe can also select [specialist methods](#specialists-and-alternatives). WADE handles the sequence, retries and recovery.

### What is fixed for a run

Capture the task or brief, accepted plan, prerequisite links, destination and base at preview. Record the complexity, selection reason, resolved recipe, tools and limits. Start on the verified branch tip or the pinned base for a new branch. Reuse skill discovery and freeze the selected methods. A relabel or recipe edit affects new runs. A resume keeps the agreed choices and remaining allowance.

Read project recipes, permissions, required checks and limits from the target base revision or the [initial setup](#start-fresh) before the first config reaches the base. Show the source in the preview. Validate names, references, supported choices and positive limits before starting. After sync, recheck identity, scope and trusted requirements. If the saved choices no longer satisfy them, explain the difference before continuing. A recipe cannot authorize a write or weaken a project requirement.

### The writer hands work back

`wade implement 42` opens an interactive writer in an isolated worktree. The agent signals completion through the skill. WADE owns verification and publication. If the host times out waiting, repeating the completion request retrieves progress or the result for that submission. It cannot launch another review, publish twice or spend a repair.

WADE returns the PR, one repair list for the same session or a decision for the developer. After a repair the agent calls completion again. The developer can intervene or park. Closing the tool without a completed result leaves resumable work.

### A complete quick fix

These are internal responsibilities. A successful fix can use one writer session and one independent review request. The CLI reports progress and the result. It never asks the developer to advance each step.

| Stage | What WADE does | When work needs attention |
| --- | --- | --- |
| Implement | Give the writer the task, plan if present and any verified repair evidence. Commit eligible changes. | Preserve unfinished edits. An empty exit cannot imply delivery. |
| Sync and check | Integrate the current base, refresh policy, run required checks and inspect changed docs. | Send failures to the writer. Pause on conflicts that require judgment. |
| Internal implementation review | Review the exact candidate and assess documentation impact in one independent, read-only request. | Send findings and missing docs back together. Repeat sync and verification after edits. |
| Publish | Build the PR summary from validated changes, risks and actual check results. Confirm the intended PR state. | A newer base returns to sync. A changed destination pauses. A scope change follows the [scope decision](#establish-the-scope). |
| PR review, if selected | Run or request it against the confirmed ready PR. | Show pending reviews or findings separately from successful delivery. |

For this quick fix, both the implementation review and docs verdict must pass before publication as ready. See [disputed findings](#internal-reviews) for the draft option.

### Review rounds and cost

**Count rounds separately for each stage.** Stop at the first clean result. Revising a plan spends no implementation rounds. Preserve counts across interruptions and record each actual provider attempt once.

- **Internal reviews.** A round covers one independent assessment and, when the method supports it, one focused verification of the resulting corrections or disputes. Show that possible extra call in the preview. The reviewer must assess the revised plan or code in context. A changed base, unrelated edits or a new blocker at verification need a new full round in the affected stage.
- **Published PR.** One round starts the selected PR review or sends the approved group of requests for one head. Default to one round. Track the limit, rounds used and agreed recipients against the repository and PR across runs. A new push or recipe edit cannot add rounds or authorize a new recipient. A refresh, a reply or a review initiated by someone else costs no rounds.
- **Full follow-ups.** A tool that repeats its entire method uses another round, even if it carries findings forward. This applies to Magoo's [follow-up runs](https://github.com/ivanviragine/magoo-pr/blob/main/docs/artifacts-and-exit-codes.md#follow-up-runs-and-annotations). Show the method and its cost before launch.

Tests and implementation findings share the displayed repair allowance. Stop on a repeated unchanged failure, a [persistent dispute](#internal-reviews) or an exhausted limit. Save progress and show what remains. Only the developer can extend a limit. Parking and retrieving existing results spend no rounds or repairs. Time out individual automated calls while leaving the pace of interactive work to the developer.

## 6. Running and recovering work

### One controller and one writer per checkout

One controller advances a run. Allow one writer per checkout and PR head branch. Different tasks can target the [same base](#target-a-shared-branch) concurrently. A second caller for the same work sees progress. Before takeover establish that the previous writer has stopped. If that is unclear, preserve the checkout and show how to recover. A selected [parallel comparison](#specialists-and-alternatives) gives each alternative a separate checkout and branch. Only the main controller can publish to the approved destination.

Record the intended action before a provider write and its confirmed result afterwards. Keep the active step, verified results, approvals, usage and pending work together so a new process can resume.

### Launch and output contracts

Use Crossby's [preflight and read-only requests](https://github.com/ivanviragine/crossby/blob/main/docs/python-api.md). Verify the selected tool, access, route and structured output support. For typed results request a schema and consume validated JSON, including JSON-only success. A denial, timeout or missing assessment cannot pass. The reviewer works independently of the writer.

### Specialists and alternatives

Most changes use a single writer. These options are included in v2 and selected only when the recipe calls for them.

- **Specialist work.** A recipe can assign a specific job, such as documentation, to another writer. Hand over the relevant findings and return the result to the same run. Only one writer edits a checkout at a time.
- **Test first.** A test writer demonstrates the intended failing behavior on the starting code. A separate implementation writer makes the test pass. Show a broken test environment as a setup problem. Check the final test and implementation together.
- **Compare approaches.** Start two alternatives from the same inputs, with the cost and participants visible at launch. Show the differences and let the developer choose. Bring only the chosen work into the delivery branch and run the normal closing checks and review there. Keep other work recoverable until cleanup is approved.

### Worktree boundary

- Leave the developer's main checkout untouched. Reuse the task worktree on resume and feedback. If the destination already holds unrelated work, offer to park it intact.
- If a project needs environment setup, offer its trusted setup command at initialization. Run it once when preparing a new worktree. A setup failure gets its own recovery message.
- Preserve recoverable Git and working state before writing. Protect WADE state, Git configuration, hooks and trusted checks. Allow ordinary source, test, docs and dependency edits without folder lists. An untouched submodule alone needn't block work. Pause if inspection or recovery would be unreliable.
- WADE commits eligible edits under the project's normal hooks and signing rules. Leave closing keywords out of generated commits. Verify actual changes and preserve unexpected edits for the developer. Never discard work as an automatic repair. A check that changes the candidate cannot certify it.

### Resume in a predictable order

| Interruption | What WADE does |
| --- | --- |
| Sync, push or tracker update | Check the actual Git or provider result before repeating anything. Continue from a confirmed result. Stop if the outcome remains unclear. |
| Writing | Verify the previous writer has stopped. Show any edits made while parked. Offer once to include and recheck them. Declining keeps the run parked and the edits intact. |
| Check or internal review | Reuse the result for the same stage and unchanged inputs. Collect an existing result before paying for another attempt. A failed attempt cannot pass. |
| PR review | Refresh the published head, outstanding requests, reports and replies. Show who has responded. Resuming never sends another request by itself. |
| Decision | Show the outstanding question. Resume with the original approvals where they still apply. |

After recovery, confirm scope, history and remaining allowance. A changed candidate needs fresh judgments. A clean resume continues from the next unfinished action.

**Answering away from the terminal.** The developer can approve posting a specific scope question to the linked GitHub issue and name who may answer it. On refresh, match the current question and verified author before using the reply. Ignore unrelated, stale or superseded replies. A reply supplies context. Any new permissions still require the [normal approval](#who-can-approve). Local answers always work.

## 7. Requirements and planning

### Establish the scope

Check the previewed task against current requirements before publication. A change in dependency status affects eligibility. Treat changes to the title, requirements, accepted plan or prerequisite links as scope changes. A downstream task linking to this one leaves the agreement intact.

When scope changes, show the difference. The developer can accept the updated inputs and continue in the same run or stop with work preserved. Record the decision, keep spent allowances and repeat affected checks and review. Never treat a scope decision as permission to change the destination.

Only link a task for closure on merge when the work fully covers it. Make partial delivery visible in the PR. Check [GitHub's automatic closure paths](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue), including manual links, PR text and commit messages, before publishing or merging. If a partial fix would close an issue, pause for correction. Leave human text and published history intact.

A task is enough for a quick fix. Include a linked requirements document when relevant. Record the version used and show missing or changed requirements explicitly. `wade scope-check` compares the current work with the agreed scope and proposes follow-ups without writing to a tracker. Show the destination and obtain approval before creating a follow-up.

### From idea to tasks

1. Start with the brief. Ask only questions that change the work. For an open design choice, the developer can request a Comitia discussion and carry the selected approach into planning. Use the tool's planning interface through Crossby and collect the plan through an explicit handoff.
2. Validate each proposed task, its target and dependencies. A file handoff can use `PLAN.md` or `PLAN-<slug>.md`. Reject missing references and cycles. Run the selected [internal plan review](#internal-reviews) on the complete bundle and return findings to the planner before publishing tasks.
3. Show each task's estimated complexity alongside updates, dependencies and optional drafts. The developer can correct an estimate in the same preview. Reassess a changed plan before publication. Standard confirms once. Preapproved stays within the named destinations, limits and permissions. A local-only plan remains available.
4. Publish the approved items with their individual complexity labels, tags or body fields. Record each task's identity and base, even without a draft PR. Reconcile partial publication before retrying. Show which members and links remain.

One plan might produce an `easy` copy fix and a `complex` data migration. At implementation, each task uses its own current estimate. Both can reuse their accepted plans. The migration keeps its deeper implementation review and the project's PR review.

When an existing issue tracks the [combined feature](#target-a-shared-branch), link the new tasks as children and preserve the parent's own delivery target. Splitting the work or merging the last child into the integration branch leaves the parent open.

Draft PRs are optional planning output. Reuse the existing scaffold path with the [publication safeguards](#publish-once-and-recover-safely). A planning draft may start with an empty commit matching the pinned base. Keep the accepted plan in the PR body. Planning never marks it ready or requests code review. Implementation verifies the recorded repository, PR, branch, base and tip, starts there and updates that same PR. Normal implementation needs no scaffold.

### Knowledge

Workers can submit owner-bound observations with evidence under the existing [knowledge rules](knowledge.md). Keep them pending without interrupting delivery. Only an authorized acceptance step may commit a proposal before closing checks. Keep applicability, publication, usefulness and history independent. Neither a proposal nor a merge establishes correctness.

## 8. Reviews

### Three review stages

The stage describes **what is being reviewed and when**. An external tool can perform an internal review. For example, Magoo can inspect a branch before push or inspect the actual PR after publication.

| Recipe field | Review question | When it runs | Who responds to findings |
| --- | --- | --- | --- |
| `plan_review` | Does the plan cover the requirements, dependencies and acceptance criteria? | Before publishing tasks or implementing a new or changed plan | The planner revises the plan or explains a disagreement. |
| `implementation_review` | Does the tested change satisfy the task and plan without introducing regressions? | After sync and checks, before pushing code or promoting a draft | The writer corrects the implementation or disputes a finding. |
| `pr_review` | What does an independent reviewer find on the published PR? | Once the intended PR and ready head are confirmed | The developer or `wade feedback` addresses the findings on that PR. |

In this [migration](#edit-a-project-recipe), Comitia caught a missing rollback step. The planner revised the plan. The code later needed a focused correction. Magoo ran once.

```text
$ wade status
Task #84         Migrate payment records · migration
Plan             Passed · Comitia · round 2/3
Implementation   Passed · WADE / Codex · round 1/3 + 1 focused recheck
PR #112          Ready · Magoo · round 1/1 · 1 finding
Next             Inspect the finding with wade feedback
```

### Internal reviews

Each selected internal review must pass before its work advances. Use an independent, read-only reviewer. Supply the brief and complete plan for plan review. For implementation, supply the task, any accepted plan, base, actual changes and check results. Record the method and exact material reviewed. A substantive assessment with an empty findings list can pass. A blank response or the author's own assessment cannot.

**Challenge each finding.** The planner or writer checks the whole list, fixes valid issues and disputes others with evidence. The reviewer evaluates the revised work and the response within the [agreed rounds](#review-rounds-and-cost). Stop if the same disagreement persists and show both positions. A blocked plan stays editable. Do not publish it or start implementation while its required review remains unresolved.

If a disputed implementation finding is the only obstacle, the developer may explicitly share a **draft** for human review. All other checks still apply. Disclose the dispute, keep the task open and leave the run resumable. This earns no passing review or ready status. Converting an existing ready PR to draft requires explicit permission.

### Review on the published PR

After [confirming delivery](#publish-once-and-recover-safely), check the PR and head before starting Magoo or requesting GitHub reviewers. Defer requests while the PR is a draft. If a configured bot already reviews every push, observe it without posting a trigger. Otherwise honor existing requests and send an approved trigger at most once per bot and head. Retrying a failed request never republishes the PR.

Return the PR link promptly. `status`, `today` and the cockpit can report “Ready · waiting for review” and name the outstanding reviewer. Refresh on demand. A request, acknowledgement or lack of comments cannot establish approval. If a reviewer never responds, show the missing result and let the developer act. Keep prior reviews visible after a new push, with the commit each covered.

Send findings from a PR report into `wade feedback` even when nothing was posted to GitHub. A local report cannot grant a GitHub approval. A failed optional request leaves the delivered PR intact.

### Feedback on a published PR

`wade feedback` selects the open PR for the current branch or asks when ambiguous. An explicit target such as `wade feedback --repo payments --pr 107` also works. Verify the target and preserve its review requirements.

1. Show unresolved threads and relevant report findings together. Select what to investigate and which GitHub threads WADE may resolve. Finish or park any active writer first.
2. Show the push, selected thread resolutions and any proposed review request together. Approve the corrections as one run with its own implementation review limit. Check each claim and run normal checks after edits. Where enabled, focus implementation review on the corrections. Include a full round if unrelated edits entered the change. Push to the same PR and preserve its ready state.
3. Resolve only authorized, unchanged threads after confirming the push. Leave disputed threads open with evidence. The correction does not renew the PR review allowance. Show whether a new review is needed for the updated head and request one only within the agreed permissions and limits.

Use the provider for live threads and the saved report for local findings. Refresh before acting. [GitHub resolves a thread by ID](https://docs.github.com/en/graphql/reference/pulls#resolvereviewthreadinput), so check for new replies immediately before and after resolution. Reassess a new reply even if the thread now appears resolved. Other feedback appears on the next fetch.

### Using Comitia and Magoo

Use Comitia for the exact plan bundle, `magoo branch` for implementation review and `magoo pr` for the published PR when selected. Avoid automatically paying twice for the same method on identical code. If the recipe asks for both, show both targets and costs before launch. A branch result cannot be relabeled as a PR review.

Preserve each tool's native preview and permissions. Verify the exact target when the plan, branch or PR exists. Check the structured result and method evidence. Save disagreements. An advisory discussion, partial run, refusal or unresolved blocker cannot pass a required review. Follow up against the specific earlier run. Use Magoo's [structured, non-posting result](https://github.com/ivanviragine/magoo-pr/blob/main/docs/comment-delivery.md) by default. Posting comments requires separate approval.

## 9. Closing and publication

### What makes a candidate ready

Sync with the intended base before checking and reviewing. WADE needs a clean candidate, passing project checks, a current docs assessment and a passing result for each required internal review. Include applicable knowledge checks and the disposition of selected feedback. For `pr-only`, verify the agreed PR review path instead of expecting an internal code verdict. A failed or missing required review cannot become a skip.

Build the PR summary from the verified changes, results and remaining risks. If the base moves before publication, sync and reassess. Report conflicts that require judgment.

### When a change needs approval

**A dependency bump normally needs a fresh test run. A change to how a required check passes needs a decision.** Compare the trusted commands and the settings they use. For `pyproject.toml`, distinguish `project.dependencies` from relevant pytest, Ruff, mypy and coverage settings, including nested overrides. A change under `tool.hatch` matters when it affects the configured build or checks. The `tool` prefix alone tells us too little. Use the fallback below for uncertain inputs.

| Example | WADE's response |
| --- | --- |
| A library version changes in `pyproject.toml` and `uv.lock` | Record the actual inputs, invalidate affected checks and rerun automatically under the approved setup. |
| The same edit also excludes tests, disables lint rules or lowers required coverage | Show the rule that changed and its effect. Ask once before using it, then rerun. |
| The effect on verification cannot be established | Use the trusted check setup if it can still test the candidate faithfully. Otherwise explain the uncertainty and ask once for the specific change. |

Bind approval to the changed verifier and its inputs. Further changes to them invalidate it. Repeated runs of the same approved check need no new decision. Changing the trusted policy source needs separate approval. The candidate cannot waive a gate. A check only proves what actually ran.

### Documentation and check reuse

Inspect the primary README and declared documentation paths, including additions, removals and renames. An `updated` assessment cites changed docs. `not_needed` requires a reason and no documentation changes. Missing docs go back with other repairs. Run any configured docs check. A shared command can run once if it actually covers both code and docs.

Combine the docs assessment with implementation review when supported. If that review is skipped or cannot assess documentation, show a separate WADE docs assessment in the preview. Keep it focused on docs. Combine any repairs into one list for the writer.

Reuse a successful check only for the same tree, base, command, environment inputs and trusted settings. Rerun after edits. A changed candidate needs a current docs assessment, the selected implementation review and a fresh summary. An unchanged resume reuses completed work.

### Publish once and recover safely

1. **Recheck the target.** Confirm the current [task scope and closure intent](#establish-the-scope), base, branch, PR identity and candidate. If the base moves, sync and verify again. A changed target or unexpected remote commit needs attention.
2. **Push the verified change.** Record the intended update. Require the existing remote tip to be in the candidate's history and update only the expected tip. Verify the result before retrying an uncertain operation.
3. **Preserve the PR.** Create a new PR in the approved state or update the existing one. Preserve human content and embedded plans. A correction to a ready PR leaves it ready. Promote an existing draft only after the checks pass and readiness is authorized. Converting a ready PR to draft requires an explicit request.
4. **Confirm delivery.** Read back the actual PR, head and state. If promotion failed, retain the pushed work and retry just the unfinished step once verified. Use the confirmed state for [task status](#keeping-task-status-current). Start an authorized [PR review](#review-on-the-published-pr) only on the confirmed ready head and within the remaining limit.

A ready PR can still have unresolved discussions. Before a separately authorized merge, verify the current head and base, required PR reviews, CI, closure intent and the host's [conversation rules](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches#require-conversation-resolution-before-merging). Reuse WADE's [cleanup safeguards](../../README.md#commands-you-run) against the actual merge target. Task cleanup leaves the shared base and repository default intact. Preserve dirty work, active checkpoints, recovery records and run history.

## 10. Outcomes and usage

Keep the starting complexity, recipe revision, planning decision, actual tools and models, repairs, outcome and reported usage. For each review stage record the target, rounds, focused checks and actual outcome. Distinguish a skipped stage, a pending request and a completed review. Record each Crossby attempt ID with its result, including interrupted attempts. Unknown cost stays unknown. Missing usage never blocks delivery or certifies review.

Join those records to [Crossby usage history](https://github.com/ivanviragine/crossby/blob/main/docs/usage-history.md) and provider outcomes. Count a shared attempt once and a real retry separately. Include work that failed or never reached a PR. Keep advisory, disputed and confirmed findings distinct.

Use `wade stats` to compare recipes, tool pairings and reviewers on similar work. Show starting complexity and plan availability alongside sample sizes, missing data, cost, elapsed time, human intervention and rework after review. A quick fix and a migration have different starting risks. A higher pass rate alone says little about review quality.

## 11. The local cockpit

Open `wade ui` for the same daily view across registered repositories. Put current work, next actions, parked checkouts, PRs, failing checks, status suggestions and the standup together. Show evidence and freshness, including days with only non-WADE activity. When available, include calendar blocks, usage and quota. Open a task to see its recipe progress, checks and review reports.

Start implementation with a read-only view. Complete the following interactions for the same release.

- Link work, start a task, resume from a task or PR and act on a suggested status through the same services and confirmations as the CLI. Ask for each decision in the page. Several actions can run at once. Closing the tab or the server cannot cancel them.
- Let Frankie compare AI tools by remaining quota, and warn the developer once when an account passes a level they chose. Neither changes a tool or blocks work.
- Open Frankie from any page, action or terminal. Preserve the underlying work while asking about scoped evidence and drafting a task. Let the developer review the destination and contents, then confirm through the same Tasks action. For public WADE bugs, offer a separate GitHub form that the developer submits.
- List a repository's tasks, open any by ID, create one and start it with a chosen recipe and optional actions. Deliver work that began outside WADE. Send a parked question to one person on GitHub.
- Write or paste a plan, read its findings, edit it, publish its tasks and start them. Refuse an edit of an older version and keep the developer's text.
- Run the planner, writer and Comitia in terminals inside the page. Let the developer finish a session or stop an action. List and stop running actions from the CLI too.
- Attach to the verified live terminal for a managed session through a supported Crossby interface. Reconnect to that session without starting another writer. If the session ended, offer the checkpoint. Include upstream support in the work if needed.

Keep the browser local, restrict access to the developer and treat provider content as data. Refresh explicitly and show stale or unavailable sources. CLI and in-tool workflows remain usable with the browser closed.

## 12. Adoption and migration

### Start fresh

`wade init` proposes the repository's existing provider, detected default branch, documented check commands and a supported tool. Let the developer choose another [PR base](#target-a-shared-branch) for the project. Include the default recipe mapping without requiring configuration. Show where the choices came from, let the developer correct them and ask only for missing essentials. Never run a discovered script merely because it exists. A teammate can use the trusted project setup without repeating the wizard.

**The first run can start immediately.** `wade init` writes `.wade.yml` locally and leaves committing and publishing it to the developer. Until the file reaches the target base branch, `wade plan` and `wade implement` can use the exact setup the developer approved at init for this repository. Local edits need fresh confirmation before use. Once the base contains a config, that version takes precedence and the temporary local approval ends. A writer's worktree cannot supply its own rules.

Register separately with `wade repo add`. When the developer registers a checkout, enable activity hooks by default on supported tools. Preview the [WADE skill and shortcuts](#inside-a-coding-tool), local metadata, what each tool can see and any required host permissions. Show what works, when to reload and how to opt out. No separate settings file, external reviewer, calendar connection, browser or DALE import is required.

Keep the personal skill available outside managed worktrees and separate from replaceable methodology. Preserve existing skills, hooks and user edits on install, update and removal. Repeating setup cannot double-register handlers. Removing a repository or disabling collection stops observations there, including through shared hooks. Support a per-repository opt-out and a machine-wide off switch. Explicit commands remain usable with hooks off.

**WADE v2 writes and requires `version: 3` in `.wade.yml`.** Leave invalid or unsupported files untouched and explain how to replace them. If such a file is on the target base, stop managed delivery. Never fall back to local settings in that case. A checkout without a configuration file can still use the personal workflow. There is no legacy runner, automatic migration or resumption of pre-v2 sessions.

### Bring useful history forward

Offer a separate, optional, one-time DALE import. Preview selected repositories, date range, exclusions, activity, parked handoffs and eligible preferences. Preserve provenance and original times, deduplicate repeat imports and validate checkout links. Keep unsupported or ambiguous records visible in the import report. DALE Markdown checkbox identities can differ from WADE task identities. Require a verified mapping before linking.

Do not import credentials, live agent sessions, external write permissions or workflow receipts. Reconnect Calendar explicitly. A user can start with no history. There is no live DALE bridge or requirement to maintain two runtimes.

### One release

Build and test the [milestones](wade-v2-delivery.md#build-order) separately. Ship v2 once the entire map works together, including the cockpit, integrations and experiments. A feature can be optional to use and still required for release. Test common work with the defaults as well as projects that choose specialist methods, external reviews, parallel alternatives or remote answers. Keep the normal installation separate while developing v2.
