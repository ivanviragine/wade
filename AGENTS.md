# AGENTS.md

This file provides guidance to AI agents working on the WADE codebase.
For detailed reference on specific topics, see `docs/dev/`.

## Project Overview

**WADE** (Workflow for AI-Driven Engineering) is a Python CLI toolkit for AI-agent-driven git workflow management. It wraps `gh` CLI and native git to manage GitHub Issues as tasks, git worktrees for isolated development, branch safety checks, and installable Agent Skill files. CLI entry point: **`wade`**.

## Terminology

Two distinct worlds interact in this codebase. Always be clear which one you are working in:

| Term | Meaning |
|------|---------|
| **the WADE repo** / **this project** | This source repository — `src/wade/`, `templates/`, `tests/`, `scripts/` |
| **inited project** / **target project** | Any third-party repo that has run `wade init` to adopt the workflow |
| **workflow templates** | Fixed WADE lifecycle files in `templates/workflows/`; rendered to `.wade/session/WORKFLOW.md` and never replaceable by skill configuration |
| **methodology skill templates** | WADE-agnostic replaceable methods in `templates/skills/` (planning, implementation, feedback handling, lifecycle-specific closing review, and dependency analysis) |
| **session skill snapshots** | Immutable copies of active and available skills under `.wade/session/skills/`, including project skills discovered from the worktree and main checkout |
| **support skills** | Fixed WADE command-support skills projected into `.claude/skills/` per worktree bootstrap; they are not replaceable methodology |
| **AGENTS.md pointer** | A short `## Git Workflow` block that **worktree bootstrap** injects into an inited project's `AGENTS.md` per session, not by `wade init` |

**This `AGENTS.md` governs development of WADE itself.** Skills, the pointer, and the progressive disclosure architecture are all *outputs* of WADE — artifacts installed into inited projects, not rules for developing WADE.

**WADE uses its own workflow.** The integration branch uses the v2 development build and the checked-in `.wade.yml`. Use the instructions supplied with an active WADE session when present.

## Commands

> **AI agents: always run the scripts below — never improvise raw `uv run pytest` / `mypy` / `ruff` calls.**

| Script | Purpose |
|--------|---------|
| `./scripts/test.sh` | Run all tests (excludes live) |
| `./scripts/test.sh tests/unit/` | Unit tests only |
| `./scripts/test-e2e.sh` | Deterministic E2E contract tests (host lane) |
| `./scripts/test-e2e-docker.sh` | Deterministic E2E contract tests in Docker (CI-equivalent) |
| `./scripts/check.sh` | Lint + type-check (both) |
| `./scripts/check.sh --lint` | Lint + format check only |
| `./scripts/check.sh --types` | Type check (strict mypy) only |
| `./scripts/fmt.sh` | Auto-format source in-place |
| `./scripts/check-all.sh` | Full checklist (test + check) |
| `./scripts/check-package.sh` | Build, inspect source/template assets, and clean-install both distributions |

```bash
uv pip install -e ".[dev]"           # Install for development
```

Normal merges maintain one pending Release Please PR. Its reviewed merge is
approval to ship: the App tags that commit, `publish.yml` tests and publishes
the exact artifacts, verifies public PyPI hashes and a clean install, then
publishes the GitHub notes. Release Please synchronizes `pyproject.toml`,
`__version__`, `uv.lock`, its manifest and the changelog; never edit versions as
an ordinary manual bump. Legacy local release/version hooks are retired.
Follow [`docs/dev/releases.md`](docs/dev/releases.md). Standalone release
preflight helpers use the standard library before dependency synchronization;
WADE runtime/service code keeps the architecture and model rules below.

> Full commands reference: see `docs/dev/architecture.md`

## Architecture

```
CLI Layer      ->  can import: services, models, config, logging, ui
Service Layer  ->  can import: providers, crossby (AI tool adapters), git, models, config, logging
Provider Layer ->  can import: models, config, logging  (NO service imports)
Git Layer      ->  can import: models, config, logging  (NO service imports)
Models Layer   ->  can import: nothing (leaf dependency)
```

No circular dependencies. Models are pure data. Services orchestrate. **Never import a higher layer from a lower layer.**

