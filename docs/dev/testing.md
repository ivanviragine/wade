# Testing Guide

WADE uses **pytest** exclusively for all test suites.

## Test Organization

```
tests/
├── conftest.py              # Shared fixtures (tmp_git_repo, tmp_wade_project, mock_gh)
├── test_cli_basics.py       # Basic CLI command tests (help, version)
├── unit/                    # Pure logic, no subprocess, no git
│   ├── test_models/         # Pydantic model tests
│   ├── test_services/       # Service logic tests (mocked providers/git)
│   ├── test_config/         # Config parsing tests
│   ├── test_utils/          # Utility function tests
│   ├── test_cli/            # CLI command tests (shell-init, AI flags)
│   ├── test_git/            # Git operation tests (branch, sync, worktree)
│   ├── test_hooks/          # Hook guard-policy tests (worktree/plan/shell/Stop)
│   ├── test_providers/      # Provider tests (GitHub PR, ClickUp, Markdown, labels)
│   └── test_skills/         # Skill helpers (doc targets, managed gitignore, knowledge attrs)
├── integration/             # Needs git repos, mock gh
│   ├── test_autostash.py
│   ├── test_check.py
│   ├── test_git.py
│   ├── test_implementation_lifecycle.py
│   ├── test_init.py
│   ├── test_knowledge.py
│   ├── test_markdown_provider.py
│   ├── test_skill_context_budget.py
│   └── test_skill_install.py
├── e2e/                     # End-to-end contract tests (mocked gh, deterministic)
│   ├── conftest.py
│   ├── _support.py
│   ├── mock_gh_script.py
│   ├── test_admin_contract.py
│   ├── test_check_contract.py
│   ├── test_implement_work_done_contract.py
│   ├── test_knowledge_contract.py
│   ├── test_mock_gh_contract.py
│   ├── test_plan_contract.py
│   ├── test_review_contract.py     # review plan/implementation/pr-comments + session fetch/resolve
│   ├── test_smart_start_contract.py
│   ├── test_task_contract.py
│   └── test_work_sync_list_contract.py
├── concurrency/             # Deterministic forced-interleaving races (#357), mocked gh
│   ├── test_batch_multi_pr.py     # multi-PR batch classification
│   ├── test_knowledge_merge.py    # concurrent KNOWLEDGE.md merges
│   ├── test_lock_retry.py         # lock contention
│   └── test_stash_race.py         # stash-stack races
├── live/                    # Manual live lanes (env-gated)
│   ├── test_wade_live_gh.py
│   ├── test_wade_live_ai.py
│   └── test_wade_live_ai_taskr.py
└── fixtures/                # Static test data files
    ├── live/                # Manual live plan/task fixtures
    └── transcripts/         # Sample AI tool transcripts
```

## Copyable command output

Assert emitted shell commands as exact physical output lines before parsing argv.
Use narrow renderer widths (40/80) and long quoted paths with spaces, apostrophes,
markup and shell metacharacters; wrapped hints can change correctly quoted
argument bytes. Select the intended command lines rather than matching paths in
combined logs: unrelated debug messages can mask a broken recovery diagnostic.
Also test the effective console stream: `implement --cd` redirects diagnostics
to stderr and must keep stdout limited to the worktree path, even during recovery.
Execute only non-destructive emitted inspection commands in disposable Git repos,
from another working directory, and verify stash membership and data remain intact.

## Help-output assertions

Rich may retain bold ANSI styling with `NO_COLOR=1`; a forced-color terminal can
therefore split the visible `--json` flag across escape sequences. For semantic
help assertions, retain the exit-code check and compare `click.unstyle(stdout)`,
covering both `TERM=dumb` without `FORCE_COLOR` and `TERM=xterm-256color` with
`FORCE_COLOR=1`. Preserve raw bytes when the test contract concerns exact output
or emitted shell commands instead of visible help text.

## Running Tests

Outside `tests/live/`, the test fixtures remove GitHub CLI and ClickUp tokens from the test
environment and point `gh` at temporary settings. Use a disposable checkout
when a command discovers project configuration from the working directory.
Replace external calls at the service or provider boundary, including
secondary work like automatic dependency analysis after plan creation.

