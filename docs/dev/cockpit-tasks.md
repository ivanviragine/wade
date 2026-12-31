# WADE cockpit tasks

## Developer workflow review, 31 December 2026

Inspected `9ce0f375` in Chromium with disposable repositories, simulated
trackers and stand-in tools. The desktop checks used 1280 × 768 and
1360 × 900. The narrow layout used 390 × 844. These are observations and
proposed acceptance checks. Keep the existing approval steps in every flow.

### First priority — protect work and report what happened

- [x] **Keep an unfinished answer when switching jobs.** Escape and
  **Hide panel** used to discard typed text. Reopen the same question in
  the same tab to recover it, even after visiting another terminal. A
  reload, a different question or an answer in another tab clears it.
  Reopening never submits the draft.
- [x] **Distinguish waiting, declined and started.** The task and running
  strip now say “Waiting for launch approval”. Choosing **No** reports
  “Launch declined” without a success checkmark. The controller supplies
  the outcome. A completed launch and a paused writer have separate tests.
- [x] **Make Standup safe to copy when CI fails.** Today showed “Checks
  failed on PR #107” beside a Standup entry ending in “now ready”. The
  shared report now says “ready for review” for an open non-draft PR and
  includes known CI failures and requested changes. Chromium checks both
  the card and full update against their clipboard text.
- [x] **Distinguish hiding a terminal from ending it.** **Hide panel**
  keeps the tool running. **Close session** explains what happens before
  submission. **Finish session** appears when the result is ready. **Stop**
  still asks for confirmation. The browser test checks that reopening
  reconnects to the same terminal.

### Next — find work and recover from interruptions

- [ ] **Show results as repositories respond.** In Tasks, hold one of four
  responses. Three succeeded but no rows appeared until the fourth arrived.
  Show available rows and “3 of 4 repositories loaded”. In a separate run,
  **Try again** on one failure reread all four. Retry only that repository.
  Keep filters and keyboard focus stable and ignore late results from an
  older view. Exercise both cases in `test_starting.py`.
- [ ] **Explain why a task is hidden.** With four tasks owned by others,
  searching for their exact ID and then using **Clear filters** left
  “0 of 4 tasks” and “None of these tasks match.” Show how many the
  ownership choice hides and offer a way to view them in this scope.
  Preserve the saved ownership preference unless explicitly changed.
  Distinguish an empty tracker from a partial list or a failed read.
- [ ] **Recognize a pasted PR link in Find.** With PR #17 visible in Today,
  pasting `https://github.com/acme/api/pull/17` offered four “Open task”
  rows using the entire URL as an ID. Rank the matching visible PR first
  by host, repository and number. Test another repository with the same
  number. Preserve exact task IDs, including slashes and leading zeros.
  A pasted link alone must never widen the view or start work.
- [ ] **Tell the developer when Find is incomplete.** Fail the plans
  request and search for a plan by title. Only **Ask WADE** appeared.
  Announce that plans are unavailable, retain the query and usable results,
  and let the developer retry. Keep a successful search with no matches
  distinct from a failed source. See `find.js` and `test_starting.py`.
- [ ] **Keep the task ID visible from list to launch.** Open Markdown task
  #42. Its ID disappears from the detail header and returns at approval.
  Show the exact label beside the repository even without a tracker URL.
  Make the ID copyable and keep linked tasks clickable. Check two tasks
  with the same title and different IDs in `tasks.js`.
- [ ] **Make unfinished task and plan drafts discoverable.** Type a brief,
  leave the form and return to Plans. “No plans yet” appears, but **New
  plan** restores the brief. **New task** also reopens a hidden draft.
  Offer **Resume draft** and **Discard** on the appropriate list, identify
  the destination and explain the draft lives in this tab. Check that a
  repository switch cannot move or reveal another repository’s text.
- [ ] **Take settings errors to the field.** Enter an excessive check
  timeout under Repository, switch to Task tracker and review changes.
  The error appears above the tracker with the invalid field out of view.
  Link each error to its section and focus the affected input. Retain
  the other edits and clear the error after successful validation.
- [ ] **Update setup guidance as the draft changes.** On a new checkout,
  enter a command in **Code checks**. “No check commands” still appears
  under **What WADE found**. Separate initial detection from the current
  draft and link unresolved warnings to the relevant fields. Verify that
  adding and clearing a command updates the guidance before saving.

### Layout and keyboard access

- [ ] **Make the approval controls easy to reach.** On a 390 × 844 screen,
  **Start** and **No** began at y=898 below the stage diagram. Keep the
  decision and destination together, with the full outline and exact
  details accessible. Escape should return focus to **Answer** while the
  job waits. After declining, return it to the launch control. Both paths
  left focus on the document body.
- [ ] **Take “See what failed” to the failed checks.** On the same narrow
  screen, **Fix CI** appeared at y=320 and the first failed check at y=869.
  Let the Today action land on the first failure once loaded, with the
  check name, log and link in reach. Keep the full stage tracker available
  and respect scrolling while the checks load.
- [ ] **Condense empty Usage reports.** Four repositories with no runs
  produced a 2,341 px page of repeated zero metrics, unknown costs and
  empty history messages at 1280 px wide. Group repositories without
  history into a compact list. Show active reports first and distinguish
  unavailable data, missing costs and zero spend.

