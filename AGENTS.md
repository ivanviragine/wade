# AGENTS.md

## Project overview

WADE is a Python CLI for daily work across coding tools, planning and reviewed
GitHub delivery. This file governs development of WADE itself. The project
uses the checked-in `.wade.yml` and follows the repository default branch
(`main`). Follow the instructions supplied with an active WADE run when present.

Use a dedicated clone. Run `uv sync --locked --all-extras`, then
`.venv/bin/wade check-config` and `.venv/bin/wade implement <id> --preview`.
Check the target in the preview. For work on a shared integration branch,
pass `--base <branch>` to both preview and launch. Keep the released
installation separate. See the [delivery map](docs/dev/wade-v2-delivery.md)
for the original acceptance scenarios and record design choices in the
[decision log](docs/dev/wade-v2-decisions.md).

## Terminology

- **WADE repository** means this source tree, including `src/wade`, `templates`, `scripts` and `tests`.
- **Target project** means a repository adopting WADE. Its primary checkout owns project setup and tracker preferences.
- **Registered checkout** means a project connected for personal activity. It can exist without delivery settings or a managed run.
- **Run** means one managed attempt and its durable evidence. A run may own a linked Git worktree. A local checkpoint can exist with no run.

Edit shipped templates in this repository. Never edit an installed personal
skill, a host's settings or another checkout's session output as a source change.
Project setup, personal registration and delivery are separate operations.

## Commands

> **AI agents: always run the scripts below — never improvise raw `uv run pytest` / `mypy` / `ruff` calls.**

| Script | Purpose |
|--------|---------|
| `./scripts/test.sh` | Default suite, excluding live and browser tests |
| `./scripts/test.sh tests/unit/` | Unit tests only |
| `./scripts/test-browser.sh` | Drive `wade ui` in Chromium with stand-in tools |
| `./scripts/test-e2e.sh` | Deterministic E2E contract tests (host lane) |
| `./scripts/test-e2e-docker.sh` | Deterministic E2E contract tests in Docker (CI-equivalent) |
| `./scripts/check.sh` | Lint + type-check (both) |
| `./scripts/check.sh --lint` | Lint + format check only |
| `./scripts/check.sh --types` | Type check (strict mypy) only |
| `./scripts/fmt.sh` | Auto-format source in-place |
| `./scripts/check-all.sh` | Release metadata, the default suite, lint, format and strict types |
| `./scripts/check-package.sh` | Build, inspect source/template assets, and clean-install both distributions |
| `./scripts/test-concurrency.sh` | Real Git and state contention tests |

Use `uv sync --locked --all-extras` for development. Run only the repository
scripts for tests, lint, formatting and types. Keep live tracker credentials
and the developer's real host settings out of deterministic tests.

Merges to the default branch maintain one pending Release Please PR. Its reviewed merge is
approval to ship. The App tags that commit. `publish.yml` verifies PR checks
against the tag's Git tree or runs the full gate, builds and publishes the
exact artifacts, verifies public PyPI hashes and a clean install, then
publishes the GitHub notes. Release Please synchronizes `pyproject.toml`,
`__version__`, `uv.lock`, its manifest and the changelog. Never edit versions as
an ordinary manual bump. Legacy local release/version hooks are retired.
Follow [`docs/dev/releases.md`](docs/dev/releases.md). Keep the synthetic
merge SHA in the CI run name for `scripts/ci_reuse.py`. Only verified version
edits on a tested base qualify for shorter release PR checks. Standalone release
preflight helpers use the standard library before dependency synchronization;
WADE runtime/service code keeps the architecture and model rules below.

## Architecture

```
CLI Layer      ->  can import: services, models, config, logging, ui
Service Layer  ->  can import: providers, crossby (AI tool adapters), git, models, config, logging
Provider Layer ->  can import: models, config, logging  (NO service imports)
Git Layer      ->  can import: models, config, logging  (NO service imports)
Models Layer   ->  can import: nothing (leaf dependency)
```

No circular dependencies. Models are pure data. Services orchestrate. **Never import a higher layer from a lower layer.**

Keep Typer dispatch thin. Model inputs and persisted state with Pydantic.
Use synchronous services for Git, network and filesystem operations. Use
deterministic code for state transitions, matching, approval, retries,
worktree lifecycle and publication. Agents interpret evidence and propose
changes. Store AI prompts in `templates/prompts/`. CLI, cockpit and skill
entry points must reuse service checks and the same operator decisions.