`test_headless_delegation_usage.py` exercises the public Crossby request/result
boundary, including start/preflight classification, timeout retries, final usage
envelopes, unknown versus zero and failed assessments. Integration coverage in
`test_delegation_usage.py` checks receipt replacement, shared-Git storage after
worktree removal and unsafe/unwritable storage. Review E2E fixtures implement
Claude's version probe and JSON result envelope, including stdin prompt delivery
and usage; they must not substitute raw stdout for a structured provider result.

```bash
# Host non-live suite (unit + integration + top-level CLI smoke)
./scripts/test.sh

# Full non-live validation = host non-live suite + deterministic E2E contract lane
# Run both when you want CI-equivalent non-live coverage.
# ./scripts/test.sh
# ./scripts/test-e2e-docker.sh

# Unit tests only (fast, no git/subprocess)
./scripts/test.sh tests/unit/

# Integration tests only (needs git, uses mock gh)
./scripts/test.sh tests/integration/

# Concurrency lane only (deterministic forced-interleaving; real git + mock gh)
./scripts/test-concurrency.sh

# Specific test file
./scripts/test.sh tests/unit/test_services/test_implementation_done_sync.py

# Run tests matching a pattern
./scripts/test.sh -k "test_check"

# With coverage
./scripts/test.sh --cov=wade --cov-report=term-missing

# Deterministic end-to-end contract lane
./scripts/test-e2e.sh

# Deterministic end-to-end contract lane in Docker (CI-equivalent)
./scripts/test-e2e-docker.sh

# Docker lane is isolated from host .venv (container uses /tmp/wade-e2e-venv)
# so running it does not mutate local development environments.

# Manual live GitHub lane (requires real gh auth + repo)
RUN_LIVE_GH_TESTS=1 WADE_LIVE_REPO=/path/to/repo ./scripts/test-live-gh.sh

# Manual live AI lane (canonical: claude + haiku)
# This validates API-key-backed Claude headless execution, not Claude Code's
# interactive `/login` session auth path.
RUN_LIVE_AI_TESTS=1 ANTHROPIC_API_KEY=... ./scripts/test-live-ai.sh

# Manual live AI workflow lane against taskr (destructive: resets before/after)
RUN_LIVE_AI_TESTS=1 WADE_LIVE_ALLOW_RESET=1 \
WADE_LIVE_REPO=/path/to/disposable/taskr \
ANTHROPIC_API_KEY=... ./scripts/test-live-ai-taskr.sh
```

Live scripts are strict by design: they fail fast when required env vars,
credentials, or binaries are missing.

## Planning schema-skew retention

Use public synthetic fixtures and test-local strict legacy models to reproduce
the relevant old field surface (`bundle.knowledge_proposals` and
`refresh_pending`), without another installed WADE or private archives. Inject
the rejecting reader at normal parent collection in a real disposable registered
detached worktree. Snapshot every original `.wade/session` and `.wade/plans` byte,
including raw output, launch binding and any progress. Assert repeated unresolved
recovery leaves those bytes and registration unchanged, with no cleanup,
provider writes or knowledge staging, even when enumeration cannot run.

Then use a compatible reader on that same owner through normal recovery. Create
current review evidence by the production review service with a deterministic
mock delegate, never copied historical receipts. Cover legitimate absent-progress
initialization, malformed/mismatched present metadata, second parent collection,
future fields/versions and malformed JSON. Combine unsupported/malformed review
metadata with invalid Markdown or changed member sets, and missing, unsupported,
malformed or mismatched launch/progress metadata with invalid Markdown: metadata
retention must win before editable-content salvage, with knowledge on and off.
The parent preflight must remain read-only and allow absent progress until valid
collection. Explicit refresh must clear old
completion/reviews and require new review/done. Diagnostic assertions include
secret-like keys/values/messages, bounded long error lists, declared versions,
and exact quoted command lines at widths 40/80. Preserve the separate editable
Markdown validation and subset-consent coverage.

## Native planning dependency validation

