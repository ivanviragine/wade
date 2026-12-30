# WADE v2 architecture

Start with the [command guide](../../README.md#commands-you-run),
[product specification](wade-v2-spec.md) and [implementation decisions](wade-v2-decisions.md).
Paths below are relative to `src/wade/`.

## Entry points and layers

`wade` and `python -m wade` enter `cli/main.py`. The CLI parses arguments
and formats results. Keep network access, state transitions and approvals
in services. Services call Git helpers, tracker providers and Crossby's
public interfaces. Models describe inputs, persisted state and results.
Keep dependencies pointed toward those lower layers. Put prompts and
browser assets in the packaged `templates/` tree.

- Use synchronous service methods. A controller owns its run across calls
  from its writer. The UI starts one process per action and asks in the page.
- Keep raw Git invocations in `git/`. Provider operations go through
  `providers/`. The task provider owns tracker operations. For every tracker,
  `providers/delivery.py` handles GitHub delivery and `providers/published.py`
  reads current PR checks and reviews. Use `git/checkout.py` for the same
  canonical repository identity on reads and before a push. Use
  `is_github_repository` on the normalized host/owner/name when inferring
  a GitHub tracker or adding GitHub coverage.
- Parse and validate structured results before using them. Treat provider
  content, user files, titles and agent responses as data.
- Use `utils/safe_state.py` and `utils/filelock.py` for shared files.
  Recheck identity and expected state under the relevant lock before a write.

## Where state lives

| Data | Location and authority |
| --- | --- |
| Delivery rules | Pinned target commit, or a matching setup approval when the target has no file |
| Task, PR, reviews and CI | Their provider. Refresh before an action that depends on them |
| Personal registrations, links, observations and cached views | Local files in `~/.wade/personal/` |
| Plan and delivery state | Under `.wade/` in Git's common directory, shared by linked checkouts |
| Work in progress | The actual checkout, index, branch and commits. Keep its files until explicit cleanup |
| Knowledge | Committed prose, source evidence and tracked receipts. Pending observations live in shared Git metadata |
| Token usage | Per-attempt records and Crossby history. Missing measurements stay unknown |

A daily observation can link a task to its PR. It never satisfies a review
or authorizes a status update. A checkpoint does not back up file contents.
Separate clones have separate local state.

## Configuration and selection

Use `models/recipe.py` and `config/recipes.py` for the strict `version: 3`
schema. `check-config` validates the local file. A successful check grants
no permission to run it. `services/project_setup.py` handles setup approval
and base selection. `services/delivery_preview.py` joins the task, target,
requirements, recipe and tool capabilities before launch.

The CLI and personal skill use `services/preferences.py` to propose a
JSON merge patch against the local file. The private preview in Git's
common directory binds the origin, checkout and file revision to the
complete proposed YAML. Preserve comments through a round-trip edit,
verify the result with the normal parser, and show the full file again
for terminal approval. Also check for conflicting edits after the prompt.
ClickUp discovery reads the selected hierarchy level on demand and
returns only names, scoped identifiers and status types.

`services/user_defaults.py` reads `~/.wade/config.yml` and the primary
checkout's ignored `.wade.local.yml`. The local assistant overrides the
default delivery tool. The global assistant fills an absent default. Resolve
this for a draft or pinned target, preserving the original bytes and digest.
Only `project_setup.propose` seeds fresh drafts with starter mappings and
reviewers. Both private layers participate in preview freshness. The CLI
and a settings job confirm a specific file and recheck the revision under
a lock. Git ignore checks and local exclude updates live in `git/checkout.py`.

The primary checkout's committed preference and the approved initial setup
can select a branch. `git/delivery.py` verifies the advertised branch and
reads the config blob at its pinned commit. Only an absent file can use
the digest approved at setup, and only until that branch first contains a
config. Keep its branch selection separate from permission to run the draft.
Keep the verifier, method references and
target revision together when preparing the worktree. Never resolve methods
from an untrusted candidate.

The preview carries the provider-scoped task, current brief digest, accepted
plan when available, selected model tiers, review choices, checks and limits.
The plan service supplies an accepted plan. A heading in an issue alone
cannot establish acceptance. A preview grants no permission to act.

## Task identity and references

Preserve exact IDs. Use `models/task.py` for tracking, dependency and
task-body references and `utils/task_identity.py` for branch and path tokens.
Keep the provider scope in `TaskKey` and the GitHub repository in
`PullRequestKey`. A bare number always selects a task. `--pr` searches for
a verified PR link, including for a taskless local checkpoint.

`services/project_tasks.py` handles standalone list, read, create, update
and dependency inspection. Use the primary checkout's confirmed configuration,
including when invoked in a linked checkout. Scope GitHub requests to the
repository on origin. Check ClickUp's workspace, native ID and list. A shared
Markdown file resolves from the primary checkout. Preserve unrelated bytes
and validate the result before replacing owned sections. Use the structural
scanner in `utils/markdown.py` for managed Markdown.

A suggested task move goes through `services/task_status.py`. Refresh the
current provider state, eligibility and intended result before writing. Read
the result back. A non-default target uses a reference in the PR. Only a
verified merge of the intended work can support the separately authorized
completion of that task. Keep the parent open.

## Personal work

`services/registration.py` and `services/personal.py` own setup and filters.
`hooks/activity.py` parses Crossby's host events without loading the CLI.
`services/observer.py` accepts local evidence only for registered checkouts.
The installer and observer use the same GitHub tool pattern for MCP and
the Codex connector. A successful action requests a refresh. Only a fresh
provider read establishes the PR state.
`services/associations.py` keeps verified links separate from possible matches.
The [personal commands](skills-system.md#personal-commands) use this same
installation and command layer.

### Repository groups

`cli/project.py` manages the developer's personal projects. `services/repo_groups.py`
stores membership by Git common directory in `~/.wade/personal/projects.json`
and resolves current aliases through the registration list. A repository can
belong to several groups. Each registration keeps its own tracker and permissions.
These groups are independent of [GitHub Projects boards](#github-projects-v2-commands).

`cli/scopes.py` accepts one repository (`--repo`) or one group (`--project`).
Resolve `none` to ungrouped repositories. Keep an empty selection empty.
For a task read within a group, pass one member's alias. The older `project`
field on a daily observation identifies that repository.

### Ask WADE

`services/ask.py` projects the first twelve `daily.collect` actions into
an advisory briefing. Keep the original order, source timestamps, partial
coverage and number omitted. Matching a task uses the action's exact work
index. The assistant can use the existing daily views and explicit personal
tracker reads to answer follow-ups. `project_tasks.project` verifies the
registered primary checkout for `--repo` before using that connection.
Unscoped task reads and delivery retain their project settings.

For individual ClickUp tasks, `project_tasks` resolves `me` through the project
tracker. A creation preview covers the requested selectors and their resolved
user IDs. The Tasks job takes assignment edits from private material for a
server-selected task. It asks for approval of the before and after lists,
rechecks the task under the status lock, writes the difference and verifies
the resulting membership. The browser keeps its choices outside the AI draft.

`wade config ask` stores a validated tool choice in
`~/.wade/personal/ask.json`. Without that file it reads `oracle.json`, from
before the rename. Only an interactive Crossby adapter that
accepts an initial message can host a standalone conversation. Resolve
`--repo .` before launch. The page asks through `/api/ask` and
`services/cockpit_ask.py`. Saving a choice or opening a terminal session is a
job under `~/.wade/delivery/jobs/`, with a command as the fallback. A page
started with `--repo` lists only the conversations about that repository. The
job opens `services/ask_session.py` in its terminal, which refuses any
other parent process. The existing
assistant can use the same skill with no new session. See the
[personal commands](skills-system.md#personal-commands).

The native drawer sends one bounded turn to `/api/chat` on an attended,
online server. `services/ask_chat.py` reuses the filtered local and
cached daily view. It removes the cache-only read's offline marker. It
can report the last online failure for the same source, registration,
exclusions, tracker and observation time. Daily reads start independent
provider clocks after local inspection. `daily_sources.refresh_seconds`
checks the environment, then private checkout and global limits. Shared
settings cannot control provider deadlines. Chat offers the model one optional lookup through
`project_tasks` and supplies the result in a second call. The Tasks page
uses its project tracker. Other pages use the personal queue. Match
reference indices to WADE's own work addresses. Every model call uses
a fresh temporary workspace, the read-only Crossby request, a required
response schema and metadata-only usage accounting. A stop addresses one
turn. Leaving the tab sends a best-effort stop. A busy response lets another
tab stop the same turn without seeing any part of that conversation. Chat
does not log or persist the transcript in WADE.

Each turn also carries account limits and the tools behind each recipe, so
advice about a tool can name a recipe to choose. `services/account_limits.py`
is the one reader of Crossby's `read_account_usage`. The server keeps its last
reading, and a turn accepts one up to five minutes old. It sends tool names,
percentages and reset times, and leaves out plans, charges and provider IDs. The
installed skill runs `crossby usage --json` from the same environment as WADE.

`services/usage_alerts.py` compares the same readings with the level saved in
`~/.wade/personal/usage-alerts.json`. The server's loop starts a check every
five minutes in its own thread, and only when a level is set. The file records
each warning until its limit resets, under a lock, so two open pages send one
notification. Save before notifying. The server that found a warning retries it
at the next check if this desktop refuses the notification. Each warning keeps
the time it started, so a dismissal in a tab hides that one and not the next one
about the same limit. `/api/jobs` carries the current warnings,
which saves the page another request. `utils/desktop.py` passes text to
`osascript` or `notify-send` as arguments, never inside a script.

The tab holds a proposed `TaskDraft`. Review uses the same Tasks job,
facts, question and readback as manual creation, even over a running
terminal. The separate public WADE bug form opens only on a developer
click. An assistant in a coding tool uses `task create --preview` followed
by a conversational decision. The registration confirmation covers this
trust for the named project. Older registrations need an explicit
`--chat-tasks` or the corresponding setting. The preview binds the normalized task fields
to the registration, project tracker, destination and exclusions. Keep
only its digest and expiry on disk and verify the repeated fields. Replace
the previous preview for that project under the same lock used to consume
it. Consume the exact ID before the provider call so a lost response cannot
replay it. The host is responsible for collecting the developer's yes.

### Activity and status

`start` records intent on the same local association as `link`. It returns
the matching daily work item and never launches a delivery. A fresh observation
can pin the PR identity, head and base before the checkout switches branches.
Use the task link time to separate earlier merges and closures on a reused
branch. Confirm earlier PRs before retiring their task links. A parked
checkpoint keeps its previous PR for resume, keyed by its save time, even
if a replacement reuses the same commit. A new park uses the current link.
Refreshing status never rewrites the checkpoint.
Only a verified, unambiguous link predating a complete merge can support
personal closure. A managed run still requires its own coverage proof.

`services/status_hints.py` stores the last observed transition and explicit
declines. `services/reminders.py` keeps branch counters and session cooldowns
locally. Crossby formats immediate context or one Stop follow-up. The skill
refreshes the evidence and handles the conversation. The hooks never call a
provider. `task update --status`, `task move` and `task close` accept
`--apply` as a conversational decision. They share the terminal path's
revalidation, task lock and readback. Outside these moves and the single-use
task preview, approvals stay in
`services/approval.py`.

`daily_views.status_event` identifies observed work. `config/status.py`
validates the project's event destinations and maps native names.
`daily_views.transition` checks eligibility. A named
handoff on merge requires the same head, scope and ancestry checks as
closure. It can leave the task open. Only a confirmed project file enables
personal automation, and only through start or one explicit task sync.
Direct corrections are limited to verified open choices on the task's own
configured list. A launch approval records each selected event and status
separately. A later draft or ready event can consume an unspent approval
through a sync pinned to that PR. It uses the same write receipt as the
controller. Feedback, extra work, base updates and CI repairs on a published
PR start a new run. `task_status.follow_up` checks the same tracker and
task identity and offers only unspent automatic choices from the prior
launch, excluding `started`. The new launch must approve them again.
Explicit GitHub merge policies use references so that a closing
keyword cannot supersede the policy.

### Local continuity

`cli/continuity.py` exposes `park` and `resume`. For “here” the skill uses
`resume --repo . --json`. The path confines selection to this checkout and
JSON keeps inspection separate from continuing a managed run. The managed
view reports writer and controller liveness separately. It shows a parked
step only for a matching delivery, checkout and task. The saved commit and
time distinguish that step from the controller's next action. A failed
checkpoint read adds a notice without hiding the run. After publication,
a matching checkout at the delivered commit can still save a PR handoff. `--offline` also
suppresses discovery on a PR miss. The service in
`services/continuity.py` matches the checkout and verified task or PR, then
compares saved and current facts. `git/checkout.py` reads Git's NUL-delimited
porcelain output with optional index writes disabled. A changed path is evidence
of working state. It cannot validate a check, establish authorship or prove
that two file versions are identical.

`models/continuity.py` separates provider-scoped task IDs from repository-scoped
PR numbers. The personal checkpoint store uses the existing atomic state helpers
under the user's home directory. Managed run evidence stays with the repository.
After a missed PR lookup, `daily.discover_pr` can refresh the selected registered
project for an unlinked checkpoint. The GitHub query includes the requested PR
alongside the recent page. The same identity and exclusion checks apply as in
`status`. Recheck the handoff after the provider read. A later handoff on a
reused branch can belong to separate work. A verified link works offline on
the next lookup. Offline misses stop before draft visibility checks, which
can read the remote base and tracker.

`services/daily.py` combines local sources and bounded provider reads.
The GitHub feed caches `PullFact.node_id`. Match it to the delivery's
confirmed PR ID before attributing a merge or review to that delivery.
Keep coverage, cached times and failures visible. A GitHub page limit is a gap
only when it can hide something from the viewed day or an open PR. `status`, `today`,
`standup` and `services/cockpit.py` reuse the same evidence. Use
`daily_views.ended_earlier` for the current queue only. Keep the full observation
available for search, status and dated reports. Use
`services/time_planning.py` for calendar and quota constraints. Join
outcomes and usage in `services/outcomes.py` and `services/statistics.py`.

For the cockpit's Standup panel and page, resolve the selected alias against
the current view before reading its local evidence. `cockpit.standup` groups
that repository's work and finds its last working day independently. Reuse
the result for display and copying only within the same refresh and selection.
`visits.Log` records which repositories the developer acknowledged for this
absence. A new break starts with no acknowledgments.

## Planning and delivery

`services/delivery/` owns the managed workflow. Start with
[workflow boundaries](workflows-and-skills.md) for the handoff between
planning, writing, checks and the three review stages.

- `records.py` stores typed state and coordinates controller ownership.
  `preparation.py` and `git/candidate.py` bind the selected checkout to
  the preview and approved method text. New delivery checkouts get an ID in
  their own Git admin directory under `.wade/checkout`. A follow-up on the
  same checkout retains that ID. Git removes it with the worktree.
- `controller.py` accepts a submission from the current writer, drives
  `flow.py` and retains the result across caller timeouts. `verification.py`
  checks the candidate against the approved verifier.
- `publication.py`, `feedback.py`, `coordination.py` and `merging.py`
  separate publishing a head, correcting it, requesting PR reviews and
  verifying merge or cleanup. Use `Run.matches_pr` to match the stored GitHub
  node ID before joining a live PR to a delivery. A changed head keeps the
  PR's review history. A different node at the same address starts separately.
  Review suggestions and requests compare the same delivered head and target.
- `services/project_views.py` lists actual Git worktrees. Git subprocesses
  use `git/repo.py`’s `git_environment()` to drop inherited checkout variables
  that can point to a different repository. Navigation never
  guesses from a substring. Removal reuses the same checks and separate
  confirmation as merge cleanup.

## Local cockpit

`services/cockpit_server.py` serves the packaged files in `templates/cockpit/`
and the shared `assets/wade.png` logo. The header and tab icon work offline.
Use `services/cockpit_actions.py` to validate choices in the current view,
then start a job. For an explicit status action, pass the displayed task and
evidence to `task_status`. Reread the current tracker and PR before a move.
Expire the view after a change. A refresh keeps the last view until the new one
is ready, so another tab can go on working. Keep private links, user content
and full responses out of logs.

`api.js` removes the private fragment before loading the view. For reloads,
Web Crypto encrypts the bearer with AES-GCM and a fresh 96-bit IV. Only
the IV and ciphertext go into the tab's session storage. IndexedDB holds
a non-extractable wrapping key for the origin. That key can outlive the
server, which generates a new bearer on each launch. A fresh tab with
the visible address has no ciphertext. If storage is unavailable the
original link still works in memory. This keeps the bearer out of plain
text in storage. Anyone controlling the browser profile or running code
in that origin remains trusted. The server checks the origin and bearer
on each API call.

`wade ui --project NAME` selects an initial view that the developer can
change. `wade ui --repo ALIAS` limits the server to one registration.
`services/cockpit_projects.py` checks that a project list and a reading
cover the same registrations. Use the filtered cards in `state.js` so a
shared task shows only the selected repositories' PRs and checkouts.
Handle an unknown saved view like a deleted project. Keep the selection
empty until the developer chooses another view.
`services/new_repositories.py` discovers candidates on request. The batch
preview and approval cover the chosen repositories, group and personal
settings, including when the developer finishes in a terminal.

`services/cockpit_settings.py` resolves the project server-side from the
requested scope. An unscoped launch also offers the primary checkout of
the current directory. `templates/cockpit/settings.js` keeps a draft in
the tab and sends a revision and a merge patch through `preferences`.
Only an explicit lookup can read tracker choices. Offline mode skips
lookups. The browser can supply a temporary ClickUp token for the fixed
directory endpoint. The token is excluded from serialization and never
enters a settings patch. Only the default or a previously approved
environment key can select a stored credential. Settings and
registration changes run as jobs too, even offline or before a checkout is
registered. The job rechecks the checkout and shows the exact change beside
its question. An unattended server offers a command pinned to the
installation and path.

`services/ai_choices.py` is the only source of the models and efforts a
selector offers, on every page. It reads Crossby's registry and asks each
adapter which efforts a model keeps, so a level that a launch would swap or
drop is not offered. `templates/cockpit/ai.js` draws the tool, model and
effort fields from that answer. Other listed values use `combo` in `dom.js`,
which always allows an unlisted one. Branches come from local refs. Comitia
names its own recipes; Magoo cannot, so its profile is typed.

The recipe builder draws a recipe and never decides one. `services/recipe_builder.py`
merges the tab's draft in memory through `preferences.draft`. A drawing
or copy ignores unfinished tracker changes. The shared resolver can return
a diagram with an unassigned PR review. `resolve_recipe` refuses that launch.
Setup, confirmation and `check-config` check automatic review requirements
while inspection stays available to repair old files.
`services/delivery/workflow.py` names the stages
and the ways back in engine order. Add a stage or a repair path there when the
engine gains one. If the resolver refuses a recipe, the page shows the reason and
the bare stages. A way back names the stage that takes over in `to`, and
`templates/cockpit/graph.js` draws it as an edge. That module measures the nodes
the styles placed, so a new stage needs a grid cell in `settings.css` and an icon
there, not coordinates. `copy_recipe` writes down only what a new name would otherwise
lose from its source. A task preview passes the draft to `delivery_preview.preview`,
which keeps the tracker, exclusions and base of the approved settings. It also
passes the rules and tracker of the page's own task list, so a preview never shows
what that list withholds. Both are checked before the first read and again after
it, including when the read is refused, because a refusal can quote requirements.
A ClickUp ID reaches the whole workspace, so its task must also be in the list
the page shows. These reads run outside the page's lock, three at a time. A draft
is never stored or trusted by any of them.

A job is one browser action in its own process, so it outlives the page and
the server. `services/jobs.py` holds both sides.

| Side | Writes | Reads |
| --- | --- | --- |
| Server and `wade jobs` | The first record. Then an answer, stop or finish request | The record, lock and private terminal ticket |
| `services/job_worker.py` | The record, its lock, the ticket and a private log | Requests |

Files live in the Git common directory under `.wade/delivery/jobs`,
`job-requests` and `job-terminals`. The next start deletes jobs that ended
over a week ago. A lock beside the record marks a live job. The kernel
releases it on any exit, and a read-only sandbox can check it. Launches and
answers lock there too, since two servers can use different temp folders.
Other short locks stay in the temp folder because a sandboxed `wade submit`
can write there.

`job_views.py` applies current exclusions on every read. An excluded action
shows only that it runs and how to stop it. A server without a developer at
its terminal can do no more than that for any action. Finish and terminal
requests carry the session ID from the page.

`Run.job` and `PlanRun.job` link delivery work to the job that owns it.
`records.save` clears the link with the controller. Give later fields on these
models a default and `exclude_if=unset`, so an earlier v2 build can still read
a record that does not use them.
`records.controller_alive` needs a live PID and, for a job, its lock.
A pending delivery decision stays in the run. `services/job_views.py` shows
it as a question and answers it through `handoff.decide`, like `wade resume`.
Other prompts wait in the job. An explicit stop raises `jobs.Stopped`, which
unwinds like Ctrl+C and marks the open attempt cancelled. A killed job shows
as interrupted, and its work resumes from the saved run.

A task page shows `delivery/steps.py`, which turns a run, its PR and the open
blockers into stages. A check or review counts only for the current commit
and base. `/api/guide` reads one PR outside the view lock, so a slow GitHub
cannot hold up another tab. It reuses `coordination.lookup`, `verify` and
`merging.blockers`. The full merge preview also fetches the target, so it
stays in the merge job. The page repeats this read every 45 seconds while it
is visible and something still blocks the merge, or GitHub did not answer. Each
read applies the current exclusions, which can be newer than the view. It also
returns the same `daily_views.actions` as Today, the headline from
`steps.headline`, and the files the delivery changed from local Git, without
excluded paths.

Today's rows use `steps.overview`, which builds the same stages from the saved
run and the daily `PullFact`, without another request. `services/standing.py`
picks the group of each card. Give a new reason in `daily_views.actions` an
`ActionKind`, and add it to `standing._YOURS` if only the developer can clear it.

A card's `key` comes from its task, then its PR, then its checkout. `aliases`
keeps the earlier addresses, so a page and its running action survive a new
link or PR.

`/api/feedback` reads one PR's threads and saved findings the same way. A
click sends the head and each finding's revision, never its text. The job
reads the PR again and refuses if any of them changed. The endpoint reads the
PR saved on the run, never the checkout's current origin. `Click.follow_up` is
the only free text or selection the page can send with an action. `select`
checks that it fits the control. `jobs.launch` joins a second click on the
same action. It refuses a different action or follow-up on that PR, because
the open question is about something else. Start and Resume still join
whichever action owns the run. `controller._taken` reports a follow-up that
lost its claim to another delivery, which never saw these instructions.

`publication._readiness` compares a draft PR with the state its approval
covered. A PR that became a draft since then needs a new decision before WADE
marks it ready. The answer ends once the PR is seen ready again. `authorize` names the promotion when the PR was already a draft.

`Run.update_only` marks a run that only merges its base. It skips the writer,
goes straight to closing and refuses a draft PR, including one that changed
during the review. A conflict parks it, and the next resume asks before opening
the writer. A failed check or review opens the writer for a repair, as the
launch question says.

`services/delivery/plan_session.py` holds the rules for starting, resuming and
publishing a plan. `wade plan` and the page both build a `PlanOrder` and call
it, and `summary.plan_facts` describes it for both. `services/cockpit_plans.py`
answers `/api/plans` outside the view lock. Reading a list stays local. A
title waits until the page can check a ClickUp task against your exclusions.
`delivery_preview.plan_visible` applies them to every task in a plan,
including those created moments ago.

A change names the version on screen, and both the request and its job refuse
an older one. The browser sends the full text of each member. The server
rebuilds the bundle from the saved plan, so an edit cannot add, drop or
rename a member. Pasted text can be larger than a job record. `PlanOperation`
keeps only its digest, and the job reads the text from a private file beside
its other requests. `require_confirmation` makes a page ask before it
publishes, even with a saved `--publish-up-to` permission.

`/api/tasks` reads a repository's tracker, and `/api/launch` prepares a start
or an adoption. Both run outside the view lock. A page cannot name a launch
target by itself. `cockpit_targets.Offered` keeps the registration and the
exact task key behind each ID it hands out, and `pick` also accepts a control
from Today. Every use checks the registration and exclusions again.

`launch_options` resolves the recipe, status updates and reviewers for
`wade implement --edit` and the page. A `LaunchChoice` without `moves` keeps
the project's automatic updates, and an empty list keeps none. The job resolves
the offer again and stops if a chosen item is gone.

For existing work, `AdoptionView.seen` covers the commits, files, base and task
on screen. The request and the job each inspect the source again and refuse a
different digest. Creating the task and starting the delivery stay two
questions. A new task's text travels like a plan's, in a private file named by
its digest. `jobs.created` records the new key before anything else can fail,
so the page opens that task instead of offering to create it twice.

The page uses ES modules without a build step. `dom.js` builds plain-text
nodes, `api.js` holds the key and `state.js` the last reading. `app.js`
follows the address, such as `#/work/KEY`, `#/plan/ALIAS/ID` or
`#/task/ALIAS/ID`. The server makes the work keys. The page encodes a tracker's
ID, because it can hold a slash, and drops any other fragment.
`today.js`, `work.js`, `tasks.js`, `plans.js`, `usage.js` and `settings.js`
render their respective pages. `evidence.js` serves Standup and Sources.
`scope.js` provides the view selector. `projects.js` and `add.js` manage groups
and registration. `launch.js` has the forms that start work, `jobs.js` watches
running actions from local files, and `terminal.js` embeds a Crossby terminal.
`place.js` keeps the scroll position and focus of each history entry. Use
`opener` from `state.js` for a row that opens a page, so Back can find it.

`services/cockpit.py` projects attempt metadata from the same filtered
`outcomes.collect` result as the review reports. Only current cards receive
per-run breakdowns. Count each available invocation counter separately and
show cumulative sessions individually. The authenticated `/api/accounts`
action uses Crossby's `read_account_usage` for its supported tools, without
browser-selected arguments. A separate lock allows one online probe at a time
without holding up delivery actions. The browser checks on entry to Usage
and schedules the next check one minute after the previous request finishes.
Leave the timer stopped when paused, offline, on another page or in a hidden
tab. The alert check and the chat have their own schedule. Reuse an in-flight read across renders. On error, label any previous
readings with their last successful check time. A full dashboard refresh
discards cached readings. Keep provider identities out of the display models.

`services/delivery/terminal.py` uses Crossby's public terminal API for
interactive writers on PTY hosts. Check the live owner and child on each
attachment. A reload, multiple tabs or a stale link cannot create a second
writer. In a job, `terminal.converse` also runs the planner and Comitia this
way, without a console to mirror. Only the job then offers the writer's
terminal, so an unattended page cannot attach through Today. In the CLI, for
redirected input or output and hosts without PTYs, start the ordinary child
and offer checkpoint recovery. Choose the launch path once.
See [browser attachment tests](testing.md#test-browser-attachment).

## GitHub Projects v2 commands

`cli/board.py` exposes items/rank/pick/sync as thin parsers/renderers. The
earlier names under `wade project` stay as hidden aliases.
`services/project_service.py` resolves the optional top-level `github_projects`
configuration and schema, evaluates deterministic fixed-bound scoring/filtering,
counts the complete WIP pool before candidate filters, and orchestrates explicit
numeric write-back. `models/project.py` contains typed settings and operation results. Use
`config/recipes.py` to parse the optional section. Omission of a WIP limit
must survive saving and reloading a run.

For a project-owned single-select column, `provider.status_board` opts a
GitHub tracker into `services/board_status.py`. Resolve that field on the
origin host. Look up non-archived cards through the visible issues in
batches within the daily deadline. Keep the issue's native state and
board label separate. Never cache write authority. A missing card or
choice disables the move. Recheck the project, issue, card, field and
option IDs on readback, including after a timeout. Use the shared
`task_status` path for authorization and receipts. Only the merged
action can use issue closure.

`providers/github_projects.py` is separate from AbstractTaskProvider and is
constructed directly by the service. It owns explicit cwd/hostname gh transport,
JSON stdin variables, bounded independent fields/items/fieldValues/content
pagination, safe errors and one-number mutations. Field schemas retain the
required Boolean `isIssueField`. Sync rejects issue-backed or unknown output
ownership before planning any write, even for unset numeric outputs. Label/assignee field values
are not GraphQL nodes. Complete underlying content connections supply these
values instead of assuming a value-node cursor. Unfetched connections have
explicit completeness flags. Unknown selected unions and malformed pagination
fail, and observed inaccessible content cannot imply available WIP capacity.

Read/default sync never mutates. Apply alone performs full baseline refresh,
affected-item drift checks and sequential readback-verified numeric updates.
See the [board configuration and commands](../guide.md#github-projects-v2)
for scoring, visibility and partial failures.

## Related contracts

- [Knowledge](knowledge.md) covers proposals, proof and publication.
- [Extending WADE](extending.md) lists change boundaries.
- [Testing](testing.md) covers local, installed and CI lanes.
- [Releases](releases.md) describes the independent release process.