> **The `db/` package is unused scaffolding** — intentionally left out of the
> layering rules above. No code path under `services/` or `cli/` writes
> session/worktree/PR rows, so its sole reader
> (`implementation_service/cleanup._preserve_session_data`, a single
> `SessionRepository.get_by_worktree_path` call) always gets an empty result and
> falls back to directory-presence detection. Real persisted state lives in
> GitHub (PR/issue body markers, labels) and worktree files, **not** SQLite. The
> code still exists but is inert; removal is tracked as #357 C5.

**Knowledge authority** lives in typed append-only receipts and committed Git
snapshots. Main/detached/bounded workers observe via ignored Git-common-dir
owner-bound proposals; never drain generic main feedback into a worktree.
Acceptance requires original parent/task/content proof and grants no correctness.
Keep assessment, publication, usefulness and historical relationships separate.
Pure knowledge parsers/folds in `utils/knowledge_file.py` and
`utils/knowledge_events.py` may import leaf models, never services; Git proof
queries stay in `git/knowledge.py`. In delivery worktrees,
`services/knowledge_settings.py` resolves the approved snapshot for the
current run or plan. It supplies proposal identity only. Only the operator
in a parked task checkout can accept a matching observation. Recheck the
owner after confirmation under the delivery claim lock. Acceptance leaves a
local edit for normal closing. A fresh assessment naming that proposal
also requires its receipt in the checkout. The default branch
determines publication, even when delivery targets a shared integration branch.
See `docs/dev/knowledge.md`.

**Summary, dependency, and explicit plan-body replacement** share the
offset-preserving scanner in `utils/markdown.py`. It protects standalone managed
ranges and fenced code,
limits legacy migration to unique column-zero H2 sections, and rejects malformed
input or rendered output before writing. CommonMark container facts come from
`markdown-it-py`; WADE keeps original byte slices and rejects incomplete parses.
Plan refresh selects a stable task PR identity once for retarget, replacement,
and pin reconciliation; the plan extractor uses the same verified owned span.
Generic resume retains its existing plan.
Other Markdown consumers retain their existing contracts; do not assume the
older extraction/removal helpers are
structural scanners. See `docs/dev/architecture.md` for ownership and boundaries.

> **Closing-review state** lives in worktree files, not the immutable session
> bundle: binding-aware receipts are under `.wade/reviews/`, and an active
> PR-comment feedback cycle is under `.wade/review-cycles/`. The cycle preserves
> its pre-edit baseline and feedback history across refreshes and is cleared
> only after a successful PR-comment completion; unsafe state must fall back to
> a full review. Launched reviewer failures, including a zero-exit reviewer
> with an empty assessment, consume one commit-and-binding pass
> without certifying completion; never-launched, prompt/preflight, skipped, and
> explicitly cancelled results are exempt. Failed receipts cannot become review
> baselines; only the existing implementation cap policy permits completion without
> a satisfying receipt.

> **Deterministic git-hook install/reconcile/build logic lives in `git/hooks.py`**
> (git layer), not `skills/installer.py`. Packaged template-asset loaders
> (prompt/skill/hook templates) live in `utils/templates.py`, a leaf module.
> Leaf `utils/` modules import nothing from wade, so any layer — including the
> git layer — may import them without breaking the rules above.
> `skills` itself is a lower utility/template layer — services may import it for
> **skill-file management** (`install_skills`, the `*_SKILLS` registries,
> `ensure_knowledge_merge_attributes`, gitignore/cross-tool constants), never the
> reverse. Those residual `service -> skills` imports are sanctioned, not
> layering violations.