Use real public Crossby request/result models in consumer tests, not mocks that
invent fields. `tests/e2e/test_plan_contract.py` uses a deterministic fake Codex
app-server with the **published collector** and real WADE CLI/provider handoff;
the fixture explicitly selects its collector capability now that production
Codex prefers the terminal. This is protocol-contract evidence, not genuine
model inference.

For dependency adoption, synchronize a fresh environment from the updated WADE
lock. Pin `UV_PROJECT` to this WADE checkout as well as selecting its environment:
child commands and test fixtures may change directory. Do not inject a sibling
Crossby checkout through `PYTHONPATH`, editable installs, or source overrides.

```bash
export UV_PROJECT="$PWD"
export UV_PROJECT_ENVIRONMENT=/absolute/isolated/.venv
unset UV_NO_SYNC PYTHONPATH
uv sync --all-extras --locked
uv run python -c 'import crossby, importlib.metadata; print(crossby.__file__); print(importlib.metadata.version("crossby")); print(importlib.metadata.distribution("crossby").read_text("direct_url.json"))'
```

Crossby's module must resolve inside the selected environment, its version must
match the tracked contract, and `direct_url.json` must be absent for the registry
wheel. Recheck provenance after the prescribed scripts. Ordinary `uv run` must
retain the selected release; an unsynchronized editable environment does not
establish adoption.

Also run the release's focused native suites from a disposable checkout of its
exact tag. Treat that checkout only as test data. Invoke its script from the
WADE root, with absolute test paths and checkout `pythonpath` disabled, so uv
continues to consume WADE's lock and tests import the published wheel:

```bash
/absolute/crossby-release/scripts/test.sh \
  /absolute/crossby-release/tests/unit/test_ai_tools/test_codex_terminal.py \
  /absolute/crossby-release/tests/integration/test_codex_terminal.py \
  /absolute/crossby-release/tests/unit/test_ai_tools/test_plan_sessions.py \
  /absolute/crossby-release/tests/unit/test_ai_tools/test_plan_permission_responses.py \
  /absolute/crossby-release/tests/unit/test_ai_tools/test_opencode_plan_server.py \
  /absolute/crossby-release/tests/unit/test_ai_tools/test_plan_mode_contract.py \
  /absolute/crossby-release/tests/unit/test_ai_tools/test_plan_command_policy.py \
  /absolute/crossby-release/tests/unit/test_ai_tools/test_plan_preflight.py -o pythonpath=

CROSSBY_CODEX_LOCAL_SMOKE=1 CROSSBY_OPENCODE_LOCAL_SMOKE=1 \
/absolute/crossby-release/scripts/test.sh \
  /absolute/crossby-release/tests/integration/test_codex_plan_policy.py \
  /absolute/crossby-release/tests/integration/test_opencode_plan_http.py -o pythonpath=
```

These opt-ins use real native binaries without paid inference: Codex verifies
the app-server's sandbox roots before inference; OpenCode uses a deterministic
local model for native clarification, multi-select, progress-versus-final export,
effort variants, timeout and cleanup. Permission text/option conflicts,
unsupported Copilot transport, authoritative binding, and command-policy checks
are covered upstream, not by copied WADE parsers. Record exact CLI versions and
distinguish these tests from authenticated smoke success or entitlement failures.
Paid all-tool smoke runs are separate explicit opt-ins in Crossby.

### Native terminal handoff

See the [recorded native CLI verification](native-cli-plan-verification.md) for
versions, completed live runs, and their limits.

`test_interactive_plan_service.py` exercises explicit import, review receipts,
self-review acknowledgement, revisions, safe file handling, and completion.
`test_plan_service.py` runs the published adapter builders for the five flag-based native
terminals and asserts the Plan selector reaches the real launch boundary.
`test_plan_startup_events.py` verifies Codex deferred prompt delivery and rejects
missing, duplicate, mismatched, or out-of-order startup events. Crossby's nested
PTY suite covers the terminal mechanics against the published wheel.
The E2E plan contract also launches a fake OpenCode executable that invokes the
real `wade plan-session done` command and persists through the fake provider.

For an opt-in authenticated native-terminal test, use a disposable workspace:

```bash
uv run python scripts/probe_native_plan_handoff.py --tool claude
uv run python scripts/probe_native_plan_handoff.py --tool cursor --model auto
uv run python scripts/probe_native_plan_handoff.py --tool opencode
uv run python scripts/probe_native_plan_handoff.py --tool antigravity-cli
uv run python scripts/probe_native_plan_handoff.py --tool codex --worktree \
  --model gpt-6.1-sol --effort high --review-mode headless \
  --review-ai codex --review-model gpt-6.1-sol --review-effort high
```

The probe uses ordinary native approvals, real workflow/review commands, and no
GitHub writes. `--effort` pins the planner; `--review-ai`, `--review-model`,
`--review-effort`, and `--review-mode` configure the fixture's reviewer. Defaults
retain prompt self-review. With headless review selected, run the actual
independent command with the same explicit selection, for example
`wade review plan <canonical-plan-file> --ai codex --model gpt-6.1-sol --effort high --mode headless`.
The probe rejects a changed greeting source before reporting success. Add `--worktree` to exercise real detached-worktree bootstrap and
installed guards too. Answer the native planning questions, approve only commands needed
for the test, and exit without implementing after completion. Success requires
the actual reviewed handoff, not just launch or a final chat message. Artifacts
and terminal output remain in the printed temporary directory. Copilot supports
the same probe but requires working credentials; the current verification omits
its authenticated model run by explicit request. This does not test OS isolation.

## Pytest Markers