AI tool adapters, provider flags, native output and usage belong in Crossby.
Use public contracts and typed results. Adopt a dependency change with a
matching `uv.lock` and `tests/unit/test_skills/test_crossby_contract.py`.
WADE owns its task, method, review and delivery receipts. Usage cannot
certify review. Keep packages usable from an installed wheel and sdist.

`services/insights.py` explains visible receipts for stats, Usage and Ask.
Keep estimates separate from evidence and exclude raw attempt links from
public JSON. Revalidate registrations for chat lookups. The owner activity
view overlaps panel totals and cannot supply a task association.

### Identity and evidence

- **Task IDs are exact strings**: never `int()`, case-fold, or substring-match a provider task ID. Branch/path identity goes through `utils/task_identity.py` (`idv1_` codec), which also rejects anchored path IDs (absolute, `./`, `../`, `~/`) reserved for plan-file targets. Task-body references go through `models/task.py` (`format_task_ref`/`parse_task_refs`), and PR references through `TaskReference` built from the configured provider — only GitHub tasks get `#N`/closing keywords. See `docs/dev/architecture.md` ("Task identity and references").

Use `utils/markdown.py` to preserve unrelated Markdown and fenced examples
when updating owned sections. Validate proposed output before writing.
Keep Git operations in `git/` and safe state helpers in `utils/`. Use
`git.repo.git_environment()` to leave an invoking hook’s checkout behind. Never
clean up on diff similarity, branch disappearance or an issue status alone.
Revalidate the exact checkout, head, origin, target and merge evidence. Check
the checkout ID stored in the worktree’s private Git directory before reusing
its task association. Keep user files, checkpoints and incomplete recovery
evidence on any uncertainty.

**Knowledge authority** lives in typed append-only receipts and committed Git
snapshots. Main/detached/bounded workers observe via ignored Git-common-dir
owner-bound proposals. Never drain generic main feedback into a worktree.
Acceptance requires original parent/task/content proof and grants no correctness.
Keep assessment, publication, usefulness and historical relationships separate.
Pure knowledge parsers/folds in `utils/knowledge_file.py` and
`utils/knowledge_events.py` may import leaf models, never services. Git proof
queries stay in `git/knowledge.py`. In delivery worktrees,
`services/knowledge_settings.py` resolves the approved snapshot for the
current run or plan. It supplies proposal identity only. Only the operator
in a parked task checkout can accept a matching observation. Recheck the
owner after confirmation under the delivery claim lock. Acceptance leaves a
local edit for normal closing. A fresh assessment naming that proposal
also requires its receipt in the checkout. The default branch
determines publication, even when delivery targets a shared integration branch.
See `docs/dev/knowledge.md`.

### Projects

A project in the product is a named group of registered repositories. In code it
is a `Group` in `models/repo_groups.py`, because `project` in models, JSON and
`.wade.yml` is the older name for one repository. `services/repo_groups.py`
owns `~/.wade/personal/projects.json` and `covered(scope)`, the only place that
turns a scope into registrations. An unknown or empty scope never widens to all
of them. Membership uses the Git directory and grants nothing. Never read a
tracker, recipe, exclusion or permission from a project. Take the projects lock
inside the registry's, never the other way round.

On the page, `templates/cockpit/state.js` owns the current view and `scope.js`
the switcher. Requests name it as `group`, or as `project` or `repo` for one
repository. Every page has to follow it, and
`test_nothing_of_another_repository_shows_on_any_page` walks them all. Take work
from `cards()` or `cardFor(key)`. They cut a shared task down to the PRs,
checkouts and controls of the view. `state.data.cards` and `wholeCard` still have
the parts of other repositories. Use `belongs(job)` to check an action's scope
and registration marks. A shared task keeps the observations from each reader.
The WADE check verifies freshness for the observation it actually sends.
`scoped()` adds the mark of the members to a project's ID. Always
send that one, because the server then refuses a project that has changed.
`markOf()` does it for one repository. Never combine projects and work from two
readings unless their `registered` marks are equal.
`services/new_repositories.py` finds and registers several at once. Read no file
of a repository there before the developer picked it. Browser and terminal batch
registration share the approval and publication path. Each validation phase
shares one absolute Git deadline, with a new budget after approval.

