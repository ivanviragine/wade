# WADE v2 implementation decisions

Use the [specification](wade-v2-spec.md) for product behavior and the [delivery map](wade-v2-delivery.md) for dependencies. Record choices here when the implementation needs a trade-off the spec leaves open.

## Integration and release

Run independent integration cases in parallel with a limit of eight workers.
Each worker prepares a starting commit and, for delivery scenarios, a
project with a bare remote. Each test gets private copies of the refs,
objects and working files. The simulated host reads both branch tips from
its own bare repository on each query. This keeps real pushes and
concurrent changes visible. Keep focused runs serial for debugging and leave
browser and live tests on their dedicated paths.

Use one fresh Git read for each origin identity and its exact fingerprint.
Use one inspected checkout for the clean HEAD and fingerprint within a
verification step. Repeat inspection at each approval, write and publication
boundary. Keep the linked worktree ownership check and separate effective
fetch and push URL checks.

The v2 task branches started from `wade-v2`. We grouped delivery IDs when
one user workflow exercised them together. This let us test smaller PRs
against the shared branch while keeping the published CLI available.

Use a separate checkout with its own locked environment. This lets us test an unfinished CLI without changing the developer's installed command, hooks or project configuration.

Check that the reviewed head includes the latest target tip and all checks
pass before merging. After a base change, sync the task branch and rerun
checks. CI and title checks run for PRs to any branch. A merge to `main`
prepares the release. Use manual CI for an extra run.

The 2.5.0 release repeated the same integration tests on code and release
PRs, both pushes and the tag. Keep full coverage on code PRs. A release
PR may reuse the base's tests for a verified version change, and publication
may reuse the release PR's checks for its exact tree. Use the synthetic
merge SHA recorded by the workflow because the PR head alone omits the
base that was tested. Missing or inconsistent proof runs the full checks.
Artifact builds, clean installs and public hash verification always run.