### Earlier PR feedback review

- [ ] **Recover feedback drafts on reload.** A reload lost notes, replies,
  a change request, unchecked items and scroll position. Restore typed text
  in the same tab. Recheck repository, PR, run, head and thread revision
  before restoring selections. Leave new or changed threads unselected.
  Never persist AI suggestions, posting confirmation or permission to resolve.
- [ ] **Keep feedback actions in reach.** With nine comments, **Address
  selected** began at y=1,965 in a 900 px window. Show selected and hidden
  counts, bulk selection for visible rows, verdict filters including
  unclassified items, and J/K navigation outside text fields. Respect the
  run limit and keep resolution choices separate.
- [ ] **Show code and review evidence.** Show the available file and line,
  then a bounded excerpt at the reviewed commit with exclusions applied.
  Label outdated or unmapped lines. Link to the exact location only when
  verified. Keep current feedback separate from historical findings and
  link to a matching Magoo report when available.
- [ ] **Keep Ask WADE beside the work on desktop.** Let developers select
  a comment for context, inspect what will be sent and remove duplicate
  folder paths. Test the launcher and the running terminal, with a
  full-width option on narrow screens.
- [ ] **Keep urgent work ahead of setup.** On a phone with four repositories
  the setup prompt pushed **Up next** to the bottom of the first screen.
  Keep first-run guidance prominent when nothing is registered. Otherwise
  put urgent work first, remember **Maybe later** per checkout and give
  **Local reviews** the same inset as adjacent panels.
- [ ] **Separate direct requests, team requests and follow-ups.** Extend
  the daily GitHub read to verify team membership and prior participation.
  Show one PR when categories overlap. Flag incomplete evidence and keep
  these indicators separate from approval or merge decisions.

## Ask WADE

- [x] Explain why GitHub can appear offline in chat. Distinguish a saved
  observation, a missing observation and a failed refresh. Preserve the
  observation time and any limitations on the results.
- [x] Widen the chat drawer and make it resizable with a pointer or keyboard.
  Keep the full width available on a phone.
- [x] Give GitHub and ClickUp separate, configurable refresh timeouts. Local
  inspection must not consume either allowance. Distinguish an expired
  deadline from missing credentials, permission errors and a failed connection.
  Cover the reported 7.6-second query that previously had only 6.1–6.9 seconds.

## Browser terminal

- [x] Make it clear when a running tool needs input. Verify keyboard input
  at a Codex-style update prompt during task startup and allow the developer
  to respond without leaving the browser. Verified with Codex 0.180.0
  using an isolated home and a simulated update notice.
- [x] Adopt [Crossby 0.93.1](https://github.com/ivanviragine/crossby/releases/tag/v0.93.1),
  which recognizes the Codex update menu before the first Plan composer.

## Tracker setup

- [x] Start ClickUp setup with the API token. Guide the developer through
  pasting a temporary token or using the configured environment variable,
  then choosing a workspace, space and list. Keep manual IDs available.
- [x] Let each WADE stage recognize multiple tracker statuses. Make the
  destination for a move explicit and let the developer add or remove aliases.

## Recipes

- [x] Restore the diagram when it would otherwise be blank. Preserve stage
  inspection and editing while the tracker setup is incomplete. Provide a
  retry when loading the diagram fails.
- [x] Open recipes in a read-only view. Let the developer switch recipes,
  inspect stages and try scenarios before explicitly choosing to edit.
- [x] With Implementation review and PR review required and no reviewer,
  keep the details and connections visible for quick-fix, feature and rigorous.
  An automatic bot alone does not select a reviewer. Catch this conflict
  before saving and in `wade check-config`. Point to the shared defaults,
  the individual PR review stage and the repository requirement.

## Tasks

- [x] Make the list easier to scan with aligned statuses, priorities,
  due dates and last changes, including on narrow screens.
- [x] Add filters for the list or repository, status, priority and due date.
  Keep search and open, closed and all task views. Make it easy to sort
  results, clear filters and see when a tracker returned only part of a list.
- [x] Snooze an open task until tomorrow or for a week. Show it under
  **Snoozed** with its return date, allow early restoration and expire the
  snooze on refresh. Keep this private to the developer and checkout.
- [x] Distinguish parents and subtasks in the list and detail view. Include
  ClickUp subtasks and let a nested task match both filters.
- [x] Show the same sample tasks before and after the list redesign.

## First launch and delivery

- [x] When `wade ui` starts without `.wade.yml`, offer the WADE setup skill.
  Ask for the tool and model, keep manual setup available and show the
  exact draft for approval before saving.
- [x] Release the Crossby terminal fix before adopting it in WADE 2.1.0.
  Deliver setup, snoozing and hierarchy afterwards. Verify published
  dependencies and use Codex review, checks and Release Please for delivery.
- [x] Start a conversational setup in native Ask WADE using the bundled
  skill, with only tool and model selection up front. Explain each feature
  briefly, check GitHub on request and keep ClickUp tokens outside chat.
- [x] Separate global preferences, shared project rules and private checkout
  overrides. Show the source, file and diff and confirm each save separately.
- [x] Discuss onboarding and approvals with Opus 5.6 at high effort. Check
  the new flow in Chromium, including the manual and terminal alternatives.