AI tool adapters are not part of this repo — they live in the external [`crossby`](https://github.com/ivanviragine/crossby) package (`pyproject.toml`). See `docs/dev/architecture.md` for what moved there.

Headless delegation uses Crossby's public structured runtime, not raw CLI stdout.
Provider flags, protocol decoding and native usage stay upstream. WADE aggregates
only final per-attempt usage envelopes and stores operation accounting under the
Git-common-dir `.wade/usage/delegations/`; this is never review-gate evidence.
Provider attempts are also recorded in Crossby's metadata-only shared usage
history. Standalone code review can preview capacity before creating its
operation bundle. Approval hashes the concrete backend, review input, and
methodology digest. The preview and history do not certify a closing review.

Native planning prefers Crossby's ordinary interactive launch with native Plan
mode and supported approval flags. For deferred startup (currently Codex), WADE
handles Crossby's typed ready/submitted events and sends the task exactly once;
Crossby owns `/plan` and terminal mechanics. The public collected-session API
remains the fallback for adapters without terminal Plan support. WADE owns explicit file/stdin
handoff, review receipts bound to current content and frozen skills, validation,
knowledge handoff, and task persistence; native flags/protocols stay upstream.
Update the tracked `uv.lock` and Crossby contract tripwire with dependency
adoptions. Native plans are not transcripts; never scrape tool storage to find them.

CLI modules are thin dispatch — they parse flags via Typer, then call service methods. Business logic lives in `services/`, not in `cli/`.

> Full package structure, command dispatch, config system, and subsystem details: see `docs/dev/architecture.md`

### GitHub Projects v2

`project_service.py` directly composes the separate `GitHubProjectsProvider`;
Projects operations are not AbstractTaskProvider methods. Pure `models/project.py`
models define the optional top-level `github_projects` settings and typed results.
Keep project identity, project-item ID, content ID and qualified repository/task
identity distinct. Reads and default sync never write. For version 3 settings
`sync --apply` previews the actual numeric changes for operator confirmation
before refreshing the baseline and checking each write and readback.
Standalone task commands use `services/project_tasks.py` and the primary
checkout's committed or init-approved tracker. Keep declared dependency
checks read-only. Use `task_status` separately for verified status changes.

### Key Design Patterns

- **AI Tool Adapters via crossby**: `AbstractAITool` and every tool-specific adapter (Claude, Cursor, Copilot, Codex, OpenCode, Antigravity, Antigravity CLI, VS Code) live in the external `crossby` dependency, not this repo. Wade's services import `crossby.ai_tools` and `crossby.models.ai` directly. Adding a new AI tool means contributing to crossby, not wade.
- **Provider Abstraction**: `AbstractTaskProvider` ABC with pluggable backends (GitHub via `gh` CLI, ClickUp via REST API, Markdown via a single central file). Non-GitHub providers compose `GitHubPRDelegateMixin` so PR-review APIs still flow through `gh`.
- **Prompts as .md Templates**: All AI prompts live in `templates/prompts/`, not inline strings.
- **Synchronous Only**: No asyncio. Process-level parallelism via multiple terminals.
- **Pydantic Everywhere**: All data structures are Pydantic `BaseModel` subclasses, not dicts.
- **Task IDs are exact strings**: never `int()`, case-fold, or substring-match a provider task ID. Branch/path identity goes through `utils/task_identity.py` (`idv1_` codec), which also rejects anchored path IDs (absolute, `./`, `../`, `~/`) reserved for plan-file targets. Task-body references go through `models/task.py` (`format_task_ref`/`parse_task_refs`), and PR references through `TaskReference` built from the configured provider — only GitHub tasks get `#N`/closing keywords. See `docs/dev/architecture.md` ("Task identity and references").

Uncollectable planning metadata uses `planning_handoff_errors.UncollectableHandoffError`.
Parent collection retains the intact original registered owner before editable-plan
salvage, including read-only launch/progress checks before editable content;
diagnostics expose bounded public fields/codes and declared versions,
never payload-bearing exceptions. Retention grants no recovery or review authority.
A fresh compatible process must still pass original-owner, launch/progress,
frozen-contract, content and review gates; absent progress may initialize only
from valid original launch metadata. Finish or safely stop active planning parents
before changing their shared editable source/environment: refreshing a workflow
cannot replace already-imported models.

Worktree cleanup and staleness share operation-scoped typed Git merge evidence
in `git/merge_evidence.py`. Non-ancestral cleanup requires origin-bound exact
recorded merged-PR head and fresh base ancestry, never patch-ID/tree equivalence
or remote disappearance. Revalidate worktree HEAD/branch, base, origin and dirty
state before non-forced removal; retain safe `git branch -d` refusals. See
`docs/dev/architecture.md`.

Scaffold retargets use a guarded git-layer hard reset: tracked edits and
untracked/ignored paths obstructing the pinned destination tree must refuse
before mutation. Noncolliding session output remains allowed. The guard also
applies to rollback; an obstructed rollback preserves data and reports manual
recovery, rather than claiming branch/PR consistency was restored.

Review worktree recovery stores destination-bound incomplete records under the
shared Git directory's `.wade/review-recovery/`, outside frozen session files.
Startup must refuse a retained or unsafe marker before PR lookup, quiet success
or agent bootstrap. Guarded recovery reserves Git branch ownership before its
atomic old-tip backup and expected-old alignment; partial worktrees and recovery
refs are never automatically removed. See `docs/dev/architecture.md`.

Both session done commands require successful draft-to-ready promotion by
default. Failed readiness revokes only the active root's done markers and retains
pushed work, PR-body updates and feedback/review evidence for retry. Fallback PR
creation must verify the returned PR's actual identity, open state and Boolean
draft status. `--draft` preserves drafts without demoting ready PRs; completion-time
bot offers/posts are deferred for actual drafts, including with `--trigger-bots`.

## Design Principles

### Determinism via Services

All deterministic operations — git commands, state transitions, file manipulation, API calls — **must live in service/utility code**, never in AI agent reasoning.

- **Code decides and executes** — fetch, merge, branch creation, worktree lifecycle, issue state changes. Codified in `services/`, `git/`, `providers/`.
- **Agents interpret and decide** — reading conflict diffs, choosing resolution strategies, composing commit messages. Guided by skills.

**Test**: "Can an AI agent get this wrong by reasoning about it?" If yes, put it in code.

### Two Worlds

Everything in this repo exists in one of two worlds:

| WADE repo (source) | Inited project (output) |
|---------------------|------------------------|
| `src/wade/` | installed `wade` binary |
| `templates/workflows/<session>.md` | `.wade/session/WORKFLOW.md` |
| `templates/skills/<method>/SKILL.md` | `.wade/session/skills/{builtin,project}/.../SKILL.md` |
| support skills in `templates/skills/` | `.claude/skills/<name>/SKILL.md` |
| `templates/agents-pointer.md` | `## Git Workflow` block in target `AGENTS.md` |
| `AGENTS.md` (this file) | target project's own `AGENTS.md` |

When developing WADE, **only touch the left column**. Put lifecycle steps and WADE commands in `templates/workflows/`; put replaceable methodology in WADE-agnostic `templates/skills/<method>/SKILL.md`. Never edit `.claude/skills/` or `.wade/session/` outputs directly.

The right-column artifacts (workflow, frozen skill bundle, support skills, the `## Git Workflow` pointer, and tool configuration) are produced **per session by worktree bootstrap** (`bootstrap_worktree` in `implementation_service/bootstrap.py`, invoked by `wade implement`/`wade plan`/`wade review`; standalone delegations use operation bundles), *not* by `wade init`. `wade init` writes only `.wade.yml`, optional provider/knowledge files, and the `.wade/` manifest.

> Skills system deep dive (symlinks, pointer markers, installation lifecycle): see `docs/dev/skills-system.md`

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
- [ ] **`templates/skills/`** — updated if agent-facing methodology changed (planning, implementation, feedback handling, or lifecycle-specific closing review)
- [ ] **Commit** — uses conventional-commit prefix

Note: for inited projects, the doc update pass is an explicit mandatory step in
the fixed implementation and PR-comment workflows. WADE records an `--updated`
or reasoned `--not-needed` receipt for the current commit; methodology skills do
not own or satisfy that step. This repo's own checklist above is unaffected.

> Full 10-item checklist, documentation rules, feedback loop, and correction-driven docs: see `docs/dev/documentation-policies.md`

## Detailed Reference

The WADE v2 development build uses `version: 3` for fresh project setup.
Use `services/project_setup.py` to verify the target branch and load the
approved settings, then `services/delivery_preview.py` to select work.
Keep `config/recipes.py` free of network and filesystem access. The v1
config builder, migrations and blanket allowlist must never handle v3 runs.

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
Optional Comitia discussions and plan reviews share `delivery/comitia.py`.
Keep its native CLI attached to the operator for approval. Check the
exact material and profile, then verify the structured report for that
run. A discussion supplies a developer-selected approach only. Comitia
owns its participants' usage. Keep the aggregate local to the attempt.

Optional Magoo reviews use `services/delivery/magoo.py` for native
previews, explicit plan IDs and evidence. A branch assessment stays on
the delivery. A PR review reserves a round in the shared PR allowance
before dispatch and stores its findings there. Keep these reviews local
and distinct from GitHub approvals. A follow-up must verify the earlier
run number and spend a full round. Both external CLIs share the usage
and disagreement formats in `models/review_panel.py`.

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
Keep the PR review allowance in `records.pr_budget` across runs.

Use `services/delivery/coordination.py` for GitHub review requests and
`providers/published.py` for the host's answers. Check exact reviewer and
commit identities. A request, a reaction or a daily observation cannot
authorize a merge. `services/delivery/merging.py` rechecks approval inputs
and verifies the merge on the agreed branch before status or cleanup.
Keep the operation separate from publication. Never force cleanup.

Local handoffs use `services/continuity.py` and `git/checkout.py`. Keep `park`
and standalone `resume` offline. Checkpoints are private context, never a
publication approval or evidence of a passing check. A managed writer can
include a scope question. Keep posting in `services/delivery/questions.py`
behind a separate operator confirmation. Verify issue, comment, tag and
GitHub user through `providers/issue_questions.py`. A reply supplies task
context only. Keep approval requests on the existing controller path.

Personal registration and observation use `services/registration.py`,
`services/personal.py` and `services/observer.py`. The lean
`python -I -m wade.hooks.activity` entry point reads Crossby events. Keep
observation offline and nonblocking. Use `git/activity.py` for checkout
discovery and commit attribution. Apply exclusions both when recording and
when displaying history. Test host configuration only with an isolated home,
including overrides for the Claude and Codex settings directories.

Use `services/dale_import.py` for one-time offline imports. Preserve the
original time and source and check DALE and WADE exclusions before preview
and apply. Keep imported evidence separate from current task links, live
sessions and verification. Test against temporary DALE and WADE homes.

The personal WADE skill and four read-only shortcuts are rendered from
`templates/personal/` by `services/personal_skills.py` at registration.
Keep them independent of session methodology and hook collection. Run
their pinned command from the developer's checkout, including in tests.

Use `services/daily.py` for the common view of local work and provider
observations. Keep deadlines, filtering and caching in `daily_sources.py`
and grouping and attribution out of CLI commands. Connections and branch
links in `~/.wade/personal/` grant no delivery or tracker authority. Apply
the same exclusions before saving facts and when reading offline.

Use `services/time_planning.py` to fit existing daily priorities into free
blocks. Keep user-granted Google Calendar settings private in
`services/availability.py` and free/busy transport in
`providers/google_calendar.py`. Never cache event details or include credentials
in output. Unknown capacity is distinct from zero. Calendar suggestions
and Crossby quota previews never authorize actions or add standup plans.

Use `services/outcomes.py` to join run, plan and PR receipts with public
Crossby usage by attempt ID. Keep panel totals separate from unlinked
history. `services/statistics.py` compares runs in the same starting
conditions. Usage and observed PR state never certify a review or a merge.

The local `wade ui` server lives in `services/cockpit_server.py`. Keep
daily data and registered-project report selection in `services/cockpit.py`.
Resolve browser selections against the current view in
`services/cockpit_actions.py`. Reuse the CLI services and foreground terminal
for launches, managed resumes and status decisions. A request thread must
never grant approval or own a writer. For interactive writers use Crossby's
public terminal API through `services/delivery/terminal.py` when available.
Keep the short-lived ticket in private Git state and expose a URL only
after checking the original launch, checkout and active child again.
Ship the browser assets under `templates/cockpit/`. Use plain text for provider
data and never put a private link or a run payload in an HTTP log.

Project only run metadata into daily work through `services/daily_delivery.py`.
`services/status_hints.py` owns local mismatch reminders. Keep task writes in
`services/task_status.py`. A standalone action refreshes evidence after
confirmation. A managed action must match the named launch choice. Recheck
full coverage and the merge destination before closing a task. Confirm the
outcome by reading the provider even if its write response was lost.

WADE v2 task branches and PRs target `wade-v2`. Use a separate clone with
`wade-v2` checked out in its primary checkout. Run `uv sync --locked --all-extras`,
then `.venv/bin/wade check-config` and `.venv/bin/wade implement <id> --preview`.
In a linked checkout whose primary checkout still uses v1, pass `--base wade-v2`
to the v2 preview. Keep the released installation separate. See the
[delivery map](docs/dev/wade-v2-delivery.md) and record design choices in
the [decision log](docs/dev/wade-v2-decisions.md).

Read these on-demand when working in a specific area:

| When you are... | Read |
|-----------------|------|
| Modifying architecture, config, or commands | `docs/dev/architecture.md` |
| Adding an AI tool, provider, or subcommand | `docs/dev/extending.md` |
| Writing or running tests | `docs/dev/testing.md` |
| Working on discovery, snapshots, support skills, pointer system, or `wade init` | `docs/dev/skills-system.md` |
| Working on fixed workflows, dynamic bindings, manifests, or delegation skill contracts | `docs/dev/workflows-and-skills.md` |
| Updating documentation policies | `docs/dev/documentation-policies.md` |