**P5 — Retire the integration settings.** Removing this project's
temporary `project.base_branch` lets new tasks follow `main`. Existing
PRs retain their target. The breaking squash commit for
[PR #681](https://github.com/ivanviragine/wade/pull/681) prompted
[Release Please](releases.md) to propose 2.0.0. Shipping requires
separate approval of the release PR.

## Crossby capability check for F5, F6, R1–R3 and U3

Tested with Crossby 0.87.1. Use capability checks on the actual request. A host can support interactive writing and activity hooks without being able to produce a structured review.

| Adapter | Read-only schema preflight | Managed session with a scoped command list | Hook observation |
| --- | --- | --- | --- |
| Claude Code | Accepted | Accepted | A successful post-edit event provides the path. |
| Codex | Accepted with JSONL | Rejected | A multi-file patch has no single normalized path. |
| Cursor | Rejected | Rejected | The workspace root may be separate from the edit path. |

These are local preflights and replayed hook events. They establish which requests can start. F5 still has to validate the returned assessment. Where the host cannot preauthorize specific commands, keep its ordinary prompts. Never expand the allowlist for convenience. Agent detection worked for the installed host and marker fixtures. None of these checks establishes that a human approved a specific request. Use the [terminal handoff](wade-v2-spec.md#who-can-approve) in that case.

**Own the terminal from launch.** In a disposable experiment, a CLI process used Crossby's internal UI session manager to launch an echo program on a pseudo-terminal. Two independent clients waited for stream readiness, sent different inputs and received replies from the same process after disconnecting and reconnecting. The process exited when its owner shut down.

An ordinary inherited terminal has no such attachment handle. Crossby needs to expose a supported session handle for scoped attachment, input, resizing and disconnect before U3. Keep terminal transport in Crossby. WADE owns the mapping from the approved run to the live session and offers the checkpoint if that session ends.

## F1 and D5 · Local handoffs

Group linked worktrees by the physical Git common directory. Key a handoff by checkout path and branch, or by commit for detached work. This keeps a second clone separate and lets two worktrees park at the same time without rewriting a shared list. Save one private JSON file per handoff using WADE's existing atomic file helpers.

Store the exact task ID with its provider and scope. Use the GitHub host and repository, ClickUp workspace or absolute Markdown file as the scope. A PR has a separate repository and number. Only a verified link can select a checkpoint by task or PR. A branch name is insufficient.

Standalone resume reads the live checkout alongside the saved facts and leaves both intact. A handoff can be read again in another tool. Since paths and Git status cannot prove that file contents stayed the same, managed recovery must check the actual candidate again.

Keep the note across repeated parks. Carry a previous check result forward only for the same clean checkout and commit. Two different edits to one file can produce identical Git status output.

Keep a handoff useful in a large checkout. If a generated directory would push the record over the existing state file limit, retain the note, a sample of paths and an explicit omitted count. Resume can read the current list from Git.

The cockpit's **Continue** and **Copy command** use the same native resume
command in the verified checkout. Keep the tool's existing permissions when
reopening a conversation. Codex can reject a new writable directory on resume,
including Git metadata outside a linked worktree.

## F2–F4 · Project setup and delivery preview

**Read complexity from the task itself.** A pasted example marked easy could skip planning and reduce review on a complex task. All three trackers and recipe selection share the same CommonMark field reader. Read the paragraph directly under a top-level `## Complexity` heading, ignoring hidden template comments. Use its first whole word so the author can explain the estimate. Keep the existing precedence for labels and explicit recipe choices.

**One setup, two ways to review it.** Interactive `wade init` shows the actual YAML for approval. A script can prepare a draft with `--yes`. Rerunning setup preserves an existing valid file, including comments. Edit it directly when the defaults need changing. This gives teams a way to review settings before they become effective without another wizard or a migration path.

**Keep the destination even if the draft changes.** Store the approved branch preference, a digest of the exact bytes and a fingerprint of the origin in the common Git directory. When a local edit invalidates the digest, WADE can still look for the team's file on the intended branch. Only an exact match can supply local rules. Retire this approval when a configuration reaches the target, including an unsupported version. An explicit override or accepted plan can target a different branch. Never follow a second branch preference from the destination.

**Separate planning from review depth.** Pick the recipe by explicit choice, complexity mapping or built-in default. Unknown complexity selects `feature` even if a team remaps medium tasks. A new name inherits the feature defaults, with project defaults and then the named definition applied to each stage. Changing runners clears the old runner's tool, profile and recipients. A round limit can be changed independently. Default to two repair attempts shared by checks and implementation findings. This lets a small fix survive a test repair and a review repair without adding full review rounds.

An overriding base uses its own committed rules. It cannot consume the initial approval of the shared branch, even when the override points to an old config. A project that explicitly requires plan review must supply a current accepted plan or start a planning recipe. A brief alone cannot meet that requirement.

**Preview first.** `wade implement TASK --preview` reads live task and Git information and returns the choices a controller will use. It never grants permission or spends a review round. The accepted-plan input is separate from issue text to prevent a copied heading from redirecting a task or bypassing planning. P1 supplies accepted plans. R2 materializes the selected methods from the pinned source before writing starts.

## D1 and D2 · Personal activity

Install one shared set of observation hooks per supported host. The registry ties an alias to the primary checkout and physical Git directory. Check the nearest checkout of each edited path, including the Git backlink for a linked worktree. This catches a patch spanning two repositories while leaving a second clone and nested repositories alone. Reading the Git marker and HEAD avoids launching Git on every edit.

For a submodule or a separate Git directory, Git may list the metadata directory as its first worktree. Register the actual primary checkout and verify its Git directory. Without a linked worktree's backlink, accept only that registered pair. This keeps a submodule independent and prevents a copied Git pointer from inheriting coverage. Standalone handoffs also resolve the project filters when saving and reading. A linked worktree of a bare repository has no primary checkout, so use its own filters.

Use Crossby for host capabilities, normalized input and context output. WADE owns the personal entries because Crossby's project sync also enables a Codex feature flag, and Cursor exposes native after-edit and after-command events outside the generic event mapping. Honor disabled hooks. Pin the interpreter that performed setup and run it in isolated mode so a different PATH or a checkout-local Python module cannot redirect the callback. Remove only unchanged entries.

Save the installed matcher with the command so a change to Crossby's tool list cannot orphan an old entry. A manual registration leaves other hosts alone. At session start look up just the checkout's own checkpoint. Match confirmed PR results for straightforward commands and let provider refresh cover compound shell scripts. Inferring success from a script's final exit code could misattribute a failed command.

Use pathspec for Git-style exclusion globs. Python's filename matcher misses root files for rules such as `**/secret.env`. Accept only exclusions so a project cannot re-include a path the developer excluded. Combine personal filters and the primary checkout's rules on every read and write. An excluded branch disappears from checkpoint selection without hiding other branches.

Keep the commit ID and time even for a very large commit. Show a partial path sample in the preview and import when the full record would exceed the private file limit. Keep one private file per observation under its repository and UTC day. A short lock per day deduplicates concurrent callbacks. Atomic replacement keeps partially written records out of the daily view. Hash the host call identity into the filename. If no ID is available, coalesce identical path sets within that session and day. Commit evidence uses the original time and SHA across worktrees. A stop checks recent attributable commits. Explicit sync looks back seven days by default. These facts support a daily summary, never a claim about hours spent or a delivery approval.

## D3, D4 and D7 · Daily views

**Keep personal connections local.** A registration can override the project tracker for daily reads. A GitHub origin still supplies PRs when the team's tasks live elsewhere. Check the native ClickUp ID first. On a missing or invalid native ID, [look up a custom ID in the selected workspace](https://developer.clickup.com/reference/gettask) and check the response. Keep the native key for grouping, with the verified custom ID for display and lookup. The environment variable name is the only credential reference.

Treat [authorization errors](https://developer.clickup.com/docs/common_errors) as failures to establish access. A failed authorization alone gives no evidence that the developer meant to use a custom ID.

**Start with local evidence.** Give network requests the time remaining from a shared ten-second budget. A recent window of 25 GitHub PRs and open issues, one ClickUp page and lookups for missing linked tasks keep the daily commands interactive. Label partial windows and cache times. Keep an offline copy per checkout group, origin, connection and exclusion policy. A change of origin or filters cannot reuse the previous feed. Withhold linked activity if current filters leave eligibility uncertain.

**Link work without taking it over.** Store the task association separately from the checkpoint so a developer can link after parking and undo that link offline. Only a unique repository, branch and commit match on refresh can attach a browser PR to a checkpoint. A conflicting issue link or ambiguous PR keeps the evidence separate. Reuse the same observations for all four commands. Status suggestions need current evidence and a known mapping.

After discovery, a verified PR stays attached to its branch when the developer adds a local commit. Report the difference and withhold a status suggestion until the heads agree. Check saved associations on inactive branches before showing provider results under task or list exclusions. Otherwise switching away from a private branch could reveal its PR.

Replace a personal PR link only after observing the previous PR closed or merged and finding a unique active replacement at the checkout's branch and commit. Absence from a limited page cannot establish closure. A fresh link records the branch's starting commit so earlier unpushed work does not get credit under the new task.

Keep the time a link was established separate from the last tracker read. An earlier hook edit can support the day's history and cannot move the new task to In Progress. A live working diff belongs to the current checkout and appears once, even when a hook saw the same paths before linking.

Keep personal links separate from the handoff's own task and PR. A personal link can supply a missing value. Repeated parking must neither copy a temporary association into the permanent checkpoint nor erase an explicit task. Retain one replaceable cache per provider and checkout group. Discard that cache on a scope change without removing the developer's activity history.

When two registrations refer to the same verified task, show it once and identify each checkout's project. Require fresh, compatible tracker observations across that work before suggesting a move. A missing prerequisite is a reason to check the dependency. Only an observed open prerequisite or explicit block holds the work back.

Divide the time remaining after local reads among the remaining projects and sources. Share a successful GitHub page across clones of the same repository for that invocation. Apply each registration's additional lookups and privacy rules independently before saving or displaying anything.

Use historical branch links for privacy checks without issuing a request for every task the developer has ever linked. Look up a missing linked task individually when the collection includes its checkout, checkpoint or activity. Keep excluded or unverifiable work out of the view.

**Count what happened once.** A checkout can contain a day's worth of already merged changes. Attribute local commits using membership in the observed PRs and leave ambiguous history separate. A review needs a submission, the correct viewer and the local reporting date. Group the commit and PR evidence on one line, keep all the links in JSON and use the PR link in the copyable report. A parked note records context. Only an explicit plan belongs in the standup's plans.

## D9 · In-tool commands

Use one personal skill across ordinary and managed worktrees. Each shortcut supplies an initial intent and refers back to the same instructions. Render the registering interpreter with `-I -m wade` so a different shell PATH or a checkout's Python module cannot redirect the request. The three hosts hand new permissions to a developer terminal, with exceptions for [verified status moves](#d10--delivery-and-task-status) and [creating a task](#ask-wade).

**Inspect before continuing.** Use `resume --repo . --json` for “here”. Without the path a sibling worktree’s managed run can take priority. Without JSON a managed run can continue. Report the recorded process liveness and preserve any warnings when reading a handoff. A damaged note still permits inspection of the run.

**Keep the parked step in context.** A developer can update it after the controller exits, or WADE can supply a default. Show when and where it was saved, separately from the current run’s action. Mark automatic suggestions so another `park` can refresh them while preserving explicit notes. Store the run ID only on managed checkpoints so another delivery on the branch cannot inherit the note. Leave unverified handoffs unattached. Use the same v2 build across tools because earlier builds can reject the additional fields.

Keep the three personal locations independent of hook settings. Use the [Claude Code profile](https://code.claude.com/docs/en/skills), the [Codex user directory](https://learn.chatgpt.com/docs/build-skills) under `~/.agents/skills` and the [Cursor profile](skills-system.md#personal-commands) under `~/.cursor/skills`. Hyphenated directory names work on all three. Claude Code's command inventory and Codex's skill list accept `wade:today` in frontmatter. Cursor's discovery reports `wade-today`. Check these inventories in disposable profiles without submitting a model prompt.

Keep a digest for each installed file. A repeated registration can update an unchanged copy. A name collision keeps the user's file. If the main skill is replaced, withdraw WADE's remaining unchanged shortcuts in that folder so they cannot invoke someone else's skill. Turning off activity leaves explicit commands alone. The last unregister removes only unchanged copies.

Show the host locations before registration and the actual shortcut names afterwards. A profile change retires the old location's unchanged files. A temporary read failure leaves existing shortcuts intact. For a linked folder, leave it alone and show the CLI fallback.

Resolve “here” with `--repo .` by shared Git directory. A linked worktree can live anywhere, so a tool cannot reliably infer the project from an alias or path prefix. An unregistered checkout gets setup guidance without opening other projects.


## F5–F8, R1–R3 and D6 · The delivery controller

Keep the interactive tool in a child process with normal Crossby permissions. The launching WADE process remains the controller. This lets the writer stay open through checks and a repair without needing a daemon, a transcript or a new conversation. Require the recorded parent, child, branch and checkout to agree before starting the tool.

Reserve the task, branch, checkout and known PR together under a short lock in the Git common directory. Hold no global lock during interactive work. A live owner can show progress or take an answer. An uncertain writer keeps the reservation. Different task branches can use the same integration base.

A writer submits one short request in the checkout. The controller stores the accepted submission, rotates its ticket and removes the transient file before doing work. The checkout can supply a dispute. Only the terminal confirmation path supplies an answer to a specific question. Check the candidate again when collecting that answer. Record the submitted content before waiting. If the controller stops before it collects the request, compare the actual checkout with that submission on recovery. Resume an unchanged request directly, skipping a replacement writer. Once the old writer is known to have stopped, close its unfinished attempt as cancelled. Save the reply and the content it covered separately from the state at parking. A repair edited before an early exit deserves another check. Retrying the original command unchanged retrieves its answer.

Read selected project methods from regular Git blobs on the chosen base. An edit in the primary checkout cannot change them during launch. Check setup command by command so recovery can skip successful steps and ask before repeating an interrupted one. Recheck scope and prerequisite status independently of the complexity label and downstream links.

Fingerprint the clean checkout before setup. Changes made during setup or while a review or confirmation is pending require a fresh decision. Only the controller step that actually verified a Git change can move the saved fingerprint. A declined request stays available to revisit from the terminal. Repeating a submission during a slow check waits briefly for the original result.

Use Crossby's structured read-only requests and keep the typed result, invocation ID, stage and available usage together. A response with only JSON is sufficient. Prose, denials, a different tool and missing fields cannot clear a gate. Keep PR review recipients and spend under the user's WADE directory keyed by the verified host, repository and PR. This one allowance follows the PR across local clones. Inspecting a PR before choosing its first review leaves the allowance unset. The checkout-specific progress stays under the Git common directory.

Tests can exercise the controller through a controlled callback. The CLI always uses the delivery service.

## R4–R10 and D6 · From submission to a ready PR

Use one closing path for the initial submission, a repair and a retry. Commit under the developer's normal Git hooks, preserving the old tip and index under `refs/wade/recovery` before staging. Save the fingerprint after verified staging. A refused commit can leave these files staged. A hook that changes them still needs a fresh decision. Integrate a new base by merge so published history stays intact. A conflict leaves the files in place. Require ancestry and a matching remote tip on push, including an absent tip for a new branch. The lease guards a race between checking and sending a fast-forward.

A check can serve code and docs when both use the same command. Key its successful result to the candidate, base, scope, command, environment digest and trusted settings. Compare verifier sections in Python project files separately from dependency metadata. Show changed tools or wrappers and bind the decision to the affected files and dependency inputs. An unrelated source repair reruns checks without repeating this question. Treat executable wrappers and check configuration separately from ordinary source paths passed to a test, such as `test -s retry.py`. Preserve diagnostics from both output streams. For package-run checks, compare script definitions and settings in `package.json` separately from version changes. Include delegated scripts and pre/post hooks because a seemingly unchanged check can call a changed script.

A new base requirement cannot be satisfied by an optional PR review in the approved recipe. A failed or timed-out call consumes its displayed allowance. An explicit cancellation stays in the usage record and leaves the same review or focused verification available on resume. Keep the previous successful assessment for a dispute across a failed attempt, and ask before spending another round beyond that allowance.

Provide the exact diff in a temporary folder through Crossby's read grants. A read-only reviewer can inspect deletions and changes even when it cannot run Git. Limit automatic documentation selection to the primary README, the docs directory and declared paths. A Markdown fixture or a prompt is ordinary project material unless declared.

Ask for task coverage, risks and a public summary with the implementation review, or separately when there is no internal review. Include advisory documentation feedback only when the recipe enables it. A focused correction stays within the cited paths and the same base and scope. A dispute can yield a draft with a visible explanation only after the reviewer sees the response and the developer agrees.

Save intent before a push, creation, summary change or promotion. Check actual Git and GitHub results on return. Save the observed PR before checking the base again. This distinguishes a ready PR that already exists from a candidate that still needs review after a concurrent merge. Verify an uncertain creation against the branch, target, head, requested text and draft state before claiming the PR. Only replace WADE's summary. A shared branch uses a reference so its merge can be handled separately from the final merge into the default branch. Record full coverage only on confirmed ready delivery. Include possible issue closures in the publication decision so the developer can choose whether to proceed.

Use `resume --pr 107 --work 'Add another case'` for a new request on a delivered PR. Looking up its status stays cheap. Launch a new approved run against the same clean checkout and PR, keeping the published review allowance. A parked writer keeps its own run, repair history and pending decisions.


## D10 · Delivery and task status

**One work item.** Join the latest run for a checkout and branch to the same project, task and PR as the daily view. Keep the run's PR identity fixed even when a branch is reused. Show its recipe, phase, base, last check and delivery time without copying the brief, prompts or reviewer output. A live tracker observation takes precedence over the launch snapshot. A personal link cannot rewrite a delivery.

**Separate the reminder from the action.** On refresh, compute the move from fresh evidence and the project's aliases. Preserve an explicit block. Store the mismatch as a digest scoped to the project and task. The hook needs only local information to remember a reminder. Declining hides that mismatch in later views. A new proposal, such as review after work in progress, can be shown again.

**Two ways to authorize the same write.** `task update --status` and `task close` work without a writer. The skill can use `--apply` for the exact move requested or accepted in chat. A chat reply can arrive after another push. The skill refreshes the offer and asks again if the task, head or base changed. `--pr` binds the PR number only. The CLI compares the task, link, checkout and PR it reads at command start with a second read under the write lock. It cannot compare against an earlier conversation. Other writes keep terminal approval. `implement --edit` can include a specific move at readiness or after merge. The launch approval records those choices. Spend each once in that run. A later manual correction or new delivery cannot silently spend them again. Save intent before sending and reread even after a timeout. A failed status move leaves publication intact.

**Delivery to the agreed branch.** Only the complete, verified PR for this task can support closure. Compare the current requirements and merge destination and verify the merge commit on the selected branch, including a squash merge. A shared branch may finish its own tasks while the final feature is still open. A read may suggest closing a task after a browser merge. Only an explicit action or the authorized merge path can write. P4 calls the merge path after verifying the host result. Keep an earlier delivery available when its PR reappears on the current page after worktree cleanup. Looking up every historical task would exhaust the daily refresh budget.

Keep WADE’s generated reference non-closing for open prerequisites and unfinished children. Show other closing keywords and linked issue IDs at publication and merge so the developer can decide in place.

Use [ClickUp's explicit subtask option](https://developer.clickup.com/reference/gettask) when checking delivery. A missing child list in the default response cannot establish completion. Use GitHub's [active blocker count](https://docs.github.com/en/graphql/reference/issues#issuedependenciessummary) on single issues, keeping completed prerequisites out of the block. If a dependency cannot be read, keep the task visible and withhold the move. Honor a blocked label on a single GitHub issue or Markdown task just as on a list page.

GitHub can separately report no native blockers while a body lists `Depends on` links. Parse the links without caching issue bodies. Check direct prerequisites for linked tasks within the refresh budget. Check them again on each side of approval, even if the task appears on the first page. An in-progress Markdown task can be closed on the same evidence as an open one. Only ClickUp offers intermediate moves.

If several projects share a task, direct the command to the checkout that can reproduce the evidence. Remember eligibility separately from the immutable run when a task moves to a private list. A refresh can look up the exact task even when it no longer appears on the configured list. Only a fresh, eligible observation restores the delivery and its current checkout. A timeout or an offline read leaves the exclusion in place. Each history read reuses that decision only for its duration.

Cursor can supply edit evidence through `afterFileEdit`, but Crossby emits context for Cursor on session start. Save a pending reminder for that event when the dirty work is still present.


## P3 · Feedback on a published PR

**One return path.** Reuse the published checkout and the normal controller. Start a fresh implementation allowance for the corrections. Preserve the existing published review budget. A parked correction is already a run, so show the matching `resume --pr` command. An unmanaged PR can be inspected before adoption.

**An explicit selection.** Keep the default action to one confirmation. Offer all live unresolved conversations and saved report findings for this head. Use `--edit` to narrow the selection and the threads WADE may resolve. The writer answers each selected item by number with evidence. A dispute stays local and leaves the conversation open. With only disputes and no edits, there is no reason to push or spend a code review round.

**Review what changed.** Supply the reviewer with both the delta from the reviewed commit and the full PR diff. Focus only when the base and scope still match and the corrections stay in the cited files. Keep the original publication state to avoid unnecessary review notifications. The developer can select another correction recipe for deeper internal review. A different limit or default offer in that recipe leaves the PR allowance intact. A different required reviewer needs a separate decision.

**A reply can cross a resolution.** GitHub resolves by thread ID. Verify the PR and complete conversation immediately before and after resolving. Record the pending action before sending it. Read back an uncertain mutation and retain any changed conversation for the next inspection, including a thread that now looks resolved. A failed resolution leaves the verified push intact.

**Keep the reviewed base separate from the latest base.** A local dispute can finish after someone edits the PR description. It cannot grant coverage of a changed task, or certify a base the PR never incorporated. Carry forward the revision used at the last verified implementation review. If another merge touched only files cited by the reviewer, the base change still demands a full review. Keep empty local commits for the developer to inspect.

If a teammate changes readiness during the correction, ask whether to continue in that state. Preserve their choice on GitHub. A draft shared over an internal disagreement belongs to the parked writer until its original review is settled. Starting another feedback run would bypass that review. Recheck actual readiness before offering that draft. Retain the writer's prior evidence across a park when the submitted files still match.

**A sync alone cannot fix a finding.** When the base has moved, use `git merge-tree --write-tree` to compare the candidate with the result of integrating just the base into the original PR. A reverted fix must leave the conversation open even if an unrelated merge survives. For conflicts, include the resolution in a full assessment. Keep the verified scope coverage of a passing draft correction separate from readiness. A later status action still has to verify the actual PR and commit on GitHub. A disputed draft never earns full coverage.


## P1 · Planning and reuse

**One planning path.** A local brief has no task ID yet. Give the plan its own ID and detached checkout. When implementation needs a plan, keep the delivery ID and worktree. This preserves the task and approved destination without another launch prompt or a placeholder issue. The planner never gets a publication action.

**Explicit handoff.** A closed terminal can mean cancellation. Only a submitted file, stdin or a successful Crossby collected plan counts as an answer. Keep the host's native output in its own ignored folder where the tool needs one. Leave any source changes untouched and stop. A submission from an interrupted session remains available on resume. Save the complete proposed bundle before starting review.

**Review as a bundle.** Reject missing or circular dependencies, invalid targets and ambiguous members before a review. Present the entire proposal and previous feedback. Permit one focused check when only cited members changed or the planner answered a dispute. An identical handoff retrieves the existing assessment. If another PR lands on the same base, fast-forward only a clean planning checkout under unchanged rules and use a full round. Never promote a failed assessment or spend an implementation round on a plan.

**Reuse a specific decision.** A reviewed single plan for an existing task is immediately available within this clone. Compare the origin, qualified task, requirements and base. A change of estimate alone affects the next recipe. An explicit new plan can replace the old one. A multi-task proposal remains separate from the parent. P2 assigns identities to its children.

**Keep destination and planning independent.** A developer can opt to use the brief as written, or revisit the plan, without asking to move the task off the team's shared branch. Keep the agreed target and show its source. An explicit `--base` takes precedence. Preserve the approved starting point when the branch advances and record the newer revision used for checks. A changed plan base consumes a new full round.

Read complexity, base and prerequisite filenames only from top-level Markdown sections. An example in a guide can include another plan. Validate the proposal before retiring the handoff so a failed lookup can be retried. An explicit revision replaces the pending answer only once saved. Declining another full round leaves that proposal ready to be reviewed without another planner session. A skipped review can make a proposal ready only when permitted. Keep its assessment status distinct. For a single plan the reviewer may cite a source file. There is only one member to check. For a bundle require a match between edited members and the reviewer's findings.

For an automatic lookup, compare the tracker in the primary checkout's committed settings or the exact setup approved at init. Use the requested branch for an explicit target. Check the resolved task again before reuse. A previous tracker can use the same issue number. A newly submitted revision waiting for review takes precedence over automatic reuse of an older answer. Display the saved continuation instead of launching a writer. This applies even when the terminal closed after submission and before collection.

Validate the checkout and task before replacing a saved proposal. Closing a planner without a new answer preserves the previous review blockers. Verify the planner's model and effort before creating a planning checkout. After acceptance, resuming a writer requires only the tools still needed.


## P2 · Publish a reviewed plan

**Check split destinations before proposing them.** Ask the planner to check each alternate branch’s settings, tracker and review requirements before spending a review round. Local plans can still describe work in progress on another branch. Publication checks every target against the actual tracker and current settings before it can write.

**Give publication its own decision.** Keep the default local. Show the actual tracker and each member's target, estimate, prerequisites and resulting recipe together. Editing an estimate changes a plan field and goes through the same review. For unattended runs, include a task limit, destination, base and optional draft permission in the original confirmation. If the proposal exceeds that scope, show it for a separate decision. A plain resume continues a preapproved planner. Explicit `--publish` chooses tasks only before the first write. Once publication starts, retries follow the saved decision so half a bundle cannot be silently redefined.

**Leave existing task descriptions alone.** One plan for an existing task reuses it. Keep the tracker's current estimate, using the plan as a fallback. For a split, keep the parent on its own target. GitHub's `createIssue` accepts a parent node. [ClickUp creation](https://developer.clickup.com/reference/createtask) takes a parent task ID in the same list. For Markdown, append the child with its parent in metadata. All three preserve the parent's brief and state. The parent can be delivered separately when its children are complete.

**Create prerequisites first.** Use prerequisite filenames in `## Depends On`. Check the whole proposal for conflicting tracker dependency lines before creating anything. The dependent's first write contains real task references. This avoids a second edit to every issue and leaves no broken filename links. Use body fields for GitHub so a new repo needs no label setup. Use tags and metadata for ClickUp and Markdown. Read the estimate again at implementation so a later relabel still takes effect.

**Reuse the same plan ID after interruptions.** Save the approved bundle outside the checkout. Record each request before sending it and verify the result in the intended tracker. If the response was lost, find the unique creation marker including closed tasks and subtasks. A missing result requires another decision. A conflicting result remains visible for inspection. A published bundle has permanent task identities. Replanning uses the resulting issue.

**Drafts cost no review rounds.** Share the existing empty-commit operation and push only to a missing branch. No local task branch is required yet. Record the commit before pushing. A lost PR response can be matched against its branch, head, base and plan. Allow teammates to add notes outside the managed plan and summary. Preserve those notes during promotion. Start implementation only on the recorded draft and use normal checks, review and publication to promote that PR. Until then, a PR lookup shows the implementation command. Fetch a missing commit by its verified branch so a single-branch clone can still implement the task later. Refresh the managed plan at delivery, removing it for an explicit brief-only run so obsolete instructions never appear current.


## P4 · Review requests and merge

**Give delivery its own finish line.** The writer receives the ready PR result immediately. Confirm the group in the launching terminal after the writer exits, unless the launch explicitly included the request. A failed or declined request leaves the pushed work intact. Optional quick-fix reviews wait for a choice. P3 reuses the same PR budget and asks about the corrected head only after a verified push.

**Spend once per group.** Record the intended recipients under the existing per-PR lock before each network operation. A second terminal can continue unsent requests without reposting a trigger with an uncertain outcome. Use [GitHub's additive request by login](https://docs.github.com/en/graphql/reference/pulls#requestreviewsbylogininput) so existing reviewers stay in place. A request already on the PR, a refresh and an automatic bot cost no WADE rounds. The project lists bots that run automatically because the repository can disable auto-review on just one target branch. Compare GitHub logins case-insensitively. If a teammate requests one person during approval, send only the remaining names from the approved group.

**Check reviewers precisely.** Use GitHub's exact collaborator login filter. The live schema exposes both `login` and `query`, and the exact query returned the expected account on this repository. A partial name search can return someone else first. Use `org/team-slug` for team requests. An unreadable team cannot grant approval or invalidate an otherwise usable daily refresh.

**Review the revision being merged.** For a required group, wait for a current approval from each named reviewer or a review explicitly on behalf of the named team. A bot's formal approval or an exact clean result from its own account can satisfy its part. Acknowledgements, reactions, skipped reviews and comments without a result cannot. On WADE PR #599, GitHub exposed a Codex summary with the full commit ID and a separate CodeRabbit skip message. Keep code-review state distinct from other checks. Use only verified results for the current head. The daily cache holds metadata and can explain outstanding reviewers.

**Confirm the merge separately.** Prefer a merge commit, then squash or rebase where the host permits it. Show the actual method and commits. Recheck the task, closure links, PR, target tip, mandatory review stages, host rules and checks after approval. A partial history cannot satisfy a required group. For optional reviews disclose that gap in the prompt. Use [GitHub's expected head](https://docs.github.com/en/graphql/reference/pulls#mergepullrequestinput). GitHub offers no corresponding expected base in that mutation. Recheck the target immediately before merging and verify the actual merge commit on that branch afterward. An uncertain result triggers a read, never another automatic attempt.

**Offer local cleanup separately.** Use the exact merged PR head and fresh base ancestry even for a squash. Confirm the checkout and local branch, then recheck the branch, worktree, checkpoints and recovery state. Unforced Git removal deletes ignored files too. Include ignored files and directories in the same confirmation and compare that list again. Respect branch deletion refusals. Preserve the PR, run history and remote branch.


## Using v2 on the integration branch

**Choose the base once.** During development the repository’s v3 settings targeted `wade-v2`. A fresh clone on that branch could plan, implement and respond to feedback while GitHub kept `main` as its default. Keep the existing Codex model choices by complexity, GitHub tracker and committed knowledge. Require Codex on the published PR for this project. The normal planning and implementation review depths still follow complexity. Keep automatic CodeRabbit feedback visible when available. Its skip messages on this branch provide no review result, so requiring it would block merges.

**Use the locked project environment.** Prepare each checkout with `uv sync --locked --all-extras`. The branch carries its own configuration. There is no need to copy credentials or overwrite checkout files. The former hook installer only reports that version hooks are retired.

**Keep the published installer usable with `sh`.** The documented pipe runs under the caller's `sh` regardless of the shebang. Finish downloading the uv installer before running it so a failed download stops the install. Check `wade --version` separately because printing its output can mask a failed launch. Verify the executable in `uv tool dir --bin` and warn when another copy comes first on `PATH`. A v2 development environment can otherwise hide a broken install of the published CLI.

**Allow a complete check.** WADE’s local test suite took 66 minutes before lint and type checks, exceeding the previous one-hour limit. Give this repository’s `./scripts/check-all.sh` 90 minutes (`checks.timeout_seconds: 5400`) to allow for slower runs. Other projects keep the 15-minute default. Setup and model timeouts are unchanged.

**Keep tests independent of the developer’s project.** The switch exposed commands that inherited the checkout’s version and a planning unit test that launched dependency analysis on example task IDs. Give the affected CLI tests an isolated project and mock that call directly. Non-live tests also use a temporary GitHub CLI configuration with token variables removed. A missing mock must never change real tracker state.


**Stop a timed-out check as a group.** A shell may launch a test suite and several helpers. Killing just the shell let a child write into the checkout after WADE accepted a retry. Start each setup or check in a separate process group. Stop the group on timeout or interruption and include the same bounded output tails on check timeouts as on other failures.

**Keep observations with their work.** Resolve the settings of the owning delivery or detached plan before consulting any local project file. Find that owner by checkout first. A branch switch or changed origin must pause the lookup because falling back to the edited file could redirect feedback. The approved snapshot supplies the provider and knowledge path even on the first run after init. Bind a worker’s feedback to the actual run, task and observed commit. Keep it pending in the shared queue. A project file, a writer session or a leftover v1 manifest cannot authorize a tracked write. Use the repository default for publication and the selected base for the comparison.


**Exercise checkout paths with spaces.** A full run in a temporary clone exposed a ClickUp test launcher that put an interpreter path in a shebang. On a path with spaces, the OS skipped it and found the installed CLI. Use a quoted shell invocation and set the dummy token only after installing the fixture transport. Keep tracker tokens out of ordinary test environments.


**Read the cached remote default first.** Cloning with `-b wade-v2` can leave only `origin/main` locally. Prefer the exact remote-tracking ref over a divergent local branch, then use the exact local branch if necessary. A tag or a merge into the integration branch is insufficient evidence of publication. Keep this read offline.


## E1 · Linked requirements

**Follow explicit references once.** A task or a planning brief can name a spec. A new task proposed in a bundle can name its own file on its selected base. The existing tracker brief remains authoritative for an existing task. Keep incidental links, examples and links inside referenced documents out of discovery. Read regular text blobs from the agreed Git revision and respect project and personal exclusions. This works offline without sending arbitrary URLs to an external service. Four files and 96 KiB bound prompt growth while fitting WADE’s own spec and delivery map together. An explicit Markdown heading selects just that section and its descendants, so unrelated edits elsewhere do not trigger a new review. Limit the source to 1 MiB and surface an ambiguous or missing heading. List gaps so the developer can supply a relevant excerpt.

**Keep a content version and enough text to compare.** The original document may have moved when a session resumes. Save its digest and content alongside the local brief. An unrelated commit keeps the same document version. A changed requirement needs a fresh decision and a revised plan if the work used one. Show the change before restarting a writer. Recheck the decision against the current inputs. Keep existing edits and charge prior reviews to the original allowance. A changed plan also invalidates checks and review of the earlier agreement.


**Respect the same exclusions on direct use.** Check both native IDs and aliases, plus the actual ClickUp list, before exposing a brief or sending it to a model. A missing list is inconclusive when the developer has list exclusions. Save comparison text locally. JSON previews report the reference and version or gap, including for nested tasks in a resumed plan.


**A reviewed change may update its own requirements.** After an integration merge compare the document on the reviewed head with the merge result and latest target. This allows a squash of a deliberate spec update and catches separate edits. An accepted scope change clears a cached repair on the old brief but preserves the rounds and attempts. Check the current exclusions of every participating base before showing saved tasks, including those created just before a publication was interrupted.

**Resolve changed checks at the terminal that resumes the run.** The operator can accept revised verification commands immediately or leave the checkout parked without paying for a writer. Check for newly mandatory review stages at the same point. Preserve the original launch settings and record the active base separately, as during closing.

**Bind the text the developer linked.** A branch link follows the selected base. A same-repository permalink fixes a commit in its history and continues to resolve after merge. Use CommonMark heading boundaries even inside managed sections. Store shared text once per version in the saved plan, verify it on read, and give the reviewer one copy with each referring task identified. Count unique document bytes across the bundle. This keeps a large shared spec from being repeated in every child.


## E4 · Scope checks and reminders

**One independent comparison.** Use the current branch's linked task or delivery and allow an exact task ID for ordinary work. Keep the agreed base and plan of a managed run. A branch can have new commits, staged changes and untracked files. Compare from the fork point through the index to the visible worktree. Bound the excerpt, make omissions explicit and check content beyond the excerpt for drift. Leave the Markdown tracker out of the diff so appending a task cannot invalidate an otherwise identical comparison.

**Separate review from creation.** Preflight one read-only Crossby request in an empty directory. Supply the filtered evidence directly. Retain a summary and proposals with input digests outside the checkout. Reuse a matching result to avoid another model call. No change to writer state or review budgets. A follow-up is independent because new work should not silently change the source task's closure rules. Use ClickUp's verified home list even when the project's default list differs. Never substitute a list after a failed lookup.

**Keep reminders local.** One day lets a developer defer a suggestion without configuring schedules. A change of status target or a new comparison can supply fresh evidence. Keep the full preview and terminal decision for creation, recheck the original destination and look for the exact marker after a lost response.

**Remember completed work across comparisons.** A verified follow-up belongs to the source task, destination, title and body. An edit to the code or the evidence can change a reminder without justifying a second copy of the same task. Record a pending attempt before writing. Allow readback after a changed or closed brief. If there is no match, require fresh confirmation against unchanged scope and look again before retrying. A dismissal applies to the evidence shown. Read the last saved report during another terminal's prompt and let competing actions return immediately.


## E2 and E7 · Comitia plan review and design discussion

**Let the developer bring the alternatives.** Repeat `--discuss` on an initial plan to compare real choices in the project’s `decision-debate` profile. A single decision after hearing the arguments keeps routine plans free of interviews. Save the choice and supply it to the planner and reviewer. Preserve the original task for matching across worktrees. The discussion has its own attempt and cannot approve a plan.

**Keep native approval visible.** Comitia 0.6.0 uses both terminal streams to decide whether it can ask for approval. Check the exact material digest, goal, profile, seats and prior run in the planning checkout. Run that plan ID with the terminal attached. Never answer Comitia’s prompt or change the host preset. The unique material path identifies our entry in `comitia runs --json` even if someone else finishes later. Read its report by number. Preserve the preview and completion reference so a failed read can be retried without launching the panel again.

**Require the complete panel.** A successful process exit can mean partial feedback. Check each participant’s response, the report writer, all earlier open findings, failures and current blockers. A report writer can be unused when the participants have no findings to combine. Keep positions on disputed questions and make the planner confront them. A partial report cannot pass, but the next panel must still account for its findings. A subsequent Comitia review runs the whole method against the earlier run and consumes a full round. Only load WADE's own review skill when WADE is the reviewer. Keep Comitia’s aggregate usage with its report. Recording it as a separate Crossby provider call would count the work twice.

**Check for a finished panel on restart.** A controller can stop while Comitia still owns the terminal. Look up the same material before starting another review. Wait for an active run and retry an interrupted report read. When the report stays inaccessible, offer to leave it unverified and use a new paid round within the agreed allowance. Missing usage remains unknown. A partial report that dropped a previous open finding cannot replace the earlier baseline.


## E3 · Magoo branch and PR reviews

**Show the cost before starting.** Use `magoo check branch` with both ends at the trusted base to resolve each selected profile once for launch. This starts no agents and grants no review credit. The developer can see recipients, resources and maximum sessions before there is code to inspect. Check the real target again when it exists. A changed method or recipient needs approval. Reuse the decision for the remaining branch rounds in that run. Keep PR authorization separate even if both use the same profile. Send the resulting plan ID back to Magoo with `--post never --json`. An unselected optional review has no setup dependency.

**Keep the two decisions separate.** A branch review uses the checked commit and exact base SHA, even when a local base branch is stale. Use the same independent public summary and task coverage as `pr-only` alongside Magoo. Include documentation advice only when enabled. Review a published PR only against its verified host, repository, number, base and head. An unrelated merge can advance the base while leaving the PR head unchanged. Keep that earlier review in history and charge a fresh round against the same allowance to verify the new pair. Save its attempt in the shared PR allowance so other controllers see it before any provider calls. Gate on the combined branch assessment. Publish only the independent summary and risks. A disputed draft discloses the disagreement without copying the local conversation. Use local PR findings in feedback. A local report cannot approve a PR on GitHub. Defer PR preflight when correcting a draft that will stay a draft.

**Verify the completed method.** Magoo 0.20 can exit with 2 for a P0 finding or a refused plan. Require the approved target and seats, successful method receipts, challenge and reconciliation, consistent findings and status. Keep the initial allowance even when the first delivery is a draft. Count a verified refusal as zero rounds and release any extension approved for that request. Record timeouts and failures without granting credit. Respect the native P0/P1 boundary plus an explicit Blocker severity, including a blocker hidden by display limits. Retain disagreements. A full follow-up verifies the specific earlier run in its original checkout, carries its open blockers and consumes another round. Keep usage with the external attempt to avoid counting the underlying Crossby calls twice.


## E5 · Adopting work started outside WADE

**Preserve the developer's checkout.** Preview the commits and final working files relative to the selected base using Git's own filters and a temporary index and object directory. The staged version can differ from the file on disk. Deliver the latter and leave both versions alone. Retain the approved commit and tree in the shared Git directory so a planning pause cannot change what gets copied. Check exclusions across the commits that would travel with the branch, including files removed before the final diff. Merge the commits into the isolated delivery checkout to preserve history, then apply the working delta. Existing checks, commit hooks, reviews and publication handle the result. Start the writer only when a repair is needed.

**Keep one PR.** An existing PR keeps its verified base, number and branch on origin. The separate local branch can have a different name. Adopting from the PR's branch includes local work. Selecting it from elsewhere uses only its published head. This keeps unrelated work out of the PR and makes `resume --pr` unambiguous.

**Ask separately about a new task.** A local link can select the task but carries no authority. With no task, suggest a title and a medium estimate without publishing the diff. Record the creation attempt before sending it and store the verified tracker ID. Only a lost response requires a marker search. A Markdown task is an explicit write to the primary tracker file. Keep that local change out of the code copied into the delivery.


## E9 · Optional DALE import

**Keep the move local and repeatable.** Read DALE v1 day files, handoffs and the standup format directly. No DALE installation or background synchronization is needed. Select local dates across UTC shards. Honor machine, checkout and WADE filters and recheck the preview after confirmation. Use the original observation ID for DALE events and Git's own SHA for independently verified commits so later Git recovery cannot count the same commit twice. DALE's Git sync deliberately leaves the branch unknown. Verify the commit against local branches and keep that uncertainty. If branch or task filters need the missing identity, skip it.

**Preserve context without guessing identity.** DALE can use different Markdown keys and normalize tracker IDs. Keep historical observations separate from current work on a reused branch. Require an available checkout on the recorded branch with the parked commit in its history. Leave existing checkpoints and WADE links alone. Carry only the next step and visible path summary into a local handoff. Use the normal verified `link` command to associate it. Neither credentials nor live sessions are needed to read the history. Reconnect calendar access separately.


## E6 and E8 · Specialist writers

**Keep one interactive writer.** Optional `test_writer` and `docs_writer` use the recipe's ordinary tool and complexity settings. A separate read-only Crossby call proposes exact replacements. The controller builds a temporary Git tree, checks every path and verifies the original text before applying the patch to the task checkout. This gives the specialist its own context, costs and evidence without a second interactive tool competing for the terminal or requiring the developer to switch sessions.

**Prove the regression on the starting code.** Run the trusted code checks before buying the test proposal. Let the author select one of those checks by number and predict a distinctive assertion message. Accept any positive failure status with the predicted assertion in the test output, including Cargo’s 101. A broken baseline, timeout, different error or passing test leaves the run parked. Keep the proposed files and retry the same check after a setup fix. A fresh proposal after the developer restores the starting tree needs a new decision. Keep the demonstrated Git tree and check for the original test edit at closing. For existing files, check that Git can reverse the test patch without applying it. For new files, look for the full original lines because reversing a creation would delete every added sibling test. Both checks preserve the demonstrated edit while allowing surrounding tests to evolve. Ordinary recipes can still change tests freely.

**Keep ordinary recovery usable.** Let a clean checkout pick up a repaired base before the test proposal. A continuing PR keeps its head and uses the usual verifier approval for existing changes. Recheck developer corrections confined to the unproved test files after the normal edit confirmation. Disregard traceback lines that quote the test source. An explicit change of checks on the base requires confirmation that the replacement covers the same regression. This keeps the test evidence without silently executing an obsolete command.

**Scope the assignment.** Recognize conventional test locations and allow additional project patterns. Allow both test and documentation writers to include explicitly identified supporting files alongside their primary edits. Reuse verifier detection to keep the test harness out of specialist edits. Existing work cannot demonstrate a failure before it was written, so adoption asks for a different recipe. PR comment feedback can be a dispute with no code edit. Keep that workflow free of initial test generation.

**Keep the finding and the cost.** Documentation advice never spends a repair round. An optional docs writer can propose changes. Preserve its diagnostic on failure and run the configured project checks after an edit. Implementation findings and task coverage still receive their own assessment. A baseline check and a predicted failure never count as a passing closing check.


## T1–T3 · Time and availability

**Start with the same priorities as today.** Use an explicit duration label across trackers or the native ClickUp estimate, rounded up to minutes. Complexity describes risk and review depth. It gives no reliable time estimate. A ready or merged PR may still need a review or tracker update. Keep it in the daily view without assigning the task's full development estimate to that action. Keep the unfiltered choice unchanged. Use Crossby's public capacity preview for a named tool and model only when requested, and show remaining capacity only for verified, current windows. Claude can report account percentages without establishing that the launch uses that pool. Show those observations separately. An unknown balance conveys no permission to switch tools.

**Ask for availability only.** Follow DALE's personal Google Desktop setup with one free/busy grant for the primary calendar. Use a local callback, per-request state and proof key. Keep the refresh credential in a separate owner-only file. Read working hours on demand in local time. No connection, an offline request or an incomplete calendar response leaves capacity unknown. An explicit `--minutes` budget remains useful in all three cases.

**Connect from the page with the same client.** A client that WADE ships would save the setup in Google Cloud, but Google verifies apps that read calendars for the public. Google's personal projects need no verification and no weekly approval, so the page guides the developer to one. It reads the chosen file in the browser and passes only the client's ID and secret to a personal job as private material. The job deletes that copy as soon as it reads it, asks once, and then shows the link to Google. The link leaves the record when the sign-in ends. A second sign-in cannot start meanwhile. An offline page can still disconnect.

**Prefer understandable schedules.** Starting with the highest priority, take the earliest continuous gap that fits. Skip elapsed time, combine overlapping meetings and round free time inward. A large task can remain unscheduled even when total free minutes exceed demand. Show the reason and let smaller tasks fit. Leave bookings, tracker changes and standup commitments to the developer.


## D8, T4 and T5 · Delivery outcomes

**Use existing receipts.** Build `wade stats` on demand in a single repository, across all its linked worktrees. Fold inline planning into the implementation that paid for it and count each distinct attempt once within a comparison. A retry receives a new ID. When copies disagree, use the most recent completed attempt for both the outcome and its cost. Keep documentation advice separate from incomplete task coverage. The former is informational and never counts as a repair request. Store the documentation check against the paths present at review time because later edits would change that answer. A failed follow-up keeps its own receipt and cannot replace an earlier assessment on a different target. An unclaimed interactive attempt with no completion is interrupted. Shared Crossby usage augments an exact match. Missing history leaves the local amount or an explicit gap. Comitia and Magoo publish session totals without all underlying attempt IDs. Keep each panel as one operation with its reported subtotal and participant labels. Inferring other charges by time or model would count unrelated work or double the panel's cost.

**Compare similar work.** Preserve the starting planning decision, including explicit plan files. Group implementation, feedback, continuation and standalone planning separately. Fingerprint the resolved recipe and method contents so edits under the same name stay visible. Use recorded approvals after launch as an intervention count. The elapsed median includes completed work with known endpoints. Rows measure whole runs, so a reviewer and a pairing can describe the same sample. Show coverage and sample size alongside the amounts. There is no quality score.

**Keep the PR history distinct from the run.** Read each distinct published PR once, subject to a refresh budget. Match repository and PR identity, then compare the delivered head and target branch with the observed ones. A local edit after a shared draft leaves its published target intact. A newer remote head is evidence of change but carries no causal claim. Count rework from revised local review targets and actual feedback pushes. Keep a request pending until the named reviewer responds on that head. Exclude the PR author’s own replies from comparisons because GitHub records these as reviews too. Preserve advisory and blocking observations separately from explicit disputes, confirmed thread resolutions and local responses. A dispute-only follow-up contributes time and attempts without a second publication. None of this changes the delivery or review record.

**Check visibility before joining the data.** Read each distinct target's rules once per report. Apply every participating branch to a split plan and use the verified parent delivery for its inline planner. Offline reads require the corresponding origin tracking refs. An online observation can reveal exclusions before the user fetches the branch. Save only a digest of those restrictions in private Git state and withhold mismatched offline results. Reporting never moves tracking refs or consumes a first-run setup approval.


## U1 · Local cockpit

**Share the day's evidence.** Refresh the same view as the CLI and derive the standup from that snapshot. Link each recommendation to the position of its work in that one collection. Two checkouts with the same title can require different actions. A position has no authority beyond rendering that snapshot. Across the two local projects, 24 of 28 rows had no active work or evidence. Keep those checkouts searchable and expandable below the active rows. Load repository history only when someone opens Usage or a managed run. That keeps historical PR queries out of the normal daily refresh. Show observation times and gaps alongside cached data. If a refresh fails entirely, discard the previous view because its scope can no longer be verified. Retry transient history failures when the developer reopens a report.

**Keep it local.** Start one loopback server on a random port. A fresh private link supplies a key to the tab, which removes the fragment and keeps the key for reloads. Only bundled assets are public. Require the local host, origin and key to read data. Use the registered projects within the selected scope and never accept a filesystem path from the browser. Keep tracker titles, handoff notes and file names as text. The page loads without external scripts, fonts, telemetry or a build toolchain.

**Preserve reloads without saving a readable bearer.** Encrypt the tab's copy with Web Crypto. IndexedDB can keep a non-extractable key for the origin while the encrypted copy lives only in the tab. This keeps ordinary reloads and duplicated tabs working without granting access to everyone who opens the visible address. If storage fails, the developer can reopen the terminal link. An unrecognized saved view follows the deleted-project path so a reload never silently broadens it.


## U2 · Acting from the cockpit

**Keep the target attached to the row.** The same issue number can appear in several repositories. Give each launch or change a fresh ID on refresh and retain the registration behind it on the server. A reassigned alias invalidates an old selection even when two projects share a tracker. For a new local link accept the task ID, verify the branch and refuse to replace a link that appeared in the meantime. After a tracker change, keep the parked notes available and hide the old link. Use the existing checkout, task and PR selectors for recovery. Check the saved checkpoint or run identity before continuing. That lets someone use the number they know without guessing which worktree belongs to it.

**Keep decisions in one terminal.** *Replaced by [U6](#u6--run-the-workflow-from-the-page).* Browsers can disappear during a prompt, a check or an entire writing session. Hand the selection to the foreground `wade ui` process, which runs the same preview, approval and delivery code as the CLI. The tab can read progress or close. Repeated clicks while the decision is pending share one result. Keep recent results separate so one tab can finish reading its reply after another tab starts work. When no operator terminal is available, display a command the developer can review separately. A new local link and reading a manual checkpoint require no new writer or tracker write.


## U3 · Rejoin the original writer

**One owner, two ways to type.** A controller launching an interactive writer can ask Crossby to mirror its terminal and serve that same child to a local browser. This works whether the developer started from the CLI or the cockpit. Crossby owns the pseudo-terminal, resizing, input, replay and shutdown. The cockpit embeds its single-session page. Closing the tab detaches a viewer. Ending the controller ends the session.

**Recheck the launch on every attachment.** Store the private ticket outside the checkout for the lifetime of the child. The tab remembers the project, run and a fingerprint. Use that fingerprint as the read-only attachment ID so refreshing Today in another tab leaves Reconnect working. An old tab cannot silently attach to a new writer on the same run. Verify the registration, checkout, process and live Crossby session before returning a private link. An exit can reach the browser before the controller records it. Give that same controller a brief chance to save its checkpoint locally before refreshing sources once.

**Use the published terminal API.** [Crossby 0.88.0](https://github.com/ivanviragine/crossby/releases/tag/v0.88.0) ships `open_terminal`, `terminal_url` and `pty_supported`. Require that release so a normal install can reconnect and a missing API fails the contract test. Use the inherited terminal for redirected streams or hosts without PTYs. Never retry a failed start that might already have created a writer. Test browser input with the shell left unattended. On macOS, waiting for that shell to drain its output can block checkpoint recovery.

**Collect an inherited writer’s exit after interruption.** The writer can be waiting in `wade submit` for the controller to release the run. Waiting inside terminal cleanup would hold up both processes. Keep the live writer’s claim and collect its exit in the background so a finished writer cannot leave the checkout looking busy. Crossby still owns shutdown for attached terminals.


## U4 · Compare implementations

**Two optional proposals.** Use `alternatives: [codex, claude]` in a recipe to opt in. Each tool inherits the model and effort for this task. Giving each the same brief, method and starting tree makes the result comparable. Ask one for a small change and the other to simplify the logic within scope. The two read-only calls overlap in separate Crossby processes. A single controller validates each response and saves a local snapshot on its own branch. Give a test-first pair the same snapshot of the demonstrated failing test. Record prepared checkouts separately from model attempts so a failed preflight can resume without forfeiting the comparison.

**One delivery.** Show summaries, differences and the full Git comparison commands. The operator can choose either verified proposal, park or continue with the ordinary writer. A timeout never selects the other proposal. Persist the results so resume can offer the same choices without spending two more calls. If approved edits or new requirements change the inputs, offer the writer on the current work. Stage only the selected changes in the prepared checkout, then use the normal closing flow with the existing repair limit. Count both attempts in usage. A model can successfully return an edit that cannot be applied. Keep the provider result intact and record the failure in WADE’s statistics. Use only the selected author and any actual repair writer for reviewer pairings. Adoption and PR feedback already have an implementation and skip comparison.

**Run commit hooks where setup ran.** Hooks may require a prepared environment or test the entire change. A failing test alone or a temporary branch without dependencies can fail before the developer sees a choice. Use Git tree objects for local comparisons. None of those temporary commits enters the delivery history. Make the actual commit with normal hooks and signing after selection.

**Deliberate cleanup.** Choosing a winner doesn't discard the other work. Keep both branches local after delivery. During explicit merge cleanup, ask separately about the exact comparison heads, including unpublished work. Preserve changed checkouts, checkpoints and ignored files. A branch can move after inspection, so deletion also checks the approved commit.


## U5 · Answer a paused question

**Ask from the parked work.** A writer can already hand work back to the operator. Save one question there and reuse resume for the answer. This works locally for all providers. Only an explicit `--ask LOGIN` and an interactive confirmation can post the exact comment to the linked GitHub issue. Keep the park note and the rest of the checkout private. Record the approved recipient, destination and text before sending. If the connection fails, refresh the conversation without repeating the write.

**Match one conversation.** GitHub issue comments form a single list. Include a short, unique reply tag so an unrelated comment from the right person cannot restart work. Read back to the original question and match GitHub user IDs. Use the latest tagged reply, ignoring edited or hidden content. A replacement question gets a fresh tag. Check the task, plan and checkout again before using a reply. A local answer remains available if the tracker is down. The ordinary resume checks still decide whether the writer can start. No answer can grant permissions, resolve a review or change the recipe.


**Confirm a question was saved.** A writer can outlive its controller. Check the actual parked question before telling the writer to exit successfully. Show the next step in daily work even when a separate park note is present. Only resume checks GitHub for an answer. Restore the comment link after a lost response. If no comment arrived, explain how to start a replacement. If the recipient edited an answer, ask for a fresh comment so the operator knows why work is still paused.


**Preserve the destination across terminals.** The same issue number can exist in two projects. Outside the running project's checkouts, include the exact task checkout in the suggested resume command, quoted for the shell. Keep local commands short. When displaying a previously saved decision, retain the original authorization request and format the command for the caller's current directory.


## U6 · Run the workflow from the page

**Give each action its own process.** One terminal behind `wade ui` could only answer for one task at a time, and closing it ended the work. A detached process per action lets several tasks run, and it survives a reload, a closed tab and a stopped server. Keep the record small and typed. Only the job writes it once it starts. The server, another tab and the CLI leave requests beside it, so a stop never signals a process ID read from disk.

**Approve one displayed question.** The page can approve because the developer opened its server in their own terminal and holds the private link. Check this when the server starts. Never express it as a token or variable that a coding tool could inherit. Bind each answer to the exact question, including a merge. The first valid answer wins, and a second tab hears that it was already answered. Closing the panel is not an answer. A question can outlive its server, so the next server repeats the check before it relays an answer or opens a terminal. One started by a coding tool can show the question and stop the action, nothing else. An offline page starts no delivery, so it cannot approve the next step of a running one either.

**Use one channel for questions.** The services already ask through `ui/prompts.py`. A job routes those same calls to a saved question instead of adding browser versions of each flow. Delivery decisions stay in their run, so `wade resume` keeps working from another terminal.

**Prove that an owner is alive.** A process ID can be reused after a restart. Hold a kernel lock for the life of a job and require both. Keep that lock beside the record. We considered moving every WADE lock out of the temp folder, since a cleanup there could drop a lock held for days. A test in Codex's workspace sandbox showed that `wade submit` could then no longer lock its own request. Only the job's lock moved, with the two short ones that several servers share. They guard a new launch and the first answer. Servers opened with different temp folders would otherwise each start the task. A process claims its record under the launch lock too. One that took too long to start finds itself replaced and exits.

**Close tools completely.** In a trial, a tool that ignored hangups survived its owner. The writer and planner wrappers now turn a closed terminal into a normal exit, so Crossby stops the tool's whole process group. Comitia closes its reviewers when asked to terminate and dies on a hangup, so `utils/hangup.py` translates one into the other. Only an explicit stop counts as cancelled and returns the review round. A crash keeps the existing accounting. Approved settings and personal setup each touch several files. A stop waits until the last one is written.

**Finish is a normal exit.** Closing a tool that already submitted lets WADE take the last request and carry on. Closing it earlier parks the work. Comitia offers only a stop, because an interrupted discussion has no usable report. Each request names the session on screen. A second tab can still show the planner after the writer opened, and its click must not close the writer.

**Save settings the same way.** The settings editor first handed its confirmation to the terminal behind `wade ui`. Run it as an action instead, so there is one place to answer and nothing depends on that terminal. It needs no network and no registration, so it also works offline and in a new checkout. The approval repeats the full file, the diff or the personal setup as the CLI prints it, since the page's preview could be stale. A suggested status needs no action. The click already names one task and one destination, and `task_status` checks both again.

**Apply exclusions to running work.** An exclusion can arrive after an action starts. Hide what the action is about, its question and its terminal at once, and keep only the stop. Refuse to unregister a repository while its actions run, since nothing could then find them. Repeat that check under the launch lock, because an action can start in between.

**Show what failed.** A setup command's output is often the only clue to a broken launch. Keep it in the result, as the terminal would. The record is private, stays on this machine and goes away after a week.

**Leave ordinary records readable.** Someone trying this version can return to an earlier v2 build. Delivery records refuse unknown fields, so omit a new field at its default and clear the link to an action once it ends. A check now names its commit and base, which an earlier build refuses, also in a finished delivery. Until v2 is released, return to an earlier build only in a clone without deliveries from this one.


## U7 · Guide a task through its delivery

**Show stages, offer the next action.** A list of commands leaves the developer to work out which one applies. Show the recipe's own stages with the reason each one waits, and offer only the actions that fit. A published PR gets **Request review**, **Merge**, **Update and recheck** or **Clean up** in place of Resume, which had nothing left to resume. Cleanup waits for a verified merge.

**Project the stages once.** The task page and the job panel both use `delivery/steps.py`. A receipt counts only for the current commit and base, so an earlier pass never looks current. The projection grants nothing. The job repeats the real checks before it asks, because GitHub can change after the page was drawn.

**Keep the page's reading light.** Reuse the lookup, the ownership check and the shared list of blockers. The full merge preview can fetch, so leave it to the merge job. Read again every 45 seconds, only while the page is visible and something still blocks the merge. A push channel would add a second protocol for the same small answer.

**Update without a writer.** A PR behind its base needs a merge and fresh checks, not a new session. Save that intent on the run, so a resume after an interruption does the same thing. Refuse drafts, because their work is unfinished. We first planned to send a conflict straight to the writer. A second opinion pointed out that this starts paid work nobody approved. Every delivery now pauses on a merge conflict, names the files and asks on resume. A failed check is different. The launch question already covers a writer for repairs, within the recipe's limit.

**Choose feedback in the page, verify it in the job.** The CLI asks for a selection with two menus of shortened titles. A page can show the whole conversation beside each choice, so select there and send only identities. A revision covers every comment in a thread. If a reply arrives between reading and approval, the job stops instead of sending the writer an outdated request. New work in the developer's words uses the same path as `wade resume --work`. Select everything on the first look, because most reviews deserve a full answer. Whatever arrives later starts unselected, so a refresh cannot widen a choice or its permission to resolve threads. The question can open in another tab or after a reload, so show the numbered findings or the typed request beside it.

**Suggest answers to comments on a click.** The scheduled check says one thing at most, and a PR can have ten comments. So the developer asks on the PR's page, and comments leave the computer only then. One call gets the whole conversations and the lines around each at the PR's commit, and the assistant cannot look up more. What is excluded, too long or beyond the limit of one call is named and never cut. An answer has to cover every number once, or WADE drops all of it, because half a sorting looks complete. "Your call" is a real result: the assistant has to choose it when the evidence is somewhere else.

**A suggestion belongs to one wording.** It holds for the thread, its revision, the PR's commit and the exclusions. It sets the first choice only. What the developer typed or changed stays, also when the conversation goes on. Suggestions live in the server's memory, so no copy of a comment outlives an exclusion.

**Keep the developer's note apart from the comment.** Comments are untrusted text for the writer. The notes come before them under their own heading, so nothing in a comment can pass for the developer. The approval question shows each note.

**Post a reply once.** It speaks in the developer's name to other people, so the second click shows the exact text. WADE compares the thread's revision just before it posts and reads the thread again afterwards. A lost answer from GitHub is reported and never retried, since a second try could post twice.

**Marking a draft ready is a decision.** `--work` on a draft PR always ended with a ready one, and nothing said so. Name it in the launch question. If the PR becomes a draft after that, ask again, since a teammate may have paused it on purpose.

**Keep half-made choices.** Several tasks run at once, and any of them can finish while the developer is typing about another. Keep the draft in the tab, and wait to redraw until the field loses focus. Typed text belongs to the PR and stays until a delivery starts with it. Selected findings belong to one delivery.

**Give each task an address.** Back, reload and a duplicated tab should work as on any site. The server makes the key from the task, PR or checkout, and keeps the earlier ones as aliases when work gains a task or a PR. The private link stays out of the address and the history, so a copied address alone opens nothing in a fresh tab.

**Leave out what the recipe already decides.** We considered a button to submit unfinished work and one to end a stuck tool by force. The first would skip the writer's own handoff. For the second, Stop already closes the whole process group.


## U8 · Plan from the page

**Share the rules, not the command line.** The page could have built a `wade plan` command and run it. Its flags carry rules about what a resume may change and when a saved permission applies. Those rules moved out of the CLI into `plan_session.py`, and both callers use the same summary. The CLI's text preview gained that summary's labels. Its JSON and its rules are unchanged.

**Edit the text, keep the structure.** A plan is Markdown that reviewers read, so edit it as Markdown. One field per task keeps its file name and place in the bundle. Adding, removing or renaming a task changes the split itself. Leave that to the planner or to files. A prerequisite list in the text wins over the saved one.

**Bind an edit to its version.** Two tabs can hold the same plan, and an action can change it meanwhile. The request and its job both compare the version. The page then shows the older text beside the new plan, because nobody should have to write it twice. An edit also waits while another action works on that plan. So does any request that differs from the running one, because one approval would otherwise cover both. Starting the implementation names the accepted plan on screen, and a newer plan for that task stops it.

**Ask again before publishing.** `--publish-up-to` approves tasks before they exist, for runs without anyone watching. Someone at the page is watching. Show the exact tasks and ask, whatever permission the plan carries. An offer that was already approved and interrupted continues without a second question.

**Skip publication when the task exists.** A reviewed plan for one existing task can be implemented at once. Say so in the page, since a publish button alone suggested an extra step.

**Say no more than the filters allow.** A plan can name several tasks on different bases. Exclusions apply to the whole plan and to every action on it. When only the tracker knows whether a ClickUp task is excluded, the list shows the plan without its title. The same goes for a base whose rules aren't on this computer yet. Look up a ClickUp list when it is needed instead of saving it in the plan, so an older build can still read the record.

**Never hand over half a request.** Without a terminal the page answers with a command. A command cannot carry an edited bundle and the note to its reviewers. Refuse it, keep the text and say where to send it.

**Keep large text out of the record.** The page reads every action's record on each poll. A pasted plan can reach 2 MB. Save it once in a private file and check its digest before use.


## U9 · Bring in any task and existing work

**Read tasks from the tracker, not from Today.** Today shows what needs attention, so an old or unassigned task is missing on purpose. A separate page lists 50 tasks in the tracker's own order and opens any other by its exact ID. A search across thousands of tasks belongs to the tracker. The filter says that it covers this list only.

**Select on the server.** A task ID typed into the page can be read, never launched. Reading returns an ID for that exact task and registration, and the launch checks both again. Several tabs can hold different tasks without sharing a selection.

**One set of launch options.** `--edit` had its own logic for recipes, status updates and reviewers. Moving it to a service gives the page the same choices. Leaving updates alone differs from removing them all, so the request keeps that distinction. If the project's rules change before the job runs, it stops and says so.

**Adopt what was read.** Work outside WADE keeps changing while someone reads the page. Bind the approval to the commits, files, base and task on screen, and check again in the job. Creating a task needs its own approval, because declining the delivery should not undo a task that a team can already see.

**Leave the patch in the terminal.** A diff viewer is a product of its own, and editors already have one. List the commits and paths, and offer the command that prints the patch.

**Ask one person, once.** The page offers **Ask on GitHub** only for a parked question that nobody has posted. Resume looks for the reply. Checking a parked change against its scope stays with `wade scope-check`.

**Count work in progress as open.** Only a Markdown task file keeps the two apart. Its open list left out a task as soon as someone started it, so the page and `wade task list` now include it.

**Say how an attempt ended.** A tracker can create a task and lose its answer. WADE never repeats that request by itself. The form keeps the text and shows the last result beside it, so the developer checks the tracker first.

**Treat a missing folder as empty.** Adoption refused to create a task in any repository with an earlier delivery, because it read an absent folder as damaged state. Only an unreadable receipt stops it now.


## U10 · Trust what the page says

**Give one reason everywhere.** Today and a task's page could disagree. The page read the PR again but kept the reason from the last refresh, so it could offer a merge above a failed check. Both now rank the same facts with the same code, and a new reading of one PR replaces the old one in Today too.

**Lead with a PR that can merge.** Nothing in Today said that a PR was done. Say so only when GitHub reports it clean, its checks pass, no thread is open and nobody still owes a review. GitHub calls a PR clean when a repository requires no review, so without a decision there, look for a review WADE requested. The merge job repeats the real checks.

**Mention a limit only when it matters.** WADE reads 25 PRs at a time, so every busy repository was marked incomplete, every day. A warning that never goes away stops being read. The query now also returns update times and the number of open PRs, which show whether anything from the day is missing. If that is unclear, the gap stays.

**Don't offer finished work.** After a squash merge the old commits still look unpublished, and delivering them again would open a second PR with the same change. A merged PR with the same branch and commit settles it. Any new edit or commit brings the offer back.

**Keep the last reading while a new one loads.** One tab's refresh used to clear the view for all of them, and a failed one left nothing. Each action checks its own facts again before it changes anything, so an older view is safe to keep.

**Return people to their place.** The page redraws its list on every visit, which lost the scroll position and the focused row. Remember them per history entry instead of keeping old pages alive, so each visit still shows the latest data.

**Explain a first setup.** The CLI said where its suggestions came from, and the page only showed the result. A project without check commands looked complete, although WADE then can't check code before publishing it. The first page now names the tool, checks and tracker it found, and marks what is missing.

**Say what ended.** An action could fail while its developer read another page, and just disappear from the list. Keep it there until it is opened or dismissed, and count it in the tab's title.


## P5 · Keep the handoff usable

**Keep operator edits in the task checkout.** The installed CLI could collect an observation, but only the old runner could establish authorship. Use the existing parked delivery and the operator's terminal. Confirm the proposal, recheck ownership under the same lock as resume and leave the receipt in the working tree. This keeps one path through edit reconciliation, commit, checks and review. The tracker and the primary checkout stay untouched.

**Bind a proposal to its source.** A worker's observation stays with that run. A plan can supply a proposal only through the accepted member for this task. A matching issue number is insufficient, especially after replanning or a split. Check the original snapshot and the current claim. A separate evidence check needs the local receipt too, because a shared disposition can outlive an undone edit.

**Keep the checkpoint and the status hint together.** Cursor's edit callback cannot show a message. A parked checkpoint used to return before the next session could surface a verified status mismatch. Append the same one-time hint as for other edits and keep showing the resume command. Clean starts stay quiet.


**Preserve the repair when including edits.** In the installed workflow, accepting an observation between a failed implementation review and the next writer erased the outstanding finding. Keep the finding and the developer's park note when the developer includes edits. The previous answer still applies only to the original fingerprint. Changed work must pass through checks and review. A change in task scope still clears obsolete advice.


**Check what reaches Git.** A writer could insert a valid-looking acceptance, change the conclusion of an evidence check or add a usefulness vote directly to the ratings file. All three reached a disposable PR. Check the exact staged Git tree or existing commit before delivery. A Git clean filter can change the history while staging. An unchanged file needs no local proof of authorship. The existing closing check still requires valid history before publication. An adopted branch brings its committed history along. Its uncommitted edits get the same checks as a writer’s. Record the digest of each authorized event on the parked run at the time of approval. A subsequent revision to a plan cannot undo a verified acceptance. A developer can explicitly discard the proposal before delivery and remove its pending receipt. Approving the whole file would include any earlier worker edits. Events already on the base or in the original PR can come from another machine and need no local copy.

**Keep observations pending.** A proposal in a plan can refer to stale content. Preserve it with the original plan and verify the snapshot before offering acceptance. A stale note cannot confer authority and need not interrupt an otherwise usable plan. Ask the developer before discarding an observation. Discard removes it from the pending count and prevents acceptance, so a worker could otherwise silence another contributor's evidence.

## P5 · Standalone project commands

**Use the same tracker from a linked checkout.** Use the primary checkout’s committed settings or the exact setup confirmed at init. Read Markdown from the shared file, scope GitHub Issues to the repository on origin and resolve ClickUp aliases before writing. Apply task and list exclusions before showing the results. A linked writer cannot redirect a task command by editing its own configuration.

**Let the user request specific work.** A plain task title is fine. The PR title already has its own formatting rule. Show creation, body replacement and comments for confirmation in a developer terminal. Resolve an existing task again after the answer. For a board sync, include each numeric change before the existing baseline refresh and readback. These actions grant no delivery permissions. On Markdown writes, verify the positions of the task headings before saving. A pasted heading can repeat the next task ID and hide the original inside a code block. Apply Markdown edits and comments in one file write. If a remote comment fails after a confirmed body replacement, tell the user which write succeeded.

**Check the result of a write.** A successful creation returns the new ID, even if the following lookup fails. Tell the developer which task to check before retrying. After confirmation, use the status command’s per-task lock for the recheck and write. Two local terminals can otherwise approve the same starting body and overwrite one another. Compare the approved snapshot again inside the Markdown file lock. Remote changes use a fresh read before editing and a readback afterward. Those two requests cannot exclude a concurrent remote edit. The confirmation discloses that limit. GitHub's [conditional request rules](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api#use-conditional-requests) and [issue update parameters](https://docs.github.com/en/rest/issues/issues#update-an-issue) give us no documented atomic replacement.

**Use ClickUp's write format.** [Create Task](https://developer.clickup.com/reference/createtask) and [Update Task](https://developer.clickup.com/reference/updatetask) accept `markdown_content`. Use `markdown_description` on reads and request it for the list as well. Otherwise dependency markers can disappear from the text the developer sees.

**Read dependencies without editing them.** Use the same declared dependency lines as delivery. Report missing entries and cycles. Selecting tasks for a check gives no authority to infer links with a paid tool, edit descriptions or create a tracking issue. The task editor and the reviewed plan already provide explicit ways to publish dependency information.

## P5 · One command path

**Start with the command the developer chose.** Numeric shorthand goes through `implement` with the exact task ID. Help, shell navigation and personal commands work without a configured tracker, an update lookup or a managed session. A project command reads v3 settings. Unsupported files stay intact for the developer to replace. Keeping the old dispatcher, launch hooks or a second set of recipes would leave two ways to authorize the same work.

**Distinguish editing from running.** `check-config` checks a local draft without approving it. `skills list` shows the project's selected methods. `skills check` resolves their contents on the requested target, which is where delivery reads them. A developer can diagnose an edit before committing it without enabling a worktree to choose the next command's rules.

**Keep setup local to the selected project.** Stop looking for a local draft at the Git root so a nested repository cannot inherit the outer project’s settings. While the local file still matches the setup approval, use its branch even if an older draft was committed locally. When it changes, prefer the primary checkout’s committed branch. With no committed preference, look up the previously approved destination without trusting the new draft. Check that branch for committed settings before using the exact approved file. Once the base supplies settings, keep only the branch choice for the matching draft. Deleting the whole setup record caused two consecutive previews to choose different branches. Retire the draft’s authority under a short local lock and only if the record still matches. A slow lookup must leave a newer setup intact.

**Resolve paths from the intended project.** Use the same Git environment for checkout discovery, navigation, proof and worktree operations. A hook can inherit another repository’s Git directory and index. Keep the configured knowledge path stable too. A symlink inside the checkout could cause the reviewer to read another file’s history and miss an unapproved edit.

**Check the history before adding a replacement.** A malformed or read-only history file can prevent WADE from recording which note the new one supersedes. Validate that history before adding the note so a failed operation leaves the knowledge file as it was.

**Navigate any checkout, remove only verified work.** Git supplies paths and branches. A published delivery names one commit. Stop using its task and PR for navigation when that branch moves. A developer can also recreate the same path, branch and commit with Git. Give each managed checkout an ID in its private Git directory so removing the worktree retires its association. Feedback on the original checkout retains that ID. An active writer can continue editing and committing. Accept both a ClickUp custom ID and the original task ID. An ambiguous task needs an exact path or branch. If delivery history is unreadable, show the Git checkouts and withhold the task links. Removal uses the same merged-head, ancestry, local edits, checkpoint and recovery checks as `merge --cleanup`. Summarize large ignored directories at the prompt, but compare the complete file list. An existing directory can gain a new file during confirmation. Compare file identity, size and timestamps too. This detects edits without reading ignored secrets or hashing an entire dependency tree. Git may remove an ignored file that arrived while GitHub was responding, even without force. Finish remote reads first, then recheck local ownership, work and ignored paths under the writer claim lock. Keep Git's refusal to delete an unmerged local branch. If a separate terminal is necessary, offer only the cleanup the developer requested.

**Use the repository for PRs, the tracker for tasks.** Review state and merge evidence belong to the exact repository, PR and revision. The v1 task adapters also exposed a separate review policy and automatic board writes. Neither path appears in the new workflow. Remove both so a ClickUp or Markdown project gets the same PR decisions as a GitHub project. Keep the shared origin parser for checkout reads and delivery destination checks.

**Exercise the installed workflow.** Keep the deterministic test profile separate from developer credentials. Use ordinary CLI subprocesses for reads and refusal cases, and an operator fixture restricted to disposable providers for approved writes. Exercise terminal attachment against the locked PyPI package so the test reflects a normal install. Keep release metadata under Release Please so an integration build cannot masquerade as the published v2 release.

**Follow the device by default.** Keep the cockpit theme in the browser so changing colors never refreshes a tracker or changes a team setting. Use a keyboard-accessible native picker. Remember an explicit light or dark choice only at this local address when storage is available. A new server on another port follows the device again. Use two CSS palettes with explicit colors so an older embedded browser still paints the controls. Keep the offline indicator and timestamp beside Refresh even on phones.

## Daily workflow after live testing

**Keep history available without filling Today.** In a live checkout, 24 of 27 cards were earlier merges. Use the local date to set aside rows that only describe earlier merges. Keep rows with an action, open task, parked or active work, or new evidence. Apply that rule to Today’s JSON and the default cockpit queue. Keep the original observations for search, the PRs filter, status and standup.

**Find a browser PR on the first request.** A developer who knows the PR number should not have to run status first. Prefer existing runs, local handoffs and planning drafts. For an unlinked checkpoint in a registered project, include the requested PR in the same bounded read as the recent page. This preserves history for offline use and allows the normal checks for conflicting links and hidden work. Require the same repository, branch and commit. A saved match needs no refresh. Offline inspection never continues a writer.

**Keep offline lookups local.** A saved planning draft can require a remote base or tracker read to check visibility. Ask for an online retry in that case. On a discovery conflict, point to the cached status so the requested older PR stays visible. Recheck the checkpoint after the provider responds. A newer park on a reused branch at a different commit can describe separate work even when the original delivery is still available by PR number.

## Reporting the local PR review

**Separate publication from the Magoo result.** In a live delivery the saved publication message said a review was pending even after Magoo finished. For a selected Magoo review, save the ready PR link and a read-only status command. Include the project path so the same PR number in another repository cannot change the answer. Show an exit instruction only to the active writer after a verified push. A dispute alone needs no review. The launching terminal reports the result or offers another round if the allowance is spent. Replaying the handoff must never start another review or spend another round.

**Show the allowance when it is read.** A feedback push can use the last approved round after the writer exits, for either a GitHub request or a local Magoo review. Show the count in the feedback preview and on resume. Keep it out of the saved reply. Both kinds of request wait for the writer to exit, so give the same handoff guidance for either one.

## A new handoff on a delivered branch

**Keep the note at the delivered commit.** After the writer exits, a developer may park a reminder for the PR. Check the latest delivery in that checkout, the worktree identity, branch, commit and personal link before carrying the task and PR into the checkpoint. Preserve an explicit next step and let a completed run’s automatic suggestion expire. Parking leaves publication and review state untouched.

**Keep both observations.** A developer can commit and park a possible follow-up before deciding whether it belongs to an open PR. The branch alone cannot answer that question. Show the parked checkout independently and keep the published run under its own identity so pending reviews remain visible. The provider read happens after local collection. This also works from the offline cache without a second lookup.

**Explain when a new park helps.** If the live checkout matches a PR but its saved handoff describes a different commit, preserve the old handoff and explain how to replace it. Ambiguous matches need inspection before choosing a checkout.

**Keep saved replies accurate after GitHub review.** A bot or reviewer can finish long after the writer exits. Use the same read-only status command for GitHub and Magoo. Show it for automatic bots even on an optional quick fix. They need no trigger or exit instruction. Only a live request can spend a round. Leave earlier development records as written.

**Make the lookup explicit.** JSON selects an output format. A PR lookup can still refresh and save a verified association. Show `--offline` for a local inspection. Suggest a fast-forward only for a matching local branch at a different commit in the same repository. Updating the checkout and replacing the handoff remain developer choices.

**Respect the final PR state.** GitHub can retain the draft flag after closure. Use the closed or merged state for review and merge guidance. Keep missing results visible in text and JSON as historical facts. Stop suggesting adoption, feedback or further review once those actions are unavailable.

**Use the PR number for history.** Branch names can be reused. Keep automatic lookup limited to one open PR. For a skipped optional review, link to live status so the launcher never needs a new network request just to decide whether to offer a review.

**Show what the shared review round covered.** The personal record already stores the recipients, Magoo profile and results by repository and PR. Use it for inspection across clones. Require a local delivery for actions and keep head and base checks on the report. An interrupted launcher cannot promise that another review is available.

**Keep the shared record specific to its PR.** Save GitHub's PR node ID and whether a Magoo result was expected when the allowance was created. A second clone can explain a missing result even when no round ran. If GitHub reuses a repository address and PR number, a different node must neither display nor spend the original PR's allowance.

**Let the new PR publish independently.** Rejecting a reused address left the writer parked after GitHub marked the new PR ready. Keep the original record intact and use a separate record for the new PR under the same lock. Resume, daily views, Magoo and statistics use the PR identity saved at publication so offline reads find the same history.

**Check identity before reusing a delivery.** A replacement PR can have the same number, branch and commit. Compare the saved GitHub node ID before linking feedback, offering a follow-up or updating an existing PR. Keep older review records without an ID untouched. Guessing their owner could share findings or spend the wrong allowance. Offline inspection still shows the saved delivery.

**Resume an unfinished publication.** Reserve a new PR number until GitHub confirms it. If the response with the number never arrives, the delivery still owns its branch. Check that branch before offering to create an adoption task and again after approval. Resume by task in this case. Once both PR IDs are known, a reused number alone cannot block adoption on an independent task and branch.

**Select the live PR before preferring a parked run.** Reuse the lookup for the preview or follow-up. Keep the separate refresh after approval to catch changes while the user decides. Preserve the PR ID in daily JSON so a client can make the same comparison. Only show a remaining round count when an allowance exists.

**Use the same identity in daily suggestions and cleanup.** Include the PR ID in the existing GitHub feed. Match it to the delivery before suggesting task closure, showing local findings or crediting an update in standup. The same issue can reference another PR. Only offer to remove comparison checkouts created for the confirmed PR, even when a different PR used the same number and branch.

**Offer only reviews the current delivery can request.** A teammate's push or a change of target keeps the history useful. Compare the delivered head and target with the existing status response before suggesting a GitHub or Magoo request. Recheck them before acting. For a mistyped PR number, recognize GitHub's specific missing-field error and leave the parked checkout and cached observations alone.

## D2, D4, D9 and D10 · Working in an ordinary conversation

These choices supersede the original one-time hints and terminal-only status approval.

**Use the existing branch.** Starting work here is evidence of intent. Keep `link` useful for investigation without starting, and keep `implement` for managed delivery. The general skill and `wade start` use the same local link and daily view. No new permission mode, background process or second writer is needed.

**Trust chat for the specific task move.** The skill can honor an explicit request, an answer to its offer or a named instruction for a later event in the same conversation. The CLI cannot authenticate a chat reply. An agent with shell access can invoke `--apply` for an eligible status change. This is intentional. Reuse the existing provider checks, fresh proposal, write lock and readback. Keep the terminal default, run-specific preapprovals and other permissions unchanged.

**Separate reminders from evidence.** Keep hooks local. The skill can refresh after a meaningful signal. Waiting for ordinary work to accumulate avoids frequent requests. A PR change is a better moment to ask, so use the host's next supported message and a shorter cooldown. Store bounded path and session hashes for timing. A pause quiets the repository across tools while the daily record keeps growing. Declining a move suppresses that mismatch, even on the next refresh.

**Remember the actual PR before the branch goes away.** An explicit task link and an observed matching PR can outlive the checkout. Confirm the PR identity, head, destination, merge on that branch and current task before applying completion. Ask whether the PR covers all the work because a personal session has no managed coverage receipt. Keep partial deliveries, ambiguous links and unfinished parents open. A merge into an integration branch only delivers there.

**Let the task advance without moving the handoff.** A developer can park at one commit and push the next. Record the verified live PR on the task link and preserve the earlier checkpoint's PR, including when it had none. Parking again replaces that handoff. If saving the evidence fails, withhold the completion action and explain how to retry. The actual update still verifies the PR independently.

**Keep finished work on a reused branch in history.** A PR can share the starting commit of a new task. Compare its merge or close time with the original task link before deciding status. GitHub supplies both times in the existing refresh. Once that earlier PR is confirmed finished, an exact match can identify the new PR even if it already merged. A missing pinned PR or a changed active PR still calls for verification. An explicit `resume --pr` can find the older handoff without crediting that merge to the new task.

**Keep historical PRs available offline.** Remember the old handoff's PR separately when the task moves to a replacement, even at the same commit. Looking up an older PR must not make future refreshes depend on its presence in GitHub's recent results. Check old closing references after combining all clones so registration order cannot change the suggestion. A reference from a separate branch can still represent part of the work. Keep it visible, along with any merge whose timing is too close to distinguish from the task link.

**Match the commit that each action concerns.** An explicit historical lookup checks the parked tip even after the live branch advances. After a branch switch, a replacement can use the same commit when the task link and parked tip agree. Returning to that commit cannot fill a deliberately empty handoff. If a closed PR lacks a close time, remember its ID only when the initial start already saw it closed. Creation time alone cannot settle a later refresh.

**Recover without guessing.** A changed PR destination suspends moves until the developer checks the new base and explicitly unlinks and relinks the task before merging. Preserve the PR identity for resume and reverify the head and destination for the new link. A hook without a confirmed branch association may ask for a refresh once. Only a verified relationship warrants repeated reminders. A missing PR number after branch deletion is a reason to refresh, never a reason to pick the base branch's task.

**Keep a chat answer with its PR.** Include the PR number in the suggested status command and carry it through the skill and cockpit. Reject a changed PR before applying or dismissing the suggestion. Keep decisions separate across PRs for the same task. Check the actual head, target and eligibility in the normal status path.

**Give current work priority.** Resolve active tracker links before looking up historical PRs so an older checkout cannot take the whole refresh budget. Stop uses attributable history even if a parallel status check recorded a commit first. The activity log still records it once.

**Distinguish new work from repeated signals.** Ready and merged can call for different moves minutes apart. Deduplicate by action as well as PR, even when a tool omits call IDs. When a branch first appears at Stop, check the last local HEAD reflog entry to distinguish a commit made here from an inherited tip. A checkout exclusion always wins, including after branch deletion. Developers can still refresh other eligible work explicitly.

**Keep one local link.** Store the PR identity and start time with the task association so both change under the same lock. Earlier v2 development builds can reject the new fields. Use the current build across tools instead of maintaining a second copy for downgrades.

## Crossby usage and cleanup before handoff

**Keep the level of measurement visible.** Use the same filtered, deduplicated
attempts as `wade stats`. Each counter can be missing independently. Show its
coverage and keep session snapshots out of invocation sums because snapshots
can overlap. Leave external panel subtotals in the existing delivery totals.
An account window can include other projects and tools. Show the same
snapshots as `crossby usage` in a separate panel. A native client can take
seconds to respond, so wait a minute between checks and run them only while
Usage is visible. Keep Today, delivery reports and offline views independent
of these checks.

**Keep cleanup with the author.** Give each planner and implementation author
a replaceable cleanup method before handoff. The existing session already has
the relevant context and permissions. A second writer would add cost and could
invalidate checks or alter a submitted plan. Freeze these methods with the
original instructions, leave older runs without them and keep independent
review tied to the actual submitted material.

## Shared configuration and discovery

**Keep one reviewable file.** An editor and a conversation can propose
the same small changes. JSON merge patches preserve unmentioned project
options. Round-trip YAML keeps the team's comments. Validate the resulting
document against the requested settings before offering the diff. Keep
one current proposal per clone so an old chat response cannot accidentally
replace a later edit. Confirmation uses the same terminal and setup rules
as init. A model or browser submitting a proposal cannot grant execution
authority.

**Browse only what the developer selects.** Read workspaces, then spaces,
then the chosen space's lists and the chosen list's statuses. This keeps
setup independent of task volume and avoids fetching work from unrelated
teams. Keep credential values out of the discovery result.

**Check the actual diff in the terminal.** Review found that a YAML
anchor could propagate a model change across tiers, and a status with
an emoji could fail a safe edit. Compare the rendered file to a patch
applied to independent values. Reject wider changes. Show the diff with
the complete file at confirmation. If recording approval fails after
replacement, restore the original only while the reviewed file is intact.
Changing settings for an already configured base cannot revive the
first-run exception.

**Bind custom credentials to confirmed setup.** The discovery command and
cockpit reuse a previously confirmed credential name or the standard
ClickUp variable. An arbitrary name on a discovery request would let a
caller forward an unrelated environment variable to ClickUp.

**Keep the recipe graph tied to the visible preview.** A task can use
checks from its approved base that differ from the draft. When clearing or
retrying a preview, redraw the draft through the existing resolver. If that
read fails, hide the obsolete drawing and its details. A new successful
preview takes precedence over a late draft response.

**Preserve ambiguous host settings.** Decoding JSON to a dictionary can
silently discard earlier values for the same key, even outside the hooks
WADE manages. Check every object before rewriting a host file. Report the
affected file and continue with other tools so one ambiguous file cannot
block registration.

**Refresh previously installed hooks in place.** Codex uses the command's
`statusMessage` for its hook title and Claude Code for progress. Keep
Cursor's flat command format. Recognize the exact rows generated for
the saved and requested installations, including the earlier unnamed form.
Keeping the first matching position preserves the order of other handlers.
An edited command, label or matcher belongs to the developer. Codex owns
trust for each updated definition.

## Status rules for personal and managed work

**List tasks from the tracker that will resolve the ID.** Personal branch
links and project delivery can share a page and use different trackers.
Both might have a task 42. Keep each list scoped to the project, purpose
and current refresh so a changed registration or filter takes effect.

**Edit the current status rule one field at a time.** Choosing a destination
can create a rule while its action menu is already open. Updating the mode
on the draft preserves that destination. Resetting the action returns to
Suggest while a custom destination is set. Reset the destination separately
to return to the stage mapping. Rebuilding the rule from the initial view
could silently turn a QA handoff into Done.

**Choose the event independently of the team's name for a status.**
An open handoff such as Ready for QA may follow a verified merge. Treating
it as an alias of Done would make an active task look finished. Events
supply the evidence, aliases describe a stage, and an optional destination
handles exceptions. Explicit GitHub merge rules require a reference even
on the default branch to keep GitHub's automatic closure from taking over.

**Give habits a predictable trigger.** The writer launch already shows the
operator the actions a run may take. Include configured automatic moves in
that question and allow deselecting them. For ordinary branch work, start
and sync can use an exact confirmed local setup. A project file that changed
since confirmation can suggest moves. Managed launches retain their own
choices. Browsing the day and recording edits have no remote side effects.

**Ask again for remaining automatic moves.** Feedback can replace the
published run before its merge. An empty list of moves then loses the
configured handoff. Offer unused automatic moves for the same task and
tracker in the follow-up's existing launch question. The new run records
its own approval. Leave out the start event, opt-outs, one-off manual
choices and moves already attempted. This preserves the operator's choices
without repeating a write or adding a second prompt.

**Keep simple corrections simple.** A developer may ask to move a task
to Waiting with no branch or PR. Verify a live, open destination and the
same task, workspace and list under the task lock. Completion still needs
delivery evidence. A PR linked outside a managed run can prove a merge,
but the developer still decides whether it finished the entire task.

**Support changes made in the browser.** A PR can return to draft after
the controller exits. A manual or skill-initiated sync names that PR
and rechecks the launch, tracker and current PR against the published
delivery. Share its per-event receipt with the controller so a later
sync cannot repeat a spent launch permission. An operator can still
choose another eligible move explicitly.

**Respect a person's later correction.** Reuse the existing write
receipts for personal automatic moves. Bind a start to the local task
link and PR events to the task, PR identity, head and base. A failed or
uncertain write can be checked and retried explicitly. Later edits alone
cannot repeat a start. Leave equivalent aliases alone.

**An open handoff is separate from completion.** A regular linked PR can
automate a deliberately configured non-completing handoff on the approved
project base or repository default. Verify its destination, merge ancestry,
task link, blockers, children and live status type. Another destination or
an unavailable status list leaves a suggestion. A branch link cannot prove
the PR covered every requirement. Only the developer can confirm that
ordinary work finished the task. A managed delivery uses its recorded
coverage and approved destination.

**Key each approval by its event and its destination.** A ready PR
and a merged PR may both hand off to QA with a draft in between. Each
move has its own receipt. For the default target, read GitHub's
`defaultBranchRef` in the existing PR query. Some checkouts have no
local `origin/HEAD`. The final write still verifies the live Git target.

**Separate GitHub's project column from its issue state.** Teams that
organize issues in a GitHub Project can reuse the same stages as a ClickUp
list. Only connect a board on request. Read the project's own single-select
options and the current card on each relevant issue. No project-wide scan,
card creation or automatic enrollment. Read back the same issue, project,
card, field and selected option before claiming success. The merged rule
still controls issue closure. Leave a final column move to the project's
existing automations so two systems do not compete over Done.

**An unavailable column is unknown.** Read status choices and up to
25 visible issue cards together under the daily deadline. Cache the
column label for offline display, leaving card IDs and write access out
of the cache. A board timeout cannot contradict a known issue state or
erase a dismissed reminder. Honor a blocked column in recommendations
while allowing a developer to move a cleared task by hand.

**One editor for first setup and everyday changes.** The personal skill,
CLI and Settings share inspection, validation and the exact approval
preview. In a fresh project a browser edit starts with the models already
shown on the screen. Changing the writer alone preserves those rows.
A change to the detected starter settings requires another preview.
Check edited aliases for conflicting stages even without an event rule.
The terminal confirms settings because they can introduce executable
commands. Committed delivery rules keep their precedence.

**Draw recipes from the resolver.** People who never read the YAML still
need to know what a recipe will do. The recipe page asks the same resolver
as a launch and shows its answer as fixed stages with their ways back.
Nobody can move a stage or draw a path, because the engine would not follow
it. Trying a task or an accepted plan changes only the preview. Keep
skipped stages visible, since that is where someone turns them on. When the
project refuses a recipe, keep the stages open beside the reason.

**Keep registration personal.** Activity and skill installation are separate
from project changes. Show any personal tracker override and require an
explicit choice to clear it. This lets someone configure a different
computer without rewriting the team's recipe or reinstalling hooks for
every edit.

**A status click applies to the displayed task.** One explicit click may
apply or defer a verified suggestion or move one open task to a live
destination. Recheck the displayed task, choice and applicable PR evidence
through the same services as the skill. A routine edit to a file can leave
a suggestion current. A different PR head invalidates it. Compare the full
live snapshots immediately before a write and return actionable local
errors without exposing provider responses.

## Ask WADE

**Keep a fast answer and a conversation.** The same daily ranking powers
`next` and the assistant's first read. An assistant can weigh the developer's
constraints, fetch missing details and explain a different recommendation.
Keep the initial list short and show omitted work and coverage gaps. A
partial provider response cannot establish that a blocker is absent.

**Use one skill and a personal launch choice.** The standalone session
runs in a reusable private folder through Crossby. In a coding tool the
current assistant can do the same work directly. Store only explicit tool
preferences. Sending the opening question and scope with the launch avoids
shared conversation files and stale memory. The folder separates ordinary
work from repository edits. It does not restrict the AI tool's access.

**Resolve projects explicitly.** A developer may follow ClickUp personally
while a checkout delivers from GitHub. Reads with `--repo` follow the
personal connection so an answer from a different folder still matches
Today. Keep the delivery preview on the approved project tracker and
verify the task before handing off.

**Keep a full terminal available.** The first version opened the assistant in the
terminal that ran `wade ui`. On this branch that terminal only serves the
page, and other tools already open inside it. Run the assistant the same way, as an
action with one approval that names the assistant and what it may read. Take the
question in a form, because it is the reason for the visit. Nobody should have to repeat it in a terminal.
A conversation spans repositories, so keep its record in the developer's home
instead of picking one project to own it.

**Keep one character.** Oracle was a name to learn, and a second face next to
the WADE mask raises the question of who does what. The assistant answers as
WADE, and the command and buttons say what the developer does: `wade ask` and
Ask WADE. We avoided `wade agent`, because an agent here is a coding tool that
writes. One name also hides a difference that matters. WADE's evidence comes
from code, and an answer is a model's opinion, so each answer names the tool
that wrote it. The old name stays readable where a developer already used it: the
hidden `wade oracle` command, the saved default and recent conversations.

**Advise on tools with numbers.** A developer with several subscriptions often
runs out of one while another sits idle. Give each chat turn the same limits as
`crossby usage` plus the tools behind each recipe. A recipe is what the
developer can actually choose, so the advice ends in one. Send percentages and
reset times to the assistant's provider, and no plan, charge or account ID.

**Warn from the server, once.** Browsers grant notifications per address, and
`wade ui` uses a new port each time, so the page would have to ask again on every
start. The local server sends a desktop notification instead, which also works
with the tab closed. Reading limits runs the installed tools, so nothing is
checked until the developer picks a level. One notification per limit
until it resets keeps a limit that stays at 96% for days from becoming noise.
A warning never blocks, pauses or reroutes work. It says which model a limit
covers, because an empty limit for one model leaves the rest of the account
usable, and it recommends only tools whose complete reading shows room.

**Let Today follow the work.** A page left open said that a PR was waiting long
after its review arrived. Today now reads its sources again while someone can see
it, and never replaces another page with that reading. One GitHub request per
repository costs about 20 of the 5,000 points an hour, so more repositories mean
fewer readings. The CLI and every other page still read on demand.

**Read open PRs on their own.** One list of the 25 latest PRs hid the only open
one behind newer merges. Open PRs of other people are listed on the page without
an action. The terminal views keep to the developer's own work.

**Group work by who has to act.** A ranked list with filters made the developer
work out what was theirs. Today now says it: waiting for you, WADE is working, in
progress, to do, done. The groups come from the kind of action that the shared
ranking already picks, so the page and `wade today` cannot disagree. The filters
went, because the groups answer the same questions.

**Draw the stages from what Today already read.** A line of stages on each row
shows how far the work is. It uses the saved run and the daily GitHub reading, so
it costs no extra request. A work page still asks GitHub again before it offers a
merge.

**Say the reason, then the evidence.** A work page starts with one sentence and
its button. The stages, the changed files and the task follow. Branches, commits
and folders come last, since a developer needs them only when something is odd.
Blockers use plain words in the terminal too: "CI is still running", not a GitHub
status name.

**Say ready to merge only when the merge agrees.** GitHub's own decision can be
an approval while someone's latest review of the same commit asks for changes.
`wade merge` stops there, so Today does too. A page of review threads that isn't
the last one can prove an open thread, never the absence of one.

**The later calendar decision wins.** Google's consent can take minutes. A
disconnect in a terminal meanwhile is newer than the click that opened the
consent, so the sign-in saves nothing and says why.

**Never ask without the facts.** The list of actions leaves out details to stay
small, but a page can draw a question from that list. An action that waits for
an approval therefore always carries what the approval covers.

**Return the terminal on interrupt.** A disposable terminal test reproduced
Ctrl+C closing the entire cockpit while an assistant was running. Use
Crossby's owned launch to give the child the foreground and restore it
afterwards. Translate a child terminated by a signal to its shell exit
status in the shared launcher. That way Ctrl+C returns 130 to a script
and a terminal session ends without closing anything else. In the page each
interactive session has a terminal of its own.

**Keep chat beside the work.** A developer who notices a bug while
answering a question should be able to capture it without leaving that
question. Keep the thread and editable draft in the tab across pages.
Send the last eight exchanges, a removable page hint and filtered Today
evidence. A single optional task or queue read covers the common follow-up
without a new agent loop. Use Claude Code and Codex for structured turns
because we verified their read-only responses with Crossby. Keep native
tool controls and longer explorations in the terminal. The drawer can
close without losing an answer. When its tab leaves, ask the assistant
to stop. A second tab can stop a stranded reply by ID without receiving
the conversation or interrupting a newer reply.

**Inspect one attached checkout.** A task title, a branch name and a dirty
flag cannot explain an implementation. A Work page with a single live
checkout attaches it visibly. Multiple checkouts need a selection. Bind
the selection to the repository, path, branch and HEAD from a fresh
scoped reading. A removed chip or a missing live checkout grants no file
reads. Recheck the registration, visibility and checkout between calls.
Giving the tool a directory would bypass WADE's path exclusions. Instead,
keep the temporary workspace and supply filtered Git evidence, then allow
up to two batches of four read-only file queries. Keep evidence in memory.
Prefer the delivery or PR base, then project settings and local default
refs. Report a missing comparison when local Git cannot establish one.
Filter both ends of detected renames, including consecutive moves across
the branch and index. Read overlapping byte ranges to mask credentials
before taking an excerpt. Keep checkout choices with their repository
when narrowing a shared card, even when another repository read the task.

**Show personal progress on the task.** A link and a checkpoint already
describe local work before a managed run exists. Use the repository's rows
on the exact Today card for the Tasks badge and detail page. Open that
card to continue. Another repository listing the same task can still
start its own work.

**Separate the page from the destination.** A problem seen in WADE while
working on a client repository may belong in either tracker. Let the
developer choose and edit the draft, then use the normal Tasks question
and verified readback. Offer a prefilled public GitHub form for WADE bugs
even without a local WADE checkout. The developer checks privacy before
opening the link and submits the report on GitHub.

**Draft from the attached changes.** An unlinked worktree can supply the
evidence for its own task. Use the same file reads for the shortcut and
for ordinary questions. Keep the review button visible after a long reply.
The existing Tasks job shows the destination and asks before writing, so
the assistant needs no tracker credentials or checkout access.

**Confirm a specific draft in a coding tool.** Like a status move, this
trusts the assistant to ask and interpret the answer. Include this in
the existing registration confirmation. A project previously registered
for activity alone should not silently gain permission to publish content.
Keep a separate checkbox so activity can stay on in a client repository
where the developer wants to confirm all new tasks in the browser or terminal.
Bind a one-hour preview to the exact contents and project tracker.
Repeat the fields with the ID so WADE can verify the draft without keeping
a private title or description after the conversation. Replacing a draft
invalidates its earlier ID. Consume it before the write so a lost reply
cannot turn a retry into a duplicate. Changing existing tasks, commenting
and starting work keep their own permission rules.

**Ask in one sentence and keep the exact terms.** The full approval text names
commits, branches and folders. That is what the answer covers, but in the page
it hid the actual question. Show one plain sentence and fold the exact text
under it. The terminal keeps the exact wording, and both record the same
approval.

**Close a panel that has nothing left to ask.** Every action used to end on a
"Finished" panel that needed one more click. Close it and show a short message
instead, on the plan or task that the action made. Keep the panel after a
failure or parked work, because it holds the reason. A declined question ends as
stopped, not as failed.

**Keep five places in the navigation.** Today, Tasks, Plans, Usage and Settings
are where a developer goes to do something. Standup and the source timestamps
explain Today, so they open from its panels. Their addresses did not change.

**Keep page choices with WADE, not the browser.** Every `wade ui` has a new
port, and a browser keeps storage per address, so a chosen palette was lost at
the next start. Save it in the personal folder and write it into the document,
so that the first paint is already right.

**Show saved work first.** GitHub and trackers take seconds, and most of the
answer has not changed. Draw the local reading at once, say that it is
updating, and replace it when the full one arrives. Actions stay with a full
reading. Never draw the page again under someone who is typing, and keep the
sections they opened.

**Notify only when nobody is looking.** An action can take an hour, so the page
cannot expect someone to wait. Each tab reports whether it has focus. A question
or an end that no tab showed goes to the desktop once, even with two servers
open. Stopping an action is the developer's own doing and stays quiet. The text
names the work and never repeats a question's details, because a notification
can appear on a shared screen.

**A standup starts with the last working day.** Early in the day there is
nothing to say about today. Read earlier days from local records only, so they
cost no request.

**Read code where the decision is.** Approving a merge or a finding means
reading lines, and the page listed only file names. Open each file in place,
from local Git and through the project's exclusions. The browser can name only
work in the current view and paths inside it. Longer changes belong in an
editor, so offer the folder there instead of building one.

**Send formatted text as known pieces, not as HTML.** The server parses Markdown
into a tree with a fixed list of names, and the page builds elements from those
names. Raw HTML becomes its words, images become links and only `https`
addresses open. Text shows at once and gains its shape a moment later, so a
failed reading loses nothing.

**Treat a CI log as evidence.** A log can hold anything a dependency prints.
Fence it so that it cannot continue as instructions, keep only the failed step,
and tell the writer to fix the cause without loosening the check. Name the
checks that fail on the base as well, so nobody pays to repair another change's
failure. Bind the repair to the commit those checks ran on. A cancelled job is
listed only when nothing really failed.

**Draw a launch before it starts.** Fifteen lines of settings are complete, and
nobody reads them before pressing Start. The question shows the stages that the
recipe builder already draws, with the tool that does each one. The server
names them from the resolved recipe, so the picture cannot promise something
that the engine does not run. The full list stays one click away, in the words
of the CLI.

**Warn about quota where someone can still choose.** An alert at 80% is easy to
forget by the time the next task starts. The start question reads the limits of
its own tools and marks the ones that are nearly out. It never refuses, because
a reading can be old and the developer may know better. Without a chosen alert
level WADE reads no account, and the launch form offers to choose one. The answer can take
seconds, so it appears below the buttons and moves nothing under the pointer.

**One way to find things.** Today had a search box that knew only Today. `/`
now works on every page and covers work, tasks, plans and pages. `⌘K` stays
with Ask WADE, which had it first, and a search that finds nothing can go
there.

**One repository choice for every page.** Someone who works on one repository
means it for the tasks and plans too. The choice lasts as long as the page and
is never saved, because a forgotten filter hides work. Without a choice, Tasks
reads every tracker at once, and one that fails does not hide the others.

**A tip is a checked fact with one button.** Today points out what is easy to
miss, and stays quiet otherwise: at most three tips, one of each kind. Each comes
from facts that the page already reads, so it costs no AI call and can say
exactly why it appears. A tip opens the page where the action is. It never acts.
Dismissing one hides that fact and not its kind. An assistant that writes its own
advice would be wrong sometimes, and people stop reading a panel that is wrong.
The WADE check below is the one exception, and only for those who turn it on.

**One check on a schedule, chosen by the developer.** The first design started an
AI call only when something had changed. That is hard to tell: an approval, a CI
result and a day of waiting all count, and the last one changes nothing at all. So
the developer picks how often it runs and what it looks at. Their interval is the
budget. One check replaces separate routines for
CI, reviews and tasks, because the useful advice is which of them comes first.

**Advice needs evidence and an author.** The assistant can only pick the number of
a piece of work that WADE sent. Code adds the facts, the link and the name of the
tool, and drops the rest. A heads-up belongs to exactly what was sent, with the
title, the status and the estimate. Once any of it changes, the heads-up
disappears, and until then nobody hears it twice. An answer about work
that changed or was excluded during the call is lost. WADE reads the sources
again to know that, and a source that does not answer confirms nothing.

**Logs only for those who ask, and never a fix by itself.** The end of a failed
step usually names the cause, but it is text from other programs and can hold
private data. So it has its own switch, off at first. Code picks at most two PRs
and sends whole excerpts with the names of what did not fit. A log can mention an
excluded file, so the output of such a check stays here, even when only an earlier
part that would not be sent names the file. The assistant cannot look up more. Its
cause and its instruction belong to one commit and to the runs that
failed. A new attempt of one of them ends the heads-up and is news. Another check
that fails later is not, because CI often reports one failure many times. The
instruction lands in a text field. Only the developer can send it, and the usual
question still follows.

**A heads-up is never saved.** Only digests of what was said stay on disk, so a new
exclusion leaves no copy behind. A restart loses what was on screen, and the next
check can find something else.

**A check waits for people and for quota.** Nobody reads advice at night, and
agents that go on working would make files look busy. The computer's own idle time
tells people apart from agents without reading what either does. From 80% of a
reported limit, the rest of the account is for work. Any limit counts, because
providers do not say reliably which models a limit covers. A reading that failed
or is incomplete can hide a full limit, so the check waits for the next one and
says so. Only a tool that has no limits to report goes on without a reading.

**Recognise a waiting tool by its silence.** A working AI tool redraws its
screen all the time, and one that asks something does not. The time of the last
write to its terminal shows that for every tool alike, without reading what it
wrote. Silence is no proof, so the tip says that the tool may be waiting.

**A project is a personal filter.** Repositories belong together in the
developer's mind, and each developer groups them differently, so nothing goes
into `.wade.yml`. The file is apart from the registry, because older
installations read the registry strictly and a change there asks for an approval
that covers hooks. Membership uses the Git directory, so an alias can change. A
library can serve several products, so a repository can be in several projects.
That is also why a project carries no defaults. Two of them could disagree.

**Read projects and repositories together.** They are two files, so another
terminal can change one in between. A view reads both under the projects lock,
and registration clears projects under it, inside its own. An older WADE does
not know the projects file. A repository that it unregisters and adds again is
still in its projects, and `wade project remove` takes it out.

**Say project for the group.** The word already meant one repository in code,
JSON and settings files, and those names stay for compatibility. In the product
it now means the group. `wade project` managed a GitHub Projects board, and a
plural beside it would be one letter apart, so the board moved to `wade board`,
as in `wade config board`. The earlier names stay as hidden aliases.

**An unknown project is an error.** A mistyped or deleted project must not show
the work of every repository. An empty one shows nothing.

**One choice for the whole page.** It stands in the header, because a filter
beside a title looked like a part of that page. The browser keeps it per tab, so
two tabs can show two projects. It never outlives `wade ui`, because an old
choice would hide work that nobody remembers hiding. For the same reason
**Today** counts what waits outside the view, and one line counts the running
actions and questions there. An action or conversation that reads several
repositories shows only in a view that has all of them. One about every
repository shows only with everything, because that can be more tomorrow. A
deleted or empty project shows nothing and says why.

**A view is its name and its members.** Someone can change a project in a
terminal while a page, a report or a conversation is about it. So the page adds a
mark to the ID, a digest of the aliases and Git directories that it knows of. The
server refuses a mark that no longer fits. That way one report never combines two
memberships, and earlier answers never reach a changed project unnoticed. A chat
asks before they go along. An alias can move to another repository as well, so a
chat about one repository carries the mark of that one. A fixed cockpit and
a task link also keep their repository identity if the alias is reassigned.

**Shared work belongs to every repository that lists it.** Two repositories can
use one tracker. The first one to list a task used to be its only repository, so
a project with the second one would have hidden it. `Work.also` names the others,
and an unstarted task can start in each one that lists it. The page offers the
ones in view. A parked delivery can resume only in the repository that owns it.
Someone may explicitly plan or start work in another repository that lists the task.
WADE checks active browser actions and terminal deliveries before starting.
Two adoptions of distinct, verified PRs can proceed independently.
A checkout, a PR, a
commit and an action belong to the repositories that have
them, and `Work.parts` says which ones. If several work on the task,
`Card.shares` holds what WADE would say from each part alone. A view shows its
own parts. If it only lists the task, it says that the work goes on outside.
Two clones can have one PR while only one of them reads its tracker. The other
one then shows the PR under its own title and nothing of the task.
`cut()` in `state.js` does this once for every page, so none can forget it.

**What someone wrote stays with its repository.** Once that one is gone, a draft
keeps its text and asks for another repository. It never takes the one that is
left.

**Send the difference of a project.** The form cannot show a member that is not
registered at the moment, and a terminal can change the project meanwhile. So the
page sends what to add, what to remove and a changed name or color. The rest stays.

**A conversation about a project belongs to all of it.** A page for one
repository does not list it, because the conversation also reads the others.
It keeps the repositories that it began with, by the same mark. Once they
change, its reads stop and it asks for a new conversation. Finish or stop
terminal chats opened from the cockpit before returning to an earlier release.
The current release records their approved repository selection with the action.
An unrestricted terminal conversation keeps the registered repositories that were
approved at launch. A changed registry stops its WADE follow-up reads.

**The check keeps its own project.** It runs while nobody looks at the page, and
several tabs can show different views. Following one of them would make its
result depend on the last click. A deleted project stops it, because the
developer never agreed to send the work of every repository. A page for one
repository only looks at its own part, on request, and leaves the scheduled turn
to a page that sees the whole project. Reading the logs of failed checks takes a
while, so the check compares its settings again before anything leaves. Before returning to a release without project-scoped checks,
turn off the schedule and set its scope to All repositories in the cockpit.

**Look for repositories only on request.** One level below the folders in use
finds most of them without a search of the whole computer. Git answers where each
one lives, so linked worktrees of one repository make one row. Git reads its own
configuration for that. WADE opens no file of a repository before someone picks
it, because it could come from anywhere. One approval covers exactly the picked ones. It stops if the registry,
the project or a folder changed since its preview. The repositories join their
project just before they are registered, so no page ever shows them without it.
If that fails, the project is as it was. The terminal continuation uses the same
selection and the same transaction. Each round of validation shares one Git
deadline across the entire batch. The developer can take time to approve.

**Keep each task observation with its checkout.** When registrations share a
task, the page uses the most recent observation in the selected scope. The
scheduled check verifies coverage for the repository that supplied the task
facts before sending them to an assistant.

**Give the sources on screen the time first.** All of them share ten seconds.
The selected repositories go first and the others count as one until then. The
order never decides which repository a shared task belongs to.

**Use the selected view for Standup.** A shared task can combine work
from several projects, and each may have a different last working day. Read
the evidence of the selected repositories before grouping it. Both Copy buttons
use the same report. While it loads, leave the combined update off the page.

**Remember which updates someone saw.** Merges, reviews and actions carry
their own times. Keep visit times and the acknowledged repository identities for
the current absence so the summary can be rebuilt after a filter change or a
reload. Keep the identities of each view together. An older acknowledgement that
kept only repository names can reappear once after an upgrade. WADE seeds
`project-visits.json` from `visits.json` on its first write and keeps the earlier
file readable for older releases. Two views that were acknowledged
one after the other never showed a conversation about both. Tie **Got it** to the start of that break so an older tab cannot clear
a later summary. Events without a time of their own stay in the list below.

**Dismiss a particular overlap.** Two PRs can start sharing different files.
Include the target branch and sorted visible paths in the dismissal digest.
Generated and excluded paths cannot bring back a warning. Check exclusions only
for shared files and reuse them for one calculation so changes apply on refresh.

**Check written dependencies after a merge.** The daily reading does not know the
state of what a "Depends on" line names. Most of it is still open, so an ordinary
reading does not ask. After a recent merge of something named, one more request
answers for all of these tasks. A limit on their number would always skip the
same ones.

**Inspect named Magoo recipes in Settings.** Read a versioned summary from
the installed Magoo CLI in the verified project. This keeps Magoo's recipe
precedence and lens semantics in one place. No draft paths, instructions
or tool access definitions enter the picker. A missing or older installation
leaves manual entry available. The saved profile is still only a name.
The launch check against the delivery base remains authoritative.

## Task and PR receipts

An attempt can appear in several saved runs. Build receipts from visible
executions after applying the same exclusions as statistics. Use the exact
tracker scope or PR identity for attribution. Keep local and shared readings
separate until the amount's invocation scope is known. Show a session
snapshot without adding it to a subtotal. Crossby owns native launch identity
and reading. The controller accepts only a session receipt matching this
attempt, checkout, tool and run.

External panels own the measurements for their participants. Count a
frozen panel segment once. Keep the native approval and evidence independent
of measurement availability. Comitia v2 binds the approved plan and one
launch key to a local run so a lost response is recoverable after deleting
the temporary file. A separate stable document origin supports rechecks
on later revisions. Legacy reports retain their own path-based verifier.

WADE requires Crossby 0.91.x for native usage details and interactive
session capture. The lockfile and contract tests verify the published
version. An individual tool can still omit a reading.

Magoo 0.24.0 seals the review at its first successful finish. Count that
segment once and show its phases, pricing coverage, historical medians and
outcomes as context. Keep only aggregate metrics and status counts. Ignore
the whole-run total on this path because it includes later discussions.
A new round using `--prior` has its own run number and its own cost.

Ordinary statistics and the cockpit use the saved snapshot. An explicit
`--refresh-magoo` reads the local summary once per visible review and
checks the checkout, target, recipe, prior and exact frozen measurements.
A later discussion can advance independently. It never changes the recorded
price, approval, or saved data. Skip the legacy report fallback here because
that command can write files. Skip receipts without a frozen summary
because they cannot identify a later discussion. This keeps older reviews
from producing a warning apiece on every refresh.

Give the entire Magoo refresh 20 seconds, checking the newest reviews
first so a slow local report cannot delay every receipt. Preserve explicit
coverage for each measurement. Zero timed calls, a measured duration of
zero and an omitted metric mean different things. Omit phase breakdowns
that contradict the saved totals and retain the original subtotal.

## Cockpit refresh, setup and task browsing

Local Git inspection and ClickUp could leave GitHub less time than one
successful PR query needed. Give each provider its own clock per repository,
starting at the read. Keep the defaults at ten seconds each. Operators with
slow trackers can change them independently. A refresh across repositories
can take longer as a result. Preserve an explicit overall limit for callers
that provide one. Read visible repositories first.

Chat rechecks exclusions against saved observations. An offline read
describes how WADE obtained the data. It establishes nothing about the
service. Only reuse a failure reason from a matching online observation.
Classify provider failures without retaining stderr or payloads.

Keep the ClickUp token in memory for directory requests in one checkout.
A pasted token never authorizes a job or selects an environment variable.
Regular tracker access still uses the approved environment variable.
A stage has one write destination and any number of additional names for
reads. Pick names individually so a comma in a status survives a round trip.

Keep parsing available when a required PR review lacks an assignee.
The diagram can show that missing choice alongside the other stages.
Validation at setup checks the automatic recipe choices, including their
overrides. An explicit run still checks its own recipe and actual plan.
Automatic bots describe how a selected bot starts. They cannot select one.

The Tasks page filters the rows it has already loaded within the selected
scope. Loading more increases the bounded read instead of caching another
tracker or starting one request per filter change. Native statuses, due
dates, priorities and list names are display fields. They stay out of
delivery snapshots. GitHub card status never decides issue closure.

**Remember Ownership on the Tasks page.** A fresh WADE server can have
a different port. Keep the single selection in personal state so it
survives a restart. An explicit All tasks is a saved choice. Without a
choice, show tasks assigned to the viewer or created by them, including
work delegated to someone else. Apply the choice to loaded rows alongside
the open, closed and snoozed views. Clearing search filters leaves it set.
Compare against the current GitHub or ClickUp account for each tracker
and send only flags. Read the viewer once per list that needs a comparison.
An account can change between reads, so do not cache it across requests.
Changing the filter on loaded rows needs no new tracker calls.
Missing assignments cannot prove a task is unassigned.
Keep Markdown tasks visible by default because they lack account metadata.
Today and branch linking keep their independent selection rules.

The browser sends terminal input through the existing Crossby attachment.
A focus indicator helps the developer see where keystrokes will go. Native
prompt recognition belongs to Crossby. Never inject a response to an
update, folder trust or login prompt from WADE. Require Crossby 0.93.1
or later in the 0.93 series so an operator can answer the Codex update
menu before the first composer. Earlier versions stop automatic Plan
startup when the operator presses a key on that menu.

**Wait for the Codex composer to finish starting.** Require Crossby
0.96.1 for the two-row footer in Codex 0.180.0. Its initial model row can
show a temporary effort. Crossby waits for the initialized composer and
confirms Plan mode before submitting the prompt once. WADE continues to
use the same terminal adapter for CLI and browser sessions.

## Explain delivery costs with scoped evidence

Derive task and PR explanations from the same visible, deduplicated
receipts as the existing reports. Title cues allow deterministic comparisons
across days. Ask interprets those cues with the developer's question and
the recorded outcomes. The same scoped lookup runs offline for browser
chat. Avoid model calls during history collection.

Require Crossby 0.95.x for cost source labels and explicit tier detection.
Keep earlier v1 snapshots readable. Crossby allocates the
subscription cost and exports a versioned snapshot so the CLIs can ship
independently. Require exact verified
attempt links, preserve known zeroes and omit all estimates from delivery
comparisons. Accept a panel's optional count and cost subsets only when the
owner, run and revision match its frozen summary. Separate owner activity
may overlap delivery panels and never supplies a task or a gate decision.

## First setup from Today and personal task organization

Offer guided setup for the primary checkout behind the server only when
local settings are missing. A browser job rechecks the checkout and origin
and asks before launching an interactive tool. Supply the bundled skill's
setup instructions so a new user needs no previous registration. Associate
a proposal with its session to avoid picking up another editor's preview.
Keep the normal content and revision checks and require a second, separate
answer for the file. Tool selection grants no permission to write settings.

Keep task snoozes in private state with dates on the developer's computer.
Scope them by Git directory, provider, tracker and list. Read the tracker
again with current exclusions, including exact lookups for snoozes outside
the first page. Only the open browsing list hides them. A delayed task can
still need a PR review, a reminder or a status change.

Treat parent and subtask indicators as independent display facts so nested
tasks can match both filters. Do not expose related IDs or use a partial
list to decide that a task is safe to close. Include ClickUp subtasks in
browsing without changing the lists used for planning or branch links.

## Conversational first launch and personal preferences

Opus 5.6 recommended keeping detection and approval in WADE. The model
gets a small setup summary and explains one decision at a time. A separate
instance of the existing editor keeps the draft usable during a slow or
failed reply. Buttons handle known suggestions, GitHub reads, ClickUp
discovery and review. Keeping the token in the private directory picker
avoids giving the model or a saved job access to it.

The checkout and global files accept a narrow set of personal preferences.
A checkout can override the delivery tool without changing a teammate's
settings. Only global defaults seed a new draft's reviewers or recipe
mappings, since changing those on an existing target would silently change
review behavior. Show the complete shared file, and ask separately before
remembering a tool. Bind settings previews to both private files so another
tab cannot silently change an inherited choice during approval.

A browser walkthrough caught the main navigation's height rule hiding the
tracker form in chat. Scope the step controls to the drawer and check the
picker is in the initial viewport.

CodeQL flagged a host prefix check in the GitHub setup probe. Require the
exact host and two validated path components even when the caller has
already normalized the origin. Exercise malformed paths and lookalike hosts.

The full browser suite caught a name collision between the ClickUp token
help and the chat controller. Keep the manual status button available
after list discovery. In chat the next step opens the same status editor.

## Crossby 0.96 compatibility

Keep one supported minor series. Crossby 0.96 distinguishes missing executables
from unreadable versions in preflight. Use its static model effort query for
unattended compatibility checks. Interactive selectors still verify the
effective launch arguments because a terminal can adjust an effort.

## Standalone reviews and planning profiles

An incoming PR has no delivery receipt. Today verifies the registration,
observation and GitHub head before requesting a non-posting Magoo preview.
Opening the tool is an explicit handoff. There is no round, approval or post.
Pending review metadata is read on demand through the native CLIs. A run
number is local to a store, and an excluded repository cannot safely show
unattributed history. The tools own their history and worktree associations.

Comitia recipe metadata lets us reject an incompatible plan reviewer before
paying for generation. A profile can vary by checkout. Preserve explicit
panels and require the native check on the exact materials, including with
older Comitia versions that only list names.

**Open Ask in the working checkout.** This supersedes the standalone
read-only chat decision. The user's ordinary Claude or Codex session owns
its conversation, permissions and tools. WADE supplies the chosen folder
and removable page pointers at launch. Tracker changes use the user's
answer to the displayed draft. The page and CLI accept decisions in place.

## Refresh work in place

The current primary checkout sets the project rules for the developer’s
own work, including uncommitted changes. This replaces the earlier setup
approval requirement. External PRs use their base commit. Compare the
material inputs to each decision and carry forward unaffected choices.
Keep an active owner’s lease, the selected destination and operation receipts
when refreshing. Read back a remote change before considering a retry.

## ClickUp user assignment

Match DALE's default of assigning a directly created task to the signed-in
user. An explicit empty selection omits assignment. Use the existing ClickUp
client so `me` resolves with the same credential that writes the task.
Bind the resolved IDs to the preview so an account switch refreshes it.
On update, apply only additions and removals to preserve other assignees.
A group or incomplete list prevents an exact comparison, so leave those
edits to ClickUp. Keep plan publication separate because its approved
bundle has no assignment choice.

## Shorten full CI while keeping every Python version

Run two integration groups per version. The A–J file range took about
half the time in the serial Linux logs. Select the other group by excluding
that same list from normal collection so new files stay covered. Keep the
required Python checks tied to the entire matrix and preserve the verified
release shortcut. Use two isolated Chromium workers. Report per-test times
so changes in runtime and total runner minutes can be checked independently.

Exercise independent reviewer corrections and thread outcomes in batches
on a single PR. Keep the real delivery path for recovery and approval.
For a single inspection, use the private Git directory already returned
with the checkout paths and reject a change to the worktree pointer during
the read. Read the ownership marker every time. Derive a clean commit's
fingerprint from its verified snapshot. Never carry a checkout observation
across an edit, approval or external command that can change the work.

## Show what happened when switching jobs or sharing progress

Keep unsent text in the tab's memory, keyed by job and question ID. A new
question can repeat the same words. Drop the draft as soon as the question
changes or disappears. Keep approvals and terminal input out of that cache.
Hiding the panel detaches its view and leaves the tool running.

A job can finish successfully because the developer declined its launch.
Expose the controller's pending or declined launch separately from job state
so the page and briefing can explain the outcome without interpreting prose.
Only show a pending launch during a live confirmation. Keep approval and
delivery checks independent of these labels.

Describe a non-draft PR as ready for review in the shared Standup projection.
Include known CI failures and requested changes there so the CLI, Today and
the clipboard agree. Keep local check results separate.

## Keep discovery and unfinished work within the selected view

Read task lists independently. Show results in the selected sort order as
they arrive, combine updates in one animation frame and retain identical
rows on reread. A retry belongs to the failed repository in the same view
and generation. A temporary ownership override affects only the loaded
list. Only an explicit Ownership selection updates the personal preference.

Compare pasted PR links with the current view's observed URLs. Never
fetch a pasted link, create a launch target from it or widen the view for
a match. Failed search reads can be retried without losing the query.
Keep creation drafts in tab memory with the registration mark and show
their destination before resuming or discarding. Task-bound plans still
resolve the target through a fresh read.

Keep validation in the settings service. Use the paths it reports to open
the appropriate editor and focus its control. Leave unstructured messages
readable. The initial detection is historical. Current check guidance reads
the unsaved draft without running a command or approving a setting.

## Keep feedback recovery separate from approval

Keep developer-authored feedback in the tab's session storage. Discard it
when the private link changes. Match the registration and PR, then verify
the run, head and thread revision before restoring selections. A restored
selection grants no permission to resolve, reply, request review or launch.
The job still verifies each thread when the developer approves it.

Read small excerpts from regular Git blobs at the PR head, subject to
exclusions. Omit the link for a missing, outdated or unmapped line. Join
historical findings while outcomes already has the visible attempts and
their applicable exclusions. Keep those findings out of CLI statistics.
Magoo has local HTML reports and a command to open one by number. Offer
that command only for the matching repository and completed receipt.

Use the remaining GitHub refresh deadline to verify team membership only
when an open PR asks a team. Compare team node IDs in memory and keep the
result as a display flag. Prefer a direct request over a team request,
then a follow-up on a different head. The existing preview, delivery and
merge checks still require their own evidence.

## Check target compatibility before applying local delivery preferences

Read the settings blob at the selected remote revision. A local configuration
can supply the rules for the author's work, including when the target has
no file. If the target carries a file, require the current schema before
using local rules. A legacy target needs its own committed upgrade. External
PRs continue to use the target's complete configuration.

## Bind unsent work to its context

Keep the verdict filter with the PR and run in tab storage. It changes
visibility only. Recheck selections and leave changed threads unchecked
even when a typed note is still available. Keep new task and plan text
in memory and confirm a switch to an occupied destination.

An empty Ask composer follows page navigation. A question stays with its
original context until the developer switches. The terminal continues to
own its working directory. Quote one bounded excerpt at a time and mark
omissions in the editable text.

## Show excerpt boundaries before a developer edits a question

Set the caret at the start of a newly inserted long quote before Ask takes
focus. Show the excerpt number and omitted portions above the scrolling
field, using the same selection as the quote. Clear this display hint as
soon as the developer edits or replaces the text. The editable omission
markers remain part of the question. The hint stays out of the request.

## Keep feedback headings visible during keyboard navigation

Measure the current feedback bar and its bottom offset on each J or K
keypress. The bar can wrap as counts, filters and viewport width change.
Center a finding in the space above it when possible. For taller findings,
leave enough room at the top for the focus ring so the developer can see
which comment is selected even with a reply open.

## Find AI sessions instead of recording them

Read each tool's own history when a task page opens. A saved list would miss
sessions started by hand and keep IDs after the tool deletes them. The folder
ties a session to its task, and the attempt that launched it names the stage.
In the primary checkout, match the activity records of the same branch, because
that folder holds unrelated work. Continue is one job per delivery or folder, so
two tools never edit the same files and a merge waits for an open session.