### GitHub Projects v2

`project_service.py` directly composes the separate `GitHubProjectsProvider`.
Projects operations are not AbstractTaskProvider methods. Pure `models/project.py`
models define the optional top-level `github_projects` settings and typed results.
Keep project identity, project-item ID, content ID and qualified repository/task
identity distinct. Reads and default sync never write. For version 3 settings
`sync --apply` previews the actual numeric changes for operator confirmation
before refreshing the baseline and checking each write and readback.
Standalone task commands use `services/project_tasks.py` and the primary
checkout's committed or init-approved tracker. Explicit `--repo` on list,
read and deps uses the registration's personal tracker and exclusions.
Keep that choice separate from delivery and edits. Resolve ClickUp assignees
against the project tracker in `project_tasks`. Bind the user IDs to creation
previews and verify membership after writes. Assignment updates always require
attended approval. Keep declared dependency
checks read-only. Use `task_status` separately for verified status changes.
The optional GitHub tracker `status_board` goes through `board_status`.
Keep its existing single-select card separate from issue closure and
numeric sync. Verify project, card, issue, field and choice on readback.

### Delivery and personal workflows

The assistant has no name or face of its own. It answers as WADE, and each
answer names the AI tool behind it. Keep reading what was saved under the
earlier name, Oracle.
`wade ask` uses `services/ask.py` for a compact daily view, personal tool
selection and interactive Crossby launch. Keep `ask --json` independent
of AI tools. Use `templates/personal/ask.md` for both the installed
shortcut and standalone prompt. Keep questions and project-specific
facts out of the shared workspace files. The browser launches a terminal and saves
preferences as jobs through `services/cockpit_ask.py`. Their records stay
in the developer's home, because a conversation belongs to no repository.
Native browser chat uses `services/ask_chat.py` and Crossby's structured
read-only calls in temporary directories. Keep the transcript in the tab.
For an attached worktree, resolve the selected live row from scoped Today
data in `services/ask_worktree.py`. Verify the checkout and exclusions before
each call. Send bounded evidence through WADE and keep the tool out of the
checkout. Use the same repository's local rows for task progress in Tasks
and Today, including checkpoints without a managed delivery.
Use the same scoped evidence as Today, respect Tasks' project tracker and
render model output as text. Only the developer answering the Tasks job's
question can approve creation in the page. An in-tool creation uses the exact single-use project
preview in `services/project_tasks.py`. The skill must obtain an explicit
yes to that preview. Require the project's personal `chat_tasks` choice
and preserve it on unrelated registration updates. This exception grants
no delivery or editing rights.