- `e2e_docker`: deterministic e2e tests executed in docker/CI lanes
- `contract`: behavior contract tests for CLI/service integration
- `concurrency`: deterministic forced-interleaving tests for shared git/remote state (#357)
- `live_gh`: manual live tests requiring gh auth + network
- `live_ai`: manual live tests requiring real AI credentials

## Live Test Environment Contracts

- `RUN_LIVE_GH_TESTS=1` enables live GitHub tests.
- `RUN_LIVE_AI_TESTS=1` enables live AI tests.
- `WADE_LIVE_AI_TOOL=claude` (default)
- `WADE_LIVE_AI_MODEL=claude-haiku-4.5` (default for the provider smoke lane)
- `WADE_LIVE_AI_MODEL=claude-sonnet-4.6` (default for the taskr workflow lane)
- `WADE_LIVE_AI_TIMEOUT=45` (optional timeout in seconds for live AI smoke)
- `WADE_LIVE_AI_WORKFLOW_TIMEOUT=300` (optional timeout in seconds for the taskr workflow lane)
- `ANTHROPIC_API_KEY` is required for the canonical live AI smoke test.
- This lane validates API-key-backed Claude execution and does not verify
  Claude Code's interactive `/login` session auth path.
- `WADE_LIVE_ALLOW_RESET=1` is required for the taskr workflow lane because it
  hard-resets the target repo before and after the run.

Live tests are manual by design. Default CI lanes must not require provider secrets.

Current live GH lane exercises WADE behavior (not raw `gh` checks), including:
- task lifecycle (`task create/read/list/close`)
- PR-backed workflow smoke (`implement --cd` + `review pr-comments` no-comment path)

Use a disposable repository that you own for the live GitHub lane. Point
`WADE_LIVE_REPO` at its checkout with GitHub Issues enabled and WADE
initialized. The taskr-specific lane requires a separate maintainer fixture
with a `reset-target` ref and executable `scripts/reset.sh`. If you lack that
fixture, use the deterministic E2E lane or the standalone provider smoke.

Current live AI coverage is split deliberately:
- [tests/live/test_wade_live_ai.py](../../tests/live/test_wade_live_ai.py)
  is the minimal provider smoke (API key + Claude headless + parseable output).
- [tests/live/test_wade_live_ai_taskr.py](../../tests/live/test_wade_live_ai_taskr.py)
  is the taskr workflow lane (real repo, real edits, real tests, real PR lifecycle).
  It uses WADE's real issue/worktree/bootstrap flow plus WADE's implementation
  prompt, then completes via `wade implementation-session done`.
- Live GH and taskr workflow lanes invoke the current checkout via
  `python -m wade`, not an unrelated host-installed `wade` binary.

The taskr workflow lane is host-only and destructive by design:
- it runs outside Docker
- it expects the dedicated `taskr` sandbox repo
- it resets that repo to `reset-target` before and after the run via
  `scripts/reset.sh` in the fixture checkout
- after each reset, the runner re-initializes WADE locally so the repo stays
  ready for subsequent live runs without requiring a manual `wade init`
- the runner also creates an isolated `CLAUDE_CONFIG_DIR` by default so Claude
  uses the provided API key instead of inheriting an unrelated host login state;
  that isolated config is pre-seeded to skip Claude's first-run onboarding/theme
  prompts
- the actual code-change step runs Claude headlessly against WADE's real
  implementation prompt because Claude's interactive API-key confirmation is not
  automatable in this environment
- because this lane runs only in the disposable `taskr` sandbox, that headless
  implementation step opts into Claude's dangerous-permissions / YOLO path so
  file edits can complete without interactive approval prompts
- unlike the GH live lane, the taskr workflow runner does not require
  `.wade.yml` to exist ahead of time; it recreates the local WADE config itself
- it currently exercises two tiny real tasks in sequence:
  - add a greeting header so `uv run taskr` and `uv run taskr list` both start with `Hi`
  - change that greeting header so `uv run taskr` and `uv run taskr list` both start with `Howdy`

## CI Execution Model

- Full non-live validation requires both `./scripts/test.sh` and `./scripts/test-e2e-docker.sh`.
- Unit + integration + concurrency + top-level CLI smoke (`tests/test_cli_basics.py`) run directly on the CI host — the default `./scripts/test.sh` (i.e. `tests/`, minus `tests/live/`) already includes `tests/concurrency/`; `./scripts/test-concurrency.sh` runs only that lane.
- Deterministic E2E contract tests run via `./scripts/test-e2e-docker.sh` and `docker-compose.e2e.yml`.
- Live lanes remain manual and env-gated (`test-live-gh.sh`, `test-live-ai.sh`, `test-live-ai-taskr.sh`).

## Test Fixtures

Key fixtures in `tests/conftest.py`:

| Fixture | Description |
|---------|-------------|
| `tmp_git_repo` | Fresh git repo with initial commit and `main` branch |
| `tmp_wade_project` | Git repo with `.wade.yml` config file (extends `tmp_git_repo`) |
| `monkeypatch_env` | Clears all `WADE_*` env vars to prevent test runner leakage |
| `mock_gh` | Creates a mock `gh` CLI binary that logs invocations; returns path to log file |

## Writing New Tests

New tests belong in the appropriate subdirectory. Use existing test files as reference.

**Basic test skeleton:**
```python
"""Tests for feature X."""

from pathlib import Path
import pytest

def test_feature_does_something(tmp_wade_project: Path) -> None:
    """Feature X should produce expected output."""
    # Arrange
    config_path = tmp_wade_project / ".wade.yml"

    # Act
    result = some_function(config_path)

    # Assert
    assert result.status == "success"
    assert "expected text" in result.output
```

**Testing with mock gh CLI:**
```python
def test_issue_creation(tmp_wade_project: Path, mock_gh: Path) -> None:
    """Creating an issue should invoke gh CLI correctly."""
    result = create_issue(tmp_wade_project, title="Test issue")

    assert result.number == 1
    # Verify gh was called with expected args
    invocations = mock_gh.read_text()
    assert "issue create" in invocations
```

## Test Quality Rules

- Every bug fix must include a regression test that would fail before the fix.
- Use mocks for `gh` CLI and AI tool subprocess calls in unit/integration tests.
- Keep deterministic CI lanes secret-free (mocked `gh` and mocked AI tool process calls).
- For features that interact with external providers, include at least one manual live WADE behavior test in `tests/live/`.
- Gate live GitHub tests with `RUN_LIVE_GH_TESTS=1` and live AI tests with `RUN_LIVE_AI_TESTS=1`.
- Prefer exact assertions over loose substring checks: verify outputs, side effects, and absence of wrong output.
- For `--json` modes, parse stdout as JSON and fail if any non-JSON line appears.
- Pure functions (parsing, formatting, model validation) can and should be tested without mocks.
- In behavior/contract tests, do not compute expected values with the same production helper the code under test uses. Hard-code the contract value or derive it independently so the test can catch helper regressions.

## Recent Cleanup

- Removed low-value live smoke that only validated raw `gh` auth/repo access.
- Removed duplicate installed-binary CLI smoke (`--version`/`--help`) from E2E; kept canonical coverage in `tests/test_cli_basics.py`.
- Replaced it with WADE-behavior live tests (`test_wade_live_gh.py`) and a gated live AI smoke (`test_wade_live_ai.py`).

**When to skip re-running tests after `wade implementation-session sync`:** If the sync merge only brings in changes to documentation or template files (`templates/`, `docs/`, `README.md`, `AGENTS.md`, `CHANGELOG.md`), there is no need to re-run tests. Re-run tests after sync when the merged changes touch `src/`, `scripts/`, or `tests/`.


## Opaque ClickUp identity contract

`tests/e2e/test_clickup_opaque_contract.py` (#490) drives the real CLI, a real
`ClickUpProvider`, real Git repositories/worktrees with a local bare origin and
the stateful mock `gh`. `tests/e2e/_clickup_support.py` installs a test-only
`wade` launcher that replaces only process boundaries: ClickUp's HTTP transport
(a stateful JSON fixture with home-List statuses, tag/closed filtering,
pagination and `fail` injection, logged to `WADE_MOCK_CLICKUP_LOG`), the merge
menu's terminal interaction (`WADE_MOCK_TTY_SELECT`), and Codex's collector
capability for planning. The launcher quotes paths with spaces and supplies a
dummy token only after installing the mock transport. If the launcher is
missing, an ordinary CLI found on PATH gets no token. Branch resolution,
bootstrap, dependency persistence, review-cycle state and
completion run unmocked, and assertions check Git state and external operations
(never only exit codes) — including zero `gh issue` calls for ClickUp tasks and
closure on the original ClickUp ID with both ordinary and renamed Closed
statuses. Codec, grammar, review-cycle, parent-lookup and PR-reference edge
cases live in focused unit tests.

## Projects v2 fixtures

`test_config/test_github_projects.py` proves optional config load/check/init
patch preservation without network; `test_models/test_project.py` covers strict
operation/config shapes. Provider tests exhaust independent connections beyond
100 fields, items, field values, labels and assignees; reject malformed cursors,
resource limits, partial GraphQL data, unsupported unions, auth/rate failures and
ambiguous writes. Service expectations hard-code scores/half-even ties, null
ordering, qualified identities, complete WIP denominators and drift/partial/
idempotent sync results. The existing startup Status-move tests stay unchanged.

`tests/e2e/test_project_contract.py` invokes the real CLI with stateful fake gh.
`WADE_MOCK_PROJECTS_LOG` records parsed JSON request bodies separately from the
existing gh argument log; the fake mutation rejects string numeric variables.
All read/default/explicit-dry-run/invalid paths are audited for zero mutations.
Run the prescribed focused script, full suite, static checks and Docker contract
lane; no provider credentials are needed.

`tests/live/test_wade_live_projects.py` is skipped unless RUN_LIVE_GH_TESTS=1 and
WADE_LIVE_PROJECT_REPO identifies a configured, authorized disposable board.
Actual numeric writes additionally require WADE_LIVE_PROJECT_WRITES=1 and an
exact WADE_LIVE_PROJECT_ITEM. Its configured output fields must already contain
numeric values and require a change. Cleanup unwinds confirmed/unknown operations
from each actual apply result in reverse order, using that apply’s old/new values
rather than the earlier
preview. It skips no-op/rejected/unattempted writes and preserves current values
that no longer match; an unavailable apply result or baseline requires manual
inspection instead of guessed restoration. Deterministic unit tests simulate
these races without enabling live access. Use the existing prescribed
live-gh script only with these explicit opt-ins; ordinary CI must never execute
live writes.

Knowledge evidence coverage uses disposable real-Git source/receipt commits,
linked owned sessions composed through the public composition service, changed
source/path/body, missing historical objects, main publication and exact-duplicate
normalization. Pure model/fold tests cover append-order independence and durable
ID conflicts; ownership tests preserve main/index/foreign worktree bytes. These
fixtures use no paid inference or network. Run the prescribed test scripts.
