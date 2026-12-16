# WADE — Workflow for AI-Driven Engineering

<p align="center">
  <img src="https://raw.githubusercontent.com/ivanviragine/wade/main/assets/wade.png" alt="WADE" width="250" />
</p>

**Turn a GitHub, ClickUp, or Markdown task into an isolated AI coding session
and a reviewable GitHub pull request.**

Run `wade init` once per project. WADE opens an isolated Git worktree, loads the
task and project context into your coding tool, and checks completion before
the pull request is marked ready. Its fixed workflow controls the phases.
Skills supply the project’s methodology within them.

**Working on WADE v2 itself?** In a separate clone on `wade-v2`, run
`uv sync --locked --all-extras` and `.venv/bin/wade check-config`. The
checked-in config targets `wade-v2`. Preview an open issue with
`.venv/bin/wade implement <id> --preview`. See [v2 setup](#set-up-and-preview-a-v2-task)
for other projects. The released CLI instructions below still describe v1.

## Installation

Requires Git, [GitHub CLI](https://cli.github.com/) signed in with `gh auth login`,
and a supported AI coding tool. Install from PyPI with [uv](https://docs.astral.sh/uv/)
or [pipx](https://pipx.pypa.io/).

```bash
uv tool install wade-cli
wade --version
```

For a reproducible install, choose a [published version](https://pypi.org/project/wade-cli/#history),
such as `uv tool install wade-cli==1.4.15`. Run `wade init` from your
repository, then [start an existing task](#quick-start).

To let WADE move issues across a GitHub Projects (v2) board, grant the optional
`project` scope with `gh auth refresh -s project`.

**Highlights**

- **Deterministic planning** — `wade plan` turns a goal into validated plan
  files that become lightweight tasks plus draft PRs, each labeled by complexity.
- **Isolated worktrees** — every task gets its own git worktree, so parallel
  sessions never collide or stash-juggle.
- **Full context, zero copy-paste** — the task, its description, labels, and your
  project conventions are loaded into the AI automatically.
- **Agent guardrails** — on hook-capable AI tools, per-session hooks keep the AI
  inside its worktree and route it through a completion gate before any push;
  hookless tools retain the same fixed workflow and deterministic service gates
  (see the tool support table).
- **Quality gates** — opt-in pre-commit lint/test and conventional-commit checks,
  plus an AI code-review pass before the PR is marked ready.
- **Pluggable task providers** — GitHub Issues, ClickUp, or a committed Markdown
  file; PRs and reviews always run through GitHub.
- **Multi-tool** — automatic model routing by task complexity across every
  supported AI coding tool.

## See It in Action

Starting work on task #42:

*Without* WADE:

```bash
git fetch origin && git checkout main && git pull
git checkout -b feat/issue-42-user-auth
# paste task title + description into AI chat
# explain your branching rules, test locations, linters to run...
```

*With* WADE:

```bash
wade 42
```

With no open PR for task #42 yet, WADE starts an implementation session: it
creates an isolated git worktree, launches your AI tool with the full task
loaded — title, description, labels, and all your project conventions — and a
fixed workflow plus selected methodology guide it from first commit to open PR.
Want the AI to break the work down first? Run `wade plan` — planning is a
deliberate step, not something `wade 42` guesses at from a missing plan.

Finishing work and opening the PR:

*Without* WADE:

```bash
git checkout main && git pull
git checkout feat/issue-42-user-auth
git merge main          # resolve conflicts yourself, if any
git push
gh pr create --title "User Auth (#42)" --body "..."   # write description manually
# don't forget to link the task, clean up the branch...
```

*With* WADE (the AI handles all of this):

```bash
wade implementation-session done
```

The AI merges the latest main into the branch, resolves any conflicts, writes the
PR description from what it built, and marks it ready for review — you get a
clean, already-integrated diff with no noise for your reviewer.

Both session `done` commands promote draft PRs by default. If promotion fails,
completion fails too: restore GitHub access and retry the same command. Pushed
work, PR-body updates, and review evidence remain available. Use `--draft` to
create or preserve a draft without promoting it; an already-ready PR stays ready.
Automatic bot reviews are deferred while the resulting PR is draft, including
with `--trigger-bots`, and can run after a later ready-for-review completion.

Working on multiple tasks at once:

```bash
wade implement-batch 42 43 44   # three worktrees, three AI sessions, zero stashing
```

## Why WADE

| Without WADE | With WADE |
|---|---|
| `git fetch && checkout && pull && checkout -b ...` before every task | `wade 42` — one command, done |
| Copy-paste task title + description into AI chat every time | Full task context + project conventions loaded automatically |
| One task at a time, or stash-juggle between branches | Parallel tasks in isolated worktrees, zero conflicts |
| Re-explain lifecycle and review rules every session | A fixed workflow carries them; dynamic skills add your methodology |
| PRs opened on stale branches — reviewer sees conflict noise, asks for a rebase, CI fails | AI merges the latest main and resolves conflicts before the PR — reviewer sees only your changes |
| Write the PR description, link the task, clean up the branch — manually | The AI ships the PR. You just review |
| Manually pick the right model for each task | Automatic model routing based on task complexity |
| Which terminal tab has which task? No idea | Terminal title shows `wade implement #42 — Feature Name` |
| Which AI session worked on this task? Which tool? Which model? | Every PR and task logs the tool, model, and session resume command — for both Plan and Implement phases |

## GitHub Projects v2

`wade project items`, `rank`, `pick`, and `sync` operate on one explicit user or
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
wade project items --columns repository,number,title,impact --sort impact:desc --json
wade project items --filter 'priority=high' --label bug --assignee octocat
wade project rank --repository my-org/my-repo --limit 10 --json
wade project pick --count 2 --json
wade project sync --dry-run --json
wade project sync --apply --json
# A complete CLI target overrides the configured target:
wade project items --owner octocat --owner-kind user --number 3 --hostname github.com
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

## Quick Start

Initialize WADE in your project (once):

```bash
wade init
```

Then work in two deliberate steps — plan, then implement:

```bash
# Plan deliberately — the AI writes validated plan files, each becoming a
# lightweight task plus a draft PR
wade plan

# Start (or resume) implementation on task 42
wade 42
```

`wade <N>` routes on the task's **PR state**, not on whether a plan exists:

- **No PR yet, or a closed unmerged one** → starts (or resumes) an implementation
  session.
- **Open draft PR** → continue the in-flight session (or start it if the
  worktree is gone).
- **Open ready PR** → choose to continue working, address review comments, merge,
  or open the PR in your browser.
- **Merged PR** → reports the task is already merged and stops — no session.

It never launches a planning session on its own — reach for `wade plan` when you
want planning.

### The WADE lifecycle

```
wade plan ─▶ tasks + draft PRs ─▶ wade <N> ─▶ AI implements in an isolated worktree ─▶ PR opened ─▶ wade review pr-comments <N> ─▶ merge
```

- **You run** the entry points: `wade plan`, `wade <N>` / `wade implement <N>`,
  `wade review pr-comments <N>`, and `wade cd <N>`.
- **The AI runs** the session commands that enforce the workflow and open/update
  the PR: `wade implementation-session {check,sync,done}`,
  `wade review-pr-comments-session {check,sync,done,fetch,resolve}`. Native
  planning returns an artifact; the parent runs its review and validation gates.

## Commands

### Set up and preview a v2 task

Run these commands from the primary checkout of a fresh project using the
development build. For a shared integration branch, create the branch on
`origin` first. Omit `--base` to follow the repository's default branch.

```bash
wade init --base feature/checkout --ai codex --check ./scripts/check.sh
wade check-config
wade implement 42 --preview
wade implement 42 --preview --recipe rigorous --use-brief
wade implement 42 --preview --base main --json
```

Review the proposed file in your terminal. WADE saves `.wade.yml` locally
and leaves the commit to you. `wade init --yes` creates a draft only. To
change an existing file, edit it directly and run `wade init` to confirm it.
WADE refuses confirmation from detected agents and piped input. Choose `--provider markdown` for
`ISSUES.md` or `--provider clickup --team-id TEAM --list-id LIST` for ClickUp.
Keep the ClickUp token in `CLICKUP_API_TOKEN`.

Until the target branch has its own config, WADE can use the exact settings
you approved for that branch. A different `--base` needs its own committed
settings. Once the file lands on the approved branch, its rules take precedence.
An invalid or older file there stops delivery. Keep the old file separately
if you need it. WADE v2 requires `version: 3` and does no automatic migration.

The preview reads the task and verifies the remote branch. It shows which
recipe WADE selected, what will run and when it will ask for another decision.
It starts no writer and runs no checks or reviews. During delivery each
configured check has 15 minutes by default. For a longer suite set
`checks.timeout_seconds` in `.wade.yml`. WADE uses `3600` for its own full
checklist. On timeout WADE stops the command's process group and keeps the
last lines of output with the failed check. You can retry it.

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

### Plan a change with v2

For a well-defined fix start with `wade implement 42`. The `feature` and
`rigorous` recipes open a planner first if the issue needs a plan. WADE
reviews the proposal before launching the writer on that same task. A
blocked review leaves the work in place. Use `wade resume 42` to continue
with the findings. Plan corrections spend only plan review rounds.

Link a requirements file in a task or brief with `PRD: docs/retries.md`,
`[Spec](docs/retries.md)` or a list of links under `## Requirements`.
WADE reads the version on the selected base. The preview lists each
document fingerprint or explains what’s missing. It includes up to four
UTF-8 text files (`.md`, `.mdx`, `.rst`, `.txt`) per brief and 96 KiB
total per plan. Tasks sharing the same document version share one copy
in the review. For a long Markdown file, link a heading such as
`[Spec](docs/design.md#retry-policy)`. Only that section and its subsections
count toward the total. WADE can read sections from files up to 1 MiB.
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

These commands use the primary checkout’s committed tracker settings or its
confirmed initial setup. They work from linked checkouts too. GitHub commands
use the repository on `origin`. ClickUp accepts a verified custom ID such as
`PAY-142`. With Markdown, check the displayed file path. A shared task file
can live outside the checkout. `task list` shows up to 50 visible tasks by
default. Use `--limit` to change that number. Dependency checks match ClickUp
custom IDs and native IDs from the same lookup.

Creating a task, posting a comment and replacing a whole task body with
`task update 42 --plan-file PATH` require your confirmation. Read the task
again before retrying an interrupted write. WADE rechecks the task before
editing. A simultaneous edit on GitHub or ClickUp could still be overwritten.
Use `--comment` to add a note without replacing the body. To change a suggested status,
use the command from `wade today` separately. `task deps` checks the declared
links among the supplied tasks. It reports missing members and cycles,
leaving every description unchanged.

### Compare approaches and review a plan with Comitia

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
spends no round. A partial report spends a round and leaves review pending.
Keep its findings for the next round. If reading a finished panel fails,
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
an isolated checkout, run the listed setup, open the writer, check and
review the change, then push and open a ready PR. A GitHub origin with
write access is required even when the task lives in ClickUp or Markdown.
A shared branch gets a plain issue reference. A complete fix targeting
the default branch can close its GitHub issue on merge. The preview shows
the intended reference.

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
wade resume --pr 107 --json                 # inspect locally without launching
wade resume --pr 107 --work 'Add a test'    # new work on a delivered PR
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
```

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

Omit `--pr` for the current branch. Use `--json` to inspect without acting.
Run `merge` from the primary checkout if you want to remove the task worktree.

On a ready PR, WADE asks once for the configured GitHub reviewers. You can include
the request at launch with `implement --edit` or `feedback --edit`. A quick
fix leaves it optional. The whole group uses one round for that commit.
Set `pr_review.max_rounds` in the recipe to allow another round after
feedback. Only a separate decision can extend the remaining allowance.
An interrupted request never republishes the PR. Check GitHub for an
unconfirmed request before contacting that recipient yourself.

`status` and `today` show who is still outstanding. `review pr` refreshes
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

### Review code with Magoo

With [Magoo](https://github.com/ivanviragine/magoo-pr) installed, use
`implementation_review: {runner: magoo, profile: standard, max_rounds: 2}`
in a recipe to review the checked branch before pushing. WADE separately
checks documentation and task coverage with a read-only session using
the writer's tool. You receive one list of corrections.

To review the **published PR**, choose
`pr_review: {runner: magoo, profile: deep, max_rounds: 1}`. WADE waits
for a ready PR, then runs Magoo on the actual GitHub change. A quick
fix keeps PR review optional unless required. Select it with `--edit`
or run `wade review pr --pr 107 --request` later.

The default Magoo profile is `standard`. At launch, check the tools and
maximum sessions per round. Selecting Magoo in both stages pays for two
separate reviews. Each follow-up uses the earlier run number with
`--prior` and spends a full round. Use the same checkout for follow-ups
so Magoo can verify the earlier result.

Findings stay local. For a branch review, run the displayed `magoo report`
command from the original checkout. A disputed draft describes the need
for human review without copying the conversation into the PR body.
Use `wade review pr --pr 107` to check the published PR review,
then `wade feedback --pr 107 --edit` to work through them alongside any
GitHub threads. WADE treats open P0, P1 and explicit Blocker findings as
blocking. A required Magoo review needs a complete result for the current
head and base with those findings resolved. When the shared base advances,
use `wade review pr --pr 107 --request` for a new round. GitHub approval
rules still apply. To share comments, inspect and approve them separately in Magoo.

### Choose a v2 recipe

| Task | Default recipe | New plan review | Implementation review |
| --- | --- | --- | --- |
| Easy | `quick-fix` | Skip planning | One round |
| Medium or unspecified | `feature` | One round | Up to two rounds |
| Complex or very complex | `rigorous` | Up to three rounds | Up to three rounds |

Use `--use-brief` when the requirements are already clear. Implementation
review stays at the chosen depth. Use `--recipe pr-only` to explicitly
request the first code review on the published PR. This needs an identified
reviewer and a project that permits skipping internal implementation review.
For GitHub requests, `reviewers` accepts logins and teams such as `acme/core-team`.
Use `bots` for configured names such as `codex`. WADE checks support for
structured, read-only assessments before launch. If your writer cannot return
the required JSON, choose a separate implementation reviewer as shown below.
With `pr-only`, the writer's tool must support a separate docs assessment.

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
small changes. See [recipe selection](docs/dev/wade-v2-spec.md#5-recipes)
for the three review stages, optional tools and round limits.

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

**Documentation repairs.** A missing documentation verdict with no
outstanding code fixes can go to `docs_writer`. Its changes stay in the
README, `docs/` or locations named in `project.docs`. WADE charges one
repair and verifies the updated commit in the same run. A failed proposal
returns the original findings to the implementation writer. Both jobs
inherit the recipe's complexity-based tool settings. Set a writer to
`false` in a recipe to override a specialist configured in the defaults.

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
WADE uses the same installation that registered the project. It leaves host
permission settings alone. A separate clone or submodule needs its own
registration. For a submodule or a checkout created with `--separate-git-dir`,
register its primary checkout first so WADE can find its linked worktrees.

The hooks run locally. They record start and stop, confirmed edits and hints
to refresh a PR after a successful action. A clean session opens silently.
You may see a reminder for a checkpoint or uncommitted changes. A hook never
changes a task. To recover missed commits, `activity sync` imports the last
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

### Bring over a DALE history

This is optional. Register your checkouts first. You can use WADE without
DALE installed and start with an empty history.

```bash
wade import dale --repo payments --from 2026-12-01 --to 2026-12-15
wade import dale --repo payments --from 2026-12-01 --to 2026-12-15 --apply
```

The first command previews. Repeat `--repo` to select more projects. The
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
“resume PR 107”. A bare number selects a task.

| Read-only view | Claude Code | Codex | Cursor |
| --- | --- | --- | --- |
| Status | `/wade:status` | `$wade:status` | `/wade-status` |
| Today | `/wade:today` | `$wade:today` | `/wade-today` |
| Next | `/wade:next` | `$wade:next` | `/wade-next` |
| Standup | `/wade:standup` | `$wade:standup` | `/wade-standup` |

Use the general `/wade` or `$wade` skill for other requests. It calls the
installation you used for setup and shows a terminal command when a decision
needs your approval. A standup stays in your conversation. As with any
in-tool command, the tool can read the results, including task and PR details.

Personal skills work with hooks off, including with `--no-hooks`. Check
`wade repo list` for the installed names. If a name is taken, use the CLI.
Repeat `wade repo add` after changing installations to refresh unchanged
copies. Removing the last registration removes WADE's unmodified copies.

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
posted. The four commands support `--repo ALIAS`, `--offline` and `--json`.
Use `--repo .` to see just this repository from any of its worktrees.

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

### Open the local cockpit

```bash
wade ui
wade ui --repo payments --offline
wade ui --quota claude/claude-opus-5.5
```

Open **Today** for the same queue as `wade today`, including changes made
outside a WADE run. Filter by repository, search with `/`, or select a row to
inspect the checkout, parked notes, PR checks, status suggestion and review
results. **Standup** shows the evidence for each observation. Copying an
update only puts text on your clipboard.

**Sources** lists timestamps, gaps and cached observations. Use **Refresh**
to read the sources again. A connected calendar shows today's free blocks.
Add `--quota TOOL/MODEL` for a Crossby capacity reading. Opening **Usage**
or a managed run loads the matching repository's delivery history and PR
outcomes. Use `--offline` to stay with local and cached observations.

Open a checkout to **Link task** by ID or recover its parked notes. From a
task, select **Start task**, resume the existing run by task or PR number,
or act on a suggested status. Check the preview and answer any prompts in
the terminal running `wade ui`. If that terminal is busy, noninteractive or
inside an agent, copy the command into a separate terminal. With `--offline`,
you can still recover a local checkpoint. Refresh to pick up new work.

With a Crossby build that supports terminal attachment, choose **Open
terminal** on a running writer. You'll see the same session as the person
at the keyboard. You can type in either place. **Detach**, reload or close
the tab and return later. When the writer exits, **View checkpoint** opens
the saved work. Keep the original command running while you're away.
The published Crossby 0.87.1 and 0.87.2 builds support the regular CLI
and checkpoint recovery only.

Keep the private terminal link to yourself. Use `--no-open` to print it
without launching the browser. You can close the tab during a run and
reopen the link later. Keep the terminal open while working. Ctrl+C at an
approval prompt cancels that prompt. Press Ctrl+C in the idle terminal
to stop the server and expire the link.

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

To connect your primary Google calendar, enable the Calendar API in a
Google Cloud project you control. [Create a Desktop app client](https://developers.google.com/identity/protocols/oauth2/native-app)
and download its JSON file outside the repository. If the authorization
app is in testing, add your account as a test user.

```bash
wade calendar connect --credentials ~/Downloads/client_secret.json
wade calendar status
wade next --free
wade day-plan --date 2027-01-11
wade calendar disconnect
```

Open the link from `connect` on the same machine and approve [free/busy access](https://developers.google.com/workspace/calendar/api/v3/reference/freebusy/query).
WADE saves the connection in a private `~/.wade/personal/calendar.json`.
It doesn't request event titles, store meetings or book time. Disconnect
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
demand. Use `--json` for structured results and `--repo` for one project.
Only explicit `standup --plan` entries become commitments.

### Compare delivery outcomes

```bash
wade stats
wade stats --repo payments --offline
wade stats --json
```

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
or require documentation. `--json` includes those outcomes for each attempt.
Pending requests, abandoned attempts and work without
a PR remain visible. **Approvals** counts recorded decisions beyond launch.
**Reworked** counts runs with a new revision after assessment or a later
feedback push. A changed head alone doesn't tell you why someone changed it.

Read costs as reported subtotals in USD. A missing price stays unknown.
WADE flags partial panel totals when some tools reported no price. Even
when every tool reported a price, a panel may lack per-turn coverage.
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

### Keep a task in sync

`status` and `today` show suggested moves with the command to apply each one.
They combine managed runs, linked branches and browser PRs. For example,
when a linked PR becomes ready, you can run this from any directory.

```bash
wade task update PAY-142 --repo client --status "In Review"
```

Check the proposed task and transition, then confirm once in your terminal.
No writer starts. Declining hides that suggestion until the situation changes.
Append `--snooze` to a suggested status command to hide that move for one
day without writing to the tracker. A different suggested move appears immediately.
An edit hook can hint once per mismatch, even offline. Reads never update the tracker.
Set `provider.status_aliases.in_review: [QA, In Review]` in your project settings
to recognize both names and write `QA`. Explicit blocks take precedence.

Use `wade implement PAY-142 --edit` to select a recipe, use an existing brief
or include a named status change in this run's launch approval. A ready PR can
move the ClickUp task to review. If that optional update fails, the PR stays ready.

A complete merge into the chosen branch can finish the individual task.
`wade task close 42 --repo client` checks the delivered head, merge commit,
target and current scope before closing a GitHub issue or Markdown task.
For ClickUp the command uses the project's preferred completion status.
A merge into a feature branch leaves the parent feature and final release separate.
If GitHub already closed the issue, WADE skips the write.

Each refresh starts with local work and shares a ten-second budget for
collection. WADE checks the 25 most recently updated GitHub PRs and open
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

In the v2 development build, save a handoff in any Git checkout. You can do this
from an ordinary editor or terminal, without setup, hooks or a running model.

```bash
wade park --next "Try two workers and check the timeout"
wade resume
wade resume --repo ../payments
wade resume --repo payments --branch fix/timeout
```

Parking saves the branch, commit, changed paths, staging state, optional note and
any known work links under `~/.wade/personal/checkpoints/`. Each branch of each
worktree has its own checkpoint. Repeating `park` updates that checkpoint.
For very large changes WADE saves a partial path list and reports the omitted count.
No file contents are backed up. Keep the worktree until you have saved your edits.

Resume shows the saved handoff and current Git state. It never switches branches,
modifies files or starts a writer. If several worktrees match, choose a path with
`--repo` or a branch with `--branch`. For detached work, use the full saved
commit ID with `--branch`. When a checkpoint has a verified link,
`wade resume 107` looks for a task and `wade resume --pr 107` looks for a PR.
Neither command infers links from branch names. Run `wade status` to discover
a PR opened in the browser. A unique match on repository, branch and commit
makes that checkpoint available by PR number, even offline. Use `--json`
with either `park` or `resume` for structured output.

### Commands you run

`<N>` is any task ID your provider reports — `42`, or an opaque ClickUp ID such
as `abc1234` (see [Task IDs and references](#task-ids-and-references)). Only the
`wade <N>` shorthand is numeric-only.

| Command | Description |
|---------|-------------|
| `wade <N>` | Smart entry for numeric IDs — routes by the task's PR state to implement, continue, review, merge, or open-in-browser |
| `wade plan` | AI planning session — writes validated plans that become tasks + draft PRs |
| `wade implement <N>` | Create a worktree and start an implementation session for a task |
| `wade implement-batch <N> <M> ...` | Start parallel sessions for multiple tasks *(beta)* |
| `wade review pr-comments <N>` | Start a session to address PR review comments |
| `wade review trigger <N>` | Post configured bot-review triggers on the task's PR |
| `wade review plan <file>` | AI-powered plan review |
| `wade review implementation` | AI-powered code review of the current diff |
| `wade review batch <N>` | Coherence review across parallel implementation branches |
| `wade cd <N>` | Navigate to a task's worktree (requires shell integration) |
| `wade task create --title TITLE` | Preview and confirm a task on your configured tracker |
| `wade task list` | List open tasks |
| `wade task read <N>` | Show task details |
| `wade task update <N>` | Update a task body, add a comment or apply a suggested `--status` |
| `wade task close <N>` | Close a task |
| `wade task deps <N> <M> ...` | Check declared dependencies without editing tasks |
| `wade worktree list` | List active worktrees |
| `wade worktree remove <N>` | Remove a worktree |
| `wade init` | Initialize WADE in the current project |
| `wade update` | Upgrade WADE and refresh project files |
| `wade deinit` | Remove WADE from the current project |
| `wade check-config` | Validate `.wade.yml` configuration |
| `wade skills list` | List built-in methods and discovered project skills |
| `wade skills resolve --session <kind>` | Explain effective session bindings and precedence |
| `wade skills resolve --delegation <kind>` | Explain an effective standalone delegation binding |
| `wade skills check` | Deep-check discovered trees and configured skill refs |
| `wade session describe` | Show the active session's frozen workflow/bindings |
| `wade session refresh-skills` | Explicitly rediscover and replace active skill snapshots |
| `wade knowledge add` | Append a project learning from stdin (unavailable in a plan/deps session) |
| `wade knowledge get` | Print the current project knowledge file |
| `wade knowledge rate` | Record an up / down / stale vote for a knowledge entry |
| `wade knowledge status` | Show uncommitted knowledge/ratings changes and any pending ratings migration |
| `wade knowledge enable [--path PATH]` | Enable knowledge capture and optionally set custom file path |
| `wade knowledge check <id> current --file <path> --note <reason>` | Record committed-evidence assessment |
| `wade knowledge feedback <id> useful` | Record usefulness, independently of correctness |
| `wade knowledge reconcile --check --json` | Read-only committed proof/publication report |
| `wade knowledge proposals list` | Inspect ignored owner-bound observations |
| `wade knowledge disable` | Disable knowledge capture (keeps existing knowledge file) |

Short aliases: `wade p` (plan), `wade i <N>` (implement), `wade r <N>` (review pr-comments).

Interactive pickers (the arrow-key menus commands like `wade task create` show)
wrap long choices to the terminal width instead of cropping them, so no option
text is lost in narrow terminals and the list reflows automatically on resize.

`wade worktree remove <N> --force` skips confirmation while protecting uncommitted
changes and unmerged local history. Clean squash/rebase leftovers can be removed
when GitHub records that exact local branch tip as the final merged PR head for
origin's repository and the configured base. WADE fetches that base and verifies
its history still contains the PR merge commit; deleted source branches and later
base edits are supported. Repository/head mismatches, unavailable API/fetches,
and unverified cherry-picks remain protected. Ordinary ancestor-contained
branches can still be cleaned up offline. The worktree may be removed while
`git branch -d` conservatively retains its non-ancestral local branch.
`--discard-dirty` is the separate explicit opt-in to discard work; `--force`
never grants that permission.

### Session commands the AI runs

These are invoked by the AI during a session — you normally don't run them by hand.

| Command | Description |
|---------|-------------|
| `wade implementation-session check` | Verify the implementation session's Git, GitHub, and required local capabilities before edits |
| `wade implementation-session docs --updated \| --not-needed "reason"` | Record the required documentation-impact decision for current HEAD |
| `wade implementation-session sync` | Sync the branch onto the base branch |
| `wade implementation-session done` | Completion gate — runs the gates, pushes, and opens/updates the PR |
| `wade review-pr-comments-session check \| docs \| sync \| done` | Same lifecycle and documentation receipt for a review session |
| `wade review-pr-comments-session fetch <N>` | Fetch unresolved PR review comments as markdown |
| `wade review-pr-comments-session resolve <thread>` | Mark a PR review thread as resolved on GitHub |
| `wade plan-session refresh <original-plan-dir>` | Explicitly refresh retained native/collected contracts; archive originals and require the appropriate fresh review |
| `wade plan-session check` | Verify detached planning capabilities before writing plan artefacts or knowledge votes |
| `wade plan-session done <plan_dir>` | Import an optional native plan (`--from-file` / `--from-stdin`), validate, and complete the reviewed handoff |
| `wade deps-session check` | Verify the detached dependency-analysis runtime before writing output or staging a knowledge vote |

Most workflow commands accept `--ai <tool>`, `--model <model>`, `--effort <level>`, `--permission-mode <tier>`, and `--yolo` to override configured defaults. `review pr-comments` additionally accepts `--effort none` to pin the tool default instead of a configured effort across a later wait/relaunch. `plan`, `implement`, and `review pr-comments` accept repeatable `--skill` and `--review-skill` methodology bindings plus `--refresh-skills` for an existing frozen session; `implement-batch` forwards the same binding request to every child session. Standalone plan/code/batch review and `task deps` accept repeatable `--skill`. `plan`, `implement`, `implement-batch`, standalone reviews (`review plan`, `review implementation`, `review batch`), `review pr-comments`, `task deps`, and the `wade <N>` shorthand also accept `--sandbox` / `--no-sandbox` (see [AI runtime sandbox profile](#ai-runtime-sandbox-profile)); batch and shorthand forward an explicit flag to the child session they launch. `implement` additionally supports `--detach` (new terminal tab), `--cd` (print worktree path only), and `--base <branch>` (see [Planning & base branches](#planning--base-branches)).

## Planning & base branches

`wade plan` launches **Claude, Cursor, Grok Build, Copilot, OpenCode, Antigravity CLI, and Codex**
in their own interactive terminal, with **native Plan mode active before the
first task turn**. You keep the tool's UI, questions, and conversation. Crossby
validates native support and translates approval flags. For Codex, Crossby
submits `/plan` first and WADE sends the task on its ready event. Native questions
and subsequent interaction stay in the tool.

Use `--permission-mode` (or `--yolo`) for the native approval policy:

| CLI | Supported modes while planning |
|-----|--------------------------------|
| Claude | `default`, `auto`, `yolo` |
| Cursor | `default`, `auto`, `yolo` |
| Grok Build | `default` |
| Copilot | `default`, `accept-edits`, `yolo` |
| OpenCode | `default`, `yolo` |
| Antigravity CLI | `default`, `yolo` |
| Codex CLI | `default`, `accept-edits`, `auto`, `yolo` |

Unsupported combinations fail before creating a planning worktree. These are
native approval settings, not permission to implement the plan. The later
implementation offer still requires an explicit decision.

Where the tool supports a native output-directory setting (Claude), WADE uses
`.wade/plans/native/`. Other tools can keep their native location. Before exit, the planning
workflow submits it with `wade plan-session done .wade/plans --from-file <path>`;
`--from-stdin` accepts explicit Markdown when no file is available. WADE writes
its canonical copies. `wade review plan <file>` reviews those copies inside the
session; prompt-mode review emits the frozen method and requires actual
self-review followed by `--ack-self-review`. Run `done` again after review.
Changed content requires a current review before completion. A missing-review
error on the first import means the file was imported and awaits review.

One task can be plain Markdown (`# feat: title`, `## Complexity`, tasks and
acceptance criteria). Multiple tasks use the explicit versioned
[plan bundle contract](https://github.com/ivanviragine/wade/blob/main/templates/workflows/reference/plan-output-contract.md),
with filenames and `depends_on` relationships; headings do not imply task
boundaries. Knowledge-enabled sessions include typed `knowledge_proposals` in that bundle,
including an explicit empty list when appropriate. The parent revalidates the
completed handoff after exit, then creates tasks and draft PRs. Failed or missing
handoffs retain output and create no tasks.

**Codex requires CLI 0.154.0 or newer and a POSIX terminal (macOS/Linux).**
Crossby 0.43.2 repairs startup with CLI 0.162.1, including its Folder access
prompt and transient Plan footer. Explicitly trust the intended folder when
Codex asks; WADE never supplies that consent. Crossby observes native Plan
activation before WADE sends the initial task, then confirms its submission
across terminal redraws. Unrecognized startup screens fail closed without
retrying the task. This temporary terminal adapter can be replaced by a native
launch flag when Codex provides one. WADE requires the task-submitted
event before collecting the explicit reviewed handoff. Codex can submit plan
Markdown through `--from-stdin`; no native file destination is assumed.

Crossby 0.86.1 handles the terminal mode replies Codex can request at startup.
If WADE reports `Input interrupted automatic Plan startup`, Crossby rejected
terminal input while starting Codex. An automatic terminal reply can trigger
the error even when you haven't typed anything. Try another terminal or select
a different planning tool. If WADE reports that it saved session files with no
imported plans, look in the printed directory for the terminal log and any
native output.

All native terminals now use the ordinary sandbox default (off), including Codex;
use `--sandbox` or `ai.plan.sandbox: true` to retain confinement. The retained
collector fallback has its own safe default (on). Explicit `--sandbox`, `--network-access` /
`--no-network-access`, and `--trusted-dir` require support from the selected tool.
No network flag adds no network grant and does not promise isolation.
`--approval-policy on-request|untrusted|never` and `--timeout` are collector
settings; interactive terminals use `--permission-mode` and have no time limit.
Set `ai.plan.mode` to `interactive` or leave it unset for native terminals.
GUI launchers remain unsupported for planning.

Authentication, model availability, and successful handoff are runtime checks.
Native terminal output is retained for recovery; usage is reported only when
the adapter can extract it from that output. WADE's handoff ID is not a native
CLI session ID.

Managed collection also records Crossby's optional usage in the planning
provenance and issue token summary. Antigravity CLI reports counts for the final
native planning response, labeled accordingly. Missing counts stay unavailable,
and reported zeros are displayed as zero. Recovery retains this usage with the
saved plan result.

If the OS denies the parent access after the terminal exits, WADE reports the
permission failure instead of calling the handoff absent, leaves the detached
planning worktree intact, and prints a recovery command. Restore filesystem
access, then run `wade plan --recover <planning-worktree>` from the source repo.
Recovery does not launch an AI or regenerate content: it accepts only a retained
registered detached worktree, then rechecks the frozen bindings, completed state,
exact plan content, review receipts, dependencies, and plan validation before any
task/provider write. It rejects a handoff whose original launch binding was never
durably recorded rather than applying settings changed after collection. If even the plans directory cannot be enumerated, WADE says
the retained plan count is unknown rather than reporting zero. WADE never changes
OS privacy or sandbox settings for you.

Malformed or unsupported persisted handoff/review metadata and incompatible
frozen contracts also retain the intact original planning owner, including raw
output, launch binding and existing progress. Required metadata is validated
before editable Markdown; an invalid plan cannot mask a launch/progress failure
and trigger owner cleanup. WADE reports bounded public field
locations/error codes, the current reader version and available declared schema
and workflow versions; an unrecorded writer version remains unavailable. Strict
unknown-field/version rejection stays in force. This differs from editable plan
validation: a copied plan archive cannot replace the registered owner or its
review authority, and unresolved metadata failure stages no knowledge or tasks.

Finish or safely stop active planning parents before changing their shared
editable source or environment. A workflow refresh cannot replace Python models
already imported by a running parent. After stabilizing the installation, start a
fresh compatible WADE process and use the printed original-root recovery command.
Recovery may initialize missing progress from valid original launch metadata;
malformed or mismatched present progress is never silently replaced. If supported
tooling can read the schema but frozen contracts need refresh, explicitly run
`wade plan-session refresh <original-worktree>/.wade/plans`, genuinely review each
plan, and run `wade plan-session done` before recovery. An unknown future or
unreadable schema remains retained until supported tooling can interpret it.
Deleted/unregistered owners and copied archives require a fresh planning owner,
content-only import and new review/completion gates.

`wade plan --issue <N>` re-plans an existing task. If the session produces a
single plan file, its reviewed body replaces the plan in the task's existing
open PR, and the task stays open. A task title change keeps the same PR and head
branch. Current issue edits and unrelated PR sections are preserved; a missing
Full plan link is appended to the freshly read issue body. A failed lookup,
read, write, structural check, or retarget reconciliation retains the original
planning workspace and handoff instead of reporting success and deleting it.
Retry with `wade plan --recover <planning-worktree>` after repairing the cause.
A completed, cleaned-up session or a copied archive cannot recover its old
receipt authority: use a fresh `wade plan --issue <N>` session with archived
content as input, then complete new review/done gates and verify the PR-backed
plan before implementing. The next implementation reads the same structurally
owned plan; fenced marker examples cannot redirect or truncate it. Generic
implementation resume keeps the existing plan. Fresh PR creation rejects unsafe
plan ownership before branch or PR creation.

If the session decides the work should be split into several independent pieces
(2+ plan files), `#N` is **superseded**: a new task + draft PR is created
per plan file, a comment and a `> **Superseded by ...**` banner are added to
`#N`, and it's closed as *not planned* (confirmed via prompt unless
`--yolo`/non-interactive). If any plan file fails to become a task, `#N` is
left open with a warning instead of superseding on a partial split.

### Base branch

By default WADE branches from and merges into the project's configured main branch (`project.main_branch` in `.wade.yml`, falling back to the repo's detected default). To target a different branch — e.g. `develop` or a `release/*` branch — declare it once, at planning time, in an optional `## Base Branch` section of the plan file:

```markdown
## Base Branch
develop
```

The draft PR is then branched from and targeted at `develop`, and `wade implement` cuts the worktree from it and merges back into it. Omit the section to keep the default (main). The base is persisted as the draft PR's own base, so `wade implement <N>` recovers it automatically — no extra flags needed.

To choose or override the base at implement time, pass `--base`:

```bash
wade implement 42 --base develop   # branch from, target, and merge into develop
```

`--base` overrides the plan-declared base and retargets the existing draft PR to match. A malformed base value is rejected up front — whether declared in the plan (fails `wade plan-session done`) or passed as `--base` (fails fast when you run `wade implement`); a well-formed base branch that does not exist fails draft-PR creation with an actionable message. Changing the base of a PR whose work is already in flight — whether by re-running planning or by `wade implement --base` — is not applied silently: it requires explicit confirmation, because the branch's existing history cannot be moved onto the new base without discarding it.

A scaffold branch checked out in a worktree can be moved onto a different base only when its tracked files are clean and no untracked or ignored paths obstruct the destination tree. Colliding files, symlinks, and directories cause refusal before the branch or PR base changes; noncolliding generated session files remain allowed. Preserve or move the reported paths outside the affected worktree before retrying. Ignored files receive the same protection as ordinary untracked work. Retarget and rollback explicitly leave submodule worktrees unchanged, including when `submodule.recurse` is enabled; update submodules separately when needed.

## Reviews & bot triggers

WADE splits review into an **AI review pass** you or the agent can invoke, and
**external bot triggers** for services like CodeRabbit, Codex, and Bugbot.

| Command | What it reviews |
|---------|-----------------|
| `wade review plan <file>` | A plan file, before it becomes tasks |
| `wade review implementation` | The current implementation change (mandatory gate before `done`) |
| `wade review batch <N>` | Coherence across parallel implementation branches |
| `wade review pr-comments <N>` | Starts a session to address human/bot PR comments |
| `wade review trigger <N>` | Posts configured bot-review trigger comments on the task's PR |

When `wade review pr-comments <N>` recreates a removed worktree, a successful
fetch selects the current remote branch commit, including a force-pushed head.
If the local branch points elsewhere, WADE first preserves that exact commit
under `refs/wade/recovery/<branch>/<old-commit>` and prints a `git branch` command
to recover it. These refs are retained automatically; existing worktrees are
never realigned by this recovery path. Fetch never follows a symbolic tracking
ref into a local branch.

A failed fetch uses a local branch only after a live remote query confirms that
the remote head is absent, and warns that the local code may be stale. Fetch or
query errors, occupied destinations, and branches held by another worktree stop
recovery without discarding local work. Partial recovery retains its worktree,
backup refs and an incomplete-state record under the shared Git directory's
`.wade/review-recovery/`. Later review startup refuses that destination before
checking the PR or launching an agent. Inspect the reported files, branch tips,
backup refs and marker to resolve it manually; running implementation or deleting
the marker alone does not repair an incomplete checkout.

Prompt-mode implementation review prints the bounded review prompt and exits 2;
printing it does not certify that a review happened. After performing that
self-review and addressing its findings, run
`wade review implementation --ack-self-review` to write the current commit and
frozen-review-binding receipt. Successful headless or interactive reviews write
the same receipt directly. In an implementation session, once the active frozen
review binding has consumed `done.max_review_passes` (default 2), `wade review
implementation` exits successfully without launching another reviewer and directs
you to `wade implementation-session done`. The dispatch cap does not block a
valid `--ack-self-review`, which still writes its active-binding receipt.
PR-comment sessions have no such cap: their review pass notice reports only the
running count and the `wade review-pr-comments-session done` requirement for a
satisfying review of the current commit, and a successful review there points
to that command rather than `implementation-session done`.

The first implementation review for a frozen reviewer binding receives the
complete branch change. After a successful review and a new fix commit, a
re-review receives only the committed delta since that successful same-binding
review, plus any staged or unstaged changes and the local `PLAN.md` when safely
available. This narrows repeated review work without weakening `done`: the final
receipt is still written for the exact current commit. An unreadable record,
changed binding, unreachable baseline, or merge on the baseline-to-HEAD path
falls back to the complete branch change.

If you run session sync after review and it changes HEAD, the earlier receipt
does not satisfy the review gate for the new commit, even for a clean merge.
Run `wade review implementation` again before retrying `done`; the existing
implementation review-pass cap and explicit bypasses still apply.

To fetch the unresolved comments themselves during a review session, the agent
runs `wade review-pr-comments-session fetch <N>`; it resolves individual threads with
`wade review-pr-comments-session resolve`.

When a PR-comment session starts, WADE records its pre-edit commit and a feedback
snapshot under local `.wade/review-cycles/` state, outside the immutable session
bundle. Re-fetching retains prior feedback while adding new feedback, but never
advances that baseline. Its closing review receives the accumulated feedback and
the cycle delta. Unsafe, mismatched, stale, or merged lineage instead uses the
complete branch change and its full-branch result contract, which overrides the
feedback-fix method's narrow scope. A successful `review-pr-comments-session
done` clears the cycle so later feedback starts from the then-current PR head.

### Preview capacity for a standalone review

```sh
wade review implementation --capacity-preview \
  --capacity-candidate grok:composer-2.5:none
```

Repeat `--capacity-candidate TOOL:MODEL[:EFFORT]` to compare approved backends.
Use `:none` for a tool's native effort. The preview checks native eligibility
and shows the limiting quota window, remaining capacity, and any available
run estimate without launching a reviewer. Run the command it prints with
`--capacity-plan` to approve the proposed binding and review input. If either
changes, request a fresh preview. WADE checks the approved binding again at
launch and before any retry. Managed reviews use their frozen session binding.

### The auto-launched review session

The auto-launched **review session** — the one started when you pick **"Wait
for reviews"** after `wade implementation-session done` and comments land —
resolves its tool, model, effort, and autonomy tier from a dedicated
`ai.review_pr_comments` section (the same keys every `ai.<command>` section
accepts: `tool`, `model`, `effort`, `mode`, `permission_mode` / `yolo`,
`sandbox`, `enabled`, `timeout`):

```yaml
ai:
  review_pr_comments:
    tool: claude
    model: claude-sonnet-5
    effort: high
    permission_mode: yolo   # auto-launched review runs unattended
```

With this set, the review session runs in the configured tier even when the
implementation session ran without it (the `permission_mode: yolo` above starts
the review session with no prompts). With `ai.review_pr_comments` **unset**,
tool / model / autonomy fall back to the global `ai.*` defaults (`default_tool`,
`default_model`, `ai.permission_mode` / `ai.yolo`) — **not** through
`ai.implement.*`. Projects that relied on `ai.implement.tool` / `model`
implicitly governing the review session should set `ai.review_pr_comments.tool`
/ `model` (or the global defaults). An explicit `wade implement --yolo` /
`--permission-mode` still carries into the auto-launched review session.

### Triggering external bot reviews

External review bots (CodeRabbit, Codex, Bugbot) normally auto-review on push,
but WADE can **post a trigger comment** to force a fresh review — after
addressing comments, pushing fixups, or when a bot has paused. The workflow gains
an explicit trigger phase: `implement → done → trigger bots → poll/address
comments`.

```bash
wade review trigger <N>            # post every enabled bot's trigger to #N's PR
wade review trigger <N> --bot codex --bot bugbot   # only a named subset
wade review trigger <N> --dry-run  # print what would be posted, post nothing
```

Each bot reports its own status line — `posted` / `skipped (disabled)` /
`failed: <error>` / `would post (dry-run)`. A failing post for one bot never
stops the others; the command exits non-zero only when the PR can't be resolved,
an unknown `--bot` name is given, or **every** attempted post fails. An explicit
`--bot <name>` triggers that bot even if it is `enabled: false`.

The bots and their trigger phrases live in an optional top-level `bot_review:`
block. It is fully defaulted — a project with no block still triggers CodeRabbit,
Codex, and Bugbot — and every field is overridable:

```yaml
bot_review:
  auto_trigger: false            # opt-in; when true, `done` posts triggers after it pushes
  offer_on_done: true            # default; when auto_trigger is off, `done` OFFERS them
  arrival_timeout: 300           # seconds to wait for an enabled bot to review HEAD
  ack_timeout: 900               # longer ceiling once a bot acknowledges (👀/+1 reaction)
  bots:
    - { name: coderabbit, trigger: "@coderabbitai review", enabled: true }
    - { name: codex,      trigger: "@codex review",        enabled: true }
    - { name: bugbot,     trigger: "bugbot run",           enabled: true }
```

Each bot's `name` keys both `--bot` selection and the per-bot trigger
marker (a file under `.wade/`), so it must be **unique** and a **safe
identifier** — letters, digits, `.`, `_`, `-` only (no path separators or
spaces). A duplicate or invalid name is rejected when the config loads, not only
under `wade check-config`.

With `auto_trigger: true`, both `wade implementation-session done` and `wade
review-pr-comments-session done` post the enabled bots' triggers **after a
successful push**, at most **once per bot per commit SHA** (repeated `done`/`sync`
on the same commit post nothing further; a bot whose post failed retries). The
manual `wade review trigger` command always fires and ignores those markers, so a
same-SHA `done` still auto-triggers independently. `wade init` writes the block
for you and asks which of the three modes below you want. Whatever a bot posts
back is **untrusted context** — the review session's verify-before-fixing rule
still applies.

#### Not auto-triggering? WADE offers instead of forgetting

With `auto_trigger: false` (the default) WADE does **not** silently drop the
triggers — `offer_on_done: true` (also the default) makes it offer them once the
work is pushed, so you never have to remember `wade review trigger <N>`:

| Where | What you see |
|-------|--------------|
| `done`, at a terminal | `Post the bot-review triggers now (coderabbit, codex)?` |
| `done`, in an AI session (no TTY) | a line telling the agent to offer it in its closing dialog |
| the post-session menu (`Merge PR` / `Wait for reviews`) | an extra `Trigger bot reviews (…), then wait` entry |
| the quiet-PR menu (`Keep polling` / …) | an extra `Trigger bot reviews (…)` entry |

Runnable task commands print on a separate, literal shell line, preserving
quoted task IDs even when they contain brackets or shell punctuation. This
includes bot retries, worktree recovery, chain resume and plan retargeting.

Both `done` commands also take an explicit override for a single run:

```bash
wade implementation-session done --trigger-bots      # post them, whatever the config says
wade review-pr-comments-session done --no-trigger-bots  # stay quiet, even with auto_trigger: true
```

Every one of these paths is **once per bot per commit SHA**, like the
auto-trigger: a bot already triggered for the current commit is neither posted
again nor offered again (`wade review trigger <N>` remains the way to force a
re-post). Repos whose bots already review every push automatically can turn the
whole offer off with `offer_on_done: false` — then WADE stays silent unless you
ask.

**Expectation-verified completion.** WADE no longer reports a review "done" just
because no blocking comments are present — it verifies that every **enabled** bot
has actually posted a review covering the latest commit. While an expected bot has
not, `wade review pr-comments` / `poll` / `fetch` keep waiting (and name the bot)
rather than printing "All review comments resolved". The wait is bounded by
`arrival_timeout` (default 300s); past it the bot stops blocking and is surfaced
distinctly (`⚠ No review from <bot>`), never silently swallowed into "done". A bot
that **acknowledges** with a reaction (👀 / +1) is treated as actively reviewing
and waited for up to the longer `ack_timeout` (default 900s). **Latency note:**
because all three bots ship enabled, a repo without one installed adds up to
`arrival_timeout` to each review check before proceeding — disable an unused bot
(`enabled: false`) to remove its floor. `ack_timeout` must be `>= arrival_timeout`.

## Guardrails & completion gates

### Session guards

When WADE creates a worktree it installs hooks into whichever tools your project
uses, so session rules are enforced in code rather than left to the agent to
honour. Guards are written per-worktree at session start — upgrading WADE is
enough to pick up improvements, with no re-init or migration.

| Guard | What it blocks |
|-------|----------------|
| Worktree containment | Writes that land outside your worktree |
| Plan-artifact | During `wade plan`, writes to anything but plan artifacts |
| Session completion | Finishing an implement/review session with unfinished work not yet run through `done` (nudges once) |
| Native plan completion (parent gate) | Creating tasks before authoritative import, review, and strict plan validation |

The session-completion guard keys on the same fact `done` records — a sha-keyed
`.wade/done@<HEAD>` marker written when `done`'s gates pass — so it nudges only
when the branch has commits ahead of its base **and** `done` has not finalized
the current commit. An early "stopping to ask a question" turn (no commits ahead)
never triggers it. This Stop nudge fails **open**. Native planning does not
install the old file-based Stop nudge. Interactive sessions explicitly import,
review, and complete their plans before exit; the parent revalidates them. Codex
retains parent-side collection and review. Native transports may differ in hook
support; completion does not depend on hooks firing.

Independently of that nudge, `wade plan` now **strictly validates** plan files
before creating tasks: a `PLAN*.md` missing a valid `## Complexity` or a
conventional-commit title is dropped with a loud error instead of silently
becoming a task with no complexity label.

`wade task create` enforces the same conventional-commit **title** rule (the type
list is the single Python source in `utils/conventional.py`): a non-conventional
`--title` (or a plan file's `# Title`) is rejected, and interactive create
re-prompts. The PR title is derived from the task title verbatim, so this is
what keeps a wade-opened PR from ever failing the `PR Title Lint` CI check;
`done` also blocks on — and syncs — a stale non-conventional title on an already
open PR (see the completion-gate table below).

Like `wade plan`, `wade task create` also reads a `## Complexity` section from the
task body (from `--body`, a plan file, or interactive input): when present, its
value is attached as a `complexity:X` label on top of the project label — the same
signal that drives automatic model routing, so a hand-created task routes to the
right model just like a planned one. Labeling is best-effort: a failure to apply
the label never fails task creation, and a body with no `## Complexity` section
just skips it. An explicit `--label complexity:X` takes precedence over the body
value, so the task never ends up with two conflicting complexity labels.

If some files pass and others fail, a human must explicitly accept a
dependency-closed valid subset, even with `--yolo`. Noninteractive runs abort.
If you decline, or if every plan file fails validation, no tasks are created —
the generated `PLAN*.md` are preserved to a temp directory so you can fix the
reported errors and re-run instead of regenerating from scratch.

Both write guards cover **shell commands** as well as file edits, so a redirect
like `printf x > ../other-repo/app.py` is blocked, not just an `Edit` call. Shell
coverage is best-effort defense-in-depth: it catches ordinary commands, not
deliberate obfuscation (variable indirection, command substitution, subshells).

| Tool | Write guard | Session-completion guard |
|------|-------------|--------------------------|
| Claude Code | ✅ | ✅ |
| Cursor | ✅ | ✅ |
| GitHub Copilot | ✅ | ✅ |
| OpenAI Codex | ✅ shell (writes are sandboxed natively) | ✅ |
| Antigravity CLI | ✅ | ✅ |

The remaining supported tools (OpenCode, VS Code, Antigravity IDE) expose no hook
mechanism WADE can install into, so they receive neither hook guard. Their
session still loads the fixed workflow, and deterministic lifecycle commands and
completion gates remain authoritative.

### Completion gates

`wade implementation-session done` (and `review-pr-comments-session done`) is the
authoritative completion gate: it refuses to finalize until the work is actually
ready, then writes the `.wade/done@<HEAD>` marker and pushes. Policy gates normally
have an escape hatch under a `done:` block in `.wade.yml` (all default on).
Decision and integrity gates deliberately require an explicit valid outcome:

| Gate | Refuses when… | Hatch |
|------|---------------|-------|
| PR-SUMMARY | `PR-SUMMARY.md` is missing, empty, or still a template placeholder (both change-producing session types) | `done.require_pr_summary: false` |
| Documentation decision | neither an `--updated` nor reasoned `--not-needed` receipt exists for current HEAD | *no disable toggle; `docs --not-needed "<reason>"` records the explicit no-change outcome* |
| Sync | the branch is behind main — auto-syncs first, refuses only on conflict (both change-producing session types) | `done.require_sync: false` |
| Review ran | `wade review implementation` has no successful external-review or explicitly acknowledged self-review record for the current commit **and frozen REVIEW binding**, or the frozen workflow/skill bundle no longer matches its manifest. Bundle validation happens before receipts or pass counts are trusted. Prompt emission alone never satisfies this gate. **Implementation sessions bound this loop:** at `done.max_review_passes` (default 2), `wade review implementation` stops before launching an excess reviewer, while a valid `--ack-self-review` may still record its receipt; `done` remains authoritative and completes an unreviewed later commit with a cap-reached status instead of looping forever | `--skip-review`, `done.require_review: false` (auto-off when `ai.review_implementation.enabled: false`) |
| Resolved threads | unresolved PR review threads remain (review-comments only) | `done.require_resolved_threads: false` |
| Conventional title | the task title is not a conventional-commit title (the PR title is derived from it, so it would fail `PR Title Lint`) — blocks; when valid but the open PR's title differs, syncs the PR title to match (both session types) — if that sync fails while the PR's current title is itself non-conventional (lint would fail), `done` fails so it can be retried | `done.require_conventional_title: false` |
| Knowledge valid | committed knowledge/history has structural conflicts, invalid references, or uncommitted knowledge after sync; recovery pushes repeat reconciliation and cleanliness | *none — gated by `knowledge.enabled`; no `done.*` hatch* |

Finalizing an existing PR requires reading its current body successfully. If
that read or the body update fails, completion stops, clears the local done
marker, and leaves ready promotion, label removal, and bot-review triggers
pending. Re-run the session's `done` command after resolving access; it reads the
body again and preserves existing plan and user content. A successfully read
empty body remains valid. The branch may already have been pushed before this
retryable failure.

Summary and dependency updates preserve embedded plans, fenced examples, and
unrelated sections. An existing managed block is replaced in place. When an
empty update removes its content while a same-named human section remains, an
empty marker pair retains ownership so retries cannot delete the human section,
including headings exposed by removing old HTML content. Summary and review-status
changes are assembled together, so preservation and empty-pair decisions reflect
the complete update.
Otherwise the empty owned block is removed. Older unmarked `## Summary` and `## Dependencies` sections migrate only from a unique,
column-zero heading, stopping at the next top-level H1/H2 heading (including
indented and setext headings), managed block, or code fence. Ambiguous headings, broken or nested markers, duplicate owned blocks, and
unclosed fences, excessive nesting, or context changes that invalidate unrelated
managed ownership stop the update with a repair message. This also applies to new
`PR-SUMMARY.md` content: close its fences and keep marker examples inside fenced
code. Repair the indicated input and retry; dependency batches skip the affected
issue and continue with the others.

A **pre-push git hook** (`done.pre_push_backstop`, default on) backs the gate up:
a push of the session branch without a current `.wade/done@<sha>` marker is
refused, so committing-and-pushing straight past `done` doesn't work. It is
worktree-scoped (never touches your main checkout or sibling worktrees) and
chains to any pre-existing `pre-push` hook. **Honesty:** `git push --no-verify`
bypasses the backstop in one flag — this is a quality/backstop layer that makes
the gate hard to skip, not an airtight boundary.

`done` also writes a **`## Review Status`** line into the PR body recording the
review outcome — reviewed at `<sha>`, reviewer changed, skipped via
`--skip-review`, gate disabled (`done.require_review: false` /
`ai.review_implementation.enabled: false`), or completed at the active review
binding's pass cap. A skipped, stale-reviewer, or never-run review is therefore
visible to reviewers rather than hidden in worktree state.

After a PR merge, WADE updates the main checkout and restores any tracked local
changes using the exact stash SHA it captured, even if another worktree pushes
its own stash meanwhile. WADE preserves any remaining owned stash entry after
restoration because removing a positional stash entry can race with another push.
Recovery commands are printed on separate copyable lines, with shell-quoted
checkout paths and intact arguments even in narrow terminals. Inspect the
reported checkout using the printed stash-list command, compare SHA/ref/message,
and verify the current ref still names the intended SHA before manual cleanup.
Resolve conflicts before retrying the printed apply command; if the stash object
is unavailable, recover it first. Sync's apply command runs from the checkout
named in its explanation. Local recovery warnings do not mean the remote PR
merge failed.

## Task Providers

WADE can pull tasks from three backends — pick one when you run `wade init`:

| Provider | Where tasks live | Auth |
|----------|-------------------|------|
| `github` *(default)* | GitHub Issues | `gh` CLI |
| `clickup` | ClickUp list | API token in env var |
| `markdown` | A single committed `ISSUES.md` | None |

**PRs and reviews always flow through GitHub, regardless of the task provider.**
Non-GitHub providers compose a delegate that forwards every PR/review operation —
review-thread listing and resolution, PR comments, and review status — to GitHub
via the `gh` CLI, so `wade review pr-comments`, the auto-poll loop, and
`wade review-pr-comments-session fetch` / `resolve` behave identically across
providers. Only where a task itself lives differs.

### Task IDs and references

A task ID is the exact string its provider reports — GitHub numbers, Markdown's
generated decimals, or opaque ClickUp IDs such as `abc1234`. WADE never converts
it to a number, folds its case, or strips leading zeros, so `42` and `0042` are
different tasks. Pass IDs as-is everywhere: `wade implement abc1234`,
`wade task read abc1234`, `wade task deps abc1234 def5678`,
`wade implement-batch abc1234 def5678`, `wade review pr-comments abc1234`.
The numeric shorthand `wade 42` stays numeric-only; use the explicit commands
for other IDs. Any target that is not an anchored path is a task ID, even
`a/b`, `plan.md` or `~clickup490` — pass `./plan.md` (or an absolute, `../` or
`~/` path) to start from a plan file.
Anchored path forms are reserved for plan files and are unsupported as task
IDs, even when the provider reports such an ID.
`#42` works as shorthand for `42` only with GitHub and Markdown; ClickUp
targets are used exactly, and the ClickUp provider percent-encodes each ID in
its API paths.
After planning multiple tasks, the displayed `wade implement-batch` command
shell-quotes each ID and stays on one literal output line, including IDs with
brackets or shell metacharacters.

- **Branches and worktrees.** Canonical decimal IDs keep the
  `feat/42-add-auth` shape. Any other ID is encoded as one delimiter-free token,
  `feat/idv1_61626331323334-add-auth` (`idv1_` + lowercase UTF-8 hex), so
  punctuation, case and leading zeros cannot collide with the title slug or with
  another task. Resolution decodes only that exact token, which keeps title
  edits, re-entry, remote-only review recovery and cleanup bound to the same
  task. Empty IDs, IDs containing whitespace, IDs starting with `-` (they would
  parse as CLI options), anchored path IDs (absolute, `./`, `../` or `~/`), and
  IDs over 64 UTF-8 bytes are rejected before any branch, worktree, PR or task mutation.
- **Task-body references.** Dependency sections and tracking checklists use
  `#42` for GitHub and Markdown and `clickup:abc1234` for ClickUp (characters
  outside `[A-Za-z0-9_-]` are percent-encoded). Readers decode only complete
  references of the configured provider, so `#123abc` is never task `123`.
  Legacy `- [ ] #abc1234` ClickUp checklist items and `**Depends on:**` lines
  are still read for IDs containing only `[A-Za-z0-9_-]`. Ambiguous legacy
  punctuation such as `#a/b` is ignored as a whole; use `clickup:a%2Fb` instead.
  Malformed qualified references such as `clickup:a/b` are also rejected whole,
  rather than selecting the unrelated task `a`.
- **PR references.** Only GitHub tasks get GitHub issue syntax (`Implements #42`,
  `Closes #42`, `Part of #42`). Every other provider — including numeric
  ClickUp and Markdown IDs — gets a qualified, linked reference that GitHub
  cannot treat as a closing keyword: `Implements [clickup:abc1234](<url>)`
  while in progress, `Completes [clickup:abc1234](<url>)` once `done` records
  that the task should close. After a WADE-driven merge, the task is closed
  through its own provider using the exact ID, even when the PR is merged from
  the post-session menu before `done` ran; a `--no-close` completion (an
  `Implements …` line carrying a hidden `<!-- wade:no-close -->` marker) leaves
  it open, and an unreadable or
  structurally unscannable PR body, an unloadable project configuration, or a failed provider close
  leaves it open with a `wade task close <id>` hint. `done` replaces
  legacy `Closes #<id>` lines it wrote for external tasks and refuses — with a
  repair message — when such a line cannot be corrected unambiguously.

### ClickUp provider

Supply the ClickUp token through your shell or secret manager before running
WADE. The default name is `CLICKUP_API_TOKEN`. Set `provider.api_token_env`
to use a different environment variable. During `wade init`, WADE records
the variable name and validates the token if it is already in the process
environment. For a previous setup that stored its token in `.env`, load the
variable into your shell or move it to your secret manager.

Task state follows ClickUp's canonical `status.type`, regardless of the display
name: `closed` maps to WADE Closed; `done` and every other nonempty type remain
Open. A renamed Closed status still closes the task, and a custom status named
“Complete” does not. Legacy payloads with missing, null or blank type fall back
to the names `closed`, `complete` and `done`; typeless “Done” is therefore
ambiguous and retains the older Closed interpretation.

Closing a task reads its home List's effective statuses, including inherited
statuses, and sends the unique canonical Closed status's exact display name.
Missing or ambiguous metadata fails before the update; the returned task must
have canonical Closed type before WADE reports success. WADE does not assume
that “closed” or “Done” is the configured closing name.

Tracking tasks work like GitHub's: `wade task deps` writes
`- [ ] clickup:<id> — <title>` checklists and `**Depends on:** clickup:<id>`
sections, and `done` finds a task's open tracking parent by scanning every page
of the configured List (filtered to the issue label) for that exact child. A
failed scan is reported as a lookup failure, never as "no parent".

### Markdown provider

Useful when you want tasks versioned alongside the code, with no external
service. Each task is one `##` heading in the file:

```markdown
# Wade Issues

## #47239185 Add login feature

<!-- wade
state: open
labels: feature, complexity:medium
-->

Description body here. Sub-headings, code blocks, anything markdown.
```

- The file is resolved against the **main worktree**, so every linked
  worktree reads/writes the same physical file. No textual merge conflicts
  on `ISSUES.md`.
- IDs are random 8-digit decimal so two parallel `wade implement` sessions
  in different worktrees can't collide. Task bodies keep `#NN` checklist and
  dependency refs; PR bodies use `markdown:NN`, never GitHub's `#NN`.
- Configure via `.wade.yml`:

  ```yaml
  provider:
    name: markdown
    settings:
      path: ISSUES.md      # relative to repo root, or absolute
      auto_commit: false   # attempt a close-only commit for a clean tracked file
  ```

- After a PR merges, `provider.close_task` flips the section's `state` to
  `closed` in `ISSUES.md`. By default the file is left modified in your
  working tree — commit it yourself. Set `auto_commit: true` to have
  wade attempt a `chore: close markdown task N` commit containing only the selected task's
  state and `in-progress` label changes. Other file content and line endings
  remain intact, and unrelated staged or unstaged work stays untouched.
- Auto-commit requires the task file to be a clean tracked regular file with
  matching HEAD, index, and disk contents. Preexisting staged, partially staged,
  or unstaged task-file edits, hidden index flags, replacement objects, and
  uncertain repository state cause a warning and skip the commit. The task still closes on disk;
  its original staged version and flags remain intact. Optional task comments
  are separate edits and follow this same skip policy.
- Ordinary hooks and signing remain enabled. An invocation-local guard rejects
  a hook-expanded candidate before HEAD advances; it does not change installed
  hooks or persistent Git configuration. Unsupported Git hook dispatch
  (Git older than 2.36), hook rejection, signing failure, and Git errors are
  logged without undoing the disk closure. Hooks that directly edit other
  files or refs retain their own side effects.
- Task-like headings inside backtick or tilde fenced code blocks remain body
  or prelude examples. A real heading after a valid closing fence starts the
  next task; an unclosed fence continues through the end of the file. Fences
  use zero to three leading spaces and at least three matching delimiters;
  closing runs use the same delimiter, at least the opening length, and only
  spaces or tabs afterward.
- Tracking tasks with `- [ ] #N` checklist bodies work the same as with
  GitHub Issues — markdown's `find_parent_issue` scans every section's
  body for child refs.

## Permission modes, autonomy & sandboxing

### Permission modes

These autonomy tiers apply to ordinary launches and supported native Plan
terminals. Codex planning retains parent-only default/YOLO with a separate
collector approval policy, as described above.

`--permission-mode` sets how much autonomy the AI tool is granted — an axis
independent of the delegation `--mode` (which controls *how* a tool is
dispatched: prompt/interactive/headless). The tiers, most→least permissive, are
`yolo` > `auto` > `accept-edits` > `default`:

| Tier | Behavior |
|------|----------|
| `default` | Prompt for every action (no autonomy grant). |
| `accept-edits` | Auto-apply file edits; still prompt for shell/commands. Claude and Antigravity CLI. |
| `auto` | Classifier-mediated auto mode (a model reviews each non-read action). Claude and Cursor. |
| `yolo` | Full autonomy — no prompts. |

`--yolo` is a back-compat alias for `--permission-mode yolo`; an explicit
`--permission-mode` wins when both are given. The same values are accepted in
`.wade.yml` as `ai.permission_mode` (global) or `ai.<command>.permission_mode`
(per-command), with `yolo: true` still honored as the alias. A tier a tool
doesn't support is downgraded automatically for ordinary launches (for example,
`auto` → `accept-edits` when classifier auto is unavailable), with a warning — WADE forwards the requested tier and
[`crossby`](https://github.com/ivanviragine/crossby) owns the downgrade ladder. Native Plan combinations are validated strictly and
rejected if unsupported.
**Headless launches are always read-only** — any of `deps` /
`review_plan` / `review_implementation` / `review_batch` dispatched in headless
delegation mode runs at `default` regardless of the configured tier, and no
`--yolo` is forwarded to the subprocess. The *interactive* variants honor the
tier: `wade review plan`, `wade review implementation`, `wade review batch`, and
`wade task deps` all accept `--yolo` / `--permission-mode` (matching `wade review
pr-comments`), and `ai.review_batch.yolo: true` / `ai.deps.yolo: true` apply when
those commands run interactively; the auto-launched review session honors its own
tier via `ai.review_pr_comments` (see above). `plan` is not a permission mode —
it's driven separately — and is rejected (warn + fall back to `default`) if
configured.

The **resolved permission mode is always displayed** at launch, on every path
(TTY, non-TTY, headless, all-flags-explicit), with a one-line descriptor — so a
`default` session states what `default` means, and what is shown always equals
what is applied.

### Headless review budget

Those headless commands **auto-scale** their subprocess budget from the prompt
size and reasoning effort (600s floor → 1500s ceiling), so a large diff or a
high-effort run no longer times out at a flat budget. If a run does time out,
wade keeps whatever partial output the reviewer produced (rather than discarding
it) and **retries once** with a longer budget (1.5x the first attempt, always
strictly more time than the run that just timed out), bounded to a ~62.5-minute
worst-case total that the pre-launch advisory announces. Set `ai.<command>.timeout`
(seconds) to override: an explicit value is used verbatim and **turns off both
the scaling and the retry** — the escape hatch when your terminal/orchestrator
enforces a hard tool-timeout (set it just under that limit).

A **headless** reviewer also gets told its own deadline: the plan/code/batch
review prompt states the current attempt's budget in seconds, so it can
prioritize the highest-severity findings and wrap up before being cut off
rather than getting killed mid-thought. Interactive and self-review (prompt)
reviews have no subprocess kill, so they get "no hard deadline" wording instead.
Headless review and dependency analysis use Crossby's structured runtime. WADE
shows the final assessment and bounded provider diagnostics, rather than raw
protocol output. Unsupported model, effort, sandbox, or explicit command-policy
requirements fail before launch. The built-in `wade:*` lifecycle permission is
not needed by these analysis workers and is omitted; custom command rules are
forwarded for Crossby to validate.

Reported usage is displayed after the run and saved under the shared Git
directory's `.wade/usage/delegations/` directory. Each operation has one JSON
receipt with individual launched attempts and the sum of their reported metrics;
retries start fresh provider sessions. Missing counts remain unavailable, reported
zero remains zero, and partial coverage is shown as reported attempts / launched
attempts. These are provider-reported counts, not estimates of missing usage.
Receipts survive deletion of dependency-analysis worktrees, contain no prompts or
assessment text, and grant no review approval. Interactive usage continues to
depend on the provider's transcript support.

Use `crossby stats --all-projects` to see WADE's headless delegations,
managed planning runs, and transcript-verified implementation attempts
alongside the other apps. The shared history groups linked worktrees and
records reported usage for each attempt. A resumed implementation
transcript is recorded as session-scoped so cumulative counters stay out of
invocation totals.

### AI runtime sandbox profile

The defaults below apply to **non-plan launches**. Native planning uses the
independent request policies described in [Planning & base branches](#planning--base-branches).

`ai.sandbox` is a single cross-tool boolean that decides whether WADE launches
the **AI runtime** inside its own filesystem sandbox. It governs the external
runtime boundary only — it never relaxes WADE's own guards (see below).

| Setting | Meaning |
|---------|---------|
| `sandbox: false` (**default**) | Launch the runtime unrestricted. Codex gets `--sandbox danger-full-access`, Cursor `--sandbox disabled`. Repository commands and delegated child tools keep **normal host access and credentials**. |
| `sandbox: true` | Launch the runtime confined. Codex gets `--sandbox workspace-write`, Cursor `--sandbox enabled`. |

Network access is **on in both non-plan profiles** and is not configurable for
ordinary launches. Not every phase needs it (dependency analysis does not),
but the phases that do — `git
fetch`/`push`, `gh`, package installs — cannot work without it, and the profile
is fixed at launch.

Set it globally or per command, and override it on any launch command
(`implement`, `implement-batch`, `plan`, `review pr-comments`, `task deps`, `smart-start`,
and the `i`/`r`/`p` aliases) with `--sandbox` / `--no-sandbox`:

```yaml
ai:
  sandbox: true                 # confine every session's runtime
  implement:
    sandbox: false              # ...except implementation (per-command wins)
```

Precedence: `--sandbox`/`--no-sandbox` > `ai.<command>.sandbox` > `ai.sandbox` >
**unrestricted**. WADE pins the resolved profile explicitly in *both* directions,
so an ambient setting in your own Codex `config.toml` can never silently move the
boundary of a WADE-managed session. The resolved profile is printed at launch
next to the tool, model, effort, and permission mode, with its meaning spelled
out — the security posture is never left implicit.

> **Why unrestricted is the default.** WADE runs a deliberately multi-model
> workflow: a session delegates to reviewers and dependency analysers that
> authenticate separately. Every `wade` command is a child of the AI runtime, so
> a sandboxed outer runtime hands its sandbox to every child — and a separately
> authenticated reviewer such as Claude Code loses its normal host login. That is
> what makes delegated multi-model sessions fail in practice (#478).

**`unrestricted` is not "unattended".** The profile is orthogonal to
`permission_mode`: it moves the OS boundary, not the approval tier. Codex's
`--sandbox danger-full-access` is a distinct flag from
`--dangerously-bypass-approvals-and-sandbox`, so disabling the sandbox never
implies `yolo` and never changes the resolved autonomy tier. Treat it as an
intentional project opt-in to host access, not as a synonym for skipping prompts.

Only tools with a sandbox toggle (Codex, Cursor) act on the setting. The
capability handling is deliberately **asymmetric**, because the default is
`false`:

- `sandbox: false` on a tool that never sandboxed anything (Claude, Copilot, …)
  is a silent no-op — those runtimes are already unrestricted.
- `sandbox: true` **explicitly requested** on a tool with no sandbox toggle is a
  visible error naming the tool. WADE cannot impose a boundary the runtime does
  not have, and will not pretend it did. No tool ever receives an invented flag.

#### Worktree git metadata under `sandbox: true`

A worktree's git metadata lives **outside** the worktree tree
(`<main>/.git/worktrees/<wt>` and `<main>/.git`), so under `workspace-write`
every git write — `git add`/commit, ref updates, stash, and `wade sync`/`done` —
would fail with `Unable to create …/index.lock` or `could not write index`. WADE
fixes this automatically: it passes the worktree's absolute path to the launcher,
which grants those out-of-root git-metadata dirs as sandbox writable roots (the
OS sandbox otherwise stays fully enabled — this widens nothing else). It is
transparent, needs no Codex config or manual approval, and is inert under
`sandbox: false`, where there is no boundary to widen.

#### WADE's own guards are unaffected

Disabling the runtime sandbox does not disable WADE's containment. The
worktree-containment guard actually gets **wider**: under `sandbox: true` it is
narrowed to the shell token (Codex's sandbox already covers tool-call writes, but
permits `/tmp` and `$TMPDIR`, so a shell redirect can still escape), while under
`sandbox: false` the **full** matcher is installed because nothing else covers
tool-call writes outside the worktree. The plan-artifact guard, lifecycle hooks,
the Stop hook, and the pre-push backstop are identical in both profiles.

#### Plan → implement handoff

The sandbox is a launch-time OS property: a process started confined cannot drop
its sandbox later. An accepted plan handoff runs after the planner child exits,
so WADE assesses the **actual parent runtime enclosing the handoff**, not the
former planner's requested profile. When that runtime is detected as sandboxed
and implementation resolves to **unrestricted**, WADE fails the handoff rather
than claiming a terminal child escaped the parent boundary. It names the runtime
it could not escape, and you open a new host terminal and run the displayed
`wade implement <issue> --no-sandbox` command. Without a published sandbox
signal, the ordinary nested-launch guard applies rather than guessing.

#### An inner `wade` process cannot escape a parent sandbox

Every `wade` command you run from inside an AI CLI session is a **child** of that
session. If the session was launched under an OS sandbox, every descendant
inherits the boundary — no profile WADE resolves, and no flag it passes to a
delegated runtime, can widen it. WADE will never claim otherwise, and there is no
setting that changes it. **The fix is always to relaunch the outer session with
the profile you want**, from a host terminal.

What WADE does instead is say so. When the resolved profile is unrestricted and
the enclosing runtime is *known* to be sandboxed, it names that runtime when it
can (or says **the enclosing AI runtime** when an identity marker is absent) and
prints the exact command to re-run — on implementation, plan,
PR-comment review, and every delegated operation (dependency analysis, plan/code
review, batch review), plus batch implementation before it dispatches terminal
brokers. That command preserves the resolved tool, model, effort,
and permission mode; only the sandbox profile changes to `--no-sandbox`.
Implementation and PR-comment retries reuse their frozen method bindings rather
than repeating `--skill` / `--review-skill` flags, while fresh delegated
operations carry their requested bindings. It warns and proceeds rather than
blocking: a delegated tool whose credentials happen to be reachable from inside
the sandbox may still
succeed, so refusing to try would break sessions that work today.

Detection is deliberately **best-effort and conservative**. WADE reads only
sandbox signals a runtime actually publishes and never infers confinement from
tool identity — a tool that *can* be sandboxed is not a tool that *is* sandboxed.
Today Codex publishes `CODEX_SANDBOX` for macOS Seatbelt, but its Linux Landlock
sandbox with network enabled publishes neither that marker nor a usable
`CODEX_SANDBOX_NETWORK_DISABLED` marker. WADE must report that Linux environment
as *unknown*, not unrestricted; if the distinction matters, relaunch from a host
terminal rather than expecting a diagnostic. When there is no signal WADE stays
silent rather than asserting a cause it cannot support. A confident wrong
diagnosis is worse than the opaque error it would replace. Managed Codex sessions
are still recognised when they expose session/thread markers instead of the
legacy `CODEX_CLI` marker; their displayed identity remains **Codex CLI**.

An explicit unrestricted signal (for example, Codex's
`CODEX_SANDBOX=danger-full-access`) is different from an absent signal: WADE
does **not** recommend relaunching the outer session for a permission- or
network-shaped launch failure in that case. The parent has already confirmed it
is unrestricted, so check executable permissions and network configuration
instead.

**Troubleshooting order** when a delegated tool fails to launch:

1. **Read what WADE printed.** An explicit sandbox-policy denial plus a named
   runtime and command means relaunch the outer session with that command. A
   generic permission or network denial also needs local checks below.
2. **Check whether the reviewer actually started.** A reviewer that ran and
   exited non-zero is a different problem; "relaunch the outer session" is wrong
   advice for it. WADE distinguishes the two. A generic launch denial can also
   be bad executable permissions or network configuration; a refusal WADE made
   itself (an unknown tool, a tool with no headless mode) never reached the
   sandbox and gets generic remediation instead.
3. **Check executable permissions, network, and the tool's own login/PATH** in the runtime where it must run
   (`gh auth status`, the delegate's own auth command). A separately
   authenticated delegate needs its *own* credentials, not WADE's.
4. **Re-run the phase readiness check** (`wade implementation-session check`,
   `wade review-pr-comments-session check`, …) for a narrow `reason=…` and its
   least-privilege remediation.
5. **Only then** widen the profile — and widen the *outer* session, not the
   child.

> **Narrow, optional exception: Codex project prefix rules.** Codex can be
> configured to run specific command prefixes outside its sandbox, which elevates
> a single command without relaunching the session. It is a Codex-side setting
> WADE neither writes nor reads, it applies per command rather than to the
> session, and it does not change anything above: the session is still sandboxed
> and every other child still inherits that. Treat it as an escape hatch for one
> stubborn command, **not** as WADE's path for running unrestricted — that path
> is relaunching the outer session.

#### Migrating from `ai.network_access`

`ai.network_access` was a Codex-only network pin, enabled by default for
`implement` and `review_pr_comments` and off everywhere else. It is **retired**.
An existing `.wade.yml` that still carries it keeps loading and passes
`wade check` with a **warning, not an error**; the key is ignored, and `wade
update` strips it — that is the only command that runs the config migration
pipeline. Replace it with `ai.sandbox` if you want the old confinement back:

```yaml
ai:
  sandbox: true                 # restores the pre-#478 Codex behaviour
```

### Session readiness and least-privilege remediation

Every `wade` command an agent runs is a child of the AI tool. It inherits that
tool runtime's filesystem sandbox, environment/PATH, network policy, `gh`
credentials, and the effects of any command or hook approval. WADE does not
become privileged because it launched the session: a `wade … done` call and its
own `git`/`gh` subprocesses are subject to the same containment.

Run the phase-specific readiness check as the first agent action. The
implementation and PR-comment lifecycle commands also repeat the same
non-mutating check immediately before `catchup`, `sync`, `done`, `fetch`, or
`resolve`, so a resumed session cannot turn a changed sandbox/PATH/credential
state into a late raw Git or GitHub failure. `done` checks the worktree it will
act on, so running it from the main checkout with a worktree/issue target or
`--plan` still works. It reports stable capability failures:
`WORKTREE_GIT_BLOCKED` (3), `GITHUB_CLI_BLOCKED` (4),
`GITHUB_AUTH_BLOCKED` (5), `GITHUB_API_BLOCKED` (6),
`KNOWLEDGE_STAGING_BLOCKED` (7), and `PLAN_DIR_BLOCKED` (8) — plus one
non-failure state, `PLAN_DIR_ONLY` (exit 0), described next. The result includes a
machine-readable `reason=…` and narrow remediation; do not disable a sandbox
globally or give the AI write access to the main checkout.

When `wade plan` cannot create a planning worktree — bootstrap failed, or you
are not in a git repo — it falls back to a standalone plan directory and runs
the agent from your checkout. That supported mode reports `PLAN_DIR_ONLY`
(exit 0) with a `plandir=…`: planning proceeds, but the agent may write only
that directory. `PLAN_DIR_BLOCKED` means even the plan directory is not
writable.

| Agent session | Run in the AI runtime | Required there | Intentionally not required there |
|---|---|---|---|
| Planning | `wade plan-session check` | a worktree with local `.wade/` handoff artifacts — or, in the `PLAN_DIR_ONLY` fallback, just a writable plan directory | GitHub, remote network, and task-persistence Git metadata — the parent `wade plan` finalizes tasks/PRs after exit |
| Dependency analysis | `wade deps-session check` | worktree output and optional local vote staging | GitHub and Git metadata writes — the parent `wade task deps` reads/updates task data after exit |
| Implementation | `wade implementation-session check` | worktree plus Git metadata writes, usable `gh` authentication, and a read-only GitHub API route | main-checkout writes |
| PR comments | `wade review-pr-comments-session check` | the same Git/GitHub capabilities as implementation, because it fetches threads, syncs, resolves, and completes a PR | main-checkout writes |

Direct knowledge proposal commands additionally need write access to the ignored
Git-common-directory queue. Native plan observations can instead stay in the
explicit handoff artifact for the parent to persist; local handoff readiness does
not promise that direct common-queue writes are available.

Implementation and PR-comment checks require GitHub regardless of the task
provider: Markdown and ClickUp can own tasks, but PR creation, review threads,
and `done` still use GitHub. The check first verifies that `gh` can start in the
actual runtime (`GITHUB_CLI_BLOCKED` distinguishes a missing/blocked executable
from bad credentials), then runs `gh auth status` and `gh api user --method
GET`; all three are non-mutating and have a short bounded timeout. It cannot
prove credentials for an arbitrary Git remote, test dependencies, or a
project-specific hook — those run later under the same sandbox and surface
their own exact error.

`permissions.allowed_commands` and a tool's approval UI only decide whether the
agent may launch a command such as `wade`; they do not grant filesystem or
network authority to the child process. Likewise, WADE's installed hooks are
guardrails, not privilege escalation: a failing hook may block a command, but
cannot make `gh`, Git metadata, or a network route available.

If `wade review implementation` cannot launch its reviewer because of missing
credentials, PATH, or sandbox execution access, it does not consume a
`done.max_review_passes` slot: repair the runtime and retry. A real headless
timeout and a reviewer that launched but failed both consume a review pass
without certifying completion. A reviewer that exits successfully with empty or
whitespace-only output is such a launched failure: empty output is not evidence
of a review, so the command reports the missing assessment (with any reviewer
stderr), records a non-satisfying `failed` receipt, exits 1 and repeats the exact
retry command. An explicit nonempty "no findings" assessment is still a
successful review. Prompt/preflight failures, skipped dispatches,
and explicit human cancellation do not consume a pass.

A reviewer that **never started** — including a sandbox-capability refusal before
the launch — is recorded as an *unattempted* review so the state is auditable,
and that record is deliberately inert: it satisfies no review
requirement, spends no review pass, cannot overwrite a real receipt already
written for the same commit, and leaves `wade implementation-session done` and
`wade review-pr-comments-session done` closed. An infrastructure failure must
never be able to certify a commit. A reviewer that started and exited non-zero
writes a consuming, non-satisfying `failed` receipt: inspect its output before
retrying. Failed receipts cannot serve as incremental review baselines. Below
the configured cap, implementation completion still requires a satisfying
review; PR-comment completion always requires one. At the existing implementation
cap, completion reports unreviewed/cap-reached status rather than approval.

Passes count distinct commit-and-frozen-binding tuples, not process launches.
Repeated crashes on the same commit consume one tuple; a later successful review
promotes that receipt without adding a pass. A timeout, no-diff, or successful
receipt takes precedence over a later failure for the same tuple. Older WADE
versions do not understand the new `failed` outcome; use the current runtime to
read its receipts rather than expecting an older runtime to count them.

For Codex, WADE launches unsandboxed by default so delegated tools keep their
own host credentials; set `ai.sandbox: true` (or pass `--sandbox`) to keep
`--sandbox workspace-write`, where WADE/crossby add only the linked worktree's
private/common Git metadata directories. Every session has network access in
both profiles for its GitHub lifecycle.
Standalone `wade review plan`, `wade review implementation`, and `wade review
batch` runs also accept `--sandbox` / `--no-sandbox`; an inherited-sandbox
diagnosis gives the host-terminal relaunch command with `--no-sandbox` so it
overrides an `ai.sandbox: true` configuration. The command also preserves the
selected review mode, tool, model, effort, permission mode, staged scope, and
review-skill overrides so the retry reviews the same operation.
For Claude Code and Cursor, allowlist the worktree/Git metadata paths and only
the GitHub domains needed by the session rather than choosing unrestricted shell
access. Copilot and VS Code need network plus usable `gh` credentials in their
host runtime. OpenCode shells execute with host authority, so treat the selected
host runtime and its credentials as the boundary rather than assuming a
worktree is one. These are external tool/runtime settings; WADE reports missing
capabilities but never rewrites them.

Project knowledge separates committed-evidence assessment, publication, usefulness,
and historical relationships. Use `wade knowledge check <id> current|contradicted
--file <path> --note <reason>` for a fresh check and `knowledge feedback` for
usefulness. Legacy up/down/stale votes remain historical; they never hide claims
or establish correctness. `knowledge reconcile --against HEAD --check --json`
reports committed proof without fetching or changing HEAD/index/working files.
Source evidence marked skip-worktree/assume-unchanged is refused; normal generated
pointer flags do not block other source paths. Proof ignores replacement objects.
`--apply` appends exact-duplicate aliases while retaining every member's history.

Main, detached planning/dependency sessions and bounded reviewers persist ignored
owner-bound proposals in the Git common directory. Bootstrap never drains old
main feedback into the next PR. `knowledge proposals list|retain|discard|accept`
provides explicit disposition; acceptance requires the original parent's verified
task/content association and grants no correctness. Check fresh committed proof
after acceptance. Bounded planning/dependency observations retain their original
parent or service-verified destination through cleanup; ambiguous multi-task
observations remain pending. Switched branches cannot inherit knowledge author authority; repeated same-task
acceptance reuses shared event bytes. Local prose edits withhold committed labels.
Invalid evidence history is visible in `knowledge get`
and withholds correctness labels. Legacy logs remain intact and require explicit owner-verified
`knowledge proposals recover --worktree <original-parent>`. See
[the knowledge reference](https://github.com/ivanviragine/wade/blob/main/docs/dev/knowledge.md) for proof types and recovery.

## Supported AI Tools

Adapters, model/effort resolution, and per-tool config (allowlists, hooks) are powered by [`crossby`](https://github.com/ivanviragine/crossby), WADE's AI-tool-integration dependency.

The model catalog includes GPT-6.2 Astra and Sol (plus GPT-6.1 Terra) for Codex,
Copilot, and OpenCode, GPT-6.3 Astra for Codex, Copilot, and OpenCode, Claude Fable 5.2,
Gemini 4 Neon, Hydrogen, and Carbon (with `xhigh` effort on Antigravity CLI for
Neon and Hydrogen), and current Cursor/OpenCode variants. Gemini 4 Argon left
the catalog ahead of its December 15, 2026 shutdown; use `gemini-4-carbon`. These are available in model selection and
autocomplete. Existing default models remain unchanged; choose models like
`--model gpt-6.2-sol` or `--model gemini-4-neon` explicitly.

| Tool | Binary |
|------|--------|
| [Claude Code](https://claude.com/product/claude-code) | `claude` |
| [Legacy Cursor CLI](https://www.cursor.com/) | `cursor-agent` or `agent` |
| [Grok Build](https://docs.grok.com/build/overview) | `grok`, `agent`, or `cursor-agent` |
| [GitHub Copilot](https://github.com/features/copilot/cli) | `copilot` |
| [OpenAI Codex](https://developers.openai.com/codex/cli/) | `codex` |
| [OpenCode](https://opencode.ai/) | `opencode` |
| [VS Code](https://github.com/features/copilot/ai-code-editor) | `code` |
| [Antigravity IDE](https://antigravity.google/) | `antigravity` |
| [Antigravity CLI](https://antigravity.google/) | `agy` |

> In `.wade.yml`, refer to a tool by its **config ID**, which matches the binary
> above except for legacy Cursor (`cursor`), VS Code (`vscode`), and Antigravity CLI (`antigravity-cli`).
> Antigravity IDE (config ID `antigravity`) is launch-only — WADE opens your
> workspace in the desktop app; its workflow files are provisioned via the
> Antigravity CLI's shared `.agents/` layout.

Use `--ai grok` or set `tool: grok` in `.wade.yml` to choose Grok Build.
WADE lists the models available to your Grok account. Set a model and effort for
each workflow command or add complexity-based defaults under `models.grok`.
Choose an explicit model for Grok reasoning effort overrides. For native Plan,
use default prompting. WADE switches inherited approval settings to default for Grok Plan. Grant project hook trust when Grok prompts
so WADE's worktree guard can run. Grok uses its own native session IDs for resume.
Use WADE's session commands to complete the work. This adapter lacks automatic
Stop reminders and SessionStart or prompt-submit context hooks.

Use `cursor` for an installed legacy Cursor CLI. If a configuration used the
unified CLI through the older Crossby `cursor` selection, change its tool to
`grok` and check the saved model IDs.

## Agent Skills

WADE keeps the workflow fixed while letting you replace the methodology. Every
interactive session gets an authoritative `.wade/session/WORKFLOW.md`; it still
contains planning/implementation/review steps, documentation, synchronization,
and `done` regardless of which skills are selected. Agent Skills control only
*how* the WORK or REVIEW step reasons.

Default replaceable methods:

| Operation | WORK method | REVIEW method |
|---|---|---|
| planning session | `builtin:planning` | `builtin:plan-review` |
| implementation session | `builtin:implementation` | `builtin:code-review` |
| PR-comment session | `builtin:review-comments` | `builtin:feedback-fix-review` |
| batch review | `builtin:batch-review` | — |
| dependency analysis | `builtin:dependency-analysis` | — |

Custom skills stay generic: they do not need to mention WADE, worktrees,
session commands, markers, review budgets, or `done`. WADE wraps their
methodology in its fixed lifecycle or bounded operation contract.

Project skills are discovered from every skill root supported by the selected
tool integration, including real or symlinked `.claude/skills`,
`.agents/skills`, `.cursor/skills`, and `.github/skills` layouts. WADE merges
the new worktree inventory with the main checkout so local-only/ignored skills
are available too, while worktree content wins for matching tracked paths.
Generated `task` and `knowledge` command-support projections are excluded from
methodology discovery, so they cannot shadow a project skill with the same name.
WADE copies the complete skill directory—`SKILL.md`, references, scripts, and
assets—into the session snapshot; source directories are never overwritten or
pruned.

Use explicit refs:

- `builtin:<name>` for a bundled default;
- `project:<name>` for a unique discovered project skill;
- `path:<repo-relative-directory>` to select one exact source when names collide.

Bindings are ordered and frozen in `.wade/session/manifest.json`. Resuming uses
the same physical copies even if config or the main checkout changes. To change
an active session, use `--refresh-skills` with the session command or run
`wade session refresh-skills`; an override without explicit refresh fails.
In a worktree-less planning fallback, session diagnostics and refresh target the
temporary bundle advertised to the agent while continuing to load config and
project skills from the checkout that launched it.

Example configuration (all sections are optional; omitted values keep the
defaults):

```yaml
skills:
  project:
    discover: true
    include: ["*"]
    exclude: []

sessions:
  implementation:
    skills:
      work: [project:django-implementation]
      review: [project:security-review]
  plan:
    skills:
      work: [builtin:planning]
  review_pr_comments:
    skills:
      work: [builtin:review-comments]
      # Omit review to use builtin:feedback-fix-review.

delegations:
  code_review:
    skills:
      work: [project:security-review]
  plan_review:
    skills:
      work: [builtin:plan-review]
  batch_review:
    skills:
      work: [builtin:batch-review]
  dependency_analysis:
    skills:
      work: [builtin:dependency-analysis]
```

For a new session the order is CLI override, session binding, mapped delegation
binding for REVIEW, then built-in default. A session REVIEW binding wins over a
different `delegations.code_review`/`plan_review` value for that session.
Standalone review, batch, and dependency operations use their delegation
binding. `wade skills resolve` prints every candidate and the winner.

The shared `delegations.code_review.skills.work` setting is an explicit fallback
for both implementation and PR-comment session REVIEW slots. It intentionally
replaces the stage-specific built-in default—including
`builtin:feedback-fix-review` for PR-comment sessions—unless that session sets
its own `skills.review`; existing frozen sessions keep their recorded binding
until explicitly refreshed.

Tool-native roots receive only fixed command-support skills. Session lifecycle
comes from the rendered workflow, while default or custom methodology is frozen
inside the session bundle. Deprecated phase skills are not installed.
Resume revalidates workflow identity and the complete physical bundle against
its manifest digest; completion does the same before trusting a review receipt.
Stale metadata and edited, missing, extra, or unsafe snapshot content require an
explicit `--refresh-skills` or `wade session refresh-skills` replacement.

This redesign is a clean cutover. It does not import pre-redesign phase-skill or
review-marker state. Resuming an older in-flight worktree creates the current
session bundle, and its current commit must complete the new review and
documentation-decision gates before `done` can accept it.

### Session communication

While a session works, it reports **by exception**: terse on success — just
the actionable handles (task/PR numbers, URLs, the next command), no running
recap. When something needs your attention or a decision only you can make,
the agent reports it in 1–2 sentences with brief context, its complexity
(easy/medium/complex/very_complex), and a recommendation. It then asks
through the native question component, with the recommended option first and
labelled "(recommended)".

Each session **ends** with a compact emoji step-status summary instead of a
prose recap: one glyph per step (✅ done · ⚠️ needs your attention · ❌
failed/blocked · ⏭️ skipped/disabled) on a single line, the handles, an
explicit attention line
(either "Nothing needs your attention" or the items that do), and a bold
**Next:** action. Every finite-choice decision — including whether to exit —
is a native dialog with the recommended option first.

## Extension Hooks

Configure automated setup when worktrees are created via `wade implement` or `wade implement-batch`. Add a `hooks` section to `.wade.yml`:

```yaml
hooks:
  post_worktree_create: scripts/setup-worktree.sh
  copy_to_worktree:
    - .env
    - .env.example
```

**`post_worktree_create`** — A setup script to run after each worktree is created. Use it to install dependencies, run builds, or prepare the environment so worktrees are ready to use immediately.

**`copy_to_worktree`** — Files to copy from the project root into the worktree before running the hook. Useful for secrets and config files (e.g., `.env`) that are gitignored and wouldn't otherwise be present in a new worktree.

See [`templates/setup-worktree.sh.example`](https://github.com/ivanviragine/wade/blob/main/templates/setup-worktree.sh.example) for a starter script.

### Repo-quality gates

Three **opt-in, off-by-default** quality gates enforce code hygiene at the
commit boundary (and in-turn). Nothing is installed unless you configure it:

```yaml
hooks:
  pre_commit:
    lint: ./scripts/check.sh --lint   # runs on `git commit`; non-zero blocks it
    test: ./scripts/test.sh           # runs on `git commit`; non-zero blocks it
  commit_msg:
    conventional: true                # rejects a non-Conventional-Commit subject
  post_tool_use:
    enabled: true                     # feed lint findings back to the agent in-turn
    lint_cmd: ruff check              # FILE-SCOPED linter (the edited path is appended)
    timeout: 10                       # seconds; the linter is skipped on overrun
```

- **`pre_commit`** installs a per-worktree `pre-commit` git hook that runs the
  configured `lint`, then `test`, command(s). A non-zero exit blocks the commit
  and surfaces to the agent as a normal error. Set only the step(s) you want.
  Running the full `test` suite on every commit can be slow — prefer a fast
  subset there, or use `lint` alone.
- **`commit_msg`** installs a per-worktree `commit-msg` git hook that validates
  the subject line against [Conventional Commits](https://www.conventionalcommits.org/).
  A non-conforming subject blocks the commit. A `BREAKING CHANGE:` footer only
  marks an already-typed commit as breaking (an alternative to the subject `!`);
  it does not exempt the subject from the type requirement.
- **`post_tool_use`** feeds lint findings back to the agent *in-turn* — the
  cheapest moment to fix them, while the edit is still in working memory. It is
  **file-scoped**: `lint_cmd` runs on just the edited path (appended as a
  positional arg), on tools whose hooks can inject context back to the agent
  (Claude, Cursor, Codex, Copilot; Antigravity CLI is skipped). If `lint_cmd`
  is unset, wade falls back to `pre_commit.lint` run **whole-repo** on every
  edit — which is slower and may error on an unexpected positional arg, so
  prefer configuring a file-scoped `lint_cmd`. This layer never blocks.

Like the pre-push backstop, the git hooks are worktree-scoped (never touch your
main checkout or sibling worktrees) and chain to any pre-existing hook of the
same name. **Honesty:** `git commit --no-verify` bypasses the pre-commit and
commit-msg hooks in one flag — these are **quality** gates that make messy or
untested commits hard to land, not airtight enforcement boundaries.

## Shell Integration

To make `wade cd <N>` actually change your directory (instead of just printing the path), add this to your shell profile:

```bash
eval "$(wade shell-init)"
```

Tab completion:

```bash
wade --install-completion bash   # or zsh / fish
```

## Upgrading

```bash
wade update
```

Detects your install method (`uv tool`, `pipx`, Homebrew) and upgrades automatically, then refreshes all managed project files.

## Contributing

See [CONTRIBUTING.md](https://github.com/ivanviragine/wade/blob/main/CONTRIBUTING.md).

Maintainers ship batches through the [reviewed release-PR process](https://github.com/ivanviragine/wade/blob/main/docs/dev/releases.md).
Normal merges refresh one pending release PR. Merge that reviewed PR to approve
automatic tagging, verified PyPI publication and public GitHub release notes.

## License

[MIT](https://github.com/ivanviragine/wade/blob/main/LICENSE)
