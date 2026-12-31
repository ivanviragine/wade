# Testing WADE v2

## Start in an isolated checkout

Use a dedicated clone with the target branch in the primary checkout. Run
`uv sync --locked --all-extras`. Use these repository scripts so local
checks and CI exercise the same entry points.

| Command | Scope |
| --- | --- |
| `./scripts/test.sh` | Default suite, excluding `tests/live/` and `tests/browser/` |
| `./scripts/test.sh tests/unit/` | Models, recipe parsing, service decisions and utility contracts |
| `./scripts/test.sh tests/integration/` | Real disposable Git repositories and deterministic provider simulations |
| `./scripts/test.sh tests/test_cli_basics.py` | Startup, help, credential isolation and task commands |
| `./scripts/test-e2e.sh` | Installed CLI subprocesses and transport fixtures |
| `./scripts/test-e2e-docker.sh` | Same CLI contracts in the CI container |
| `./scripts/test-browser.sh` | [Cockpit in Chromium](#drive-the-page-in-a-browser), run separately |
| `./scripts/test-concurrency.sh` | Real Git and merge interleavings |
| `./scripts/check.sh` | Lint, format verification and strict types |
| `./scripts/fmt.sh PATH ...` | Format changed files in place |
| `./scripts/check-all.sh` | Release metadata, the default suite and static checks |
| `./scripts/check-package.sh` | Build both formats, compare bundled assets and check clean installs |

The default suite and `./scripts/test.sh tests/integration/` use up to eight
pytest workers. Use `./scripts/test.sh tests/` for a serial run. Unit,
browser, live and focused commands run serially by default.
Use `./scripts/test.sh PATH -k expression --tb=short` to narrow a failure.

## Reproduce a CI job

Full CI runs both integration groups on each of Python 3.11, 3.12 and 3.13.
Run `./scripts/test.sh --integration-shard first` for files starting with
`test_a` through `test_j` and `./scripts/test.sh --integration-shard second`
for everything else in the integration directory. Both use four workers.
The first group also shares its runner with unit, concurrency and CLI tests.
The required Python checks depend on the whole matrix. The verified
release-only path still runs its focused checks once per version.

Run `./scripts/test-browser.sh -n 2 --dist=worksteal -q` for the CI Chromium
configuration. Integration and browser logs show the 15 slowest phases.
Download the matching integration or browser artifact for per-test JUnit
timings. Compare both job durations and total runner time before changing
the split in `scripts/test.sh`.

## Keep fixtures isolated

Deterministic tests must never contact a live tracker, run a paid model,
write to the developer's host profiles or change the calling checkout.
`tests/conftest.py` clears tracker tokens and selects disposable GitHub
configuration and Crossby history. Mock the whole provider boundary,
including readback and secondary steps. A configured repository in the
current directory is a poor substitute for a fixture.

Give subprocesses a temporary home and a controlled path. Use a local bare
origin and restrict Git to file transport. The installed CLI tests use a
stateful fake `gh` and replace ClickUp's HTTP transport **before** setting
a dummy token. The simulated operator in `tests/e2e/_operator.py` requires
the disposable GitHub fixture. Test ordinary noninteractive invocation
separately. Piped confirmation must leave both the board and tasks intact.

## Coverage by workflow

Unless a path is given, tests in this table are under `tests/integration/`. Use the setup in
`delivery_project.py` and `test_delivery.py` for new delivery scenarios.

| Workflow | Start with |
| --- | --- |
| Published CLI installer, shell compatibility and failed verification | `test_install_script.py` |
| Setup approval, recipes and targets | `test_delivery_preview.py`, `test_project_tasks.py` and `tests/unit/test_config/test_recipes.py` |
| Claude Code, Codex and Cursor | `test_activity.py`, `test_companion.py`, `test_daily.py`, `test_continuity.py` |
| Project membership, view filters and batch registration | `test_repo_groups.py`, `test_cockpit_projects.py`, `test_new_repositories.py`, `tests/browser/test_projects.py`, `tests/browser/test_adding.py` |
| Ask WADE, personal tracker scope, native chat and terminal handoff | `test_ask.py`, `test_cockpit_ask.py`, `test_ask_chat.py`, `test_project_tasks.py` |
| Recipe builder: copies, drawn stages and agreement with the CLI preview | `tests/unit/test_config/test_recipes.py`, `tests/unit/test_services/test_recipe_workflow.py`, `test_recipe_builder.py`, `tests/browser/test_recipes.py` |
| Page dropdowns for tools, models, effort and branches | `tests/unit/test_ai_choices.py`, `tests/browser/test_workflow.py` |
| Planning, documents and publication | `test_planning.py`, `test_requirements.py`, `test_plan_publication.py`, `test_comitia.py` |
| Controller, writer and review | `test_controller.py`, `test_delivery.py`, `test_magoo.py`, `test_feedback.py` |
| PR requests, cleanup and status | `test_pr_coordination.py`, `test_delivery_status.py` |
| Specialist edits, two approaches and adoption | `test_specialists.py`, `test_alternatives.py`, `test_adopt.py` |
| Evidence and resumable work | `test_knowledge_evidence.py`, `test_knowledge_delivery.py`, `test_scope_check.py`, `test_scope_recovery.py` |
| Time, usage, alerts and existing DALE work | `test_calendar.py`, `test_cockpit_calendar.py`, `test_time_planning.py`, `test_stats.py`, `test_usage_alerts.py`, `test_dale_import.py` |
| Browser and remote questions | `test_cockpit.py`, `test_cockpit_actions.py`, `test_cockpit_settings.py`, `test_work_page.py`, `test_cockpit_plans.py`, `test_cockpit_launch.py`, `test_cockpit_ask.py`, `test_jobs.py`, `test_terminal.py`, `test_questions.py` |

When checking an interrupted step, assert what remains on disk and at the
provider. Count writer launches, checks, requests and review spend after
retry. For `--json`, parse the entire stdout stream. Use concrete expected
values or an independent implementation for assertions.

## Verify the installed skills

Run `./scripts/test.sh tests/integration/test_activity.py tests/integration/test_companion.py`
and `./scripts/check-package.sh` after changing the personal templates.
For a host check, use a test repository and a disposable `HOME`. Point
`CLAUDE_CONFIG_DIR` and `CODEX_HOME` inside it or unset both. Check that
all skill destinations in the preview are temporary before confirming
`wade repo add . --no-hooks`. Inspect `wade repo list` and reload the tools.
Compare their inventories with the [shortcut names](../guide.md#use-wade-inside-your-coding-tool).

Register a second fixture with work to report. Run each of the five shortcuts
with `--offline --json`, including `ask --offline --json` for the briefing.
Compare with the same CLI reads across both repositories. Create a project
containing just the first alias. Repeat with `--project NAME`, `--project none`
and `--repo .` for “here”. Check that only the selected work appears. All five
must use the registering interpreter and leave the checkout unchanged.

In a managed checkout, close the writer, park a new note, then park again
without `--next`. Verify `resume --repo . --json` reports the saved step and
commit and leaves the writer stopped. Repeat the lookup in a sibling checkout
with a separate local handoff. Each should show only its own work.

For a status offer in the tracker fixture, check that apply,
dismiss and one-day snooze preserve `--pr`. Only `--apply` should write.

For [custom methods](skills-system.md#recipe-methods), use a disposable Git
remote. Verify the committed examples with `wade skills check --base BRANCH`.
Check that local edits leave the result unchanged and two distinct nonempty
copies of a named method on the target produce a clear error.

## Validate the release candidate

Use an empty output directory to retain the wheel and source archive
after the clean-install checks. The default command removes its temporary
builds on exit.

```bash
out="$(mktemp -d)"
./scripts/check-package.sh --out-dir "$out"
```

Compare the [installation guide](../../README.md#installation) with the
installed CLI. Check the README in the wheel's `METADATA` and the source
archive's `PKG-INFO`. Render it as Markdown and follow the links from
outside the repository.

For a [v1 upgrade](../../README.md#upgrade-from-v1), use a disposable
project. Verify that a v1 file on the target branch blocks delivery even
after the new local file passes `wade check-config`. Commit the v3 settings
to the fixture's target branch and repeat the preview. With no base
override or accepted plan, verify that the default branch is selected.

Use the [three release scenarios](wade-v2-delivery.md#8-release-together)
on a fresh installation. Record the WADE revision, dependency versions and
which checks used simulated providers. Run the scenarios in a disposable
profile with a primary checkout and an integration branch.

1. **Work outside a run.** Start with a clean checkout. Check that startup
   is silent. Edit through Codex, link the task and park. Resume with
   Claude Code, add a shell edit, refresh the browser-updated PR and open
   Cursor. Compare the evidence in `today`, the cockpit and standup.
   Verify a single status suggestion, a declined update and one confirmed
   write to the original task. Repeat with collection off.
2. **Deliver one change.** Preview the same task with `quick-fix` and
   `pr-only`. Use a complex task to exercise a reviewed plan, an internal
   branch review, a repair and the published PR review. Change scope,
   resume by PR, address feedback and merge into the integration branch.
   Compare counts and costs with the approved recipe. Verify the parent
   task stays open and that cleanup preserves dirty or parked work.
3. **Reconnect and compare.** Check calendar gaps, partial quota data and
   missing costs. Reattach to one running writer, close the browser and
   reopen it. Exercise a remote answer and select one of two local
   alternatives. Check that only the chosen work reaches GitHub and both
   attempts count toward usage. Repeat a routine fix without add-ons.

Use the GitHub, ClickUp and Markdown fixtures across the scenarios. Check
human-readable output and machine-readable reports separately. The table
above maps each step to repeatable coverage. For a live run, use only
authorized tools and test accounts.

## Drive the page in a browser

`./scripts/test-browser.sh` installs Chromium through Playwright if needed
and works through `wade ui` with real jobs, terminals and Git repositories.
Only GitHub and the coding tools are stand-ins. It has its own CI job, and
`./scripts/test.sh` skips it. Put service rules in `test_jobs.py` and keep
this suite for behavior that needs the page, such as focus and reloads.
`tests/browser/test_today.py` covers running work, a PR that changes on GitHub
and the way back to a row.
In `tests/browser/test_ask_chat.py`, exercise editing, navigation,
declining and approving a task without losing the original form. Intercept
the public GitHub form before opening a network connection. Check a second
tab can stop a busy turn, closing the drawer keeps it and a reload releases it.

## Check the cockpit appearance

Open `wade ui --offline` with a registered checkout. With **System** selected,
switch the device between light and dark. Use the keyboard to pick the
opposite theme, then reload the same tab. The override should stick until
you select **System**. With browser storage blocked the picker still works
for the open page. Switching themes should leave the filter, selection
and loaded data in place without a request to the server.

Check Today, the detail panel, Standup, Usage, Sources and Settings on a narrow phone
and a desktop. Read the status labels, focus ring and search field in both
themes. No controls should overlap or require horizontal scrolling.

In a fresh temporary checkout, open Settings before registration. Change
the tool and one review stage. Compare the exact preview and cancel. No
project file or registration should appear. Using fixture data, browse a
ClickUp list, map its statuses and ensure a handoff stays separate from
Done. In Today, check that choosing an open destination waits for **Move**
and that a changed PR invalidates a suggestion.

`tests/conftest.py` replaces the account reader and desktop notifications, so
no test touches real accounts. With a fixture for Crossby's account reader and
no alert level, confirm that **Today** makes no account request. Open **Usage** and check for one immediate request and one
more a minute after completion. Delay a response while switching pages and
confirm the requests never overlap. Hide the tab for a minute and check that
it catches up on return. **Pause** should leave **Refresh now** available.
Simulate a failed refresh and verify the last reading stays visible with a
warning until a successful retry. A full dashboard refresh should discard
cached readings. Repeat offline and confirm that local usage remains available
without contacting installed clients. Compare the repository and run views
for a shared attempt, a zero-valued counter and a cumulative session.

## Test browser attachment

Use the locked install on a macOS or Linux host with pseudo-terminals.

```bash
./scripts/test.sh tests/unit/test_skills/test_crossby_contract.py \
  tests/integration/test_terminal.py tests/integration/test_questions.py -rs
```

Check that `test_installed_crossby_reconnects_a_real_writer` ran and passed.
It opens a real PTY, reconnects twice and checks for one launch and ticket
cleanup. The fallback tests cover redirected input, redirected output and
hosts without PTYs.

## Optional live tests

Live tests require explicit operator authorization and separate credentials.
The default suite ignores `tests/live/`.

- `RUN_LIVE_GH_TESTS=1 WADE_LIVE_REPO=/path/to/project ./scripts/test-live-gh.sh`
  reads the configured GitHub issue list and checks one task.
- `RUN_LIVE_AI_TESTS=1 ./scripts/test-live-ai.sh` exercises an actual paid
  Claude structured assessment. It requires the Claude CLI and
  `ANTHROPIC_API_KEY`. Set `WADE_LIVE_AI_MODEL` to select a model.
- `tests/live/test_wade_live_projects.py` uses a separate authorized
  disposable board. Set `RUN_LIVE_GH_TESTS=1`, `WADE_LIVE_PROJECT_REPO` and
  `WADE_INCLUDE_LIVE=1` before calling the test script with that path.
  The apply case additionally requires `WADE_LIVE_PROJECT_WRITES=1`,
  `WADE_LIVE_PROJECT_ITEM` and an operator terminal with capture disabled.
  Its output fields must already have numbers. Cleanup uses each actual
  apply result in reverse order. It preserves concurrent changes. If a
  result or baseline is missing, inspect the fixture before reusing it.

The deterministic board contracts in `tests/e2e/test_project_contract.py`
audit JSON request bodies and check zero writes during previews, refusal on
drift, accurate partial failure reports and idempotent readback.
