# WADE user guide

[About WADE](../README.md) · [Set up](setup.md) · [Everyday commands](commands.md)

- [Set up and preview a v2 task](#set-up-and-preview-a-v2-task)
- [Configure a project in Settings](#configure-a-project-in-settings)
- [Personal defaults and repository settings](#personal-defaults-and-repository-settings)
- [Configure a project from a terminal or coding tool](#configure-a-project-from-a-terminal-or-coding-tool)
- [Plan a change with v2](#plan-a-change-with-v2)
- [Work directly with the tracker](#work-directly-with-the-tracker)
- [Compare approaches and review a plan with Comitia](#compare-approaches-and-review-a-plan-with-comitia)
- [Publish a reviewed plan](#publish-a-reviewed-plan)
- [Deliver a change with v2](#deliver-a-change-with-v2)
- [Review and merge a published PR](#review-and-merge-a-published-pr)
- [Review code with Magoo](#review-code-with-magoo)
- [Choose a v2 recipe](#choose-a-v2-recipe)
- [Build a recipe in the browser](#build-a-recipe-in-the-browser)
- [Choose project methods](#choose-project-methods)
- [Give a specialist one job](#give-a-specialist-one-job)
- [Compare two implementations](#compare-two-implementations)
- [Track everyday work across tools](#track-everyday-work-across-tools)
- [Group repositories into projects](#group-repositories-into-projects)
- [Bring over a DALE history](#bring-over-a-dale-history)
- [Use WADE inside your coding tool](#use-wade-inside-your-coding-tool)
- [Ask WADE what to work on](#ask-wade-what-to-work-on)
- [Use the AI tool with room left](#use-the-ai-tool-with-room-left)
- [Create a task from chat](#create-a-task-from-chat)
- [See your day and link existing work](#see-your-day-and-link-existing-work)
- [Open the local cockpit](#open-the-local-cockpit)
- [Fit work into your day](#fit-work-into-your-day)
- [Compare delivery outcomes](#compare-delivery-outcomes)
- [Smart stats](#smart-stats)
- [Subscription estimates](#subscription-estimates)
- [Deliver work you already started](#deliver-work-you-already-started)
- [Check what's left](#check-whats-left)
- [Choose when to move tasks](#choose-when-to-move-tasks)
- [Connect a GitHub project board](#connect-a-github-project-board)
- [Keep a task in sync](#keep-a-task-in-sync)
- [Control reminders](#control-reminders)
- [Refresh coverage](#refresh-coverage)
- [Park and resume local work](#park-and-resume-local-work)
- [Task IDs and references](#task-ids-and-references)
- [ClickUp provider](#clickup-provider)
- [Markdown provider](#markdown-provider)
- [Reviews & bot triggers](#reviews--bot-triggers)
- [Worktree navigation](#worktree-navigation)
- [GitHub Projects v2](#github-projects-v2)

## Using WADE

### Set up and preview a v2 task

In the primary checkout of a new project, choose your coding tool, a check
that runs in this repository and an existing task ID. This example uses
Codex, `./scripts/check.sh` and issue 42 on the repository's default branch.
To target a [shared branch](commands.md#base-branch) instead, add `--base feature/checkout`
to `wade init` after creating that branch on `origin`.

```bash
wade init --ai codex --check ./scripts/check.sh
wade check-config
wade implement 42 --preview
wade implement 42 --preview --recipe rigorous --use-brief
wade implement 42 --preview --json
```

For a new Claude Code project, use `wade init --ai claude` with
[Claude Code 2.1.354 or later](https://code.claude.com/docs/en/model-config).
Crossby defaults to Sonnet 5.6 for medium and complex tasks and Opus 5.6
for very complex tasks. Existing projects keep their configured models.

For a new file, `wade init` suggests GitHub Issues unless it finds `ISSUES.md`.
Use `--provider github` or `--provider markdown` to choose explicitly. For
ClickUp, use `--provider clickup --team-id TEAM --list-id LIST` and keep
the token in `CLICKUP_API_TOKEN`.

Review the proposed file in your terminal. WADE saves `.wade.yml` locally
and leaves the commit to you. `wade init --yes` creates a draft only. To
change an existing v3 file, edit it directly and run `wade init` to confirm
it. Give your answer in the current terminal, page or conversation.

`wade check-config` validates the local file. For your own work, WADE uses
the primary checkout’s valid `.wade.yml`, including edits you have yet to
commit. An explicit base still selects the branch. When working on someone
else’s PR, WADE reads project settings from its base commit.

If the task, linked requirements or selected files change, WADE shows
the differences. You can accept the changes or keep the work as it is.
Changes to timestamps alone need no answer. A closed task or open dependency
is a warning. A reviewer typo can be corrected or skipped for this run.
WADE asks before pushing, merging, deleting a checkout or making a manual
status change. One launch approval covers the automatic task moves it lists.
Declining a push keeps the verified commit local.

You can start with read access. WADE checks write permission on the actual
GitHub destination at publication. If you need access, your verified work
stays local. Run `wade resume 42` after permission is granted.

The push question shows the outgoing paths, including project hooks and
`.wade` files, and the old and new object IDs of changed submodules. Only
the submodule pointer travels with the parent repository. Commit and push
any nested changes in the submodule separately. GitHub closing keywords
such as `Fixes #12` appear in this same decision. They can close issues
when merged to the default branch. Check the issue IDs against any tasks
that should stay open.

Changing a display preference in `.wade.yml` needs no separate answer.
WADE points out changes to check commands and the scripts they use.

The preview reads the task and verifies the remote branch. It shows which
recipe WADE selected, what will run and when it will ask for another decision.
It starts no writer and runs no checks or reviews. During delivery each
configured check has 15 minutes by default. For a longer suite set
`checks.timeout_seconds` in `.wade.yml`. WADE uses `5400` (90 minutes) for
its own full checklist. On timeout WADE stops the command's process group
and keeps the last lines of output with the failed check. You can retry it.

With `knowledge.enabled: true`, use `wade knowledge get` to read project
notes and `wade knowledge status` to see pending feedback. In a delivery
worktree, `wade knowledge feedback ID useful` records an observation against
the current task and run. Inspect it with `wade knowledge proposals list`.
Workers can keep going. The tracked notes and ratings stay unchanged.

To include an observation, park the task and close the writer. In a separate
terminal in that task's checkout, run `wade knowledge proposals accept ID`.
Use the proposal ID from the list. Review the note and destination before
confirming. The receipt is a local edit until you resume and include it in
the regular checks and review. Acceptance alone leaves the claim unverified.
Use `wade knowledge check ENTRY current --file src/retry.py --note 'Read the limit' --proposal ID`
to record evidence separately. To add a note of your own in the parked checkout,
use `wade knowledge add --session implementation --text 'Retry only once.'`.
See [maintaining project notes](https://github.com/ivanviragine/wade/blob/main/docs/dev/knowledge.md#maintaining-project-notes)
for tags, older entries, proposal decisions and duplicate checks.

### Configure a project in Settings

If this checkout has no `.wade.yml`, start `wade ui` online from an
interactive terminal. On **Today**, choose Claude or Codex and a model,
then **Start setup chat**. Ask WADE uses its bundled setup skill before
registration. It sends your messages and a short setup summary to the
chosen tool. The chat runs in a temporary directory. Keep credentials
in the private fields.

Ask what a feature does or choose **Explain this step**. A suggestion
changes the draft only when you click it. For GitHub, **Check GitHub
access** uses `gh` to read your account, repository access and whether
Issues are available. If prompted, run `gh auth login --hostname github.com`
in your terminal and retry. Tracker lookups are optional.

Select **Review** to see the complete `.wade.yml`, then **Continue** to
confirm the file in a separate prompt. You can decline and keep editing.
Saving a personal default, registering for Today, enabling hooks and
committing the file are separate decisions. If the assistant stops, you
can still edit and review the draft.

**Use terminal** opens the interactive tool with its usual checkout
permissions. Choose **Finish session** to review any proposed settings.

For manual setup, open **Settings** in `wade ui`. Choose the repository
on the left. WADE shows the tool, checks and tracker it found and flags
anything missing. This works before registration. The editor uses the
primary checkout even when you launch from a linked worktree.

1. In **Repository**, set the base branch, checks and required reviews.
2. In **Task tracker**, choose GitHub Issues, ClickUp or Markdown. You can
   connect an optional GitHub project board. For ClickUp, paste a personal
   API token and select **Connect ClickUp**, or choose **Use environment
   token**. Pick a workspace, space and list in order. **Enter IDs manually**
   also works offline. A pasted token is temporary and only browses lists
   and statuses during setup. For regular task access, export
   `CLICKUP_API_TOKEN` or your confirmed variable before launching WADE.
3. Use **Task statuses** → **Load statuses** to see the actual column
   or list choices. Choose one **Destination** for each stage and add other
   names under **Also recognize**. For example, both **Coding** and **Pairing**
   can count as **In progress**. Pick each name or press Enter after typing it.
   Select a name to remove it. Set [status rules](#choose-when-to-move-tasks).
   For example, map **In review** to **Peer review** and set **PR merged**
   to **Ready for QA** if QA still needs to sign off in ClickUp.
4. In **AI & models**, choose a default tool and set a model and effort
   by complexity. **Use Crossby defaults** fills the selected tool's
   rows. Under **Recipes** → **Edit recipe**, map complexity to a named recipe and
   [build your own](#build-a-recipe-in-the-browser).
   Models, effort levels, branches, loaded statuses and open tasks are
   dropdowns, here and on the other pages. The effort list follows the
   chosen model. Pick **Other…** to type a value that is not listed.
5. Review the diff and approve the file in the panel that opens.
   Commit `.wade.yml` when ready to share it. On another computer you
   can review and confirm the existing settings without rewriting them.
6. Open **Activity & skill** to register this computer or refresh an
   installation. Hooks default to on for new registrations. You can
   install the skill with hooks off. Reload your coding tools afterward.

Repository settings and personal setup have separate confirmations. A personal
tracker overrides the project for daily work. To use the project connection
again, clear that override in **Activity & skill** or run
`wade repo add . --use-project-tracker`. Use `--hooks` or `--no-hooks`
on `repo add` to change the current choice. Omitting both keeps it.

### Personal defaults and repository settings

Open **Settings → Personal defaults**. Choose **All repositories** to
reuse choices across projects, or **This checkout** to override them here.
Review the file path and diff before saving.

| File | What belongs here |
| --- | --- |
| `~/.wade/config.yml` | Personal tool, model, effort and provider timeouts. Starter recipe mappings and GitHub reviewers are copied into new drafts for review. |
| `.wade.yml` | Shared tracker, status mappings, checks, required reviews, recipes and team tool choices. |
| `.wade.local.yml` | Optional private tool, model, effort and timeouts in the primary checkout. WADE offers to add a local Git exclude rule on first save. |

A recipe can name a tool for a role. For the default delivery tool WADE
uses the checkout override, then the repository choice, then your global
preference. A tool that a fresh draft inherits stays out of the shared file.
Use **AI & models** to set a shared default for teammates. A dedicated
`wade config ask` choice still takes precedence for everyday chat.
Private files cannot change a tracker, run checks or remove a required
review. Keep tokens out of all three files.

Provider timeouts accept 1–120 seconds each. Environment variables take
precedence over checkout and global values. The built-in limit is 10 seconds.
To inspect or replace one layer from a terminal, use `wade config defaults`.
`--set` replaces the selected layer after showing a diff. Use `{}` to clear
it or `-` for JSON on stdin.

```bash
wade config defaults --json
wade config defaults --set '{"assistant":{"tool":"codex"},"timeouts":{"github":20}}'
wade config defaults --scope local --set '{"timeouts":{"clickup":25}}'
```

### Configure a project from a terminal or coding tool

In the primary checkout, ask the WADE skill to “show the models we use for
complex work” or “switch this project to ClickUp and use Code Review when
a PR is ready”. The skill can discover choices, explain a diff and give you
one command to confirm in a regular terminal. Run `wade repo add .` and
reload your tool to install or refresh the skill.

```bash
wade config show
wade config show --json
wade config propose '{"models":{"codex":{"complex":{"model":"gpt-6.2-sol","effort":"high"}}}}'
wade config apply PREVIEW_ID
```

Use the ID returned by `propose`. The JSON patch changes only named fields,
replaces a list in full and removes a key with `null`. Use `-` for JSON on
stdin. An optional `--revision` from `show --json` catches edits since you
opened the settings. For a fresh checkout, `show` suggests the initial file
and reports the tools Crossby found. You can also start with `wade init`.

The latest preview in each clone replaces the previous one. Only
`apply` with interactive confirmation saves the file and approves it for
first use. WADE leaves your index and commits alone. Once a target branch
contains settings, publish changes there for new deliveries to use them.

To look up ClickUp IDs, set `CLICKUP_API_TOKEN` outside the project. Use one
selection per command. A workspace is ClickUp's team ID.

```bash
wade config clickup
wade config clickup --workspace WORKSPACE_ID
wade config clickup --space SPACE_ID
wade config clickup --list LIST_ID
```

The space view includes lists inside folders and at the top level. The list
view shows the available status names. Use `--json` for scripts.
Discovery takes a custom token variable from your confirmed personal
connection or approved project file. Otherwise it uses `CLICKUP_API_TOKEN`.
Keep the token itself out of chat, patches and files.

### Plan a change with v2

For a well-defined fix start with `wade implement 42`. The `feature` and
`rigorous` recipes open a planner first if the issue needs a plan. WADE
reviews the proposal before launching the writer on that same task. A
blocked review leaves the work in place. Use `wade resume 42` to continue
with the findings. Plan corrections spend only plan review rounds.

Link a requirements file in a task or brief with `PRD: docs/retries.md`,
`[Spec](docs/retries.md)` or a list of links under `## Requirements`.
WADE reads the version on the selected base. The preview lists each
document fingerprint or explains what’s missing. All linked text documents
are available as files at their selected revisions. The preview includes
short excerpts and paths to longer documents. A Markdown heading such as
`[Spec](docs/design.md#retry-policy)` selects that section with its subsections.
Use a repository path or a GitHub file link on that base. A permalink to
a commit in the branch’s history keeps that version across merges.
External links stay visible without a download. Include relevant excerpts
in the brief.

A changed document shows a diff before work continues. For a reviewed
plan, run `wade plan --issue 42` again, then `wade resume 42`. You keep
your checkout, edits and review history. Checks and reviews of the
previous scope cannot certify the new one.

For a design session without implementation, start with a brief, a task
or your own files.

```bash
wade plan "Retry failed payments only once"
wade plan --issue 42 --base feature/checkout --preview
wade plan --issue 42 --from PLAN.md
wade plan "Split the rollout" --from PLAN-copy.md --from PLAN-migrate.md
wade plan --resume PLAN_ID --json
wade plan --resume PLAN_ID --from PLAN.md
```

A standalone session uses its own checkout and keeps the proposal local.
Save the plan ID to inspect or revise it. An accepted single plan for an
existing issue is available to `implement` in any checkout of this clone.
A change in requirements calls for revisiting the plan. A relabel can
change the next recipe without invalidating the plan. If a revised plan
still needs review, the preview shows how to finish it.

Replanning or choosing `--use-brief` keeps the accepted destination.
To change branches, use `--base` explicitly. The preview identifies
which rule selected the branch.

Use one Markdown file per task. Give it a single `# Title`, steps,
acceptance criteria and a `## Complexity` section containing `easy`,
`medium`, `complex` or `very_complex`. The optional `## Depends On`
section lists prerequisite filenames, one per line. Use `## Base Branch`
to specify another existing remote branch for a member of a split plan.
Before review, check each destination’s v3 `.wade.yml`. Publication requires
the same tracker and scope, including the ClickUp list, and a reviewed
recipe if any target requires plan review. Only the branch approved at
`wade init` can use that setup until its settings land.

Before handing off a draft or revision, the planner runs a **plan cleanup**
pass. It removes duplicate steps and checks scope, dependencies and acceptance
criteria across the whole proposal. Plans supplied with `--from` go directly
to validation and the configured review. Reusing an accepted plan leaves it intact.

In an interactive planning checkout, submit the answer with
`wade submit --plan /path/to/PLAN.md` or pipe one Markdown document to
`wade submit --plan -`. Use `--explain` to include evidence for a dispute.
Close the planner to start the review. Closing without a handoff leaves
the plan open. WADE never searches your tool history for an answer.

### Work directly with the tracker

```bash
wade task list --deps
wade task read 42 --json
wade task create --title "Describe retry limits" --body-file notes.md --label docs
wade task update 42 --comment "Reproduced on a slow connection."
wade task deps --check 42 43
```

With Markdown auto-commit enabled, WADE runs Git’s normal hooks and commits
only the task path if it was clean before closure. A file with staged or
unstaged edits stays uncommitted. If a hook adds other edits, inspect the
commit and paths in WADE’s warning.

These commands use the primary checkout’s tracker settings. They work from linked checkouts too. GitHub commands
use the repository on `origin`. ClickUp accepts a verified custom ID such as
`PAY-142`. With Markdown, check the displayed file path. A shared task file
can live outside the checkout. `task list` shows up to 50 visible tasks by
default. Use `--limit` to change that number. Dependency checks match ClickUp
custom IDs and native IDs from the same lookup.

For reads from anywhere, use the alias you registered with `wade repo add`.
An explicit `--repo` uses the same personal tracker and exclusions as
`wade today`. Use `--repo .` for the current registration. Without
`--repo` these commands still use the project's delivery tracker.

```bash
wade task list --repo payments --deps --json
wade task read --repo payments PAY-142 --json
wade task deps --repo payments PAY-142 PAY-143 --json
```

For a dependency check, include the referenced tasks. Each JSON result
names a `task` and the task it `depends_on`.

Creating a task, posting a comment and replacing a whole task body with
`task update 42 --plan-file PATH` require your confirmation. Read the task
again before retrying an interrupted write. WADE rechecks the task before
editing. A simultaneous edit on GitHub or ClickUp could still be overwritten.
Use `--comment` to add a note without replacing the body. To change a suggested status,
use the command from `wade today` separately. `task deps` checks the declared
links among the supplied tasks. It reports missing members and cycles,
leaving every description unchanged.

For [creation in chat](#create-a-task-from-chat), the assistant can run
`wade task create --repo payments --preview --json --title "Describe retry limits"`.
After you approve the exact draft, it repeats the same command, changing
only `--preview` to `--apply ID` with the returned preview ID.
Use the project alias even from another directory. Creation
always uses the project's configured tracker, including when personal reads
use a different one. The regular `task create` command still asks in the terminal.

### Assign ClickUp tasks

`wade task create` assigns a new ClickUp task to the account behind the
project's API token by default. Use `--assignee` to choose one or more people
instead, or `--unassigned` to leave it open for someone to pick up.
Supply numeric ClickUp user IDs or `me`. Repeat a flag or separate IDs with commas.

```sh
wade task create --title "Fix retries" --assignee me,123
wade task create --title "Triage timeouts" --unassigned
wade task update PAY-142 --assignee 456 --remove-assignee 123
wade task update PAY-142 --unassigned
```

On an existing task, `--assignee` adds people and keeps everyone else.
Combine it with `--remove-assignee` for a handoff. Use `--unassigned` alone
to clear all users. Omitting these flags on an update leaves assignments alone.
Make status changes separately. WADE shows the resolved user IDs for approval
and reads the task back to verify the change. If a group or missing account
prevents verification, manage that assignment in ClickUp.

In **New task**, fill in **Assignees** or select **Leave unassigned**.
In **Ask WADE**, describe who should be assigned and review the resolved IDs. For an open task, expand **Change assignees** on the
task page and select **Review changes**. Confirm the before and after lists.
These choices apply to individual tasks. Publishing a plan keeps its existing
assignment behavior.

### Compare approaches and review a plan with Comitia

For a single installed tool, choose `plan-claude`, `plan-codex` or
`plan-antigravity` for the Comitia plan reviewer in Settings. With a
recent Comitia, the picker shows compatible findings profiles and tells
you which tools are missing. The planning checkout checks the choice again
before generation. Older versions can supply names only. The native
preview still decides whether the exact material and permissions work.

For an open design choice, supply alternatives with the initial brief or issue.

```bash
wade plan --issue 42 --discuss "Retry in the request" --discuss "Queue a retry"
```

WADE shows your choices before starting. The optional [Comitia](https://github.com/ivanviragine/comitia)
CLI uses its `decision-debate` profile in the planning checkout. Read its
report and select the approach for the planner. You can pause here and use
`wade plan --resume PLAN_ID` to choose later. Skip `--discuss` for routine work.

Independently, set `plan_review: {runner: comitia, profile: prd-review, max_rounds: 2}`
in a [project recipe](#choose-a-v2-recipe) for an internal plan review.
`prd-review` is the default Comitia profile. Use a named Comitia recipe on
the target base to change the participants. Comitia shows its own plan,
access and approval prompt as configured. Each approved run reviews the
whole submitted bundle with its brief, requirements and any response to
the earlier review. Comitia keeps its own copy of the material.

An open blocker keeps the proposal editable. A revised plan uses the
specific earlier Comitia run and spends another full round. A refusal
spends no round. If Comitia returns a partial report, review its findings and choose
whether to proceed or retry. Continuing applies to this plan and run only.
The saved plan still shows the incomplete review. If a destination requires a
complete review, resume to retry the panel with the saved plan before writing
or publishing. If reading a finished panel fails,
resume the plan to retrieve the report without starting a new review.
Inspect the saved result and disagreements with `wade plan --resume PLAN_ID --preview`.
A design discussion alone gives no review credit. Reusing an accepted
plan skips both calls.

### Publish a reviewed plan

A plan stays local until you choose to publish. Use the ID from `wade plan`.
For example, check the split and correct the copy task's estimate before
creating the tasks.

```bash
wade plan --resume PLAN_ID --publish --preview
wade plan --resume PLAN_ID --publish --estimate PLAN-copy.md=easy
```

A correction goes through plan review again. The final preview shows the
tracker, dependencies, branches and suggested recipes. Confirm once. If a
write is interrupted, repeat `wade plan --resume PLAN_ID --publish` to
check what reached the tracker and finish the remaining work.

With `--issue 42`, one plan reuses 42 and its current estimate. A split
creates children and leaves 42 open on its own branch. For example,
the copy fix and a complex migration can both target `feature/checkout`
while the parent still targets `main`. Each child gets its own estimate.
Run `wade implement CHILD_ID` when its prerequisites are complete.

For optional draft PRs, include `--drafts` at publication. Each draft
starts with an empty commit and the plan. There are no review requests.
`wade resume --pr 107` shows the task to start. Implementation uses the
same PR after verifying its branch and tip. `--use-brief` removes the
old plan from that PR during delivery. Notes outside the managed sections
stay in place.

To include publication in the original planning approval, use
`wade plan "Improve retries" --publish-up-to 3`. WADE confirms the tracker
and branch at launch. It asks again if the reviewed proposal exceeds
the limit or uses another branch. Add `--drafts` if you want those too.
Before any publication starts, `--resume PLAN_ID --publish` selects tasks
only. Add `--drafts` to include draft PRs. Once a write has started, a
retry continues the same approved bundle.

### Deliver a change with v2

```bash
wade implement 42
wade implement PAY-142 --recipe feature --use-brief
```

Start in a terminal. For an easy task, one confirmation lets WADE create
an isolated checkout, run the listed setup, open the writer, then check and
review the change. It asks again before it pushes and opens a ready PR. A
GitHub origin with write access is required even when the task lives in ClickUp or Markdown.
A shared branch gets a plain issue reference. A complete fix targeting
the default branch can close its GitHub issue on merge. The preview shows
the intended reference.

The writer performs **code cleanup** before submitting a change or repair.
It checks the diff for accidental duplication, unused additions and temporary
diagnostics, then reruns affected checks after edits. Each alternative author
cleans up its own proposal within read-only access. Both plan and code cleanup
use the existing author session. They add no separate model launch, consume no
review round and leave worktree removal to the merge workflow.

The writer runs `wade submit` when ready. Repeat after a timeout to retrieve
the result. A quick fix includes one full implementation review and up to
one focused check of the correction. A broader rewrite or a new base can
require another full review. WADE asks before exceeding the limit. A dispute
can be explained with `wade submit --explain 'reason'`. Sharing a disputed
draft needs separate approval.

```bash
wade park --next 'Exercise the retry path'   # in the task checkout
wade resume 42                              # also answers a pending decision
wade resume --pr 107                        # same session by PR
wade resume --pr 107 --json                 # may refresh and save a verified PR link
wade resume --pr 107 --offline --json       # inspect only what is saved locally
wade resume --pr 107 --work 'Add a test'    # new work on a delivered PR
wade resume --pr 107 --update               # merge the latest base and recheck
wade resume --pr 107 --fix-ci               # give the writer the failed checks and logs
```

Close the parked writer before resuming in another terminal. If it is still
running, WADE shows its location or relays your decision. A delivered PR
opens no writer on lookup. Adding work keeps the base, checkout and PR
review allowance, with a fresh confirmation. On interrupted publication,
resume to verify the remote result before repeating a write.

If the writer needs clarification, keep the question with the work.

```bash
wade park --question 'Should the initial call count as a retry?'
wade resume 42 --ask alex  # optional, preview a comment on the linked GitHub issue
wade resume 42             # use a verified reply, answer locally or leave parked
wade resume 42 --answer "Retry once"  # supply the local answer directly
```

The suggested answer command includes the question tag so a delayed reply
won't answer a replacement question. Add `--offline` to save your answer
without starting the writer.

Parking is local. Posting needs your confirmation, including the exact
question, recipient and issue. Only the question goes into the comment.
The recipient starts a new comment with the short tag from the question
followed by a space and the answer. Resume checks for the latest matching
reply from that account. Use a new comment for a correction. Replacing a
question in the parked checkout gives it a new tag. If the connection
drops while posting, resume first. If the comment is missing, park the
question again in the task checkout before sending a replacement.

`wade today`, `wade status` and the cockpit remind you when to check for
a reply. Only a managed resume reads the issue conversation for answers.
Replies add context for the writer and reviewer. They cannot grant
permissions. For any task provider you can answer locally, even if the
tracker is unavailable. Delivery still needs the usual live checks.

For review comments, use the PR's existing checkout.

```bash
wade feedback --preview                     # open PR on this branch
wade feedback --repo payments --pr 107 --json
wade feedback --pr 107 --edit               # pick findings and allowed resolutions
wade feedback --pr 107 --recipe feature     # change the correction recipe
wade resume --pr 107                        # return to a parked correction
```

By default, `feedback` offers to investigate all open threads and saved
report findings for this head. Check the selection before confirming.
The writer explains each fix or dispute, for example
`wade submit --fixed '1=Added retry coverage' --dispute '2=Guard in parse()'`.
WADE checks the changes and applies the recipe's internal review to the
corrections. Edits outside the cited files require a full assessment.
The PR keeps its ready or draft state and remaining PR review rounds.
After verifying the push, WADE may resolve only the approved, unchanged
threads with a fix. Disputes stay open with local evidence. If a reply
arrives during resolution, run `wade feedback` again to see it.

### Review and merge a published PR

```bash
wade review pr --pr 107                     # reviews and the commits they cover
wade review pr --pr 107 --request           # confirm outstanding requests
wade merge --repo payments --pr 107 --preview
wade merge --pr 107                         # approve the actual head and target
wade merge --pr 107 --cleanup               # offer separate local cleanup
```

Omit `--pr` to select the current branch’s open PR. For a closed or merged
PR, pass its number to inspect review history. Only open PRs can be
adopted or receive new review requests. Use `--json` to inspect without acting.
Clones under the same user account share the PR's review history and
round count. If a repository is recreated at the same address, its PRs
start with their own review rounds. Request reviews or merge from the
clone managing the delivery.

If a teammate pushes a new head or retargets the PR, WADE still shows review
history and explains why requests are unavailable for that delivery. If the
number now refers to a different PR, inspect the saved delivery with
`wade resume --pr 107 --offline`. Use `wade adopt 42 --pr 107 --preview` to
inspect the new PR before choosing whether to manage it. `wade today` checks
the same PR identity before suggesting feedback or task closure.

If the connection drops while opening a PR, use `wade resume 42` with the
original task ID. WADE checks the branch for the existing PR before retrying.

Run `merge` from the primary checkout if you want to remove the task worktree.
If it's already merged, use `wade worktree remove 42` from the primary
checkout to request just the local cleanup. If a task has several checkouts,
use an exact branch or path from `wade worktree list`.

When the writer asks you to close it, return to the launching terminal.
WADE handles the GitHub review request there after the writer exits.
You can include the request at launch with `implement --edit` or `feedback --edit`. A quick
fix leaves it optional. The whole group uses one round for that commit.
Set `pr_review.max_rounds` in the recipe to allow another round after
feedback. Only a separate decision can extend the remaining allowance.
An interrupted request never republishes the PR. Check GitHub for an
unconfirmed request before contacting that recipient yourself.

`status` and `today` show who is still outstanding. The saved reply for a
selected review includes a project-specific command to check it, even for
bots that review automatically. `review pr` refreshes
the PR directly, including older reviews. A required GitHub review needs
each named reviewer or team to approve the current commit and each named
bot to return a clean result. For bots that already review every push,
include their names in `project.automatic_bots` as well as the recipe's
`bots` list. WADE observes them without posting a trigger.

Before merging, WADE checks the verified delivery, reviews, CI, GitHub
rules and task links again. After verifying the merge on the agreed base,
it can apply the status change included at launch. Cleanup keeps the
shared branch, default branch, remote branch and run history. A dirty or
parked checkout stays in place. Read the ignored paths in the cleanup
prompt before approving removal. Git also removes these files.

WADE passes model names such as `opus` through to the selected CLI. A reviewer
can return a useful answer even when an operation was denied. WADE keeps
valid answers and records the denial as a warning on the attempt.

When a command needs your approval, answer on the page or in the terminal.
Without an interactive prompt, WADE shows the question and a command with
`WADE_DECISION`. Review the action first, then use the displayed answer once.
A changed question needs its own answer. Piping a plain yes has no effect.

### Review code with Magoo

With [Magoo](https://github.com/ivanviragine/magoo-pr) installed, use
`implementation_review: {runner: magoo, profile: standard, max_rounds: 2}`
in a recipe to review the checked branch before pushing. WADE separately
checks task coverage and any requested documentation advice using
the writer's tool. You receive one list of corrections.

To review the **published PR**, choose
`pr_review: {runner: magoo, profile: deep, max_rounds: 1}`. Once the writer
shows the ready PR link, close the writer session. Check the launching
terminal for the Magoo result or a request to approve another round.
After an interruption, `wade resume --pr 107` shows a project-specific
command to check the review without spending another round.
A quick fix keeps PR review optional unless required. Select it with `--edit`
or run `wade review pr --pr 107 --request` later.

In **Settings → Recipes**, select **Magoo** for Implementation review or PR
review. Pick a named profile and expand its seats to inspect tools, models,
effort and lenses. The picker uses the installed Magoo CLI to read built-in,
personal and committed recipes at the current checkout. Local draft paths
stay in Magoo. If the CLI lacks recipe details you can still type a profile.
The launch preview checks the actual base and applied settings.
Use `magoo ui` in the same checkout to compare recipes and inspect lens
coverage before selecting a profile. To trace a finding through the review,
open the saved run with `magoo report 7 --open` using its actual run number.

The default Magoo profile is `standard`. At launch, check the tools and
maximum sessions per round. Selecting Magoo in both stages pays for two
separate reviews. Only completed full reviews spend rounds, including
those with blockers. Failures, interruptions and incomplete reviews keep
their usage records. A retry uses the same round. Each follow-up uses the
earlier complete run number with `--prior`. Use the same checkout for follow-ups
so Magoo can verify the earlier result.

Findings stay local. For a branch review, run the displayed `magoo report`
command from the original checkout. A disputed draft describes the need
for human review without copying the conversation into the PR body.
Use `wade review pr --pr 107` to check the published PR review,
then `wade feedback --pr 107 --edit` or the PR's page to work through them alongside any
GitHub threads. WADE treats open P0, P1 and explicit Blocker findings as
blocking. If a review stops early, WADE keeps confirmed findings and labels any
unclassified items. Continue the branch delivery with partial coverage or retry.
A required Magoo review needs a complete result for the current
head and base with those findings resolved. When the shared base advances,
use `wade review pr --pr 107 --request` for a new round. GitHub approval
rules still apply. To share comments, inspect and approve them separately in Magoo.

### Choose a v2 recipe

| Task | Default recipe | New plan review | Implementation review |
| --- | --- | --- | --- |
| Easy | `quick-fix` | Skip planning | One round |
| Medium or unspecified | `feature` | One round | Up to two rounds |
| Complex or very complex | `rigorous` | Up to three rounds | Up to three rounds |

Use a label or tag such as `complexity:complex`, or put `easy`, `medium`,
`complex` or `very_complex` at the start of the paragraph under a top-level
`## Complexity` heading. A recognized label or tag takes precedence.
Examples in code blocks do not affect the recipe. Check the choice with
`wade implement 42 --preview` or override it with `--recipe`.

Use `--use-brief` when the requirements are already clear. Implementation
review stays at the chosen depth. Choose `pr-only` by complexity or with
`--recipe pr-only` to skip internal implementation review. Set `pr_review: false`
to skip optional requests too. Stages listed in `project.required_reviews`
still apply.
For GitHub requests, `reviewers` accepts logins and teams such as `acme/core-team`.
Use `bots` for configured names such as `codex`. WADE checks support for
structured, read-only assessments before launch. If your writer cannot return
the required JSON, choose a separate implementation reviewer as shown below.
With `pr-only`, the writer’s tool provides the public summary and task coverage.

Here is a complete file for a project that uses a shared branch, asks Codex
to review implementations and names a GitHub bot for PR review.

```yaml
version: 3
project:
  base_branch: feature/checkout
ai:
  default_tool: claude
checks:
  code: [./scripts/check.sh]
recipes:
  by_complexity:
    very_complex: migration
  defaults:
    implementation_review: {tool: codex}
    pr_review: {runner: github, bots: [codex]}
  definitions:
    migration:
      planning: if_missing
      plan_review: {runner: comitia, profile: prd-review, max_rounds: 3}
      implementation_review: {max_rounds: 3}
      pr_review: {runner: magoo, profile: deep, max_rounds: 1}
```

Set `project.required_reviews: [implementation_review]` to require an internal
review for every change. Adding `plan_review` requires a reviewed plan even for
small changes. See [recipe selection](https://github.com/ivanviragine/wade/blob/main/docs/dev/wade-v2-spec.md#5-recipes)
for the three review stages, optional tools and round limits.

### Build a recipe in the browser

Run `wade ui` and open **Settings** → **Recipes** to see a recipe as a graph
of the stages WADE runs, from preparing the checkout to the merge. Each node
shows its tool, model and round limit. Dashed lines lead back to the stage that
takes over when something does not pass, such as a repair after a failed check
or missing documentation. WADE adds those paths and the required checks itself.

Recipes open in view mode. Explore a stage, switch recipes or try a different
complexity and plan without changing settings. Choose **Edit recipe** or
**Edit stage** to make changes. **View recipe** keeps any edits in the draft.

If a stage says **Reviewer needed**, use **Set shared PR review** to choose
reviewers, bots or Magoo for all recipes that inherit this setting. You can
also edit a specific recipe's **PR review** stage. Listing an automatic bot
in **Repository** only tells WADE that the bot runs on every push. Select it
under **Bots** as well. If PR review is optional for your team, clear it under
**Repository → Review requirements** and keep implementation review enabled.
`wade check-config` and setup check the automatic recipe choices before use.

To review implementations with Magoo in one kind of work:

1. Select **Edit recipe**. Enter a name such as `with-magoo`, choose `feature` under **Start from**
   and select **Create recipe**. A copy runs like its source. It keeps
   following your shared defaults for everything except what the source
   sets itself or a built-in does differently from `feature`, such as skipping
   the plan in `quick-fix`. A shared default can hide such a difference, so
   look at the copy again if you remove one. Only the built-in `quick-fix` makes the PR review
   optional.
2. Select the **Implementation review** node, choose **Magoo** and set
   **Maximum rounds** to 1. Every node opens its details below the graph.
3. Switch **Plan** between **No plan yet** and **Accepted plan**. An accepted
   plan skips planning and plan review for that task. The recipe itself
   stays the same.
4. Choose a task and select **Preview this task** to see what WADE would do
   with your unsaved settings. The online page reads the task and starts
   nothing. The graph shows the checks for that task using the current
   project rules. Change or clear the task to see the draft again.
5. To use the recipe automatically, choose it under **Select by complexity**.
6. Select **Review changes** to check the exact `.wade.yml` diff, then approve
   it. Other settings and comments stay as they are.

Commit the file to the base branch. You can then also name the recipe for one
task with `wade implement 42 --recipe with-magoo`. Adding `--preview`
shows the same facts as the page. If the project requires a review that the
recipe skips, the page says so and keeps the stages open for you to change.

### Choose project methods

Recipes choose who does each job and how many reviews to run. Methods are
the instructions WADE gives those participants. To customize them, add
`methods` at the top level of `.wade.yml`. Omitted roles keep their built-ins.

```yaml
methods:
  planner: builtin:planning
  plan_cleanup: builtin:plan-cleanup
  plan_review: builtin:plan-review
  writer: path:team/methods/build
  implementation_cleanup: builtin:code-cleanup
  implementation_review: project:review
```

This example uses the [shared branch from the recipe above](#choose-a-v2-recipe).
Land the edited `.wade.yml`, `team/methods/build/SKILL.md` and
`.agents/skills/review/SKILL.md` together on that branch. If you use the
repository default, land them there and omit `--base feature/checkout` below.
A `path:` points to the directory. A `project:` name looks in the project's supported skill
folders. [Method lookup](https://github.com/ivanviragine/wade/blob/main/docs/dev/skills-system.md#recipe-methods) describes
how WADE handles multiple matches.

```bash
wade skills list
wade skills check --base feature/checkout
```

`list` shows the primary checkout's current settings. `check`
verifies all six methods on the selected target. Check that the output names
`path:team/methods/build` and `project:review`. Otherwise you may have
verified an older configuration. A run saves the instructions for
the roles it uses. Comitia and Magoo manage their own reviews. To check
the personal commands installed in your coding tool, use `wade repo list`.

### Give a specialist one job

Add either writer to a named recipe. For example, this team wants a
regression test before implementing a fix, and a separate docs writer
if review finds missing documentation.

```yaml
version: 3
ai: {default_tool: claude}
checks:
  code: [./scripts/test.sh]
recipes:
  definitions:
    regression:
      planning: direct
      test_writer: codex
      docs_writer: claude
```

Run `wade implement 42 --recipe regression --preview` to see the participants
and checks. Remove `--preview` to start. WADE asks each specialist for exact
edits in a fresh read-only session and applies them in the task checkout.
The implementation writer keeps the normal interactive session. Approving
a test-first run includes executing the proposed tests in your project
environment before implementation starts.

**Test first.** WADE checks the starting code, then runs the test writer's
choice of a listed code check with just the proposed test changes. Use a
test command that exits 1 on a failing assertion and includes its message
in the output. WADE shows the expected failure it actually observed before
launching the implementation writer. Keep the demonstrated test intact.
You can change other tests in the same file. WADE checks the combined
change and asks before replacing the check if base rules change.
Use `project.tests` to add
test locations outside conventional test directories and test filenames.

If the setup fails, correct it and resume. WADE can retry the check without
buying another test-writer call. If the test already passes or fails for
another reason, inspect it in the task checkout. Correct the proposed test
files and confirm your edits on resume to try the same expected failure
again. Keep unrelated edits separate until the failure is reproduced.
To request a replacement, restore the starting files there and resume.
Choose a recipe without `test_writer` when
adopting existing work. PR feedback corrections skip the test-first step.

**Documentation advice.** The default is to include documentation in the
assessment. Set `docs_check: false` in the recipe or its defaults to skip
it. Task coverage, the public summary and project commands still run. A
configured `docs_writer` can propose missing documentation without spending a
repair. A missing explanation or an unsuccessful documentation proposal is
advisory. Test and documentation proposals may include explicitly marked
supporting files alongside the primary changes. A regression can fail with
any positive exit code if the expected assertion is present in test output.

**Helpers.** Set `helper_timeout_seconds` in recipe defaults or an individual
recipe. It defaults to 900 seconds. Code reviewers, comment advice and scope
checks can inspect project files and available Git history. Excerpts link
to full temporary inputs, including long conversations and local changes.
Unanswered comments remain pending. Submit `--fixed` or `--dispute` for
the numbered items you can answer, with evidence for each.

### Compare two implementations

Use this when there are two plausible ways to solve the task. Add a named
recipe to `.wade.yml` on the target branch.

```yaml
recipes:
  definitions:
    compare:
      alternatives: [codex, claude]
      writer: claude
```

Run `wade implement 42 --recipe compare --preview`, then remove `--preview`
to start. Both tools need structured read-only support. The preview lists
two model calls in addition to the recipe's normal reviews. The actual price
depends on the tools and their plans.

WADE starts the two calls together, each in its own local branch and
checkout. Both start from the same commit, including any demonstrated
failing test. A looks for a direct fix. B looks for a way to simplify
the logic within the same scope. WADE shows both summaries, their changed
files and the difference between them. Use the printed Git commands to
inspect the full changes.

Choose one in your terminal or park the decision. `wade resume 42` shows the
saved options again without spending another pair of calls. You can also
continue with the regular writer, including when a proposal fails. If
you change the task or edit the delivery checkout while parked, the
writer can continue on your current files. If a tool fails its setup checks
before either call, fix the problem and resume to try again.

The comparison branches hold local snapshots. Choosing one stages its
changes in the prepared task checkout. Normal commit hooks, sync, checks,
docs assessment and reviews run there. The regular writer handles repairs.
If a tool returns a valid response but WADE cannot apply the edits,
`wade stats --json` reports `proposal_failed` and keeps any reported cost.

The comparison branches stay local. After merge, `wade merge --pr 107 --cleanup`
asks separately before removing clean comparison checkouts and their local
branches, including the unpublished option. Adopting existing work and
responding to PR feedback use the existing implementation. Set
`alternatives: false` to turn off an inherited comparison in a recipe.

### Track everyday work across tools

In a terminal, register a checkout once. This works without `wade init` or an
AI session. The preview lists the linked worktrees' shared scope, supported
tools and settings files before you confirm.

```bash
wade repo add ~/work/payments --as payments --exclude 'private/**'
wade repo list
wade activity sync --repo payments --dry-run
wade activity sync --repo payments
```

Registration enables activity hooks by default in detected Claude Code, Codex
and Cursor installations. Reload the tools and review their permission prompts.
WADE uses the same installation that registered the repository. It leaves host
permission settings alone. A separate clone or submodule needs its own
registration. For a submodule or a checkout created with `--separate-git-dir`,
register its primary checkout first so WADE can find its linked worktrees.

After moving or upgrading WADE, run `wade repo add .` again in a registered
checkout with hooks enabled. This refreshes the shared hooks and skills
using the installation you ran. To enable collection and refresh just the
hooks, use `wade activity on`.

Codex and Claude Code use **WADE · Loading workspace context**, **WADE ·
Recording activity** and **WADE · Checking task updates**. In Codex, review
changed commands in **Settings → Hooks** or `/hooks`. Codex skips untrusted
hooks until you approve them. Cursor identifies the hooks by their
`wade.hooks.activity cursor` commands.

If a tool's JSON settings contain duplicate keys, WADE names the file and
leaves it untouched. Combine the duplicate entries before retrying hook
setup with `wade repo add . --hooks`. Other tools can still register.
If this happens during removal, WADE still stops tracking that repository
even though the tool keeps the hook.

The hooks run locally. They record start and stop, confirmed edits and hints
to refresh a PR after a successful action. A clean session with nothing
pending opens silently. You may see a reminder for a checkpoint,
uncommitted changes or a pending task update. Hooks never contact the tracker
or change a task. To recover missed commits, `activity sync` imports the last
seven days by default. Use `--days 1` for the last 24 hours. Git's configured
email must match the author or committer. Repeating the import is safe.

Personal records under `~/.wade/personal/` contain times, tools, checkout and
branch details, commit IDs, paths and PR numbers. Activity records omit file
contents, conversation text and shell commands. Repeat `--exclude` to add
relative paths or Git-style globs. For example, `**/secret.env` covers the
root and all subdirectories. Rules can only exclude. Team settings in the primary checkout's
`.wade.yml` can add `exclude: {paths: ["generated/**"], branches: ["private/*"]}`.
Updated filters apply to the next observation and to reads of saved activity.

Use `wade repo add . --no-hooks` for manual use, or
`wade activity off --repo payments` to pause collection.
Run `wade activity on --repo payments` to restart.
Omit `--repo` for the machine switch. Switching
it on preserves per-repository opt-outs. Explicit commands still work.
`wade repo remove payments` stops tracking without deleting history or work.

### Group repositories into projects

A personal project groups registered repositories on this computer. A
shared library can be in several projects. Each repository keeps its own
tracker, recipes, exclusions and permissions. Start with the aliases from
`wade repo list`, or use `.` for the current repository.

```bash
wade project create Payments api web
wade project add Payments shared-ui
wade project create "Mobile app" ios shared-ui --color violet
wade project list
wade today --project Payments
wade standup --project "Mobile app"
```

`wade project remove Payments shared-ui` leaves the library registered and
in **Mobile app**. Use `rename`, `color` or `delete` to change the group itself.
The [local cockpit](#open-the-local-cockpit) offers the same controls under
**Projects**, where you can also register several repositories at once.

Use `--project NAME` for a group, `--project none` for ungrouped repositories
or `--repo ALIAS` for one repository. Pick one filter per command.
`status`, `today`, `next`, `standup`, `day-plan`, `week-plan`, `ask`, `ui` and
`jobs` support these filters. `activity sync --project NAME` imports commits
from all members. `jobs stop ID --project NAME` only stops an action within
the group. To read an individual task, choose a member explicitly, as in
`wade task read --repo api 42`.

Your projects are in `~/.wade/personal/projects.json` on this computer. The
commands for a [GitHub Projects board](#github-projects-v2) are now under
`wade board`. Their earlier names under `wade project` still work.

### Bring over a DALE history

This is optional. Register your checkouts first. You can use WADE without
DALE installed and start with an empty history.

```bash
wade import dale --repo payments --from 2026-12-01 --to 2026-12-15
wade import dale --repo payments --from 2026-12-01 --to 2026-12-15 --apply
```

The first command previews. Repeat `--repo` to select more repositories. The
default covers all registered checkouts and the last 30 local dates. Use
`--source DIR` to select a copy of `~/.dale` or `--json` for the complete
read-only preview. Review the next steps and skipped records before approving.
WADE applies DALE and WADE exclusions, keeps original event times
and verifies commits against Git. A second import skips existing records.

DALE observations appear in the daily views with their source. Imported
handoffs keep the next step and changed paths. Resume them by checkout or
branch. Existing WADE checkpoints and links take priority. To associate
work with a task, verify the target with `wade link` in that checkout. In
particular, DALE checkbox keys can differ from WADE Markdown IDs.

WADE can copy the standup format when you have no preference set. It leaves
DALE's files alone. Credentials, calendar connections, sessions, permissions
and check or review results never transfer as authority. Connect calendar
access separately.

### Use WADE inside your coding tool

Confirm the personal setup in `wade repo add`, then reload your tool. Ask
“use WADE to link this branch to PAY-142” or “park this and remember to
test the retry”. Later, even in a different tool, ask “resume PAY-142” or
“resume PR 107”. A bare number selects a task. For “show me where I left
off on PR 107”, the skill uses `wade resume --pr 107 --json` to inspect
the handoff without continuing a managed run.

| Shortcut | Claude Code | Codex | Cursor |
| --- | --- | --- | --- |
| Status | `/wade:status` | `$wade:status` | `/wade-status` |
| Today | `/wade:today` | `$wade:today` | `/wade-today` |
| Next | `/wade:next` | `$wade:next` | `/wade-next` |
| Ask WADE | `/wade:ask` | `$wade:ask` | `/wade-ask` |
| Standup | `/wade:standup` | `$wade:standup` | `/wade-standup` |

Use the general `/wade` or `$wade` skill for other requests. For example,
say “start PAY-142 here”. WADE checks the task and links the current branch.
For an eligible ClickUp task or GitHub project card, answer “yes” to move it to In Progress.
Keep coding in the same session. When the PR is ready, say “move PAY-142 to
In Review” or “remind me in two hours”. Plain issues and Markdown tasks
support verified closure.

The skill calls the installation you used for setup. It can apply a
[verified status change](#keep-a-task-in-sync) or [create a task](#create-a-task-from-chat)
you approve in chat. Status, Today, Next and Standup are read-only shortcuts. For a managed
recipe, ask for `wade implement` and confirm the launch in a terminal.
A standup stays in your conversation. The tool can read the command
results, including task and PR details.

Personal skills work with hooks off, including with `--no-hooks`. Check
`wade repo list` for the installed names. If a name is taken, use the CLI.
Repeat `wade repo add` from the new installation to refresh unchanged
copies, then reload the tool. Removing the last registration removes WADE's
unmodified copies.

### Ask WADE what to work on

Run `wade ask` from any folder after registering your repositories. WADE opens an
interactive AI tool through Crossby. Ask why a task ranks first, what blocks a
release, or what to pick if you have twenty minutes. Follow up in the same
conversation as your priorities change.

```bash
wade ask
wade ask "Which reviews could unblock someone else?"
wade ask --repo payments "What can I finish before my next meeting?"
wade ask --project Payments "Which PRs need my review?"
wade config ask                             # show your default and installed tools
wade config ask --tool codex --model gpt-6.2-sol --effort high
wade ask --tool claude                      # just for this conversation
```

On first launch, choose an installed tool and decide whether to remember it.
Use `--tool` to skip saving and try a tool with its own defaults. Add
`--model` or `--effort` to override them. Without `--tool`, overrides
apply to the saved choice for one session. To replace that choice, run
`wade config ask --tool TOOL` with the options you want to keep.
Claude Code and Codex receive WADE's instructions even when the session
opens idle. For other tools, include a question so WADE can send those
instructions with your opening message.

In the cockpit, select **Ask WADE** on any page or press **⌘K** / **Ctrl+K**.
On desktop, the drawer and the running Ask terminal leave the page beside
them available. Drag the left edge to resize the drawer. With that edge focused, use the
arrow keys, Home or End. Phones use the full width.
An empty question follows the page. A draft keeps the page where you
started typing. Select **Use current page** to keep the question and
change its context. **New chat** asks before discarding an unsent question.

Choose Claude Code or Codex, check the folder, and remove any page details
you don't want to share. **Start terminal** opens a regular session. It uses
your tool's normal permissions, hooks, MCP and project instructions. Without
a question the terminal waits for your first message. Select a worktree when
a task has several. The session keeps its original folder as you navigate.
Use **Continue session** to return to it or start another one elsewhere.
Inside a page session, `wade ask --page` reports the current page.

In a terminal, `wade ask` opens the current checkout. Pass `--worktree PATH`
to select another, or `--repo ALIAS` for a registered repository. Use
`--all` to open `~/.wade/ask` with all registered roots available.
`wade ask --json` prints the daily briefing without starting a session.

#### Use the AI tool with room left

The chat reads your account limits the way `crossby usage` does. Ask “Which AI
tool should I use next?” or ask what to pick up. If the tool that a recipe
would use is close to its limit, the answer names a recipe that uses another
one and says when the limit resets. You still choose the recipe and start the
task. A tool without a reading is unknown, so WADE never presents it as free.

To hear about it before you run out, open **Usage** and set **Tell me when a
limit reaches**, or use the terminal.

```bash
wade config usage-alerts --at 80
wade config usage-alerts --off
```

While `wade ui` is open online, WADE checks every five minutes. It sends one
desktop notification for each limit until that limit resets, and shows it
above every page with **Ask WADE**. If this computer refuses a notification,
the next check tries again. Notifications use `osascript` on macOS and
`notify-send` on Linux. On other systems the alert appears in the page only.
Nothing is checked until you set a level.

This was called Oracle before. `wade oracle` and your saved default still
work. Repeat `wade repo add .` to replace the shortcut in your coding tools.

#### Create a task from chat

Ask the assistant for a draft. Check the destination, title, body and labels.
Say yes to create it, suggest edits for a revised draft or decline. One
approval creates one task. The draft stays usable until it changes or is
consumed. After an uncertain response, check the tracker before retrying.

The assistant runs `wade task create --repo ALIAS --preview --json` with
the draft fields, then repeats the same arguments with `--apply ID` after
your approval. The ID applies only to that draft and destination.

### See your day and link existing work

Run these commands from any registered checkout. You can use them on days
when you never start a WADE session.

```bash
wade status --repo payments
wade today
wade next
wade standup --format markdown --plan "Reproduce the retry with two workers"
```

`status` shows local changes, parked notes, tasks, PR destinations, reviews
and CI. `today` shows what needs your attention and why. `next` returns the
first actionable choice and leaves it up to you to start. `standup` separates
observed activity from explicit plans. It counts your reviews on the local
date you submitted them and labels incoming and automated reviews separately.
Use `--date YYYY-MM-DD` and `--format plain|markdown|slack|json`. Nothing is
posted. The four commands support `--offline` and `--json`. Limit the view
to a [project](#group-repositories-into-projects) with `--project NAME` or one
repository with `--repo ALIAS`. Use `--repo .` from any of its worktrees.

Today keeps earlier merges out of the current queue unless there is new activity,
an open task, parked work or another reason to act. Search the cockpit, open
**earlier PRs**, or use `wade status` to inspect the full observed list. Standup still
includes the evidence for the date you choose.

WADE reads the tracker in the primary checkout's v3 settings, or GitHub
Issues for a GitHub origin. You can connect a tracker just for your personal
views, even without project setup. Use a variable name with `--token-env`
and keep the [ClickUp token](#clickup-provider) in your environment.

```bash
wade repo add . --as client --provider clickup --team-id WORKSPACE --list-id LIST \
    --token-env CLIENT_CLICKUP --exclude-list PRIVATE_LIST
wade link PAY-142
wade park --next "Try two workers and check the timeout"
wade status
wade resume --pr 107
```

Use `--provider markdown --tasks-file team.md` for a local task file.
`wade link` checks the exact ID and associates this checkout's branch with
the task. For ClickUp you can also use a verified custom ID. Replacing a
different link requires confirmation. `wade unlink` removes the local task
association and keeps the checkpoint and verified PR. Neither command
edits Git or the tracker.

`wade start PAY-142` also marks work as started locally, so a supported
status suggestion appears immediately, even before the first edit.
It leaves your branch and files in place and launches no writer.
For GitHub issues, [connect a project board](#connect-a-github-project-board)
to get intermediate moves.

### Open the local cockpit

Today labels direct requests **For me**, requests to a team you belong to
**My teams**, and PRs whose head changed since your last submitted review
**Follow-ups**. A direct request takes priority over the other two. WADE
checks membership when it sees team requests. An incomplete organization
read appears in the source gaps. You can still open the PR on GitHub.

Start `wade ui` in your terminal. In a fresh online view without path or
list exclusions, choose **Preview in Magoo** on a direct review request
to check the current head and base and see the proposed non-posting panel.
Copy the command into that repository to open the PR in Magoo. Inspect its
settings there before starting. This preview spends no review round.

Expand **Local reviews** and check a repository for Comitia turns and
unposted Magoo drafts. With recent versions, `comitia runs --worktrees`
and `magoo runs --worktrees` identify the original store for each run.
Read a finished report by its store and number after a checkout is removed.
Resume or post only in the original checkout. Older runs without a saved
repository identity stay in their original history. WADE hides this list
when exclusions are set because the index cannot verify their scope.

```bash
wade ui
wade ui --project Payments
wade ui --repo payments --offline
wade ui --quota claude/claude-opus-5.5
```

The cockpit follows your device's light or dark appearance. Use the theme
icon next to **Refresh** to pick **Light**, **Dark** or **System**. WADE keeps
your choice on this computer for the next `wade ui`.
Select the WADE logo to return to **Today**.

Open **Today** for the same queue as `wade today`, including changes made
outside a WADE run. The first card says what to do next. Below it the work is
in groups: **Waiting for you**, **WADE is working**, **In progress**, **To do**,
**Open PRs from others** and **Done today**. Other checkouts and earlier PRs
stay folded at the end.

A line of dots shows how far each delivery or PR is, from the first change to
the merge. Green stages are done, blue ones run, amber ones wait and red ones
failed. When one click can take the next step, the row has a button for it,
such as **Merge**, **Answer**, **Watch** or **See what failed**. Your PR leads as
**ready to merge** once GitHub allows the merge, the checks pass and the
reviews are done.

Select a row to open its page. Back returns you to the same row.

Press `/` on any page, or select **Find**, to open a task, PR, branch, plan or
page by any words in it. An exact task ID works even when no list shows the
task. Paste a PR link to find it in the current view. WADE matches the
host, repository and number. If a task list or the plans list is unavailable,
**Try again** retries the failed sources and keeps your search text.

The button next to the logo chooses what every page shows: all repositories, one
of your [projects](#group-repositories-into-projects), or a single repository.
Every page follows it, and so do the running actions at the top, **Ask WADE**,
the repository that **Settings** opens and the choices in a form. **Find** lists
the work in view first and the rest after it. If something else waits for you,
**Today** says how many items, and the line of running actions says how many
questions. One click shows them. A task that several repositories list shows in
each of them. Its checkouts, PRs and actions stay with the repository that has them. Your calendar and AI account limits belong to no
repository, so they stay the same. Desktop notifications still cover every
repository, because they are for when no page is in front of you. A reload keeps the choice, and a new tab starts with everything.
`wade ui --project Payments` starts with that project, and you can still choose
another one. With `wade ui --repo payments` the page never shows anything else.

**Manage projects** opens the **Projects** page. Each card draws the project and
its repositories as a tree, with what needs you, what WADE is working on and
the open PRs. Create, rename, recolor or delete projects there and tick their
repositories. Changes apply at once. If someone deletes the project you are
looking at, the page says so instead of showing everything.

**Add repositories** on the same page registers several at once. It looks one
level below the folders that already hold a repository of yours, and only when
you select it. It lists the name and folder of each new repository and reads
none of their settings. Add one from anywhere else by its path. Tick the ones
you want and optionally choose a project. Activity hooks are on by default. You can turn them off for the
selection before reviewing the setup. Approve the batch once. If the page
offers a terminal command, it carries the same selection and settings.

The page opens at once with what this computer already knows. **Updating…** at
the top means that GitHub and your trackers are still being read. The
repositories you are looking at go first. If time runs out, the others show what
was last known, with its time.

After a break of half an hour or more, **Since you left** opens **Today** with
what happened meanwhile: merged, closed and new PRs, answers to yours, tasks that
can start and actions that ended. With a project or repository selected, **Got it**
clears its updates and leaves the others for when you switch back. Choose
**All repositories** to acknowledge the whole summary.

**Tips** shows up to three things worth a look, each with a button to the page
about it:

- An open AI tool has written nothing for ten minutes, so it may be waiting for you.
- A merge finished the last thing that a task waited for.
- Two open PRs change the same files.
- A merged delivery still has its checkout.

Both come from what WADE already reads. They use no AI tool and change nothing.
A tip that you dismiss stays away until its facts change. For overlapping PRs,
a different target branch or set of shared files brings the tip back.
`~/.wade/personal/visits.json` stores visit times, repository names and
dismissed tip identifiers. It contains no file names or PR text.

**WADE check** adds a heads-up from an AI tool. It is off until you select **Set
up** under **Tips** and choose:

- What it looks at: CI failures, reviews and approvals, merging, AI tools at work
  and next tasks, plus one line in your own words, such as “PRs that wait more
  than a day”.
- Which repositories, once you have a project: all of them, one project or those
  without one. This does not follow the choice in the header. If someone deletes
  the project, the check stops and says so.
- How often: every 15 or 30 minutes, or every 1, 2 or 4 hours. **Check now** runs
  one at once.

Each check sends the titles, dates and states of that work to the assistant that
you use for **Ask WADE**, which has to be Claude Code or Codex. It never sends
code, comments or excluded work. The answer is one heads-up at most, and
usually none. It appears under **Tips** with the facts that WADE checked and the
name of the tool that suggested it, and leaves when that work changes. WADE
drops an answer about anything that it did not send, repeats a heads-up only
after such a change, and never acts on one.

**Find out why CI failed** is a separate choice, off at first. The check then also
sends the end of the output of failed checks, for up to two of your PRs. It
leaves out every check that mentions an excluded file anywhere in its output.
With that, the heads-up names the likely cause and the PR's page shows a prepared
fix. Edit it and select **Fix CI with this**, and WADE asks before it starts. On
a PR that WADE did not deliver, **Copy fix** takes it to another tool. The
suggestion leaves when the PR gets a new commit or one of those checks runs again.

If the heads-up can't wait and you are not looking at the page, it also arrives
as a desktop notification. The switch for notifications about actions covers it.

Checks run only while `wade ui` is open online. A check without anything to look
at uses no AI tool. The next one waits while nobody has used the computer for an
hour, while that AI account has used 80% of any of its limits, and while WADE
cannot read its limits. **Check now** works in all of these cases. On Linux, only
a look at the page counts as use. WADE saves your choices, the time of the
last check and which heads-ups you had, but not their text, in
`~/.wade/personal/heads-up.json`.

The **Standup** panel beside the work covers your last working day and today,
ready to copy. It looks back up to a week, and on Monday it includes the
weekend. Select a project or repository to see and copy only its update,
including its own last working day. The link below the panel opens the same update with
the evidence for each observation. For an opened or updated PR, “ready
for review” means the PR is out of draft. The update also includes known
CI failures and requested changes, so they appear in the copy you share.

**Today** reads its sources again about every five minutes while you look at
it, and when you come back to it. With many repositories it does so less often.
Use **Refresh** to read them at once.
The last panel says whether every source is current. Select it for timestamps,
gaps and cached observations. A connected calendar shows today's free blocks.
**Connect calendar** guides you through the
[setup](#fit-work-into-your-day) and opens Google's approval page.

Open **Usage** for the selected repositories' delivery history, PR outcomes
and Crossby usage. Expand the attempts to see the tool, model, stage, result,
reported tokens and cost. Open a managed run under **Today** for its own
breakdown. Each token counter shows how many invocations reported it.
Session snapshots can overlap, so they appear separately in the attempt list.
WADE uses local receipts when shared history is missing. A missing value
stays unknown.

**AI limits** at the top of the page uses the same reader as `crossby usage`. Opening
**Usage** checks current quota windows and reset times across projects,
even with `--repo`. The panel checks again every minute while the tab is
visible. A limit turns amber at your [alert level](#use-the-ai-tool-with-room-left),
or at 90%, and red when it is used up. Use **Pause** to stop automatic checks or **Refresh now** to get
a new reading. Run history and token counts update with the main **Refresh**
button. Start with `--quota TOOL/MODEL` for a model-specific capacity preview.
`--offline` keeps local history available and skips account and capacity checks.

A task's page starts with where the work stands and what to do about it. Below
that are the stages of its recipe, from the plan to cleanup, then the files that
changed and the text of the task. Branches, commits and folders come last. The
page offers only what fits the current stage. On a published PR that can be
**Request review**, **Merge**, **Update and recheck**, **Fix CI** or **Clean
up**. The stages after the PR come from GitHub. While the page is open and something
is pending, it checks again every 45 seconds. Each task has its own address,
so the browser's back button and a reload keep your place.

Before anything changes, WADE asks one plain question, such as "Merge PR #107
into main?". **Exact details** below it holds the commits and paths that your
answer covers, as the terminal shows them. When an action works, its panel
closes and a short message says how it ended. The panel stays open after a
failure or when the work needs you.

You can leave while an action runs. WADE sends a desktop notification when it
asks a question, waits for you or ends, unless you are looking at the page.
Turn this off with **Notify me on this computer** in the action's panel. It
needs `wade ui` running, and uses the same system tools as the
[limit alerts](#use-the-ai-tool-with-room-left).

Select a changed file to read its lines, in a delivery, in uncommitted work or
in work you are about to deliver. **Open in** takes the folder to an editor
installed on this computer and remembers which one. **Copy branch** and **Copy
folder** are for the terminal. Tasks, plans and findings show their Markdown.

Select **See what failed** on Today to jump to the first failing check.
Scrolling while the results load cancels the jump. **Why CI failed** lists the failed checks with the end of their
GitHub Actions logs. It marks a check that also fails on the base branch,
because then the cause may be outside this PR. **Fix CI** gives a writer that
evidence and asks before it starts. The result goes through the checks and
review again and updates the same PR. It is the same as
`wade resume --pr 107 --fix-ci`. Add `--work "…"` to say how to fix it.

**Update and recheck** merges the latest base into the PR, then runs the
checks and review again. The question at the start also covers a writer for
repairs. A merge conflict pauses the work, and **Resume** asks before the writer
resolves it. It is the same as `wade resume --pr 107 --update`.

When a PR has open feedback, its page lists every open thread and saved
finding. Choose the ones to work on and the threads WADE may resolve after
a verified fix, then select **Address selected**. The question lists what you
chose. If a reply arrives before you approve, WADE stops and asks you to read it first. **Ask for more
changes** continues the PR with your own description. The page keeps what
you chose or typed while other tasks update it. A thread or reply that
arrives after your first look is marked and left unselected. One run takes
up to 200 findings.

Filter the list by verdict or show unclassified comments. **Select visible**
and **Clear visible** affect only the rows you see. **Address selected**
includes selected rows outside the filter. Check the count before continuing.
When nothing matches, **Show all** reveals the selection before you can
continue. Outside text fields, press **J** for the next visible finding or
**K** for the previous one. If a finding is too tall to fit above the
action bar, WADE scrolls to its heading and selection checkbox.

Reloading the same tab restores the filter, typed notes, replies and change requests
when session storage is available. WADE checks the repository, PR, run,
commit and thread revision before restoring a selection. Check the
resolution boxes again if you want WADE to resolve threads. Closing the
tab ends this recovery window. If a thread changes, expand **Unsent note**
to copy or discard your text while the thread stays unchecked.

For a mapped line, WADE shows nearby code from the local copy of the PR
commit and links to the exact line on GitHub. **Ask about this comment**
puts a quote into an editable question. For long comments, choose an excerpt
of up to 3,000 characters. Ask opens at the start of the question and shows
the excerpt number and omitted portions above it. The notice clears when
you edit the question. Check the markers in the quote before starting a terminal.
**Details → Reviews and usage** shows historical findings separately.
For a matching local Magoo receipt, copy the report command and run it in
the indicated repository.

**Suggest what to do** has your **Ask WADE** assistant read up to 20 of these
conversations with the code around each line. It has to be Claude Code or Codex,
and the page names it before you click. Each comment then shows one of these, with the reason:

- **Fix**: selected, with a note for the AI tool that will do the work.
- **Push back**: left out, with a draft of your reply.
- **Your call**: left out, with what to look at before you decide.

Change any of it. You can also add a note or write a reply without a suggestion.
Notes go to the writer with the comments, and the question at the start shows them.
**Post reply** asks once more, then posts exactly that text on GitHub under your
name, and resolves the thread only if you select that too. WADE stops if someone
answered first. If GitHub does not confirm a reply, WADE says so and does not send
it again by itself.

Comments about excluded files stay on your computer, and the page says which ones.
A suggestion leaves when its conversation gets a reply or the PR gets a new commit.
WADE does not save suggestions, so they also leave when you stop `wade ui`.

More work on a draft PR marks it ready after its checks, and the question at
the start says so. If someone returns the PR to draft while the writer is
working, WADE asks before marking it ready.

When you leave a new task or plan unfinished, its list shows a preview
and the destination. If you remove a repository, look under **All repositories**.
Choosing a destination with another draft asks before switching and keeps
both drafts. The list offers **Resume draft** and **Discard**. Drafts stay in memory in this
tab. Switching repositories keeps each draft with its repository. Reloading
or closing the tab clears the drafts.

**Plans** lists the plans saved on this computer. Select **New plan** to
describe a change, or **Plan first** on a task. You can paste a plan you
already have, choose the base and recipe, or name approaches for Comitia to
compare. The planner opens in a terminal inside the page. A plan's page shows
the findings, each proposed task and what comes next. **Edit this plan**
changes the text and estimates and sends the new version to the reviewers.
**Create tasks** asks before anything reaches your tracker. If that is
interrupted, **Resume publication** adds only what is missing. A plan for a
task that already exists is ready for **Start implementation** once reviewed.

If another tab changed a plan while you were editing it, WADE refuses the
older version and shows your text and estimates beside the current one. The page doesn't
offer `--publish-up-to`, which approves tasks before they exist.

**Tasks** starts with 50 open tasks per repository, most recently updated first.
You can browse as repositories respond. The count shows how many have loaded.
Use **Try again** on a failed repository to read just that list.
Use **Show** to choose open, snoozed, closed or all tasks. **Ownership**
defaults to **Assigned to or created by me**. A task appears once if you
created it, are one of its assignees, or both. You can also choose
**All tasks**, **Assigned to me**, **Created by me** or **Unassigned**.
WADE remembers this choice on this computer across visits, even if you
choose **All tasks**. **Clear filters** leaves Show and Ownership alone.
When Ownership hides matches, **Show all owners here** reveals them for
this view without changing the saved preference.

Ownership uses the signed-in account for each GitHub or ClickUp tracker.
Only an empty assignee list counts as unassigned. If WADE cannot verify
ownership, choose **All tasks** to see the full list. Markdown tasks have
no account information and appear in the default view and **All tasks**.
Ownership affects only Tasks. Today keeps its own relevance rules.

Search by title, exact ID, label or repository. Combine list, task type,
status, priority and due date filters. Sort by update, due date,
priority, creation date or title. On a phone, expand **Filters and sort**.
The count and filters apply to loaded tasks. **Load more** adds up to 50
per repository, up to 250. **Clear filters** restores the default sort.

Use the clock beside an open task or **Snooze** on its page to hide it
until tomorrow or for a week. **Show → Snoozed** lists return dates and
lets you **Restore** a task early. Tasks reappear on the first refresh
on or after the return date on this computer. **All tasks** includes them
throughout. Snoozing is personal to this checkout's Tasks view. The tracker,
Today, reminders and delivery stay unchanged.

**Parent** and **Subtask** badges show the relationships reported by the
tracker. A task can have both. Use **Task type** to find either. ClickUp
lists include subtasks. WADE can also recognize parents from the children
in the loaded list. Older GitHub clients may omit relationship information.

Rows show tracker status, priority, due date and last update when available.
GitHub issues use the configured board status for open cards, milestone due
dates and priority labels such as `priority: high` or `P1`. ClickUp supplies
its own status, priority and due date. Markdown tasks can include
`priority: high` and `due: 2027-01-15` in the WADE metadata block. Choose one
repository to get **Open by ID**, which reads any other task, such as `42` or
`#42`. **New task** creates one after you confirm it. From a task you can **Start task** or **Plan first**.
The task header shows the tracker label alongside the repository. **Copy ID**
copies the exact identifier, including any leading zeros.
Open **Recipe and optional actions** to pick another recipe, skip planning
where the project allows it, or include tracker updates and a review request.
These are the choices of `wade implement --edit`.

For changes you made without WADE, open the checkout or your PR in **Today**
and select **Deliver this work**. The page lists the commits and files, and the
task they belong to. You can name another task or have WADE create one. It asks
about the new task and the delivery separately. The original checkout stays as
it is. **Read every change** opens the whole patch on the page.
Once a PR has merged that work, WADE offers this again only after new changes.

When a writer parks with a question, **Ask on GitHub** posts it to the task's
issue for one person, after you confirm the comment. **Resume** then checks
for the reply, or takes your own answer.

On a task's page you can apply, snooze or dismiss a status suggestion.
Use **Change status** to correct an open task on ClickUp or a GitHub project
board. Choosing a destination previews it. **Move** writes it after WADE
rechecks the task. Opening a page or refreshing never moves a task.

Open a checkout to **Link task** or recover its parked notes. The list uses
the same personal tracker as `wade task list --repo .`. If you use ClickUp
personally and your project uses GitHub, **Link task** offers ClickUp tasks
and **Deliver this work** offers GitHub issues. You can also enter an ID.

In **Settings**, a new checkout shows the checks detected during setup and
the current number of code checks in your draft. If **Review changes**
reports a field error, select the error to open its section and correct it.
Your other edits stay in the draft.

**Start** or **Resume** a task, save settings or set up activity straight from the page.
WADE shows what will happen and asks there before anything starts. A picture
of the launch names each stage and the tool that does it. Once you choose an
alert level under **Usage**, a tool that has reached it is marked, and WADE
says when it resets and which tools have more room. **Every detail** has
the full list, as in the terminal. WADE also
brings later questions to the page, such as another review round.

**Waiting for launch approval** means the task hasn't started. Choose
**No** to decline the launch. **Hide panel** or Escape leaves the question
open. You can switch jobs and return to an unfinished text answer in the
same tab. Reloading or closing the tab clears the draft. If two tabs answer,
the first answer counts and the other tab drops its draft when it sees the
question has changed. `wade resume` can answer the same delivery question.

#### Continue an AI session

A task's page lists its **AI sessions**: the tool, the stage it worked on, the
session ID and when it started. **Continue** opens that session in the live
terminal, in the same folder. **Copy command** gives you the tool's own resume
command for another terminal. The tool keeps its usual permissions, and WADE
does not check what it changes there. Close the session elsewhere first, and
finish any WADE action on the same task.

WADE reads these from the tools' own history on this computer and saves no copy.
A session in a task's own folder counts if it began while the folder was on the
task's branch. Your primary checkout holds unrelated work too, so there WADE
lists the sessions it started and the ones its activity hooks saw on that branch
in the last 30 days. Cursor sessions show their ID only. WADE cannot find OpenCode sessions.

#### Follow running actions

Each action runs in its own process. **Running** lists them at the top of
every page, with the ones waiting for you first. Today and Tasks mark the work
they belong to. The icon beside a task, stage or session shows which AI tool
does the work. An action that ends while you are elsewhere stays there until
you open or dismiss it. The coding tool opens in a **Live terminal** inside
the panel. Click inside the terminal to type or use the arrow keys and Enter.
When planning with Codex, WADE waits for Plan mode before sending the task.
Crossby 0.96.1 handles the two-row status area introduced in Codex 0.180.0.
If Codex offers an update during Plan startup, choose **Skip** to continue
with the installed version. Crossby waits for your choice. If you choose
to update and Codex exits, start a new session after the update finishes.
**Hide panel** keeps the tool running. Reopen it from **Running** to return
to the same terminal. You can also reload, close the tab or stop `wade ui`
and reconnect later. **Close session** ends the tool. If a writer has
submitted nothing, WADE parks the work. **Finish session** closes a tool
that has delivered its work and lets WADE continue. **Stop** ends the
action and its tool, keeping your files. From a terminal, use:

```bash
wade jobs
wade jobs stop 3f2a91c0
```

For a writer you started from the CLI, choose **Open terminal** to join the
same session. **Detach**, reload or close the tab and return later. When the
writer exits, **View checkpoint** opens the saved work.

Running work from the page needs macOS or Linux. The page can answer
questions even when an agent started the server without a terminal. With
`--offline`, you can still save settings and register a repository. Deliveries
show commands to copy, and one that is already running can be watched or
stopped, not moved forward. Until a repository is registered, its actions are
listed only when you run `wade ui` or `wade jobs` from that checkout. Finish
active deliveries before registering a checkout with `wade repo add`. `wade
repo remove` also asks you to finish deliveries and stop running browser actions.

Keep the private terminal link to yourself. Use `--no-open` to print it
without launching the browser. The tab removes the key from the address
and keeps an encrypted copy for reloads. To open a fresh tab, use the
original link. You'll also need it after a reload if your browser blocks
storage. Press Ctrl+C to stop the server and expire the link. Running
actions continue. Open `wade ui` again to reach them.

### Fit work into your day

```bash
wade next --minutes 30
wade next --quota claude/claude-opus-5.5
wade day-plan
wade week-plan --hours 08:30-16:30
```

Add a label such as `estimate:30m` or `estimate:2h` to a GitHub issue,
Markdown task or ClickUp task. A native [ClickUp time estimate](https://developer.clickup.com/docs/tasks)
takes precedence. Missing or conflicting estimates stay unknown. A review
or tracker update after delivery doesn't reuse the implementation estimate.
You can
use `--minutes` without a calendar. It keeps the priority order from
`today` and skips blocked work and tasks without a known fit.

`--quota TOOL/MODEL` asks Crossby for current quota information. An
unavailable or unverified balance stays unknown. Provider-only readings
show usage without promising capacity for a specific model. No model is launched or
switched. `--offline` skips calendar and quota requests.

To connect your primary Google calendar, create a client of your own.
Google's [personal setup](https://console.cloud.google.com/auth/overview/personal)
makes a project that only your account can use. Choose a Desktop app and
download its JSON file outside the repository, because Google offers it only
once. Then [enable the Calendar API](https://console.cloud.google.com/apis/library/calendar-json.googleapis.com)
in that project. An existing project works too. If Google lists its app as in
testing, add your account as a test user. That permission
[ends after seven days](https://support.google.com/cloud/answer/15549945).

Open **Connect calendar** under **Today** in `wade ui` and choose the file, or
use a terminal:

```bash
wade calendar connect --credentials ~/Downloads/client_secret.json
wade calendar status
wade next --free
wade day-plan --date 2027-01-11
wade calendar disconnect
```

Open the link from `connect` on the same machine and approve [free/busy access](https://developers.google.com/workspace/calendar/api/v3/reference/freebusy/query).
WADE saves the connection in a private `~/.wade/personal/calendar.json`.
It doesn't request event titles, store meetings or book time. If a permission
ends, **Reconnect** on the same page uses the saved client again. Disconnect
removes the local connection. Revoke access separately in your Google Account.

`--free` uses the current or next free block today. Add `--hours 10:00-18:00`
for a different window. With `--minutes` too, WADE takes the shorter limit or
uses the explicit budget with a warning when Calendar is unavailable.
Day and week plans
show remaining local hours, defaulting to 09:00-17:00. Use `--hours` to
change the window. The week covers weekdays in the seven days beginning
today or on `--date`. Each estimate needs one continuous block. If a
two-hour task won't fit, a smaller one can still use the gap. The report
separates missing estimates, unavailable time, blocked tasks and excess
demand. Use `--json` for structured results, `--repo ALIAS` for one repository
or `--project NAME` for a group.
Only explicit `standup --plan` entries become commitments.

### Compare delivery outcomes

```bash
wade stats
wade stats --insights --offline
wade stats --insights --by-pr --json
wade stats --by-task --offline
wade stats --by-pr --json
wade stats --by-pr --refresh-magoo
wade stats --repo payments --offline
wade stats --json
```

### Smart stats

Open **Usage → Smart stats** in `wade ui`. Expand a task for the writers,
models and review rounds behind its cost. Expand **Spend by kind of work** for
full-history totals, including work outside the chat shortlist. **Ask WADE about costs** prepares
an editable question. Try “Which bug fixes spent more on review than
implementation?” or “What would a similar refactor cost?” You can also
ask in `wade ask`. Reading the report starts no model. Chat uses the selected
assistant when you send the question.

WADE groups saved task titles by the first recognizable English work cue.
Ask can interpret the title alongside the stages, complexity, retries,
alternatives and outcomes. The cockpit uses local history for chat and
sends a bounded selection of visible titles and cost summaries. It omits
tracker scope paths, provider attempt IDs and raw journals. The CLI and
cockpit show all visible receipts. A PR and its task can cover the same work.

Forecasts require at least three fully priced, non-draft implementation
deliveries with the same category, complexity, recipe revision, routes and
price basis. Shared work, multiple runs and incomplete evidence stay outside
these estimates. A lower historical median is a scenario. Check rework,
input changes and PR outcomes before switching recipes. A resolution alone
cannot prove a review caused the fix.

The separate Crossby activity view also covers Magoo and Comitia calls
without a WADE delivery. It can overlap panel costs and is withheld when
local project exclusions apply. New owner reports add rechecks, changed
review inputs, panel retry costs, decisions and disagreements when available.

#### Subscription estimates

Crossby 0.94.0 adds the `--estimate-members` export. Put your actual plan
figures in a personal JSON file. For example, if you attribute 40 percent
of a $20 fee to tracked Codex usage for this exact period, use

```json
[{"tool":"codex","start":"2026-12-01","end":"2027-01-01","fee_usd":20,"used_percent":40}]
```

Smart stats labels provider amounts separately from calculations using a
public price, a manual fee or history. Expand a task to see the source per
stage. The JSON `cost_sources` amounts are already in the subtotals. Old plan
estimates without a fee source are marked unknown. Ask WADE sees the source
labels and amounts, while the account name and subscription fee stay private.

With Crossby 0.95.0 or later, you can replace
`"fee_usd":20` with `"plan":"Plus"` to use a public US monthly price.
For the current billing month, omit both fields and add `--detect-plans` to
the export command to read the current tier. A manual fee takes precedence.
You still choose the share attributable to your recorded work.

Save the private export outside your repositories. Regenerate it after
adding usage or changing plans. Omit `--plans` for historical estimates only.

```sh
mkdir -p ~/.wade
(
  umask 077
  snapshot=$(mktemp ~/.wade/usage-estimates.XXXXXX) || exit 1
  trap 'rm -f "$snapshot"' EXIT
  crossby stats --all-projects --insights --plans ~/plans.json --estimate-members --json > "$snapshot" &&
    mv "$snapshot" ~/.wade/usage-estimates.json
)
```

Crossby allocates the specified share by tokens, elapsed time or calls
across that period before filtering. Use the same time window for usage
and price. Never use a rolling five-hour reading as monthly consumption.
WADE matches the snapshot to verified direct calls or independent owner
activity. It leaves reported costs intact and never applies estimates to
panel totals, forecasts or approvals. Delete the snapshot to disable it.

With Magoo 0.24.0, expand a **Magoo review** under **Usage → By task** or
**By pull request**, or use either breakdown above. Each phase shows its
reported spend, priced and timed calls, failures, refusals and uncertainty.
The phase amounts are already in the original review subtotal. Check claim
and finding counts alongside the historical median and its sample size.
The cost comparison requires full price coverage. Add `--json` to inspect
individual metrics under `groups[].lines[].magoo`.

The cockpit and ordinary reports use the saved snapshot. To include later
discussions in the display, use `--refresh-magoo` with either breakdown
without `--offline`. WADE checks visible reviews with a matching frozen
summary, newest first. It spends up to 20 seconds reading local Magoo
reports and uses saved data for the rest. It never adds discussions to task
or PR totals or rewrites saved receipts. A new review round with `--prior` still counts
as its own review. Earlier versions of Magoo can supply a legacy subtotal
without phase details.

The task and PR reports also show non-draft deliveries by UTC publication
day, work kind, complexity, recipe revision, routes and price basis. Compare
median and nearest-rank p90 USD and seconds within each group. Shared work,
unknown models, incomplete or conflicting prices and mixed bases stay in
the receipt but are excluded from these comparisons. Check the sample size
and exclusion counts before drawing conclusions. Session readings appear
separately and never increase invocation spend.

Use the current repository or a registered alias. WADE groups runs from
its linked checkouts by kind of work, starting complexity and whether a
plan was already available. Compare recipe revisions, reviewers and
author–reviewer pairings within each stage. A planner and a writer can
use the same tool but answer different review questions.

Each row covers whole runs, so the same work can appear in multiple rows.
**Sent** counts confirmed publications, including drafts. A later push or change
of target appears under **changed**, even on an open PR.
**Reviews** counts runs with a completed assessment or a decisive PR response
from that reviewer. A completed review can still report incomplete coverage
or suggest documentation. `--json` includes those outcomes for each attempt.
Pending requests, abandoned attempts and work without
a PR remain visible. **Approvals** counts recorded decisions beyond launch.
**Reworked** counts runs with a new revision after assessment or a later
feedback push. A changed head alone doesn't tell you why someone changed it.

Read costs as reported subtotals in USD. A missing price stays unknown.
Use the task and PR views separately. Each counts a shared execution once,
with a separate bucket when more than one identity claims it. A retry or
unsuccessful amount is part of the reported subtotal. JSON includes stage
and alternative costs, provider outcomes, token counts, elapsed time from
first to last execution and the sum of available provider durations.
The Usage page offers the same breakdown. Missing prices, historical panel
totals with unknown turn coverage and cumulative sessions stay visible.
With a compatible Crossby build, a Claude launch or an existing Codex
SessionStart hook can supply a session snapshot. WADE never uses the newest
session in a checkout to infer spend.

Comitia integration version 1 binds one approved external run to the
checked material and a stable document origin. Decision debates provide
advice. Findings require completed participants and all declared outputs.
Magoo reports its initial review separately from later discussions.
Older reports remain readable with unknown coverage.
The median covers completed runs with timing evidence, including time
spent parked. Compare sample sizes and gaps before drawing conclusions.
Use `--json` for individual attempts, rounds, focused checks, outcomes,
review targets and feedback counts. A cancelled follow-up leaves the last
completed review on its original target. A later local commit doesn't erase
a draft already shared on GitHub. No stats command starts a tool, requests a
review or changes a PR.

Before reading PRs or counting usage, WADE checks the exclusions on each
target branch, including every base in a split plan. `--offline` uses the
last fetched origin branches and skips the PR refresh. Missing branches or
a mismatch with previously observed restrictions hide the affected work.
Fetch the branches and run `wade stats` online to refresh.

### Deliver work you already started

```bash
wade adopt --preview --diff
wade adopt 42 --recipe quick-fix
wade adopt 42 --pr 107
wade adopt --title "Reduce the retry limit"
```

Start in the checkout where you worked. The preview shows the commits,
changed paths and destination. Add `--diff` for the patch. WADE uses the
linked task unless you supply an ID. With no task it proposes one. You
approve creation in the configured tracker separately from delivery.
For Markdown, that decision adds the task to your task file.

After approval WADE copies the commits and final working files, including
untracked files that Git would add, into a separate delivery checkout.
Your original branch, staging choices and working edits stay in place.
Normal planning, checks and reviews apply. A writer starts only for
repairs. If planning pauses, resume with the task ID to continue from
the approved copy.

An open PR for this branch keeps its destination and number. From
another checkout, use `--pr 107` to take just the commits published in
that PR. Use `wade resume --pr 107` for work WADE already manages.

### Check what's left

Use `wade scope-check` in a linked branch or delivery checkout. On another
branch, pass the task ID. A personal tracker connection works without
project setup. Choose a reviewer with `--tool` if the project has none.

```bash
wade scope-check 42 --preview
wade scope-check 42
wade scope-check --snooze 0c6a9eb0229b
wade scope-check --create 0c6a9eb0229b
```

The preview names the base, requirements, changed files, reviewer and
follow-up destination. Confirm one read-only comparison of your task,
accepted plan and linked documents with the changes since the fork.
Include committed, staged and local edits, including visible new files.
WADE leaves out the Markdown task store, ignored new files and excluded
paths. It flags partial coverage, including changes beyond 128 paths or
64 KiB. Use `--base` on an ordinary branch to choose its target.

The result stays in the shared Git directory with the checkout and branch
that produced it. The same inputs reuse it. `--preview` and `--json` spend
no model calls. A comparison never starts a writer or counts as a review
round. For linked work, `status` and `today` show follow-ups with evidence.
Use an ID from your result with `--snooze` to hide it for one day or
`--dismiss` to hide it for those inputs.

`--create` previews a separate task for approval. It uses the same GitHub
repository, Markdown file or verified ClickUp home list as the source.
The source task stays unchanged. If the reply is lost, repeat the same
command to check for the existing task. If the tracker has no match,
WADE asks before trying again. An identical task that was already verified
stays out of later comparisons, even when the evidence changes. Use
`--preview` while another terminal is asking for approval.

### Choose when to move tasks

Lists and boards use different names for the same stage. In `provider.status_aliases`,
the first entry is the preferred destination. WADE recognizes all the entries.
Use `provider.status_rules` to choose when to suggest a move, make it
automatic, or skip it. In this example, code can land before QA signs off.

```yaml
provider:
  name: clickup
  settings: {team_id: "123", list_id: "456"}
  status_aliases:
    todo: [Backlog, To Do]
    in_progress: [Building, In Progress]
    in_review: [Peer review, In Review]
    blocked: [Waiting]
    done: [Released]
  status_rules:
    started: {mode: automatic}
    ready: {mode: suggest}
    draft: {mode: "off"}
    merged: {mode: automatic, status: Ready for QA}
```

| Event | Usual move | What happens in the example |
| --- | --- | --- |
| Work starts | To do → In progress | `wade start PAY-142` moves the task to Building |
| A linked PR is ready | In review | WADE offers Peer review |
| A review PR returns to draft | In progress | WADE leaves the task alone |
| The whole change merges | Done | WADE hands the open task to Ready for QA |

Rules default to `suggest`. A `status` names a destination just for that event.
In **Settings → Task statuses**, you can choose the action and destination
in either order. Resetting the action keeps a custom destination. For a QA
handoff, check that **Review changes** shows the intended status under
`merged` before saving.
Keep open QA handoffs out of `done`. WADE checks the actual list before
applying rules. Blockers, exclusions and missing or conflicting evidence
can prevent a move.

- **In a delivery**, the launch question includes the automatic moves.
  Use `wade implement PAY-142 --edit` to change them for one run.
  When you run `wade feedback --pr 107` or start more work on the same
  PR, one confirmation covers the work and any remaining automatic moves,
  such as sending the task to QA after merge. WADE skips the start event,
  moves you deselected at implementation and moves already used. A one-time
  manual choice stays with its original run. If the tracker settings or
  task identity change, check `wade status` for a manual handoff.
  For a later PR change on GitHub, `wade task sync PAY-142 --pr 107`
  can still use an approved move once. Deselecting it at launch
  keeps it manual for that run.
- **In your own session**, confirm your file through `wade init` or
  `wade config apply` and register the checkout with `wade repo add .`.
  An unconfirmed edit or an independent personal connection cannot enable
  automation. A linked edit or PR event can prompt the skill to run
  `wade task sync PAY-142 --pr 107`. Include the PR number for any move
  based on that PR. Omit `--pr` for work without one.
  Sync applies at most one eligible automatic rule. It respects snooze
  and dismissal. After a teammate changes a status back, a later sync
  leaves it alone for the same task link or PR head. WADE also keeps a
  status the team already treats as equivalent.

  An ordinary PR can hand off to an open QA status on the configured
  base branch (or the repository default). Link the task before merge.
  WADE checks the exact PR, destination, landed commit, blockers, child
  tasks and current list. A handoff keeps the task open for verification.
  Closing a task after an ordinary PR still needs your confirmation that
  the PR delivered everything.
- **For a direct correction**, use `wade task move PAY-142 "Waiting"`.
  This works on the configured ClickUp list or GitHub project board without
  a run or a linked branch. Only open, non-completing destinations are eligible. The
  skill can use `--apply` for a specific status you requested.
- **For plain GitHub Issues or Markdown**, only the merged rule applies.
  Setting it explicitly makes WADE use `Refs` on a GitHub PR even on
  the default branch. Review other closing links in the push and merge questions.
  Omitting the rule preserves the usual default-branch closure.

Hooks, `today` and `status` never change a tracker. There is no background
sync. Use `wade status --json` for the triggering event, explanation,
effective mode and any suggestion.

### Connect a GitHub project board

Use `wade config board --owner acme --number 7` to see the choices on
the project's Status field. Add `--kind user` for a personal project or
`--field "Workflow"` for a different single-select field. Use the same
GitHub host as the issue repository. Check `gh auth status` if the board
is unavailable. For a classic token, `read:project` lets you see the
choices and `project` lets you move cards. You also need access to the
underlying issues.

```yaml
provider:
  name: github
  status_board: {owner: acme, kind: organization, number: 7, field: Status}
  status_aliases:
    todo: [Todo, Backlog]
    in_progress: [Building]
    in_review: [Peer review]
  status_rules:
    started: {mode: automatic}
    ready: {mode: suggest}
    draft: {mode: suggest}
```

With this setup, starting issue 42 can move its existing card to Building.
A ready PR prompts you to move it to Peer review. To correct a card by
hand, run `wade task move 42 "Building"`. This also works if someone
accidentally moved the card to Done while the issue is still open.
WADE never creates cards or changes other fields. If the card is missing
or inaccessible, you can still work on the issue. The JSON task keeps
`status` for the issue's open or closed state and reports the column
in `board_status`.

The merged rule governs issue closure. Leave its destination blank and
use the board's own automation to move closed issues to Done. These settings
work independently of `github_projects` ranking and numeric sync.

### Keep a task in sync

Use `wade repo add` to register the tracker for standalone status changes.
Pass its alias with `--repo` or use `--repo .` from the registered checkout.
`status` and `today` show suggested moves with the command to apply each one.
They combine managed runs, linked branches and browser PRs. For example,
when a linked PR becomes ready, you can run this from any directory.

```bash
wade task update PAY-142 --repo client --status "In Review" --pr 107
```

For PR-based suggestions, keep the supplied `--pr` number so your answer
applies only to that PR. By default the command asks in your terminal.
In a tool, the WADE skill
uses `--apply` for the exact move you requested, accepted in chat or asked
it to make when a specific event happens in this conversation. The flag
also works directly from a shell. **An agent with shell access can apply
an eligible status change, including task closure.** `--pr` selects the PR
by number. If you answer later, the skill checks for changes to the task,
head and destination before applying the move. WADE verifies the current
evidence again during the command and reads back the result. The flag grants no
permission for other edits, launching a writer, publishing or merging a PR.

To answer without a prompt, `task update --status` accepts one of `--apply`,
`--dismiss` or `--snooze`.
Declining or using `--dismiss` hides that suggestion until the situation
changes. `--snooze` hides it for one day. A different move can still
appear. Keep all options before `--` when passing an exact ID.

```bash
wade task update --repo client --status "In Review" --pr 107 --snooze -- PAY-142
```

Use `wade implement PAY-142 --edit` to select a recipe, use an existing brief
or include a named status change in this run's launch approval. A ready PR can
move the ClickUp task to review. If that optional update fails, the PR stays ready.

A complete merge into the chosen branch can finish the individual task.
`wade task close --repo client --pr 107 -- 42` checks the delivered head, merge commit,
target and current scope before closing a GitHub issue or Markdown task.
For ClickUp the command uses the project's preferred completion status.
A merge into a feature branch leaves the parent feature and final release separate.
If GitHub already closed the issue, WADE skips the write.

For work done outside a run, link the task before merging. Let `wade status`
see the PR while the branch is checked out, especially if you plan to delete
the branch on merge. WADE checks the linked PR, head and destination again
before closing. Confirm only when this PR delivers the whole task.

You can keep committing after `wade park`. A matching PR at the new commit
can finish the task without replacing the earlier handoff. Run `wade park`
again when you want to resume the newer work by PR number. On a reused
branch, a PR already merged or closed before you linked the new task stays
in history and leaves the new task's status alone.

If the PR changes base, verify the new destination, then run `wade unlink`
and `wade link TASK` again before merging. Use the PR number when merging
with branch deletion. If the tool reports no PR identity, `wade status`
can pick up the change on refresh.

#### Control reminders

Ordinary work can prompt a reminder after five distinct paths, 30 minutes
since the first edit or an attributable commit on a working branch. WADE
waits two hours before repeating that reminder in the same session. A task
last seen in progress can get a check after four hours. A successful linked
PR action through `gh pr` or a supported GitHub tool can prompt a check
right away in Claude Code or at the end of the turn in Codex and Cursor.
A merge prompts a fresh check even if the PR just became ready. The same
reminder can repeat after 30 minutes. There is no background polling.
The skill refreshes the evidence when it handles a reminder. If merging
switches you to an excluded branch, hooks stay silent there. Use
`wade status` to refresh eligible work.

| Say in chat | Command in this checkout |
| --- | --- |
| Why did WADE remind me? | `wade reminders` |
| Ask again in two hours | `wade reminders snooze 2h` |
| Mute this branch until tomorrow | `wade reminders snooze tomorrow --branch` |
| Ignore this one | `wade reminders ignore` |
| Pause reminders for this repository | `wade reminders pause` |
| Bring reminders back | `wade reminders resume` |

These controls are local across your tools. Activity, standup evidence and
explicit status checks continue while reminders are paused.

#### Refresh coverage

Each repository gets ten seconds for GitHub and ten seconds for ClickUp.
Local inspection happens separately. To change either limit, set
`WADE_GITHUB_TIMEOUT_SECONDS` or `WADE_CLICKUP_TIMEOUT_SECONDS` before starting
WADE. Each accepts whole seconds from 1 to 120. Other values use ten seconds.

```sh
WADE_GITHUB_TIMEOUT_SECONDS=25 WADE_CLICKUP_TIMEOUT_SECONDS=15 wade ui
```

A timeout means WADE stopped waiting. Coverage reports connection,
authentication, permission and rate limit failures separately when the
tracker identifies them. WADE checks the 25 most recently updated GitHub PRs and open
issues, the first ClickUp task page and tasks linked to visible work. Older
reports can miss PRs and reviews outside that window. Coverage shows partial
results, failures and the time of a cached response. `--offline` skips
network reads. Refresh may record local commit evidence, update the offline
copy and remember a verified PR for a link or checkpoint. It never posts
anything or changes your branch. Personal storage includes task titles, IDs, status, review
links and PR metadata. It omits task descriptions and review bodies. Use
`--exclude-task ID` or `--exclude-list ID` at registration to limit collection.
When a linked task moves into an excluded list, WADE withholds that work.
Use `wade unlink` to remove the old association before tracking the branch again.
To reset a personal connection or filters, use `wade repo remove ALIAS` and
register again with your preferred settings. Original checkpoint and activity
records stay on disk. A change in scope expires the previous provider cache
the next time that source is read.

### Park and resume local work

Save a handoff in any Git checkout. You can do this
from an ordinary editor or terminal, without setup, hooks or a running model.

```bash
wade park --next "Try two workers and check the timeout"
wade resume --repo . --json
wade resume
wade resume --repo ../payments
wade resume --repo payments --branch fix/timeout
```

Parking saves the branch, commit, changed paths, staging state, optional note and
any known work links under `~/.wade/personal/checkpoints/`. Each branch of each
worktree has its own checkpoint. Repeating `park` for the same work refreshes
the Git details and keeps an explicit note. Use `--next` to replace it.
For very large changes WADE saves a partial path list and reports the omitted count.
No file contents are backed up. Keep the worktree until you have saved your edits.

For a local checkpoint, resume shows the handoff and Git state without
switching branches, modifying files or starting a writer. A managed run
can continue delivery. Use `wade resume --repo . --json` to inspect just
this checkout. Without the path, WADE can select a managed run in another
worktree, even when you have a local checkpoint here.

For managed work, JSON shows whether the recorded writer and controller
processes appear active. The run's `next_action` and pending decisions
stay separate from the saved handoff. When a checkpoint is available,
`checkpoint.next_action` shows the saved note or question. If WADE supplied
a suggestion instead, `checkpoint.automatic_step` is true. Check the saved
commit in `checkpoint.head`, the time in `checkpoint.saved_at` and any
`notices`. For a standalone handoff, compare
`checkpoint.snapshot.checkout` with `current.checkout` when available.

Choose a path with `--repo` or a branch with `--branch` to narrow a search.
For detached work, use the full saved commit ID with `--branch`.
When a checkpoint has a verified link,
`wade resume 107` looks for a task and `wade resume --pr 107` looks for a PR.
Neither command infers links from branch names. If you opened a PR in the
browser after parking in a registered repository, run `wade resume --pr 107`
directly. WADE checks local links first. On a miss it refreshes that project
and verifies the repository, branch and parked commit before remembering a
unique match. If you committed more work before opening the PR, run
`wade park` at its tip to replace the earlier handoff, then retry. If a
teammate advanced the PR, update your checkout to that commit first.

After WADE publishes a PR, you can still save a note in its worktree with
`wade park --next "Check the review"`. Inspect it with
`wade resume --pr 107 --json`. WADE checks that the worktree, branch and
commit still match the delivery and that any local task or PR link agrees.
Parking a different commit on a reused branch keeps the original PR's
review progress separate from the new handoff.

Use `wade resume --pr 107 --offline` to inspect a saved run or
checkpoint without refreshing or continuing a writer. Planning drafts
need an online lookup to verify task visibility. Use `--json`
with either `park` or `resume` for structured output.

### Task IDs and references

Use the exact spelling reported by the provider. `42` and `0042` are
different task IDs. A local link associates the task with one checkout and
branch. Linking a different task asks for confirmation. Use `wade unlink`
to remove the association. GitHub PR numbers identify
PRs in the repository on `origin`, including for external tasks.

### ClickUp provider

For managed delivery run `wade init --provider clickup --team-id TEAM --list-id LIST`.
Put the API token in the `CLICKUP_API_TOKEN` environment variable. To use
a different variable, set `provider.api_token_env` to its name. Use
`wade repo add --help` to configure a separate personal connection for
daily views. A custom ID must resolve in the configured workspace.

### Markdown provider

`wade init --provider markdown` reads `ISSUES.md` in the primary checkout.
Set `provider.settings.path` to share another file across linked checkouts.
Create a task with `wade task create --title 'Fix duplicate retries'` or
write a level-two heading for each task.

```markdown
# Issues

## #42 Fix duplicate retries

<!-- wade
state: open
labels: complexity:easy
-->

Stop after the first successful response.
```

### Reviews & bot triggers

Keep the three stages separate when editing a recipe. `plan_review`
evaluates the plan, `implementation_review` evaluates the local change,
and `pr_review` evaluates the published PR. See [recipe settings](#choose-a-v2-recipe)
and [requesting a review](#review-and-merge-a-published-pr) for limits
and the effect of a new commit.

### Worktree navigation

`wade worktree list --json` includes checkouts created outside WADE.
`wade cd` and `wade worktree cd` print the path for an exact branch,
checkout path, task ID or ClickUp custom ID. If two rows match, use the full path.
If WADE can’t read delivery history, it still lists the Git checkouts and
leaves out task and PR associations.
If you recreate a checkout or move a published branch to a new commit,
find it by path or branch. WADE leaves the previous task and PR out of its
listing.
`wade worktree remove` is for verified merged deliveries. Local changes,
a saved checkpoint or an unresolved recovery keep the checkout in place.
Check the ignored paths in the confirmation prompt. WADE keeps the checkout
if ignored files appear or change before the final check.

Use `eval "$(wade shell-init)"` in Bash or Zsh to change directories
directly. For Fish use `wade shell-init --shell fish | source`.

## GitHub Projects v2

`wade board items`, `rank`, `pick`, and `sync` operate on one explicit user or
organization board and require `provider.name: github`. A board item has its
own identity and fields. Changing an issue’s status is a separate command.
Only `sync --apply` can update existing numeric fields. It shows the affected
items and proposed values for confirmation in your terminal, then checks the
board again before writing. GitHub must report `isIssueField: false` for
each output field, including fields without a value.

Add the optional top-level `github_projects` section to a `version: 3` project.

```yaml
github_projects:
  target:
    owner: my-org
    kind: organization             # or user
    number: 7
    hostname: github.com           # optional: selected gh/GH_HOST/origin host
  fields:
    impact: {name: Impact, type: NUMBER}
    effort: {name: Effort, type: NUMBER}
    priority:
      name: Priority
      type: SINGLE_SELECT
      options:
        high: {id: YOUR_HIGH_OPTION_ID, name: High}
        low: {id: YOUR_LOW_OPTION_ID, name: Low}
      option_order: [high, low]
    status: {name: Status, type: SINGLE_SELECT}
    computed_score: {name: Score, type: NUMBER}
    computed_rank: {name: Rank, type: NUMBER}
  columns: [repository, number, title, impact, effort, priority]
  sort: [{field: impact, direction: desc}]
  ranking:
    factors:
      - field: impact
        weight: 2
        minimum: 0
        maximum: 10
        missing: {policy: exclude}
      - field: effort
        weight: 1
        minimum: 0
        maximum: 10
        lower_is_better: true
        missing: {policy: value, normalized: 0.5}
      - field: priority
        weight: 1
        options: {high: 10, low: 0}
        missing: {policy: exclude}
  wip:
    status: status
    ready: [Ready]                  # exact option names, IDs or configured aliases
    in_progress: [Doing]
    pool: project                  # assignee requires --assignee
    limit: 3                       # zero deliberately permits no selections
  outputs:
    score: computed_score
    rank: computed_rank
```

Discover actual project/field/option IDs with `gh project list --owner my-org`
and `gh project field-list 7 --owner my-org --format json` (check `gh --help` for
Enterprise host setup). Replace example option IDs before use. A field reference
needs an ID or exact unique name and its expected type. IDs are authoritative;
when both ID and name are supplied, both must match. Option aliases follow the
same rules. Renames, ambiguous names, stale IDs, unknown nested settings and
null sections fail explicitly. Setup preserves your settings and leaves the board and fields alone.

```bash
wade board items --columns repository,number,title,impact --sort impact:desc --json
wade board items --filter 'priority=high' --label bug --assignee octocat
wade board rank --repository my-org/my-repo --limit 10 --json
wade board pick --count 2 --json
wade board sync --dry-run --json
wade board sync --apply --json
# A complete CLI target overrides the configured target:
wade board items --owner octocat --owner-kind user --number 3 --hostname github.com
```

Filters are exact `alias=value`, repeatable with AND semantics; quote shell spaces.
`--repository` requires `owner/repo`; repository identity filters follow GitHub’s
case-insensitive owner/name rules. Assignee filters and assignee-pool WIP counts
likewise compare GitHub logins without case; output retains canonical API
spelling. Other text and label filters remain case-sensitive. `--kind` accepts
Issue, PullRequest or DraftIssue. `--status` uses the explicit `wip.status` mapping. Selected option
filters accept IDs, unique exact names or configured aliases. Labels, assignees
and multiselect fields support membership filters. Numeric filters reject
nonfinite values; date filters require canonical `YYYY-MM-DD`. Listing can
include archived items with `--include-archived`; ranking, selection and sync
always exclude them.

Listing sorts numbers numerically, canonical dates chronologically, and text
case-sensitively by ordinal order. Single-select sorts use `option_order`, then
remaining options by name and ID. Nulls sort last in both directions. Multivalue
and iteration scalar sorts fail. Repeat `--sort alias:asc|desc` for listing keys;
ranking commands always order by reported score descending. Final ties use
qualified repository/content identity and item node ID, independent of API order.
`--limit` is positive and applies only after the complete snapshot is evaluated;
it does not truncate WIP counts or sync rank positions. JSON stdout is one
object containing resolved project identity, rows, contributions, exclusions,
visibility limits and, for sync, operation outcomes. Human tables use the same
rows and ordering. Valid empty results exit zero; validation/provider errors go
to stderr and exit nonzero. Human apply output also sends operation-specific
permission, drift and readback failures to stderr; its outcome table preserves
confirmed/failed/unknown/not-attempted results. JSON retains these messages in
the single stdout object.

Ranking uses fixed bounds, never the current population or clock. Numeric values
are normalized to [0,1], clamped, and optionally inverted; explicit single-select
scores are normalized using the minimum/maximum of the **configured score map**,
which requires at least two distinct scores. Missing inputs explicitly exclude
an item or supply its configured normalized value. Scores are
`100 * sum(weight * normalized) / sum(weight)`, rounded half-even to six decimals;
ordering uses that reported rounded score. In the example above, Impact=10,
Effort=10 and Priority=low yields **50**; Impact=5, Effort=0 and Priority=high
yields **75** (contributions 1, 1 and 1 over weight total 4). JSON reports
raw inputs, normalized values, weights and weighted contributions. Initially,
only NUMBER and SINGLE_SELECT fields can be ranking factors; text, date,
iteration, multiselect, labels, assignees, repository and milestone mappings
remain available for supported display/filter operations.

`pick` is advisory: it neither reserves a slot nor starts implementation. It
returns ranked ready open issues in the current repository unless
`--repository owner/repo`, `--filter repository=owner/repo`, or a filter on a
mapped repository field explicitly selects another. Explicit filters retain AND
semantics; the current-repository default is added only without a repository
constraint. PRs, drafts and closed/archived issues
are never candidates. The nonarchived in-progress WIP denominator includes all
content kinds and repositories before candidate filters; an assignee pool counts
that assignee across the whole board. Missing status, unavailable content or an
incomplete required connection fails instead of inventing capacity. GitHub may
hide resources entirely from the authenticated principal; reported visibility is
limited to that principal, never a guarantee of global board completeness.

All reads use gh authentication for the selected hostname, bounded independent
connection pagination and bounded read retry. Classic/OAuth credentials need
`read:project` for reads and `project` for apply, plus underlying repository
visibility. Apps/fine-grained credentials need the corresponding project and
repository permissions. WADE does not refresh credentials automatically; a
configured host conflicting with `GH_HOST` fails. Older Enterprise schemas may
lack required unions/archive metadata and fail clearly rather than falling back
to classic Projects. Errors with HTTP-success partial GraphQL data are errors,
never successful partial boards.

Sync preview reports numeric old/new values and exact item/field IDs. Score/rank
outputs must differ from each other and every ranking/filter/WIP input by alias
**and resolved field ID**. Excluded/filtered-out items retain their existing
values; narrowed cohorts can intentionally leave stale values outside the cohort.
Exactly equal stored numeric values are no-ops. `--apply` and `--dry-run` conflict;
no config setting enables writes. Before apply, WADE refreshes the board and
schema and sends zero writes if the baseline changed. It re-reads each affected
item before its write and verifies identity and numeric readback afterward.
This narrows races; GitHub does not provide a conditional-write transaction here.
Writes are sequential, paced and never blindly retried. A failure exits nonzero
and reports confirmed, failed/unknown and not-attempted operations; confirmed
writes remain, with no automatic rollback. Re-run from current truth to converge;
a second unchanged apply sends no mutations. Sync cannot create/remove/archive
items, edit issues/status/schema, clear fields or reorder the board.
