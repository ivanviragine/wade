# Extending WADE

Step-by-step guides for common extension tasks. For architecture context, see `docs/dev/architecture.md`.

## Adding a New Subcommand to `task`

The task CLI is in `src/wade/cli/task.py`, business logic in `src/wade/services/task_service.py`. When adding a new subcommand:

1. **Implement the service method** — Add the business logic in `task_service.py` (or a new service if warranted)
2. **Wire the CLI** — Add a Typer command function in `cli/task.py` with appropriate options/arguments
3. **Add models** — If the subcommand introduces new data types, add them to `models/task.py`
4. **Update help** — Typer generates help automatically from docstrings and `help=` parameters
5. **Update docs** — README.md (user-facing), skill files (agent-facing)

## Adding a New AI Tool

AI tool adapters (`AbstractAITool` subclasses, using `__init_subclass__` auto-registration) live in the external [`crossby`](https://github.com/ivanviragine/crossby) package, not in this repo — see `docs/dev/architecture.md` for the full list of what moved there. Adding a new AI tool means adding an adapter in crossby, then in wade: bump the `crossby` pin in `pyproject.toml`, and add the tool's binary name to `README.md`'s "Supported AI Tools" table. No changes to wade's `services/` or `cli/` are needed unless the tool needs command-specific handling.

### Native planning collectors

For **planning collectors**, activation-only `supports_plan_mode` is insufficient.
Adopt a published Crossby release with complete-session metadata, public
`preflight_plan_session`, `run_plan_session`, and supported `PlanCommandPolicy`.
Update `pyproject.toml`, the tracked `uv.lock`, and the Crossby contract tripwire
together, then verify without local sources or PR overrides. Do not manually
bump WADE's version. Temporary isolated development must record the full SHA.
WADE must not add tool-specific flags, protocol parsing, private collectors,
storage scraping, or an editing-mode fallback to make a collector eligible.

Extend tests at the public request/result/interaction boundary, plus deterministic
CLI handoff tests. An artifact source need not support a requested output path:
WADE imports returned Markdown using the same explicit one/multi-plan contract.
Validate native regressions against the adopted release (see
[testing](testing.md#native-planning-dependency-validation)); do not equate mocked
success with installed/authenticated all-tool success.

## Adding a New Provider

The provider system uses `AbstractTaskProvider` ABC (`src/wade/providers/base.py`) with `GitHubProvider`, `ClickUpProvider`, and `MarkdownIssueProvider` as current implementations. Unlike AI tools (which are external, via crossby), providers are local to wade and use a registry pattern. To add a new provider (e.g., Linear, Jira):

1. Create `src/wade/providers/<provider_name>.py`
2. Implement all abstract methods from `AbstractTaskProvider`
3. Add the provider ID to `ProviderID` enum in `models/config.py`
4. Register the provider in `providers/__init__.py` via `register_provider(ProviderID.YOUR_ID, YourProvider)` (use a lazy loader for optional dependencies)

Providers that support planning handoff recovery must also implement
`find_tasks_by_body_marker`. It must exhaustively search the provider's open
tasks for the exact durable marker; a bounded task-list page can miss a task
created before a local recovery-progress write failed, causing a duplicate.

Task IDs are opaque, authoritative strings: return the provider's exact ID in
`Task.id` and accept it unchanged in every method. Do not assume digits — WADE
encodes branch/path identity (`utils/task_identity.py`) and renders references
under the provider's `ProviderID` value as namespace (`<provider>:<id>`; only
GitHub uses PR closing keywords). Implement `find_parent_issue` with the shared
`parse_tracking_child_ids(..., provider=...)` parser and an exhaustive scan
whose failures raise rather than return `None`.

Non-GitHub providers (ClickUp, Markdown) still need PRs and PR-review APIs, which are GitHub-only. They get these by composing `GitHubPRDelegateMixin` (`providers/_pr_delegate.py`), which routes PR/review calls through `gh` while task CRUD stays on the provider's own backend.

## Version Bumping

Release Please maintains one pending release PR from unreleased Conventional
Commits. It updates `src/wade/__init__.py`, `pyproject.toml`, `uv.lock`, the release
manifest and `CHANGELOG.md` together. Merge that reviewed PR after required CI
and review are clear to approve shipping; tagging, package verification, PyPI
upload and GitHub release finalization are automatic. Follow the
[release guide](releases.md) for App setup, exact version overrides and recovery.
The old `auto_version.py` entry point refuses to mutate managed releases.

### Semver Rules

- **patch** — `fix:` corrections.
- **minor** — compatible `feat:` additions, commands or flags.
- **major** — `!` or `BREAKING CHANGE:` for removed commands, renamed flags or
  incompatible output changes, including before 1.0.
- Documentation, refactors, tests and maintenance accumulate until the next
  release-worthy change.

### Changelog Generation

Release Please prepares the version section from the reviewed batch. Review its
notes in the release PR. Existing GitHub draft notes are retained when the
verified package is finalized; recovery from a missing draft uses the reviewed
version section in `CHANGELOG.md`.

`scripts/changelog.py --stdout` remains useful for inspecting local Git history.
It is not the publisher or the source of managed release versions. Do not use
its write modes to replace the Release Please changelog as an ordinary release
step.
