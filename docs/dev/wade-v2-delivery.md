# WADE v2 delivery map

**Companion to the [product specification](wade-v2-spec.md) · Revision 11 · [Implementation decisions](wade-v2-decisions.md)**

> This map records the original build order and acceptance scenarios.
> [PR #681](https://github.com/ivanviragine/wade/pull/681) brought the
> combined change to `main`. For new work, follow the [contributor guide](../../CONTRIBUTING.md).

## Build order

**One release covers all 52 deliverables, including the experiments.** These milestones organize implementation and testing. Keep the IDs when creating issues. Group closely related rows around a user scenario, the relevant spec link, prerequisites and an observable result. A row can be demonstrated before the rest of v2 is ready.

| Milestone | Work | Demonstrate |
| --- | --- | --- |
| 1. Shared basics | F1, F2, D5 | Identify a checkout, save progress and recover it. |
| 2A. Daily workflow | D1–D4, D7, D9 | Edit without WADE, link the task, switch tools and generate a standup with evidence. |
| 2B. First PR | F3–F8, R1–R10, D6 | Interrupt a quick fix after internal implementation review. Resume, verify the repair and publish. |
| 3. Combined workflow | D10 | Approve one tracker update and show the same result in the skill and CLI. |
| 4. Planning and feedback | P3, P1, P2, P4 | Review a plan before implementation, request review on a ready PR and handle feedback through merge. |
| 5. Integrations and continuity | E1–E9 | Use Comitia and Magoo, try specialist work, adopt existing changes and import DALE history. |
| 6. Time and outcomes | T1–T5, D8 | Fit work into available time and compare outcomes for similar tasks. |
| 7. Cockpit and experiments | U1–U5 | Control work locally, reconnect a terminal, compare alternatives and answer a paused question remotely. |
| 8. Release | P5 | Prove the complete workflows together before shipping. |

Develop 2A and 2B independently. Start later work as soon as its listed dependencies are available. Use fresh checkouts and an isolated development install. Verify that its hooks and skill call that install even when another `wade` is on the shell path. No legacy runner is required.

**Build WADE on [one integration branch](wade-v2-spec.md#target-a-shared-branch).** The v2 task PRs targeted `wade-v2`. [CI](../../.github/workflows/ci.yml) and [PR title checks](../../.github/workflows/pr-title-lint.yml) run for all PR targets. [Release preparation](../../.github/workflows/auto-version.yml) runs on `main`.

**Switch installations deliberately.** Use a separate checkout and environment for [development](../../CONTRIBUTING.md#development-setup). The project uses `version: 3`. Removing its temporary [base branch](../commands.md#base-branch) at P5 lets fresh tasks follow the repository default. Keep released installations and old sessions separate.

**Use v2 as it takes shape.** Start everyday use in 2A as soon as hooks, task links, checkpoints and standup work across two tools and one tracker. Continue testing the other hosts and providers as development proceeds. After 2B, deliver small fixes in a real project set up for v2. Check that those fixes appear in the daily workflow in milestone 3. From milestone 4 onward, use v2 for routine planning, delivery and feedback. Try the integrations, time planning and cockpit as they land. Record missed activity and unnecessary steps in the relevant issues. Keep the [single release](#8-release-together) at P5.

## 1. Shared basics

[Identity and continuity](wade-v2-spec.md#3-work-and-continuity) · [Setup](wade-v2-spec.md#start-fresh)

| ID | Deliverable | Needs | Acceptance example |
| --- | --- | --- | --- |
| F1 | Resolve checkout, provider, exact task and PR identities | — | Two repositories each have PR #107. A numeric tracker ID `107` stays distinct from `--pr 107`. Select the right repository or ask. Preserve opaque IDs. |
| F2 | Discover project settings and offer fresh setup | F1 | `wade init` writes `version: 3` locally without committing. Include the optional [PR base](wade-v2-spec.md#target-a-shared-branch) in the confirmed [initial setup](wade-v2-spec.md#start-fresh). Leave unsupported files untouched. Personal registration works without setup. |
| D5 | Park and recover a local checkpoint | F1 | Save the next action without a task, model or hooks. Keep any verified PR link. Resume in another tool with staged and unstaged work intact. |

**Check Crossby alongside milestone 1.** Verify host events and structured review output. For each host, test agent detection, scoped writer permissions and whether WADE can distinguish a developer's confirmation from automatic permission. Exercise the [terminal fallback](wade-v2-spec.md#who-can-approve) where necessary.

Before settling how R1–R3 launch a writer, try attaching a separate local client to a terminal started from the CLI, then disconnect and reconnect to the same process. Crossby's [browser UI](https://github.com/ivanviragine/crossby/blob/main/docs/ui.md) already reconnects to sessions it starts itself. Record what the CLI path can reuse and schedule any missing Crossby support with its owner. The full cockpit and end-to-end test stay in [U3](#7-cockpit-and-experiments).

## 2A. Daily workflow

[Daily commands](wade-v2-spec.md#4-the-personal-workflow) · [Activity](wade-v2-spec.md#work-outside-a-run) · [Linking](wade-v2-spec.md#link-or-adopt-existing-work) · [Skill and shortcuts](wade-v2-spec.md#inside-a-coding-tool)

| ID | Deliverable | Needs | Acceptance example |
| --- | --- | --- | --- |
| D1 | Register a repository and enable supported hooks by default | F2 | Without `wade init`, observe a linked worktree while respecting exclusions. Leave a separate clone alone. Repeating setup preserves existing hooks and records each event once. Opting out stops collection. |
| D2 | Record confirmed activity and recover context quietly | D1 | Replay Claude edits, Codex patches and Cursor events. Include a rename and a failed edit. Clean startup stays silent. Coalesce edits, honor reminder cooldowns and pause reminders without stopping collection. Use no per-edit Git scan or network call. Preview local Git history with `wade activity sync --dry-run`. Running the import twice records each change once. |
| D3 | Connect providers and read tasks, PRs, reviews, threads and CI | F1, F2 | Use project settings or connect ClickUp for a registration using the [existing credential reference](../guide.md#clickup-provider). Respect exclusions. Refresh finds a browser change without a hook. A failed command proves no transition. Label offline sources. |
| D4 | Link or unlink a branch and combine the evidence | D2, D3, D5 | Park without a task. After refresh verifies a PR opened in the browser, resume that checkpoint by PR number. Without `wade init`, `wade link PAY-142` groups the evidence once without starting a writer or changing ClickUp. Ambiguous work stays visible. A verified mismatch yields a suggestion. |
| D7 | Expose `status`, `today`, `next` and `standup` | D4 | `next` explains the first actionable item in `today`. A day with zero managed runs still produces a standup with evidence, limitations and explicit plans. |
| D9 | Package one skill and four read-only shortcuts | D7 | In ordinary Claude Code, Codex and Cursor sessions, use `start` to get a suggestion in place, apply it conversationally and snooze another reminder. Park in one tool and inspect the same checkout in another with `resume --repo . --json` without continuing a writer. The shortcuts invoke the same CLI views. |

## 2B. First PR

[Recipes](wade-v2-spec.md#5-recipes) · [Review stages](wade-v2-spec.md#three-review-stages) · [Approval](wade-v2-spec.md#who-can-approve) · [Writer handoff](wade-v2-spec.md#the-writer-hands-work-back) · [Recovery](wade-v2-spec.md#6-running-and-recovering-work) · [Publication](wade-v2-spec.md#9-closing-and-publication)

| ID | Deliverable | Needs | Acceptance example |
| --- | --- | --- | --- |
| F3 | Resolve task, base, complexity, plan and recipe | F2 | Start with the exact setup approved at init. Once the base has a config, use it or stop if invalid or unsupported. Show how the base and recipe were selected. An `easy` label wins over the body. Missing complexity uses `feature`. An explicit choice wins over project mapping and built-ins. Save trusted checks and methods. |
| F4 | Resolve each review stage independently | F3 | Exercise the three complexity defaults, an explicit `pr-only` choice and a project recipe. Change one reviewer or limit without changing the others. Reject invalid limits and attempts to skip a required stage. |
| F5 | Verify Crossby's structured result on the chosen tool | F2 | Accept valid JSON without prose. Report incompatible tools before launch. |
| F7 | Record progress and outcomes | F1, F2 | Link a run to its repository and PR number when a PR is created or reused. Keep the recipe, complexity, approvals, checks and confirmed writes. Separate each stage's results and rounds. Preserve the PR's review spend, limit and named recipients across runs. Count attempts and focused verifications with available Crossby IDs. |
| F6 | Preview the action and collect approval | F2, F7 | Distinguish running a review, requesting one and posting its findings. Accept an action-specific human decision. Reject piped answers and blanket shell permissions. Relay the terminal command for approval. Keep the verified status exception in D10. |
| F8 | Recheck the task before publishing | F3, F6 | Check the task is open and the approved scope, target and closure intent still match. For a non-default GitHub target, use a plain task reference and preview any explicit closure. Pause on a changed requirement. |
| R1 | Coordinate writers and reserve the PR head | F4, F5, F6 | Two tasks can target `wade-v2` concurrently. A second launch for the same head shows the existing session. One controller owns delivery. An interruption leaves resumable progress. |
| R2 | Prepare or reuse an isolated worktree | R1 | Branch from the verified remote base. A missing base never redirects to `main`. Keep unrelated edits intact. Run approved setup once. Explain setup failures before assigning work. |
| R3 | Accept completion and return the result to the writer | R2 | Time out a skill call during review, retrieve the same result and answer a pending decision via `wade resume 42`. No second writer, duplicate review or extra repair. Closing the tool early leaves a checkpoint. |
| R4 | Sync the base and refresh trusted checks | R2 | After another task merges, sync against the updated integration branch. Reuse a completed sync while its inputs match. Report conflicts that require judgment. |
| R5 | Run configured checks on the current candidate | R4 | A dependency bump reruns checks. Test exclusions, disabled Ruff rules or relaxed mypy settings in the same file need a decision when relevant. Unrelated packaging metadata alone triggers no prompt. |
| R6 | Assess documentation and applicable knowledge | R5 | A README change receives a fresh assessment. Combine it with implementation review when supported. Otherwise assess docs separately, including on `pr-only`. Pending knowledge suggestions stay optional. |
| R7 | Review the implementation before push | R3, R5 | A quick fix gets one independent round and at most one focused verification. Broader edits require a full round. Stop on a clean result. A persistent dispute allows an explicitly requested draft only. |
| R8 | Prepare the PR summary | R6, R7 | Use verified changes, risks and actual checks. The developer fills out no form. |
| R9 | Publish after applicable internal reviews | R8, F8 | Confirm scope, base and destination. A scheduled PR review cannot satisfy a required implementation review. Verify the pushed head and readiness. Retries find an existing push. |
| R10 | Deliver a fix from `wade implement 42` | F4, R9 | An easy task skips planning. One approval covers a repair, internal verification and delivery. No automatic PR request, planner or personal registration is needed. |
| D6 | Resume by task ID or [PR number](wade-v2-spec.md#resume-by-pr-number) | D5, R3 | For task 42 with draft PR #107, `wade resume 42` and `wade resume --pr 107` reach the same writer. Preserve the base, recipe and round counts across a relabel. Offer once to include a manual edit and recheck it. Declining keeps the checkout parked and the edit intact. |

**Test on a shared branch.** Merge another PR into the base after a quick fix spends its one internal review round. Sync, rerun checks and ask before extending the review limit. Declining preserves the work for later (R4, R7).

**Add work to an open PR.** After the run finishes, use `wade resume --pr 107` on a PR with no review comments. Verify that lookup alone starts no writer. With fresh approval, add a test to the same PR and keep its base and remaining PR review allowance (D6, R10).

## 3. Combined workflow

[Task status](wade-v2-spec.md#keeping-task-status-current) · [Approval](wade-v2-spec.md#two-approval-modes)

| ID | Deliverable | Needs | Acceptance example |
| --- | --- | --- | --- |
| D10 | Apply an approved status change or task closure | D4, F6 | Verify a ClickUp move to the mapped review status. On GitHub, close a fully delivered task with approval after a verified merge into its selected base. Check the result. Repeating the request makes no second write. A standalone action needs no writer. Verify a personal PR after checkout changes. Keep other approvals separate. |

**Test together.** Request a fix in the skill and use the host handoff or terminal fallback (D9, R10). Park and resume (D6). Include run records in the daily view (F7, D4) and show the same PR once in `today` and `standup`. Compare approving a ClickUp move from `today` with selecting it under **Edit** at launch (D10). Skip redundant writes for an issue GitHub already closed.

## 4. Planning and feedback

[Planning](wade-v2-spec.md#from-idea-to-tasks) · [Internal reviews](wade-v2-spec.md#internal-reviews) · [Published PR review](wade-v2-spec.md#review-on-the-published-pr) · [Feedback](wade-v2-spec.md#feedback-on-a-published-pr)

| ID | Deliverable | Needs | Acceptance example |
| --- | --- | --- | --- |
| P3 | Respond to feedback on the existing PR | R10, D3, D6 | Challenge findings from live threads. Park a correction and resume it by PR number without starting another feedback run. Check and review corrections, then push before resolving authorized threads. Keep a ready PR ready and disputes open. Preserve the remaining PR review allowance for P4. |
| P1 | Generate, validate and review a plan | R3, R7 | Use Crossby and the same explicit handoff for `wade plan` and planning inside `wade implement`. Reject invalid targets and dependency cycles. Revise a blocked plan without spending a code review round. Continue on the original task. An accepted brief skips planning during implementation. |
| P2 | Publish tasks, dependencies and optional drafts | P1, R9 | Split a feature into an easy task and a complex one. Keep the parent open with its own target. Preserve the children's base with or without drafts, plus each task's estimate and recipe. Retry without duplicates. A planning draft receives no PR review request. |
| P4 | Coordinate published PR reviews, merge and cleanup | R9, D3, D10 | Avoid duplicate bot triggers. After feedback, request another review only within the PR's remaining limit and permissions. A missing reply stays visible. Check required reviews on the current head and host rules before a separately approved merge. Pass verified delivery to D10. Preserve dirty work and checkpoints. |

**Compare two small changes.** Follow the default `quick-fix` path in R10. Then choose [`pr-only`](wade-v2-spec.md#when-a-pr-is-the-first-code-review). Confirm the reviewer before publication, run tests and assess docs, and verify that neither internal review ran. The PR can be ready while its required review is pending. A review of an older head cannot clear a new push.

**Exercise a [shared base](wade-v2-spec.md#target-a-shared-branch) in a target project.** Set `project.base_branch` to `feature/checkout`. Open two task PRs with ordinary `wade implement` commands and send an unrelated fix to `--base main`. Change the default and confirm resume and feedback still target the original PRs. Merge one task through WADE and one in the browser. Confirm the standup names the actual destination. Close only the approved child issues, preserve both long-lived branches during cleanup and keep the parent open until the final reviewed PR reaches `main`.

## 5. Integrations and continuity

[Requirements](wade-v2-spec.md#establish-the-scope) · [Review integrations](wade-v2-spec.md#using-comitia-and-magoo) · [Specialists](wade-v2-spec.md#specialists-and-alternatives) · [Adoption](wade-v2-spec.md#link-or-adopt-existing-work) · [DALE import](wade-v2-spec.md#bring-useful-history-forward)

| ID | Deliverable | Needs | Acceptance example |
| --- | --- | --- | --- |
| E1 | Read referenced requirements | F8 | An updated document shows what changed. Missing material stays visible. |
| E2 | Use Comitia for internal plan review | P1, F7 | Review the selected bundle, respect native approval and carry forward disagreements. A partial result cannot pass. Reusing an accepted plan skips the call. |
| E3 | Use Magoo on a branch or a published PR | P3, P4 | Verify the approved target, profile, completed method and findings. A branch report cannot stand in for PR review. A full follow-up with `--prior` spends a new round. Handle report findings without posting them. |
| E4 | Offer scope checks, follow-ups and reminders | E1, D10 | A standalone comparison proposes work in the right list. Snoozing leaves the task unchanged. |
| E5 | Adopt work started outside WADE | D4, D6, R10, P2 | Keep the original checkout intact. Linked work goes through the usual checks. |
| E6 | Hand off a specific job to a specialist writer | R7 | Assign a docs repair, preserve the original findings and return the completed work to the same run for verification. |
| E7 | Run a design discussion on request | E1, E2 | Compare actual options without making an interview mandatory. |
| E8 | Separate test and implementation writers | E6 | Show the intended failing test before implementation. Identify a broken harness and verify the combined result. |
| E9 | Import selected DALE history, preferences and checkpoints once | D4, D5 | A repeated import creates no duplicates or new authority. |

**Demonstration.** Run the [migration recipe](wade-v2-spec.md#edit-a-project-recipe). Comitia critiques a new plan. After implementation, Codex reviews the branch through WADE. Only after publication does Magoo review the PR. Verify that each tool saw the intended material and that stopping and resuming never duplicates a review.

## 6. Time and outcomes

[Time planning](wade-v2-spec.md#priorities-time-and-reporting) · [Comparisons](wade-v2-spec.md#10-outcomes-and-usage)

| ID | Deliverable | Needs | Acceptance example |
| --- | --- | --- | --- |
| T1 | Extend `next` with time filters and quota context | D7 | Blocked work stays blocked. Unknown capacity stays unknown. |
| T2 | Read availability with permission | D7 | Return usable focus blocks without exposing event titles. |
| T3 | Prepare day and week plans | T1, T2 | Show overcommitment. A suggestion never becomes a standup commitment by itself. |
| D8 | Join attempts and usage across runs | F7 | Count each attempt once, including retries. Preserve unknown cost separately from zero. |
| T4 | Reconcile downstream outcomes | D8, P4 | Track delivery and later changes, including attempts without a PR. |
| T5 | Compare recipes, model pairings and reviewers | T4 | Compare reviewers within the same stage. Group similar work by starting complexity and plan availability. Show costs, intervention, rework, sample sizes and missing data. Include unsuccessful runs. |

## 7. Cockpit and experiments

[Local cockpit](wade-v2-spec.md#11-the-local-cockpit) · [Alternatives](wade-v2-spec.md#specialists-and-alternatives) · [Paused questions](wade-v2-spec.md#resume-in-a-predictable-order)

All five capabilities ship with v2. Each must work when explicitly used. An ordinary fix needs none of them.

| ID | Deliverable | Needs | Acceptance example |
| --- | --- | --- | --- |
| U1 | Show daily work in `wade ui` | D7 | Match the CLI across repositories, including one with only manual activity. Show the standup, source, freshness and gaps. |
| U2 | Act from the cockpit | U1, R10, D6, D10 | Link work, resume the same session from its task or PR and approve a status move. Use the same approval as the CLI. Closing the browser leaves the work intact. |
| U3 | Reconnect a live terminal | U2 | Start a writer from the CLI, attach from the cockpit and reload the page without launching another writer. Offer the checkpoint when the session ends. Include the public Crossby integration needed for attachment. |
| U4 | Compare parallel alternatives | E6, R10 | Use isolated branches. Select one result, verify it and publish only that result. Preserve the other work until cleanup is approved. |
| U5 | Answer a paused question remotely | D6, F6, P3 | Exercise a linked GitHub issue with an approved question and a named responder. A stale or unrelated reply cannot resume work or grant permissions. |

## 8. Release together

[One release](wade-v2-spec.md#one-release)

| ID | Deliverable | Needs | Acceptance example |
| --- | --- | --- | --- |
| P5 | Verify the full product and retire old orchestration | P2, D9, E3, E4, E5, E7, E8, E9, T3, T5, U3, U4, U5 | Demonstrate every milestone from a fresh setup. Verify all three hosts, all task providers, reporting formats and the workflows below. Ship once. |

- **A day outside WADE.** Edit in Codex, link a task and park. Resume in Claude Code, edit from a shell and mark the PR ready in the browser. Confirm the evidence and one status suggestion in Cursor, `today`, the cockpit and the standup without a managed run.
- **A day with recipes.** Contrast `quick-fix` with `pr-only`, then run all three reviews on a complex change. Check approvals, individual round counts and costs against the preview. Accept a scope change without resetting allowances. Confirm the same PR through feedback and merge.
- **The complete cockpit.** Inspect review reports, calendar availability, quota and outcomes alongside the daily evidence. Exercise terminal reconnection, remote questions and parallel selection. Repeat a routine task with the optional integrations disconnected.

## Sources and verification

| Area | Starting point for issue authors |
| --- | --- |
| WADE | [Reviews and bot triggers](../guide.md#reviews--bot-triggers), [architecture](architecture.md), [workflow ownership](workflows-and-skills.md), [project methods](skills-system.md), [knowledge](knowledge.md), [testing](testing.md). These describe current behavior and reusable contracts. |
| Crossby | [Read-only requests and restrictions](https://github.com/ivanviragine/crossby/blob/main/docs/python-api.md), [managed output](https://github.com/ivanviragine/crossby/blob/main/docs/headless.md), [handoffs](https://github.com/ivanviragine/crossby/blob/main/docs/handoff.md), [browser terminal](https://github.com/ivanviragine/crossby/blob/main/docs/ui.md), [usage](https://github.com/ivanviragine/crossby/blob/main/docs/usage-history.md) |
| In-tool behavior | DALE's [host matrix](https://github.com/ivanviragine/dale/blob/master/docs/WORKFLOWS.md#host-support-matrix), [skill aliases](https://github.com/ivanviragine/dale/tree/master/skills) and [PR lifecycle](https://github.com/ivanviragine/dale/blob/master/docs/WORKFLOWS.md#status-changes-that-follow-a-pull-request). Crossby's [hook events](https://github.com/ivanviragine/crossby/blob/main/docs/hooks.md) and [configuration support](https://github.com/ivanviragine/crossby/blob/main/docs/sync.md). |
| Comitia | [Preview, run and report](https://github.com/ivanviragine/comitia/blob/main/src/comitia/cli.py), [approval rules](https://github.com/ivanviragine/comitia#approval) |
| Magoo | [Branch identity](https://github.com/ivanviragine/magoo-pr/blob/main/src/magoo/targets/branch.py), [PR identity](https://github.com/ivanviragine/magoo-pr/blob/main/src/magoo/targets/pr.py), [artifacts and exit codes](https://github.com/ivanviragine/magoo-pr/blob/main/docs/artifacts-and-exit-codes.md), [comment delivery](https://github.com/ivanviragine/magoo-pr/blob/main/docs/comment-delivery.md) |
| DALE | [Activity and continuity](https://github.com/ivanviragine/dale/blob/master/docs/WORKFLOWS.md), [settings](https://github.com/ivanviragine/dale/blob/master/docs/CONFIGURATION.md), [requirements](https://github.com/ivanviragine/dale/blob/master/references/prds.md), [behavior tests](https://github.com/ivanviragine/dale/tree/master/test) and [standup goldens](https://github.com/ivanviragine/dale/tree/master/test/fixtures/standup) |

Mirror DALE's collector inputs as well as rendered outputs. Replay representative Claude Code edits, Codex patches and Cursor file events through Crossby. Verify skill discovery, event coverage and in-tool messages separately. Include multi-checkout tasks, exclusions, disabled hooks, partial sources and calendar gaps. Use disposable Git repositories and deterministic provider fixtures for ownership, crash and promotion cases. Run real-tool checks separately with explicit authorization. As behavior ships, update the CLI reference, developer guidance, packaged methods and release notes together.