WADE v2 requires `version: 3` for managed delivery. A v1 file on the
target branch blocks delivery even after local setup. See the
[upgrade guide](README.md#upgrade-from-v1).
Use `services/project_setup.py` to verify the target branch and load the
approved settings, then `services/delivery_preview.py` to select work.
Keep `config/recipes.py` free of network and filesystem access.
Route configuration reads, previews and confirmations through
`services/preferences.py`. Only `project_setup` writes the approved file.
Use `services/user_defaults.py` for private, typed preferences. Keep
`~/.wade/config.yml` and ignored `.wade.local.yml` separate from project
policy and bind both to settings previews. Local choices can select the
delivery assistant and refresh limits. Only a new shared draft may take
starter recipe mappings and reviewers from global preferences.
Use `services/ask_chat.py` for native setup turns. Render the browser
section of the shipped skill and pass bounded facts only. Keep tracker
responses, commands, paths and credential fields out of the prompt. Check
the opened checkout and missing file around each call. A suggestion can
edit the tab's draft only on a click. Use a settings job for each save.
Use `services/setup_session.py` for the attended first-run terminal.
Render the setup section of the shipped skill without installing anything.
The session ID identifies a draft only. Recheck the missing configuration
and checkout before launch and review. Apply through the normal approval.
Use `providers/clickup_directory.py` for explicit, read-only discovery and
keep raw provider responses and tokens out of settings and agent output.
A pasted ClickUp token is private input to directory discovery only. Never
copy it to a draft, job, saved record or browser storage. Use approved
environment keys for regular tracker reads. Validate automatic review
requirements before approving settings. Keep incomplete settings readable
for repair in the recipe diagram. Only `resolve_recipe` supplies a launch.

Keep optional specialist jobs in `services/delivery/specialists.py`.
Test and docs writers propose structured edits through Crossby's read-only
profile. Validate the entire proposal in `git/specialist_edits.py` before
applying it. Only a demonstrated regression may start a test-first
implementation. Recheck its files and the combined result at closing.
A docs repair keeps the original assessment and shares the repair allowance.

`services/delivery/alternatives.py` runs two independent read-only Crossby
CLI processes on isolated branches. Only the controller saves attempts,
applies exact proposals and stages the chosen tree in the prepared delivery
checkout. Only local snapshots use Git plumbing. Normal commits, hooks and
checks apply to the selected work. Never publish a comparison branch or
persist it as a separate run. Count both attempts in usage. Comparison
cleanup is a separate decision after merge.

For v2 delivery, `services/delivery/controller.py` owns the run in the
shared Git directory. The Crossby writer child and `wade submit` can
request completion. Only the controller records decisions and advances
the work. Keep terminal confirmation in `services/approval.py`, Git
inspection in `git/candidate.py`, typed results in `models/run.py` and
review transport in `services/delivery/runtime.py`. Use disposable
writer executables and isolated storage in tests.

For adoption, `git/adoption.py` snapshots work through a private index.
`services/delivery/adoption.py` binds the approved selection to a normal
delivery. Keep `run.branch` for the local checkout and use
`run.destination_branch` for the remote branch. They can differ when
adopting an existing PR. Never switch or stage the source checkout.

For v2 planning, `services/delivery/planning.py` runs the same explicit
handoff and plan review for local proposals and the planning step of a
delivery. `plan_runtime.py` owns Crossby startup. `plan_input.py` accepts
only submitted material. Keep the bundle and review history outside the
checkout. A plan correction never spends an implementation review round.
Use the approved task, base and scope for reuse across worktrees.
Freeze `plan_cleanup` and `implementation_cleanup` alongside the corresponding
author methods. Supply cleanup instructions before handoff within the planner,
writer or read-only alternative. Keep independent reviews, repair limits and
post-merge worktree cleanup separate.
Optional Comitia discussions and plan reviews share `delivery/comitia.py`.
Keep its native CLI attached to the operator for approval. Check the
exact material and profile, then verify the structured report for that
run. A discussion supplies a developer-selected approach only. Comitia
owns its participants' usage. Keep the aggregate local to the attempt.

Magoo profile choices in the settings editor come from the display-only
`magoo recipe list --details --json` catalog. Keep draft paths out of this
picker and never substitute its metadata for the pinned delivery preview.
Optional Magoo reviews use `services/delivery/magoo.py` for native
previews, explicit plan IDs and evidence. A branch assessment stays on
the delivery. A PR review reserves a round in the shared PR allowance
before dispatch and stores its findings there. Keep these reviews local
and distinct from GitHub approvals. A follow-up must verify the earlier
run number and spend a full round. Both external CLIs share the usage
and disagreement formats in `models/review_panel.py`. Keep Magoo phase and
discussion snapshots separate from panel prices. Only an explicit statistics
refresh may reread visible reviews, using the read-only usage report.

Resolve explicit document references in `services/requirements.py` on the
selected base. Keep file contents out of tracker updates and PR summaries.
Use `delivery/scope.py` to compare changes. Verify against the current
task, document versions and accepted plan before publication.

Standalone scope checks use `services/scope_inputs.py` and `git/scope.py`
for bounded evidence. Keep the read-only Crossby comparison in an empty
directory. `services/scope_check.py` owns local suggestions and rechecks
before publication through the same tracker adapters as planned tasks.
Scope suggestions cannot certify a review or authorize a tracker write.

For plan publication use `delivery/plan_publication.py`. Require the
approved bundle or a matching bounded launch decision. Create prerequisites
first, read back identities with `planned_tasks.py` and use `plan_drafts.py`
for empty, draft-only PRs. A planning draft has no writer, checkout or
PR review allowance yet. Verify the recorded draft before implementation.
Exercise lost replies and changed branches with disposable providers.

In v2, `services/delivery/flow.py` links task eligibility, prepared Git
work, checks, assessment and publication. Use `git/delivery_work.py` for
candidate commits, base integration and fast-forward pushes. Keep GitHub
transport in `providers/delivery.py`. Confirm the actual destination, PR
head, body and state after writes. Only verified steps can advance the
saved candidate. A new review on a different base consumes a full round.
Test with a local bare remote and a substitute GitHub transport.

For v2 corrections, `services/delivery/feedback.py` joins live threads with
reports for the current PR head. The controller owns the approved selection.
The writer supplies evidence for each numbered item. Verify the pushed PR
and check the conversation before and after any authorized resolution.
`services/comment_advice.py` suggests what to do with open comments, only on the
developer's click. Check exclusions before the call and name what was not sent. Bind each
suggestion to the thread's revision, the PR's commit and the exclusions. Require one
valid answer for every comment sent, keep suggestions in memory only, and never let one select a
writer or post. It also posts the developer's replies: once, after comparing the
revision, and confirmed by reading the thread again. Put `Feedback.notes` before the
untrusted comments in the writer's prompt and show them in the approval.
Match a live PR to its saved delivery with `Run.matches_pr`. Use
`records.claims_pr` or `records.pr_runs` for discovery so an interrupted creation can resume
without granting review or merge permission from the number alone. Pass the full
PR to `records.pr_budget` so review allowances stay with the same GitHub node
across runs and clones. Keep explicit offline inspection local.

Use `services/delivery/coordination.py` for GitHub review requests and
`providers/published.py` for the host's answers. Check exact reviewer and
commit identities. A request, a reaction or a daily observation cannot
authorize a merge. `services/delivery/merging.py` rechecks approval inputs
and verifies the merge on the agreed branch before status or cleanup.
Keep the operation separate from publication. Never force cleanup.

Local handoffs use `services/continuity.py` and `git/checkout.py`. Keep `park`
and local handoff reads offline. Only an explicit `resume --pr` miss may
discover a PR through the selected registration's daily refresh. Check local
drafts first and respect `--offline`. Checkpoints are private context, never a
publication approval or evidence of a passing check. A managed writer can
include a scope question. Keep posting in `services/delivery/questions.py`
behind a separate operator confirmation. Verify issue, comment, tag and
GitHub user through `providers/issue_questions.py`. A reply supplies task
context only. Keep approval requests on the existing controller path.

Personal registration and observation use `services/registration.py`,
`services/personal.py` and `services/observer.py`. The lean
`python -I -m wade.hooks.activity` entry point reads Crossby events. Keep
observation offline. Never deny a tool action. A due reminder can request
one follow-up at Stop. Use Crossby's stop dialect, return a valid no-op on
failure and never repeat during the same follow-up. Use `git/activity.py` for checkout
discovery and commit attribution. Apply exclusions both when recording and
when displaying history. Test host configuration only with an isolated home,
including overrides for the Claude and Codex settings directories.

Use `services/dale_import.py` for one-time offline imports. Preserve the
original time and source and check DALE and WADE exclusions before preview
and apply. Keep imported evidence separate from current task links, live
sessions and verification. Test against temporary DALE and WADE homes.

The personal WADE skill, `wade-ask` and four read-only shortcuts are rendered from
`templates/personal/` by `services/personal_skills.py` at registration.
Keep them independent of session methodology and hook collection. Run
their pinned command from the developer's checkout, including in tests.
Use `resume --repo . --json` to inspect just this checkout without
continuing a managed run. Preserve any notices for the developer.
Keep a personal checkpoint tied to its delivery ID and separate from the
controller's next action. Read process liveness independently of phase.
Preserve the PR number for a PR-backed status suggestion.

Use `services/daily.py` for the common view of local work and provider
observations. Keep deadlines, filtering and caching in `daily_sources.py`
and grouping and attribution out of CLI commands. Start separate GitHub
and ClickUp clocks after local reads. Only reuse a refresh failure in chat
for the same registration, tracker, exclusions and observation. Connections and branch
links in `~/.wade/personal/` grant no delivery or tracker authority. Apply
the same exclusions before saving facts and when reading offline.
Keep the PR used to resume a parked handoff separate from the current
task's delivery evidence. Check a personal PR against the saved link when
offering completion and refresh the evidence before applying it.

Use `services/time_planning.py` to fit existing daily priorities into free
blocks. Keep user-granted Google Calendar settings private in
`services/availability.py` and free/busy transport in
`providers/google_calendar.py`. The page connects through a personal job in
`services/cockpit_calendar.py`. The client file reaches it as private material,
never in the job's record, and is deleted when read. Never cache event details
or include credentials in output. Unknown capacity is distinct from zero. Calendar suggestions
and Crossby quota previews never authorize actions or add standup plans.

Use `services/outcomes.py` to join run, plan and PR receipts with public
Crossby usage by attempt ID. Keep panel totals separate from unlinked
history. `services/statistics.py` compares runs in the same starting
conditions. Usage and observed PR state never certify a review or a merge.

Keep standalone review reads in `services/cockpit_reviews.py`. Bind previews
to a visible request, registration and verified head. Query pending work
through the tools' metadata commands only. Neither operation can launch a
review or grant delivery credit. Use `docs/guide.md` for detailed user
workflows and keep installation, commands and navigation in the README.

The local `wade ui` server lives in `services/cockpit_server.py`. Keep
daily data and registered-project report selection in `services/cockpit.py`.
Project usage from filtered outcomes. Only sum explicit invocation counters.
Keep cumulative session snapshots separate. Read Crossby account quotas
through `services/account_limits.py`. Only four things may read them: the
visible online Usage view, a chat turn, `services/usage_alerts.py` once the
developer has set a level, and `services/heads_up.py` once they have turned on
the WADE check. Never return or store account or pool identifiers.
An unknown reading is never free capacity.
`services/briefing.py` turns the current view and jobs into Today's tips and
the summary of an absence. Use only facts that already carry their evidence.
Never call an AI tool, a tracker or an action from it. `services/visits.py`
saves times, acknowledged repository aliases and dismissed keys. Keep work
content out of that file. Select the repository before grouping standup
evidence, including when looking up its last working day.
`services/heads_up.py` runs the optional WADE check, the only AI call that no
click starts. It needs an attended online server and the interval and topics that
the developer saved. Send it facts from the current view, never bodies, comments
or paths, and output of failed checks only after they turned `logs` on. Accept only
the number of a subject that was sent, check exclusions and facts again after the
call, and never save the text of an answer. Its `Advice` holds for one commit
while each failed run it explains is still the last attempt, and only a click by the developer can send it to a writer.
Resolve browser selections against the current view in
`services/cockpit_actions.py`. It binds each launch or resume to a typed
`JobRequest`. A single status action uses `task_status` with the displayed
evidence. Use `services/cockpit_settings.py` to resolve registered or
current primary checkouts within the requested scope. It binds a settings
or registration change to a `SetupOperation` and reuses the CLI services.
`services/jobs.py` then starts `services/job_worker.py` as a separate process
that calls the same services as the CLI. A request thread must never grant
approval, own a writer or write a job record after creating it. Leave answers,
stops and finishes as private request files for the job to act on. A job owns
a file lock for its whole life. Check `records.controller_alive`, never a bare
PID, before treating a run as active. For a job, use `jobs.check` once per view. It
reads the record again when a job let go of its lock after the first reading. In a job, `ui/prompts.py` turns every
prompt into a saved question. Explain a choice with `prompts.note` instead of
`print`. Only a `wade ui` that a developer started in a terminal may start
jobs. Never pass that permission through an environment variable or a tool.
`services/job_views.py` decides what the page can see. Keep paths, process
IDs and tickets out of it, except in the facts an approval must show.
`services/delivery/steps.py` is the one projection of a run into stages, for
the task page and the job panel. It is for display. Never read it as evidence
for a gate. Offer only the actions `services/cockpit.py` returns for the
current stage, and let the job repeat every check before it asks.
Keep the rules for starting, resuming and publishing a plan in
`services/delivery/plan_session.py`, shared by `wade plan` and the page.
`services/cockpit_plans.py` turns a browser request into its `PlanOrder`.
Check exclusions with `delivery_preview.plan_visible`, which covers every
task in the plan. Refuse a change made on an older version of a plan.
Keep the choices beside a launch in `services/launch_options.py`, shared by
`--edit` and the page. `services/cockpit_targets.py` holds the exact task
behind each ID that a page shows. Never accept a task, path or PR from the
browser as a launch target. `services/cockpit_launch.py` starts tasks and
delivers existing work, and `services/cockpit_tasks.py` lists, reads and
creates tasks. `services/task_snoozes.py` stores personal return dates by
checkout, tracker and exact task ID. Apply them to Tasks browsing only.
Keep the Tasks ownership choice in personal `task-filters.json`. Compare
the project tracker's viewer with creator and assignee identities for
browsing only. Send only the resulting flags to the page. Keep this
choice separate from Today, task pickers and delivery.
Check exclusions on every read. Hierarchy badges grant no delivery or
closure rights. Return explicit view models from them, never a `Preview`, an
adoption `Offer` or a run.
For interactive writers use Crossby's public terminal API through
`services/delivery/terminal.py` on PTY hosts. A job always gives its tool a
browser terminal and fails if it can't. The CLI uses the ordinary subprocess
for redirected streams or hosts without PTYs. Tool wrappers must call
`leave_on_hangup` so a tool that ignores a closed terminal still ends.
Keep the short-lived ticket in private Git state and expose a URL only
after checking the original launch, checkout and active child again.
Keep cockpit templates in `templates/cockpit/` and reuse the packaged logo
from `assets/wade.png`. Use plain text for provider
data and never put a private link or a run payload in an HTTP log.
Keep the cockpit bearer out of plaintext browser storage. Unreadable
reload data must require the private link again.

Project only run metadata into daily work through `services/daily_delivery.py`.
`services/status_hints.py` owns verified task hints. `services/reminders.py`
owns local timing and muting, independent of activity collection. Keep status
writes in `services/task_status.py`. A suggested move, a direct non-completing
ClickUp or board correction or a verified closure accepts `--apply`. Outside
these moves and single-use task creation, permissions
still require a developer's answer in a terminal or an attended page. Match managed actions to launch
approval. On the same PR, offer unused automatic moves again in the new
launch question. Respect opt-outs and never repeat the checkout start.
Personal automation requires the confirmed tracker, a fresh visible
suggestion and explicit start or sync. Never write from a read or hook.
Check the event independently of the destination. Recheck full coverage
and the merge destination for a QA handoff as well as closure. Confirm the
outcome by reading the provider even if its write response was lost.


## Conventions

### Naming

- **Modules**: `snake_case.py` — one module per concern
- **Classes**: `PascalCase` — Pydantic models, ABCs, adapters
- **Functions**: `snake_case` — `_` prefix for private helpers
- **Constants**: `UPPER_SNAKE_CASE`
- **Enums**: `StrEnum` for string-valued enums
- **CLI commands**: top-level commands (`wade plan`, `wade implement`)

### Commits

Use [Conventional Commits](https://www.conventionalcommits.org/):
`feat:` (minor), `fix:` (patch). Documentation, refactors, tests and maintenance
accumulate until a release-worthy change. Breaking changes (`feat!:`) -> major,
including below 1.0. See the release guide for an explicit version override.

## Change Checklist

Before considering any work complete:

- [ ] **Code** — `./scripts/test.sh` passes
- [ ] **Types + Lint** — `./scripts/check.sh` passes (or run both at once: `./scripts/check-all.sh`)
- [ ] **`AGENTS.md`** — updated if architecture, conventions, or workflow changed
- [ ] **`README.md`** — updated if user-facing behavior changed
- [ ] **`templates/skills/`** — updated if the default methodology changed. Update `templates/personal/` if in-tool commands changed
- [ ] **Commit** — uses conventional-commit prefix

Record implementation choices and their rationale in the decision log.
See the [documentation policy](docs/dev/documentation-policies.md).

## Detailed reference

| Topic | File |
| --- | --- |
| Architecture, settings and commands | `docs/dev/architecture.md` |
| Adding a provider, tool or command | `docs/dev/extending.md` |
| Tests and installed-package checks | `docs/dev/testing.md` |
| Skills and project setup | `docs/dev/skills-system.md` |
| Run lifecycle and methodology | `docs/dev/workflows-and-skills.md` |
| Knowledge evidence and proposals | `docs/dev/knowledge.md` |
| Product and acceptance criteria | `docs/dev/wade-v2-spec.md`, `docs/dev/wade-v2-delivery.md` |

Use services/receipts.py for the task and PR cost views. Keep the default
statistics JSON compatible. Per-call measurements and review evidence
have independent validators. Comitia integration v1 binds a launch key
before provider dispatch. Do not substitute a new run on ambiguous lookup.
